"""Share the reading of large mail files among several processes.

The library that reads PST files, and the conversion of their items, use one
processor each. A `WorkerPool` gives ranges of items to worker processes and
returns the results in order, so the result is the same as with one process.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Iterator
from concurrent.futures import BrokenExecutor
from concurrent.futures import Executor
from concurrent.futures import Future
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures import wait
from dataclasses import dataclass
from dataclasses import replace
from typing import TypeVar

from maildepot._outlook.pst import PstFile
from maildepot._reading.checks import ItemCheck
from maildepot._reading.checks import MimeItem
from maildepot._reading.checks import check_mime_items
from maildepot._reading.checks import check_pst_item
from maildepot._reading.item import PstSelection
from maildepot._reading.item import SourceItem
from maildepot._reading.item import iter_pst_file_items
from maildepot._scan.mailbox import Mailbox

__all__ = ["CHUNK_ITEMS", "PstRange", "WorkerPool", "pst_ranges"]

# Items per task: enough to keep a worker busy, few enough to stay in order.
CHUNK_ITEMS = 64
_TASKS_PER_WORKER = 3

_Task = TypeVar("_Task")
_Result = TypeVar("_Result")

# The file each worker process has open. A worker reads one file at a time,
# and opening a large PST takes a while, so it is kept open between tasks.
_worker_file: dict[str, PstFile] = {}


@dataclass(frozen=True)
class PstRange:
    """The items of the PST file at `path` numbered `start + 1` to `stop`."""

    path: str
    source: Mailbox
    selection: PstSelection
    start: int
    stop: int
    fallback_charset: str | None = None


def pst_ranges(whole: PstRange) -> Iterator[PstRange]:
    """Split a range of items into ranges of `CHUNK_ITEMS`."""
    start = whole.start
    while start < whole.stop:
        stop = min(whole.stop, start + CHUNK_ITEMS)
        yield replace(whole, start=start, stop=stop)
        start = stop


class WorkerPool:
    """Worker processes that start when first needed and stay until `close`."""

    def __init__(self, workers: int) -> None:
        self.workers = max(1, workers)
        self._executor: Executor | None = None

    @property
    def is_parallel(self) -> bool:
        """Whether there is more than one worker."""
        return self.workers > 1

    def read_items(self, whole: PstRange) -> Iterator[SourceItem]:
        """Yield the items of a PST file in order."""
        for items in self._run(_read_range, pst_ranges(whole)):
            yield from items

    def check_items(self, whole: PstRange) -> Iterator[ItemCheck]:
        """Yield a check of each item of a PST file in order."""
        for checks in self._run(_check_range, pst_ranges(whole)):
            yield from checks

    def check_mime(
        self, batches: Iterable[list[MimeItem]], fallback_charset: str | None
    ) -> Iterator[ItemCheck]:
        """Yield a check of each item of other mail files in order."""
        tasks: Iterator[tuple[list[MimeItem], str | None]] = (
            (batch, fallback_charset) for batch in batches
        )
        for checks in self._run(_check_batch, tasks):
            yield from checks

    def close(self) -> None:
        """Stop the worker processes, which also closes the files they have open."""
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=True)
            self._executor = None

    def _run(
        self, function: Callable[[_Task], _Result], tasks: Iterable[_Task]
    ) -> Iterator[_Result]:
        """Yield the result of each task in order.

        At most a few tasks per worker are given out ahead, so memory stays
        bounded however large the mail file is.
        """
        if self._executor is None:
            self._executor = ProcessPoolExecutor(max_workers=self.workers)
        executor = self._executor
        pending: deque[Future[_Result]] = deque()
        try:
            for task in tasks:
                pending.append(executor.submit(function, task))
                if len(pending) >= self.workers * _TASKS_PER_WORKER:
                    yield pending.popleft().result()
            while pending:
                yield pending.popleft().result()
        except BrokenExecutor:
            # A worker process died; the next mail file gets new ones.
            self.close()
            raise
        finally:
            # A cancelled future never counts as done once its pool is closed.
            running: list[Future[_Result]] = []
            for future in pending:
                if not future.cancel():
                    running.append(future)
            wait(running)


def _open_file(path: str) -> PstFile:
    pst_file = _worker_file.get(path)
    if pst_file is None:
        for other in _worker_file.values():
            other.close()
        _worker_file.clear()
        pst_file = PstFile(path)
        _worker_file[path] = pst_file
    return pst_file


def _read_range(task: PstRange) -> list[SourceItem]:
    """Convert the items of one range, in a worker process."""
    items: list[SourceItem] = []
    for item in iter_pst_file_items(
        _open_file(task.path), task.source, task.selection, task.start, task.stop
    ):
        if item.is_mail and item.message is not None:
            # The email holds the attachments already; do not send them twice.
            item.message = replace(item.message, attachments=[], rtf_body=None)
        items.append(item)
    return items


def _check_range(task: PstRange) -> list[ItemCheck]:
    """Check the items of one range, in a worker process."""
    checks: list[ItemCheck] = []
    entries = _open_file(task.path).iter_entries(start=task.start, stop=task.stop)
    for entry in entries:
        checks.append(check_pst_item(entry, task.source, task.fallback_charset))
    return checks


def _check_batch(task: tuple[list[MimeItem], str | None]) -> list[ItemCheck]:
    items, fallback_charset = task
    return check_mime_items(items, fallback_charset)
