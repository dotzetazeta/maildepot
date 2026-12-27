"""The mbox files of a mail home while a merge writes them."""

from __future__ import annotations

import os
from collections import OrderedDict
from dataclasses import replace
from pathlib import Path
from pathlib import PurePosixPath
from typing import IO

from maildepot._merge.changes import KEY_SEPARATOR
from maildepot._merge.changes import adopt_file
from maildepot._merge.options import MergeOptions
from maildepot._merge.state import FileRecord
from maildepot._merge.state import MergeState
from maildepot._messages.folder_names import folder_file_path
from maildepot._messages.folder_names import strip_subfolder_suffix

__all__ = [
    "MailFiles",
]

_MAX_OPEN_FILES = 32


class MailFiles:
    """The mbox files of the output, opened on demand and split as configured."""

    def __init__(
        self, root: Path, options: MergeOptions, state: MergeState, *, dry_run: bool
    ) -> None:
        self.root = root
        self.options = options
        self.state = state
        self.dry_run = dry_run
        self.bytes_written = 0
        self._names = state.names()
        self._new_names: dict[str, str] = {}
        self._current: dict[str, FileRecord] = {}
        self._records: dict[str, FileRecord] = {}
        self._handles: OrderedDict[Path, IO[bytes]] = OrderedDict()
        for record in state.files():
            if record.key is None:
                continue
            self._records[record.path] = record
            current = self._current.get(record.key)
            if current is None or record.part > current.part:
                self._current[record.key] = record

    def write(
        self,
        account: str,
        folder: tuple[str, ...],
        year: str,
        from_line: bytes,
        data: bytes,
    ) -> int:
        """Append one message to the file of its account, folder and year.

        Returns the size of the record written.
        """
        record = _mbox_record(from_line, data)
        display_account, display_folder = self._display_names(account, folder)
        if self.options.split_by_year:
            display_folder = (*display_folder, year)
        lowered = [display_account.lower()]
        for name in display_folder:
            lowered.append(name.lower())
        key = KEY_SEPARATOR.join(lowered)
        current = self._current.get(key)
        if current is None:
            path = folder_file_path(self.root, display_account, display_folder)
            current = self._register(path, key, 1)
        if self._is_full(current, len(record)):
            base = folder_file_path(self.root, display_account, display_folder)
            path = _part_path(base, current.part + 1)
            current = self._register(path, key, current.part + 1)
        current.size += len(record)
        current.messages += 1
        self.bytes_written += len(record)
        if not self.dry_run:
            self._handle(self.root / current.path).write(record)
        return len(record)

    def _is_full(self, current: FileRecord, size: int) -> bool:
        """Return whether a record of `size` bytes must start the next part."""
        limit = self.options.max_file_size
        if limit is None or current.size == 0:
            return False
        return current.size + size > limit

    def add_missing_parents(self) -> None:
        """Give every folder that holds only subfolders its own, empty file.

        Homes of maildepot 2.1 and earlier lack them.
        """
        for record in list(self._records.values()):
            if record.key is not None:
                self._add_parents(record.path, record.key)

    def flush(self) -> list[FileRecord]:
        """Flush the open files to disk and return the records of every file."""
        for handle in self._handles.values():
            handle.flush()
            os.fsync(handle.fileno())
        records: list[FileRecord] = []
        for record in self._records.values():
            records.append(replace(record))
        return records

    def take_new_names(self) -> dict[str, str]:
        """Return the spellings first seen since the last call."""
        names = self._new_names
        self._new_names = {}
        return names

    def files(self) -> list[str]:
        """Return every mbox file that holds mail, relative to the root."""
        paths: list[str] = []
        for record in self._records.values():
            if record.size or record.messages:
                paths.append(record.path)
        return paths

    def close(self) -> None:
        """Close every open file."""
        while self._handles:
            _path, handle = self._handles.popitem(last=False)
            handle.close()

    def _register(self, path: Path, key: str, part: int) -> FileRecord:
        """Start a file, and record it at once so that a resumed run knows it."""
        relative = path.relative_to(self.root).as_posix()
        self._add_parents(relative, key)
        record = self._records.get(relative)
        if record is None:
            record = FileRecord(relative, key, part, 0, 0)
            if path.is_file() and not self.dry_run:
                # Made by a mail program: its mail belongs to the mail home now.
                adopt_file(path, record)
            self._records[relative] = record
            self.state.save_file(replace(record))
            self.state.commit()
        self._current[key] = record
        return record

    def _add_parents(self, relative: str, key: str) -> None:
        """Make sure that each folder above a mail file has a file too.

        Thunderbird shows the mail in `Work.sbd` only when there is a file
        `Work` beside it, even an empty one.
        """
        account, *directories = PurePosixPath(relative).parts[:-1]
        parts = key.split(KEY_SEPARATOR)
        parent = PurePosixPath(account)
        for depth, directory in enumerate(directories, start=2):
            path = (parent / strip_subfolder_suffix(directory)).as_posix()
            parent = parent / directory
            if path in self._records:
                continue
            parent_key = KEY_SEPARATOR.join(parts[:depth])
            if self.options.split_by_year:
                # The last part of a key is then the year; this file has none.
                parent_key += KEY_SEPARATOR
            if not self.dry_run:
                (self.root / path).parent.mkdir(parents=True, exist_ok=True)
                (self.root / path).touch()
            self._register(self.root / path, parent_key, 1)

    def _display_names(
        self, account: str, folder: tuple[str, ...]
    ) -> tuple[str, tuple[str, ...]]:
        """Return the spelling first seen for the account and each folder level.

        Windows file names ignore case, so `INBOX` and `Inbox` must be one
        folder: the first spelling seen is used for both, in this run and in
        later runs.
        """
        account_key = account.lower()
        display_account = self._name(account_key, account)
        names: list[str] = []
        prefix = account_key
        for name in folder:
            prefix = f"{prefix}{KEY_SEPARATOR}{name.lower()}"
            names.append(self._name(prefix, name))
        return display_account, tuple(names)

    def _name(self, key: str, name: str) -> str:
        known = self._names.get(key)
        if known is not None:
            return known
        self._names[key] = name
        self._new_names[key] = name
        return name

    def _handle(self, path: Path) -> IO[bytes]:
        handle = self._handles.get(path)
        if handle is not None:
            self._handles.move_to_end(path)
            return handle
        if len(self._handles) >= _MAX_OPEN_FILES:
            _oldest, oldest_handle = self._handles.popitem(last=False)
            oldest_handle.close()
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("ab")
        self._handles[path] = handle
        return handle


def _mbox_record(from_line: bytes, data: bytes) -> bytes:
    if data.endswith(b"\n"):
        return from_line + b"\n" + data + b"\n"
    return from_line + b"\n" + data + b"\n\n"


def _part_path(path: Path, part: int) -> Path:
    return path.with_name(f"{path.name}-{part:03d}")
