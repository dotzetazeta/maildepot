"""Copy or move the mail files that were found into one directory.

The files of a disk have the same few names: `Inbox`, `outlook.pst`,
`archive.pst`. Below the new directory they keep the directories they were in,
or, with `flat`, they get numbers. Nothing is ever written over another file, and
`mail-files.csv` lists where each file came from.
"""

from __future__ import annotations

import csv
import datetime
import logging
import os
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import IO

from crawler.names import safe_filename
from crawler.tools import normalize_path

from maildepot._common.progress import ByteCounter
from maildepot._common.progress import reading_meter
from maildepot._exceptions import ConfigError
from maildepot._exceptions import DestinationError
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.parts import MailParts
from maildepot._scan.parts import parts_of
from maildepot._scan.transfer import copy_file
from maildepot._scan.transfer import is_same_file
from maildepot._scan.transfer import move_file
from maildepot._scan.transfer import numbered
from maildepot._scan.tree import home_of

__all__ = ["CollectReport", "Collector", "collect_files"]

logger = logging.getLogger(__name__)

MANIFEST_NAME = "mail-files.csv"
_MANIFEST_COLUMNS = ("file", "origin", "action", "kind", "size", "sha256", "time")
_FREE_SPACE_MARGIN_BYTES = 256 * 1024 * 1024
# What Windows reports for a file that another program has open.
_WINDOWS_IN_USE = (32, 33)


@dataclass
class CollectReport:
    """What `collect_files` did.

    `placed` maps the path of each file taken to its new path. `present` does the
    same for files that were there already with the same content, `copies` maps a
    copy that was left out to the file it is a copy of, `homes` has the mail homes
    that were left alone, and `failed` the reason for each file not taken.
    `directories` maps a directory of emails to its new path and the number of files
    taken from it; `placed` has these files too.
    """

    placed: dict[str, Path] = field(default_factory=dict)
    present: dict[str, Path] = field(default_factory=dict)
    copies: dict[str, str] = field(default_factory=dict)
    homes: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    directories: dict[str, tuple[Path, int]] = field(default_factory=dict)
    size: int = 0


def collect_files(
    sources: Sequence[Mailbox],
    roots: Sequence[Path],
    directory: Path,
    *,
    move: bool = False,
    flat: bool = False,
    dry_run: bool = False,
    show_progress: bool = False,
) -> CollectReport:
    """Copy or move the files of `sources`, found below `roots`, to `directory`.

    Copies of another file, files that cannot be read and the files of a mail home
    stay where they are. An archive with mail in it is taken as it is. Raises
    `DestinationError` if `directory` cannot take the files, before any is moved.
    """
    target = directory.expanduser().resolve()
    _check_target(target, roots)
    report = CollectReport()
    parts = _wanted(sources, target, report)
    collector = Collector(target, roots, report, move=move, flat=flat, dry_run=dry_run)
    if not dry_run:
        _check_space(parts, target, move=move)
    label = "Moving" if move else "Copying"
    sizes = [_size_of(part) for part in parts]
    with collector, reading_meter(label, sizes, enabled=show_progress) as counter:
        for part in parts:
            collector.add(part, counter)
    return report


def _size_of(parts: MailParts) -> int:
    total = 0
    for path in parts.files:
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total


def _check_target(target: Path, roots: Sequence[Path]) -> None:
    if target.exists() and not target.is_dir():
        raise DestinationError(f"not a directory: {target}")
    home = home_of(target)
    if home is not None:
        raise DestinationError(
            f"{home} is a mail home; choose another directory, and use merge to add"
            " mail to a mail home"
        )
    for root in roots:
        if root.expanduser().resolve() == target:
            raise ConfigError(f"the files are in {target} already; choose another")


def _wanted(
    sources: Sequence[Mailbox], target: Path, report: CollectReport
) -> list[MailParts]:
    """Return what to take, and note in `report` what stays."""
    parts: list[MailParts] = []
    homes: dict[Path, Path | None] = {}
    seen: set[tuple[str, str]] = set()
    for source in sources:
        path = Path(source.path)
        kind = source.kind.value if source.member is None else "archive"
        if source.error is not None:
            report.failed[source.location] = source.error
            continue
        if (source.path, kind) in seen or path.resolve().is_relative_to(target):
            continue
        seen.add((source.path, kind))
        home = _home_around(path, homes)
        if home is not None:
            if home.as_posix() not in report.homes:
                report.homes.append(home.as_posix())
        elif source.copy_of is not None:
            report.copies[source.path] = source.copy_of
        else:
            parts.append(_parts_to_take(source))
    return parts


def _home_around(path: Path, homes: dict[Path, Path | None]) -> Path | None:
    """Return the mail home that holds `path`; `homes` keeps the answers."""
    directory = path if path.is_dir() else path.parent
    if directory not in homes:
        homes[directory] = home_of(directory)
    return homes[directory]


def _parts_to_take(source: Mailbox) -> MailParts:
    """Return the files of one source; mail in an archive takes the whole archive."""
    if source.member is None:
        return parts_of(source)
    path = Path(source.path)
    return MailParts(path.parent, (path,), "archive", path.name)


def _check_space(parts: Sequence[MailParts], target: Path, *, move: bool) -> None:
    place = target
    while not place.exists():
        place = place.parent
    drive = place.stat().st_dev
    needed = 0
    for part in parts:
        if not move or part.base.stat().st_dev != drive:
            needed += _size_of(part)
    free = shutil.disk_usage(place).free
    if needed and needed + _FREE_SPACE_MARGIN_BYTES > free:
        raise DestinationError(
            f"not enough free space in {place}: the files have {needed:,} bytes,"
            f" and {free:,} are free; nothing was copied or moved"
        )


