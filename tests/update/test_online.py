from __future__ import annotations

import getpass
import sys
from pathlib import Path

import pytest

from conftest import FakeKeyring
from fake_mail_server import MailServer
from helpers import make_email
from helpers import write_mbox
from maildepot import ConfigError
from maildepot import DestinationError
from maildepot import IncompleteError
from maildepot import MailData
from maildepot import MailHome
from maildepot import ServerError
from maildepot import _server
from maildepot._cli import main
from maildepot._server import passwords
from maildepot._update import online
from maildepot._update import staging

USER = "emma@example.com"
PASSWORDS = {USER: "app password"}


def _email(number: int, **options: str) -> bytes:
    return make_email(f"{number}@example.com", subject=f"Email {number}", **options)


@pytest.fixture
def home(tmp_path: Path, mail_server: MailServer) -> MailHome:
    write_mbox(tmp_path / "old" / "Inbox", [_email(1)])
    MailData(tmp_path / "old", accounts={"*": USER}).merge(tmp_path / "home")
    home = MailHome(tmp_path / "home")
    _add_login(home, mail_server)
    return home


def _add_login(home: MailHome, server: MailServer) -> bool:
    return home.add_login(
        USER, "app password", host="127.0.0.1", port=server.port, security="none"
    )


def _subjects(home: MailHome, folder: str | None = None) -> list[str]:
    return sorted(email.subject for email in home.find(folder=folder))


def test_only_new_emails_are_downloaded(
    home: MailHome, mail_server: MailServer
) -> None:
    mail_server.inbox.add(_email(1))
    mail_server.inbox.add(_email(2), flags=("\\Seen",))
    mail_server.folders["Sent"].add(_email(3))
    mail_server.folders["Spam"].add(_email(4))
    mail_server.folders["Trash"].add(_email(5))

    report = home.update()

    assert report.added == 2  # Email 1 came from the old file.
    assert _subjects(home) == ["Email 1", "Email 2", "Email 3"]
    assert _subjects(home, "Sent") == ["Email 3"]
    assert home.accounts == [USER]
    assert "Email 3" in [email.subject for email in home.find(unread=True)]
    assert "Email 2" not in [email.subject for email in home.find(unread=True)]
    assert home.verify(deep=True).is_ok

    mail_server.commands.clear()
    mail_server.inbox.add(_email(6))
    assert home.update().added == 1
    assert len(mail_server.asked("UID FETCH 3 (UID BODY.PEEK[])")) == 1


def test_nothing_is_changed_online(home: MailHome, mail_server: MailServer) -> None:
    mail_server.inbox.add(_email(2))

    home.update()

    words = {command.split()[0] for command in mail_server.commands}
    assert words == {"CAPABILITY", "LOGIN", "LIST", "EXAMINE", "UID", "LOGOUT"}
    for command in mail_server.asked("UID"):
        assert command.startswith("UID FETCH")
        assert "BODY[" not in command, "this would mark the email as read"


def test_gmail_labels_become_email_folders(
    home: MailHome, mail_server: MailServer
) -> None:
    everything = mail_server.use_gmail()
    everything.add(_email(2), labels=("\\Inbox", "Travel"))
    everything.add(_email(3), labels=("\\Sent",))
    everything.add(_email(4), labels=("Travel",))
    everything.add(_email(5))

    home.update()

    assert _subjects(home, "Inbox") == ["Email 1", "Email 2"]
    assert _subjects(home, "Sent") == ["Email 3"]
    assert _subjects(home, "Travel") == ["Email 4"]
    assert _subjects(home, "Archives") == ["Email 5"]


def test_gmail_that_hides_all_mail_is_explained(
    home: MailHome, mail_server: MailServer
) -> None:
    mail_server.use_gmail()
    del mail_server.folders["[Gmail]/All Mail"]

    with pytest.raises(IncompleteError, match="Show in IMAP"):
        home.update()


def test_a_lost_connection_is_opened_again(
    home: MailHome, mail_server: MailServer
) -> None:
    for number in range(2, 8):
        mail_server.inbox.add(_email(number))
    mail_server.drop_at = ["UID FETCH 1:6 (UID BODY", "EXAMINE", "LIST"]

    assert home.update().added == 6
    assert len(mail_server.asked("LOGIN")) == 5


