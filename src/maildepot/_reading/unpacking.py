"""Unpack the mail files of an archive once, however many it holds.

A tar.gz or .7z archive can only be read from its start to its end, so reading its
mail files one by one would unpack it again for each of them. `ArchiveSpool`
is told which mail files will be read. When the first one of an archive is
asked for, it goes through the archive once and keeps all of them in temporary
files. A zip archive is spooled only when it holds directories of messages;
single files are read from it directly.
"""

from __future__ import annotations

import logging
import os
import shutil
import struct
import tempfile
from collections.abc import Iterable
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from crawler.archives import ExtractionLimits
from crawler.archives import iter_archive_members

from maildepot._messages.mbox import BinaryReader
from maildepot._scan.directories import MAILDIR_SUBDIRECTORIES
from maildepot._scan.kinds import HEAD_BYTES
from maildepot._scan.kinds import is_maildir_name
from maildepot._scan.kinds import is_message_head
from maildepot._scan.kinds import is_message_name
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind
from maildepot._scan.members import SEVEN_ZIP_EXTENSION

__all__ = [
    "ArchiveSpool",
    "MessageFile",
    "is_maildir_message",
    "iter_message_members",
]

logger = logging.getLogger(__name__)

_FREE_SPACE_MARGIN_BYTES = 256 * 1024 * 1024
_COPY_BUFFER_BYTES = 1024 * 1024
# Before each message file: the lengths of its name and content, and whether
# the content is the reason it could not be read.
_FRAME = struct.Struct("<IQ?")
_MAX_OPEN_FILES = 32
# Archives that are read from start to end to get at one file.
_STREAMED_EXTENSIONS = (".tar.gz", ".tgz", SEVEN_ZIP_EXTENSION)


@dataclass(frozen=True)
class MessageFile:
    """One file of a directory of messages: its bytes, or why it has none."""

    name: str
    data: bytes = b""
    error: str | None = None

    @property
    def size(self) -> int:
        """The size of the content in bytes."""
        return len(self.data)


@dataclass
class _Spooled:
    """The temporary file of one mail file, and what went wrong filling it."""

    path: Path
    error: BaseException | None = None


class ArchiveSpool:
    """Keep the mail files of archives in temporary files while they are read.

    Files go to `directory`, or to a temporary directory of their own, which
    `close` removes.
    """

    def __init__(self, directory: Path | None, limits: ExtractionLimits) -> None:
        self.limits = limits
        self._directory = directory
        self._own: tempfile.TemporaryDirectory[str] | None = None
        self._expected: dict[str, list[Mailbox]] = {}
        self._spooled: dict[str, _Spooled] = {}
        self._count = 0

    def expect(self, sources: Iterable[Mailbox]) -> None:
        """Tell which sources will be read, so that one pass can serve them."""
        self._expected = {}
        for source in sources:
            if source.member is None or source.copy_of or source.error:
                continue
            self._expected.setdefault(source.path, []).append(source)

    def open(self, source: Mailbox) -> _Spooled | None:
        """Return the spooled file of `source`, or `None` to read the archive."""
        found = self._spooled.get(source.location)
        if found is not None:
            return found
        group = self._expected.get(source.path, [])
        # Not the source itself: its account has another name while it is guessed.
        locations = [expected.location for expected in group]
        if source.location not in locations:
            return None
        if not self._is_worth_it(source.path, group):
            return None
        self._expected.pop(source.path)
        self._unpack(source.path, group)
        return self._spooled[source.location]

    def copy(self, reader: BinaryReader, size: int | None, name: str) -> Path:
        """Unpack one file, such as a PST, which needs random access."""
        needed = (size or 0) + _FREE_SPACE_MARGIN_BYTES
        free = self._free_bytes()
        if free < needed:
            raise OSError(
                f"not enough free space to unpack {name}:"
                f" {needed:,} bytes needed, {free:,} free"
            )
        target = self._new_path()
        with target.open("wb") as handle:
            _copy(reader, handle)
        return target

    def release(self, source: Mailbox) -> None:
        """Remove the temporary file of a source that was read."""
        found = self._spooled.pop(source.location, None)
        if found is not None:
            found.path.unlink(missing_ok=True)

    def close(self) -> None:
        """Remove every temporary file."""
        for found in self._spooled.values():
            found.path.unlink(missing_ok=True)
        self._spooled.clear()
        if self._own is not None:
            self._own.cleanup()
            self._own = None

    def _is_worth_it(self, archive: str, group: list[Mailbox]) -> bool:
        if len(group) < 2:
            return False
        is_streamed = archive.lower().endswith(_STREAMED_EXTENSIONS)
        has_directories = False
        total = 0
        for source in group:
            has_directories = has_directories or source.is_directory
            total += source.size or 0
        if not is_streamed and not has_directories:
            return False
        limit = self.limits.max_total_bytes
        if limit is not None and total > limit:
            return False
        if self._free_bytes() < total + _FREE_SPACE_MARGIN_BYTES:
            logger.info("%s: too little space to unpack it at once", archive)
            return False
        return True

    def _free_bytes(self) -> int:
        return shutil.disk_usage(self._place()).free

    def _place(self) -> Path:
        if self._directory is not None:
            self._directory.mkdir(parents=True, exist_ok=True)
            return self._directory
        if self._own is None:
            self._own = tempfile.TemporaryDirectory(prefix="maildepot-")
        return Path(self._own.name)

    def _new_path(self) -> Path:
        self._count += 1
        # Two readers can share a directory, so the name says whose file it is.
        name = f"source-{os.getpid()}-{id(self)}-{self._count}"
        return self._place() / name

    def _unpack(self, archive: str, group: list[Mailbox]) -> None:
        """Write every mail file of `group` to its own file in one pass."""
        for source in group:
            path = self._new_path()
            path.touch()
            self._spooled[source.location] = _Spooled(path)
        with _Sorter(group, self._spooled) as sorter:
            try:
                for member, reader in iter_archive_members(archive, limits=self.limits):
                    if reader is not None:
                        sorter.add(member.name, reader)
            except SOURCE_ERRORS as exc:
                sorter.fail(exc)
                return
            sorter.fail(None)


