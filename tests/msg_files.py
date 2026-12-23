"""Write small Outlook .msg files, which no package for Python can do."""

from __future__ import annotations

import struct
from collections.abc import Mapping
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field

_SECTOR = 512
_MINI_SECTOR = 64
_CUTOFF = 4096
_END = 0xFFFFFFFE
_FREE = 0xFFFFFFFF
_NO_ENTRY = 0xFFFFFFFF
_TEXT = 0x001F
_FIXED = {0x0002, 0x0003, 0x000B, 0x0040}

Storage = dict[str, "bytes | Storage"]


@dataclass
class MsgItem:
    """An item to write: `(property id, type)` to its value, and its parts."""

    values: Mapping[tuple[int, int], bytes]
    recipients: Sequence[Mapping[tuple[int, int], bytes]] = ()
    attachments: Sequence[Mapping[tuple[int, int], bytes]] = ()
    items: Sequence[MsgItem] = field(default_factory=tuple)
    names: Mapping[int, bytes] = field(default_factory=dict)


def texts(values: Mapping[int, str]) -> dict[tuple[int, int], bytes]:
    """Return text properties."""
    found: dict[tuple[int, int], bytes] = {}
    for prop_id, text in values.items():
        found[prop_id, _TEXT] = text.encode("utf-16-le")
    return found


def number(value: int) -> bytes:
    """Return the value of a number property."""
    return struct.pack("<i", value)


def msg_bytes(item: MsgItem) -> bytes:
    """Return the `.msg` file of an item."""
    root = _item_storage(item, header=32)
    names: Storage = {}
    for stream, data in item.names.items():
        names[f"__substg1.0_{stream:04X}0102"] = data
    root["__nameid_version1.0"] = names
    return ole_bytes(root)


def _item_storage(item: MsgItem, *, header: int) -> Storage:
    storage = _properties(item.values, header)
    for index, recipient in enumerate(item.recipients):
        storage[f"__recip_version1.0_#{index:08X}"] = _properties(recipient, 8)
    for index, attachment in enumerate(item.attachments):
        storage[f"__attach_version1.0_#{index:08X}"] = _properties(attachment, 8)
    for index, inner in enumerate(item.items, start=len(item.attachments)):
        part = _properties({(0x3705, 0x0003): number(5)}, 8)
        part["__substg1.0_3701000D"] = _item_storage(inner, header=24)
        storage[f"__attach_version1.0_#{index:08X}"] = part
    return storage


def _properties(values: Mapping[tuple[int, int], bytes], header: int) -> Storage:
    storage: Storage = {}
    records = b"\0" * header
    for (prop_id, value_type), value in values.items():
        inline = struct.pack("<I", len(value)).ljust(8, b"\0")
        if value_type in _FIXED:
            inline = value.ljust(8, b"\0")
        elif value_type & 0x1000:
            for index, part in enumerate(value.split(b"|")):
                name = f"__substg1.0_{prop_id:04X}{value_type:04X}-{index:08X}"
                storage[name] = part
        else:
            storage[f"__substg1.0_{prop_id:04X}{value_type:04X}"] = value
        records += struct.pack("<HHI", value_type, prop_id, 6) + inline
    storage["__properties_version1.0"] = records
    return storage


class _Sectors:
    """Streams in sectors of one size, and the chain of sectors of each."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.chain: list[int] = []
        self._body: list[bytes] = []

    def add(self, data: bytes) -> int:
        """Store a stream in sectors of its own; return the first one."""
        if not data:
            return _END
        first = len(self.chain)
        count = -(-len(data) // self.size)
        self._body.append(data.ljust(count * self.size, b"\0"))
        self.chain.extend(range(first + 1, first + count))
        self.chain.append(_END)
        return first

    def data(self) -> bytes:
        return b"".join(self._body)

    def table(self) -> bytes:
        table = struct.pack(f"<{len(self.chain)}I", *self.chain)
        count = -(-len(table) // _SECTOR)
        return table.ljust(count * _SECTOR, b"\xff")


def ole_bytes(root: Storage) -> bytes:
    """Return an OLE file with these streams and storages."""
    sectors = _Sectors(_SECTOR)
    small = _Sectors(_MINI_SECTOR)

    def add(data: bytes) -> int:
        """Store a stream, a short one in the mini stream; return where."""
        return (small if len(data) < _CUTOFF else sectors).add(data)

    entries: list[list[object]] = [["Root Entry", 5, _NO_ENTRY, _NO_ENTRY, _END, 0]]

    def add_storage(parent: int, storage: Storage) -> None:
        previous = None
        for name in sorted(storage):
            value = storage[name]
            index = len(entries)
            if isinstance(value, bytes):
                entries.append([name, 2, _NO_ENTRY, _NO_ENTRY, add(value), len(value)])
            else:
                entries.append([name, 1, _NO_ENTRY, _NO_ENTRY, 0, 0])
                add_storage(index, value)
            # The siblings are a chain to the right, which is a valid tree.
            if previous is None:
                entries[parent][3] = index
            else:
                entries[previous][2] = index
            previous = index

    add_storage(0, root)
    entries[0][4] = sectors.add(small.data())
    entries[0][5] = len(small.data())
    small_table = small.table()
    small_start = sectors.add(small_table)
    directory = b""
    for name, kind, right, child, start, size in entries:
        raw = str(name).encode("utf-16-le") + b"\0\0"
        directory += raw.ljust(64, b"\0")
        directory += struct.pack("<HBB", len(raw), kind, 1)
        directory += struct.pack("<III", _NO_ENTRY, right, child)
        directory += b"\0" * 36 + struct.pack("<IQ", start, size)
    directory_start = sectors.add(directory)
    fat_sectors = 1
    while (len(sectors.chain) + fat_sectors) * 4 > fat_sectors * _SECTOR:
        fat_sectors += 1
    fat_start = len(sectors.chain)
    sectors.chain.extend([0xFFFFFFFD] * fat_sectors)
    places = [fat_start + index for index in range(fat_sectors)]
    places += [_FREE] * (109 - fat_sectors)
    header = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 16
    header += struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 6
    header += struct.pack("<IIIII", 0, fat_sectors, directory_start, 0, _CUTOFF)
    header += struct.pack("<II", small_start, len(small_table) // _SECTOR)
    header += struct.pack("<II", _END, 0)
    header += struct.pack("<109I", *places)
    return header + sectors.data() + sectors.table()
