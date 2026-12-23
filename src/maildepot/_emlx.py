"""Read `.emlx` files, in which Apple Mail keeps each email.

Such a file has the length of the email on its first line, then the email,
then a property list with its flags.
"""

from __future__ import annotations

import plistlib
import re
from dataclasses import dataclass
from xml.parsers.expat import ExpatError

__all__ = ["EmlxMessage", "parse_emlx"]

_FLAG_READ = 1 << 0
_FLAG_DELETED = 1 << 1
_LENGTH_LINE = re.compile(rb"^\s*(\d+)\s*\r?\n")
_STATUS_HEADER = re.compile(rb"^(?:x-mozilla-)?status:", re.IGNORECASE | re.MULTILINE)
_HEADER_END = re.compile(rb"\r?\n\r?\n")
# Apple Mail marks a part it keeps apart from the email with this header.
_STORED_APART = re.compile(rb"^X-Apple-Content-Length:", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class EmlxMessage:
    """The email of an `.emlx` file.

    `data` is the email, with its flags as the headers other programs use.
    `has_parts_apart` tells that Apple Mail keeps attachments in files beside
    it, so that `data` names them but does not hold them.
    """

    data: bytes
    has_parts_apart: bool = False


def parse_emlx(content: bytes) -> EmlxMessage:
    """Return the email; raises `ValueError` if `content` is not such a file."""
    match = _LENGTH_LINE.match(content)
    if match is None:
        raise ValueError("not an Apple Mail file: it does not start with a length")
    end = match.end() + int(match.group(1))
    if end > len(content):
        raise ValueError("the file ends before the email does")
    data = content[match.end() : end]
    flags = _flags(content[end:])
    header_end = _HEADER_END.search(data)
    headers = data if header_end is None else data[: header_end.start()]
    if flags is not None and not _STATUS_HEADER.search(headers):
        data = _status_headers(flags, b"\r\n" in headers) + data
    return EmlxMessage(data, _STORED_APART.search(data) is not None)


def _flags(plist: bytes) -> int | None:
    try:
        values = plistlib.loads(plist.strip())
    except (ValueError, ExpatError, plistlib.InvalidFileException):
        return None
    flags = values.get("flags") if isinstance(values, dict) else None
    if not isinstance(flags, int):
        return None
    return flags


def _status_headers(flags: int, has_crlf: bool) -> bytes:
    status = b"RO" if flags & _FLAG_READ else b"O"
    mozilla = 0
    if flags & _FLAG_READ:
        mozilla |= 0x0001
    if flags & _FLAG_DELETED:
        mozilla |= 0x0008
    end = b"\r\n" if has_crlf else b"\n"
    return b"Status: " + status + end + b"X-Mozilla-Status: %04x" % mozilla + end
