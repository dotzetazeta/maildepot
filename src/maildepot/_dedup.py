"""Find duplicate emails by what they say, not by their bytes.

Two copies of one email rarely share bytes: a copy rebuilt from a PST has new
MIME boundaries, and a Thunderbird copy carries status headers. The
fingerprint is therefore taken from decoded content. With a Message-ID it is
the normalized Message-ID plus the digests of all attachments. Without one it
is the date, the sender, the subject, the body text and the attachments.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Hashable
from collections.abc import Iterator
from dataclasses import dataclass
from email import policy
from email.message import Message
from email.parser import BytesParser
from email.parser import Parser
from email.utils import getaddresses
from email.utils import parsedate_to_datetime
from typing import Literal

from maildepot._mbox import unquote_from_lines
from maildepot._text import decode_header_value
from maildepot._text import part_text

__all__ = [
    "DEDUP_SCOPES",
    "DedupScope",
    "DuplicateIndex",
    "MessageSummary",
    "fingerprint",
    "parse_message",
    "summarize",
]

DedupScope = Literal["folder", "account", "all"]
DEDUP_SCOPES: tuple[DedupScope, ...] = ("folder", "account", "all")

_DIGEST_BYTES = 16
_WHITESPACE = re.compile(r"\s+")
_HTML_TAG = re.compile(r"<[^>]*>")
# Bodies Outlook keeps beside the text, which a copy from another program lacks.
_IGNORED_PART_TYPES = frozenset({"application/rtf", "text/rtf"})
_PARSER = BytesParser(policy=policy.compat32)
_HEADER_PARSER = Parser(policy=policy.compat32)
_BLANK_LINE = re.compile(r"(\r?\n)\r?\n")
_MAX_DEPTH = 20
_LONE_CR = re.compile(r"\r(?!\n)")


@dataclass(frozen=True)
class MessageSummary:
    """The facts of one message needed to sort and deduplicate it.

    `fingerprint` is a 16-byte digest, `timestamp` the date in seconds since
    the epoch (or `None`), and `subject` the decoded subject.
    """

    fingerprint: bytes
    timestamp: float | None
    subject: str


def summarize(
    data: bytes, *, quoted: bool = True, fallback_charset: str | None = None
) -> MessageSummary:
    """Return the fingerprint, date and subject of a message.

    `data` is the message as bytes. With `quoted`, `>From ` lines are first
    unquoted the mboxrd way, as for a message read from an mbox file. Text in
    8-bit bytes without a charset is read as UTF-8, else in `fallback_charset`
    (default: the system's code page, see `system_fallback_charset`).
    """
    raw = unquote_from_lines(data) if quoted else data
    message = parse_message(raw)
    timestamp = _timestamp(message)
    subject = decode_header_value(message.get("Subject", ""), fallback_charset)
    return MessageSummary(
        fingerprint=_fingerprint_of(message, timestamp, subject, fallback_charset),
        timestamp=timestamp,
        subject=subject,
    )


def parse_message(data: bytes) -> Message:
    """Parse an email into the same `Message` tree as `email`'s parser.

    The standard parser reads a message line by line in Python, which is slow
    for large attachments. This one splits headers, MIME parts and boundaries
    with searches that run in C, and parses only the headers with the standard
    parser. A message it is not sure about (a broken structure, a digest, a
    lone carriage return) goes to the standard parser instead.
    """
    text = data.decode("ascii", errors="surrogateescape")
    message = None
    if "\r" not in text or _LONE_CR.search(text) is None:
        message = _parse_text(text, depth=0)
    if message is None:
        return _PARSER.parsebytes(data)
    return message


def _parse_text(text: str, *, depth: int) -> Message | None:
    if depth > _MAX_DEPTH:
        return None
    if text.startswith(("\n", "\r\n")):
        header_text = ""
        body = text[text.index("\n") + 1 :]
    else:
        blank = _BLANK_LINE.search(text)
        if blank is None:
            header_text, body = text, ""
        else:
            header_text = text[: blank.start() + len(blank.group(1))]
            body = text[blank.end() :]
    message = _HEADER_PARSER.parsestr(header_text, headersonly=True)
    if message.get_payload() or message.defects:
        # A line that is not a header ended the headers early.
        return None
    maintype = message.get_content_maintype()
    if maintype == "multipart":
        parts = _split_parts(message, body, depth=depth)
        if parts is None:
            return None
        payload: list[Message | str] = list(parts)
        message.set_payload(payload)
    elif maintype == "message":
        if message.get_content_type() != "message/rfc822":
            return None
        inner = _parse_text(body, depth=depth + 1)
        if inner is None:
            return None
        message.set_payload([inner])
    else:
        message.set_payload(body)
    return message


def _boundary_lines(body: str, separator: str) -> Iterator[tuple[int, int, bool]]:
    """Yield `(start, end, is_last)` of each boundary line of a multipart body.

    A boundary line starts with `separator`, may end it with `--` (the last
    one) and trailing blanks, and nothing else. `end` is past its line ending.
    """
    position = body.find(separator)
    while position != -1:
        after = position + len(separator)
        is_line_start = position == 0 or body[position - 1] == "\n"
        is_last = body.startswith("--", after)
        if is_last:
            after += 2
        while after < len(body) and body[after] in " \t":
            after += 1
        if body.startswith("\r\n", after):
            line_end = after + 2
        elif body.startswith("\n", after) or after == len(body):
            line_end = after + 1
        else:
            line_end = -1
        if is_line_start and line_end != -1:
            yield position, min(line_end, len(body)), is_last
        position = body.find(separator, position + 1)


def _split_parts(message: Message, body: str, *, depth: int) -> list[Message] | None:
    boundary = message.get_boundary()
    if not boundary or message.get_content_subtype() == "digest":
        return None
    parts: list[Message] = []
    start: int | None = None
    for line_start, line_end, is_last in _boundary_lines(body, "--" + boundary):
        if start is not None:
            end = line_start
            # The line ending before a boundary belongs to the boundary.
            if body.endswith("\r\n", start, end):
                end -= 2
            elif body.endswith("\n", start, end):
                end -= 1
            part = _parse_text(body[start:end], depth=depth + 1)
            if part is None:
                return None
            parts.append(part)
        if is_last:
            return parts
        start = line_end
    # No closing boundary: leave the odd cases to the standard parser.
    return None


def fingerprint(data: bytes, *, quoted: bool = True) -> bytes:
    """Return the 16-byte fingerprint of a message (see `summarize`)."""
    return summarize(data, quoted=quoted).fingerprint


class DuplicateIndex:
    """Remember fingerprints per scope and tell which messages were seen before.

    Each first copy is stored with a `marker` chosen by the caller, such as
    where it came from, which `check` returns for every later copy.
    """

    def __init__(self) -> None:
        self._seen: dict[Hashable, dict[bytes, int]] = {}
        self.duplicates = 0

    def check(self, scope: Hashable, digest: bytes, marker: int) -> int | None:
        """Return the marker of the first copy of `digest` in `scope`, or record it.

        Returns `None` when the message is new in `scope`.
        """
        seen = self._seen.setdefault(scope, {})
        first = seen.get(digest)
        if first is not None:
            self.duplicates += 1
            return first
        seen[digest] = marker
        return None


def _fingerprint_of(
    message: Message,
    timestamp: float | None,
    subject: str,
    fallback: str | None = None,
) -> bytes:
    digest = hashlib.blake2b(digest_size=_DIGEST_BYTES)
    message_id = _normalized_message_id(message.get("Message-ID", ""))
    if message_id:
        digest.update(b"id\x00" + message_id.encode("utf-8", errors="replace"))
    else:
        sender = _normalized_sender(message.get("From", ""))
        body = _body_text(message, fallback)
        fields = ["content", str(int(timestamp or 0)), sender, _squeeze(subject), body]
        for value in fields:
            digest.update(value.encode("utf-8", errors="replace") + b"\x00")
    for attachment_digest in _attachment_digests(message):
        digest.update(attachment_digest)
    return digest.digest()


def _normalized_message_id(value: str) -> str:
    cleaned = _squeeze(str(value)).strip().strip("<>").strip()
    return cleaned.lower()


def _normalized_sender(value: str) -> str:
    addresses = getaddresses([str(value)])
    for _name, address in addresses:
        if address:
            return address.lower()
    return _squeeze(str(value)).lower()


def _timestamp(message: Message) -> float | None:
    value = message.get("Date")
    if not value:
        return None
    try:
        moment = parsedate_to_datetime(str(value))
    except (TypeError, ValueError, IndexError):
        return None
    if moment is None:
        return None
    try:
        return moment.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def _attachment_digests(message: Message) -> list[bytes]:
    digests: list[bytes] = []
    for part in message.walk():
        if part.is_multipart():
            continue
        if not _is_attachment(part):
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            continue
        digests.append(hashlib.blake2b(payload, digest_size=_DIGEST_BYTES).digest())
    digests.sort()
    return digests


def _is_attachment(part: Message) -> bool:
    content_type = part.get_content_type()
    if content_type in _IGNORED_PART_TYPES:
        return False
    if part.get_filename():
        return True
    return part.get_content_maintype() not in ("text", "message", "multipart")


def _body_text(message: Message, fallback: str | None = None) -> str:
    html: str | None = None
    for part in message.walk():
        if part.is_multipart() or part.get_filename():
            continue
        content_type = part.get_content_type()
        if content_type == "text/plain":
            return _squeeze(part_text(part, fallback))
        if content_type == "text/html" and html is None:
            html = _HTML_TAG.sub(" ", part_text(part, fallback))
    if html is None:
        return ""
    return _squeeze(html)


def _squeeze(value: str) -> str:
    return _WHITESPACE.sub(" ", value).strip()
