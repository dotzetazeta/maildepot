"""Builders of test emails, mailboxes and Outlook properties."""

from __future__ import annotations

import datetime
import mailbox
import os
import struct
import uuid
from collections.abc import Iterable
from collections.abc import Mapping
from dataclasses import dataclass
from email import message_from_bytes
from email import policy
from email.message import Message
from email.parser import BytesParser
from pathlib import Path
from typing import Any

from maildepot._messages.duplicates import MessageSummary
from maildepot._messages.duplicates import _fingerprint_of
from maildepot._messages.duplicates import _text_length
from maildepot._messages.duplicates import _timestamp
from maildepot._messages.mbox import quote_from_lines
from maildepot._messages.text import decode_header_value
from maildepot._outlook.email import MapiAttachment
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.email import build_email
from maildepot._outlook.named_properties import PSETID_APPOINTMENT
from maildepot._outlook.named_properties import PSETID_MEETING
from maildepot._outlook.named_properties import NamedProperties
from maildepot._outlook.properties import PT_BINARY
from maildepot._outlook.properties import PT_BOOLEAN
from maildepot._outlook.properties import PT_DOUBLE
from maildepot._outlook.properties import PT_LONG
from maildepot._outlook.properties import PT_SYSTIME
from maildepot._outlook.properties import PT_UNICODE
from maildepot._outlook.properties import PropertyBag
from maildepot._outlook.properties import PropertyValue
from maildepot._outlook.properties import RecordEntry
from maildepot._owners.decision import AddressGuess
from maildepot._owners.guess import guess_addresses
from maildepot._scan.copies import mark_copies
from maildepot._scan.find import find_sources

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


PR_EMAIL_ADDRESS = 0x3003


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


def mbox_bytes(messages: list[bytes]) -> bytes:
    pieces: list[bytes] = []
    for data in messages:
        pieces.append(b"From - Tue Mar 05 10:00:00 2019\n")
        pieces.append(quote_from_lines(data))
        pieces.append(b"\n")
    return b"".join(pieces)


