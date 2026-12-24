"""Fixtures shared by the tests."""

from __future__ import annotations

import pytest

from helpers import FakePff
from maildepot._outlook import pst as pst_module


@pytest.fixture
def fake_pff(monkeypatch: pytest.MonkeyPatch) -> FakePff:
    """Read PST files from fake folder trees instead of with libpff."""
    fake = FakePff()
    monkeypatch.setattr(pst_module, "pypff", fake)
    return fake
