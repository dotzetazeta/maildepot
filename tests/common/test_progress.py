from __future__ import annotations

from crawler.tools import ProgressMeter

from maildepot._common.progress import MEGABYTE
from maildepot._common.progress import ByteCounter
from maildepot._common.progress import megabytes


def test_byte_counter_advances_in_megabytes() -> None:
    meter = ProgressMeter("test", unit="MB", enabled=False)
    counter = ByteCounter(meter)

    counter.add(MEGABYTE - 1)
    counter.add(1)
    counter.add(MEGABYTE * 2 + 5)

    assert meter.completed == 3
    assert megabytes(0) == 0
    assert megabytes(10) == 1
    assert megabytes(MEGABYTE * 5 + 10) == 5
