"""Outlook .msg files and Apple Mail's .emlx files."""

from __future__ import annotations

import builtins
import plistlib
import struct
import uuid
import zipfile
from pathlib import Path
from typing import Any
from typing import cast

import pytest

from helpers import make_email
from helpers import parse
from helpers import time_value
from maildepot import IncompleteError
from maildepot import MailData
from maildepot import MailHome
from maildepot._messages.emlx import parse_emlx
from maildepot._outlook.email import build_email
from maildepot._outlook.msg import read_msg
from maildepot._outlook.named_properties import PSETID_APPOINTMENT
from maildepot._outlook.named_properties import NamedValues
from maildepot._outlook.properties import PT_SYSTIME
from maildepot._outlook.rtf import decompress_rtf
from msg_files import MsgItem
from msg_files import msg_bytes
from msg_files import number
from msg_files import ole_bytes
from msg_files import texts

SUBJECT, BODY, MESSAGE_ID = 0x0037, 0x1000, 0x1035
SENDER_NAME, SENDER_ADDRESS = 0x0C1A, 0x0C1F
RECIPIENT_TYPE, NAME, ADDRESS = 0x0C15, 0x3001, 0x39FE
CLASS = 0x001A
FILE_NAME, FILE_DATA = 0x3707, 0x3701
SENT_TICKS = 131_963_040_000_000_000
LONG, STRING8, BINARY = 0x0003, 0x001E, 0x0102


def _mail(number_: int = 1, **more: str) -> MsgItem:
    return MsgItem(
        values={
            **texts(
                {
                    CLASS: "IPM.Note",
                    SUBJECT: more.get("subject", f"Teklif {number_}"),
                    BODY: "Merhaba, ekte teklif var.",
                    MESSAGE_ID: f"<msg{number_}@acme.com>",
                    SENDER_NAME: "Çağrı Öz",
                    SENDER_ADDRESS: "cagri@acme.com",
                }
            ),
            (0x0039, PT_SYSTIME): time_value(SENT_TICKS).data or b"",
        },
        recipients=[
            {
                **texts({NAME: "Veli", ADDRESS: "veli@acme.com"}),
                (RECIPIENT_TYPE, LONG): number(1),
            }
        ],
        attachments=[
            {
                **texts({FILE_NAME: "teklif.pdf"}),
                (0x3705, LONG): number(1),
                (FILE_DATA, BINARY): b"%PDF-" + b"x" * 5000,
            }
        ],
    )


def test_msg_file_becomes_an_email_with_its_attachment(tmp_path: Path) -> None:
    folder = tmp_path / "acme" / "Teklifler"
    folder.mkdir(parents=True)
    (folder / "a.msg").write_bytes(msg_bytes(_mail()))

    email = next(MailData(tmp_path).find())

    assert (email.sender, email.address) == (
        "Çağrı Öz <cagri@acme.com>",
        "cagri@acme.com",
    )
    assert email.recipients == "Veli <veli@acme.com>"
    assert email.subject == "Teklif 1"
    assert email.date is not None
    assert email.date.isoformat() == "2019-03-06T00:00:00+00:00"
    assert "ekte teklif var" in email.body
    assert email.folder == "Teklifler"
    assert [(file.name, file.size) for file in email.attachments] == [
        ("teklif.pdf", 5005)
    ]


def test_msg_file_keeps_an_attached_email_and_names_what_it_lacks() -> None:
    inner = MsgItem(texts({SUBJECT: "Inner", BODY: "Deep text", CLASS: "IPM.Note"}))
    outer = MsgItem(
        {**texts({SUBJECT: "Outer"}), (BODY, 0x0102 | 0x1000): b""}, items=[inner]
    )

    message, _names = read_msg(msg_bytes(outer))
    data = build_email(message)

    assert b"message/rfc822" in data
    assert b"Deep text" in data
    assert message.properties.missing == {BODY}


