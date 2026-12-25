from __future__ import annotations

import sys
from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot import ConfigError
from maildepot import ExportError
from maildepot import MailData
from maildepot import export
from maildepot._cli import main
from maildepot._export.pdf import find_pdf_font

pypdf = pytest.importorskip("pypdf")
pytest.importorskip("fpdf")
if find_pdf_font() is None:
    pytest.skip("no font for PDF files", allow_module_level=True)


@pytest.fixture
def backups(tmp_path: Path) -> Path:
    directory = tmp_path / "backups"
    undated = make_email("u", subject="Without a date").replace(b"Date:", b"X-Date:")
    newer = make_email("n", subject="Newer", date="Tue, 02 Mar 2021 10:00:00 +0000")
    # An hour later on the clock, and yet earlier than "Older".
    oldest = make_email("a", subject="Oldest", date="Mon, 01 Jan 2018 11:30:00 +0300")
    older = make_email("b", subject="Older", date="Mon, 01 Jan 2018 10:30:00 +0000")
    write_mbox(directory / "Inbox", [undated, newer, older])
    write_mbox(directory / "Sent", [oldest])
    return directory


def _titles(path: Path) -> list[str]:
    return [str(entry.title) for entry in pypdf.PdfReader(path).outline]


def test_export_to_a_pdf_name_makes_one_pdf_by_date(
    backups: Path, tmp_path: Path
) -> None:
    target = tmp_path / "new" / "Case.PDF"
    mail = MailData(backups)

    planned = export(mail.find(), target, dry_run=True)
    assert planned == [target]
    assert not target.parent.exists()

    assert export(mail.find(), target) == [target]

    assert _titles(target) == [
        "2018-01-01 Oldest",
        "2018-01-01 Older",
        "2021-03-02 Newer",
        "undated Without a date",
    ]
    pages = pypdf.PdfReader(target).pages
    assert "Oldest" in pages[0].extract_text()
    assert "Without a date" in pages[-1].extract_text()
    assert [path.name for path in target.parent.iterdir()] == ["Case.PDF"]


def test_one_pdf_is_never_written_over(backups: Path, tmp_path: Path) -> None:
    target = tmp_path / "case.pdf"
    target.write_bytes(b"mine")

    with pytest.raises(ExportError, match="exists"):
        export(MailData(backups).find(), target)

    assert target.read_bytes() == b"mine"


def test_one_pdf_without_emails_is_not_made(backups: Path, tmp_path: Path) -> None:
    target = tmp_path / "case.pdf"

    assert export(MailData(backups).find(sender="nobody"), target) == []

    assert not target.exists()


def test_one_pdf_refuses_what_it_cannot_hold(backups: Path, tmp_path: Path) -> None:
    mail = MailData(backups)
    with pytest.raises(ConfigError, match="cannot hold html files"):
        export(mail.find(), tmp_path / "case.pdf", "html")
    with pytest.raises(ConfigError, match="cannot hold attachments"):
        export(mail.find(), tmp_path / "case.pdf", attachments=True)
    assert not (tmp_path / "case.pdf").exists()


def test_one_pdf_names_the_missing_package(
    backups: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "pypdf", None)

    with pytest.raises(ExportError, match=r"pypdf .*maildepot\[pdf\]"):
        export(MailData(backups).find(), tmp_path / "case.pdf")


def test_cli_find_exports_one_pdf(
    backups: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "case.pdf"
    command = ["find", str(backups), "--no-progress", "--export", str(target)]

    assert main([*command, "--with-attachments"]) == 2
    assert main([*command, "--subject", "oldest"]) == 0

    assert f"1 email written to {target}" in capsys.readouterr().err
    assert _titles(target) == ["2018-01-01 Oldest"]
