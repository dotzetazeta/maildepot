"""MAPI properties: tags, value decoding and the property context of a heap.

Outlook stores every message, recipient and attachment as a set of MAPI
properties. `PropertyBag` holds the raw values of one such item, keyed by
property id, and decodes them on request. Properties are read either from the
record sets of the PST library or, for Outlook items attached to other items,
from the raw heap of the attached item with `parse_property_context`.
"""

from __future__ import annotations

import codecs
import datetime
import struct
from collections.abc import Iterable
from dataclasses import dataclass
from dataclasses import field
from typing import Protocol

__all__ = [
    "PropertyBag",
    "PropertyValue",
    "RecordEntry",
    "RecordSet",
    "codec_for_codepage",
    "mime_charset_for_codepage",
    "parse_property_context",
]

# Property ids, as in [MS-OXPROPS].
PR_IMPORTANCE = 0x0017
PR_MESSAGE_CLASS = 0x001A
PR_SUBJECT = 0x0037
PR_CLIENT_SUBMIT_TIME = 0x0039
PR_SENT_REPRESENTING_NAME = 0x0042
PR_SENT_REPRESENTING_ADDRTYPE = 0x0064
PR_SENT_REPRESENTING_EMAIL_ADDRESS = 0x0065
PR_RECEIVED_BY_ADDRTYPE = 0x0075
PR_RECEIVED_BY_EMAIL_ADDRESS = 0x0076
PR_RCVD_REPRESENTING_ADDRTYPE = 0x0077
PR_RCVD_REPRESENTING_EMAIL_ADDRESS = 0x0078
PR_TRANSPORT_MESSAGE_HEADERS = 0x007D
PR_RECIPIENT_TYPE = 0x0C15
PR_SENDER_NAME = 0x0C1A
PR_SENDER_ADDRTYPE = 0x0C1E
PR_SENDER_EMAIL_ADDRESS = 0x0C1F
PR_DISPLAY_BCC = 0x0E02
PR_DISPLAY_CC = 0x0E03
PR_DISPLAY_TO = 0x0E04
PR_MESSAGE_DELIVERY_TIME = 0x0E06
PR_MESSAGE_FLAGS = 0x0E07
PR_BODY = 0x1000
PR_RTF_COMPRESSED = 0x1009
PR_HTML = 0x1013
PR_INTERNET_MESSAGE_ID = 0x1035
PR_INTERNET_REFERENCES = 0x1039
PR_IN_REPLY_TO_ID = 0x1042
PR_DISPLAY_NAME = 0x3001
PR_ADDRTYPE = 0x3002
PR_EMAIL_ADDRESS = 0x3003
PR_CREATION_TIME = 0x3007
PR_LAST_MODIFICATION_TIME = 0x3008
PR_IPM_SUBTREE_ENTRYID = 0x35E0
PR_IPM_OUTBOX_ENTRYID = 0x35E2
PR_IPM_WASTEBASKET_ENTRYID = 0x35E3
PR_IPM_SENTMAIL_ENTRYID = 0x35E4
PR_VIEWS_ENTRYID = 0x35E5
PR_COMMON_VIEWS_ENTRYID = 0x35E6
PR_FINDER_ENTRYID = 0x35E7
PR_IPM_DRAFTS_ENTRYID = 0x36D7
PR_ATTACH_DATA = 0x3701
PR_ATTACH_FILENAME = 0x3704
PR_ATTACH_METHOD = 0x3705
PR_ATTACH_LONG_FILENAME = 0x3707
PR_ATTACH_LONG_PATHNAME = 0x370D
PR_ATTACH_MIME_TAG = 0x370E
PR_ATTACH_CONTENT_ID = 0x3712
PR_SMTP_ADDRESS = 0x39FE
PR_INTERNET_CPID = 0x3FDE
PR_MESSAGE_CODEPAGE = 0x3FFD
PR_SENDER_SMTP_ADDRESS = 0x5D01
PR_SENT_REPRESENTING_SMTP_ADDRESS = 0x5D02
PR_RECEIVED_BY_SMTP_ADDRESS = 0x5D07
PR_RCVD_REPRESENTING_SMTP_ADDRESS = 0x5D08