def test_msg_file_reads_8_bit_text_in_the_given_charset() -> None:
    item = MsgItem({(SUBJECT, STRING8): "Şubat İğne".encode("cp1254")})
    wrong_page = MsgItem(
        {(SUBJECT, STRING8): "öäü".encode("cp1252"), (0x3FFD, LONG): number(65001)}
    )

    turkish, _names = read_msg(msg_bytes(item), fallback_charset="cp1254")
    western, _names = read_msg(msg_bytes(wrong_page), fallback_charset="utf-8")

    assert turkish.properties.subject() == "Şubat İğne"
    assert western.properties.subject() == "öäü"


def test_msg_file_has_named_and_multiple_properties() -> None:
    guid = PSETID_APPOINTMENT
    # Property 0x8208 (the place) is the first named one, 0x8000.
    entry = struct.pack("<IHH", 0x8208, 3 << 1, 0)
    many = 0x101F
    item = MsgItem(
        {
            **texts({CLASS: "IPM.Appointment", 0x8000: "Room 5"}),
            (0x8001, many): "red|blue".encode("utf-16-le").replace(b"|\0", b"|"),
            (0x8002, 0x101E): b"one|two",
        },
        names={2: guid.bytes_le, 3: entry, 4: b""},
    )

    message, names = read_msg(msg_bytes(item))

    values = NamedValues(message.properties, names)
    assert values.text(guid, 0x8208) == "Room 5"
    assert values.text(uuid.UUID(int=5), 0x8208) is None
    assert struct.unpack_from("<I", message.properties.binary(0x8002) or b"")[0] == 2


def test_merge_takes_msg_files_from_a_zip_and_reports_damaged_ones(
    tmp_path: Path,
) -> None:
    whole = msg_bytes(_mail())
    with zipfile.ZipFile(tmp_path / "mail.zip", "w") as archive:
        archive.writestr("Post/1.msg", whole)
        archive.writestr("Post/2.msg", whole[:700])
        archive.writestr("Post/3.msg", msg_bytes(_mail(3)))
        contact = MsgItem(texts({CLASS: "IPM.Contact", NAME: "Ayşe"}))
        archive.writestr("Post/4.msg", msg_bytes(contact))
        archive.writestr("other/build.msg", b"not Outlook's")

    report = MailData(tmp_path).merge(tmp_path / "out", include="contacts")
    checked = MailHome(tmp_path / "out").verify(deep=True)

    assert (report.written, report.errors, report.items) == (2, 1, {"contacts": 1})
    assert [problem.kind for problem in checked.problems] == ["unread"]
    assert "2.msg cannot be read" in checked.problems[0].detail