class Collector:
    """Put files into one directory, each under a name that is free."""

    def __init__(
        self,
        target: Path,
        roots: Sequence[Path],
        report: CollectReport,
        *,
        move: bool,
        flat: bool,
        dry_run: bool,
    ) -> None:
        self.target = target
        self.report = report
        self.move = move
        self.flat = flat
        self.dry_run = dry_run
        self._roots = _named_roots(roots)
        self._manifest = _Manifest(target)
        # The names given in this run, in lower case as Windows compares them. A dry
        # run finds none of them on the disk.
        self._given: set[str] = set()

    def __enter__(self) -> Collector:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self._manifest.close()

    def add(self, parts: MailParts, counter: ByteCounter) -> None:
        """Take one mail file, or all files of a directory with emails."""
        before = len(self.report.placed)
        for path in parts.files:
            try:
                wanted = self._wanted_place(path, parts)
                self._add_file(path, wanted, parts.kind, counter)
            except OSError as exc:
                logger.debug("%s: %s", path, exc)
                self.report.failed[path.as_posix()] = _reason(exc)
        count = len(self.report.placed) - before
        if parts.is_directory and count:
            place = self._wanted_place(parts.base, parts)
            self.report.directories[parts.base.as_posix()] = (place, count)

    def _wanted_place(self, path: Path, parts: MailParts) -> Path:
        """Return where a file goes if the name is free.

        The emails of a directory have names such as `1.eml`, so they keep their
        directory in a flat result too.
        """
        if self.flat and not parts.is_directory:
            return self.target / parts.name
        for root, name in self._roots:
            if path.is_relative_to(root):
                return self.target / name / path.relative_to(root)
        return self.target / path.name

    def _add_file(
        self, source: Path, wanted: Path, kind: str, counter: ByteCounter
    ) -> None:
        if self.move and source.is_symlink():
            raise OSError("it is a link; the file it leads to is somewhere else")
        size = source.stat().st_size
        if not self.dry_run:
            wanted.parent.mkdir(parents=True, exist_ok=True)
        for place in numbered(wanted):
            if _key(place) in self._given:
                continue
            if os.path.lexists(place):
                if is_same_file(source, place):
                    self.report.present[source.as_posix()] = place
                    break
                continue
            try:
                digest = self._transfer(source, place, counter)
            except FileExistsError:
                # Another program was faster; its file stays.
                continue
            self._given.add(_key(place))
            self.report.placed[source.as_posix()] = place
            self.report.size += size
            if not self.dry_run:
                action = "moved" if self.move else "copied"
                self._manifest.add(place, source, (action, kind, size, digest))
            break
        counter.end_part(size)

    def _transfer(self, source: Path, place: Path, counter: ByteCounter) -> str:
        if self.dry_run:
            return ""
        if self.move:
            return move_file(source, place, counter.add)
        return copy_file(source, place, counter.add)


class _Manifest:
    """`mail-files.csv`: where each file came from, over all runs.

    A line is written as soon as a file is in its place, so that the list is right
    after an interruption too. Another file of that name is left alone.
    """

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._handle: IO[str] | None = None

    def add(self, place: Path, origin: Path, facts: tuple[str, str, int, str]) -> None:
        """Write one line; `facts` are the action, the kind, the size and the hash."""
        if self._handle is None:
            self._handle = self._open()
        now = datetime.datetime.now(datetime.timezone.utc)
        file = place.relative_to(self._directory).as_posix()
        time = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        csv.writer(self._handle).writerow((file, origin.as_posix(), *facts, time))
        self._handle.flush()

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()

    def _open(self) -> IO[str]:
        for path in numbered(self._directory / MANIFEST_NAME):
            if _is_manifest(path):
                return path.open("a", encoding="utf-8", newline="", errors="replace")
            if not os.path.lexists(path):
                break
        # With a byte order mark, Excel reads every letter right.
        handle = path.open("x", encoding="utf-8-sig", newline="", errors="replace")
        csv.writer(handle).writerow(_MANIFEST_COLUMNS)
        return handle


def _is_manifest(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return tuple(next(csv.reader(handle), ())) == _MANIFEST_COLUMNS
    except (OSError, UnicodeError, csv.Error):
        return False


def _named_roots(roots: Sequence[Path]) -> list[tuple[Path, str]]:
    """Return each directory that was searched and the name it gets, longest first.

    `D:/` becomes `D`, and two directories of one name get different names.
    """
    named: list[tuple[Path, str]] = []
    taken: set[str] = set()
    for root in dict.fromkeys(roots):
        path = Path(normalize_path(root))
        if path.is_file():
            named.append((path.parent, "."))
            continue
        name = path.name or safe_filename(path.drive.strip(":/\\") or "root")
        for place in numbered(Path(name)):
            if place.name.lower() not in taken:
                break
        taken.add(place.name.lower())
        named.append((path, place.name))
    named.sort(key=_depth, reverse=True)
    return named


def _depth(named: tuple[Path, str]) -> int:
    return len(named[0].parts)


def _key(path: Path) -> str:
    return str(path).lower()


def _reason(exc: OSError) -> str:
    if getattr(exc, "winerror", None) in _WINDOWS_IN_USE:
        return (
            "another program has it open, such as Outlook or Thunderbird; close it"
            " and try again"
        )
    return exc.strerror or str(exc)
