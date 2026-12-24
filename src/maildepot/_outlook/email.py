"""Build an internet email (MIME) from the MAPI properties of an Outlook item.

A PST keeps no original MIME text: Outlook splits every message into
properties when it stores it. The email is rebuilt from them so that no content
is lost: the original transport headers of received mail, every body as stored
and every attachment byte for byte. Sent mail and drafts have no transport
headers, so their headers are built from the message and recipient properties.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import mimetypes
import re
from dataclasses import dataclass
from dataclasses import field
from email import policy
from email import quoprimime
from email.generator import BytesGenerator
from email.header import Header
from email.message import Message
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.parser import BytesParser
from email.utils import format_datetime
from email.utils import formataddr
from io import BytesIO

from maildepot._outlook.properties import PR_ADDRTYPE
from maildepot._outlook.properties import PR_ATTACH_CONTENT_ID
from maildepot._outlook.properties import PR_ATTACH_FILENAME
from maildepot._outlook.properties import PR_ATTACH_LONG_FILENAME
from maildepot._outlook.properties import PR_ATTACH_LONG_PATHNAME
from maildepot._outlook.properties import PR_ATTACH_METHOD
from maildepot._outlook.properties import PR_ATTACH_MIME_TAG
from maildepot._outlook.properties import PR_BODY
from maildepot._outlook.properties import PR_CLIENT_SUBMIT_TIME
from maildepot._outlook.properties import PR_CREATION_TIME
from maildepot._outlook.properties import PR_DISPLAY_BCC
from maildepot._outlook.properties import PR_DISPLAY_CC
from maildepot._outlook.properties import PR_DISPLAY_NAME
from maildepot._outlook.properties import PR_DISPLAY_TO
from maildepot._outlook.properties import PR_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_HTML
from maildepot._outlook.properties import PR_IMPORTANCE
from maildepot._outlook.properties import PR_IN_REPLY_TO_ID
from maildepot._outlook.properties import PR_INTERNET_CPID
from maildepot._outlook.properties import PR_INTERNET_MESSAGE_ID
from maildepot._outlook.properties import PR_INTERNET_REFERENCES
from maildepot._outlook.properties import PR_LAST_MODIFICATION_TIME
from maildepot._outlook.properties import PR_MESSAGE_CLASS
from maildepot._outlook.properties import PR_MESSAGE_DELIVERY_TIME
from maildepot._outlook.properties import PR_MESSAGE_FLAGS
from maildepot._outlook.properties import PR_RECIPIENT_TYPE
from maildepot._outlook.properties import PR_RTF_COMPRESSED
from maildepot._outlook.properties import PR_SENDER_ADDRTYPE
from maildepot._outlook.properties import PR_SENDER_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_SENDER_NAME
from maildepot._outlook.properties import PR_SENDER_SMTP_ADDRESS
from maildepot._outlook.properties import PR_SENT_REPRESENTING_ADDRTYPE
from maildepot._outlook.properties import PR_SENT_REPRESENTING_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_SENT_REPRESENTING_NAME
from maildepot._outlook.properties import PR_SENT_REPRESENTING_SMTP_ADDRESS
from maildepot._outlook.properties import PR_SMTP_ADDRESS
from maildepot._outlook.properties import PR_SUBJECT
from maildepot._outlook.properties import PR_TRANSPORT_MESSAGE_HEADERS
from maildepot._outlook.properties import PT_UNICODE
from maildepot._outlook.properties import PropertyBag
from maildepot._outlook.properties import mime_charset_for_codepage

__all__ = [
    "MAIL_CLASS_PREFIXES",
    "MapiAttachment",
    "MapiMessage",
    "attachment_filename",
    "attachment_type",
    "build_email",
    "build_headers",
    "is_mail_class",
    "property_names",
]

# Message classes that are email: notes, meeting requests and responses,
# posts and delivery reports. Contacts, appointments, tasks and notes are not.
MAIL_CLASS_PREFIXES = ("ipm.note", "ipm.schedule.meeting", "ipm.post", "report.")

ATTACH_BY_VALUE = 1
ATTACH_BY_REFERENCE = 2
ATTACH_BY_REF_RESOLVE = 3
ATTACH_BY_REF_ONLY = 4
ATTACH_EMBEDDED_MSG = 5
ATTACH_OLE = 6

MSGFLAG_READ = 0x0001
MSGFLAG_HASATTACH = 0x0010
RECIPIENT_TO = 1
RECIPIENT_CC = 2
RECIPIENT_BCC = 3

# Headers that describe the MIME structure; they are rebuilt, never copied.
_STRUCTURE_HEADERS = frozenset(
    {
        "mime-version",
        "content-type",
        "content-transfer-encoding",
        "content-disposition",
        "content-id",
        "content-description",
        "content-location",
    }
)
_IMPORTANCE_NAMES = {0: "low", 2: "high"}
# Readable names of the properties an attached item most often lacks.
_PROPERTY_NAMES = {
    PR_TRANSPORT_MESSAGE_HEADERS: "internet headers",
    PR_BODY: "text body",
    PR_RTF_COMPRESSED: "RTF body",
    PR_HTML: "HTML body",
    PR_DISPLAY_TO: "To",
    PR_DISPLAY_CC: "Cc",
    PR_SUBJECT: "subject",
}
_HEADER_START = re.compile(rb"^[!-9;-~]+:")
_SMIME_SIGNED_CLASS = "ipm.note.smime.multipartsigned"
_SMIME_CLASS = "ipm.note.smime"
_GENERATOR_POLICY = policy.compat32.clone(linesep="\n", max_line_length=78)
_BASE64_LINE = 76
_EMBEDDED_PARSER = BytesParser(policy=policy.compat32)


@dataclass
class MapiAttachment:
    """One attachment of an Outlook item.

    `data` holds the bytes of a file attachment. `embedded` holds an Outlook
    item attached to the message, such as a forwarded email.
    """

    properties: PropertyBag
    data: bytes | None = None
    embedded: MapiMessage | None = None


@dataclass
class MapiMessage:
    """An Outlook item as read from a PST: its properties, recipients and attachments.

    `rtf_body` is the decompressed RTF body, if the item has one.
    """

    properties: PropertyBag
    recipients: list[PropertyBag] = field(default_factory=list)
    attachments: list[MapiAttachment] = field(default_factory=list)
    rtf_body: bytes | None = None

    @property
    def message_class(self) -> str:
        """The message class, such as `IPM.Note`, or `IPM.Note` if it is absent."""
        return self.properties.text(PR_MESSAGE_CLASS) or "IPM.Note"


def is_mail_class(message_class: str) -> bool:
    """Return whether items of `message_class` are converted to email."""
    lowered = message_class.lower()
    for prefix in MAIL_CLASS_PREFIXES:
        if lowered.startswith(prefix):
            return True
    return False


def build_email(
    message: MapiMessage,
    *,
    extra_headers: list[tuple[str, str]] | None = None,
    issues: list[str] | None = None,
) -> bytes:
    """Return `message` as the bytes of an internet email, with LF line endings.

    `extra_headers` are added after the message's own headers. Problems that
    lose content, such as an attachment stored only as a link, are appended to
    `issues`.
    """
    found_issues = issues if issues is not None else []
    header_block = _header_block(message, extra_headers or [])
    entity = _content_entity(message, found_issues)
    return header_block + entity


def build_headers(
    message: MapiMessage, *, extra_headers: list[tuple[str, str]] | None = None
) -> bytes:
    """Return only the header block that `build_email` would start with.

    Reading addresses needs no bodies or attachments, so this is much faster.
    """
    return _header_block(message, extra_headers or [])


def _header_block(message: MapiMessage, extra_headers: list[tuple[str, str]]) -> bytes:
    properties = message.properties
    transport = properties.text(PR_TRANSPORT_MESSAGE_HEADERS)
    lines: list[bytes] = []
    if transport and transport.strip():
        lines.extend(_transport_header_lines(transport))
    else:
        for name, value in _synthesized_headers(message):
            lines.append(_format_header(name, value))
    flags = properties.integer(PR_MESSAGE_FLAGS) or 0
    if flags & MSGFLAG_READ:
        lines.append(b"Status: RO")
        lines.append(b"X-Mozilla-Status: 0001")
    else:
        lines.append(b"Status: O")
        lines.append(b"X-Mozilla-Status: 0000")
    for name, value in extra_headers:
        lines.append(_format_header(name, value))
    return b"\n".join(lines) + b"\n"


def _transport_header_lines(transport: str) -> list[bytes]:
    """Return the original header lines without the MIME structure headers."""
    raw = transport.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
    kept: list[bytes] = []
    is_skipping = False
    for line in raw.split(b"\n"):
        if not line.strip():
            if kept:
                break
            continue
        if line[:1] in (b" ", b"\t"):
            if not is_skipping and kept:
                kept.append(line)
            continue
        if not _HEADER_START.match(line):
            # Not a header line: a damaged header block. Keep it as a continuation.
            if not is_skipping and kept:
                kept.append(b" " + line)
            continue
        name = line.split(b":", 1)[0].decode("ascii").lower()
        is_skipping = name in _STRUCTURE_HEADERS
        if not is_skipping:
            kept.append(line)
    return kept


def _synthesized_headers(message: MapiMessage) -> list[tuple[str, str]]:
    properties = message.properties
    headers: list[tuple[str, str]] = []
    sent_at = _message_time(properties)
    if sent_at is not None:
        headers.append(("Date", format_datetime(sent_at)))
    sender = _sender_address(properties)
    if sender:
        headers.append(("From", sender))
    for name, kind, display_prop in (
        ("To", RECIPIENT_TO, PR_DISPLAY_TO),
        ("Cc", RECIPIENT_CC, PR_DISPLAY_CC),
        ("Bcc", RECIPIENT_BCC, PR_DISPLAY_BCC),
    ):
        addresses = _recipient_addresses(message.recipients, kind)
        if addresses:
            headers.append((name, ", ".join(addresses)))
        else:
            display = properties.text(display_prop)
            if display:
                headers.append((name, display))
    subject = properties.subject()
    if subject is not None:
        headers.append(("Subject", subject))
    for name, prop_id in (
        ("Message-ID", PR_INTERNET_MESSAGE_ID),
        ("In-Reply-To", PR_IN_REPLY_TO_ID),
        ("References", PR_INTERNET_REFERENCES),
    ):
        value = properties.text(prop_id)
        if value:
            headers.append((name, value))
    importance = properties.integer(PR_IMPORTANCE)
    if importance in _IMPORTANCE_NAMES:
        headers.append(("Importance", _IMPORTANCE_NAMES[importance]))
    headers.append(("X-MS-Message-Class", message.message_class))
    return headers


def _message_time(properties: PropertyBag) -> datetime.datetime | None:
    for prop_id in (
        PR_CLIENT_SUBMIT_TIME,
        PR_MESSAGE_DELIVERY_TIME,
        PR_LAST_MODIFICATION_TIME,
        PR_CREATION_TIME,
    ):
        value = properties.time(prop_id)
        if value is not None:
            return value
    return None


def _sender_address(properties: PropertyBag) -> str | None:
    for name_prop, smtp_prop, address_prop, type_prop in (
        (
            PR_SENT_REPRESENTING_NAME,
            PR_SENT_REPRESENTING_SMTP_ADDRESS,
            PR_SENT_REPRESENTING_EMAIL_ADDRESS,
            PR_SENT_REPRESENTING_ADDRTYPE,
        ),
        (
            PR_SENDER_NAME,
            PR_SENDER_SMTP_ADDRESS,
            PR_SENDER_EMAIL_ADDRESS,
            PR_SENDER_ADDRTYPE,
        ),
    ):
        name = properties.text(name_prop) or ""
        address = _smtp_address(properties, smtp_prop, address_prop, type_prop)
        if name or address:
            return _format_address(name, address)
    return None


def _recipient_addresses(recipients: list[PropertyBag], kind: int) -> list[str]:
    addresses: list[str] = []
    for recipient in recipients:
        if recipient.integer(PR_RECIPIENT_TYPE) != kind:
            continue
        name = recipient.text(PR_DISPLAY_NAME) or ""
        address = _smtp_address(
            recipient, PR_SMTP_ADDRESS, PR_EMAIL_ADDRESS, PR_ADDRTYPE
        )
        if name or address:
            addresses.append(_format_address(name, address))
    return addresses


def _smtp_address(
    properties: PropertyBag, smtp_prop: int, address_prop: int, type_prop: int
) -> str:
    smtp = properties.text(smtp_prop)
    if smtp:
        return smtp
    address = properties.text(address_prop) or ""
    address_type = (properties.text(type_prop) or "SMTP").upper()
    if address_type == "SMTP" and "@" in address:
        return address
    # An Exchange address (/O=ORG/OU=...) is not an internet address.
    return ""


def _format_address(name: str, address: str) -> str:
    if name == address:
        name = ""
    if not address:
        return _encoded_words(name)
    try:
        return formataddr((name, address), charset="utf-8")
    except UnicodeEncodeError:
        # The address itself is not ASCII; it is kept as UTF-8 text.
        if not name:
            return address
        return f"{_encoded_words(name)} <{address}>"


def _encoded_words(text: str) -> str:
    """Return `text` as RFC 2047 encoded words if it is not ASCII."""
    if text.isascii():
        return text
    return Header(text, "utf-8").encode()


def _format_header(name: str, value: str) -> bytes:
    flattened = " ".join(value.split())
    if flattened.isascii():
        return f"{name}: {flattened}".encode("ascii")
    if name in ("From", "To", "Cc", "Bcc"):
        # formataddr already encoded the names; what is left is UTF-8 text.
        return f"{name}: {flattened}".encode()
    encoded = Header(flattened, "utf-8", header_name=name).encode()
    return f"{name}: {encoded}".encode("ascii")


def _content_entity(message: MapiMessage, issues: list[str]) -> bytes:
    """Return the MIME headers and body of the content, starting with MIME-Version."""
    raw_signed = _signed_entity(message)
    if raw_signed is not None:
        return b"MIME-Version: 1.0\n" + raw_signed
    root = _content_part(message, issues)
    return b"MIME-Version: 1.0\n" + _generate(root)


def _signed_entity(message: MapiMessage) -> bytes | None:
    """Return the original signed MIME entity of a clear-signed S/MIME message.

    Outlook keeps a clear-signed message as an attachment holding the entity
    exactly as received, so it is copied back instead of being rebuilt.
    """
    if message.message_class.lower() != _SMIME_SIGNED_CLASS:
        return None
    if len(message.attachments) != 1:
        return None
    data = message.attachments[0].data
    if not data:
        return None
    normalized = data.replace(b"\r\n", b"\n")
    if not _HEADER_START.match(normalized):
        return None
    return normalized


def _content_part(message: MapiMessage, issues: list[str]) -> Message:
    body = _body_part(message)
    attachments: list[Message] = []
    inline: list[Message] = []
    html = _html_text(message).lower()
    for attachment in message.attachments:
        part = _attachment_part(attachment, issues)
        if part is None:
            continue
        content_id = (attachment.properties.text(PR_ATTACH_CONTENT_ID) or "").strip()
        content_id = content_id.strip("<>").lower()
        if content_id and f"cid:{content_id}" in html:
            inline.append(part)
        else:
            attachments.append(part)
    if inline:
        body = _wrap_related(body, inline)
    if not attachments:
        return body
    mixed = _new_multipart("mixed")
    mixed.attach(body)
    for part in attachments:
        mixed.attach(part)
    return mixed


def _html_text(message: MapiMessage) -> str:
    """Return the HTML body as text, whether Outlook stored it as bytes or UTF-16.

    Only the `cid:` links in it are looked for, so a wrong charset does no harm.
    """
    properties = message.properties
    value = properties.values.get(PR_HTML)
    if value is None or not value.data:
        return ""
    if value.value_type == PT_UNICODE:
        return properties.text(PR_HTML) or ""
    return value.data.decode("latin-1")


def _body_part(message: MapiMessage) -> Message:
    properties = message.properties
    charset = mime_charset_for_codepage(properties.integer(PR_INTERNET_CPID) or 65001)
    alternatives: list[Message] = []
    plain = properties.text(PR_BODY)
    if plain is not None:
        alternatives.append(_text_part("plain", plain.encode("utf-8"), "utf-8"))
    html_value = properties.values.get(PR_HTML)
    if html_value is not None and html_value.data:
        if html_value.value_type == PT_UNICODE:
            html_text = properties.text(PR_HTML) or ""
            alternatives.append(_text_part("html", html_text.encode("utf-8"), "utf-8"))
        else:
            alternatives.append(_text_part("html", html_value.data, charset))
    rtf = message.rtf_body
    if rtf and _keeps_rtf(rtf, has_html=html_value is not None):
        rtf_part = _binary_part("application", "rtf", rtf.rstrip(b"\x00"))
        rtf_part.add_header("Content-Disposition", "inline", filename="body.rtf")
        alternatives.append(rtf_part)
    if not alternatives:
        return _text_part("plain", b"", "utf-8")
    if len(alternatives) == 1:
        return alternatives[0]
    alternative = _new_multipart("alternative")
    for part in alternatives:
        alternative.attach(part)
    return alternative


def _keeps_rtf(rtf: bytes, *, has_html: bool) -> bool:
    """Return whether the RTF body holds content the other bodies do not."""
    head = rtf[:512]
    if b"\\fromtext" in head:
        return False
    if b"\\fromhtml" in head and has_html:
        return False
    return not has_html


def _text_part(subtype: str, data: bytes, charset: str) -> Message:
    normalized = data.replace(b"\r\n", b"\n").rstrip(b"\x00")
    part = _new_part("text", subtype)
    part.set_param("charset", charset)
    # Latin-1 maps every byte to one character, so any charset passes unchanged.
    part.set_payload(quoprimime.body_encode(normalized.decode("latin-1")))
    part["Content-Transfer-Encoding"] = "quoted-printable"
    return part


def _binary_part(maintype: str, subtype: str, data: bytes) -> Message:
    part = _new_part(maintype, subtype)
    # The same lines as email.encoders.encode_base64, built in a few C calls.
    encoded = base64.b64encode(data)
    lines = [
        encoded[start : start + _BASE64_LINE]
        for start in range(0, len(encoded), _BASE64_LINE)
    ]
    lines.append(b"")
    part.set_payload(b"\n".join(lines).decode("ascii") if data else "")
    part["Content-Transfer-Encoding"] = "base64"
    return part


def _new_part(maintype: str, subtype: str) -> Message:
    part = MIMEBase(maintype, subtype)
    # Only the top of the email carries MIME-Version.
    del part["MIME-Version"]
    return part


def _new_multipart(subtype: str) -> Message:
    part = MIMEMultipart(subtype)
    del part["MIME-Version"]
    return part


def _wrap_related(body: Message, inline: list[Message]) -> Message:
    related = _new_multipart("related")
    if body.get_content_type() == "multipart/alternative":
        # The related images belong to the HTML body, inside the alternative.
        parts = body.get_payload()
        if isinstance(parts, list):
            for index, part in enumerate(parts):
                if isinstance(part, Message) and part.get_content_type() == "text/html":
                    parts[index] = _related_of(part, inline)
                    return body
    related.attach(body)
    for part in inline:
        related.attach(part)
    return related


def _related_of(html: Message, inline: list[Message]) -> Message:
    related = _new_multipart("related")
    related.attach(html)
    for part in inline:
        related.attach(part)
    return related


def _attachment_part(attachment: MapiAttachment, issues: list[str]) -> Message | None:
    properties = attachment.properties
    method = properties.integer(PR_ATTACH_METHOD) or ATTACH_BY_VALUE
    filename = attachment_filename(properties)
    if attachment.embedded is not None:
        return _embedded_part(attachment.embedded, filename, issues)
    if method in (ATTACH_BY_REFERENCE, ATTACH_BY_REF_RESOLVE, ATTACH_BY_REF_ONLY):
        target = properties.text(PR_ATTACH_LONG_PATHNAME) or filename or "?"
        issues.append(f"attachment is a link to a file, not stored: {target}")
        return None
    if attachment.data is None:
        issues.append(f"attachment has no readable data: {filename or '?'}")
        return None
    if method == ATTACH_EMBEDDED_MSG:
        issues.append(f"attached item kept as raw Outlook data: {filename or '?'}")
    maintype, subtype = attachment_type(properties, filename)
    part = _binary_part(maintype, subtype, attachment.data)
    content_id = properties.text(PR_ATTACH_CONTENT_ID)
    if content_id:
        part["Content-ID"] = f"<{content_id.strip('<>')}>"
        disposition = "inline"
    else:
        disposition = "attachment"
    if filename:
        if filename.isascii():
            part.set_param("name", filename)
        else:
            part.set_param("name", filename, charset="utf-8")
        part.add_header("Content-Disposition", disposition, filename=_rfc2231(filename))
    else:
        part.add_header("Content-Disposition", disposition)
    return part


def _embedded_part(
    embedded: MapiMessage, filename: str | None, issues: list[str]
) -> Message:
    subject = embedded.properties.subject() or filename or "attached item"
    missing = embedded.properties.missing
    if missing:
        names = ", ".join(property_names(missing))
        issues.append(f"attached item {subject!r} is incomplete: missing {names}")
    flags = embedded.properties.integer(PR_MESSAGE_FLAGS) or 0
    if flags & MSGFLAG_HASATTACH and not embedded.attachments:
        issues.append(f"attached item {subject!r} has attachments that were not read")
    data = build_email(embedded, issues=issues)
    part = _new_part("message", "rfc822")
    # Attached as a parsed message, so that 8-bit header bytes are written
    # back as they are instead of failing the ASCII encoding of a text payload.
    part.set_payload([_EMBEDDED_PARSER.parsebytes(data)])
    part.add_header("Content-Disposition", "attachment", filename=_rfc2231(subject))
    return part


def property_names(prop_ids: set[int]) -> list[str]:
    """Return readable names of properties, for a message about them."""
    names: list[str] = []
    for prop_id in sorted(prop_ids):
        names.append(_PROPERTY_NAMES.get(prop_id, f"property 0x{prop_id:04X}"))
    return names


def attachment_filename(properties: PropertyBag) -> str | None:
    """Return the name of an attachment, or `None` if it has none."""
    for prop_id in (PR_ATTACH_LONG_FILENAME, PR_ATTACH_FILENAME, PR_DISPLAY_NAME):
        value = properties.text(prop_id)
        if value and value.strip():
            return value.strip()
    return None


def attachment_type(properties: PropertyBag, filename: str | None) -> tuple[str, str]:
    """Return the main type and subtype an attachment is written with."""
    method = properties.integer(PR_ATTACH_METHOD) or ATTACH_BY_VALUE
    mime_tag = (properties.text(PR_ATTACH_MIME_TAG) or "").strip().lower()
    if "/" in mime_tag:
        maintype, subtype = mime_tag.split("/", 1)
        if maintype and subtype:
            return maintype, subtype.split(";", 1)[0].strip()
    if method == ATTACH_OLE:
        return "application", "x-ole-storage"
    if filename:
        guessed, _encoding = mimetypes.guess_type(filename, strict=False)
        if guessed:
            maintype, subtype = guessed.split("/", 1)
            return maintype, subtype
    return "application", "octet-stream"


def _rfc2231(value: str) -> str | tuple[str, str, str]:
    if value.isascii():
        return value
    return ("utf-8", "", value)


class _Generator(BytesGenerator):
    """A generator that writes a body in one piece when it needs no changes.

    The standard one writes every line on its own to turn its line endings
    into the policy's, which is slow for large attachments. A body with only
    LF line endings already has them, so the output is the same.
    """

    @classmethod
    def _make_boundary(cls, text: bytes | str | None = None) -> str:
        # As the standard one, but the number comes from a hash of the parts
        # instead of a random one, so the same item always gives the same
        # bytes, in any process. The text is checked with a plain search
        # instead of a regular expression over every line. A boundary is only
        # ever refused more often, never accepted where the standard one would
        # not.
        if text is None:
            text = b""
        data = text if isinstance(text, bytes) else text.encode("utf-8", "replace")
        token = int.from_bytes(hashlib.sha256(data).digest()[:8], "big")
        boundary = ("=" * 15) + f"{token % 10**19:019d}" + "=="
        candidate = boundary
        counter = 0
        while _contains(text, "--" + candidate):
            candidate = f"{boundary}.{counter}"
            counter += 1
        return candidate

    def _handle_message_delivery_status(self, msg: Message) -> None:
        # Outlook keeps a delivery report as an attachment of its own bytes,
        # written in base64 like any other; the standard generator expects
        # parsed header blocks there and fails on a string body.
        if isinstance(msg.get_payload(), str):
            self._handle_text(msg)  # type: ignore[attr-defined]
            return
        super()._handle_message_delivery_status(msg)  # type: ignore[misc]

    def _write_lines(self, lines: str) -> None:
        if "\r" in lines or self._NL != "\n":  # type: ignore[attr-defined]
            super()._write_lines(lines)  # type: ignore[misc]
            return
        if lines:
            self.write(lines)


def _contains(text: bytes | str, needle: str) -> bool:
    if isinstance(text, bytes):
        return needle.encode("ascii") in text
    return needle in text


def _generate(part: Message) -> bytes:
    buffer = BytesIO()
    generator = _Generator(buffer, mangle_from_=False, policy=_GENERATOR_POLICY)
    generator.flatten(part)
    return buffer.getvalue()
