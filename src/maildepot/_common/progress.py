"""Progress meters counted in megabytes, with a percentage."""

from __future__ import annotations

from collections.abc import Iterable
from collections.abc import Iterator
from contextlib import contextmanager

from crawler.tools import ProgressMeter

__all__ = ["MEGABYTE", "ByteCounter", "megabytes", "reading_meter"]

MEGABYTE = 1024 * 1024


def megabytes(size: int) -> int:
    """Return `size` bytes in whole megabytes, at least 1 for a size above 0.

    The size is rounded down, as `ByteCounter` counts, so that a meter with
    this total reaches it.
    """
    if size <= 0:
        return 0
    return max(1, size // MEGABYTE)


class ByteCounter:
    """Advance a meter whose unit is megabytes as bytes are processed.

    `meter` may be `None`, so that callers count without checking for one.
    """

    def __init__(self, meter: ProgressMeter | None) -> None:
        self.meter = meter
        self.total = 0
        self._shown = 0
        self._part = 0

    def add(self, size: int) -> None:
        """Count `size` more bytes."""
        self.total += size
        self._part += size
        if self.meter is None:
            return
        shown = self.total // MEGABYTE
        if shown > self._shown:
            self.meter.advance(shown - self._shown)
            self._shown = shown

    def end_part(self, size: int | None) -> None:
        """End one mail file of `size` bytes; count what its items left out.

        The items of a mail file stand for a little less than all of it, and one
        that is left early for much less.
        """
        rest = (size or 0) - self._part
        if rest > 0:
            self.add(rest)
        self._part = 0


@contextmanager
def reading_meter(
    label: str, sizes: Iterable[int | None], *, enabled: bool
) -> Iterator[ByteCounter]:
    """Show a meter for reading mail files of `sizes` bytes, and count for it."""
    total = 0
    for size in sizes:
        total += size or 0
    meter = ProgressMeter(label, total=megabytes(total), unit="MB", enabled=enabled)
    with meter:
        yield ByteCounter(meter)