# Property types.
PT_SHORT = 0x0002
PT_LONG = 0x0003
PT_FLOAT = 0x0004
PT_DOUBLE = 0x0005
PT_CURRENCY = 0x0006
PT_APPTIME = 0x0007
PT_ERROR = 0x000A
PT_BOOLEAN = 0x000B
PT_OBJECT = 0x000D
PT_I8 = 0x0014
PT_STRING8 = 0x001E
PT_UNICODE = 0x001F
PT_SYSTIME = 0x0040
PT_CLSID = 0x0048
PT_BINARY = 0x0102

_INLINE_TYPES = frozenset({PT_SHORT, PT_LONG, PT_FLOAT, PT_ERROR, PT_BOOLEAN})
_FILETIME_EPOCH = datetime.datetime(1601, 1, 1, tzinfo=datetime.timezone.utc)

# Windows code pages whose MIME charset name differs from "windows-<n>".
_MIME_CHARSETS: dict[int, str] = {
    20127: "us-ascii",
    20866: "koi8-r",
    21866: "koi8-u",
    28591: "iso-8859-1",
    28592: "iso-8859-2",
    28593: "iso-8859-3",
    28594: "iso-8859-4",
    28595: "iso-8859-5",
    28596: "iso-8859-6",
    28597: "iso-8859-7",
    28598: "iso-8859-8",
    28599: "iso-8859-9",
    28603: "iso-8859-13",
    28605: "iso-8859-15",
    50220: "iso-2022-jp",
    51932: "euc-jp",
    51949: "euc-kr",
    65000: "utf-7",
    65001: "utf-8",
    932: "shift_jis",
    936: "gb2312",
    949: "ks_c_5601-1987",
    950: "big5",
    1200: "utf-16le",
    54936: "gb18030",
}
_FALLBACK_CODEPAGE = 1252

# The heap-on-node and B-tree-on-heap structures of [MS-PST] 2.3.1 and 2.3.2.
_HEAP_SIGNATURE = 0xEC
_PROPERTY_CONTEXT_SIGNATURE = 0xBC
_BTREE_SIGNATURE = 0xB5
_PROPERTY_RECORD_KEY_SIZE = 2
_PROPERTY_RECORD_DATA_SIZE = 6


class RecordEntry(Protocol):
    """One property as the PST library exposes it."""

    entry_type: int
    value_type: int
    data: bytes | None


class RecordSet(Protocol):
    """The properties of one item as the PST library exposes them."""

    entries: Iterable[RecordEntry]


@dataclass(frozen=True)
class PropertyValue:
    """The raw value of one property: its type and its bytes."""

    value_type: int
    data: bytes | None


