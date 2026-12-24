from __future__ import annotations

import struct
from collections.abc import Callable

import pytest

from helpers import PR_BODY
from helpers import PR_SUBJECT
from helpers import _property_context_heap
from maildepot._outlook.properties import PR_MESSAGE_CODEPAGE
from maildepot._outlook.properties import PT_BINARY
from maildepot._outlook.properties import PT_BOOLEAN
from maildepot._outlook.properties import PT_DOUBLE
from maildepot._outlook.properties import PT_ERROR
from maildepot._outlook.properties import PT_I8
from maildepot._outlook.properties import PT_LONG
from maildepot._outlook.properties import PT_SHORT
from maildepot._outlook.properties import PT_STRING8
from maildepot._outlook.properties import PT_SYSTIME
from maildepot._outlook.properties import PT_UNICODE
from maildepot._outlook.properties import PropertyBag
from maildepot._outlook.properties import PropertyValue
from maildepot._outlook.properties import codec_for_codepage
from maildepot._outlook.properties import mime_charset_for_codepage
from maildepot._outlook.properties import parse_property_context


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


def _value(value_type: int, data: bytes | None) -> PropertyValue:
    return PropertyValue(value_type, data)


def test_property_bag_reads_each_value_type() -> None:
    properties = PropertyBag(
        values={
            1: _value(PT_STRING8, "Çağrı\0".encode("cp1254")),
            2: _value(PT_SHORT, struct.pack("<h", -2)),
            3: _value(PT_ERROR, struct.pack("<I", 0x8004010F)),
            4: _value(PT_I8, struct.pack("<q", 2**40)),
            5: _value(PT_DOUBLE, b"\0" * 8),
            6: _value(PT_SYSTIME, struct.pack("<Q", 0)),
            7: _value(PT_SYSTIME, struct.pack("<Q", 2**64 - 1)),
            8: _value(PT_UNICODE, None),
            PR_SUBJECT: _value(PT_UNICODE, "\x01\x04RE: news".encode("utf-16-le")),
            PR_MESSAGE_CODEPAGE: _value(PT_LONG, struct.pack("<i", 1254)),
        },
        missing={9},
    )
    properties.codepage = properties.message_codepage()

    assert properties.text(1) == "Çağrı"
    assert properties.text(2) is None
    assert properties.text(8) is None
    assert properties.integer(2) == -2
    assert properties.integer(3) == 0x8004010F - 2**32
    assert properties.integer(4) == 2**40
    assert properties.integer(5) is None
    assert properties.integer(8) is None
    assert properties.time(6) is None
    assert properties.time(7) is None
    assert properties.time(1) is None
    assert properties.subject() == "RE: news"
    assert properties.binary(99) is None
    assert properties.has(9) and not properties.has(99)
    assert properties.codepage == 1254


def test_codepages_map_to_codecs_and_charsets() -> None:
    assert codec_for_codepage(1254) == "cp1254"
    assert codec_for_codepage(65001) == "utf-8"
    assert codec_for_codepage(12345) == "cp1252"
    assert mime_charset_for_codepage(1251) == "windows-1251"
    assert mime_charset_for_codepage(65001) == "utf-8"
    assert mime_charset_for_codepage(437) == "cp437"
    assert mime_charset_for_codepage(12345) == "windows-1252"


def test_parse_property_context_keeps_empty_and_outside_values() -> None:
    heap = bytearray(_property_context_heap([(PR_SUBJECT, PT_UNICODE, b"x\0")]))
    # Point the subject at handle 0 (an empty value) and add a reference to an
    # allocation that does not exist.
    empty = _property_context_heap([(PR_SUBJECT, PT_BINARY, b"")])

    assert parse_property_context(bytes(heap)).text(PR_SUBJECT) == "x"
    assert parse_property_context(empty).binary(PR_SUBJECT) == b""


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda heap: heap[:3] + b"\x01" + heap[4:], "not a property context"),
        (lambda heap: b"\xff\xff" + heap[2:], "page map out of range"),
        (lambda heap: heap[:4] + b"\x00\x00\x00\x00" + heap[8:], "no B-tree header"),
    ],
)
def test_parse_property_context_rejects_damaged_heaps(
    change: Callable[[bytes], bytes], message: str
) -> None:
    heap = _property_context_heap([(PR_SUBJECT, PT_UNICODE, b"x\0")])

    with pytest.raises(ValueError, match=message):
        parse_property_context(change(heap))
