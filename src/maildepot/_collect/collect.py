"""Copy or move the mail files that were found into one directory.

The files of a disk have the same few names: `Inbox`, `outlook.pst`,
`archive.pst`. Below the new directory they keep the directories they were in,
or, with `flat`, they get numbers. Nothing is ever written over another file, and
`mail-files.csv` lists where each file came from.
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from maildepot._collect.collector import CollectOptions
from maildepot._collect.collector import Collector
from maildepot._collect.collector import CollectReport
from maildepot._collect.parts import MailParts
from maildepot._collect.parts import parts_of
from maildepot._collect.unpack import KnownFiles
from maildepot._collect.unpack import Unpacker
from maildepot._common.progress import reading_meter
from maildepot._common.values import full_path
from maildepot._exceptions import ConfigError
from maildepot._exceptions import DestinationError
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.tree import home_of

__all__ = ["collect_files"]

_FREE_SPACE_MARGIN_BYTES = 256 * 1024 * 1024


@dataclass
class _Wanted:
    """What to take: files on disk, and mail files in archives by their archive."""

    parts: list[MailParts] = field(default_factory=list)
    packed: dict[str, list[Mailbox]] = field(default_factory=dict)

    def sizes(self) -> list[int]:
        """Return the size of each part and of each mail file in an archive."""
        sizes = [_size_of(part) for part in self.parts]
        for boxes in self.packed.values():
            for box in boxes:
                sizes.append(box.size or 0)
        return sizes


def collect_files(
    sources: Sequence[Mailbox],
    roots: Sequence[Path],
    directory: Path,
    options: CollectOptions,
) -> CollectReport:
    """Copy or move the files of `sources`, found below `roots`, to `directory`.

    Copies of another file, files that cannot be read and the files of a mail home
    stay where they are. Raises `ConfigError` for options that do not go together,
    and `DestinationError` if `directory` cannot take the files, before any is moved.
    """
    if options.move and options.unpack:
        raise ConfigError("an archive can be unpacked only when files are copied")
    target = full_path(directory)
    _check_target(target, roots)
    collector = Collector(target, roots, options)
    wanted = _wanted(sources, target, collector.report, unpack=options.unpack)
    if not options.dry_run:
        _check_space(wanted, target, move=options.move)
    label = "Moving" if options.move else "Copying"
    meter = reading_meter(label, wanted.sizes(), enabled=options.show_progress)
    with collector, meter as counter:
        for part in wanted.parts:
            collector.add(part, counter)
        if wanted.packed:
            known = _known_files(wanted, collector.report)
            unpacker = Unpacker(collector, known)
            for boxes in sorted(wanted.packed.values(), key=_has_sizes):
                unpacker.add(boxes, counter)
    return collector.report


def _has_sizes(boxes: Sequence[Mailbox]) -> bool:
    """Return whether all sizes are known; a `.gz` file does not tell.

    Those are read first, so that a dry run knows them when it comes to the others.
    """
    for box in boxes:
        if box.size is None:
            return False
    return True


def _known_files(wanted: _Wanted, report: CollectReport) -> KnownFiles:
    """Return the files taken from the disk, and the sizes of those in archives."""
    known = KnownFiles()
    for part in wanted.parts:
        if part.is_directory:
            continue
        for path in part.files:
            origin = path.as_posix()
            if origin in report.placed or origin in report.present:
                known.add(origin, path.stat().st_size, path)
    for boxes in wanted.packed.values():
        for box in boxes:
            if not box.is_directory:
                known.expect(box.size)
    return known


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
        if full_path(root) == target:
            raise ConfigError(f"the files are in {target} already; choose another")


def _wanted(
    sources: Sequence[Mailbox], target: Path, report: CollectReport, *, unpack: bool
) -> _Wanted:
    """Return what to take, and note in `report` what stays."""
    wanted = _Wanted()
    homes: dict[Path, Path | None] = {}
    seen: set[tuple[str, str]] = set()
    for source in sources:
        path = Path(source.path)
        is_unpacked = unpack and source.member is not None
        key = _key_of(source, is_unpacked=is_unpacked)
        if source.error is not None:
            report.failed[source.location] = source.error
            continue
        if key in seen or path.resolve().is_relative_to(target):
            continue
        seen.add(key)
        home = _home_around(path, homes)
        if home is not None:
            if home.as_posix() not in report.homes:
                report.homes.append(home.as_posix())
        elif source.copy_of is not None:
            report.copies[source.path] = source.copy_of
        elif is_unpacked:
            wanted.packed.setdefault(source.path, []).append(source)
        else:
            wanted.parts.append(_parts_to_take(source))
    return wanted


def _key_of(source: Mailbox, *, is_unpacked: bool) -> tuple[str, str]:
    """Return what tells two things to take apart; an archive is one of them."""
    if source.member is None or is_unpacked:
        return source.location, source.kind.value
    return source.path, "archive"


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


def _check_space(wanted: _Wanted, target: Path, *, move: bool) -> None:
    place = target
    while not place.exists():
        place = place.parent
    drive = place.stat().st_dev
    needed = sum(wanted.sizes())
    for part in wanted.parts:
        if move and part.base.stat().st_dev == drive:
            needed -= _size_of(part)
    free = shutil.disk_usage(place).free
    if needed and needed + _FREE_SPACE_MARGIN_BYTES > free:
        raise DestinationError(
            f"not enough free space in {place}: the files have {needed:,} bytes,"
            f" and {free:,} are free; nothing was copied or moved"
        )