def write_mbox(path: Path, messages: list[bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(mbox_bytes(messages))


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
        _fingerprint_of(message, timestamp, subject),
        timestamp,
        subject,
        text_length=_text_length(message, None),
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
    entries: Iterable[RecordEntry]


def named_map(names: Mapping[Any, int]) -> NamedProperties:
    """Return the named-property map of a file, built as Outlook stores it."""
    return NamedProperties.from_record_sets([named_map_record(names)])


def named_map_record(names: Mapping[Any, int]) -> FakeRecordSet:
    """Return the record of the named-property map, as a PST file stores it."""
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
    return FakeRecordSet(
        [
            FakeEntry(0x0002, PT_BINARY, guid_stream),
            FakeEntry(0x0003, PT_BINARY, entries),
            FakeEntry(0x0004, PT_BINARY, strings),
        ]
    )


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


# A stand-in for the pypff library, so that PST reading runs without real PST
# files. Each fake object has only the attributes and methods maildepot calls.

# The magic, a checksum, "SM" for a PST file and the format version (23 is
# Unicode, 14 ANSI), padded to the 512 bytes that source detection reads.
PST_HEADER = b"!BDN" + b"\0" * 4 + b"SM" + bytes([23, 0]) + b"\0" * 500
ANSI_PST_HEADER = b"!BDN" + b"\0" * 4 + b"SM" + bytes([14, 0]) + b"\0" * 500


def entry_id(node_id: int) -> PropertyValue:
    """Return an entry id property that points at the folder `node_id`."""
    return PropertyValue(PT_BINARY, b"\0" * 20 + struct.pack("<I", node_id))


def _record_sets(values: dict[int, PropertyValue]) -> list[FakeRecordSet]:
    entries: list[FakeEntry] = []
    for prop_id, value in values.items():
        entries.append(FakeEntry(prop_id, value.value_type, value.data))
    return [FakeRecordSet(entries)]


class FakePffAttachment:
    def __init__(
        self, values: dict[int, PropertyValue], data: bytes | None = None
    ) -> None:
        self.record_sets = _record_sets(values)
        self.data = data

    def get_size(self) -> int:
        if self.data is None:
            raise OSError("unable to read the attachment size")
        return len(self.data)

    def read_buffer(self, size: int) -> bytes:
        assert self.data is not None
        return self.data[:size]


class FakePffRecipients:
    def __init__(self, recipients: list[dict[int, PropertyValue]]) -> None:
        self.record_sets: list[FakeRecordSet] = []
        for values in recipients:
            self.record_sets.extend(_record_sets(values))


class FakePffMessage:
    def __init__(
        self,
        values: dict[int, PropertyValue],
        *,
        recipients: list[dict[int, PropertyValue]] | None = None,
        attachments: list[FakePffAttachment] | None = None,
        rtf_body: bytes | None = None,
    ) -> None:
        self.record_sets = _record_sets(values)
        if recipients is not None:
            self.recipients = FakePffRecipients(recipients)
        self.attachments = attachments or []
        self.number_of_attachments = len(self.attachments)
        self.rtf_body = rtf_body

    def get_attachment(self, index: int) -> FakePffAttachment:
        return self.attachments[index]

    def get_rtf_body(self) -> bytes | None:
        if self.rtf_body is None:
            raise OSError("no RTF body")
        return self.rtf_body


class FakePffFolder:
    """A folder; a message given as `None` cannot be read, like a damaged one."""

    def __init__(
        self,
        name: str | None,
        messages: list[FakePffMessage | None] | None = None,
        children: list[FakePffFolder | None] | None = None,
        *,
        identifier: int | None = None,
    ) -> None:
        self.name = name
        self.messages = messages or []
        self.children = children or []
        self.identifier = identifier
        self.number_of_sub_messages = len(self.messages)
        self.number_of_sub_folders = len(self.children)

    def get_identifier(self) -> int:
        if self.identifier is None:
            raise OSError("no identifier")
        return self.identifier

    def get_sub_message(self, index: int) -> FakePffMessage:
        message = self.messages[index]
        if message is None:
            raise OSError("unable to retrieve item")
        return message

    def get_sub_folder(self, index: int) -> FakePffFolder:
        child = self.children[index]
        if child is None:
            raise OSError("unable to retrieve folder")
        return child


@dataclass
class FakePffStore:
    """What one fake PST file holds."""

    root: FakePffFolder
    store: dict[int, PropertyValue] | None = None
    name_map: FakeRecordSet | None = None
    name_map_error: bool = False
    codepage: str = "windows 1252"


class FakePffFile:
    def __init__(self, stores: dict[bytes, FakePffStore]) -> None:
        self.stores = stores
        self.content: FakePffStore | None = None
        self.codepage_set: str | None = None

    def open(self, path: str) -> None:
        # Copies, such as a file unpacked from an archive, hold the same bytes.
        content = self.stores.get(Path(path).read_bytes()[len(PST_HEADER) :])
        if content is None:
            raise OSError(
                "pypff_file_open: unable to open file. libpff_io_handle_read:"
                " unsupported index node type: 0x00 at offset: 0x7fffffff."
            )
        self.content = content

    def close(self) -> None:
        self.content = None

    def _opened(self) -> FakePffStore:
        assert self.content is not None
        return self.content

    def get_message_store(self) -> FakePffRecipients | None:
        store = self._opened().store
        if store is None:
            return None
        return FakePffRecipients([store])

    def get_root_folder(self) -> FakePffFolder:
        return self._opened().root

    def get_name_to_id_map(self) -> FakePffRecipients | None:
        content = self._opened()
        if content.name_map_error:
            raise OSError("unable to read the name-to-id map")
        if content.name_map is None:
            return None
        holder = FakePffRecipients([])
        holder.record_sets = [content.name_map]
        return holder

    def get_ascii_codepage(self) -> str:
        return self.codepage_set or self._opened().codepage

    def set_ascii_codepage(self, name: str) -> None:
        self.codepage_set = name


class FakePff:
    """Fake PST files by content; the `fake_pff` fixture puts it in place of pypff."""

    def __init__(self) -> None:
        self.stores: dict[bytes, FakePffStore] = {}

    def add(
        self,
        path: Path,
        root: FakePffFolder,
        *,
        ansi: bool = False,
        store: dict[int, PropertyValue] | None = None,
        name_map: FakeRecordSet | None = None,
        name_map_error: bool = False,
        codepage: str = "windows 1252",
    ) -> Path:
        """Write a PST file at `path` whose folder tree is `root`."""
        token = f"fake-{len(self.stores)}".encode()
        self.stores[token] = FakePffStore(
            root, store, name_map, name_map_error, codepage
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((ANSI_PST_HEADER if ansi else PST_HEADER) + token)
        return path

    def file(self) -> FakePffFile:
        return FakePffFile(self.stores)


def pst_mail(
    number: int,
    *,
    subject: str | None = None,
    sender: str = "friend@example.org",
    to: str = "ayse@acme.com",
    message_class: str = "IPM.Note",
    body: str | None = None,
    attachments: list[FakePffAttachment] | None = None,
) -> FakePffMessage:
    """Return an Outlook email with its internet headers, as Outlook stores one."""
    headers = (
        f"From: Friend <{sender}>\r\n"
        f"To: {to}\r\n"
        f"Subject: {subject or f'Message {number}'}\r\n"
        "Date: Mon, 04 Mar 2019 08:00:00 +0000\r\n"
        f"Message-ID: <pst{number}@example.org>\r\n"
    )
    values = {
        PR_MESSAGE_CLASS: text_value(message_class),
        PR_SUBJECT: text_value(subject or f"Message {number}"),
        PR_TRANSPORT_MESSAGE_HEADERS: text_value(headers),
        PR_SENDER_NAME: text_value("Friend"),
        PR_SENDER_EMAIL_ADDRESS: text_value(sender),
        PR_CLIENT_SUBMIT_TIME: time_value(SUBMITTED_TICKS),
        PR_BODY: text_value(body or f"Body of message {number}."),
    }
    recipient = {
        PR_DISPLAY_NAME: text_value(to),
        PR_EMAIL_ADDRESS: text_value(to),
    }
    return FakePffMessage(values, recipients=[recipient], attachments=attachments)


SENT_FOLDER_ID = 102
TRASH_FOLDER_ID = 104


def outlook_tree() -> tuple[FakePffFolder, dict[int, PropertyValue]]:
    """Return the folders of a small German Outlook mailbox and its store.

    Inbox holds two emails and one damaged item, `Gesendete Elemente` (Sent,
    by the store) one email and a subfolder `2019` with one more, `Kalender`
    an appointment, and `[Gmail]/Alle Nachrichten` a copy of an Inbox email.
    """
    report = FakePffAttachment(
        {
            PR_ATTACH_METHOD: long_value(1),
            PR_ATTACH_LONG_FILENAME: text_value("report.txt"),
        },
        b"numbers",
    )
    unreadable = FakePffAttachment(
        {PR_ATTACH_METHOD: long_value(1), PR_ATTACH_LONG_FILENAME: text_value("x")}
    )
    link = FakePffAttachment({PR_ATTACH_METHOD: long_value(2)})
    inbox = FakePffFolder(
        "Posteingang",
        [
            pst_mail(1, attachments=[report, unreadable, link]),
            None,
            pst_mail(2, subject="Greetings"),
        ],
        identifier=101,
    )
    year = FakePffFolder("2019", [pst_mail(4, sender="ayse@acme.com")], identifier=103)
    sent = FakePffFolder(
        "Gesendete Elemente",
        [pst_mail(3, sender="ayse@acme.com", to="friend@example.org")],
        [year],
        identifier=SENT_FOLDER_ID,
    )
    trash = FakePffFolder("Gelöschte Elemente", identifier=TRASH_FOLDER_ID)
    appointment = FakePffMessage(
        {
            PR_MESSAGE_CLASS: text_value("IPM.Appointment"),
            PR_SUBJECT: text_value("Dentist"),
        }
    )
    calendar = FakePffFolder("Kalender", [appointment], identifier=105)
    all_mail = FakePffFolder("Alle Nachrichten", [pst_mail(1)], identifier=107)
    gmail = FakePffFolder("[Gmail]", [], [all_mail], identifier=106)
    top = FakePffFolder(
        "Oberste Ebene der Outlook-Datendatei",
        [],
        [inbox, gmail, sent, trash, calendar, None],
        identifier=100,
    )
    search = FakePffFolder("Search Root", [pst_mail(9)], identifier=99)
    root = FakePffFolder(None, [], [search, top], identifier=1)
    store = {
        PR_DISPLAY_NAME: text_value("Ayşe"),
        0x35E0: entry_id(100),
        0x35E4: entry_id(SENT_FOLDER_ID),
        0x35E3: entry_id(TRASH_FOLDER_ID),
    }
    return root, store


def attachment_email(message_id: str, filename: str) -> bytes:
    return (
        "From: Bank <info@bank.com>\n"
        "To: Ali <ali@acme.com>\n"
        "Subject: Ekstre\n"
        "Date: Mon, 03 Jun 2019 09:00:00 +0300\n"
        f"Message-ID: <{message_id}>\n"
        "MIME-Version: 1.0\n"
        'Content-Type: multipart/mixed; boundary="b"\n'
        "\n"
        "--b\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "\n"
        "Hesap özetiniz ektedir.\n"
        "--b\n"
        f'Content-Type: application/pdf; name="{filename}"\n'
        f'Content-Disposition: attachment; filename="{filename}"\n'
        "Content-Transfer-Encoding: base64\n"
        "\n"
        "JVBERi0=\n"
        "--b--\n"
    ).encode()


def find_test_sources(tmp_path: Path) -> list:
    write_mbox(
        tmp_path / "src" / "a" / "Inbox",
        [
            make_email("1", subject="Çağrı notları", body="Toplantı yarın"),
            make_email("2", subject="Invoice 2018", date="Mon, 01 Jan 2018 10:00:00"),
            attachment_email("3", "ekstre.pdf"),
        ],
    )
    write_mbox(
        tmp_path / "src" / "b" / "Sent",
        [make_email("1", subject="Çağrı notları", body="Toplantı yarın")],
    )
    return mark_copies(find_sources([tmp_path / "src"]))


MINUTE = datetime.timedelta(minutes=1)


EPOCH_1601 = datetime.datetime(1601, 1, 1)


APPOINTMENT_NAMES = {
    (PSETID_APPOINTMENT, 0x8208): 0x8001,  # Location.
    (PSETID_APPOINTMENT, 0x820D): 0x8002,  # Start.
    (PSETID_APPOINTMENT, 0x820E): 0x8003,  # End.
    (PSETID_APPOINTMENT, 0x8216): 0x8004,  # Recurrence.
    (PSETID_APPOINTMENT, 0x8223): 0x8005,  # Recurring.
    (PSETID_APPOINTMENT, 0x8233): 0x8006,  # Time zone.
    (PSETID_APPOINTMENT, 0x8234): 0x8007,  # Time zone name.
    (PSETID_MEETING, 0x23): 0x8008,  # Global object id.
    (PSETID_APPOINTMENT, 0x8215): 0x8009,  # All day.
}


def minutes(moment: datetime.datetime) -> int:
    """Return a local time in minutes since 1601, as recurrence blobs store it."""
    return (moment - EPOCH_1601) // MINUTE


def berlin_time_zone() -> bytes:
    """A PidLidTimeZoneStruct: UTC+1, summer time from the last Sunday of March."""
    standard = struct.pack("<8H", 0, 10, 0, 5, 3, 0, 0, 0)
    daylight = struct.pack("<8H", 0, 3, 0, 5, 2, 0, 0, 0)
    return struct.pack("<iiiH", -60, 0, -60, 0) + standard + b"\0\0" + daylight


def weekly_blob(*, writer_version: int = 0x3008) -> bytes:
    """A weekly series on Tuesdays at 10:00 for 10 weeks, from 2019-03-05.

    The second occurrence is deleted; the third moves to 14:00 with a new
    subject.
    """
    first = datetime.datetime(2019, 3, 5)
    deleted_day = minutes(first + datetime.timedelta(days=7))
    moved_day = minutes(first + datetime.timedelta(days=14))
    blob = struct.pack("<HHHHHIII", 0x3004, 0x3004, 0x200B, 0x1, 0, 0, 1, 0)
    blob += struct.pack("<IIII", 1 << 2, 0x2022, 10, 1)
    blob += struct.pack("<III", 2, deleted_day, moved_day)
    blob += struct.pack("<II", 1, moved_day)
    blob += struct.pack("<II", minutes(first), minutes(first) + 70 * 1440)
    blob += struct.pack("<IIII", 0x3006, writer_version, 600, 660)
    subject = "Moved review"
    blob += struct.pack("<H", 1)
    blob += struct.pack(
        "<IIIH", moved_day + 840, moved_day + 900, moved_day + 600, 0x0001
    )
    blob += struct.pack("<HH", len(subject) + 1, len(subject)) + subject.encode()
    blob += struct.pack("<I", 0)
    if writer_version >= 0x3009:
        blob += struct.pack("<I", 0)
    blob += struct.pack("<I", 0)
    blob += struct.pack("<III", moved_day + 840, moved_day + 900, moved_day + 600)
    blob += struct.pack("<H", len(subject)) + subject.encode("utf-16-le")
    blob += struct.pack("<I", 0)
    return blob + struct.pack("<I", 0)


def appointment(names: NamedProperties, *, recurring: bool) -> MapiMessage:
    start = datetime.datetime(2019, 3, 5, 9, tzinfo=datetime.timezone.utc)
    values = {
        0x001A: text_value("IPM.Appointment"),
        PR_SUBJECT: text_value("Weekly review"),
        PR_BODY: text_value("Bring the numbers; all of them."),
        names.get(PSETID_APPOINTMENT, 0x8208) or 0: text_value("Room 4"),
        names.get(PSETID_APPOINTMENT, 0x820D) or 0: time_value(filetime(start)),
        names.get(PSETID_APPOINTMENT, 0x820E)
        or 0: time_value(filetime(start + 60 * MINUTE)),
        names.get(PSETID_APPOINTMENT, 0x8223) or 0: boolean_value(recurring),
        names.get(PSETID_APPOINTMENT, 0x8233) or 0: binary_value(berlin_time_zone()),
        names.get(PSETID_APPOINTMENT, 0x8234) or 0: text_value("Berlin"),
        names.get(PSETID_MEETING, 0x23) or 0: binary_value(b"\x04\x00\xab"),
    }
    if recurring:
        blob_id = names.get(PSETID_APPOINTMENT, 0x8216) or 0
        values[blob_id] = binary_value(weekly_blob())
    return MapiMessage(properties=bag(values))
