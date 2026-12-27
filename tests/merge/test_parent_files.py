"""Email folders that hold only other folders have a file too."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot import MailData
from maildepot import MailHome


def _backup(root: Path) -> Path:
    write_mbox(root / "emma" / "Work.sbd" / "Clients.sbd" / "Acme", [make_email("1")])
    return root


def _home(tmp_path: Path, *, split_by_year: bool = False) -> Path:
    MailData(_backup(tmp_path / "in"), accounts={"*": "emma"}).merge(
        tmp_path / "home", split_by_year=split_by_year
    )
    return tmp_path / "home" / "emma"


def test_each_parent_has_an_empty_file(tmp_path: Path) -> None:
    emma = _home(tmp_path)

    assert (emma / "Work").read_bytes() == b""
    assert (emma / "Work.sbd" / "Clients").read_bytes() == b""
    assert MailHome(emma.parent).verify(deep=True).is_ok
    assert [box.folder for box in MailHome(emma.parent)] == ["Work/Clients/Acme"]


def test_only_files_with_mail_are_reported(tmp_path: Path) -> None:
    data = MailData(_backup(tmp_path / "in"), accounts={"*": "emma"})

    planned = data.merge(tmp_path / "home", dry_run=True)
    assert not (tmp_path / "home").exists()
    report = data.merge(tmp_path / "home")

    expected = ["emma/Work.sbd/Clients.sbd/Acme"]
    assert planned.files == expected
    assert report.files == expected


def test_a_parent_takes_the_mail_that_comes_later(tmp_path: Path) -> None:
    emma = _home(tmp_path)
    write_mbox(tmp_path / "in" / "emma" / "Work", [make_email("2")])

    report = MailData(tmp_path / "in", accounts={"*": "emma"}).merge(emma.parent)

    assert report.added == 1
    assert b"<2>" in (emma / "Work").read_bytes()
    assert not (emma / "Work-002").exists()
    assert MailHome(emma.parent).verify(deep=True).is_ok


def test_a_home_split_by_year_has_them_too(tmp_path: Path) -> None:
    emma = _home(tmp_path, split_by_year=True)
    acme = emma / "Work.sbd" / "Clients.sbd" / "Acme"

    assert acme.read_bytes() == b""
    assert acme.with_name("Acme.sbd").is_dir()
    write_mbox(emma / "Work", [make_email("3")])

    data = MailData(tmp_path / "in", accounts={"*": "emma"})
    data.merge(emma.parent, split_by_year=True, accept_changes=True)

    # What a mail program put into the parent counts as merged.
    write_mbox(tmp_path / "in" / "emma" / "Work", [make_email("3")])
    again = MailData(tmp_path / "in", accounts={"*": "emma"})
    assert again.merge(emma.parent, split_by_year=True).added == 0


@pytest.mark.parametrize("dry_run", [True, False])
def test_an_older_home_gets_them_at_the_next_merge(
    tmp_path: Path, dry_run: bool
) -> None:
    emma = _home(tmp_path)
    for parent in (emma / "Work", emma / "Work.sbd" / "Clients"):
        parent.unlink()
    state = sqlite3.connect(emma.parent / "_maildepot" / "state.sqlite")
    state.execute("DELETE FROM files WHERE size = 0")
    state.commit()
    state.close()

    data = MailData(tmp_path / "in", accounts={"*": "emma"})
    report = data.merge(emma.parent, dry_run=dry_run)

    assert report.added == 0
    assert (emma / "Work").exists() is not dry_run
    assert (emma / "Work.sbd" / "Clients").exists() is not dry_run


def test_an_empty_folder_named_like_an_outlook_file_is_no_failure(
    tmp_path: Path,
) -> None:
    write_mbox(tmp_path / "in" / "emma" / "Old.pst.sbd" / "2009", [make_email("1")])
    MailData(tmp_path / "in", accounts={"*": "emma"}).merge(tmp_path / "home")

    home = MailHome(tmp_path / "home")

    assert (tmp_path / "home" / "emma" / "Old.pst").is_file()
    assert len(list(home.find())) == 1
    assert home.accounts == ["emma"]
