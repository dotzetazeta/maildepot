"""Temporary directories that are gone after the run, whatever happened in it.

A run that is stopped the hard way, such as by closing its window, cannot clean up.
So each directory has a file that its run keeps locked. When the next run finds a
directory whose file nobody has locked any more, it removes it.
"""

from __future__ import annotations

import gc
import logging
import shutil
import sys
import tempfile
import time
import weakref
from pathlib import Path
from types import TracebackType
from typing import IO

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

__all__ = ["TemporaryDirectory", "remove_leftovers"]

logger = logging.getLogger(__name__)

_PREFIX = "maildepot-tmp-"
_LOCK_NAME = "in-use.lock"
# A directory this young may be one whose run has not locked its file yet.
_LEFTOVER_AGE_SECONDS = 60
_ATTEMPTS = 5
_WAIT_SECONDS = 0.1


class TemporaryDirectory:
    """A directory in the system's temporary directory, removed by `close`.

    It is also removed at the end of a `with` block, when nobody uses the object any
    more, and at the end of the program. Making one removes what stopped runs left.
    """

    def __init__(self) -> None:
        remove_leftovers()
        self.path = Path(tempfile.mkdtemp(prefix=_PREFIX))
        # Open until the directory is removed, so that no other run takes it away.
        lock = (self.path / _LOCK_NAME).open("wb")
        _try_lock(lock)
        self._finalizer = weakref.finalize(self, _remove, self.path, lock)

    def __enter__(self) -> Path:
        return self.path

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Remove the directory with everything in it."""
        self._finalizer()


def remove_leftovers() -> None:
    """Remove the temporary directories of runs that were stopped the hard way."""
    for directory in Path(tempfile.gettempdir()).glob(f"{_PREFIX}*"):
        try:
            if _is_leftover(directory):
                _remove_all(directory)
        except OSError as exc:
            # Such as the directory of another user, or one that is just removed.
            logger.debug("%s: %s", directory, exc)


def _is_leftover(directory: Path) -> bool:
    if directory.is_symlink():
        return False
    if time.time() - directory.stat().st_mtime < _LEFTOVER_AGE_SECONDS:
        return False
    lock_path = directory / _LOCK_NAME
    if not lock_path.is_file():
        return False
    with lock_path.open("r+b") as lock:
        return _try_lock(lock)


def _try_lock(lock: IO[bytes]) -> bool:
    """Lock an open file until it is closed; return whether nobody else has."""
    try:
        if sys.platform == "win32":
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _remove(directory: Path, lock: IO[bytes]) -> None:
    lock.close()
    for attempt in range(_ATTEMPTS):
        if _remove_all(directory):
            return
        # Windows does not remove a file that is open. A mail file is closed when
        # its last reader is gone, and a virus scanner lets go after a moment.
        gc.collect()
        time.sleep(_WAIT_SECONDS * (attempt + 1))
    logger.warning("%s is in use; the next run removes it", directory)


def _remove_all(directory: Path) -> bool:
    """Remove a directory and return whether it is gone.

    The lock file goes last: what is left without it would stay forever.
    """
    for entry in list(directory.iterdir()) if directory.is_dir() else []:
        if entry.name == _LOCK_NAME:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
            continue
        try:
            entry.unlink(missing_ok=True)
        except OSError as exc:
            logger.debug("%s: %s", entry, exc)
    if directory.is_dir() and {entry.name for entry in directory.iterdir()} <= {
        _LOCK_NAME
    }:
        shutil.rmtree(directory, ignore_errors=True)
    return not directory.exists()
