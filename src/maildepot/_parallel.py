"""Read a PST or OST file with several processes at once.

Rebuilding emails from Outlook items takes most of the time of a merge, and
libpff reads one item at a time. Each worker process opens the file once and
converts a range of items; the ranges come back in order, so the items are
the same, in the same order, as when one process reads the file.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from concurrent.futures import Future
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from dataclasses import replace

from maildepot._pst import PstFile
from maildepot._source_item import PstSelection
from maildepot._source_item import SourceItem
from maildepot._source_item import iter_pst_file_items
from maildepot._sources import MailboxSource

__all__ = ["CHUNK_ITEMS", "iter_parallel_items"]

# Items per task: enough to keep a worker busy, few enough to stay in order.
CHUNK_ITEMS = 64
_TASKS_PER_WORKER = 3

# The file each worker process has open. A worker reads one file at a time,
# and opening a large PST takes a while, so it is kept open between tasks.
_worker_file: dict[str, PstFile] = {}


@dataclass(frozen=True)
class _Task:
    path: str
    source: MailboxSource
    selection: PstSelection
    start: int
    stop: int


def iter_parallel_items(
    path: str,
    source: MailboxSource,
    selection: PstSelection,
    workers: int,
    start: int,
    last: int,
) -> Iterator[SourceItem]:
    """Yield the items of the PST file at `path` numbered `start + 1` to `last`.

    `workers` processes read ranges of `CHUNK_ITEMS` items. At most a few
    ranges per worker are read ahead, so memory stays bounded however large
    the file is.
    """
    executor = ProcessPoolExecutor(max_workers=workers)
    pending: deque[Future[list[SourceItem]]] = deque()
    next_start = start
    try:
        while next_start < last or pending:
            while next_start < last and len(pending) < workers * _TASKS_PER_WORKER:
                stop = min(last, next_start + CHUNK_ITEMS)
                task = _Task(path, source, selection, next_start, stop)
                pending.append(executor.submit(_read_range, task))
                next_start = stop
            yield from pending.popleft().result()
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def _read_range(task: _Task) -> list[SourceItem]:
    """Convert the items of one range, in a worker process."""
    pst_file = _worker_file.get(task.path)
    if pst_file is None:
        for other in _worker_file.values():
            other.close()
        _worker_file.clear()
        pst_file = PstFile(task.path)
        _worker_file[task.path] = pst_file
    items: list[SourceItem] = []
    for item in iter_pst_file_items(
        pst_file, task.source, task.selection, task.start, task.stop
    ):
        if item.is_mail and item.message is not None:
            # The email holds the attachments already; do not send them twice.
            item.message = replace(item.message, attachments=[], rtf_body=None)
        items.append(item)
    return items
