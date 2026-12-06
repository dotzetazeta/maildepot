"""Progress meters counted in megabytes."""

from __future__ import annotations

from crawler import ProgressMeter

__all__ = ["MEGABYTE", "ByteCounter", "megabytes"]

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

    def add(self, size: int) -> None:
        """Count `size` more bytes."""
        self.total += size
        if self.meter is None:
            return
        shown = self.total // MEGABYTE
        if shown > self._shown:
            self.meter.advance(shown - self._shown)
            self._shown = shown
