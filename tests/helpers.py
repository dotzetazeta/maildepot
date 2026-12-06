"""Builders of test emails, mailboxes and Outlook properties."""

from __future__ import annotations

import datetime
import mailbox
import os
import struct
import uuid
from dataclasses import dataclass
from email import message_from_bytes
from email import policy
from email.message import Message
from email.parser import BytesParser
from pathlib import Path

from maildepot import AddressGuess
from maildepot import MapiAttachment
from maildepot import MapiMessage
from maildepot import PropertyBag
from maildepot import build_email
from maildepot import find_sources
from maildepot import guess_addresses
from maildepot._dedup import MessageSummary
from maildepot._dedup import _fingerprint_of
from maildepot._dedup import _timestamp
from maildepot._mbox import quote_from_lines
from maildepot._named import NamedProperties
from maildepot._properties import PT_BINARY
from maildepot._properties import PT_BOOLEAN
from maildepot._properties import PT_DOUBLE
from maildepot._properties import PT_LONG
from maildepot._properties import PT_SYSTIME
from maildepot._properties import PT_UNICODE
from maildepot._properties import PropertyValue
from maildepot._text import decode_header_value

SUBMITTED_TICKS = (1_551_686_400 + 11_644_473_600) * 10_000_000


SAMPLE_PST_DIR = os.environ.get("MAILDEPOT_TEST_PST_DIR")


PR_SUBJECT = 0x0037


PR_MESSAGE_CLASS = 0x001A


PR_CLIENT_SUBMIT_TIME = 0x0039


PR_TRANSPORT_MESSAGE_HEADERS = 0x007D


PR_SENDER_NAME = 0x0C1A


PR_SENDER_EMAIL_ADDRESS = 0x0C1F


PR_SENDER_SMTP_ADDRESS = 0x5D01


PR_RECIPIENT_TYPE = 0x0C15


PR_MESSAGE_FLAGS = 0x0E07


PR_BODY = 0x1000


PR_HTML = 0x1013


PR_INTERNET_MESSAGE_ID = 0x1035


PR_DISPLAY_NAME = 0x3001


PR_SMTP_ADDRESS = 0x39FE


PR_ATTACH_METHOD = 0x3705


PR_ATTACH_LONG_FILENAME = 0x3707


PR_ATTACH_LONG_PATHNAME = 0x370D


PR_ATTACH_MIME_TAG = 0x370E


PR_ATTACH_CONTENT_ID = 0x3712


PR_INTERNET_CPID = 0x3FDE


def make_email(
    message_id: str | None,
    *,
    subject: str = "Quarterly report",
    body: str = "Numbers attached.",
    date: str = "Tue, 05 Mar 2019 10:00:00 +0000",
    extra: str = "",
) -> bytes:
    lines = [
        "From: Ali Veli <ali@acme.com>",
        "To: Ayse <ayse@acme.com>",
        f"Subject: {subject}",
        f"Date: {date}",
    ]
    if message_id is not None:
        lines.append(f"Message-ID: <{message_id}>")
    if extra:
        lines.append(extra)
    lines.extend(["", body, ""])
    return "\n".join(lines).encode("utf-8")


