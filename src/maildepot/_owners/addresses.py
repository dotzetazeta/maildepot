"""Read the addresses of an email: who sent it, and who received it."""

from __future__ import annotations

import re
from collections.abc import Sequence
from email import policy
from email.message import Message
from email.parser import BytesHeaderParser
from email.utils import getaddresses

from maildepot._messages.text import decode_header_value
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.properties import PR_ADDRTYPE
from maildepot._outlook.properties import PR_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_RCVD_REPRESENTING_ADDRTYPE
from maildepot._outlook.properties import PR_RCVD_REPRESENTING_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_RCVD_REPRESENTING_SMTP_ADDRESS
from maildepot._outlook.properties import PR_RECEIVED_BY_ADDRTYPE
from maildepot._outlook.properties import PR_RECEIVED_BY_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_RECEIVED_BY_SMTP_ADDRESS
from maildepot._outlook.properties import PR_SENDER_ADDRTYPE
from maildepot._outlook.properties import PR_SENDER_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_SENDER_SMTP_ADDRESS
from maildepot._outlook.properties import PR_SENT_REPRESENTING_ADDRTYPE
from maildepot._outlook.properties import PR_SENT_REPRESENTING_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_SENT_REPRESENTING_SMTP_ADDRESS
from maildepot._outlook.properties import PR_SMTP_ADDRESS
from maildepot._outlook.properties import PropertyBag

__all__ = [
    "EXCHANGE_PREFIX",
    "HEADER_PARSER",
    "RECIPIENT_HEADERS",
    "address_key",
    "envelope_addresses",
    "from_address",
    "gmail_labels",
    "header_addresses",
    "header_bytes",
    "is_bulk_mail",
    "learn_exchange_addresses",
    "received_by",
    "recipient_addresses",
    "sender_address",
    "sender_keys",
]

