"""Look inside mail files before using them: their folders, and what they hold.

`probe_sources` returns, for each mail file, its folder tree with the number
of items in each folder. For a PST or OST file the tree and the numbers come
from the folder table, without reading a message. An mbox file, a directory
of `.eml` files or a maildir folder is read to count its messages. With
`stats`, every message header is read too, for the unread count, the size
and the oldest and newest date of each folder.
"""

from __future__ import annotations

import datetime
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from crawler.tools import ProgressMeter

from maildepot._messages.headers import is_unread
from maildepot._messages.headers import message_date
from maildepot._messages.headers import parse_headers
from maildepot._reading.reader import SourceReader
from maildepot._scan.copies import with_originals
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox

__all__ = ["FolderStats", "MailboxProbe", "probe_sources"]

PR_MESSAGE_SIZE = 0x0E08


@dataclass
class FolderStats:
    """One folder of a mail file.

    `items` counts everything the folder holds. With stats, `messages`
    counts the emails among them and `other` the contacts, appointments and
    other Outlook items, `unread` the unread emails, `size` their bytes,
    `oldest` and `newest` their dates, and `errors` the items that could not
    be read; without stats these stay 0 or `None`.
    """

    path: tuple[str, ...]
    items: int = 0
    messages: int = 0
    other: int = 0
    unread: int = 0
    size: int = 0
    oldest: datetime.datetime | None = None
    newest: datetime.datetime | None = None
    errors: int = 0

    def add(self, other: FolderStats) -> None:
        """Add the counts of `other` to these."""
        self.items += other.items
        self.messages += other.messages
        self.other += other.other
        self.unread += other.unread
        self.size += other.size
        self.errors += other.errors
        self.add_date(other.oldest)
        self.add_date(other.newest)

    def add_date(self, moment: datetime.datetime | None) -> None:
        """Widen the date range to include `moment`."""
        if moment is None:
            return
        if self.oldest is None or moment < self.oldest:
            self.oldest = moment
        if self.newest is None or moment > self.newest:
            self.newest = moment


@dataclass
class MailboxProbe:
    """What one mail file holds: its folders in tree order, or why it failed."""

    source: Mailbox
    folders: list[FolderStats] = field(default_factory=list)
    has_stats: bool = False
    error: str | None = None

    def total(self) -> FolderStats:
        """Return the sums over every folder, with an empty path."""
        total = FolderStats(())
        for folder in self.folders:
            total.add(folder)
        return total


def probe_sources(
    sources: Sequence[Mailbox],
    *,
    stats: bool = False,
    temporary_dir: Path | None = None,
    progress: ProgressMeter | None = None,
) -> list[MailboxProbe]:
    """Return the folders of each source, with stats if asked for.

    Copies of other sources (`copy_of`) are left out. A PST or OST file in an
    archive is unpacked first, to `temporary_dir` or a directory of its own. A
    source that cannot be read gets an `error` instead of folders.
    """
    probes: list[MailboxProbe] = []
    wanted: list[Mailbox] = []
    for source in with_originals(sources):
        if source.copy_of is None:
            wanted.append(source)
    with SourceReader(temporary_dir=temporary_dir, headers_only=True) as reader:
        reader.expect(wanted)
        for source in wanted:
            probe = MailboxProbe(source, has_stats=stats)
            try:
                probe.folders = _probe_source(source, stats, reader, progress)
            except SOURCE_ERRORS as exc:
                probe.error = str(exc)
            reader.release(source)
            probes.append(probe)
    return probes


def _probe_source(
    source: Mailbox,
    stats: bool,
    reader: SourceReader,
    progress: ProgressMeter | None,
) -> list[FolderStats]:
    folders: dict[tuple[str, ...], FolderStats] = {}
    if source.is_pst:
        for path, count in reader.folder_counts(source):
            folders[path] = FolderStats(path, items=count)
        if not stats:
            if progress is not None:
                progress.advance(_total_items(folders))
            return list(folders.values())
    counting = not source.is_pst
    for item in reader.iter_items(source):
        folder = folders.get(item.folder)
        if folder is None:
            folder = FolderStats(item.folder)
            folders[item.folder] = folder
        if counting:
            folder.items += 1
        if progress is not None:
            progress.advance()
        if stats:
            _count_item(folder, item.error, item.is_mail, item.data, item.message)
    return list(folders.values())


def _count_item(
    folder: FolderStats,
    error: str | None,
    is_mail: bool,
    data: bytes,
    message: object,
) -> None:
    if error is not None:
        folder.errors += 1
        return
    if not is_mail:
        folder.other += 1
        return
    folder.messages += 1
    headers = parse_headers(data)
    if is_unread(headers):
        folder.unread += 1
    folder.size += _message_size(data, message)
    folder.add_date(message_date(headers))


def _message_size(data: bytes, message: object) -> int:
    """Return the size Outlook stores for a PST item, else the email's size."""
    properties = getattr(message, "properties", None)
    if properties is not None:
        size = properties.integer(PR_MESSAGE_SIZE)
        if size:
            return int(size)
    return len(data)


def _total_items(folders: dict[tuple[str, ...], FolderStats]) -> int:
    total = 0
    for folder in folders.values():
        total += folder.items
    return total
