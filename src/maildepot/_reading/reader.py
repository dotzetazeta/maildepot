"""Read the messages of any mail file, one at a time.

`SourceReader` turns a `Mailbox` of any kind (PST, OST, mbox, a directory
of `.eml` files or a maildir folder, on disk or inside an archive) into a
stream of `SourceItem` objects. Messages from mbox files stay quoted as they
were stored; all other messages are plain email bytes. An item that cannot be
read, such as one `.eml` file without permission, comes with an `error`, and
the reading goes on.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from collections.abc import Collection
from collections.abc import Iterable
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
from pathlib import Path

from crawler.archives import DEFAULT_EXTRACTION_LIMITS
from crawler.archives import ExtractionLimits

from maildepot._messages.emlx import parse_emlx
from maildepot._messages.mbox import BinaryReader
from maildepot._messages.mbox import iter_mbox
from maildepot._outlook.email import property_names
from maildepot._outlook.msg import read_msg
from maildepot._outlook.msg import require_olefile
from maildepot._outlook.pst import PstEntry
from maildepot._outlook.pst import PstFile
from maildepot._reading.apple_attachments import AppleAttachments
from maildepot._reading.checks import ItemCheck
from maildepot._reading.checks import MimeItem
from maildepot._reading.checks import check_item
from maildepot._reading.checks import check_mime_items
from maildepot._reading.checks import check_pst_item
from maildepot._reading.item import PstSelection
from maildepot._reading.item import SourceItem
from maildepot._reading.item import convert_pst_entry
from maildepot._reading.item import iter_pst_file_items
from maildepot._reading.unpacking import ArchiveSpool
from maildepot._reading.unpacking import MessageFile
from maildepot._reading.unpacking import is_maildir_message
from maildepot._reading.unpacking import iter_message_members
from maildepot._reading.workers import PstRange
from maildepot._reading.workers import WorkerPool
from maildepot._scan.directories import MAILDIR_SUBDIRECTORIES
from maildepot._scan.kinds import is_message_name
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind
from maildepot._scan.members import iter_members

__all__ = ["SourceItem", "SourceReader"]

logger = logging.getLogger(__name__)

# Starting worker processes takes about a second on Windows, so a small
# mail file is read without them.
MIN_SHARED_ITEMS = 500
MIN_SHARED_BYTES = 32 * 1024 * 1024
_BATCH_BYTES = 4 * 1024 * 1024
_BATCH_ITEMS = 1000
_STATUS_HEADER = re.compile(rb"^status:", re.IGNORECASE | re.MULTILINE)
_HEADER_END = re.compile(rb"\r?\n\r?\n")
# Maildir keeps the flags after ":2," (or "!2," on Windows); S means seen.
_MAILDIR_FLAGS = re.compile(r"[:!]2,([A-Za-z]*)$")


class SourceReader:
    """Read the items of mail files.

    A PST or OST file inside an archive needs random access, so it is copied
    to a temporary file first, after a free-space check, and removed after it
    was read. These files go to `temporary_dir`, or to a directory of their own.
    Tell `expect` which sources will be read, so that an archive with many
    mail files is unpacked once; `spool` shares what was unpacked with another
    reader. With
    `only_folders`, such as `{"Sent"}`, a PST or OST file yields only the
    items of those well-known top-level folders, and with `skip_folders` it
    leaves those out. `per_folder` reads at most that many items of each PST
    folder. With `headers_only`, PST and OST items get only their header block
    as `data`, without bodies and attachments, which is enough for addresses.
    `fallback_charset` reads 8-bit text of `.msg` files that names no charset.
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
        spool: ArchiveSpool | None = None,
        fallback_charset: str | None = None,
    ) -> None:
        self.fallback_charset = fallback_charset
        self.limits = limits
        self.spool = spool or ArchiveSpool(temporary_dir, limits)
        self.only_folders = only_folders
        self.skip_folders = skip_folders
        self.per_folder = per_folder
        self.headers_only = headers_only
        self._pool = WorkerPool(workers)

    def __enter__(self) -> SourceReader:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Stop the worker processes and remove the temporary files."""
        self._pool.close()
        self.spool.close()

    def expect(self, sources: Iterable[Mailbox]) -> None:
        """Tell which sources will be read, in any order."""
        self.spool.expect(sources)

    def release(self, source: Mailbox) -> None:
        """Remove what was unpacked for `source`; it will not be read again."""
        self.spool.release(source)

    def iter_items(self, source: Mailbox, *, start: int = 0) -> Iterator[SourceItem]:
        """Yield every item of `source`, in the order it is stored.

        Items numbered `start` or lower are skipped, which resumes a source
        read that far before; skipped PST items are not even read. Raises
        `OSError` for a source with an `error`.
        """
        if source.error is not None:
            raise OSError(source.error)
        if source.is_pst and source.member is None:
            yield from self._iter_pst_items(source.path, source, start)
        elif source.is_pst:
            yield from self._iter_member_items(source, start)
        else:
            for item in self._iter_mime_items(source):
                if item.number > start:
                    yield item

    def iter_other_items(self, source: Mailbox) -> Iterator[SourceItem]:
        """Yield the items of an Outlook source that are not email.

        The email of a PST or OST file is not converted, which saves most of
        the time.
        """
        if source.error is not None:
            raise OSError(source.error)
        if not source.is_pst:
            items = self._iter_mime_items(source)
        elif source.member is None:
            items = self._iter_pst_items(source.path, source, 0, with_mail=False)
        else:
            items = self._iter_member_items(source, 0, with_mail=False)
        for item in items:
            if not item.is_mail:
                yield item

    def folder_counts(self, source: Mailbox) -> list[tuple[tuple[str, ...], int]]:
        """Return the folders of a PST or OST source and their item counts.

        Only the folder table is read. A file in an archive is unpacked first.
        """
        if source.error is not None:
            raise OSError(source.error)
        if not source.is_pst:
            raise ValueError(f"not a PST or OST file: {source.location}")
        if source.member is None:
            with PstFile(source.path) as pst_file:
                return pst_file.folder_counts()
        with self._member_file(source) as copy, PstFile(copy) as pst_file:
            return pst_file.folder_counts()

    def _iter_mime_items(self, source: Mailbox) -> Iterator[SourceItem]:
        if source.kind is MailboxKind.EML:
            yield from _numbered(self._iter_eml_items(source))
        elif source.kind is MailboxKind.EMLX:
            yield from _numbered(self._iter_emlx_items(source))
        elif source.kind is MailboxKind.MSG:
            yield from self._iter_msg_items(source)
        elif source.kind is MailboxKind.MAILDIR:
            yield from _numbered(self._iter_maildir_items(source))
        elif source.member is None:
            with Path(source.path).open("rb") as stream:
                yield from _iter_mbox_items(stream, source)
        else:
            yield from self._iter_member_items(source, 0)

    def _iter_member_items(
        self, source: Mailbox, start: int, *, with_mail: bool = True
    ) -> Iterator[SourceItem]:
        if source.is_pst:
            with self._member_file(source) as copy:
                yield from self._iter_pst_items(
                    copy, source, start, with_mail=with_mail
                )
            return
        spooled = self.spool.open(source)
        if spooled is not None:
            with spooled.path.open("rb") as stream:
                yield from _iter_mbox_items(stream, source)
            if spooled.error is not None:
                raise spooled.error
            return
        only = [source.member or ""]
        members = iter_members(source.path, limits=self.limits, only=only)
        for member, reader in members:
            if member.name == source.member and reader is not None:
                yield from _iter_mbox_items(reader, source)
                return
        raise FileNotFoundError(f"member not found: {source.location}")

    @contextmanager
    def _member_file(self, source: Mailbox) -> Iterator[Path]:
        """Give a temporary copy of a PST or OST file inside an archive."""
        spooled = self.spool.open(source)
        if spooled is not None:
            if spooled.error is not None:
                raise spooled.error
            yield spooled.path
            return
        only = [source.member or ""]
        members = iter_members(source.path, limits=self.limits, only=only)
        for member, reader in members:
            if member.name != source.member or reader is None:
                continue
            copy = self.spool.copy(reader, member.size, source.location)
            try:
                yield copy
            finally:
                # Windows does not delete a file that a worker has open.
                self._pool.close()
                copy.unlink(missing_ok=True)
            return
        raise FileNotFoundError(f"member not found: {source.location}")

    def _iter_pst_items(
        self,
        path: str | os.PathLike[str],
        source: Mailbox,
        start: int,
        *,
        with_mail: bool = True,
    ) -> Iterator[SourceItem]:
        selection = PstSelection(
            only_folders=self.only_folders,
            skip_folders=self.skip_folders,
            per_folder=self.per_folder,
            headers_only=self.headers_only,
            with_mail=with_mail,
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
            last = pst_file.count_entries()
            if self._is_worth_sharing(source, last - start):
                items = self._pool.read_items(
                    PstRange(os.fspath(path), source, selection, start, last)
                )
            else:
                items = iter_pst_file_items(pst_file, source, selection, start)
            for item in items:
                item.size_share = share
                item.store_name = store_name
                item.names = names
                yield item
            if not self.only_folders and not self.skip_folders:
                for folder, problem in pst_file.problems:
                    # It has the last number, so that a resumed run skips no item.
                    yield SourceItem(
                        folder, None, pst_file.count_entries(), error=problem
                    )

    def _is_worth_sharing(self, source: Mailbox, items: int) -> bool:
        """Return whether a PST file is large enough to start processes for."""
        if not self._pool.is_parallel:
            return False
        return items > MIN_SHARED_ITEMS or (source.size or 0) > MIN_SHARED_BYTES

    def iter_checks(
        self,
        source: Mailbox,
        is_known: Callable[[bytes], bool],
        *,
        fallback_charset: str | None = None,
    ) -> Iterator[ItemCheck]:
        """Yield which email each item of `source` is, in no fixed order.

        An Outlook item is converted to an email only when `is_known` does not
        know it by its Message-ID and attachments.
        """
        if source.error is not None:
            raise OSError(source.error)
        if not source.is_pst:
            yield from self._iter_mime_checks(source, fallback_charset)
        elif source.member is None:
            yield from self._iter_pst_checks(
                source.path, source, is_known, fallback_charset
            )
        else:
            with self._member_file(source) as copy:
                yield from self._iter_pst_checks(
                    copy, source, is_known, fallback_charset
                )

    def _iter_mime_checks(
        self, source: Mailbox, fallback_charset: str | None
    ) -> Iterator[ItemCheck]:
        batches = _mime_batches(self._iter_mime_items(source))
        if self._pool.is_parallel and (source.size or 0) > MIN_SHARED_BYTES:
            yield from self._pool.check_mime(batches, fallback_charset)
            return
        for batch in batches:
            yield from check_mime_items(batch, fallback_charset)

    def _iter_pst_checks(
        self,
        path: str | os.PathLike[str],
        source: Mailbox,
        is_known: Callable[[bytes], bool],
        fallback_charset: str | None,
    ) -> Iterator[ItemCheck]:
        with PstFile(path) as pst_file:
            last = pst_file.count_entries()
            share = (source.size or 0) // max(1, last)
            if self._is_worth_sharing(source, last):
                checks = self._pool.check_items(
                    PstRange(
                        os.fspath(path),
                        source,
                        PstSelection(),
                        0,
                        last,
                        fallback_charset,
                    )
                )
            else:
                checks = _pst_checks(pst_file, source, fallback_charset)
            for check in checks:
                fingerprint = check.fingerprint
                if check.is_quick and fingerprint and not is_known(fingerprint):
                    check = _full_check(
                        pst_file, source, check.number, fallback_charset
                    )
                yield replace(check, size_share=share)
            for _folder, problem in pst_file.problems:
                yield ItemCheck(last, error=problem)

    def _iter_eml_items(self, source: Mailbox) -> Iterator[SourceItem]:
        for found in self._iter_message_files(source):
            if found.error is not None:
                yield SourceItem(source.folder_path, None, 0, error=found.error)
            elif found.data.startswith(b"From "):
                yield from _iter_exported_items(found.data, source)
            else:
                yield SourceItem(
                    source.folder_path,
                    None,
                    0,
                    data=found.data,
                    size_share=len(found.data),
                )

    def _iter_emlx_items(self, source: Mailbox) -> Iterator[SourceItem]:
        for found in self._iter_message_files(source):
            yield _emlx_item(source, found)

    def _iter_msg_items(self, source: Mailbox) -> Iterator[SourceItem]:
        require_olefile()
        for number, found in enumerate(self._iter_message_files(source), start=1):
            entry = PstEntry(source.folder_path, None, number, None, found.error)
            names = None
            if found.error is None:
                try:
                    entry.message, names = read_msg(
                        found.data, fallback_charset=self.fallback_charset
                    )
                except ValueError as exc:
                    entry.error = f"{found.name} cannot be read: {exc}"
            item = convert_pst_entry(entry, source, headers_only=self.headers_only)
            item.names = names
            if entry.message is not None and entry.message.properties.missing:
                lost = ", ".join(property_names(entry.message.properties.missing))
                item.issues.append(f"{found.name} is incomplete: missing {lost}")
            item.size_share = found.size
            yield item

    def _iter_maildir_items(self, source: Mailbox) -> Iterator[SourceItem]:
        for found in self._iter_message_files(source):
            yield SourceItem(
                source.folder_path,
                None,
                0,
                data=_with_status(found.name, found.data),
                error=found.error,
                size_share=len(found.data),
            )

    def _iter_message_files(self, source: Mailbox) -> Iterator[MessageFile]:
        """Yield the message files of a directory source."""
        if source.member is not None:
            spooled = self.spool.open(source)
            yield from iter_message_members(source, spooled, self.limits)
        elif source.kind is MailboxKind.MAILDIR:
            for subdirectory in MAILDIR_SUBDIRECTORIES:
                directory = Path(source.path) / subdirectory
                # A program may leave out the directory that would be empty.
                if directory.is_dir():
                    yield from _iter_message_paths(directory, source.kind)
        else:
            yield from _iter_message_paths(Path(source.path), source.kind)


def _pst_checks(
    pst_file: PstFile, source: Mailbox, fallback_charset: str | None
) -> Iterator[ItemCheck]:
    for entry in pst_file.iter_entries():
        yield check_pst_item(entry, source, fallback_charset)


def _full_check(
    pst_file: PstFile, source: Mailbox, number: int, fallback_charset: str | None
) -> ItemCheck:
    """Convert one item to an email and return the check of that."""
    items = iter_pst_file_items(pst_file, source, PstSelection(), number - 1, number)
    for item in items:
        return check_item(item, fallback_charset)
    return ItemCheck(number, error="cannot be read again")


def _mime_batches(items: Iterator[SourceItem]) -> Iterator[list[MimeItem]]:
    """Group emails into lists of a few megabytes, for one worker each."""
    batch: list[MimeItem] = []
    size = 0
    for item in items:
        if not item.is_mail:
            continue
        batch.append(
            MimeItem(
                item.number, item.data, item.is_quoted, item.size_share, item.error
            )
        )
        size += len(item.data)
        if size >= _BATCH_BYTES or len(batch) >= _BATCH_ITEMS:
            yield batch
            batch = []
            size = 0
    if batch:
        yield batch


def _iter_message_paths(directory: Path, kind: MailboxKind) -> Iterator[MessageFile]:
    is_maildir = kind is MailboxKind.MAILDIR
    for path in sorted(directory.iterdir()):
        if not path.is_file():
            continue
        if not is_maildir and not is_message_name(path.name, kind):
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            reason = f"{path.name} cannot be read: {exc.strerror or exc}"
            logger.warning("%s: %s", directory, reason)
            yield MessageFile(path.name, error=reason)
            continue
        if not is_maildir or is_maildir_message(path.name, data):
            yield MessageFile(path.name, data)


def _iter_exported_items(data: bytes, source: Mailbox) -> Iterator[SourceItem]:
    """Yield the email of an `.eml` file that starts with an mbox separator line.

    Some programs write that line before a single email. An email folder that is
    called `something.eml` starts the same way, but holds several.
    """
    items = list(_iter_mbox_items(BytesIO(data), source))
    if len(items) != 1:
        yield from items
        return
    yield SourceItem(
        source.folder_path, None, 0, data=_strip_from_line(data), size_share=len(data)
    )


def _iter_mbox_items(stream: BinaryReader, source: Mailbox) -> Iterator[SourceItem]:
    for number, message in enumerate(iter_mbox(stream), start=1):
        yield SourceItem(
            folder=source.folder_path,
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


def _emlx_item(source: Mailbox, found: MessageFile) -> SourceItem:
    item = SourceItem(
        source.folder_path, None, 0, error=found.error, size_share=found.size
    )
    if found.error is not None:
        return item
    try:
        find = None
        if source.member is None:
            find = AppleAttachments(Path(source.path) / found.name).find
        message = parse_emlx(found.data, find)
    except ValueError as exc:
        item.error = f"{found.name} cannot be read: {exc}"
        return item
    item.data = message.data
    if message.missing:
        item.issues.append(
            f"attachments of {found.name} are not in the email, because Apple Mail"
            f" keeps them in other files{_why_not_found(source)}:"
            f" {', '.join(message.missing)}"
        )
    return item


def _why_not_found(source: Mailbox) -> str:
    if source.member is not None:
        return ", which are only read when the archive is unpacked"
    return " that were not found"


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
