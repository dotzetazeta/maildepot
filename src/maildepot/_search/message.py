"""What a search knows of an email, and how it reads that."""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from dataclasses import field
from email.message import Message
from email.utils import getaddresses

from maildepot._messages.duplicates import parse_message
from maildepot._messages.headers import is_unread
from maildepot._messages.headers import message_date
from maildepot._messages.headers import message_folder
from maildepot._messages.headers import parse_headers
from maildepot._messages.mbox import unquote_from_lines
from maildepot._messages.text import body_text
from maildepot._messages.text import decode_header_value
from maildepot._messages.text import iter_attachments
from maildepot._reading.reader import SourceItem
from maildepot._scan.mailbox import Mailbox

__all__ = [
    "FoundMessage",
    "describe_message",
    "fill_content",
]

_RECIPIENT_HEADERS = ("To", "Cc", "Bcc", "Delivered-To", "X-Original-To")


@dataclass
class FoundMessage:
    """One message that matched.

    `data` is the email as plain bytes (unquoted), `account` and `folder` the
    names a merge would give it. `sender` and `recipients` are decoded header
    text, `date` is timezone-aware or `None`, `size` is `len(data)` and
    `attachments` lists the attachment file names and `body` holds the body
    as text; both are filled only when a filter or the caller needed them.
    """

    source: Mailbox
    account: str
    folder: tuple[str, ...]
    number: int
    data: bytes
    date: datetime.datetime | None
    sender: str
    recipients: str
    subject: str
    size: int
    unread: bool
    message_id: str = ""
    attachments: list[str] = field(default_factory=list)
    from_line: bytes | None = None
    body: str = ""
    has_content: bool = False


def describe_message(
    source: Mailbox,
    item: SourceItem,
    *,
    with_content: bool = False,
    keep_folder_names: bool = False,
    gmail_labels: bool = True,
    fallback_charset: str | None = None,
) -> FoundMessage:
    """Return the facts of one message read from `source`.

    With `with_content`, the body text and the attachment names are read too,
    which needs the whole message parsed.
    """
    data = unquote_from_lines(item.data) if item.is_quoted else item.data
    headers = parse_headers(data)
    folder = message_folder(
        item.folder,
        item.role,
        headers,
        keep_folder_names=keep_folder_names,
        gmail_labels=gmail_labels,
    )
    fallback = fallback_charset
    found = FoundMessage(
        source=source,
        account=source.account,
        folder=folder,
        number=item.number,
        data=data,
        date=message_date(headers),
        sender=decode_header_value(headers.get("From", ""), fallback),
        recipients=_recipients(headers, fallback),
        subject=decode_header_value(headers.get("Subject", ""), fallback),
        size=len(data),
        unread=is_unread(headers),
        message_id=str(headers.get("Message-ID", "")).strip(),
        from_line=item.from_line,
    )
    if with_content:
        fill_content(found, fallback)
    return found


def fill_content(found: FoundMessage, fallback_charset: str | None = None) -> None:
    """Read the body text and attachment names of a found message."""
    if found.has_content:
        return
    message = parse_message(found.data)
    found.body = body_text(message, fallback_charset)
    for attachment in iter_attachments(message, fallback_charset):
        found.attachments.append(attachment.filename or "(unnamed)")
    found.has_content = True


def _recipients(headers: Message, fallback: str | None) -> str:
    values: list[str] = []
    for name in _RECIPIENT_HEADERS:
        for value in headers.get_all(name) or []:
            values.append(decode_header_value(value, fallback))
    found: list[str] = []
    for display, address in getaddresses(values):
        if display and address:
            found.append(f"{display} <{address}>")
        elif address:
            found.append(address)
    return ", ".join(dict.fromkeys(found))
