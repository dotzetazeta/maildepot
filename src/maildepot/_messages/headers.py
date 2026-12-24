"""Read the headers of an email: date, sender, folder, read or deleted."""

from __future__ import annotations

import datetime
import re
from email import policy
from email.message import Message
from email.parser import BytesHeaderParser
from email.utils import parseaddr
from email.utils import parsedate_to_datetime

from maildepot._messages.folder_names import FOLDER_TRASH
from maildepot._messages.folder_names import canonical_folder
from maildepot._messages.folder_names import gmail_label_folder
from maildepot._messages.text import decode_header_value

_HEADER_PARSER = BytesHeaderParser(policy=policy.compat32)

_HEADER_END = re.compile(rb"\r?\n\r?\n")

_GMAIL_LABELS = "X-Gmail-Labels"

_ANGLE_ADDRESS = re.compile(r"<\s*([^<>\s]+@[^<>\s]+)\s*>")

_MOZILLA_READ = 0x0001

_MOZILLA_DELETED = 0x0008

_MOZILLA_STATUS = re.compile(
    rb"^(X-Mozilla-Status:[ \t]*)([0-9a-f]{1,4})\b", re.IGNORECASE | re.MULTILINE
)


def is_unread(headers: Message) -> bool:
    """Return whether a message is marked unread by its status headers."""
    mozilla = headers.get("X-Mozilla-Status")
    if mozilla is not None:
        try:
            return not int(str(mozilla).strip(), 16) & _MOZILLA_READ
        except ValueError:
            pass
    status = headers.get("Status")
    if status is not None:
        return "R" not in str(status).upper()
    return False


def is_deleted(headers: Message) -> bool:
    """Return whether Thunderbird marked a message as deleted."""
    return bool(_mozilla_flags(headers) & _MOZILLA_DELETED)


def _mozilla_flags(headers: Message) -> int:
    value = headers.get("X-Mozilla-Status")
    try:
        return int(str(value or "0").strip(), 16)
    except ValueError:
        return 0


def without_deleted_mark(data: bytes) -> bytes:
    """Return a message without the mark, which would hide it in `Trash` too."""
    head = _header_block(data)
    match = _MOZILLA_STATUS.search(head)
    if match is None:
        return data
    flags = int(match.group(2), 16) & ~_MOZILLA_DELETED
    start, end = match.span(2)
    return data[:start] + b"%04x" % flags + data[end:]


def message_folder(
    folder: tuple[str, ...],
    role: str | None,
    headers: Message | None,
    *,
    keep_folder_names: bool = False,
    gmail_labels: bool = True,
) -> tuple[str, ...]:
    """Return the folder a merge puts a message in.

    That is the source's folder with well-known names unified, or, for a
    message of a Gmail Takeout file, the folder of its labels. Thunderbird
    leaves a deleted message in its file until the folder is compacted; it goes
    to `Trash`.
    """
    if headers is not None and is_deleted(headers):
        return (FOLDER_TRASH,)
    if gmail_labels and headers is not None:
        labels = headers.get(_GMAIL_LABELS)
        if labels is not None:
            # Takeout writes labels with letters outside ASCII as encoded words.
            text = decode_header_value(labels)
            return gmail_label_folder(_split_labels(text))
    return canonical_folder(folder, role=role, keep_names=keep_folder_names)


def _split_labels(value: str) -> list[str]:
    """Split a Gmail label list; labels with commas are quoted."""
    labels: list[str] = []
    current: list[str] = []
    quoted = False
    for character in " ".join(value.split()):
        if character == '"':
            quoted = not quoted
        elif character == "," and not quoted:
            labels.append("".join(current))
            current = []
        else:
            current.append(character)
    labels.append("".join(current))
    return labels


def parse_headers(data: bytes) -> Message:
    """Parse only the header block of an email, which is fast for large ones."""
    return _HEADER_PARSER.parsebytes(_header_block(data))


def _header_block(data: bytes) -> bytes:
    end = _HEADER_END.search(data)
    if end is None:
        return data
    return data[: end.end()]


def address_of(sender: str) -> str:
    """Return the address in a decoded `From` header, in lower case."""
    match = _ANGLE_ADDRESS.search(sender)
    if match is not None:
        return match.group(1).lower()
    address = parseaddr(sender)[1]
    if "@" not in address:
        return ""
    return address.lower()


def message_date(headers: Message) -> datetime.datetime | None:
    """Return the `Date` header as a timezone-aware time, or `None`."""
    value = headers.get("Date")
    if not value:
        return None
    try:
        moment = parsedate_to_datetime(str(value))
    except (TypeError, ValueError, IndexError):
        return None
    if moment is None:
        return None
    return aware(moment)


def aware(moment: datetime.datetime) -> datetime.datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=datetime.timezone.utc)
    return moment
