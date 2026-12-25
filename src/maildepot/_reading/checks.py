"""Tell which email an item of a mail file is, without building the email.

`verify --deep` asks for each item of each mail file whether the mail home holds it.
The fingerprint of an email with a Message-ID needs only that and the bytes of
its attachments. For an Outlook item both can be read directly, which spares
the conversion to an email and is several times as fast.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from maildepot._messages.duplicates import id_fingerprint
from maildepot._messages.duplicates import is_ignored_type
from maildepot._messages.duplicates import summarize
from maildepot._messages.text import TEXT_ERRORS
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.email import attachment_filename
from maildepot._outlook.email import attachment_type
from maildepot._outlook.email import build_headers
from maildepot._outlook.email import is_mail_class
from maildepot._outlook.pst import PstEntry
from maildepot._reading.item import SourceItem
from maildepot._reading.item import convert_pst_entry
from maildepot._scan.mailbox import Mailbox

__all__ = [
    "ItemCheck",
    "MimeItem",
    "check_item",
    "check_mime_items",
    "check_pst_item",
    "quick_fingerprint",
]


@dataclass(frozen=True)
class ItemCheck:
    """What identifies one item.

    `fingerprint` is `None` for an item that is not an email or that has an
    `error`. When `is_quick`, it was not taken from the converted email: found
    in a tree, it proves that the email is there, but not found, it proves
    nothing, and `text_length` (see `MessageSummary`) is not known.
    """

    number: int
    fingerprint: bytes | None = None
    text_length: int = 0
    is_quick: bool = False
    error: str | None = None
    size_share: int = 0


@dataclass(frozen=True)
class MimeItem:
    """The part of a `SourceItem` that identifies it, small enough to send around."""

    number: int
    data: bytes
    is_quoted: bool
    size_share: int
    error: str | None = None


def check_pst_item(
    entry: PstEntry, source: Mailbox, fallback_charset: str | None
) -> ItemCheck:
    """Return the check of one item of a PST or OST file."""
    if entry.message is None:
        return ItemCheck(entry.number, error=entry.error or "cannot be read")
    if not is_mail_class(entry.message.message_class):
        return ItemCheck(entry.number)
    quick = quick_fingerprint(entry.message)
    if quick is not None:
        return ItemCheck(entry.number, quick, is_quick=True)
    return check_item(convert_pst_entry(entry, source), fallback_charset)


def check_item(item: SourceItem, fallback_charset: str | None) -> ItemCheck:
    """Return the check of an item that was read in full."""
    if item.error is not None or not item.is_mail:
        return ItemCheck(item.number, error=item.error, size_share=item.size_share)
    summary = summarize(
        item.data, quoted=item.is_quoted, fallback_charset=fallback_charset
    )
    return ItemCheck(
        item.number,
        summary.fingerprint,
        summary.text_length,
        size_share=item.size_share,
    )


def check_mime_items(
    items: list[MimeItem], fallback_charset: str | None
) -> list[ItemCheck]:
    """Return the checks of emails read from any other mail file."""
    checks: list[ItemCheck] = []
    for item in items:
        if item.error is not None:
            checks.append(ItemCheck(item.number, error=item.error))
            continue
        summary = summarize(
            item.data, quoted=item.is_quoted, fallback_charset=fallback_charset
        )
        checks.append(
            ItemCheck(
                item.number,
                summary.fingerprint,
                summary.text_length,
                size_share=item.size_share,
            )
        )
    return checks


def quick_fingerprint(message: MapiMessage) -> bytes | None:
    """Return the fingerprint of an Outlook email, or `None` if that needs the email.

    That is the case without a Message-ID, and with attached items and signed
    content, whose parts count too.
    """
    if message.message_class.lower().startswith("ipm.note.smime"):
        return None
    digests: list[bytes] = []
    for attachment in message.attachments:
        if attachment.embedded is not None:
            return None
        if attachment.data is None:
            continue
        name = attachment_filename(attachment.properties)
        maintype, subtype = attachment_type(attachment.properties, name)
        if is_ignored_type(f"{maintype}/{subtype}"):
            continue
        if name is None and maintype in ("text", "message", "multipart"):
            continue
        digests.append(hashlib.blake2b(attachment.data, digest_size=16).digest())
    try:
        return id_fingerprint(build_headers(message), digests)
    except TEXT_ERRORS:
        return None
