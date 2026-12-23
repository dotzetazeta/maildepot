"""The CSV and JSON reports of a merge."""

from __future__ import annotations

import csv
import json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import IO

from crawler.tools import atomic_path

from maildepot._merge.options import MergeOptions
from maildepot._merge.results import MergeReport
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._merge.state import FileRecord
from maildepot._merge.state import SourceRecord
from maildepot._merge.state import now_text
from maildepot._version import __version__

__all__ = [
    "REPORT_DIR_NAME",
    "CsvLog",
    "write_sources_csv",
    "write_summary",
]

REPORT_DIR_NAME = STATE_DIR_NAME


class CsvLog:
    """A CSV report written row by row, appended to by later runs."""

    def __init__(
        self, path: Path, header: list[str], encoding: str, *, dry_run: bool
    ) -> None:
        self.path = path
        self.dry_run = dry_run
        self._handle: IO[str] | None = None
        self._encoding = encoding
        self._header = header

    def write(self, row: list[object]) -> None:
        """Add one row, starting the file with its header if it is new."""
        if self.dry_run:
            return
        if self._handle is None:
            self._handle = self._open()
        csv.writer(self._handle).writerow(row)

    def flush(self, root: Path) -> FileRecord | None:
        """Flush the file and return its record, or `None` if it was not written."""
        if self._handle is None:
            return None
        self._handle.flush()
        os.fsync(self._handle.fileno())
        relative = self.path.relative_to(root).as_posix()
        return FileRecord(relative, None, 1, self.path.stat().st_size, 0)

    def close(self) -> None:
        """Close the file."""
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def _open(self) -> IO[str]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        is_new = not self.path.exists() or self.path.stat().st_size == 0
        encoding = self._encoding
        if not is_new and encoding.lower().replace("_", "-") == "utf-8-sig":
            # The byte order mark belongs only at the start of the file.
            encoding = "utf-8"
        handle = self.path.open("a", encoding=encoding, newline="", errors="replace")
        if is_new:
            csv.writer(handle).writerow(self._header)
        return handle


def write_sources_csv(
    path: Path, records: Sequence[SourceRecord], encoding: str
) -> None:
    with (
        atomic_path(path) as temporary,
        temporary.open("w", encoding=encoding, newline="", errors="replace") as handle,
    ):
        writer = csv.writer(handle)
        writer.writerow(
            [
                "kind",
                "location",
                "account",
                "folder",
                "size",
                "status",
                "copy_of",
                "messages",
                "written",
                "duplicates",
                "items",
                "skipped",
                "errors",
                "error",
            ]
        )
        for record in records:
            source = record.source
            writer.writerow(
                [
                    source.kind.value,
                    source.location,
                    source.account,
                    source.folder,
                    source.size if source.size is not None else "",
                    record.status,
                    source.copy_of or "",
                    record.messages,
                    record.written,
                    record.duplicates,
                    record.items,
                    record.skipped,
                    record.errors,
                    record.error or "",
                ]
            )


def write_summary(path: Path, report: MergeReport, options: MergeOptions) -> None:
    summary = {
        "tool": "maildepot",
        "version": __version__,
        "created": now_text(),
        "dry_run": report.dry_run,
        "resumed": report.resumed,
        "options": {
            "deduplicate": options.deduplicate,
            "scope": options.scope,
            "keep_folder_names": options.keep_folder_names,
            "gmail_labels": options.gmail_labels,
            "collapse": sorted(options.collapse),
            "split_by_year": options.split_by_year,
            "max_file_size": options.max_file_size,
            "name_by_address": options.name_by_address,
            "merge_aliases": options.merge_aliases,
            "include": sorted(options.include),
        },
        "sources": len(report.results),
        "messages": report.messages,
        "written": report.written,
        "added": report.added,
        "duplicates": report.duplicates,
        "skipped": report.skipped,
        "errors": report.errors,
        "issues": report.issues,
        "not_opened": report.not_opened,
        "items": report.items,
        "addresses": report.addresses,
        "address_bases": report.address_bases,
        "address_aliases": report.address_aliases,
        "files": report.files,
        "bytes_written": report.bytes_written,
    }
    with atomic_path(path) as temporary:
        temporary.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
