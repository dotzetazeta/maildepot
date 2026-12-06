from __future__ import annotations

import pytest

from helpers import PR_BODY
from helpers import PR_SUBJECT
from helpers import _property_context_heap
from maildepot._properties import PT_BOOLEAN
from maildepot._properties import PT_UNICODE
from maildepot._properties import parse_property_context


def test_parse_property_context_reads_heap_values() -> None:
    subject = "Forwarded".encode("utf-16-le")
    heap = _property_context_heap(
        [
            (PR_SUBJECT, PT_UNICODE, subject),
            (0x0E1B, PT_BOOLEAN, b"\x01\x00\x00\x00"),
            (PR_BODY, PT_UNICODE, None),
        ]
    )

    properties = parse_property_context(heap)

    assert properties.text(PR_SUBJECT) == "Forwarded"
    assert properties.integer(0x0E1B) == 1
    assert properties.missing == {PR_BODY}


def test_parse_property_context_rejects_other_data() -> None:
    with pytest.raises(ValueError):
        parse_property_context(b"not a heap at all")