class _Sorter:
    """Sort the members of an archive into the files of the mail files."""

    def __init__(self, group: list[Mailbox], spooled: dict[str, _Spooled]) -> None:
        self._files: dict[str, _Spooled] = {}
        self._parents: dict[str, list[Mailbox]] = {}
        self._spooled = spooled
        self._handles: dict[str, IO[bytes]] = {}
        self._group = group
        for source in group:
            if source.is_directory:
                for parent in _parents(source):
                    self._parents.setdefault(parent, []).append(source)
            else:
                self._files[source.member or ""] = spooled[source.location]

    def __enter__(self) -> _Sorter:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        for handle in self._handles.values():
            handle.close()

    def add(self, name: str, reader: BinaryReader) -> None:
        """Keep a member if it is, or belongs to, one of the mail files."""
        # An archive may hold a name twice; the first one is the mail file.
        single = self._files.pop(name, None)
        if single is not None:
            try:
                with single.path.open("wb") as handle:
                    _copy(reader, handle)
            except SOURCE_ERRORS as exc:
                single.error = exc
            return
        parent, _separator, file_name = name.rstrip("/").rpartition("/")
        for source in self._parents.get(parent, ()):
            found = _message_member(source, file_name, reader)
            if found is not None:
                self._write(source, found)
                return

    def fail(self, error: BaseException | None) -> None:
        """End the pass; `error` is why it ended early, if it did.

        Files not reached get the error. A directory of messages could have
        gone on after the damage, so it gets the error too.
        """
        for name, single in self._files.items():
            single.error = error or FileNotFoundError(f"member not found: {name}")
        if error is None:
            return
        for source in self._group:
            if source.is_directory:
                self._spooled[source.location].error = error

    def _write(self, source: Mailbox, found: MessageFile) -> None:
        handle = self._handles.get(source.location)
        if handle is None:
            if len(self._handles) >= _MAX_OPEN_FILES:
                self._handles.pop(next(iter(self._handles))).close()
            handle = self._spooled[source.location].path.open("ab")
            self._handles[source.location] = handle
        name = found.name.encode("utf-8", errors="surrogateescape")
        data = found.data
        if found.error is not None:
            data = found.error.encode("utf-8", errors="replace")
        handle.write(_FRAME.pack(len(name), len(data), found.error is not None))
        handle.write(name)
        handle.write(data)


def iter_message_members(
    source: Mailbox, spooled: _Spooled | None, limits: ExtractionLimits
) -> Iterator[MessageFile]:
    """Yield the message files of a directory of messages inside an archive."""
    if spooled is not None:
        yield from _iter_frames(spooled.path)
        if spooled.error is not None:
            raise spooled.error
        return
    parents = _parents(source)
    for member, reader in iter_archive_members(source.path, limits=limits):
        parent, _separator, name = member.name.rstrip("/").rpartition("/")
        if reader is None or parent not in parents:
            continue
        found = _message_member(source, name, reader)
        if found is not None:
            yield found


def _iter_frames(path: Path) -> Iterator[MessageFile]:
    with path.open("rb") as handle:
        while head := handle.read(_FRAME.size):
            name_length, length, is_error = _FRAME.unpack(head)
            name = handle.read(name_length).decode("utf-8", errors="surrogateescape")
            data = handle.read(length)
            if is_error:
                yield MessageFile(name, error=data.decode("utf-8"))
            else:
                yield MessageFile(name, data)


def _parents(source: Mailbox) -> list[str]:
    """Return the directories in the archive that hold the messages."""
    prefix = source.member or ""
    if source.kind is not MailboxKind.MAILDIR:
        return [prefix.rstrip("/")]
    parents: list[str] = []
    for subdirectory in MAILDIR_SUBDIRECTORIES:
        parents.append(f"{prefix}{subdirectory}")
    return parents


def _message_member(
    source: Mailbox, name: str, reader: BinaryReader
) -> MessageFile | None:
    is_maildir = source.kind is MailboxKind.MAILDIR
    if not is_maildir and not is_message_name(name, source.kind):
        return None
    try:
        data = reader.read()
    except SOURCE_ERRORS as exc:
        return MessageFile(name, error=f"{name} cannot be read: {exc}")
    if is_maildir and not is_maildir_message(name, data):
        return None
    return MessageFile(name, data)


def is_maildir_message(name: str, data: bytes) -> bool:
    """Return whether a file in `cur` or `new` is a message, by name or content."""
    return is_maildir_name(name) or is_message_head(data[:HEAD_BYTES])


def _copy(reader: BinaryReader, handle: IO[bytes]) -> None:
    while chunk := reader.read(_COPY_BUFFER_BYTES):
        handle.write(chunk)
