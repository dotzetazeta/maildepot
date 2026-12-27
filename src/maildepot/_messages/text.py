"""Decode the text of emails: headers, bodies and attachment names.

Old mail often carries 8-bit text without saying which charset it is in.
Such text is read as UTF-8 when it is valid UTF-8, and otherwise in a
fallback charset: by default the code page of the system, such as
Windows-1254 on Turkish Windows, so that `ğ`, `ş` and `ı` come out right.
"""

from __future__ import annotations

import codecs
import html
import locale
import re
from collections.abc import Iterator
from dataclasses import dataclass
from email.errors import MessageError
from email.header import Header
from email.header import decode_header
from email.header import make_header
from email.message import Message
from html.parser import HTMLParser

__all__ = [
    "TEXT_ERRORS",
    "AttachmentInfo",
    "body_parts",
    "body_text",
    "decode_bytes",
    "decode_header_value",
    "html_to_text",
    "iter_attachments",
    "message_bytes",
    "part_filename",
    "part_text",
    "system_fallback_charset",
]

# What the email package and the codecs raise for text that is not what it
# claims to be, such as a charset name with a NUL character.
TEXT_ERRORS: tuple[type[Exception], ...] = (
    ValueError,
    LookupError,
    TypeError,
    AttributeError,
    MessageError,
    RecursionError,
)

_DEFAULT_FALLBACK = "cp1252"
_SURROGATE = re.compile("[\udc80-\udcff]")
_BLANK_LINES = re.compile(r"\n{3,}")
_SPACES = re.compile(r"[ \t\r\f\v]+")
_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "blockquote",
        "div",
        "dl",
        "dt",
        "dd",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tr",
        "ul",
    }
)
_SKIPPED_TAGS = frozenset({"script", "style", "head", "title"})
# Bodies Outlook keeps beside the text.
_RTF_TYPES = frozenset({"application/rtf", "text/rtf"})


def system_fallback_charset() -> str:
    """Return the charset for 8-bit text that is not UTF-8 on this system.

    That is the system's single-byte code page, such as `cp1254` on Turkish
    Windows, or `cp1252` where the system uses UTF-8.
    """
    try:
        name = locale.getencoding()  # type: ignore[attr-defined]
    except AttributeError:  # Python 3.10
        name = locale.getpreferredencoding(False)
    try:
        canonical = codecs.lookup(name).name
    except LookupError:
        return _DEFAULT_FALLBACK
    if canonical in ("utf-8", "ascii", "utf-16", "utf-32") or "utf" in canonical:
        return _DEFAULT_FALLBACK
    return canonical


def decode_bytes(data: bytes, charset: str | None, fallback: str | None = None) -> str:
    """Decode `data` in `charset`, else as UTF-8, else in `fallback`.

    `fallback` defaults to `system_fallback_charset()`. Bytes that do not fit
    become replacement characters, so this never fails.
    """
    if charset and charset.lower() not in ("unknown-8bit", "x-unknown"):
        try:
            return data.decode(charset)
        except (LookupError, ValueError):
            # ValueError is also raised for a name with a NUL character.
            pass
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    active = fallback or system_fallback_charset()
    try:
        return data.decode(active, errors="replace")
    except LookupError:
        return data.decode(_DEFAULT_FALLBACK, errors="replace")


def decode_header_value(value: object, fallback: str | None = None) -> str:
    """Return a header as text, with encoded words and raw 8-bit bytes decoded."""
    if value is None:
        return ""
    if isinstance(value, Header):
        # The parser returns a header with raw 8-bit bytes as a Header object
        # whose text would come out as replacement characters.
        pieces: list[str] = []
        for chunk, charset in _header_chunks(value):
            if isinstance(chunk, str):
                pieces.append(chunk)
            else:
                pieces.append(decode_bytes(chunk, charset, fallback))
        return "".join(pieces)
    text = _undo_surrogates(str(value), fallback)
    try:
        return str(make_header(decode_header(text)))
    except (LookupError, ValueError, MessageError):
        return text


def _header_chunks(value: Header) -> list[tuple[str | bytes, str | None]]:
    try:
        return list(decode_header(value))
    except (LookupError, ValueError, MessageError):
        return [(str(value), None)]


def part_text(part: Message, fallback: str | None = None) -> str:
    """Return the decoded text of one non-multipart part."""
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    try:
        charset = part.get_content_charset()
    except TEXT_ERRORS:
        charset = None
    return decode_bytes(payload, charset, fallback)


def body_text(message: Message, fallback: str | None = None) -> str:
    """Return the readable body of a message as plain text.

    The first `text/plain` body is used, else the first `text/html` body
    turned into text. Attachments, including attached emails, are left out.
    """
    plain: str | None = None
    rich: str | None = None
    for part in body_parts(message):
        content_type = part.get_content_type()
        if content_type == "text/plain" and plain is None:
            plain = part_text(part, fallback)
        elif content_type == "text/html" and rich is None:
            rich = part_text(part, fallback)
    if plain is not None and plain.strip():
        return plain.replace("\r\n", "\n")
    if rich is not None:
        return html_to_text(rich)
    return plain or ""


@dataclass(frozen=True)
class AttachmentInfo:
    """One attachment: its file name (or `None`), type and decoded bytes."""

    filename: str | None
    content_type: str
    data: bytes
    part: Message


