from __future__ import annotations

import base64
import re
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot import ImapSettings
from maildepot import UploadError
from maildepot import encode_imap_folder
from maildepot import tree_accounts
from maildepot import upload_tree

_APPEND = re.compile(
    rb'^APPEND "(?P<folder>[^"]*)"(?: \((?P<flags>[^)]*)\))? "[^"]*" \{(?P<size>\d+)\}$'
)


class FakeImap:
    """What the fake server holds: its folders and the messages added."""

    def __init__(self) -> None:
        self.folders = {"INBOX": "", "Sent Items": "\\Sent", "Trash": "\\Trash"}
        self.messages: list[tuple[str, str, bytes]] = []
        self.refuse_size: int | None = None
        self.drop_after: int | None = None
        self.tokens: list[str] = []


class _Handler(socketserver.StreamRequestHandler):
    server: _Server

    def handle(self) -> None:
        self.send("* OK fake server ready")
        while True:
            line = self.rfile.readline()
            if not line:
                return
            tag, _, rest = line.rstrip(b"\r\n").partition(b" ")
            command, _, arguments = rest.partition(b" ")
            if not self.answer(tag, command.upper(), arguments):
                return

    def send(self, text: str) -> None:
        self.wfile.write(text.encode() + b"\r\n")

    def answer(self, tag: bytes, command: bytes, arguments: bytes) -> bool:
        state = self.server.state
        name = tag.decode()
        if command == b"CAPABILITY":
            self.send("* CAPABILITY IMAP4rev1")
        elif command == b"LOGIN":
            if not arguments.rstrip(b'"').endswith(b"secret"):
                self.send(f"{name} NO wrong password")
                return True
        elif command == b"AUTHENTICATE":
            self.send("+ ")
            payload = base64.b64decode(self.rfile.readline().strip()).decode()
            token = payload.split("auth=Bearer ")[1].split("\x01")[0]
            state.tokens.append(token)
            if not token.startswith("good"):
                self.send(f"{name} NO AUTHENTICATE failed")
                return True
        elif command == b"LIST":
            for folder, flags in state.folders.items():
                self.send(f'* LIST ({flags}) "/" "{folder}"')
        elif command in (b"CREATE", b"SUBSCRIBE"):
            folder = arguments.decode().strip('"')
            state.folders.setdefault(folder, "")
        elif command == b"APPEND":
            if state.drop_after is not None and len(state.messages) >= state.drop_after:
                state.drop_after = None
                self.send("* BYE token expired")
                return False
            self.append(name, arguments)
            return True
        elif command == b"LOGOUT":
            self.send("* BYE")
            self.send(f"{name} OK bye")
            return False
        self.send(f"{name} OK done")
        return True

    def append(self, name: str, arguments: bytes) -> None:
        state = self.server.state
        match = _APPEND.match(b"APPEND " + arguments)
        assert match is not None, arguments
        size = int(match.group("size"))
        self.send("+ go on")
        data = self.rfile.read(size)
        self.rfile.readline()
        if state.refuse_size is not None and size > state.refuse_size:
            self.send(f"{name} NO too large")
            return
        flags = (match.group("flags") or b"").decode()
        state.messages.append((match.group("folder").decode(), flags, data))
        self.send(f"{name} OK appended")


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    state: FakeImap


@pytest.fixture
def imap() -> Iterator[tuple[FakeImap, int]]:
    server = _Server(("127.0.0.1", 0), _Handler)
    server.state = FakeImap()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.state, server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _tree(tmp_path: Path) -> Path:
    tree = tmp_path / "tree"
    write_mbox(tree / "ali@acme.com" / "Inbox", [make_email("1"), make_email("2")])
    write_mbox(
        tree / "ali@acme.com" / "Sent",
        [make_email("3", extra="X-Mozilla-Status: 0001")],
    )
    write_mbox(tree / "ali@acme.com" / "Projeler.sbd" / "Çağrı", [make_email("4")])
    return tree


def _settings(port: int, password: str = "secret") -> ImapSettings:
    return ImapSettings(
        host="127.0.0.1", user="ali", password=password, port=port, security="none"
    )


def test_upload_maps_folders_and_flags(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    state, port = imap

    report = upload_tree(_tree(tmp_path), _settings(port))

    assert report.uploaded == 4
    assert report.failed == 0
    assert report.folders == {
        "Inbox": "INBOX",
        "Sent": "Sent Items",
        "Projeler/Çağrı": "Projeler/Çağrı",
    }
    folders = sorted(folder for folder, _flags, _data in state.messages)
    assert folders == ["INBOX", "INBOX", "Projeler/&AMc-a&AR8-r&ATE-", "Sent Items"]
    sent = [flags for folder, flags, _data in state.messages if folder == "Sent Items"]
    assert sent == ["\\Seen"]
    assert b"\r\n" in state.messages[0][2]
    assert "Projeler/&AMc-a&AR8-r&ATE-" in state.folders


def test_upload_sends_each_message_once(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    state, port = imap
    tree = _tree(tmp_path)
    upload_tree(tree, _settings(port))

    again = upload_tree(tree, _settings(port))

    assert (again.uploaded, again.already) == (0, 4)
    assert len(state.messages) == 4


def test_upload_dry_run_sends_nothing(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    state, port = imap

    report = upload_tree(_tree(tmp_path), _settings(port), dry_run=True)

    assert report.uploaded == 4
    assert state.messages == []
    assert "Projeler" not in state.folders


def test_upload_counts_refused_messages_and_goes_on(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    state, port = imap
    tree = _tree(tmp_path)
    write_mbox(
        tree / "ali@acme.com" / "Big",
        [make_email("5", body="x" * 5000), make_email("6")],
    )
    state.refuse_size = 2000

    report = upload_tree(tree, _settings(port), folders=["Big"])

    assert (report.uploaded, report.failed) == (1, 1)
    assert report.failures[0][0] == "Big"


def test_upload_reports_a_failed_login(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    _state, port = imap
    with pytest.raises(UploadError, match="login"):
        upload_tree(_tree(tmp_path), _settings(port, password="wrong"))


def test_tree_accounts_and_folder_names(tmp_path: Path) -> None:
    tree = _tree(tmp_path)
    write_mbox(tree / "veli@acme.com" / "Inbox", [make_email("9")])

    assert tree_accounts(tree) == ["ali@acme.com", "veli@acme.com"]
    assert encode_imap_folder("Çağrı & Co") == "&AMc-a&AR8-r&ATE- &- Co"


def test_upload_with_a_token_provider_reconnects_with_a_new_token(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    state, port = imap
    state.drop_after = 2
    issued: list[str] = []

    def provider() -> str:
        issued.append(f"good-{len(issued) + 1}")
        return issued[-1]

    settings = ImapSettings(
        host="127.0.0.1",
        user="ali",
        oauth2_token_provider=provider,
        port=port,
        security="none",
    )
    report = upload_tree(_tree(tmp_path), settings)

    assert report.uploaded == 4 and report.failed == 0
    assert len(state.messages) == 4
    assert state.tokens == ["good-1", "good-2"]
