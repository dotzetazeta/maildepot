"""`~`, relative paths and links work wherever a path can be given."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot import MailData
from maildepot import MailHome
from maildepot import MailLite
from maildepot import export
from maildepot import save_attachments
from maildepot._cli import main
from maildepot._messages.folder_names import load_folder_names


@pytest.fixture
def user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make a directory with some mail the home directory of the user."""
    home = tmp_path / "user"
    write_mbox(home / "old" / "Inbox", [make_email("1"), make_email("2")])
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return home


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("this account may not make links")


def test_python_takes_the_home_directory(user_home: Path) -> None:
    (user_home / "map.json").write_text(json.dumps({"*": "emma"}), encoding="utf-8")
    (user_home / "names.json").write_text('{"Post": "Inbox"}', encoding="utf-8")

    data = MailData("~/old", accounts="~/map.json")
    data.merge("~/mail-home")
    export(MailHome("~/mail-home").find(), "~/found")
    export(data.find(), "~/found.zip")
    save_attachments(data.find(), "~/attached")
    index = MailLite("~/lite/mail.sqlite")
    index.update(data)
    data.copy_to("~/collected")

    assert data.paths == [(user_home / "old").resolve()]
    assert {box.account for box in data} == {"emma"}
    assert load_folder_names("~/names.json") == {"Post": "Inbox"}
    assert index.path == (user_home / "lite" / "mail.sqlite").resolve()
    assert len(list(index.find())) == 2
    for name in ("mail-home", "found", "found.zip", "lite/mail.sqlite", "collected"):
        assert (user_home / name).exists(), name
    assert list(Path.cwd().iterdir()) == []


def test_commands_take_the_home_directory(
    user_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for arguments in (
        ["scan", "~/old", "--write-account-map", "~/map.json"],
        ["scan", "~/old", "--account-map", "~/map.json", "--copy-to", "~/collected"],
        ["merge", "~/old", "--to", "~/mail-home", "--account-map", "~/map.json"],
        ["verify", "~/mail-home"],
        ["missing", "~/old", "--from", "~/mail-home"],
        ["index", "~/old", "--index", "~/mail.sqlite"],
        ["find", "--index", "~/mail.sqlite", "--export", "~/found.zip"],
        ["find", "~/old", "--attachments-to", "~/attached"],
        ["summary", "~/mail-home"],
        ["update", "~/mail-home"],
    ):
        assert main(arguments) == 0, (arguments, capsys.readouterr().err)

    for name in ("map.json", "collected", "mail-home", "mail.sqlite", "found.zip"):
        assert (user_home / name).exists(), name
    assert list(Path.cwd().iterdir()) == []


def test_the_configuration_file_takes_the_home_directory(user_home: Path) -> None:
    (user_home / "maildepot.toml").write_text(
        '[common]\nsources = ["~/old"]\n[merge]\nto = "~/mail-home"\n',
        encoding="utf-8",
    )

    assert main(["merge", "--config", "~/maildepot.toml"]) == 0

    assert (user_home / "mail-home" / "_maildepot").is_dir()
    assert list(Path.cwd().iterdir()) == []


def test_a_relative_path_stays_the_same_place(
    user_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(user_home)
    data = MailData("old")
    index = MailLite("mail.sqlite")
    monkeypatch.chdir("old")

    index.update(data)

    assert len(list(index.find())) == 2
    assert (user_home / "mail.sqlite").is_file()


def test_a_mail_home_knows_files_it_read_through_a_link(
    user_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = user_home / "link"
    _link(link, user_home / "old")
    with monkeypatch.context() as patch:
        # As before 2.3: the path was kept as it was typed.
        patch.setattr("maildepot._scan.find.full_path", Path)
        patch.setattr("maildepot._mail_data.full_path", Path)
        MailData(link).merge("~/mail-home", dedup=False)
        MailLite("~/mail.sqlite").update(MailData(link))

    report = MailData(link).merge("~/mail-home", dedup=False)
    MailLite("~/mail.sqlite").update(MailData(link))
    with closing(sqlite3.connect(user_home / "mail.sqlite")) as connection:
        ((messages,),) = connection.execute("SELECT count(*) FROM messages")

    assert report.added == 0
    assert messages == 2
    assert len(list(MailHome("~/mail-home").find())) == 2


def test_patterns_take_the_home_directory_and_links(user_home: Path) -> None:
    write_mbox(user_home / "old" / "Temp" / "Sent", [make_email("3")])
    link = user_home / "link"
    _link(link, user_home / "old")

    for start in ("~/old", link.as_posix()):
        data = MailData(
            "~/old", exclude=f"{start}/Te*", accounts={f"{start}/In*": "emma"}
        )
        assert [(box.folder, box.account) for box in data] == [("Inbox", "emma")]


def test_a_name_that_starts_with_a_tilde_is_a_name(user_home: Path) -> None:
    write_mbox(Path("~old") / "Inbox", [make_email("1")])

    assert len(MailData("~old")) == 1
    assert MailData("~old", exclude="~old").paths == [Path.cwd() / "~old"]