def iter_attachments(
    message: Message, fallback: str | None = None
) -> Iterator[AttachmentInfo]:
    """Yield the attachments of a message, attached emails included.

    A part is an attachment when it has a file name, a `Content-Disposition:
    attachment`, or a type that is neither text nor multipart. RTF bodies that
    Outlook keeps beside the text are not attachments. An email that is itself
    a file, as some scanners send, is one attachment.
    """
    for part in message.walk():
        if part.is_multipart():
            if part.get_content_type() == "message/rfc822" and part is not message:
                yield _attached_message(part, fallback)
            continue
        if not _is_attachment(part):
            continue
        payload = part.get_payload(decode=True)
        data = payload if isinstance(payload, bytes) else b""
        yield AttachmentInfo(
            part_filename(part, fallback), part.get_content_type(), data, part
        )


def html_to_text(markup: str) -> str:
    """Return the text of an HTML body, with paragraphs and line breaks kept."""
    parser = _TextExtractor()
    try:
        parser.feed(markup)
        parser.close()
    except (AssertionError, ValueError):
        # Badly broken markup: fall back to removing the tags.
        return _tidy(html.unescape(re.sub(r"<[^>]*>", " ", markup)))
    return _tidy("".join(parser.pieces))


def _tidy(text: str) -> str:
    lines = []
    for line in text.split("\n"):
        lines.append(_SPACES.sub(" ", line).strip())
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip() + "\n"


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pieces: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping += 1
        elif tag == "br":
            self.pieces.append("\n")
        elif tag == "li":
            self.pieces.append("\n- ")
        elif tag in ("td", "th"):
            self.pieces.append("\t")
        elif tag in _BLOCK_TAGS:
            self.pieces.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping = max(0, self._skipping - 1)
        elif tag in _BLOCK_TAGS:
            self.pieces.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.pieces.append(data.replace("\n", " "))


def body_parts(message: Message) -> Iterator[Message]:
    """Yield the text parts of a message that are not attachments."""
    pending = [message]
    while pending:
        part = pending.pop(0)
        if part.get_content_type() == "message/rfc822" and part is not message:
            continue
        if part.is_multipart():
            children = part.get_payload()
            if isinstance(children, list):
                nested = [child for child in children if isinstance(child, Message)]
                pending[0:0] = nested
            continue
        if part.get_content_maintype() == "text" and not _is_attachment(part):
            yield part


def _is_attachment(part: Message) -> bool:
    content_type = part.get_content_type()
    if content_type in _RTF_TYPES:
        return False
    disposition = str(part.get("Content-Disposition", "")).split(";")[0]
    if disposition.strip().lower() == "attachment":
        return True
    if part.get_filename() is not None:
        return True
    return part.get_content_maintype() not in ("text", "multipart", "message")


def part_filename(part: Message, fallback: str | None) -> str | None:
    readable = _with_8bit_names(part, fallback)
    raw = readable.get_param("filename", header="Content-Disposition")
    if raw is None:
        raw = readable.get_param("name")
    if raw is None:
        return None
    if isinstance(raw, tuple):
        # RFC 2231: (charset, language, value)
        charset, _language, value = raw
        text = value
        if isinstance(value, str):
            data = value.encode("latin-1", errors="surrogateescape")
            text = decode_bytes(data, charset or None, fallback)
        return str(text) or None
    name = decode_header_value(str(raw).strip('"'), fallback)
    return name or None


def _with_8bit_names(part: Message, fallback: str | None) -> Message:
    """Return the two headers that can name a part, with 8-bit text decoded.

    Some programs write `filename="café.pdf"` without saying how it is encoded.
    """
    headers = Message()
    for name, value in part.raw_items():
        if name.lower() in ("content-type", "content-disposition"):
            text = str(value)
            if not text.isascii():
                data = text.encode("utf-8", errors="surrogateescape")
                text = decode_bytes(data, None, fallback)
            headers[name] = text
    return headers


def _attached_message(part: Message, fallback: str | None) -> AttachmentInfo:
    children = part.get_payload()
    inner = children[0] if isinstance(children, list) and children else None
    subject = ""
    data = b""
    if isinstance(inner, Message):
        subject = decode_header_value(inner.get("Subject", ""), fallback)
        data = message_bytes(inner)
    name = part_filename(part, fallback)
    if name is None and subject:
        name = subject[:80] + ".eml"
    return AttachmentInfo(name, "message/rfc822", data, part)


def message_bytes(message: Message) -> bytes:
    """Return a parsed message as bytes, also one the standard generator refuses.

    That one stops at a header or a text that does not fit its charset; the
    parts are then written as they were parsed.
    """
    try:
        return message.as_bytes()
    except TEXT_ERRORS:
        return _plain_bytes(message)


def _plain_bytes(message: Message) -> bytes:
    lines: list[bytes] = []
    for name, value in message.items():
        lines.append(_raw_bytes(f"{name}: {value}"))
    head = b"\n".join(lines) + b"\n\n"
    payload = message.get_payload()
    if not isinstance(payload, list):
        return head + _raw_bytes(str(payload or ""))
    children: list[bytes] = []
    for child in payload:
        if isinstance(child, Message):
            children.append(_plain_bytes(child))
    if message.get_content_maintype() != "multipart":
        return head + b"".join(children)
    separator = b"--" + _raw_bytes(str(message.get_boundary() or ""))
    body = b""
    for data in children:
        body += separator + b"\n" + data + b"\n"
    return head + body + separator + b"--\n"


def _raw_bytes(text: str) -> bytes:
    """Return text with the bytes the parser kept as surrogates put back."""
    return text.encode("utf-8", errors="surrogateescape")


def _undo_surrogates(text: str, fallback: str | None) -> str:
    """Return a header the parser read from raw 8-bit bytes as real text.

    Such a header holds each byte that is not ASCII as a surrogate. The bytes
    are decoded as UTF-8, or in the fallback charset when they are not UTF-8.
    """
    if text.isascii() or not _SURROGATE.search(text):
        return text
    data = text.encode("utf-8", errors="surrogateescape")
    return decode_bytes(data, None, fallback)
