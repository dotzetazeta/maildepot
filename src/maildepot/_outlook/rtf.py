"""Unpack the compressed RTF body of an Outlook item ([MS-OXRTFCP])."""

from __future__ import annotations

import struct
from collections.abc import Iterator

__all__ = ["decompress_rtf"]

_COMPRESSED = b"LZFu"
_UNCOMPRESSED = b"MELA"
_HEADER = struct.Struct("<II4sI")
_WINDOW = 4096
# What every reader and writer starts with, so that short texts pack well.
_START = (
    rb"{\rtf1\ansi\mac\deff0\deftab720{\fonttbl;}{\f0\fnil \froman \fswiss "
    rb"\fmodern \fscript \fdecor MS Sans SerifSymbolArialTimes New RomanCourier"
    rb"{\colortbl\red0\green0\blue0" + b"\r\n" + rb"\par \pard\plain\f0\fs20\b\i\u"
    rb"\tab\tx"
)


def decompress_rtf(data: bytes) -> bytes:
    """Return the RTF text; raises `ValueError` if `data` is not such a body."""
    if len(data) < _HEADER.size:
        raise ValueError("compressed RTF is too short")
    _packed_size, size, kind, _checksum = _HEADER.unpack_from(data)
    content = data[_HEADER.size :]
    if kind == _UNCOMPRESSED:
        return content[:size]
    if kind != _COMPRESSED:
        raise ValueError("not compressed RTF")
    window = bytearray(_START.ljust(_WINDOW, b" "))
    write_at = len(_START)
    result = bytearray()
    for token in _tokens(content):
        if isinstance(token, bytes):
            window[write_at] = token[0]
            found = token
        else:
            start = token >> 4
            if start == write_at:
                break
            found = _copy(window, start, write_at, (token & 0xF) + 2)
        write_at = (write_at + len(found)) % _WINDOW
        result += found
    return bytes(result[:size])


def _tokens(content: bytes) -> Iterator[bytes | int]:
    """Yield single bytes, and references to earlier text as numbers.

    Each run of eight is led by a byte whose bits tell which is which.
    """
    position = 0
    while position < len(content):
        control = content[position]
        position += 1
        for bit in range(8):
            length = 2 if control >> bit & 1 else 1
            token = content[position : position + length]
            if len(token) < length:
                return
            position += length
            yield token if length == 1 else int.from_bytes(token, "big")


def _copy(window: bytearray, start: int, write_at: int, length: int) -> bytes:
    """Repeat earlier text, which may run into what this copy itself writes."""
    copied = bytearray()
    for offset in range(length):
        value = window[(start + offset) % _WINDOW]
        copied.append(value)
        window[(write_at + offset) % _WINDOW] = value
    return bytes(copied)
