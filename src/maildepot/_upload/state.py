"""Remember what was uploaded, so that no email is sent twice."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from maildepot._scan.tree import REPORT_DIR_NAME

__all__ = [
    "STATE_FILE_NAME",
    "UploadState",
]

STATE_FILE_NAME = "upload-state.sqlite"
_STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS uploaded (
    target TEXT NOT NULL,
    folder TEXT NOT NULL,
    digest BLOB NOT NULL,
    PRIMARY KEY (target, folder, digest)
);
"""


class UploadState:
    """The emails uploaded so far, kept in `_maildepot/upload-state.sqlite`."""

    def __init__(self, root: Path, dry_run: bool) -> None:
        path = root / REPORT_DIR_NAME / STATE_FILE_NAME
        if dry_run and not path.exists():
            self.connection = sqlite3.connect(":memory:")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.connection = sqlite3.connect(path)
        self.connection.executescript(_STATE_SCHEMA)

    def __enter__(self) -> UploadState:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.connection.commit()
        self.connection.close()

    def has(self, target: str, folder: str, digest: bytes) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM uploaded WHERE target = ? AND folder = ? COLLATE NOCASE"
            " AND digest = ?",
            (target, folder, digest),
        ).fetchone()
        return row is not None

    def add(self, target: str, folder: str, digest: bytes) -> None:
        self.connection.execute(
            "INSERT OR IGNORE INTO uploaded (target, folder, digest) VALUES (?, ?, ?)",
            (target, folder, digest),
        )
        # Commit at once: the server has the message, whatever happens next.
        self.connection.commit()
