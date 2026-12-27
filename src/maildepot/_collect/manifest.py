"""`mail-files.csv`, the list of where each collected file came from."""

from __future__ import annotations

import csv
import datetime
import os
from pathlib import Path
from typing import IO

from maildepot._collect.transfer import numbered

__all__ = ["Manifest"]

MANIFEST_NAME = "mail-files.csv"
_MANIFEST_COLUMNS = ("file", "origin", "action", "kind", "size", "sha256", "time")


class Manifest:
    """`mail-files.csv`: where each file came from, over all runs.

    A line is written as soon as a file is in its place, so that the list is right
    after an interruption too. Another file of that name is left alone.
    """

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._handle: IO[str] | None = None

    def add(self, place: Path, origin: str, facts: tuple[str, str, int, str]) -> None:
        """Write one line; `facts` are the action, the kind, the size and the hash."""
        if self._handle is None:
            self._handle = self._open()
        now = datetime.datetime.now(datetime.timezone.utc)
        file = place.relative_to(self._directory).as_posix()
        time = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        csv.writer(self._handle).writerow((file, origin, *facts, time))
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
