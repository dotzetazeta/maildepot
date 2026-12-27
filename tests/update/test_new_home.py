"""A mail home can begin with an online account, without any old mail."""

from __future__ import annotations

from pathlib import Path

import pytest

from fake_mail_server import MailServer
from helpers import make_email
from helpers import write_mbox
from maildepot import ConfigError
from maildepot import DestinationError
from maildepot import MailData
from maildepot import MailHome
from maildepot import MailLite
from maildepot import ServerError
from maildepot._cli import main
from maildepot._update.logins import new_login
from maildepot._update.online_state import OnlineState

USER = "emma@example.com"


def _email(number: int) -> bytes:
    return make_email(f"{number}@example.com", subject=f"Email {number}")


def _add_login(home: MailHome, server: MailServer) -> None:
    home.add_login(
        USER, "app password", host="127.0.0.1", port=server.port, security="none"
    )


def _subjects(home: MailHome, folder: str | None = None) -> list[str]:
    return sorted(email.subject for email in home.find(folder=folder))


def test_an_online_account_makes_a_mail_home(
    tmp_path: Path, mail_server: MailServer
) -> None:
    mail_server.inbox.add(_email(1))
    home = MailHome(tmp_path / "new" / "online")
    assert not home.path.exists()

    _add_login(home, mail_server)
    assert home.sources == [USER]
    assert home.update(dry_run=True).added == 1
    assert _subjects(home) == []
    assert home.update().added == 1

    assert _subjects(home, "Inbox") == ["Email 1"]
    assert home.verify(deep=True).is_ok
    plan = home.free_space(after="2000")
    assert [email.subject for email in plan.emails] == ["Email 1"]
    assert home.update().added == 0


def test_an_index_may_be_in_the_directory_first(
    tmp_path: Path, mail_server: MailServer
) -> None:
    mail_server.inbox.add(_email(1))
    (tmp_path / "home").mkdir()
    home = MailHome(tmp_path / "home")
    index = MailLite(tmp_path / "home" / "_maildepot" / "mail-index.sqlite")
    index.update(home)

    _add_login(home, mail_server)
    home.update()
    index.update(home)

    assert [email.subject for email in index.find()] == ["Email 1"]


def test_an_account_that_was_added_without_a_mail_home_works(
    tmp_path: Path, mail_server: MailServer
) -> None:
    """Before, the account was noted, and then every update failed."""
    mail_server.inbox.add(_email(1))
    login = new_login(USER, host="127.0.0.1", port=mail_server.port, security="none")
    (tmp_path / "home" / "_maildepot").mkdir(parents=True)
    with OnlineState(tmp_path / "home") as state:
        state.add_login(login)

    home = MailHome(tmp_path / "home")

    assert home.update(passwords={USER: "app password"}).added == 1


def test_a_source_makes_a_mail_home(tmp_path: Path) -> None:
    write_mbox(tmp_path / "old" / "Inbox", [_email(1)])
    home = MailHome(tmp_path / "home")

    home.add_source(tmp_path / "old")

    assert home.update().added == 1


def test_a_refused_login_makes_nothing(tmp_path: Path, mail_server: MailServer) -> None:
    home = MailHome(tmp_path / "home")

    with pytest.raises(ServerError, match="failed"):
        home.add_login(
            USER, "wrong", host="127.0.0.1", port=mail_server.port, security="none"
        )

    assert not home.path.exists()


def test_a_directory_with_other_files_is_no_place(
    tmp_path: Path, mail_server: MailServer
) -> None:
    (tmp_path / "photos").mkdir()
    (tmp_path / "photos" / "beach.jpg").write_bytes(b"jpg")

    with pytest.raises(DestinationError, match="not empty"):
        _add_login(MailHome(tmp_path / "photos"), mail_server)

    assert mail_server.commands == [], "asked before the login"
    assert [path.name for path in (tmp_path / "photos").iterdir()] == ["beach.jpg"]


def test_a_mail_home_in_another_one_is_refused(tmp_path: Path) -> None:
    write_mbox(tmp_path / "old" / "Inbox", [_email(1)])
    MailData(tmp_path / "old").merge(tmp_path / "home")

    with pytest.raises(DestinationError, match="in another mail home"):
        MailHome(tmp_path / "home" / "online").add_source(tmp_path / "old")


def test_old_and_online_mail_homes_become_one(
    tmp_path: Path, mail_server: MailServer
) -> None:
    everything = mail_server.use_gmail()
    everything.add(_email(1), labels=("\\Inbox",))
    everything.add(_email(2), labels=("Travel",))
    everything.add(_email(3), labels=("\\Sent",))
    online = MailHome(tmp_path / "online")
    _add_login(online, mail_server)
    online.update()
    write_mbox(tmp_path / "old" / "Inbox", [_email(1), _email(4)])
    MailData(tmp_path / "old", accounts={"*": USER}).merge(tmp_path / "archive")

    MailData(tmp_path / "archive", tmp_path / "online").merge(tmp_path / "all")
    whole = MailHome(tmp_path / "all")

    assert whole.accounts == [USER]
    assert _subjects(whole, "Inbox") == ["Email 1", "Email 4"]
    assert _subjects(whole, "Travel") == ["Email 2"]
    assert _subjects(whole, "Sent") == ["Email 3"]
    assert whole.verify(deep=True).is_ok

    everything.add(_email(5), labels=("Travel",))
    online.update()
    assert whole.update().added == 1
    assert _subjects(whole, "Travel") == ["Email 2", "Email 5"]


def test_the_command_makes_a_mail_home(
    tmp_path: Path,
    mail_server: MailServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mail_server.inbox.add(_email(1))
    monkeypatch.setenv("EMMA", "app password")
    home = str(tmp_path / "online")
    login = ["--add-login", USER, "--imap", "127.0.0.1", "--password-env", "EMMA"]
    server = ["--port", str(mail_server.port), "--security", "none"]

    assert main(["update", home]) == 1
    assert "no mail home at" in capsys.readouterr().err
    assert main(["update", home, *login, *server]) == 0
    assert main(["update", home]) == 0

    assert _subjects(MailHome(home)) == ["Email 1"]


def test_upload_knows_the_server_from_the_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from maildepot import MicrosoftLogin
    from maildepot import _mail_home
    from maildepot._server.imap import ImapSettings

    asked: list[str] = []

    def note(_path: Path, settings: ImapSettings, **_options: object) -> None:
        asked.append(settings.host)

    monkeypatch.setattr(_mail_home, "upload_tree", note)
    home = MailHome(tmp_path)

    home.upload(user="emma@gmail.com", password="secret")
    home.upload(None, "emma@yahoo.com", "secret")
    home.upload(user="emma@company.example", token=MicrosoftLogin("id"))
    home.upload("imap.example.com", "emma", "secret")

    assert asked == [
        "imap.gmail.com",
        "imap.mail.yahoo.com",
        "outlook.office365.com",
        "imap.example.com",
    ]
    with pytest.raises(ConfigError, match="name the login"):
        home.upload("emma@gmail.com", "secret")
    with pytest.raises(ConfigError, match="is not known"):
        home.upload(user="emma@company.example", password="secret")


def test_microsoft_cannot_be_downloaded_yet(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="accept no passwords"):
        MailHome(tmp_path / "home").add_login("emma@outlook.com", "secret")
