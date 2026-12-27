"""Find PST, OST and mbox files in a directory tree and inside archives.

Mailbox files are recognized by their content, not by their extension:
Thunderbird keeps its mbox files without one (`Inbox`, next to `Inbox.msf`).
Members of archives are read as streams within crawler's
extraction limits; nothing is unpacked to disk while searching.

What may hold mail but cannot be read, such as a damaged archive, an Outlook
file whose start is damaged or a folder without permission, is returned too,
with an `error`, so that no result looks complete when it is not.
"""

from __future__ import annotations

import errno
import logging
import os
import stat
from collections.abc import Iterable
from collections.abc import Iterator
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from crawler.archives import ExtractionLimits
from crawler.archives import is_archive_name
from crawler.tools import ProgressMeter
from crawler.tools import normalize_path

from maildepot._common.values import PathLike
from maildepot._common.values import full_path
from maildepot._scan.archives import archive_sources
from maildepot._scan.choice import SourceChoice
from maildepot._scan.directories import DirectoryGroups
from maildepot._scan.files import add_unreadable
from maildepot._scan.files import failed_source
from maildepot._scan.files import file_size
from maildepot._scan.files import file_source
from maildepot._scan.files import read_head
from maildepot._scan.kinds import is_archive
from maildepot._scan.limits import ARCHIVE_LIMITS
from maildepot._scan.mailbox import AccountMap
from maildepot._scan.mailbox import Mailbox

__all__ = [
    "find_sources",
]

logger = logging.getLogger(__name__)

_WINDOWS_REPARSE_POINT = 0x400
# ERROR_CANT_RESOLVE_FILENAME, for which `errno` says only EINVAL.
_WINDOWS_CANNOT_RESOLVE = 1921


def find_sources(
    roots: PathLike | Iterable[PathLike],
    *,
    include_archives: bool = True,
    account_map: AccountMap | None = None,
    limits: ExtractionLimits | None = None,
    not_opened: list[str] | None = None,
    choice: SourceChoice | None = None,
    progress: ProgressMeter | None = None,
) -> list[Mailbox]:
    """Return every mail file below `roots`, in location order.

    Each root is a directory or a single file, and one root may be given
    alone. PST, OST and mbox files are found by content. Every directory with
    `.eml` files becomes one EML source, and so do those with `.emlx` and
    `.msg` files and every maildir folder. Mail files inside zip, tar.gz and gz
    archives, and `.7z` with py7zr, are found too, unless `include_archives` is
    false. Archives inside archives, and of other formats such as `.rar`, are not
    opened;
    they are added to `not_opened`. What
    may be mail but cannot be read is returned with an `error` (see
    `Mailbox`). `choice` leaves files out; an excluded directory is not entered.
    Accounts are guessed from the path (see `Mailbox`) and then
    overridden by `account_map`. `progress` is advanced by one per file looked
    at.
    """
    active_limits = limits if limits is not None else ARCHIVE_LIMITS
    sources: list[Mailbox] = []
    directories = DirectoryGroups()
    unopened = not_opened if not_opened is not None else []
    chosen = choice if choice is not None else SourceChoice()
    if isinstance(roots, (str, os.PathLike)):
        roots = [roots]
    for path, size in _iter_files(roots, sources, chosen):
        if progress is not None:
            progress.advance()
        if directories.add(None, path, size):
            continue
        head = read_head(path, sources)
        if head is None:
            continue
        if directories.add(None, path, size, head):
            continue
        source = file_source(path, None, head, size)
        if source is not None and source.error is None:
            sources.append(source)
        elif include_archives and is_archive_name(path):
            sources.extend(archive_sources(path, active_limits, directories, unopened))
        elif source is not None:
            sources.append(source)
        elif include_archives and is_archive(path):
            unopened.append(path)
    sources.extend(directories.sources())
    sources = [source for source in sources if chosen.keeps(source)]
    sources.sort(key=_location_key)
    if account_map is not None:
        sources = _apply_account_map(sources, account_map)
    return sources


def _iter_files(
    roots: Iterable[PathLike], sources: list[Mailbox], choice: SourceChoice
) -> Iterator[tuple[str, int]]:
    """Yield the path and size of every file below `roots`, sorted per root.

    A directory that cannot be listed is added to `sources` with its error.
    """
    for root in roots:
        start = full_path(root).as_posix()
        if Path(start).is_file():
            yield start, file_size(start)
            continue
        if not Path(start).is_dir():
            raise FileNotFoundError(f"not found: {start}")
        for path in [start, *sorted(_iter_below(start, choice))]:
            try:
                status = Path(path).stat()
            except OSError as exc:
                if _is_broken_link(path, exc):
                    logger.debug("%s: a link to something that is gone", path)
                else:
                    add_unreadable(path, exc, sources)
                continue
            if not stat.S_ISDIR(status.st_mode):
                yield path, status.st_size
                continue
            error = _listing_error(path)
            if error is not None:
                logger.warning("cannot read %s: %s", path, error)
                sources.append(failed_source(path, f"cannot be listed: {error}"))


def _iter_below(start: str, choice: SourceChoice) -> Iterator[str]:
    """Yield every file and directory below `start`; linked directories are not.

    A directory that cannot be listed is yielded all the same: `_iter_files`
    finds out why.
    """
    pending = [start]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    path = normalize_path(entry.path)
                    if choice.excludes(path):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    elif _leads_to_directory(entry):
                        continue
                    yield path
        except OSError as exc:
            logger.debug("not listed: %s", exc)


def _leads_to_directory(entry: os.DirEntry[str]) -> bool:
    if not entry.is_symlink():
        return False
    try:
        return entry.is_dir()
    except OSError:
        # Such as a link to itself: `_iter_files` finds out.
        return False


def _is_broken_link(path: str, exc: OSError) -> bool:
    """Return whether a link leads nowhere, so that no mail can be behind it."""
    leads_nowhere = exc.errno in (errno.ENOENT, errno.ELOOP)
    if getattr(exc, "winerror", None) == _WINDOWS_CANNOT_RESOLVE:
        # What Windows says of a link to itself.
        leads_nowhere = True
    return leads_nowhere and Path(path).is_symlink()


def _listing_error(directory: str) -> str | None:
    """Return why a directory cannot be listed, or `None` if it can."""
    try:
        with os.scandir(directory):
            return None
    except OSError as exc:
        # Windows keeps links such as "Application Data" that nobody may list;
        # what they point at is found under its own name.
        attributes = getattr(os.lstat(directory), "st_file_attributes", 0)
        if attributes & _WINDOWS_REPARSE_POINT:
            return None
        return exc.strerror or str(exc)


def _apply_account_map(
    sources: Sequence[Mailbox], account_map: AccountMap
) -> list[Mailbox]:
    mapped: list[Mailbox] = []
    for source in sources:
        account = account_map.account_for(source.location)
        if account is None:
            mapped.append(source)
        else:
            mapped.append(replace(source, account=account, named=True))
    return mapped


def _location_key(source: Mailbox) -> str:
    return source.location
