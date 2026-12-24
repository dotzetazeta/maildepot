"""Read Outlook `.msg` files, each one item saved from Outlook.

A `.msg` file is an OLE file: a small file system with a stream per property
and a storage per recipient, attachment and attached item ([MS-OXMSG]). The
item is returned as the same `MapiMessage` a PST file gives, so everything
after it is shared. Needs the `olefile` package (the `msg` extra).
"""

from __future__ import annotations

import re
import struct
from collections.abc import Iterable
from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from maildepot._exceptions import MissingPackageError
from maildepot._messages.text import system_fallback_charset
from maildepot._outlook.email import ATTACH_EMBEDDED_MSG
from maildepot._outlook.email import MapiAttachment
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.named_properties import NamedProperties
from maildepot._outlook.properties import PR_ATTACH_DATA
from maildepot._outlook.properties import PR_ATTACH_METHOD
from maildepot._outlook.properties import PR_RTF_COMPRESSED
from maildepot._outlook.properties import PT_OBJECT
from maildepot._outlook.properties import PT_STRING8
from maildepot._outlook.properties import PT_UNICODE
from maildepot._outlook.properties import PropertyBag
from maildepot._outlook.properties import PropertyValue
from maildepot._outlook.properties import RecordEntry
from maildepot._outlook.properties import codec_for_codepage
from maildepot._outlook.rtf import decompress_rtf
from maildepot._scan.kinds import OLE_MAGIC

__all__ = ["read_msg", "require_olefile"]

_PROPERTY_STREAM = "__properties_version1.0"
_NAME_STORAGE = "__nameid_version1.0"
_RECIPIENT_PREFIX = "__recip_version1.0_#"
_ATTACHMENT_PREFIX = "__attach_version1.0_#"
# The bytes before the first property, for each kind of storage.
_FILE_HEADER = 32
_EMBEDDED_HEADER = 24
_PART_HEADER = 8
_PROPERTY = struct.Struct("<HHI8s")
_MULTIPLE = 0x1000
# The types whose value is in the property stream itself, with their length.
_FIXED_LENGTHS = {
    0x0002: 2,
    0x0003: 4,
    0x0004: 4,
    0x0005: 8,
    0x0006: 8,
    0x0007: 8,
    0x000A: 4,
    0x000B: 1,
    0x0014: 8,
    0x0040: 8,
}
_NAME_STREAMS = (0x0002, 0x0003, 0x0004)
_PT_BINARY = 0x0102
_MAX_DEPTH = 20
_CODEPAGE = re.compile(r"(?:cp|windows-?)(\d+)$")

_Path = tuple[str, ...]


@dataclass
class _Entry:
    """A property as `NamedProperties` reads it from a PST file."""

    entry_type: int
    value_type: int
    data: bytes | None


@dataclass
class _Entries:
    entries: Iterable[RecordEntry]


def require_olefile() -> Any:
    """Return the olefile package; raises `MissingPackageError` if it is missing."""
    try:
        import olefile
    except ImportError as exc:
        raise MissingPackageError(
            "Outlook .msg files need the olefile package: pip install maildepot[msg]"
        ) from exc
    return olefile


def read_msg(
    data: bytes, *, fallback_charset: str | None = None
) -> tuple[MapiMessage, NamedProperties]:
    """Return the item in a `.msg` file and the names of its named properties.

    Raises `ValueError` if `data` is not a whole `.msg` file.
    """
    olefile = require_olefile()
    if not data.startswith(OLE_MAGIC):
        raise ValueError("not an Outlook message file, or its start is damaged")
    codepage = _codepage_of(fallback_charset or system_fallback_charset())
    try:
        with olefile.OleFileIO(BytesIO(data)) as opened:
            store = _Store(opened)
            if not store.has((_PROPERTY_STREAM,)):
                raise ValueError("an OLE file without an Outlook item")
            message = store.message((), _FILE_HEADER, codepage, depth=0)
            return message, store.names()
    except (OSError, IndexError, struct.error) as exc:
        raise ValueError(f"the file is damaged: {exc}") from exc


def _codepage_of(charset: str) -> int:
    match = _CODEPAGE.match(charset.lower())
    if match is None:
        return 1252
    return int(match.group(1))


