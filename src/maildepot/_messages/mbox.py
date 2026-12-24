"""Read and write mbox files, one message at a time.

Messages are kept as bytes. A message read from an mbox file is written back
exactly as it was read, so copying never changes it. A message built from a
PST is quoted the mboxrd way: a body line starting with `From `, after any
number of `>`, gets one more `>`.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

__all__ = [
    "MboxMessage",
    "format_from_line",
    "iter_mbox",
    "quote_from_lines",
    "unquote_from_lines",
]

_CHUNK_BYTES = 1024 * 1024
# A "From " line after a blank line; the match ends where the "From " starts.
_SEPARATOR = re.compile(rb"\n\r?\n(?=From )")
_SEPARATOR_OVERLAP = 8
_QUOTED_FROM = re.compile(rb"^(>*From )", re.MULTILINE)
# A separator that no blank line comes before, as some programs write it: a
# whole separator line with its date, followed by a header. A line of a body
# that only starts with "From " does not match.
_CLOSE_SEPARATOR = re.compile(
    rb"\n(?=From [^\r\n]*?"
    rb"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),? +"
    rb"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) +\d{1,2} +"
    rb"\d{1,2}:\d\d(?::\d\d)?[^\r\n]*\r?\n[!-9;-~]+:)"
)
_BYTE_ORDER_MARK = b"\xef\xbb\xbf"
_UNQUOTE_FROM = re.compile(rb"^>(>*From )", re.MULTILINE)


class BinaryReader(Protocol):
    """A binary stream that can be read."""

    def read(self, size: int = -1, /) -> bytes: ...


@dataclass(frozen=True)
class MboxMessage:
    """One message of an mbox file.

    `from_line` is the separator line without its line ending, such as
    `b"From - Mon Jan 01 00:00:00 2024"`. `data` is the message as stored,
    still quoted, with its line endings, without the blank line that
    separates it from the next message.
    """

    from_line: bytes
    data: bytes


def iter_mbox(stream: BinaryReader) -> Iterator[MboxMessage]:
    """Yield every message of an mbox stream, holding one message in memory.

    A line starting with `From ` starts a new message when it begins the
    stream or follows a blank line, and also without a blank line when it is a
    whole separator line with a date and a header follows it. Text before the
    first separator is ignored. The stream is read in large chunks and searched
    for separators, not split into lines, which keeps large mbox files fast.
    """
    for message in _iter_separated(stream):
        yield from _split_close_messages(message)


def _split_close_messages(message: MboxMessage) -> Iterator[MboxMessage]:
    """Yield the messages of `message` that follow each other without a blank line."""
    data = message.data
    if b"\nFrom " not in data:
        yield message
        return
    from_line = message.from_line
    start = 0
    for match in _CLOSE_SEPARATOR.finditer(data):
        yield MboxMessage(from_line, data[start : match.end()])
        line_end = data.index(b"\n", match.end())
        from_line = data[match.end() : line_end].rstrip(b"\r")
        start = line_end + 1
    yield MboxMessage(from_line, data[start:])


def _iter_separated(stream: BinaryReader) -> Iterator[MboxMessage]:
    """Yield the messages of an mbox stream that blank lines separate."""
    # Two line endings in front make a separator at the start of the stream look
    # like one that follows a blank line.
    buffer = b"\n\n"
    search_from = 0
    from_line: bytes | None = None
    message_start = 0
    is_done = False
    is_start = True
    while not is_done:
        # Drop what was used up, keeping the line ending before the message
        # (a separator may follow it) or the tail a separator may start in.
        if from_line is not None:
            keep_from = message_start - 1
        else:
            keep_from = max(0, len(buffer) - _SEPARATOR_OVERLAP)
        keep_from = min(keep_from, search_from)
        buffer = buffer[keep_from:]
        message_start -= keep_from
        search_from = max(0, search_from - keep_from)
        chunk = stream.read(_CHUNK_BYTES)
        if is_start:
            chunk = chunk.removeprefix(_BYTE_ORDER_MARK)
            is_start = False
        if chunk:
            buffer += chunk
        else:
            is_done = True
        while True:
            match = _SEPARATOR.search(buffer, search_from)
            if match is None:
                # Search again from the tail, where a separator may be cut off.
                search_from = max(search_from, len(buffer) - _SEPARATOR_OVERLAP)
                break
            line_end = buffer.find(b"\n", match.end())
            if line_end == -1 and not is_done:
                # The separator line goes on in the next chunk.
                search_from = match.start()
                break
            if from_line is not None:
                yield MboxMessage(from_line, buffer[message_start : match.start() + 1])
            if line_end == -1:
                line_end = len(buffer)
            from_line = buffer[match.end() : line_end].rstrip(b"\r\n")
            message_start = line_end + 1
            # The line ending of the separator line can start the next match.
            search_from = line_end
    if from_line is not None:
        yield MboxMessage(from_line, _without_last_blank(buffer[message_start:]))


def quote_from_lines(data: bytes) -> bytes:
    """Return `data` with every `>*From ` line quoted once more (mboxrd)."""
    if b"From " not in data:
        return data
    return _QUOTED_FROM.sub(rb">\1", data)


def unquote_from_lines(data: bytes) -> bytes:
    """Return `data` with one level of `>` removed from every `>+From ` line."""
    if b">From " not in data:
        return data
    return _UNQUOTE_FROM.sub(rb"\1", data)


def format_from_line(timestamp: float | None) -> bytes:
    """Return the separator line Thunderbird writes, such as `From - Mon Jan 01 ...`."""
    if timestamp is None:
        timestamp = 0.0
    try:
        moment = time.gmtime(timestamp)
    except (OverflowError, OSError, ValueError):
        moment = time.gmtime(0)
    return b"From - " + time.strftime("%a %b %d %H:%M:%S %Y", moment).encode("ascii")


def _without_last_blank(data: bytes) -> bytes:
    """Return `data` without a blank last line, which belongs to the mbox format."""
    if not data.endswith(b"\n"):
        return data
    start = data.rfind(b"\n", 0, len(data) - 1) + 1
    if data[start:] in (b"\n", b"\r\n"):
        return data[:start]
    return data
