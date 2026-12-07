"""Read the messages of any mailbox source, one at a time.

`SourceReader` turns a `MailboxSource` of any kind (PST, OST, mbox, a directory
of `.eml` files or a maildir folder, on disk or inside an archive) into a
stream of `SourceItem` objects. Messages from mbox files stay quoted as they
were stored; all other messages are plain email bytes.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from collections.abc import Collection
from collections.abc import Iterator
from pathlib import Path

from crawler import DEFAULT_EXTRACTION_LIMITS
from crawler import ExtractionLimits
from crawler import iter_archive_members

from maildepot._mbox import BinaryReader
from maildepot._mbox import iter_mbox
from maildepot._parallel import iter_parallel_items
from maildepot._pst import PstFile
from maildepot._source_item import PstSelection
from maildepot._source_item import SourceItem
from maildepot._source_item import iter_pst_file_items
from maildepot._sources import MAILDIR_SUBDIRECTORIES
from maildepot._sources import MailboxKind
from maildepot._sources import MailboxSource
from maildepot._sources import is_eml_name
from maildepot._sources import is_maildir_name

__all__ = ["SourceItem", "SourceReader"]

logger = logging.getLogger(__name__)

_FREE_SPACE_MARGIN_BYTES = 256 * 1024 * 1024
_COPY_BUFFER_BYTES = 1024 * 1024
_STATUS_HEADER = re.compile(rb"^status:", re.IGNORECASE | re.MULTILINE)
_HEADER_END = re.compile(rb"\r?\n\r?\n")
# Maildir keeps the flags after ":2," (or "!2," on Windows); S means seen.
_MAILDIR_FLAGS = re.compile(r"[:!]2,([A-Za-z]*)$")


class SourceReader:
    """Read the items of mailbox sources.

    A PST or OST file inside an archive needs random access, so it is copied
    to `temporary_dir` first, after a free-space check, and removed after it
    was read. Without a `temporary_dir` such a file raises `OSError`. With
    `only_folders`, such as `{"Sent"}`, a PST or OST file yields only the
    items of those well-known top-level folders, and with `skip_folders` it
    leaves those out. `per_folder` reads at most that many items of each PST
    folder. With `headers_only`, PST and OST items get only their header block
    as `data`, without bodies and attachments, which is enough for addresses.
    With `workers` above 1, a PST or OST file is read by that many processes
    at once; the items still come in their stored order.
    """

    def __init__(
        self,
        *,
        limits: ExtractionLimits = DEFAULT_EXTRACTION_LIMITS,
        temporary_dir: Path | None = None,
        only_folders: Collection[str] | None = None,
        skip_folders: Collection[str] | None = None,
        per_folder: int | None = None,
        headers_only: bool = False,
        workers: int = 1,
    ) -> None:
        self.limits = limits
        self.temporary_dir = temporary_dir
        self.only_folders = only_folders
        self.skip_folders = skip_folders
        self.per_folder = per_folder
        self.headers_only = headers_only
        self.workers = max(1, workers)

    def iter_items(
        self, source: MailboxSource, *, start: int = 0
    ) -> Iterator[SourceItem]:
        """Yield every item of `source`, in the order it is stored.

        Items numbered `start` or lower are skipped, which resumes a source
        read that far before; skipped PST items are not even read.
        """
        if source.is_pst and source.member is None:
            yield from self._iter_pst_items(source.path, source, start)
        elif source.is_pst:
            yield from self._iter_member_items(source, start)
        else:
            for item in self._iter_mime_items(source):
                if item.number > start:
                    yield item

    def folder_counts(self, source: MailboxSource) -> list[tuple[tuple[str, ...], int]]:
        """Return the folders of a PST or OST source and their item counts.

        Only the folder table is read. A file in an archive is unpacked to
        `temporary_dir` first.
        """
        if not source.is_pst:
            raise ValueError(f"not a PST or OST file: {source.location}")
        if source.member is None:
            with PstFile(source.path) as pst_file:
                return pst_file.folder_counts()
        for member, reader in iter_archive_members(source.path, limits=self.limits):
            if member.name != source.member or reader is None:
                continue
            copy = self._temporary_copy(reader, member.size, source)
            try:
                with PstFile(copy) as pst_file:
                    return pst_file.folder_counts()
            finally:
                copy.unlink(missing_ok=True)
        raise FileNotFoundError(f"member not found: {source.location}")

    def _iter_mime_items(self, source: MailboxSource) -> Iterator[SourceItem]:
        if source.kind is MailboxKind.EML:
            yield from _numbered(self._iter_eml_items(source))
        elif source.kind is MailboxKind.MAILDIR:
            yield from _numbered(self._iter_maildir_items(source))
        elif source.member is None:
            with Path(source.path).open("rb") as stream:
                yield from _iter_mbox_items(stream, source)
        else:
            yield from self._iter_member_items(source, 0)

    def _iter_member_items(
        self, source: MailboxSource, start: int
    ) -> Iterator[SourceItem]:
        for member, reader in iter_archive_members(source.path, limits=self.limits):
            if member.name != source.member or reader is None:
                continue
            if not source.is_pst:
                yield from _iter_mbox_items(reader, source)
                return
            copy = self._temporary_copy(reader, member.size, source)
            try:
                yield from self._iter_pst_items(copy, source, start)
            finally:
                copy.unlink(missing_ok=True)
            return
        raise FileNotFoundError(f"member not found: {source.location}")

    def _iter_pst_items(
        self, path: str | os.PathLike[str], source: MailboxSource, start: int
    ) -> Iterator[SourceItem]:
        selection = PstSelection(
            only_folders=self.only_folders,
            skip_folders=self.skip_folders,
            per_folder=self.per_folder,
            headers_only=self.headers_only,
        )
        with PstFile(path) as pst_file:
            total = pst_file.count_entries(
                only_folders=self.only_folders,
                skip_folders=self.skip_folders,
                per_folder=self.per_folder,
            )
            share = (source.size or 0) // max(1, total)
            store_name = pst_file.display_name
            names = pst_file.named_properties
            if self.workers > 1:
                last = pst_file.count_entries()
                items = iter_parallel_items(
                    os.fspath(path), source, selection, self.workers, start, last
                )
            else:
                items = iter_pst_file_items(pst_file, source, selection, start)
            for item in items:
                item.size_share = share
                item.store_name = store_name
                item.names = names
                yield item

    def _iter_eml_items(self, source: MailboxSource) -> Iterator[SourceItem]:
        for _name, data in self._iter_directory_files(source, ("",)):
            yield SourceItem(
                source.folder,
                None,
                0,
                data=_strip_from_line(data),
                size_share=len(data),
            )

    def _iter_maildir_items(self, source: MailboxSource) -> Iterator[SourceItem]:
        for name, data in self._iter_directory_files(source, MAILDIR_SUBDIRECTORIES):
            yield SourceItem(
                source.folder,
                None,
                0,
                data=_with_status(name, data),
                size_share=len(data),
            )

    def _iter_directory_files(
        self, source: MailboxSource, subdirectories: tuple[str, ...]
    ) -> Iterator[tuple[str, bytes]]:
        """Yield `(name, bytes)` of the message files of a directory source."""
        is_maildir = source.kind is MailboxKind.MAILDIR
        if source.member is None:
            for subdirectory in subdirectories:
                directory = Path(source.path) / subdirectory
                for path in sorted(directory.iterdir()):
                    if path.is_file() and _is_message_name(path.name, is_maildir):
                        yield path.name, path.read_bytes()
            return
        prefix = source.member
        parents: set[str] = set()
        for subdirectory in subdirectories:
            parents.add(f"{prefix}{subdirectory}".rstrip("/"))
        for member, reader in iter_archive_members(source.path, limits=self.limits):
            if reader is None:
                continue
            parent, _separator, name = member.name.rstrip("/").rpartition("/")
            if parent in parents and _is_message_name(name, is_maildir):
                yield name, reader.read()

    def _temporary_copy(
        self, reader: BinaryReader, size: int | None, source: MailboxSource
    ) -> Path:
        if self.temporary_dir is None:
            raise OSError(f"no place to unpack {source.location}")
        self.temporary_dir.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(self.temporary_dir).free
        needed = (size or 0) + _FREE_SPACE_MARGIN_BYTES
        if free < needed:
            raise OSError(
                f"not enough free space to unpack {source.location}:"
                f" {needed:,} bytes needed, {free:,} free"
            )
        target = self.temporary_dir / f"source-{os.getpid()}-{id(source)}.pst"
        with target.open("wb") as handle:
            while chunk := reader.read(_COPY_BUFFER_BYTES):
                handle.write(chunk)
        return target


def _iter_mbox_items(
    stream: BinaryReader, source: MailboxSource
) -> Iterator[SourceItem]:
    for number, message in enumerate(iter_mbox(stream), start=1):
        yield SourceItem(
            folder=source.folder,
            role=None,
            number=number,
            data=message.data,
            is_quoted=True,
            from_line=message.from_line,
            size_share=len(message.from_line) + len(message.data) + 2,
        )


def _numbered(items: Iterator[SourceItem]) -> Iterator[SourceItem]:
    for number, item in enumerate(items, start=1):
        item.number = number
        yield item


def _is_message_name(name: str, is_maildir: bool) -> bool:
    if is_maildir:
        return is_maildir_name(name)
    return is_eml_name(name)


def _strip_from_line(data: bytes) -> bytes:
    """Remove an mbox separator line that some programs put before an .eml file."""
    if not data.startswith(b"From "):
        return data
    end = data.find(b"\n")
    if end == -1:
        return data
    return data[end + 1 :]


def _with_status(name: str, data: bytes) -> bytes:
    """Return a maildir message with its seen flag as a `Status` header.

    The header is added only when the message has none, so that mail programs
    show it read or unread as the maildir did.
    """
    match = _MAILDIR_FLAGS.search(name)
    if match is None:
        return data
    header_end = _HEADER_END.search(data)
    headers = data if header_end is None else data[: header_end.start()]
    if _STATUS_HEADER.search(headers):
        return data
    if "S" in match.group(1):
        status = b"Status: RO\n"
    else:
        status = b"Status: O\n"
    if b"\r\n" in data[:1024]:
        status = status.replace(b"\n", b"\r\n")
    return status + data
