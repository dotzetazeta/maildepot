from __future__ import annotations

import sys
import types
from collections.abc import Iterator

import pytest

from conftest import FakeKeyring
from fake_mail_server import MailServer
from maildepot import ServerError
from maildepot._server import passwords
from maildepot._server.imap import ImapSession
from maildepot._server.imap import ImapSettings
from maildepot._server.reading import ServerReader
from maildepot._server.responses import parse_fetch

_KEYRING = passwords._keyring


@pytest.fixture
def reader(mail_server: MailServer) -> Iterator[ServerReader]:
    settings = ImapSettings(
        "127.0.0.1",
        "emma",
        "app password",
        port=mail_server.port,
        security="none",
    )
    with ImapSession(settings) as session:
        yield ServerReader(session)


def test_answers_in_every_form() -> None:
    lines: list[object] = [
        b'1 (UID 5 FLAGS (\\Seen $Work) INTERNALDATE " 5-Mar-2019 10:00:00 +0000")',
        (b"2 (UID 6 BODY[] {12}", b"Subject: a)\n"),
        b" FLAGS ())",
        (b'3 (X-GM-LABELS ("\\\\Inbox" {6}', b"Travel"),
        b' "a \\"quoted\\" one" NIL) UID 7)',
        b"* something else",
        None,
        b")",
    ]

    found = list(parse_fetch(lines))

    assert [items["UID"] for items in found] == [b"5", b"6", b"7"]
    assert found[0]["FLAGS"] == [b"\\Seen", b"$Work"]
    assert found[1]["BODY[]"] == b"Subject: a)\n"
    assert found[2]["X-GM-LABELS"] == [
        b"\\Inbox",
        b"Travel",
        b'a "quoted" one',
        None,
    ]


def test_an_empty_folder_is_not_asked(
    reader: ServerReader, mail_server: MailServer
) -> None:
    for folder in reader.folders():
        reader.open(folder)
        assert reader.uids() == []

    assert mail_server.asked("UID") == []


def test_only_real_folders_are_listed(
    reader: ServerReader, mail_server: MailServer
) -> None:
    assert [folder.name for folder in reader.folders()] == ["INBOX", "Sent"]
    assert reader.trash.name == "Trash"


def test_folder_names_in_two_lines(
    reader: ServerReader, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Servers send a name that has quotes or backslashes on a line of its own."""
    lines = [
        (b'(\\HasNoChildren) "/" {10}', b'My "files"'),
        b"",
        b'() "/" "Trips/G&APY-lc&APw-k"',
    ]
    monkeypatch.setattr(reader.session.client, "list", lambda: ("OK", lines))

    names = [folder.name for folder in reader.folders()]

    assert names == ['My "files"', "Trips/Gölcük"]


@pytest.mark.parametrize("command", ["LIST", "EXAMINE", "FETCH"])
def test_a_server_that_refuses(
    reader: ServerReader, mail_server: MailServer, command: str
) -> None:
    mail_server.inbox.add(b"Subject: a\n\nText\n")
    mail_server.refuse = {command}

    with pytest.raises(ServerError):
        for folder in reader.folders():
            reader.open(folder)
            reader.uids()


def test_without_a_trash_nothing_moves(
    reader: ServerReader, mail_server: MailServer
) -> None:
    del mail_server.folders["Trash"]

    with pytest.raises(ServerError, match="names no trash"):
        reader.move_to_trash([1])


def test_a_folder_made_anew_during_a_lost_connection(
    reader: ServerReader, mail_server: MailServer
) -> None:
    mail_server.inbox.add(b"Subject: a\n\nText\n")
    reader.open(reader.folders()[0])
    mail_server.inbox.validity = 2
    mail_server.drop_at = ["UID FETCH"]

    with pytest.raises(ServerError, match="was made anew"):
        reader.uids()


def test_keyring_is_optional(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "keyring", None)
    monkeypatch.setattr(passwords, "_keyring", _KEYRING)

    assert not passwords.has_store()
    assert passwords.saved_password("host", "emma") is None
    assert not passwords.store_password("host", "emma", "secret")
    passwords.forget_password("host", "emma")


def test_keyring_is_used_when_it_is_there(monkeypatch: pytest.MonkeyPatch) -> None:
    store = FakeKeyring()
    module = types.ModuleType("keyring")
    vars(module).update(
        get_keyring=store.get_keyring,
        get_password=store.get_password,
        set_password=store.set_password,
        errors=store.errors,
    )
    monkeypatch.setitem(sys.modules, "keyring", module)
    monkeypatch.setitem(sys.modules, "keyring.errors", types.ModuleType("errors"))
    monkeypatch.setattr(passwords, "_keyring", _KEYRING)

    assert passwords.store_password("host", "emma", "secret")
    assert passwords.saved_password("host", "emma") == "secret"


def test_a_locked_store_is_no_error(keyring_store: FakeKeyring) -> None:
    keyring_store.is_locked = True

    assert not passwords.store_password("host", "emma", "secret")
    passwords.forget_password("host", "emma")
