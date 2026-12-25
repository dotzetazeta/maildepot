"""Put files into one directory, each under a name that is free."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from collections.abc import Iterator
from collections.abc import Mapping
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Protocol

from crawler.archives import ExtractionLimits
from crawler.names import safe_filename
from crawler.tools import normalize_path

from maildepot._collect.manifest import Manifest
from maildepot._collect.parts import MailParts
from maildepot._collect.transfer import Counted
from maildepot._collect.transfer import copy_file
from maildepot._collect.transfer import is_same_file
from maildepot._collect.transfer import move_file
from maildepot._collect.transfer import numbered
from maildepot._collect.transfer import numbered_for
from maildepot._common.progress import ByteCounter
from maildepot._scan.limits import ARCHIVE_LIMITS

__all__ = ["CollectOptions", "CollectReport", "Collector", "NewFile", "failure_reason"]

logger = logging.getLogger(__name__)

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
    taken from it; `placed` has these files too. The path of a file in an archive
    has `!/` after the archive.
    """

    placed: dict[str, Path] = field(default_factory=dict)
    present: dict[str, Path] = field(default_factory=dict)
    copies: dict[str, str] = field(default_factory=dict)
    homes: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    directories: dict[str, tuple[Path, int]] = field(default_factory=dict)
    size: int = 0


@dataclass(frozen=True)
class CollectOptions:
    """How to take the files.

    `unpack` takes only the mail files out of an archive, which stays where it is;
    without it, the archive is taken as it is. `owners` maps the location of a mail
    file to whose mail it is, and the file is named after that person; one without
    an owner keeps its name. With `owners`, the result is `flat`.
    """

    move: bool = False
    flat: bool = False
    unpack: bool = False
    owners: Mapping[str, str] | None = None
    dry_run: bool = False
    show_progress: bool = False
    limits: ExtractionLimits = ARCHIVE_LIMITS

    @property
    def is_flat(self) -> bool:
        """Whether files go straight into the directory."""
        return self.flat or self.owners is not None

    def owner_of(self, location: str) -> str | None:
        """Return whose mail a mail file is, if the file is named after them."""
        if self.owners is None:
            return None
        return self.owners.get(location)


class NewFile(Protocol):
    """A file that gets a place in the new directory, wherever it comes from."""

    origin: str
    kind: str
    size: int
    action: str

    def is_same(self, place: Path) -> bool:
        """Return whether the file at `place` has the same bytes."""

    def write_to(self, place: Path) -> str:
        """Put the file at `place`, which must be free, and return its hash."""


class _DiskFile:
    """A file on a disk, to copy or to move."""

    def __init__(self, path: Path, kind: str, counted: Counted, *, move: bool) -> None:
        self.origin = path.as_posix()
        self.kind = kind
        self.size = path.stat().st_size
        self.action = "moved" if move else "copied"
        self._path = path
        self._counted = counted
        self._move = move

    def is_same(self, place: Path) -> bool:
        return is_same_file(self._path, place)

    def write_to(self, place: Path) -> str:
        if self._move:
            return move_file(self._path, place, self._counted)
        return copy_file(self._path, place, self._counted)


class Collector:
    """Put files into one directory, each under a name that is free."""

    def __init__(
        self,
        target: Path,
        roots: Sequence[Path],
        options: CollectOptions,
    ) -> None:
        self.target = target
        self.report = CollectReport()
        self.options = options
        self._roots = _named_roots(roots)
        self._manifest = Manifest(target)
        # The names given in this run, in lower case as Windows compares them. A dry
        # run finds none of them on the disk.
        self._given: set[str] = set()
        # What was in each directory before, by name in lower case.
        self._before: dict[Path, dict[str, list[Path]]] = {}

    def __enter__(self) -> Collector:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self._manifest.close()

    def add(self, parts: MailParts, counter: ByteCounter) -> None:
        """Take one mail file, or all files of a directory with emails."""
        before = len(self.report.placed)
        for path in parts.files:
            try:
                if self.options.move and path.is_symlink():
                    raise OSError("it is a link; the file it leads to is elsewhere")
                file = _DiskFile(path, parts.kind, counter.add, move=self.options.move)
                self.put(file, self._places_for(path, parts))
                counter.end_part(file.size)
            except OSError as exc:
                logger.debug("%s: %s", path, exc)
                self.report.failed[path.as_posix()] = failure_reason(exc)
        count = len(self.report.placed) - before
        if parts.is_directory and count:
            place = self.place_below(parts.base)
            self.report.directories[parts.base.as_posix()] = (place, count)

    def put(self, file: NewFile, places: Iterable[Path]) -> None:
        """Give a file the first of the names that is free."""
        for place in places:
            if _key(place) in self._given:
                continue
            there = self._files_there(place)
            if there:
                for other in there:
                    if file.is_same(other):
                        self.report.present[file.origin] = other
                        return
                continue
            digest = ""
            if not self.options.dry_run:
                place.parent.mkdir(parents=True, exist_ok=True)
                try:
                    digest = file.write_to(place)
                except FileExistsError:
                    # Another program was faster; its file stays.
                    continue
                facts = (file.action, file.kind, file.size, digest)
                self._manifest.add(place, file.origin, facts)
            self._given.add(_key(place))
            self.report.placed[file.origin] = place
            self.report.size += file.size
            return

    def place_below(self, path: Path) -> Path:
        """Return where `path` goes, with the directories it is in now."""
        for root, name in self._roots:
            if path.is_relative_to(root):
                return self.target / name / path.relative_to(root)
        return self.target / path.name

    def directory_for(self, wanted: Path) -> Path:
        """Return `wanted` as a directory, with a number if a file has the name."""
        for place in numbered(wanted):
            is_file = False
            for other in self._files_there(place):
                if not other.is_dir():
                    is_file = True
            if not is_file and _key(place) not in self._given:
                break
        return place

    def _files_there(self, place: Path) -> list[Path]:
        """Return what had this name before this run, in upper or lower case.

        `Inbox` and `INBOX` are one name on Windows and macOS. Linux would take both,
        but then the directory could not be copied to another system.
        """
        known = self._before.get(place.parent)
        if known is None:
            known = {}
            if place.parent.is_dir():
                for path in place.parent.iterdir():
                    known.setdefault(path.name.lower(), []).append(path)
            self._before[place.parent] = known
        return known.get(place.name.lower(), [])

    def places_in_target(
        self, name: str, kind: str, owner: str | None
    ) -> Iterator[Path]:
        """Return the names a file may get straight in the new directory."""
        if owner is None:
            return numbered(self.target / name)
        return numbered_for(self.target, owner, name, kind)

    def _places_for(self, path: Path, parts: MailParts) -> Iterator[Path]:
        """Return the names a file may get, the best one first.

        The emails of a directory have names such as `1.eml`, so they keep their
        directory in a flat result too.
        """
        if self.options.is_flat and not parts.is_directory:
            owner = self.options.owner_of(path.as_posix())
            return self.places_in_target(parts.name, parts.kind, owner)
        return numbered(self.place_below(path))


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


def failure_reason(exc: BaseException) -> str:
    """Return why a file could not be taken, in words for the user."""
    if getattr(exc, "winerror", None) in _WINDOWS_IN_USE:
        return (
            "another program has it open, such as Outlook or Thunderbird; close it"
            " and try again"
        )
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return str(exc) or type(exc).__name__