@dataclass
class PropertyBag:
    """The MAPI properties of one message, recipient or attachment.

    `values` maps each property id to its raw value. `codepage` decodes 8-bit
    strings. `missing` holds the ids of properties that exist but could not be
    read, such as values stored outside the heap of an attached Outlook item.
    """

    values: dict[int, PropertyValue] = field(default_factory=dict)
    codepage: int = _FALLBACK_CODEPAGE
    missing: set[int] = field(default_factory=set)

    @classmethod
    def from_record_sets(
        cls, record_sets: Iterable[RecordSet], *, codepage: int = _FALLBACK_CODEPAGE
    ) -> PropertyBag:
        """Return the properties of `record_sets`; the first value of an id wins."""
        bag = cls(codepage=codepage)
        for record_set in record_sets:
            for entry in record_set.entries:
                if entry.entry_type in bag.values:
                    continue
                bag.values[entry.entry_type] = PropertyValue(
                    value_type=entry.value_type, data=entry.data
                )
        bag.codepage = bag.message_codepage(default=codepage)
        return bag

    def has(self, prop_id: int) -> bool:
        """Return whether the property is present, readable or not."""
        if prop_id in self.values:
            return True
        return prop_id in self.missing

    def text(self, prop_id: int) -> str | None:
        """Return a string property, or `None` if it is absent or not a string."""
        value = self.values.get(prop_id)
        if value is None or value.data is None:
            return None
        if value.value_type == PT_UNICODE:
            return _strip_terminator(value.data.decode("utf-16-le", errors="replace"))
        if value.value_type == PT_STRING8:
            return _strip_terminator(_decode_string8(value.data, self.codepage))
        return None

    def subject(self) -> str | None:
        """Return the subject without the prefix marker a PST may store in it.

        A PST subject can start with `\\x01` and the length of a prefix such as
        `RE: ` ([MS-PST] 2.5.3.1.1); the two marker characters are removed.
        """
        text = self.text(PR_SUBJECT)
        if text is not None and text.startswith("\x01"):
            return text[2:]
        return text

    def binary(self, prop_id: int) -> bytes | None:
        """Return the bytes of a property, or `None` if it is absent."""
        value = self.values.get(prop_id)
        if value is None:
            return None
        return value.data

    def integer(self, prop_id: int) -> int | None:
        """Return an integer or boolean property, or `None` if it is absent."""
        value = self.values.get(prop_id)
        if value is None or value.data is None:
            return None
        if value.value_type == PT_SHORT:
            return int(struct.unpack_from("<h", value.data)[0])
        if value.value_type in (PT_LONG, PT_ERROR):
            return int(struct.unpack_from("<i", value.data)[0])
        if value.value_type == PT_BOOLEAN:
            return int(value.data[0] != 0)
        if value.value_type == PT_I8:
            return int(struct.unpack_from("<q", value.data)[0])
        return None

    def time(self, prop_id: int) -> datetime.datetime | None:
        """Return a time property in UTC, or `None` if it is absent or invalid."""
        value = self.values.get(prop_id)
        if value is None or value.data is None or value.value_type != PT_SYSTIME:
            return None
        ticks = struct.unpack_from("<Q", value.data)[0]
        if ticks == 0:
            return None
        try:
            return _FILETIME_EPOCH + datetime.timedelta(microseconds=ticks // 10)
        except OverflowError:
            return None

    def node_id(self, prop_id: int) -> int | None:
        """Return the node id at the end of an entry id property, if there is one."""
        data = self.binary(prop_id)
        if data is None or len(data) < 24:
            return None
        return int(struct.unpack_from("<I", data, len(data) - 4)[0])

    def message_codepage(self, *, default: int = _FALLBACK_CODEPAGE) -> int:
        """Return the code page of the message's 8-bit strings."""
        for prop_id in (PR_MESSAGE_CODEPAGE, PR_INTERNET_CPID):
            value = self.integer(prop_id)
            if value:
                return value
        return default


def codec_for_codepage(codepage: int) -> str:
    """Return the Python codec for a Windows code page, Windows-1252 if unknown."""
    candidates = [f"cp{codepage}"]
    if codepage in _MIME_CHARSETS:
        candidates.insert(0, _MIME_CHARSETS[codepage])
    for candidate in candidates:
        try:
            return codecs.lookup(candidate).name
        except LookupError:
            continue
    return f"cp{_FALLBACK_CODEPAGE}"


def mime_charset_for_codepage(codepage: int) -> str:
    """Return the MIME charset name for a Windows code page."""
    if codepage in _MIME_CHARSETS:
        return _MIME_CHARSETS[codepage]
    if 1250 <= codepage <= 1258:
        return f"windows-{codepage}"
    try:
        return codecs.lookup(f"cp{codepage}").name
    except LookupError:
        return f"windows-{_FALLBACK_CODEPAGE}"


def parse_property_context(
    data: bytes, *, codepage: int = _FALLBACK_CODEPAGE
) -> PropertyBag:
    """Return the properties stored in the heap of a property context.

    `data` is the heap of one item, such as the raw data of an Outlook item
    attached to a message. Values stored in sub-nodes of the item (long bodies,
    the recipient and attachment tables) cannot be reached from the heap alone;
    their ids are put in `missing`. Raises `ValueError` if `data` is not the
    heap of a property context.
    """
    heap = _Heap(data)
    if heap.client_signature != _PROPERTY_CONTEXT_SIGNATURE:
        raise ValueError("not a property context heap")
    bag = PropertyBag(codepage=codepage)
    for prop_id, value_type, reference in heap.property_records():
        _add_heap_value(bag, heap, prop_id, value_type, reference)
    bag.codepage = bag.message_codepage(default=codepage)
    return bag


def _add_heap_value(
    bag: PropertyBag, heap: _Heap, prop_id: int, value_type: int, reference: bytes
) -> None:
    if value_type in _INLINE_TYPES:
        bag.values[prop_id] = PropertyValue(value_type=value_type, data=reference)
        return
    handle = int(struct.unpack("<I", reference)[0])
    if handle == 0:
        bag.values[prop_id] = PropertyValue(value_type=value_type, data=b"")
        return
    value = heap.allocation(handle)
    if value is None:
        bag.missing.add(prop_id)
        return
    bag.values[prop_id] = PropertyValue(value_type=value_type, data=value)


class _Heap:
    """A heap-on-node whose data fits in its first block."""

    def __init__(self, data: bytes) -> None:
        if len(data) < 12 or data[2] != _HEAP_SIGNATURE:
            raise ValueError("not a heap-on-node")
        self._data = data
        self.client_signature = data[3]
        self._user_root = int(struct.unpack_from("<I", data, 4)[0])
        page_map = int(struct.unpack_from("<H", data, 0)[0])
        if page_map + 4 > len(data):
            raise ValueError("heap page map out of range")
        count = int(struct.unpack_from("<H", data, page_map)[0])
        offsets_end = page_map + 4 + 2 * (count + 1)
        if offsets_end > len(data):
            raise ValueError("heap page map out of range")
        self._offsets = struct.unpack_from(f"<{count + 1}H", data, page_map + 4)

    def allocation(self, handle: int) -> bytes | None:
        """Return the bytes of a heap allocation, or `None` for a sub-node."""
        if handle & 0x1F:
            # Not a heap id but a sub-node id: the value lives outside the heap.
            return None
        index = (handle >> 5) & 0x7FF
        block = handle >> 16
        if block != 0 or index == 0 or index >= len(self._offsets):
            return None
        start = self._offsets[index - 1]
        end = self._offsets[index]
        if start > end or end > len(self._data):
            return None
        return self._data[start:end]

    def property_records(self) -> list[tuple[int, int, bytes]]:
        """Return `(prop_id, value_type, reference)` for every property."""
        header = self.allocation(self._user_root)
        if header is None or len(header) < 8 or header[0] != _BTREE_SIGNATURE:
            raise ValueError("property context has no B-tree header")
        key_size = header[1]
        data_size = header[2]
        levels = header[3]
        root = int(struct.unpack_from("<I", header, 4)[0])
        if key_size != _PROPERTY_RECORD_KEY_SIZE:
            raise ValueError(f"unexpected property key size: {key_size}")
        if data_size != _PROPERTY_RECORD_DATA_SIZE:
            raise ValueError(f"unexpected property record size: {data_size}")
        records: list[tuple[int, int, bytes]] = []
        if root != 0:
            self._collect(root, levels, records)
        return records

    def _collect(
        self, handle: int, level: int, records: list[tuple[int, int, bytes]]
    ) -> None:
        node = self.allocation(handle)
        if node is None:
            raise ValueError("property B-tree node outside the heap")
        if level > 0:
            # Index records: a 2-byte key and the heap id of the next level.
            for offset in range(0, len(node) - 5, 6):
                child = int(struct.unpack_from("<I", node, offset + 2)[0])
                self._collect(child, level - 1, records)
            return
        for offset in range(0, len(node) - 7, 8):
            prop_id, value_type = struct.unpack_from("<HH", node, offset)
            reference = node[offset + 4 : offset + 8]
            records.append((int(prop_id), int(value_type), reference))


def _decode_string8(data: bytes, codepage: int) -> str:
    codec = codec_for_codepage(codepage)
    try:
        return data.decode(codec)
    except UnicodeDecodeError:
        if codec != "utf-8":
            return data.decode(codec, errors="replace")
    # Some programs write UTF-8 as the code page, but not as the text.
    return data.decode(codec_for_codepage(_FALLBACK_CODEPAGE), errors="replace")


def _strip_terminator(text: str) -> str:
    return text.rstrip("\x00")
