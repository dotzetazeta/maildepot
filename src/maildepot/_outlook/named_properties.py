"""Resolve the named properties of a PST or OST file.

Outlook keeps most fields of contacts, appointments and tasks as named
properties: a property set GUID plus a number or a name, which each file maps
to its own property id from 0x8000 up. The map is stored in the file's
name-to-id map ([MS-PST] 2.4.7): a GUID stream, an entry stream of 8-byte
entries and a string stream for names.
"""

from __future__ import annotations

import datetime
import struct
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from maildepot._outlook.properties import PropertyBag
from maildepot._outlook.properties import RecordSet

__all__ = [
    "PSETID_ADDRESS",
    "PSETID_APPOINTMENT",
    "PSETID_COMMON",
    "PSETID_MEETING",
    "PSETID_TASK",
    "PS_PUBLIC_STRINGS",
    "NamedProperties",
    "NamedValues",
    "read_multi_strings",
]

PSETID_APPOINTMENT = uuid.UUID("00062002-0000-0000-c000-000000000046")
PSETID_TASK = uuid.UUID("00062003-0000-0000-c000-000000000046")
PSETID_ADDRESS = uuid.UUID("00062004-0000-0000-c000-000000000046")
PSETID_COMMON = uuid.UUID("00062008-0000-0000-c000-000000000046")
PSETID_MEETING = uuid.UUID("6ed8da90-450b-101b-98da-00aa003f1305")
PS_PUBLIC_STRINGS = uuid.UUID("00020329-0000-0000-c000-000000000046")
PS_MAPI = uuid.UUID("00020328-0000-0000-c000-000000000046")

_GUID_STREAM = 0x0002
_ENTRY_STREAM = 0x0003
_STRING_STREAM = 0x0004
_FIRST_NAMED_ID = 0x8000
_GUID_NONE = 0
_GUID_MAPI = 1
_GUID_PUBLIC_STRINGS = 2
_FIRST_STREAM_GUID = 3


@dataclass(frozen=True)
class _Name:
    guid: uuid.UUID
    key: int | str


class NamedProperties:
    """The property ids a file uses for named properties.

    An empty map, as for a file without one, resolves nothing.
    """

    def __init__(self, ids: dict[_Name, int] | None = None) -> None:
        self._ids = dict(ids or {})

    @classmethod
    def from_record_sets(cls, record_sets: Iterable[RecordSet]) -> NamedProperties:
        """Read the map from the record sets of the name-to-id map item."""
        streams: dict[int, bytes] = {}
        for record_set in record_sets:
            for entry in record_set.entries:
                if entry.entry_type in (_GUID_STREAM, _ENTRY_STREAM, _STRING_STREAM):
                    streams.setdefault(entry.entry_type, entry.data or b"")
        guids = _read_guids(streams.get(_GUID_STREAM, b""))
        strings = streams.get(_STRING_STREAM, b"")
        ids: dict[_Name, int] = {}
        entries = streams.get(_ENTRY_STREAM, b"")
        for offset in range(0, len(entries) - 7, 8):
            name = _read_entry(entries, offset, guids, strings)
            if name is None:
                continue
            index = int(struct.unpack_from("<H", entries, offset + 6)[0])
            ids.setdefault(name[0], _FIRST_NAMED_ID + index)
        return cls(ids)

    def __len__(self) -> int:
        return len(self._ids)

    def get(self, guid: uuid.UUID, key: int | str) -> int | None:
        """Return the property id of a named property, or `None` if unmapped."""
        if isinstance(key, str):
            key = key.lower()
        return self._ids.get(_Name(guid, key))


class NamedValues:
    """Read the named properties of one item by property set and number."""

    def __init__(self, properties: PropertyBag, names: NamedProperties) -> None:
        self.properties = properties
        self.names = names

    def text(self, guid: uuid.UUID, key: int | str) -> str | None:
        """Return a string property, or `None`."""
        prop_id = self.names.get(guid, key)
        if prop_id is None:
            return None
        return self.properties.text(prop_id)

    def integer(self, guid: uuid.UUID, key: int | str) -> int | None:
        """Return an integer or boolean property, or `None`."""
        prop_id = self.names.get(guid, key)
        if prop_id is None:
            return None
        return self.properties.integer(prop_id)

    def binary(self, guid: uuid.UUID, key: int | str) -> bytes | None:
        """Return the raw bytes of a property, or `None`."""
        prop_id = self.names.get(guid, key)
        if prop_id is None:
            return None
        return self.properties.binary(prop_id)

    def time(self, guid: uuid.UUID, key: int | str) -> datetime.datetime | None:
        """Return a time property in UTC, or `None`."""
        prop_id = self.names.get(guid, key)
        if prop_id is None:
            return None
        return self.properties.time(prop_id)

    def double(self, guid: uuid.UUID, key: int | str) -> float | None:
        """Return a floating point property, or `None`."""
        data = self.binary(guid, key)
        if data is None or len(data) != 8:
            return None
        return float(struct.unpack("<d", data)[0])

    def texts(self, guid: uuid.UUID, key: int | str) -> list[str]:
        """Return the strings of a multi-valued string property."""
        data = self.binary(guid, key)
        if data is None:
            return []
        return read_multi_strings(data)


def read_multi_strings(data: bytes) -> list[str]:
    """Return the strings of a multi-valued Unicode string property."""
    if len(data) < 4:
        return []
    count = int(struct.unpack_from("<I", data, 0)[0])
    if 4 + 4 * count > len(data):
        return []
    offsets = list(struct.unpack_from(f"<{count}I", data, 4))
    offsets.append(len(data))
    values: list[str] = []
    for index in range(count):
        raw = data[offsets[index] : offsets[index + 1]]
        values.append(raw.decode("utf-16-le", errors="replace").rstrip("\x00"))
    return values


def _read_guids(data: bytes) -> list[uuid.UUID]:
    guids: list[uuid.UUID] = []
    for offset in range(0, len(data) - 15, 16):
        guids.append(uuid.UUID(bytes_le=data[offset : offset + 16]))
    return guids


def _read_entry(
    entries: bytes, offset: int, guids: list[uuid.UUID], strings: bytes
) -> tuple[_Name] | None:
    property_id, flags = struct.unpack_from("<IH", entries, offset)
    guid = _guid_of(flags >> 1, guids)
    if guid is None:
        return None
    if not flags & 1:
        return (_Name(guid, int(property_id)),)
    if property_id + 4 > len(strings):
        return None
    length = int(struct.unpack_from("<I", strings, property_id)[0])
    start = property_id + 4
    raw = strings[start : start + length]
    return (_Name(guid, raw.decode("utf-16-le", errors="replace").lower()),)


def _guid_of(index: int, guids: list[uuid.UUID]) -> uuid.UUID | None:
    if index == _GUID_NONE:
        return None
    if index == _GUID_MAPI:
        return PS_MAPI
    if index == _GUID_PUBLIC_STRINGS:
        return PS_PUBLIC_STRINGS
    position = index - _FIRST_STREAM_GUID
    if position >= len(guids):
        return None
    return guids[position]