def test_msg_files_without_olefile_are_named_as_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "mail").mkdir()
    (tmp_path / "mail" / "a.msg").write_bytes(msg_bytes(_mail()))
    real_import = builtins.__import__

    def without_olefile(name: str, *args: object) -> object:
        if name == "olefile":
            raise ImportError(name)
        return real_import(name, *cast(Any, args))

    monkeypatch.setattr(builtins, "__import__", without_olefile)
    with pytest.raises(IncompleteError, match=r"pip install maildepot\[msg\]"):
        list(MailData(tmp_path).find())


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"From: a", "not an Outlook message file"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 40, "damaged"),
        (msg_bytes(MsgItem({}))[:600], "damaged"),
        (ole_bytes({"Workbook": b"numbers"}), "without an Outlook item"),
    ],
)
def test_msg_file_that_is_damaged_raises(data: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        read_msg(data)


def test_msg_file_without_its_rtf_body_is_an_issue(tmp_path: Path) -> None:
    item = _mail()
    values = {**item.values, (0x1009, BINARY): b"\x20\0\0\0\x10\0\0\0LZFx\0\0\0\0"}
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.msg").write_bytes(msg_bytes(MsgItem(values)))

    report = MailData(tmp_path / "in").merge(tmp_path / "out")

    assert (report.written, report.issues) == (1, 1)
    issues = tmp_path / "out" / "_maildepot" / "issues.csv"
    assert "a.msg is incomplete: missing" in issues.read_text("utf-8-sig")


def _packed(body: bytes, size: int, kind: bytes = b"LZFu") -> bytes:
    return struct.pack("<II4sI", len(body) + 12, size, kind, 0) + body


def test_rtf_body_is_unpacked() -> None:
    # The example of [MS-OXRTFCP] 4.1.1.
    example = bytes.fromhex(
        "2d0000002b0000004c5a4675f1c5c7a703000a007263706731323542320af3"
        "2068656c090020627705b06c647d0a800fa0"
    )
    text = rb"{\rtf1\ansi\ansicpg1252\pard hello world}" + b"\r\n"

    assert decompress_rtf(example) == text
    # Text that repeats itself, as 4.2.1.
    repeated = _packed(bytes.fromhex("0610570d5a5859400d6e7d010eb0"), 9)
    assert len(decompress_rtf(repeated)) <= 9
    assert decompress_rtf(_packed(b"plain", 5, b"MELA")) == b"plain"


@pytest.mark.parametrize("data", [b"", _packed(b"", 0, b"none")])
def test_rtf_body_of_another_kind_raises(data: bytes) -> None:
    with pytest.raises(ValueError, match="RTF"):
        decompress_rtf(data)


def _emlx(data: bytes, flags: int | None = 1) -> bytes:
    tail = b""
    if flags is not None:
        tail = plistlib.dumps({"flags": flags, "subject": "x"})
    return str(len(data)).encode().ljust(10) + b"\n" + data + tail


def test_apple_mail_folders_are_merged_under_their_names(tmp_path: Path) -> None:
    account = tmp_path / "Mail" / "V10" / "0A1B-ACCOUNT"
    for folder, start in (("INBOX.mbox", 1), ("Work.mbox/2019.mbox", 10)):
        messages = account / folder / "77-ID" / "Data" / "3" / "Messages"
        messages.mkdir(parents=True)
        (messages / f"{start}.emlx").write_bytes(_emlx(make_email(f"{start}")))
        unread = _emlx(make_email(f"{start + 1}"), flags=0)
        (messages / f"{start + 1}.emlx").write_bytes(unread)

    mail = MailData(tmp_path)
    report = mail.merge(tmp_path / "out")

    assert [box.folder for box in mail] == ["INBOX", "Work/2019"]
    assert {box.account for box in mail} == {"0A1B-ACCOUNT"}
    assert report.written == 4
    assert MailHome(tmp_path / "out").verify(deep=True).is_ok
    tree = MailHome(tmp_path / "out")
    assert [email.is_unread for email in tree.find(folder="Inbox")] == [False, True]


def test_apple_mail_file_with_deleted_mail_goes_to_trash(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "1.emlx").write_bytes(_emlx(make_email("1"), flags=0b11))

    assert [email.folder for email in MailData(tmp_path).find()] == ["Trash"]


def test_emlx_says_when_attachments_are_kept_apart(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    data = make_email("1", extra="X-Apple-Content-Length: 5000", body="")
    (tmp_path / "a" / "1.partial.emlx").write_bytes(_emlx(data))
    (tmp_path / "a" / "2.emlx").write_bytes(b"no length")

    report = MailData(tmp_path).merge(tmp_path / "out")

    assert (report.written, report.errors, report.issues) == (1, 1, 1)
    issues = (tmp_path / "out" / "_maildepot" / "issues.csv").read_text("utf-8-sig")
    assert "attachments of 1.partial.emlx are not in the email" in issues
    assert "does not start with a length" in issues


def test_parse_emlx_leaves_what_it_does_not_know() -> None:
    plain = make_email("1")
    crlf = plain.replace(b"\n", b"\r\n")
    marked = b"Status: O\n" + plain

    assert parse_emlx(_emlx(plain, flags=None)).data == plain
    assert parse_emlx(_emlx(marked)).data == marked
    assert parse_emlx(_emlx(crlf)).data.startswith(b"Status: RO\r\nX-Mozilla-Status: ")
    assert parse_emlx(_emlx(plain) + b"junk").data == plain
    assert parse(parse_emlx(_emlx(plain)).data)["Message-ID"] == "<1>"
    no_flags = str(len(plain)).encode() + b"\n" + plain + plistlib.dumps({"a": 1})
    assert parse_emlx(no_flags).data == plain
    with pytest.raises(ValueError, match="ends before"):
        parse_emlx(b"5000\n" + plain)
