"""Check that a merged tree is complete and unchanged.

`verify_tree` compares the files of a tree with what its merges recorded:
every file must exist with the size of the last run, and every mbox file
must hold as many messages as were written to it. With `deep`, it also reads
every source again and checks that each of its emails is in the tree, as
itself or as a copy that was left out as a duplicate.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from crawler import DEFAULT_EXTRACTION_LIMITS
from crawler import ExtractionLimits
from crawler import ProgressMeter

from maildepot._dedup import summarize
from maildepot._exceptions import DestinationError
from maildepot._mbox import iter_mbox
from maildepot._reading import SourceReader
from maildepot._sources import SOURCE_ERRORS
from maildepot._state import STATE_DIR_NAME
from maildepot._state import STATE_FILE_NAME
from maildepot._state import MergeState

__all__ = ["VerifyProblem", "VerifyReport", "verify_tree"]

logger = logging.getLogger(__name__)

PathLike = str | os.PathLike[str]


@dataclass(frozen=True)
class VerifyProblem:
    """One thing that is not as the merge left it.

    `kind` is `"missing"` (a file is gone), `"size"` (a file has another
    size), `"count"` (an mbox file holds another number of messages),
    `"unread"` (a source could not be read again) or `"not-merged"` (an email
    of a source is not in the tree). `path` is the file or source, and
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
    fallback_charset: str | None = None,
    progress: ProgressMeter | None = None,
) -> VerifyReport:
    """Check the tree at `destination` against the state its merges kept.

    Nothing is changed. Sources that no longer exist are reported as
    `"unread"` in a deep check. Raises `DestinationError` if `destination`
    holds no maildepot tree. Give the `fallback_charset` the merge used, if
    any. `progress` advances by one per message read.
    """
    target = Path(destination).expanduser().resolve()
    state_path = target / STATE_DIR_NAME / STATE_FILE_NAME
    if not state_path.is_file():
        raise DestinationError(f"no maildepot tree at {target}")
    report = VerifyReport(destination=target.as_posix())
    with MergeState(state_path, in_memory=True) as state:
        _check_files(target, state, report, progress)
        if deep:
            reader = SourceReader(
                limits=limits if limits is not None else DEFAULT_EXTRACTION_LIMITS
            )
            _check_sources(state, report, reader, fallback_charset, progress)
    return report


def _check_files(
    target: Path,
    state: MergeState,
    report: VerifyReport,
    progress: ProgressMeter | None,
) -> None:
    for record in state.files():
        path = target / record.path
        report.files += 1
        if not path.is_file():
            report.problems.append(VerifyProblem("missing", record.path, "not found"))
            continue
        size = path.stat().st_size
        if size != record.size:
            detail = f"{size:,} bytes; the merge wrote {record.size:,}"
            report.problems.append(VerifyProblem("size", record.path, detail))
            continue
        if record.key is None:
            continue
        count = _count_messages(path, progress)
        report.messages += count
        if count != record.messages:
            detail = f"{count:,} messages; the merge wrote {record.messages:,}"
            report.problems.append(VerifyProblem("count", record.path, detail))


def _count_messages(path: Path, progress: ProgressMeter | None) -> int:
    count = 0
    with path.open("rb") as stream:
        for _message in iter_mbox(stream):
            count += 1
            if progress is not None:
                progress.advance()
    return count


def _check_sources(
    state: MergeState,
    report: VerifyReport,
    reader: SourceReader,
    fallback_charset: str | None,
    progress: ProgressMeter | None,
) -> None:
    for record in state.sources():
        source = record.source
        if source.copy_of is not None or not record.done:
            continue
        report.sources += 1
        missing: list[int] = []
        try:
            for item in reader.iter_items(source):
                if progress is not None:
                    progress.advance()
                if item.error is not None or not item.is_mail:
                    continue
                report.source_messages += 1
                summary = summarize(
                    item.data,
                    quoted=item.is_quoted,
                    fallback_charset=fallback_charset,
                )
                if not state.has_digest(summary.fingerprint):
                    missing.append(item.number)
        except SOURCE_ERRORS as exc:
            report.problems.append(VerifyProblem("unread", source.location, str(exc)))
            continue
        if missing:
            detail = f"{len(missing):,} emails not in the tree: {_numbers(missing)}"
            report.problems.append(VerifyProblem("not-merged", source.location, detail))


def _numbers(numbers: Sequence[int]) -> str:
    shown: list[str] = []
    for number in numbers[:10]:
        shown.append(str(number))
    text = ", ".join(shown)
    if len(numbers) > 10:
        text += ", ..."
    return f"items {text}"
