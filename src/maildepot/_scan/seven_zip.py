"""Read `.7z` archives one file at a time, with the optional package py7zr.

py7zr unpacks an archive from start to end and hands the bytes over as they come.
The readers of this package ask for bytes instead. So py7zr works in a thread, a
little ahead of the reader, and nothing has to be kept in full.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Collection
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from pathlib import PurePosixPath

import py7zr
from crawler import CrawlerError
from crawler.archives import ArchiveMember
from crawler.archives import ExtractionBudget
from crawler.archives import ExtractionLimits
from crawler.archives import LimitedReader
from py7zr.io import Py7zIO
from py7zr.io import WriterFactory

__all__ = ["iter_seven_zip"]

_LINK_REASON = "link or special file"
# How long the thread waits before it looks whether somebody still reads.
_WAIT_SECONDS = 0.1


class _Stopped(Exception):
    """Nobody reads any more."""


# A name starts a file, bytes belong to it, and `None` or an error ends everything.
_Event = str | bytes | BaseException | None


class _Channel:
    """What the thread hands to the reader, one piece at a time."""

    def __init__(self) -> None:
        self._events: queue.Queue[_Event] = queue.Queue(maxsize=1)
        self._is_stopped = threading.Event()
        self._waiting: list[_Event] = []

    def put(self, event: _Event) -> None:
        """Hand over an event; raises `_Stopped` when nobody reads any more."""
        while not self._is_stopped.is_set():
            try:
                self._events.put(event, timeout=_WAIT_SECONDS)
                return
            except queue.Full:
                continue
        raise _Stopped

    def get(self) -> _Event:
        if self._waiting:
            return self._waiting.pop()
        return self._events.get()

    def put_back(self, event: _Event) -> None:
        """Let `get` return this event once more."""
        self._waiting.append(event)

    def stop(self) -> None:
        self._is_stopped.set()


class _Writer(Py7zIO):
    """The place py7zr writes one file to."""

    def __init__(self, channel: _Channel) -> None:
        self._channel = channel
        self._size = 0

    def write(self, s: bytes | bytearray) -> int:
        self._channel.put(bytes(s))
        self._size += len(s)
        return len(s)

    def read(self, size: int | None = None) -> bytes:
        return b""

    def seek(self, offset: int, whence: int = 0) -> int:
        return 0

    def flush(self) -> None:
        pass

    def size(self) -> int:
        return self._size


class _Writers(WriterFactory):
    def __init__(self, channel: _Channel) -> None:
        self._channel = channel

    def create(self, filename: str) -> Py7zIO:
        self._channel.put(filename)
        return _Writer(self._channel)


class _Reader:
    """The bytes of one file, as a stream."""

    def __init__(self, channel: _Channel) -> None:
        self._channel = channel
        self._rest = b""
        self._is_at_end = False

    def read(self, size: int = -1) -> bytes:
        pieces = [self._rest]
        length = len(self._rest)
        while (size < 0 or length < size) and not self._is_at_end:
            event = self._channel.get()
            if isinstance(event, bytes):
                pieces.append(event)
                length += len(event)
                continue
            self._channel.put_back(event)
            self._is_at_end = True
            if isinstance(event, BaseException):
                raise event
        data = b"".join(pieces)
        if size < 0:
            size = len(data)
        self._rest = data[size:]
        return data[:size]

    def close(self) -> None:
        """Pass over what is left of the file."""
        self._rest = b""
        while not self._is_at_end:
            event = self._channel.get()
            if not isinstance(event, bytes):
                self._channel.put_back(event)
                self._is_at_end = True


def iter_seven_zip(
    path: str, *, limits: ExtractionLimits, only: Collection[str] | None = None
) -> Iterator[tuple[ArchiveMember, LimitedReader | None]]:
    """Yield each file of a `.7z` archive; see `iter_members`."""
    # Given a name, py7zr would unpack parts of the archive at the same time.
    with Path(path).open("rb") as handle:
        try:
            archive = py7zr.SevenZipFile(handle, "r")
        except Exception as exc:
            raise _as_os_error(exc) from exc
        if archive.needs_password():
            raise OSError("it is encrypted; unpack it with its password")
        budget = ExtractionBudget(
            limits, Path(path).name, compressed_size=Path(path).stat().st_size
        )
        members = _rename_members(archive)
        channel = _Channel()
        thread = threading.Thread(
            target=_unpack,
            args=(archive, channel, _wanted_keys(members, only)),
            daemon=True,
        )
        thread.start()
        try:
            yield from _read_all(channel, members, budget)
        finally:
            channel.stop()
            thread.join()


def _read_all(
    channel: _Channel, members: dict[str, ArchiveMember], budget: ExtractionBudget
) -> Iterator[tuple[ArchiveMember, LimitedReader | None]]:
    while True:
        event = channel.get()
        if isinstance(event, BaseException):
            raise event
        if not isinstance(event, str):
            return
        budget.add_member()
        member = members[event]
        with closing(_Reader(channel)) as reader:
            if member.readable:
                yield member, LimitedReader(reader, budget, member_name=member.name)
            else:
                yield member, None


def _unpack(
    archive: py7zr.SevenZipFile, channel: _Channel, keys: Collection[str]
) -> None:
    """Unpack the archive into the channel, in a thread."""
    ending: BaseException | None = None
    try:
        archive.extract(targets=keys, factory=_Writers(channel))
    except _Stopped:
        return
    except Exception as exc:  # py7zr raises whatever a damaged file leads to.
        ending = _as_os_error(exc)
    try:
        channel.put(ending)
    except _Stopped:
        return


def _rename_members(archive: py7zr.SevenZipFile) -> dict[str, ArchiveMember]:
    """Give each file a plain key as its name, and return what is known of it.

    py7zr refuses the whole archive when one name has a drive or `..` in it, as in
    archives made with full paths. Nothing is written to a disk here, so that such a
    name does no harm.
    """
    members: dict[str, ArchiveMember] = {}
    taken: set[str] = set()
    for number, info in enumerate(archive.list()):
        if info.is_directory:
            continue
        name = _free_name(info.filename, taken)
        taken.add(name)
        key = f"member-{number}"
        archive.files.files_list[number]["filename"] = key
        members[key] = ArchiveMember(
            name=name,
            size=info.uncompressed,
            mtime=info.creationtime.timestamp() if info.creationtime else 0.0,
            compressed_size=None,
            readable=not info.is_symlink,
            reason=_LINK_REASON if info.is_symlink else None,
        )
    return members


def _free_name(name: str, taken: Collection[str]) -> str:
    """Return the name, with a number when an earlier file has the same one.

    The extension stays last, because it says what is in the file.
    """
    free = name
    number = 1
    while free in taken:
        path = PurePosixPath(name)
        free = path.with_name(f"{path.stem}-{number:02}{path.suffix}").as_posix()
        number += 1
    return free


def _wanted_keys(
    members: dict[str, ArchiveMember], only: Collection[str] | None
) -> list[str]:
    keys: list[str] = []
    for key, member in members.items():
        if only is None or member.name in only:
            keys.append(key)
    return keys


def _as_os_error(exc: Exception) -> Exception:
    if isinstance(exc, (OSError, CrawlerError)):
        return exc
    if isinstance(exc, py7zr.exceptions.PasswordRequired):
        return OSError("it is encrypted; unpack it with its password")
    return OSError(f"it is damaged: {str(exc) or type(exc).__name__}")
