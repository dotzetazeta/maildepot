"""Put attachments back that Apple Mail keeps apart from an email.

In a `.partial.emlx` file such an attachment is a part with the header
`X-Apple-Content-Length` and no content. The parts are found and filled in the
bytes of the email, so that everything else stays as it was received.
"""

from __future__ import annotations

import base64
import binascii
import quopri
import re
from collections.abc import Callable
from collections.abc import Iterator
from dataclasses import dataclass
from email import message_from_bytes
from email.message import Message

from maildepot._messages.text import part_filename

__all__ = ["StoredPart", "fill_parts", "has_parts_apart"]

_MOST_LEVELS = 50
_HEADER_END = re.compile(rb"\r?\n\r?\n")
_APPLE_HEADER = re.compile(
    rb"^X-Apple-Content-Length:[^\n]*(?:\n[ \t][^\n]*)*\n?",
    re.IGNORECASE | re.MULTILINE,
)
_BASE64_LINE_BYTES = 57


@dataclass(frozen=True)
class StoredPart:
    """The content of a part, and whether it is encoded as in the email."""

    data: bytes
    is_encoded: bool = False


# Finds a part by its number, such as `1.2`, and the name of its attachment.
FindPart = Callable[[str, str | None], StoredPart | None]


@dataclass(frozen=True)
class _Part:
    """An empty part: where its headers and its content are in the email."""

    number: str
    headers: Message
    start: int
    body: int
    end: int


def has_parts_apart(data: bytes) -> bool:
    """Return whether an email may have parts that are kept in other files."""
    return _APPLE_HEADER.search(data) is not None


def fill_parts(data: bytes, find: FindPart) -> tuple[bytes, list[str]]:
    """Return the email with its parts, and the names of those not found."""
    missing: list[str] = []
    pieces: list[bytes] = []
    done = 0
    for part in _empty_parts(data, 0, len(data), ()):
        name = part_filename(part.headers, None)
        stored = find(part.number, name)
        if stored is None:
            missing.append(name or f"part {part.number}")
            continue
        has_crlf = b"\r\n" in data[part.start : part.body]
        pieces.append(data[done : part.start])
        line_end = b"\r\n" if has_crlf else b"\n"
        head = _APPLE_HEADER.sub(b"", data[part.start : part.body])
        if not head.endswith(line_end * 2):
            # Nothing follows the headers, not even the empty line.
            head = head.rstrip(b"\r\n") + line_end * 2
        pieces.append(head)
        content = _encoded(stored, part.headers)
        if has_crlf:
            content = content.replace(b"\r\n", b"\n").replace(b"\n", line_end)
        pieces.append(content)
        done = part.end
    pieces.append(data[done:])
    return b"".join(pieces), missing


def _empty_parts(
    data: bytes, start: int, end: int, number: tuple[int, ...]
) -> Iterator[_Part]:
    """Yield the parts without content between `start` and `end`, in order.

    They are numbered as IMAP does it: 1.2 is the second part of the first.
    """
    match = _HEADER_END.search(data, start, end)
    body = end if match is None else match.end()
    headers = message_from_bytes(data[start:body])
    boundary = headers.get_boundary()
    if headers.get_content_maintype() == "multipart" and boundary:
        if len(number) < _MOST_LEVELS:
            separator = boundary.encode("ascii", errors="surrogateescape")
            for index, (first, last) in enumerate(
                _ranges(data, body, end, separator), start=1
            ):
                yield from _empty_parts(data, first, last, (*number, index))
        return
    if "X-Apple-Content-Length" in headers and not data[body:end].strip():
        text = ".".join(str(level) for level in number) or "1"
        yield _Part(text, headers, start, body, end)


def _ranges(
    data: bytes, start: int, end: int, boundary: bytes
) -> Iterator[tuple[int, int]]:
    """Yield where each part of a multipart body starts and ends."""
    line = re.compile(
        rb"(?:^|(?<=\n))--" + re.escape(boundary) + rb"(--)?[ \t]*(?:\r?\n|\Z)"
    )
    first: int | None = None
    for match in line.finditer(data, start, end):
        if first is not None:
            yield first, max(first, _before_line_end(data, match.start()))
        if match.group(1):
            return
        first = match.end()
    if first is not None:
        yield first, end


def _before_line_end(data: bytes, position: int) -> int:
    """Return where the line before `position` ends; its end is the separator's."""
    if data[position - 2 : position] == b"\r\n":
        return position - 2
    return position - 1


def _encoded(stored: StoredPart, headers: Message) -> bytes:
    """Return the content as the headers of the part say it is encoded."""
    encoding = str(headers.get("Content-Transfer-Encoding", "")).strip().lower()
    if encoding == "base64":
        if stored.is_encoded and _is_base64(stored.data):
            return stored.data.strip()
        return _base64_lines(stored.data)
    if encoding == "quoted-printable" and not stored.is_encoded:
        return quopri.encodestring(stored.data)
    return stored.data


def _is_base64(data: bytes) -> bool:
    try:
        base64.b64decode(b"".join(data.split()), validate=True)
    except binascii.Error:
        return False
    return True


def _base64_lines(data: bytes) -> bytes:
    lines: list[bytes] = []
    for start in range(0, len(data), _BASE64_LINE_BYTES):
        lines.append(base64.b64encode(data[start : start + _BASE64_LINE_BYTES]))
    return b"\n".join(lines)
