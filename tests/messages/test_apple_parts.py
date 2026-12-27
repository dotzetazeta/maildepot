"""Attachments that Apple Mail keeps in files beside the email."""

from __future__ import annotations

import plistlib
import zipfile
from pathlib import Path

import pytest

from maildepot import Email
from maildepot import MailData
from maildepot._messages.apple_parts import StoredPart
from maildepot._messages.apple_parts import fill_parts
from maildepot._messages.apple_parts import has_parts_apart

PDF = b"%PDF-1.7\n" + bytes(range(256)) * 3

_EMAIL = b"""\
From: Emma Clark <emma@example.com>
To: Daniel Reed <daniel@example.com>
Subject: Plans
Date: Tue, 05 Mar 2019 10:00:00 +0000
Message-ID: <plans@example.com>
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="outer"

A line for old programs.
--outer
Content-Type: multipart/related; boundary="inner"

--inner
Content-Type: text/plain

See the files.
--inner
Content-Type: image/png; name="logo.png"
X-Apple-Content-Length: 12
Content-Transfer-Encoding: base64

--inner--

--outer
Content-Type: application/pdf
Content-Disposition: attachment; filename="caf\xc3\xa9.pdf"
Content-Transfer-Encoding: base64
X-Apple-Content-Length: 1046


--outer
Content-Type: text/csv; name="list.csv"
Content-Transfer-Encoding: quoted-printable
X-Apple-Content-Length:
 9

--outer--
"""


def _save(directory: Path, data: bytes) -> Path:
    """Write the email and its files as Apple Mail does."""
    messages = directory / "INBOX.mbox" / "Data" / "Messages"
    messages.mkdir(parents=True)
    flags = plistlib.dumps({"flags": 1})
    path = messages / "123.partial.emlx"
    path.write_bytes(b"%d\n" % len(data) + data + flags)
    kept = messages.parent / "Attachments" / "123"
    for number, name, content in (
        ("1.2", "Mail Attachment.png", b"\x89PNG"),
        ("2", "cafe\u0301.pdf", PDF),
        ("3", "list.csv", "a=b;ç\n".encode()),
    ):
        (kept / number).mkdir(parents=True)
        (kept / number / name).write_bytes(content)
    return kept


def _attachments(email: Email) -> dict[str, bytes]:
    return {file.name: file.data for file in email.attachments}


@pytest.mark.parametrize("line_end", [b"\n", b"\r\n"])
def test_attachments_are_put_back(tmp_path: Path, line_end: bytes) -> None:
    _save(tmp_path, _EMAIL.replace(b"\n", line_end))

    email = next(MailData(tmp_path).find())
    report = MailData(tmp_path).merge(tmp_path / "home")

    files = _attachments(email)
    assert files["logo.png"] == b"\x89PNG"
    assert files["café.pdf"] == PDF
    assert files["list.csv"].replace(b"\r\n", b"\n") == "a=b;ç\n".encode()
    assert email.body.strip() == "See the files."
    assert not has_parts_apart(email.data)
    assert email.data.count(b"\n") == email.data.count(line_end)
    assert report.issues == 0


def test_the_rest_of_the_email_stays_as_it_is(tmp_path: Path) -> None:
    del tmp_path
    filled, missing = fill_parts(_EMAIL, lambda _number, _name: StoredPart(b"x"))

    assert missing == []
    assert filled.startswith(_EMAIL[: _EMAIL.index(b"X-Apple")])
    assert filled.endswith(b"=\n\n--outer--\n") or filled.endswith(b"x\n--outer--\n")


def test_older_versions_keep_the_part_as_it_was_sent(tmp_path: Path) -> None:
    kept = _save(tmp_path, _EMAIL)
    messages = kept.parent.parent / "Messages"
    (kept / "2" / "cafe\u0301.pdf").unlink()
    (kept / "1.2" / "Mail Attachment.png").unlink()
    (messages / "123.2.emlxpart").write_bytes(b"SGVs\nbG8=\n")
    # This one is not base64, whatever the email says.
    (messages / "123.1.2.emlxpart").write_bytes(b"\x89PNG")

    files = _attachments(next(MailData(tmp_path).find()))

    assert files["café.pdf"] == b"Hello"
    assert files["logo.png"] == b"\x89PNG"


def test_a_file_among_several_is_known_by_its_name(tmp_path: Path) -> None:
    kept = _save(tmp_path, _EMAIL)
    (kept / "2" / ".DS_Store").write_bytes(b"x")
    (kept / "2" / "another.pdf").write_bytes(b"x")
    (kept / "1.2" / "another.png").write_bytes(b"x")

    report = MailData(tmp_path).merge(tmp_path / "home")

    files = _attachments(next(MailData(tmp_path).find()))
    assert files["café.pdf"] == PDF
    assert report.issues == 1
    issues = (tmp_path / "home" / "_maildepot" / "issues.csv").read_text("utf-8-sig")
    assert "that were not found: logo.png" in issues


def test_a_file_that_cannot_be_read_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _save(tmp_path, _EMAIL)
    read = Path.read_bytes

    def broken(self: Path) -> bytes:
        if self.suffix == ".pdf":
            raise OSError("damaged")
        return read(self)

    monkeypatch.setattr(Path, "read_bytes", broken)

    assert MailData(tmp_path).merge(tmp_path / "home").issues == 1


def test_in_an_archive_they_are_named(tmp_path: Path) -> None:
    _save(tmp_path / "in", _EMAIL)
    with zipfile.ZipFile(tmp_path / "mail.zip", "w") as archive:
        for path in (tmp_path / "in").rglob("*"):
            archive.write(path, path.relative_to(tmp_path / "in"))

    MailData(tmp_path / "mail.zip").merge(tmp_path / "home")

    issues = (tmp_path / "home" / "_maildepot" / "issues.csv").read_text("utf-8-sig")
    assert "when the archive is unpacked: logo.png, café.pdf, list.csv" in issues


def test_a_part_that_has_its_content_is_left_alone() -> None:
    data = _EMAIL.replace(b"9\n\n", b"9\n\na,b\n")

    asked: list[str] = []

    def nothing(number: str, _name: str | None) -> None:
        asked.append(number)

    filled, missing = fill_parts(data, nothing)

    assert filled == data
    assert asked == ["1.2", "2"]
    assert missing == ["logo.png", "café.pdf"]


def test_an_email_that_is_one_file_has_the_number_1() -> None:
    data = b"Content-Type: application/pdf\nX-Apple-Content-Length: 5\n\n"

    filled, missing = fill_parts(
        data, lambda number, _name: StoredPart(number.encode())
    )
    _same, unnamed = fill_parts(data, lambda _number, _name: None)

    assert (filled, missing) == (b"Content-Type: application/pdf\n\n1", [])
    assert unnamed == ["part 1"]


def test_an_email_that_ends_too_early_or_never_is_read() -> None:
    cut = _EMAIL[: _EMAIL.index(b"--inner--")]
    deep = b"X-Apple-Content-Length: 1\n"
    for level in range(60):
        text = b"Content-Type: multipart/mixed; boundary=b%d\n\n--b%d\n"
        deep = text % (level, level) + deep

    assert fill_parts(cut, lambda _number, _name: StoredPart(b"x"))[1] == []
    assert fill_parts(deep, lambda _number, _name: StoredPart(b"x")) == (deep, [])
