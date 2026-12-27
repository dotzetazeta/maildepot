"""Copy or move one file, and never put it in the place of another.

A new file first gets its name, as an empty file that no other program had, and
only then its content. So a file that is already there keeps its content even
when it appears at the last moment.
"""

from __future__ import annotations

import errno
import hashlib
import os
from collections.abc import Callable
from collections.abc import Iterator
from pathlib import Path
from typing import IO

from crawler.names import safe_filename
from crawler.names import split_extension

from maildepot._scan.mailbox import MailboxKind
from maildepot._scan.path_accounts import mbox_folder

__all__ = [
    "Counted",
    "copy_file",
    "hash_of",
    "is_same_file",
    "move_file",
    "numbered",
    "numbered_for",
]

_CHUNK_BYTES = 4 * 1024 * 1024
_MOST_NUMBERS = 100_000
_LONGEST_NAME = 200

# Called with the size of each piece that was read, for a progress meter.
Counted = Callable[[int], None]


def numbered(path: Path) -> Iterator[Path]:
    """Yield `path`, and then `mail-01.pst`, `mail-02.pst` and so on."""
    yield path
    stem, extension = split_extension(path.name)
    for number in range(1, _MOST_NUMBERS):
        yield path.with_name(f"{stem}-{number:02d}{extension}")
    raise FileExistsError(f"no free name left for {path}")


def numbered_for(directory: Path, owner: str, name: str, kind: str) -> Iterator[Path]:
    """Yield the names for a mail file of `owner`, which all have a number.

    An Outlook file is `emma@example.com-1.pst`. An mbox file is one email folder,
    and its name says which one, so it stays: `emma@example.com-Inbox-1.mbox`.
    """
    extension = f".{kind}"
    stem = owner
    if kind == MailboxKind.MBOX.value:
        stem = f"{owner}-{mbox_folder(name)}"
    # Not `split_extension`: the `.com` of an address is none.
    room = _LONGEST_NAME - len(extension)
    stem = safe_filename(f"{stem}{extension}", max_length=room)[: -len(extension)]
    for number in range(1, _MOST_NUMBERS):
        yield directory / f"{stem}-{number}{extension}"
    raise FileExistsError(f"no free name left for {owner} in {directory}")


def is_same_file(source: Path, other: Path) -> bool:
    """Return whether two files hold the same bytes."""
    if not other.is_file() or source.stat().st_size != other.stat().st_size:
        return False
    with source.open("rb") as first, other.open("rb") as second:
        while True:
            chunk = first.read(_CHUNK_BYTES)
            if chunk != second.read(_CHUNK_BYTES):
                return False
            if not chunk:
                return True


def copy_file(source: Path, target: Path, counted: Counted) -> str:
    """Copy a file to `target`, which must be free; return the hash of it.

    Raises `FileExistsError` if there is something at `target`, and `OSError`
    if the copy fails or the file changes meanwhile; then nothing is left there.
    """
    before = source.stat()
    with target.open("xb") as output:
        try:
            digest = _copy_bytes(source, output, before.st_size, counted)
            after = source.stat()
            if _version(before) != _version(after) or output.tell() != before.st_size:
                raise OSError("it was changed while it was read; try again")
        except BaseException:
            output.close()
            target.unlink(missing_ok=True)
            raise
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
    return digest


def move_file(source: Path, target: Path, counted: Counted) -> str:
    """Move a file to `target`, which must be free; return the hash if it was read.

    On another drive the file is copied, the copy is read again and compared,
    and only then the file is deleted. Raises as `copy_file` does; the file is
    then still where it was.
    """
    target.open("xb").close()
    try:
        source.replace(target)
        return ""
    except OSError as exc:
        # Our own file there is empty. A drive in the network can report an error
        # after it has moved the file, so look before anything is deleted.
        if source.exists() and target.stat().st_size == 0:
            target.unlink()
        if exc.errno != errno.EXDEV:
            raise
    digest = copy_file(source, target, counted)
    try:
        _write_to_disk(target)
        if hash_of(target) != digest:
            raise OSError("the copy is not the same as the file; try again")
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    try:
        source.unlink()
    except OSError:
        # Such as a file that Outlook has open. An interruption must not get here:
        # the file may be gone already, and the copy is all there is.
        if source.exists():
            target.unlink(missing_ok=True)
        raise
    return digest


def _write_to_disk(path: Path) -> None:
    with path.open("r+b") as handle:
        os.fsync(handle.fileno())


def _copy_bytes(source: Path, output: IO[bytes], size: int, counted: Counted) -> str:
    """Copy a file of `size` bytes; one that is being written to may have no end."""
    digest = hashlib.sha256()
    with source.open("rb") as handle:
        while chunk := handle.read(_CHUNK_BYTES):
            if output.tell() + len(chunk) > size:
                raise OSError("it was changed while it was read; try again")
            output.write(chunk)
            digest.update(chunk)
            counted(len(chunk))
    return digest.hexdigest()


def hash_of(path: Path) -> str:
    """Return the SHA-256 hash of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _version(status: os.stat_result) -> tuple[int, int]:
    return status.st_size, status.st_mtime_ns