_DELIVERY_HEADERS = (
    "Delivered-To",
    "X-Original-To",
    "Envelope-To",
    "X-Envelope-To",
    "X-Delivered-To",
    "X-Rcpt-To",
    "X-Apparently-To",
)
RECIPIENT_HEADERS = ("To", "Cc")
_LIST_HEADERS = (
    "List-Id",
    "List-Unsubscribe",
    "List-Post",
    "List-Help",
    "Mailing-List",
    "X-Mailing-List",
    "X-List",
    "Feedback-ID",
)
_BULK_PRECEDENCE = frozenset({"bulk", "list", "junk"})
_GMAIL_LABELS = "X-Gmail-Labels"
# Mailboxes of machines and robots, never of a person.
_ROBOT_LOCAL_PARTS = frozenset(
    {
        "mailer-daemon",
        "postmaster",
        "noreply",
        "no-reply",
        "no_reply",
        "donotreply",
        "do-not-reply",
        "do_not_reply",
        "undisclosed-recipients",
        "undisclosed-recipient",
    }
)
_ROBOT_PREFIXES = ("noreply", "no-reply", "bounce", "mailer-daemon")
EXCHANGE_PREFIX = "ex:"
_EXCHANGE_TYPE = "EX"
HEADER_PARSER = BytesHeaderParser(policy=policy.compat32)
_HEADER_END = re.compile(rb"\n\r?\n")
_RECEIVED_FOR = re.compile(
    r"\bfor\s+<?([^\s<>;\"'(),]+@[A-Za-z0-9][A-Za-z0-9.-]*)>?", re.IGNORECASE
)
_ADDRESS_SHAPE = re.compile(r"^[^\s@<>()\[\],;:\"]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


def sender_address(data: bytes, *, quoted: bool = False) -> str | None:
    """Return the lowercase `From` address of a message, or `None` if it has none.

    Only the headers are read. `quoted` tells whether the message comes from an
    mbox file; the mboxrd quoting of body lines does not change the headers.
    """
    headers = HEADER_PARSER.parsebytes(header_bytes(data))
    return from_address(headers)


def recipient_addresses(data: bytes, *, quoted: bool = False) -> list[str]:
    """Return the lowercase addresses a received message was delivered to.

    The envelope recipients that mail servers add (`Delivered-To`,
    `X-Original-To`, `Envelope-To` and similar, and the `for <...>` of
    `Received` lines, newest first) are used when there are any, and `To` and
    `Cc` otherwise, except for mailing lists and bulk mail. Each address is
    listed once. Only the headers are read, so `quoted` (as in
    `sender_address`) changes nothing.
    """
    headers = HEADER_PARSER.parsebytes(header_bytes(data))
    found = envelope_addresses(headers)
    if not found and not is_bulk_mail(headers):
        found = header_addresses(headers, RECIPIENT_HEADERS)
    return found


def is_bulk_mail(headers: Message) -> bool:
    """Return whether a message came from a mailing list or a bulk sender."""
    for name in _LIST_HEADERS:
        if name in headers:
            return True
    precedence = str(headers.get("Precedence", "")).strip().lower()
    if precedence in _BULK_PRECEDENCE:
        return True
    submitted = str(headers.get("Auto-Submitted", "no")).strip().lower()
    return submitted not in ("", "no")


def received_by(properties: PropertyBag) -> list[str]:
    """Return the mailboxes Outlook delivered a PST message to."""
    found: list[str] = []
    for smtp_prop, address_prop, type_prop in (
        (
            PR_RECEIVED_BY_SMTP_ADDRESS,
            PR_RECEIVED_BY_EMAIL_ADDRESS,
            PR_RECEIVED_BY_ADDRTYPE,
        ),
        (
            PR_RCVD_REPRESENTING_SMTP_ADDRESS,
            PR_RCVD_REPRESENTING_EMAIL_ADDRESS,
            PR_RCVD_REPRESENTING_ADDRTYPE,
        ),
    ):
        key = _mapi_key(properties, smtp_prop, address_prop, type_prop)
        if key is not None and key not in found:
            found.append(key)
    return found


def sender_keys(headers: Message, message: MapiMessage | None) -> list[str]:
    """Return the sender of a message, from its `From` or its PST properties."""
    address = from_address(headers)
    if address is not None:
        return [address]
    if message is None:
        return []
    found: list[str] = []
    for smtp_prop, address_prop, type_prop in (
        (
            PR_SENT_REPRESENTING_SMTP_ADDRESS,
            PR_SENT_REPRESENTING_EMAIL_ADDRESS,
            PR_SENT_REPRESENTING_ADDRTYPE,
        ),
        (PR_SENDER_SMTP_ADDRESS, PR_SENDER_EMAIL_ADDRESS, PR_SENDER_ADDRTYPE),
    ):
        key = _mapi_key(message.properties, smtp_prop, address_prop, type_prop)
        if key is not None:
            found.append(key)
            break
    return found


def _mapi_key(
    properties: PropertyBag, smtp_prop: int, address_prop: int, type_prop: int
) -> str | None:
    """Return an internet address, or an Exchange address as an `ex:` key."""
    smtp = address_key(properties.text(smtp_prop) or "")
    if smtp is not None:
        return smtp
    value = (properties.text(address_prop) or "").strip()
    if not value:
        return None
    if (properties.text(type_prop) or "").upper() == _EXCHANGE_TYPE:
        return EXCHANGE_PREFIX + value.lower()
    return address_key(value)


def learn_exchange_addresses(message: MapiMessage, exchange: dict[str, str]) -> None:
    """Note which internet address each Exchange address of a message has."""
    bags = [message.properties, *message.recipients]
    pairs = (
        (PR_SENDER_EMAIL_ADDRESS, PR_SENDER_SMTP_ADDRESS, PR_SENDER_ADDRTYPE),
        (
            PR_SENT_REPRESENTING_EMAIL_ADDRESS,
            PR_SENT_REPRESENTING_SMTP_ADDRESS,
            PR_SENT_REPRESENTING_ADDRTYPE,
        ),
        (
            PR_RECEIVED_BY_EMAIL_ADDRESS,
            PR_RECEIVED_BY_SMTP_ADDRESS,
            PR_RECEIVED_BY_ADDRTYPE,
        ),
        (
            PR_RCVD_REPRESENTING_EMAIL_ADDRESS,
            PR_RCVD_REPRESENTING_SMTP_ADDRESS,
            PR_RCVD_REPRESENTING_ADDRTYPE,
        ),
        (PR_EMAIL_ADDRESS, PR_SMTP_ADDRESS, PR_ADDRTYPE),
    )
    for bag in bags:
        for address_prop, smtp_prop, type_prop in pairs:
            if (bag.text(type_prop) or "").upper() != _EXCHANGE_TYPE:
                continue
            value = (bag.text(address_prop) or "").strip().lower()
            smtp = address_key(bag.text(smtp_prop) or "")
            if value and smtp is not None:
                exchange[value] = smtp


def envelope_addresses(headers: Message) -> list[str]:
    """Return the envelope recipients of a message, the final mailbox first.

    Servers add their headers on top, so the first `Delivered-To` and the first
    `Received ... for <...>` name the mailbox the message was delivered to;
    later ones name the addresses it was forwarded from.
    """
    found: list[str] = []
    for name in _DELIVERY_HEADERS:
        for value in headers.get_all(name) or []:
            for _display, raw in getaddresses([str(value)]):
                _append_address(found, raw)
    for value in headers.get_all("Received") or []:
        text = " ".join(str(value).split())
        for match in _RECEIVED_FOR.finditer(text):
            _append_address(found, match.group(1))
    return found


def from_address(headers: Message) -> str | None:
    for _display, raw in getaddresses([str(headers.get("From", ""))]):
        address = address_key(raw)
        if address is not None:
            return address
    return None


def header_addresses(headers: Message, names: Sequence[str]) -> list[str]:
    found: list[str] = []
    for name in names:
        values = headers.get_all(name) or []
        for _display, raw in getaddresses([str(value) for value in values]):
            _append_address(found, raw)
    return found


def _append_address(found: list[str], raw: str) -> None:
    address = address_key(raw)
    if address is not None and address not in found:
        found.append(address)


def address_key(raw: str) -> str | None:
    """Return an address in lowercase, without a `+tag`, or `None` if it is none.

    Addresses of robots, such as `noreply@` or `mailer-daemon@`, are not anyone's
    mailbox and give `None` too.
    """
    address = raw.strip().strip("<>").strip().rstrip(".").lower()
    if not _ADDRESS_SHAPE.match(address):
        return None
    local, _at, domain = address.rpartition("@")
    local = local.split("+", 1)[0]
    if not local or local in _ROBOT_LOCAL_PARTS:
        return None
    if local.startswith(_ROBOT_PREFIXES):
        return None
    return f"{local}@{domain}"


def gmail_labels(headers: Message) -> set[str]:
    value = headers.get(_GMAIL_LABELS)
    if value is None:
        return set()
    labels: set[str] = set()
    for label in decode_header_value(value).split(","):
        labels.add(label.strip().strip('"').lower())
    return labels


def header_bytes(data: bytes) -> bytes:
    """Return the header block of a message, which is all an address needs.

    Parsing only the headers keeps large attachments out of the parser. mboxrd
    quoting changes only body lines, so it does not matter here.
    """
    end = _HEADER_END.search(data)
    if end is None:
        return data
    return data[: end.start() + 1]
