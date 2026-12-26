"""Check that a mail home is complete and unchanged.

`verify_tree` compares the files of a tree with what its merges recorded:
every file must exist with the size of the last run, and every mbox file
must hold as many messages as were written to it. With `deep`, it also reads
every source again and checks that each of its emails is in the mail home, as
itself or as a copy that was left out as a duplicate. Mail files the merge could
not read, or did not finish, are problems too.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from crawler.archives import ExtractionLimits

from maildepot._common.progress import ByteCounter
from maildepot._common.progress import reading_meter
from maildepot._common.values import PathLike
from maildepot._common.values import full_path
from maildepot._exceptions import DestinationError
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._merge.state import STATE_FILE_NAME
from maildepot._merge.state import FileRecord
from maildepot._merge.state import MergeState
from maildepot._messages.mbox import iter_mbox
from maildepot._reading.reader import SourceReader
from maildepot._scan.limits import ARCHIVE_LIMITS
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox

__all__ = ["VerifyProblem", "VerifyReport", "verify_files", "verify_tree"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class VerifyProblem:
    """One thing that is not as the merge left it.

    `kind` is `"missing"` (a file is gone), `"size"` (a file has another
    size), `"count"` (an mbox file holds another number of messages),
    `"unfinished"` (the merge could not read a source to its end), `"unread"`
    (a source, or a part of it, cannot be read again) or `"not-merged"` (an
    email of a source is not in the mail home). `path` is the file or source, and
    `detail` says more.
    """

    kind: str
    path: str
    detail: str


@dataclass
class VerifyReport:
    """The result of `verify_tree`: what was checked and what was wrong."""

    destination: str
    files: int = 0
    messages: int = 0
    sources: int = 0
    source_messages: int = 0
    problems: list[VerifyProblem] = field(default_factory=list)

    @property
    def is_ok(self) -> bool:
        """Whether no problem was found."""
        return not self.problems


def verify_tree(
    destination: PathLike,
    *,
    deep: bool = False,
    limits: ExtractionLimits | None = None,
    temporary_dir: Path | None = None,
    fallback_charset: str | None = None,
    workers: int = 1,
    show_progress: bool = False,
) -> VerifyReport:
    """Check the mail home at `destination` against the state its merges kept.

    Nothing is changed. Sources that no longer exist are reported as
    `"unread"` in a deep check. Raises `DestinationError` if `destination`
    holds no mail home. Give the `fallback_charset` the merge used, if
    any. Archives are unpacked to `temporary_dir`, or to a temporary directory
    of their own. A deep check reads large mail files with `workers` processes.
    `show_progress` shows a meter in megabytes, with a percentage.
    """
    target = full_path(destination)
    state_path = target / STATE_DIR_NAME / STATE_FILE_NAME
    if not state_path.is_file():
        raise DestinationError(f"no mail home at {target}")
    report = VerifyReport(destination=target.as_posix())
    with MergeState(state_path, in_memory=True) as state:
        merged = _merged_sources(state, report)
        sizes: list[int | None] = []
        for record in state.files():
            sizes.append(record.size)
        if deep:
            for source in merged:
                sizes.append(source.size)
        with reading_meter("Checking", sizes, enabled=show_progress) as counter:
            _check_files(target, state, report, counter)
            if not deep:
                return report
            active = limits if limits is not None else ARCHIVE_LIMITS
            with SourceReader(
                limits=active,
                temporary_dir=temporary_dir,
                workers=workers,
                fallback_charset=fallback_charset,
            ) as reader:
                reader.expect(merged)
                for source in merged:
                    _check_source(
                        source, state, report, reader, fallback_charset, counter
                    )
                    reader.release(source)
                    counter.end_part(source.size)
    return report


def verify_files(destination: PathLike, paths: Collection[str]) -> VerifyReport:
    """Check only the files `paths` of a mail home, relative to it.

    This is what `verify_tree` does with every file, for an update that wrote few.
    """
    target = full_path(destination)
    report = VerifyReport(destination=target.as_posix())
    with MergeState(target / STATE_DIR_NAME / STATE_FILE_NAME) as state:
        for record in state.files():
            if record.path in paths:
                _check_file(target, record, report, ByteCounter(None))
    return report


def _check_files(
    target: Path,
    state: MergeState,
    report: VerifyReport,
    counter: ByteCounter,
) -> None:
    for record in state.files():
        _check_file(target, record, report, counter)
        counter.end_part(record.size)


def _check_file(
    target: Path, record: FileRecord, report: VerifyReport, counter: ByteCounter
) -> None:
    path = target / record.path
    report.files += 1
    if not path.is_file():
        report.problems.append(VerifyProblem("missing", record.path, "not found"))
        return
    size = path.stat().st_size
    if size != record.size:
        detail = f"{size:,} bytes; the merge wrote {record.size:,}"
        report.problems.append(VerifyProblem("size", record.path, detail))
        return
    if record.key is None:
        return
    count = _count_messages(path, counter)
    report.messages += count
    if count != record.messages:
        detail = f"{count:,} messages; the merge wrote {record.messages:,}"
        report.problems.append(VerifyProblem("count", record.path, detail))


def _count_messages(path: Path, counter: ByteCounter) -> int:
    count = 0
    with path.open("rb") as stream:
        for message in iter_mbox(stream):
            count += 1
            counter.add(len(message.data))
    return count


def _merged_sources(state: MergeState, report: VerifyReport) -> list[Mailbox]:
    """Return the sources that were merged to their end, and report the others."""
    merged: list[Mailbox] = []
    for record in state.sources():
        source = record.source
        if source.copy_of is not None:
            continue
        if record.done:
            merged.append(source)
            continue
        detail = record.error or "the merge did not reach its end; run it again"
        report.problems.append(VerifyProblem("unfinished", source.location, detail))
    return merged


def _check_source(
    source: Mailbox,
    state: MergeState,
    report: VerifyReport,
    reader: SourceReader,
    fallback_charset: str | None,
    counter: ByteCounter,
) -> None:
    report.sources += 1
    missing: list[int] = []
    unread: list[str] = []
    try:
        checks = reader.iter_checks(
            source, state.has_digest, fallback_charset=fallback_charset
        )
        for check in checks:
            counter.add(check.size_share)
            if check.error is not None:
                unread.append(check.error)
            elif check.fingerprint is not None:
                report.source_messages += 1
                if not state.has_digest(check.fingerprint):
                    missing.append(check.number)
    except SOURCE_ERRORS as exc:
        report.problems.append(VerifyProblem("unread", source.location, str(exc)))
        return
    if unread:
        detail = f"{len(unread):,} items cannot be read: {unread[0]}"
        report.problems.append(VerifyProblem("unread", source.location, detail))
    if missing:
        detail = f"{len(missing):,} emails not in the mail home: {_numbers(missing)}"
        report.problems.append(VerifyProblem("not-merged", source.location, detail))


def _numbers(numbers: Sequence[int]) -> str:
    shown: list[str] = []
    for number in numbers[:10]:
        shown.append(str(number))
    text = ", ".join(shown)
    if len(numbers) > 10:
        text += ", ..."
    return f"items {text}"