def test_a_server_that_stays_away_keeps_what_was_downloaded(
    home: MailHome, mail_server: MailServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(online, "_MOST_IN_BATCH", 2)
    for number in range(2, 8):
        mail_server.inbox.add(_email(number))
    mail_server.drop_at = ["UID FETCH 3:4 (UID BODY"] * 3

    with pytest.raises(IncompleteError, match="connection was lost") as caught:
        home.update()
    assert caught.value.done.added == 2

    assert home.update().added == 4
    assert len(_subjects(home)) == 7


@pytest.mark.parametrize("place", ["merge", "settle"])
def test_a_run_that_stops_anywhere_goes_on(
    home: MailHome,
    mail_server: MailServer,
    monkeypatch: pytest.MonkeyPatch,
    place: str,
) -> None:
    for number in range(2, 5):
        mail_server.inbox.add(_email(number))

    def stop(*_arguments: object, **_options: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        if place == "merge":
            patch.setattr(staging, "merge_mailboxes", stop)
        else:
            patch.setattr(staging.Staging, "_settle", stop)
        with pytest.raises(KeyboardInterrupt):
            home.update()
    mail_server.commands.clear()
    home.update()

    assert len(_subjects(home)) == 4
    assert mail_server.asked("UID FETCH 1:3 (UID BODY") == [], "downloaded again"
    waiting = home.path / "_maildepot" / "online"
    assert [path for path in waiting.rglob("*") if path.is_file()] == []
    assert home.verify(deep=True).is_ok


def test_half_written_downloads_are_cut_off(
    home: MailHome, mail_server: MailServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    mail_server.inbox.add(_email(2))
    with monkeypatch.context() as patch:

        def stop(*_arguments: object, **_options: object) -> None:
            raise KeyboardInterrupt

        patch.setattr(staging, "merge_mailboxes", stop)
        with pytest.raises(KeyboardInterrupt):
            home.update()
    files = [
        path
        for path in (home.path / "_maildepot" / "online").rglob("*")
        if path.is_file()
    ]
    with files[0].open("ab") as handle:
        handle.write(b"From - Tue Mar 05 10:00:00 2019\nSubject: Half")

    home.update()

    assert _subjects(home) == ["Email 1", "Email 2"]


def test_a_folder_that_was_made_anew_is_read_from_its_start(
    home: MailHome, mail_server: MailServer
) -> None:
    mail_server.inbox.add(_email(2))
    home.update()
    mail_server.inbox.validity = 2
    mail_server.inbox.emails.clear()
    mail_server.inbox.next_uid = 1
    mail_server.inbox.add(_email(3))

    assert home.update().added == 1
    assert _subjects(home) == ["Email 1", "Email 2", "Email 3"]


def test_the_daily_limit_spreads_a_download(
    home: MailHome, mail_server: MailServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(online, "_MOST_IN_BATCH", 1)
    for number in range(2, 6):
        mail_server.inbox.add(_email(number))
    size = len(mail_server.inbox.emails[1].data)

    first = home.update(max_per_day=2 * size)
    assert (first.added, first.sources[-1].waiting) == (2, 2)
    again = home.update(max_per_day=2 * size)
    assert (again.added, again.sources[-1].waiting) == (0, 2)
    assert home.update().added == 2


def test_an_email_the_server_does_not_send_is_asked_for_again(
    home: MailHome, mail_server: MailServer
) -> None:
    mail_server.inbox.add(_email(2))
    mail_server.inbox.add(_email(3))
    mail_server.empty_bodies = {1}

    with pytest.raises(IncompleteError, match="1 emails cannot be read"):
        home.update()
    assert _subjects(home) == ["Email 1", "Email 3"]

    mail_server.empty_bodies = set()
    assert home.update().added == 1

    mail_server.inbox.add(_email(4))
    mail_server.empty_bodies = {3}
    with pytest.raises(IncompleteError):
        home.update()
    del mail_server.inbox.emails[3]
    assert home.update().failures == {}


def _mail_file(home: MailHome, name: str) -> Path:
    return home.path / USER / name


def _downloads(server: MailServer) -> list[str]:
    return [command for command in server.commands if "BODY.PEEK[]" in command]


def test_emails_lost_from_the_mail_home_are_downloaded_again(
    home: MailHome, mail_server: MailServer
) -> None:
    for number in range(1, 5):
        mail_server.inbox.add(_email(number))
    mail_server.folders["Sent"].add(_email(5))
    home.update()
    del mail_server.inbox.emails[4]
    _mail_file(home, "Inbox").unlink()
    with pytest.raises(DestinationError):
        home.update()
    mail_server.commands.clear()

    report = home.update(accept_changes=True)

    # Email 1 comes from the old file, and Email 4 is not online any more.
    assert (report.sources[0].added, report.sources[1].added) == (1, 2)
    assert _subjects(home) == ["Email 1", "Email 2", "Email 3", "Email 5"]
    assert home.verify().is_ok
    assert home.free_space().kept == []
    assert len(_downloads(mail_server)) == 1
    assert home.update().added == 0
    assert len(_downloads(mail_server)) == 1


def test_emails_lost_in_an_earlier_run_are_found_too(
    home: MailHome, mail_server: MailServer
) -> None:
    for number in range(1, 4):
        mail_server.inbox.add(_email(number))
    home.update()
    path = _mail_file(home, "Inbox")
    data = path.read_bytes()
    path.write_bytes(data[: data.index(b"\nFrom ") + 1])
    home.update(online=False, accept_changes=True)
    assert _subjects(home) == ["Email 1"]

    assert home.update(dry_run=True).added == 2
    size = len(mail_server.inbox.emails[2].data)
    assert home.update(max_per_day=8 * size).added == 2
    assert _subjects(home) == ["Email 1", "Email 2", "Email 3"]


def test_a_dry_run_downloads_nothing(home: MailHome, mail_server: MailServer) -> None:
    mail_server.inbox.add(_email(2))

    assert home.update(dry_run=True).added == 1
    assert mail_server.asked("UID FETCH 1 (UID BODY") == []


def test_only_local_places(home: MailHome, mail_server: MailServer) -> None:
    mail_server.commands.clear()

    assert len(home.update(online=False).sources) == 1
    assert mail_server.commands == []


def test_large_downloads_are_merged_in_parts(
    home: MailHome, mail_server: MailServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(online, "_MOST_IN_BATCH", 1)
    monkeypatch.setattr(online, "_MERGE_AT", 1)
    for number in range(2, 5):
        mail_server.inbox.add(_email(number))

    assert home.update().added == 3
    assert len(_subjects(home)) == 4


def test_the_password_is_saved_and_forgotten(
    home: MailHome, mail_server: MailServer, keyring_store: FakeKeyring
) -> None:
    assert keyring_store.saved == {f"{USER} at 127.0.0.1": "app password"}
    assert home.sources[-1] == USER

    assert home.remove_source(USER)
    assert keyring_store.saved == {}
    assert USER not in home.sources


@pytest.mark.parametrize("state", ["none", "locked"])
def test_without_a_store_the_password_is_asked_for(
    home: MailHome,
    mail_server: MailServer,
    keyring_store: FakeKeyring,
    state: str,
) -> None:
    keyring_store.saved.clear()
    keyring_store.priority = 0 if state == "none" else 5
    keyring_store.is_locked = state == "locked"

    assert not _add_login(home, mail_server)
    with pytest.raises(IncompleteError, match="no password is saved"):
        home.update()
    assert home.update(passwords=PASSWORDS).added == 0


def test_a_wrong_password_adds_nothing(tmp_path: Path, mail_server: MailServer) -> None:
    write_mbox(tmp_path / "old" / "Inbox", [_email(1)])
    MailData(tmp_path / "old").merge(tmp_path / "home")
    home = MailHome(tmp_path / "home")
    mail_server.password = "another"

    with pytest.raises(ServerError, match=r"login to .* failed"):
        _add_login(home, mail_server)
    assert home.sources == [(tmp_path / "old").as_posix()]


def test_adding_an_account_again_replaces_its_password(
    home: MailHome, mail_server: MailServer, keyring_store: FakeKeyring
) -> None:
    mail_server.password = "new password"
    with pytest.raises(IncompleteError, match="login to"):
        home.update()

    with pytest.raises(ServerError, match="with its password"):
        home.add_login(USER, host="127.0.0.1", port=mail_server.port, security="none")
    home.add_login(
        USER, "new password", host="127.0.0.1", port=mail_server.port, security="none"
    )

    assert list(keyring_store.saved.values()) == ["new password"]
    assert home.update().added == 0


def test_the_password_can_come_from_the_environment(
    home: MailHome,
    mail_server: MailServer,
    keyring_store: FakeKeyring,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keyring_store.saved.clear()
    monkeypatch.setenv("EMMA", "app password")
    saved = home.add_login(
        USER,
        host="127.0.0.1",
        port=mail_server.port,
        security="none",
        password_env="EMMA",
    )

    assert not saved
    assert home.update().added == 0
    monkeypatch.delenv("EMMA")
    with pytest.raises(IncompleteError, match="EMMA is not set"):
        home.update()


@pytest.mark.parametrize(
    ("user", "reason"),
    [
        ("emma@outlook.com", "Microsoft"),
        ("emma@example.com", "--imap HOST"),
    ],
)
def test_servers_that_cannot_be_guessed(home: MailHome, user: str, reason: str) -> None:
    with pytest.raises(ConfigError, match=reason):
        home.add_login(user, "secret")


def test_known_servers() -> None:
    from maildepot._server.providers import Server
    from maildepot._server.providers import daily_limit
    from maildepot._server.providers import server_for

    hosts = {
        "emma@gmail.com": "imap.gmail.com",
        "Emma@iCloud.com": "imap.mail.me.com",
        "emma@outlook.com": "outlook.office365.com",
        "emma@hotmail.co.uk": "outlook.office365.com",
        "emma@yahoo.com": "imap.mail.yahoo.com",
        "emma@yahoo.fr": "imap.mail.yahoo.com",
        "emma@yahoo.co.uk": "imap.mail.yahoo.com",
        "emma@yandex.com.tr": "imap.yandex.com",
        "emma@ya.ru": "imap.yandex.com",
    }
    for user, host in hosts.items():
        assert server_for(user) == Server(host), user
    assert server_for("emma@proton.me") == Server("127.0.0.1", 1143, "starttls")
    assert server_for("emma@proton.me", port=1144).port == 1144
    assert server_for("emma@proton.me", security="ssl").port is None
    assert server_for("emma", "imap.example.com") == Server("imap.example.com")
    for user in (
        "emma@example.com",
        "emma@yahoo.co.jp",
        "gmail.com",
        "emma@mygmail.com",
    ):
        with pytest.raises(ConfigError, match="is not known; name it"):
            server_for(user)
    assert daily_limit("imap.gmail.com") == 2_000_000_000
    assert daily_limit("imap.mail.me.com") is None
    assert _server.__doc__


def test_the_command_asks_once_and_downloads(
    tmp_path: Path,
    mail_server: MailServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_mbox(tmp_path / "old" / "Inbox", [_email(1)])
    MailData(tmp_path / "old").merge(tmp_path / "home")
    mail_server.inbox.add(_email(2))
    questions: list[str] = []

    def answer(question: str) -> str:
        questions.append(question)
        return "app password"

    monkeypatch.setattr(getpass, "getpass", answer)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    port = str(mail_server.port)
    command = ["update", str(tmp_path / "home")]
    login = ["--add-login", USER, "--imap", "127.0.0.1", "--port", port]

    assert main([*command, *login, "--security", "none"]) == 0
    captured = capsys.readouterr()
    assert f"{USER}" in captured.out
    assert "password store of this computer" in captured.err
    assert main(command) == 0
    assert len(questions) == 1

    assert main([*command, "--show-sources"]) == 0
    assert f"{USER} at 127.0.0.1" in capsys.readouterr().out
    assert main([*command, "--remove-login", USER]) == 0
    assert main([*command, "--remove-login", USER]) == 2


@pytest.mark.parametrize(
    "advice", ["no password store", 'pip install "maildepot[online]"']
)
def test_the_command_says_how_to_save_the_password(
    home: MailHome,
    mail_server: MailServer,
    keyring_store: FakeKeyring,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    advice: str,
) -> None:
    keyring_store.priority = 0
    if "pip" in advice:
        monkeypatch.setattr(passwords, "_keyring", lambda: None)
    monkeypatch.setattr(getpass, "getpass", lambda _question: "app password")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    login = ["--add-login", USER, "--imap", "127.0.0.1", "--security", "none"]

    status = main(["update", str(home.path), *login, "--port", str(mail_server.port)])

    assert status == 0
    assert advice in capsys.readouterr().err