class _Store:
    """An open `.msg` file."""

    def __init__(self, opened: Any) -> None:
        self._file = opened
        self._children: dict[_Path, list[str]] = {}
        self._paths: set[_Path] = set()
        for parts in opened.listdir(streams=True, storages=True):
            path = tuple(parts)
            self._paths.add(path)
            self._children.setdefault(path[:-1], []).append(path[-1])

    def has(self, path: _Path) -> bool:
        return path in self._paths

    def message(
        self, place: _Path, header: int, codepage: int, *, depth: int
    ) -> MapiMessage:
        """Return the item stored in the storage `place`."""
        properties = self._properties(place, header, codepage)
        message = MapiMessage(properties=properties)
        codepage = properties.codepage
        for name in self._parts(place, _RECIPIENT_PREFIX):
            message.recipients.append(
                self._properties((*place, name), _PART_HEADER, codepage)
            )
        for name in self._parts(place, _ATTACHMENT_PREFIX):
            message.attachments.append(
                self._attachment((*place, name), codepage, depth=depth)
            )
        compressed = properties.binary(PR_RTF_COMPRESSED)
        if compressed:
            try:
                message.rtf_body = decompress_rtf(compressed)
            except ValueError:
                properties.missing.add(PR_RTF_COMPRESSED)
        return message

    def names(self) -> NamedProperties:
        """Return the ids of the named properties of the file."""
        entries: list[RecordEntry] = []
        for stream in _NAME_STREAMS:
            path = (_NAME_STORAGE, _stream_name(stream, _PT_BINARY))
            if self.has(path):
                entries.append(_Entry(stream, _PT_BINARY, self._read(path)))
        return NamedProperties.from_record_sets([_Entries(entries)])

    def _attachment(self, place: _Path, codepage: int, *, depth: int) -> MapiAttachment:
        properties = self._properties(place, _PART_HEADER, codepage)
        inner = (*place, _stream_name(PR_ATTACH_DATA, PT_OBJECT))
        is_item = properties.integer(PR_ATTACH_METHOD) == ATTACH_EMBEDDED_MSG
        if is_item and self.has((*inner, _PROPERTY_STREAM)) and depth < _MAX_DEPTH:
            embedded = self.message(inner, _EMBEDDED_HEADER, codepage, depth=depth + 1)
            return MapiAttachment(properties=properties, embedded=embedded)
        return MapiAttachment(
            properties=properties, data=properties.binary(PR_ATTACH_DATA)
        )

    def _parts(self, place: _Path, prefix: str) -> list[str]:
        names: list[str] = []
        for name in self._children.get(place, []):
            if name.startswith(prefix):
                names.append(name)
        return sorted(names)

    def _properties(self, place: _Path, header: int, codepage: int) -> PropertyBag:
        bag = PropertyBag(codepage=codepage)
        for prop_id, value_type, value in self._records(place, header):
            data = self._value(place, prop_id, value_type, value)
            if data is None:
                bag.missing.add(prop_id)
            else:
                bag.values.setdefault(prop_id, PropertyValue(value_type, data))
        bag.codepage = bag.message_codepage(default=codepage)
        return bag

    def _records(self, place: _Path, header: int) -> Iterator[tuple[int, int, bytes]]:
        path = (*place, _PROPERTY_STREAM)
        if not self.has(path):
            return
        stream = self._read(path)
        for offset in range(header, len(stream) - _PROPERTY.size + 1, _PROPERTY.size):
            value_type, prop_id, _flags, value = _PROPERTY.unpack_from(stream, offset)
            yield prop_id, value_type, value

    def _value(
        self, place: _Path, prop_id: int, value_type: int, value: bytes
    ) -> bytes | None:
        """Return the bytes of a property as a PST file holds them."""
        length = _FIXED_LENGTHS.get(value_type)
        if length is not None:
            return value[:length]
        path = (*place, _stream_name(prop_id, value_type))
        if value_type in (PT_UNICODE | _MULTIPLE, PT_STRING8 | _MULTIPLE):
            return self._texts(path, value_type)
        if value_type == PT_OBJECT:
            return b""
        if not self.has(path):
            return None
        return self._read(path)

    def _texts(self, path: _Path, value_type: int) -> bytes:
        """Return several strings the way a PST file stores them together."""
        texts: list[bytes] = []
        while True:
            part = (*path[:-1], f"{path[-1]}-{len(texts):08X}")
            if not self.has(part):
                break
            data = self._read(part)
            if value_type == PT_STRING8 | _MULTIPLE:
                codec = codec_for_codepage(1252)
                data = data.decode(codec, errors="replace").encode("utf-16-le")
            texts.append(data)
        offset = 4 + 4 * len(texts)
        head = struct.pack("<I", len(texts))
        for data in texts:
            head += struct.pack("<I", offset)
            offset += len(data)
        return head + b"".join(texts)

    def _read(self, path: _Path) -> bytes:
        with self._file.openstream(list(path)) as stream:
            return bytes(stream.read())


def _stream_name(prop_id: int, value_type: int) -> str:
    return f"__substg1.0_{prop_id:04X}{value_type:04X}"