def write_mbox(path: Path, messages: list[bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        for data in messages:
            handle.write(b"From - Tue Mar 05 10:00:00 2019\n")
            handle.write(quote_from_lines(data))
            handle.write(b"\n")


def text_value(text: str) -> PropertyValue:
    return PropertyValue(PT_UNICODE, text.encode("utf-16-le"))


def long_value(number: int) -> PropertyValue:
    return PropertyValue(PT_LONG, struct.pack("<i", number))


def time_value(ticks: int) -> PropertyValue:
    return PropertyValue(PT_SYSTIME, struct.pack("<Q", ticks))


def bag(values: dict[int, PropertyValue]) -> PropertyBag:
    return PropertyBag(values=dict(values))


def subparts(message: Message) -> list[Message]:
    parts: list[Message] = []
    for part in message.get_payload():
        assert isinstance(part, Message)
        parts.append(part)
    return parts


def parse(data: bytes) -> mailbox.mboxMessage:
    return mailbox.mboxMessage(message_from_bytes(data, policy=policy.compat32))


class _Reader:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self._data)
        chunk = self._data[:size]
        self._data = self._data[size:]
        return chunk


def _with_attachment(payload: bytes) -> bytes:
    return build_email(
        MapiMessage(
            properties=bag(
                {
                    PR_SUBJECT: text_value("Report"),
                    PR_INTERNET_MESSAGE_ID: text_value("<r@acme>"),
                }
            ),
            attachments=[
                MapiAttachment(
                    properties=bag({PR_ATTACH_LONG_FILENAME: text_value("q1.xlsx")}),
                    data=payload,
                )
            ],
        )
    )


def _property_context_heap(
    records: list[tuple[int, int, bytes | None]],
) -> bytes:
    """Return a one-block property context heap holding `records`.

    A value of `None` points at a sub-node, which the heap alone cannot reach.
    """
    allocations: list[bytes] = [b"", b""]
    record_bytes = b""
    for prop_id, value_type, value in sorted(records):
        if value is None:
            reference = struct.pack("<I", 0x0021)
        elif value_type == PT_BOOLEAN:
            reference = value
        else:
            allocations.append(value)
            reference = struct.pack("<I", len(allocations) << 5)
        record_bytes += struct.pack("<HH", prop_id, value_type) + reference
    allocations[0] = bytes([0xB5, 2, 6, 0]) + struct.pack("<I", 2 << 5)
    allocations[1] = record_bytes
    body = b""
    offsets = [12]
    for allocation in allocations:
        body += allocation
        offsets.append(12 + len(body))
    page_map = 12 + len(body)
    header = struct.pack("<HBBI4s", page_map, 0xEC, 0xBC, 1 << 5, b"\x00" * 4)
    page = struct.pack("<HH", len(allocations), 0)
    page += struct.pack(f"<{len(offsets)}H", *offsets)
    return header + body + page


PARSE_SAMPLES = [
    make_email("plain"),
    (
        b'From: a@x\nMessage-ID: <1>\nContent-Type: multipart/mixed; boundary="B"\n'
        b"\npre\n--B\nContent-Type: text/plain\n\nhello\n\n--B\n"
        b'Content-Type: application/pdf; name="a.pdf"\n'
        b"Content-Transfer-Encoding: base64\n\naGVsbG8=\n--B--\nepilogue\n"
    ),
    (
        b"Subject: x\r\nContent-Type: multipart/alternative; boundary=b2\r\n\r\n"
        b"--b2\r\n\r\nplain\r\n--b2 \r\nContent-Type: text/html\r\n\r\n<b>x</b>"
        b"\r\n--b2--\r\n"
    ),
    (
        b'Subject: y\nContent-Type: multipart/mixed; boundary="o"\n\n--o\n'
        b'Content-Type: multipart/related; boundary="i"\n\n--i\n'
        b"Content-Type: text/html\n\n<p>a</p>\n--i\nContent-Type: image/png\n"
        b'Content-Disposition: inline; filename="x.png"\n\nzz\n--i--\n--o\n'
        b"Content-Type: message/rfc822\n\nSubject: inner\n"
        b"Content-Type: multipart/mixed; boundary=q\n\n--q\n"
        b"Content-Type: application/zip\n\nZIP\n--q--\n--o--\n"
    ),
    b"Subject: no close\nContent-Type: multipart/mixed; boundary=z\n\n--z\n\nbody\n",
    b"Subject: bad\nnot a header\n\nbody\n",
    b"\nno headers\n",
    b"Subject: only headers\n",
    b"",
    b"Subject: digest\nContent-Type: multipart/digest; boundary=d\n\n--d\n\nx\n--d--\n",
    b"Subject: cr\rmix\n\nx\r y\n",
]


def _slow_summary(data: bytes) -> MessageSummary:
    message = BytesParser(policy=policy.compat32).parsebytes(data)
    timestamp = _timestamp(message)
    subject = decode_header_value(message.get("Subject", ""))
    return MessageSummary(
        _fingerprint_of(message, timestamp, subject), timestamp, subject
    )


def write_maildir(folder: Path, messages: dict[str, bytes]) -> None:
    for subdirectory in ("cur", "new", "tmp"):
        (folder / subdirectory).mkdir(parents=True, exist_ok=True)
    for name, data in messages.items():
        (folder / name).write_bytes(data)


def mail_to(
    number: int,
    *,
    sender: str = "friend@example.org",
    to: str = "list@lists.example.org",
    headers: tuple[str, ...] = (),
) -> bytes:
    lines = [
        *headers,
        f"From: {sender}",
        f"To: {to}",
        f"Subject: Message {number}",
        "Date: Tue, 05 Mar 2019 10:00:00 +0000",
        f"Message-ID: <m{number}@example.org>",
        "",
        f"Body {number}",
        "",
    ]
    return "\n".join(lines).encode("utf-8")


def received_for(address: str) -> str:
    return (
        "Received: from mx.example.org (mx.example.org [192.0.2.1])\n"
        f"\tby mail.example.net with ESMTPS id 4F2 for <{address}>;"
        " Tue, 05 Mar 2019 10:00:00 +0000"
    )


def guess_one(path: Path) -> AddressGuess:
    guesses = set(guess_addresses(find_sources([path])).values())
    assert len(guesses) == 1
    return guesses.pop()


@dataclass
class FakeEntry:
    entry_type: int
    value_type: int
    data: bytes | None


@dataclass
class FakeRecordSet:
    entries: list[FakeEntry]


def named_map(names: dict[tuple[uuid.UUID, int | str], int]) -> NamedProperties:
    """Return the named-property map of a file, built as Outlook stores it."""
    guids: list[uuid.UUID] = []
    entries = b""
    strings = b""
    for (guid, key), prop_id in names.items():
        if guid not in guids:
            guids.append(guid)
        guid_index = 3 + guids.index(guid)
        if isinstance(key, str):
            raw = key.encode("utf-16-le")
            value = len(strings)
            strings += struct.pack("<I", len(raw)) + raw
            flags = (guid_index << 1) | 1
        else:
            value = key
            flags = guid_index << 1
        entries += struct.pack("<IHH", value, flags, prop_id - 0x8000)
    guid_stream = b"".join(guid.bytes_le for guid in guids)
    record = FakeRecordSet(
        [
            FakeEntry(0x0002, PT_BINARY, guid_stream),
            FakeEntry(0x0003, PT_BINARY, entries),
            FakeEntry(0x0004, PT_BINARY, strings),
        ]
    )
    return NamedProperties.from_record_sets([record])


def binary_value(data: bytes) -> PropertyValue:
    return PropertyValue(PT_BINARY, data)


def boolean_value(flag: bool) -> PropertyValue:
    return PropertyValue(PT_BOOLEAN, bytes([int(flag)]))


def double_value(number: float) -> PropertyValue:
    return PropertyValue(PT_DOUBLE, struct.pack("<d", number))


def filetime(moment: datetime.datetime) -> int:
    """Return a UTC time as Outlook stores it: 100 ns ticks since 1601."""
    epoch = datetime.datetime(1601, 1, 1, tzinfo=datetime.timezone.utc)
    return (moment - epoch) // datetime.timedelta(microseconds=1) * 10
