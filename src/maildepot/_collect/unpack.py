"""Take only the mail files out of an archive, and leave the archive as it is.

An archive is read once, from start to end. What is taken goes to a temporary file
in the new directory first, because its name depends on its content: a file that is
there already, or that came from somewhere else, is not kept twice.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Iterator
from collections.abc import Sequence
from pathlib import Path
from pathlib import PurePosixPath

from crawler.archives import ArchiveMember
from crawler.archives import LimitedReader
from crawler.archives import iter_archive_members
from crawler.names import safe_filename
from crawler.names import split_extension

from maildepot._collect.collector import Collector
from maildepot._collect.collector import failure_reason
from maildepot._collect.transfer import hash_of
from maildepot._collect.transfer import move_file
from maildepot._collect.transfer import numbered
from maildepot._common.progress import ByteCounter
from maildepot._scan.directories import DirectoryGroups
from maildepot._scan.directories import apple_directory_of
from maildepot._scan.kinds import HEAD_BYTES
from maildepot._scan.mailbox import MEMBER_SEPARATOR
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind
from maildepot._scan.path_accounts import is_apple_export

__all__ = ["KnownFiles", "Unpacker"]

logger = logging.getLogger(__name__)

_CHUNK_BYTES = 4 * 1024 * 1024
_TEMPORARY_NAME = ".maildepot-unpacking"


class KnownFiles:
    """The mail files taken so far, to recognize another copy of one.

    Files are compared by their size, and only those of one size by their hash.
    """

    def __init__(self) -> None:
        self._by_size: dict[int, list[tuple[str, Path | str]]] = {}
        self._packed_sizes: dict[int, int] = {}

    def expect(self, size: int | None) -> None:
        """Note that an archive has a mail file of this size."""
        if size is not None:
            self._packed_sizes[size] = self._packed_sizes.get(size, 0) + 1

    def is_worth_hashing(self, size: int) -> bool:
        """Return whether another mail file may have the same content."""
        return size in self._by_size or self._packed_sizes.get(size, 0) > 1

    def add(self, origin: str, size: int, content: Path | str) -> None:
        """Add a file; `content` is its hash, or where to read it."""
        self._by_size.setdefault(size, []).append((origin, content))

    def original_of(self, size: int, digest: str) -> str | None:
        """Return the file that has the same content, if there is one."""
        same_size = self._by_size.get(size, [])
        for index, (origin, content) in enumerate(same_size):
            if isinstance(content, Path):
                try:
                    content = hash_of(content)
                except OSError as exc:
                    logger.debug("%s: %s", origin, exc)
                    continue
                same_size[index] = (origin, content)
            if content == digest:
                return origin
        return None


class _MemberFile:
    """A file from an archive, which is in a temporary file, or in none in a dry run.

    A dry run reads it only when its size is not enough to say what will happen.
    """

    action = "unpacked"

    def __init__(self, origin: str, kind: str, pieces: Iterator[bytes]) -> None:
        self.origin = origin
        self.kind = kind
        self.size = 0
        self._pieces = pieces
        self._digest: str | None = None
        self._temporary: Path | None = None

    def unpack(self, temporary: Path | None, member: ArchiveMember) -> None:
        """Read all of it, into `temporary` if that is given."""
        digest = hashlib.sha256()
        self.size = 0
        if temporary is None:
            for piece in self._pieces:
                digest.update(piece)
                self.size += len(piece)
        else:
            with temporary.open("wb") as output:
                for piece in self._pieces:
                    output.write(piece)
                    digest.update(piece)
                    self.size += len(piece)
            _set_time(temporary, member.mtime)
        if member.size is not None and member.size != self.size:
            raise OSError(
                f"it is damaged: {self.size:,} of {member.size:,} bytes can be read"
            )
        self._digest = digest.hexdigest()
        self._temporary = temporary

    @property
    def is_read(self) -> bool:
        """Whether the hash is known already."""
        return self._digest is not None

    def digest(self) -> str:
        """Return the hash; in a dry run this may read the file."""
        if self._digest is None:
            digest = hashlib.sha256()
            for piece in self._pieces:
                digest.update(piece)
            self._digest = digest.hexdigest()
        return self._digest

    def is_same(self, place: Path) -> bool:
        if not place.is_file() or place.stat().st_size != self.size:
            return False
        return hash_of(place) == self.digest()

    def write_to(self, place: Path) -> str:
        assert self._temporary is not None
        move_file(self._temporary, place, _count_nothing)
        return self.digest()


class Unpacker:
    """Take the mail files out of archives, with a collector that places them."""

    def __init__(self, collector: Collector, known: KnownFiles) -> None:
        self.collector = collector
        self.known = known

    def add(self, boxes: Sequence[Mailbox], counter: ByteCounter) -> None:
        """Take the mail files `boxes`, which are all in one archive."""
        archive = _Archive(boxes, self.collector)
        report = self.collector.report
        try:
            members = iter_archive_members(
                archive.path,
                limits=self.collector.options.limits,
                only=archive.only_names(),
            )
            for member, reader in members:
                if reader is not None:
                    self._add_member(archive, member, reader, counter)
        except SOURCE_ERRORS as exc:
            logger.debug("%s: %s", archive.path, exc)
            for box in archive.boxes_left():
                report.failed[box.location] = failure_reason(exc)
        for box in archive.boxes_left():
            report.failed.setdefault(
                box.location, "it can no longer be found in the archive"
            )
        report.directories.update(archive.directories_taken())

    def _add_member(
        self,
        archive: _Archive,
        member: ArchiveMember,
        reader: LimitedReader,
        counter: ByteCounter,
    ) -> None:
        if not archive.may_have(member.name):
            return
        origin = f"{archive.path}{MEMBER_SEPARATOR}{member.name}"
        box: Mailbox | None = None
        try:
            head = reader.read(HEAD_BYTES)
            box = archive.box_of(member, head)
            if box is None:
                return
            pieces = _pieces(head, reader, counter)
            file = _MemberFile(origin, box.kind.value, pieces)
            self._take(file, member, archive.places_for(member.name, box), box)
        except SOURCE_ERRORS as exc:
            logger.debug("%s: %s", origin, exc)
            self.collector.report.failed[origin] = failure_reason(exc)
        if box is not None:
            archive.finish(box, is_taken=origin in self.collector.report.placed)
            counter.end_part(member.size)

    def _take(
        self,
        file: _MemberFile,
        member: ArchiveMember,
        places: Iterator[Path],
        box: Mailbox,
    ) -> None:
        if self.collector.options.dry_run:
            if member.size is None:
                file.unpack(None, member)
            else:
                file.size = member.size
            self._place(file, places, box)
            return
        self.collector.target.mkdir(parents=True, exist_ok=True)
        temporary = _new_file(self.collector.target)
        try:
            file.unpack(temporary, member)
            self._place(file, places, box)
        finally:
            temporary.unlink(missing_ok=True)

    def _place(self, file: _MemberFile, places: Iterator[Path], box: Mailbox) -> None:
        if box.is_directory:
            # Emails that are files of their own stay with their directory.
            self.collector.put(file, places)
            return
        content = ""
        if file.is_read or self.known.is_worth_hashing(file.size):
            content = file.digest()
            original = self.known.original_of(file.size, content)
            if original is not None:
                self.collector.report.copies[file.origin] = original
                return
        self.collector.put(file, places)
        if content:
            self.known.add(file.origin, file.size, content)


class _Archive:
    """One archive: which of its files are wanted, and where they go."""

    def __init__(self, boxes: Sequence[Mailbox], collector: Collector) -> None:
        self.path = boxes[0].path
        self._collector = collector
        place = collector.place_below(Path(self.path))
        stem, _extension = split_extension(place.name)
        self._directory = collector.directory_for(place.with_name(stem))
        self._files: dict[str, Mailbox] = {}
        self._directories: dict[tuple[MailboxKind, str], Mailbox] = {}
        self._apple_directories: list[str] = []
        self._taken: dict[str, int] = {}
        for box in boxes:
            member = box.member or ""
            if not box.is_directory:
                self._files[member] = box
                continue
            self._directories[(box.kind, member)] = box
            if box.kind is MailboxKind.EMLX:
                self._apple_directories.append(member)

    def only_names(self) -> list[str] | None:
        """Return the names to unpack, or `None` if only the content tells them."""
        if self._directories:
            return None
        return list(self._files)

    def may_have(self, name: str) -> bool:
        """Return whether a file has to be looked at."""
        if name in self._files:
            return True
        for _kind, directory in self._directories:
            if name.startswith(directory):
                return True
        return apple_directory_of(name, self._apple_directories) is not None

    def box_of(self, member: ArchiveMember, head: bytes) -> Mailbox | None:
        """Return the mail file that a file belongs to."""
        if member.name in self._files:
            return self._files[member.name]
        apple = apple_directory_of(member.name, self._apple_directories)
        if apple is not None:
            return self._directories[(MailboxKind.EMLX, apple)]
        groups = DirectoryGroups()
        size = member.size or 0
        if not groups.add(self.path, member.name, size):
            groups.add(self.path, member.name, size, head)
        for found in groups.sources():
            return self._directories.get((found.kind, found.member or ""))
        return None

    def places_for(self, name: str, box: Mailbox) -> Iterator[Path]:
        """Return the names a file may get, the best one first."""
        parts = PurePosixPath(name).parts
        options = self._collector.options
        if options.is_flat and not box.is_directory:
            # Apple Mail exports `Work.mbox/mbox`.
            own = parts[-2] if is_apple_export(parts) else parts[-1]
            return self._collector.places_in_target(
                safe_filename(own), box.kind.value, options.owner_of(box.location)
            )
        return numbered(self._directory.joinpath(*_safe_parts(parts, box.kind)))

    def finish(self, box: Mailbox, *, is_taken: bool) -> None:
        """Note that a file of this mail file was dealt with."""
        count = self._taken.setdefault(box.location, 0)
        self._taken[box.location] = count + is_taken

    def boxes_left(self) -> list[Mailbox]:
        """Return the mail files that nothing was found of yet."""
        left: list[Mailbox] = []
        for box in (*self._files.values(), *self._directories.values()):
            if box.location not in self._taken:
                left.append(box)
        return left

    def directories_taken(self) -> dict[str, tuple[Path, int]]:
        """Return the new path of each directory of emails, and how many it has."""
        taken: dict[str, tuple[Path, int]] = {}
        for (kind, name), box in self._directories.items():
            count = self._taken.get(box.location, 0)
            if count:
                parts = _safe_parts(PurePosixPath(name).parts, kind)
                place = self._directory.joinpath(*parts)
                taken[box.location.rstrip("/")] = (place, count)
        return taken


def _safe_parts(parts: Sequence[str], kind: MailboxKind) -> list[str]:
    """Return directories and a name that every system allows, and no way out."""
    # Thunderbird and others write `!2,S` where Windows forbids the `:2,S` of maildir.
    replacement = "!" if kind is MailboxKind.MAILDIR else "_"
    safe: list[str] = []
    for part in parts:
        if part.strip("/\\. "):
            safe.append(safe_filename(part, replacement=replacement))
    return safe or ["_"]


def _pieces(
    head: bytes, reader: LimitedReader, counter: ByteCounter
) -> Iterator[bytes]:
    piece = head
    while piece:
        counter.add(len(piece))
        yield piece
        piece = reader.read(_CHUNK_BYTES)


def _new_file(directory: Path) -> Path:
    """Create an empty file that no other program has."""
    for path in numbered(directory / _TEMPORARY_NAME):
        try:
            path.open("xb").close()
            break
        except FileExistsError:
            continue
    return path


def _set_time(path: Path, seconds: float) -> None:
    """Give the file the time from the archive, unless there is none that works."""
    if seconds <= 0:
        return
    try:
        os.utime(path, (seconds, seconds))
    except (OSError, OverflowError, ValueError) as exc:
        logger.debug("%s: %s", path, exc)


def _count_nothing(_size: int) -> None:
    """Moving a temporary file is no progress."""
