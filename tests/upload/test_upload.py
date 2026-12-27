from __future__ import annotations

import base64
import getpass
import re
import socket
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot import MailHome
from maildepot._cli import main
from maildepot._exceptions import ConfigError
from maildepot._exceptions import UploadError
from maildepot._scan.tree import tree_accounts
from maildepot._server.imap import ImapSettings
from maildepot._server.imap import decode_imap_folder
from maildepot._server.imap import encode_imap_folder
from maildepot._server.microsoft import MicrosoftLogin
from maildepot._upload.upload import upload_tree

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
        self.refuse: set[bytes] = set()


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
        if command in state.refuse:
            self.send(f"{name} NO {command.decode()} refused")
            return True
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
            self.send("* LIST (\\Noselect) NIL Shared")
            self.send("* LIST not-a-folder-line")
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


def _upload_args(tree: Path, port: int, *extra: str) -> list[str]:
    return [
        "upload",
        str(tree),
        "--imap",
        "127.0.0.1",
        "--user",
        "ali",
        "--port",
        str(port),
        "--security",
        "none",
        "--no-progress",
        *extra,
    ]


def test_cli_upload_with_a_password_from_the_environment(
    tmp_path: Path,
    imap: tuple[FakeImap, int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state, port = imap
    tree = _tree(tmp_path)
    monkeypatch.setenv("MAIL_PASSWORD", "secret")

    code = main(_upload_args(tree, port, "--password-env", "MAIL_PASSWORD"))

    captured = capsys.readouterr()
    assert code == 0
    assert "[folder] Inbox -> INBOX" in captured.out
    assert "ali@acme.com: 4 emails uploaded" in captured.err
    assert len(state.messages) == 4


def test_cli_upload_asks_for_the_password_and_reports_refusals(
    tmp_path: Path,
    imap: tuple[FakeImap, int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state, port = imap
    state.refuse_size = 10
    tree = _tree(tmp_path)
    monkeypatch.setattr(getpass, "getpass", lambda _prompt: "secret")

    code = main(_upload_args(tree, port, "--account", "ali@acme.com"))

    assert code == 1
    assert "[FAIL]" in capsys.readouterr().err


def test_cli_upload_with_a_token_from_the_environment(
    tmp_path: Path, imap: tuple[FakeImap, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    state, port = imap
    tree = _tree(tmp_path)
    monkeypatch.setenv("MAIL_TOKEN", "good-token")

    code = main(_upload_args(tree, port, "--oauth2-token-env", "MAIL_TOKEN"))

    assert code == 0
    assert state.tokens == ["good-token"]


def test_cli_upload_explains_what_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tree = _tree(tmp_path)
    write_mbox(tree / "bob@acme.com" / "Inbox", [make_email("5")])
    monkeypatch.delenv("NO_SUCH_VARIABLE", raising=False)
    (tmp_path / "empty").mkdir()

    assert main(["upload", "--no-progress"]) == 2
    assert main(["upload", str(tree), "--no-progress"]) == 2
    assert main(_upload_args(tree, 1)) == 2
    several = capsys.readouterr().err
    assert main(_upload_args(tmp_path / "empty", 1)) == 2
    nothing = capsys.readouterr().err
    unset = _upload_args(
        tree, 1, "--account", "bob@acme.com", "--password-env", "NO_SUCH_VARIABLE"
    )
    assert main(unset) == 2

    assert "--account: ali@acme.com, bob@acme.com" in several
    assert "no mail found" in nothing
    assert "$env:NO_SUCH_VARIABLE" in capsys.readouterr().err


def test_cli_upload_signs_in_to_microsoft(
    tmp_path: Path,
    imap: tuple[FakeImap, int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state, port = imap
    tree = _tree(tmp_path)

    def fake_token(login: MicrosoftLogin) -> str:
        assert login.show is not None
        login.show("Open the page and enter the code ABC")
        return "good-microsoft"

    monkeypatch.setattr(MicrosoftLogin, "token", fake_token)
    extra = ("--oauth2", "microsoft", "--oauth2-client-id", "app-id")

    assert main(_upload_args(tree, port, *extra, "--dry-run")) == 0

    assert state.tokens == ["good-microsoft"]
    assert "enter the code ABC" in capsys.readouterr().err
    assert state.messages == []


def test_upload_places_folders_under_a_prefix(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    state, port = imap
    tree = _tree(tmp_path)
    write_mbox(tree / "ali@acme.com" / "Inbox-002", [make_email("9")])
    write_mbox(tree / "ali@acme.com" / "Drafts", [make_email("10", date="never")])
    write_mbox(tree / "ali@acme.com" / "_maildepot", [make_email("11")])
    settings = ImapSettings(
        host="127.0.0.1",
        user="ali",
        password="secret",
        port=port,
        security="none",
        folder_prefix="Old/Mail",
    )

    report = upload_tree(tree, settings, account="ALI@acme.com")

    assert report.folders["Inbox"] == "INBOX"
    assert report.folders["Drafts"] == "Old-Mail/Drafts"
    # A folder of the mailbox may start with an underscore.
    assert report.folders["_maildepot"] == "Old-Mail/_maildepot"
    assert report.uploaded == 7
    assert ("INBOX", "", make_email("9")) not in state.messages


def test_upload_chooses_among_accounts(tmp_path: Path) -> None:
    tree = _tree(tmp_path)
    write_mbox(tree / "bob@acme.com" / "Inbox", [make_email("5")])
    settings = _settings(1)

    with pytest.raises(UploadError, match="several accounts"):
        upload_tree(tree, settings)
    with pytest.raises(UploadError, match="no account 'eve'"):
        upload_tree(tree, settings, account="eve")


def test_upload_reports_server_refusals(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    state, port = imap
    tree = _tree(tmp_path)
    state.refuse = {b"LIST"}
    with pytest.raises(UploadError, match="cannot list the folders"):
        upload_tree(tree, _settings(port))
    state.refuse = {b"CREATE"}
    with pytest.raises(UploadError, match="cannot create folder 'Projeler'"):
        upload_tree(tree, _settings(port))


def test_upload_needs_a_way_in(tmp_path: Path, imap: tuple[FakeImap, int]) -> None:
    _state, port = imap
    tree = _tree(tmp_path)
    unknown: Any = "tls"
    nothing = ImapSettings(host="127.0.0.1", user="ali", port=port, security="none")
    starttls = ImapSettings(
        host="127.0.0.1", user="ali", password="x", port=port, security="starttls"
    )

    with pytest.raises(UploadError, match="give a password"):
        upload_tree(tree, nothing)
    with pytest.raises(ConfigError, match="unknown security 'tls'"):
        ImapSettings(host="127.0.0.1", user="ali", security=unknown)
    with pytest.raises(UploadError, match="cannot connect"):
        upload_tree(tree, starttls)


def test_upload_reports_a_server_it_cannot_reach(tmp_path: Path) -> None:
    unused = socket.socket()
    unused.bind(("127.0.0.1", 0))
    port = unused.getsockname()[1]
    unused.close()
    settings = ImapSettings(host="127.0.0.1", user="ali", password="x", port=port)

    with pytest.raises(UploadError, match=r"cannot connect to 127\.0\.0\.1"):
        upload_tree(_tree(tmp_path), settings)


def test_imap_folder_names_round_trip() -> None:
    assert decode_imap_folder("Tom &- Jerry") == "Tom & Jerry"
    assert decode_imap_folder("broken &AMc") == "broken &AMc"
    assert decode_imap_folder(encode_imap_folder("Çağrı & co")) == "Çağrı & co"


def test_tree_uploads_by_plain_arguments(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    state, port = imap
    tree = MailHome(_tree(tmp_path))
    account = tree.accounts[0]

    planned = tree.upload(
        "127.0.0.1",
        "ali",
        token=lambda: "good",
        account=account,
        port=port,
        dry_run=True,
        security="none",
    )
    report = tree.upload(
        "127.0.0.1",
        "ali",
        "secret",
        account=account,
        folders="Inbox",
        folder_prefix="Old",
        port=port,
        security="none",
    )

    assert planned.uploaded > report.uploaded == 2
    assert {folder for folder, _flags, _data in state.messages} == {"INBOX"}
    with pytest.raises(ConfigError, match="a password or a token"):
        tree.upload("127.0.0.1", "ali", "secret", token="good")


def test_tree_uploads_with_a_microsoft_login(
    tmp_path: Path, imap: tuple[FakeImap, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    state, port = imap
    monkeypatch.setattr(MicrosoftLogin, "token", lambda _login: "good-microsoft")
    tree = MailHome(_tree(tmp_path))

    tree.upload(
        "127.0.0.1", "ali", token=MicrosoftLogin("app-id"), port=port, security="none"
    )

    assert state.tokens == ["good-microsoft"]
    assert len(state.messages) == 4


def test_upload_refuses_a_folder_the_account_does_not_have(tmp_path: Path) -> None:
    with pytest.raises(UploadError, match=r"no folder 'Inbx'.*it has: Inbox"):
        upload_tree(_tree(tmp_path), _settings(1), folders="Inbx")


def test_upload_goes_on_after_a_mailbox_that_cannot_be_read(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    tree = _tree(tmp_path)
    (tree / "ali@acme.com" / "Broken.mbox").write_bytes(b"no mail in here\n")

    report = upload_tree(tree, _settings(imap[1]))

    assert (report.uploaded, report.failed) == (4, 1)
    assert "not an mbox file" in report.failures[0][1]


def test_a_message_with_a_damaged_date_is_uploaded(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    tree = tmp_path / "tree"
    data = b"Message-ID: <d@x>\nDate: long ago\nSubject: d\n\nbody\n"
    write_mbox(tree / "ali@acme.com" / "Inbox", [data])

    assert upload_tree(tree, _settings(imap[1])).uploaded == 1


def _two_accounts(tmp_path: Path) -> Path:
    tree = _tree(tmp_path)
    write_mbox(tree / "bob@acme.com" / "Inbox", [make_email("1"), make_email("7")])
    return tree


def _logins_args(tree: Path, port: int, logins: Path, *extra: str) -> list[str]:
    arguments = _upload_args(tree, port, "--logins", str(logins), *extra)
    place = arguments.index("--user")
    del arguments[place : place + 2]
    return arguments


def test_cli_upload_sends_several_accounts_to_one_login(
    tmp_path: Path,
    imap: tuple[FakeImap, int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state, port = imap
    tree = _two_accounts(tmp_path)
    asked: list[str] = []

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return "secret"

    monkeypatch.setattr(getpass, "getpass", ask)
    accounts = ("--account", "ALI@acme.com", "--account", "bob@acme.com")

    assert main(_upload_args(tree, port, *accounts, "--account", "bob@acme.com")) == 0

    errors = capsys.readouterr().err
    assert "ali@acme.com: 4 emails uploaded" in errors
    # Email 1 is in the inbox of both accounts and goes to the same folder.
    assert "bob@acme.com: 1 emails uploaded" in errors
    assert len(state.messages) == 5
    assert asked == ["Password for ali at 127.0.0.1: "]


@pytest.mark.parametrize("separator", [",", ";"])
def test_cli_upload_sends_each_account_to_its_login(
    tmp_path: Path,
    imap: tuple[FakeImap, int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    separator: str,
) -> None:
    state, port = imap
    tree = _two_accounts(tmp_path)
    logins = tmp_path / "logins.csv"
    lines = [
        "account,user,password-env",
        "ali@acme.com,ali,ALI_PASSWORD",
        "bob@acme.com,bob,",
    ]
    text = "\r\n".join(lines).replace(",", separator)
    logins.write_text(text, encoding="utf-8-sig", newline="")
    monkeypatch.setenv("ALI_PASSWORD", "wrong")
    monkeypatch.setattr(getpass, "getpass", lambda _prompt: "secret")

    # A refused login does not keep the other account from being sent.
    assert main(_logins_args(tree, port, logins)) == 1
    errors = capsys.readouterr().err
    assert "[FAIL] ali@acme.com: " in errors
    assert "bob@acme.com: 2 emails uploaded" in errors
    assert len(state.messages) == 2

    monkeypatch.setenv("ALI_PASSWORD", "secret")
    assert main(_logins_args(tree, port, logins, "--account", "ali@acme.com")) == 0
    errors = capsys.readouterr().err
    assert "ali@acme.com: 4 emails uploaded" in errors
    assert "bob@acme.com" not in errors


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "has no column 'account'"),
        ("account,password\n", "has a column 'password'"),
        ("account,user\n", "names no account"),
        ("account,user\nali@acme.com,\n", "line 2: no user"),
        ("account,user\nali@acme.com,ali,x\n", "line 2: more values"),
        ("account,user\neve@acme.com,eve\n", "no account 'eve@acme.com'"),
        ("account,user,password-env\nali@acme.com,ali,NOT_SET\n", "NOT_SET is not"),
    ],
)
def test_cli_upload_refuses_a_wrong_logins_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    text: str,
    message: str,
) -> None:
    monkeypatch.delenv("NOT_SET", raising=False)
    logins = tmp_path / "logins.csv"
    logins.write_text(text, encoding="utf-8")

    assert main(_logins_args(_two_accounts(tmp_path), 1, logins)) == 2

    assert message in capsys.readouterr().err


def test_cli_upload_logins_exclude_one_login(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = _two_accounts(tmp_path)
    logins = tmp_path / "logins.csv"
    logins.write_text("account,user\nali@acme.com,ali\n", encoding="utf-8")

    assert main(_upload_args(tree, 1, "--logins", str(logins))) == 2
    assert "leave out --user" in capsys.readouterr().err
    assert main(_logins_args(tree, 1, logins, "--oauth2-token-env", "X")) == 2
    assert "one login at a time" in capsys.readouterr().err
    assert main(_logins_args(tree, 1, tmp_path / "none.csv")) == 2
    assert "cannot read --logins" in capsys.readouterr().err


def test_cli_upload_typed_login_wins_over_the_config_file(
    tmp_path: Path,
    imap: tuple[FakeImap, int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _state, port = imap
    tree = _two_accounts(tmp_path)
    monkeypatch.setenv("SECRET", "secret")
    logins = tmp_path / "logins.csv"
    logins.write_text(
        "account,user,password-env\nbob@acme.com,bob,SECRET\n", encoding="utf-8"
    )
    config = tmp_path / "maildepot.toml"
    config.write_text(
        '[upload]\nuser = "ali"\npassword-env = "SECRET"\n', encoding="utf-8"
    )
    assert main(_logins_args(tree, port, logins, "--config", str(config))) == 0
    assert "bob@acme.com: 2 emails" in capsys.readouterr().err

    config.write_text(f"[upload]\nlogins = '{logins}'\n", encoding="utf-8")
    typed = ("--password-env", "SECRET", "--account", "ali@acme.com")
    assert main(_upload_args(tree, port, *typed, "--config", str(config))) == 0
    assert "ali@acme.com: " in capsys.readouterr().err


def test_cli_upload_typed_options_win_over_the_config_file(
    tmp_path: Path,
    imap: tuple[FakeImap, int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    state, port = imap
    tree = _tree(tmp_path)
    monkeypatch.setenv("SECRET", "secret")
    config = tmp_path / "maildepot.toml"
    config.write_text(
        '[upload]\nfolder-prefix = "Old"\noauth2-token-env = "NOT_SET"\n',
        encoding="utf-8",
    )
    typed = ("--config", str(config), "--password-env", "SECRET", "--to-folder", "All")
    assert main(_upload_args(tree, port, *typed)) == 0
    assert {folder for folder, _flags, _data in state.messages} == {"All"}

    both = ("--password-env", "SECRET", "--oauth2-token-env", "SECRET")
    assert main(_upload_args(tree, port, *both)) == 2
    assert "give only one of --password-env" in capsys.readouterr().err


def test_only_a_server_on_this_computer_may_sign_its_own_certificate() -> None:
    import ssl

    from maildepot._server.imap import _starttls_context

    assert _starttls_context("127.0.0.1").verify_mode is ssl.CERT_NONE
    for host in ("imap.example.com", "127.0.0.1.example.com"):
        context = _starttls_context(host)
        assert context.verify_mode is ssl.CERT_REQUIRED
        assert context.check_hostname


def test_all_emails_go_to_one_folder(
    tmp_path: Path, imap: tuple[FakeImap, int]
) -> None:
    state, port = imap
    home = MailHome(_tree(tmp_path))
    login = ("127.0.0.1", "ali", "secret")

    plan = home.upload(
        *login, port=port, security="none", to_folder="GitHub", dry_run=True
    )
    assert set(plan.folders.values()) == {"GitHub"}
    assert "GitHub" not in state.folders

    report = home.upload(*login, port=port, security="none", to_folder="GitHub")
    assert report.uploaded == plan.uploaded == 4
    assert {folder for folder, _flags, _data in state.messages} == {"GitHub"}

    # The server has it as `GitHub`, whatever is typed the next time.
    again = home.upload(*login, port=port, security="none", to_folder="/github/")
    assert (again.uploaded, again.already) == (0, 4)
    assert set(again.folders.values()) == {"GitHub"}


@pytest.mark.parametrize(
    ("to_folder", "expected"),
    [
        ("Projects/GitHub", "Projects/GitHub"),
        (" Projects / GitHub ", "Projects/GitHub"),
        ("inbox", "INBOX"),
        ("Sent", "Sent Items"),
    ],
)
def test_the_name_of_the_one_folder(
    tmp_path: Path, imap: tuple[FakeImap, int], to_folder: str, expected: str
) -> None:
    state, port = imap
    home = MailHome(_tree(tmp_path))
    report = home.upload(
        "127.0.0.1",
        "ali",
        "secret",
        port=port,
        security="none",
        folders="Inbox",
        to_folder=to_folder,
    )
    assert report.folders == {"Inbox": expected}
    assert {folder for folder, _flags, _data in state.messages} == {expected}


def test_one_folder_that_cannot_be(tmp_path: Path, imap: tuple[FakeImap, int]) -> None:
    _state, port = imap
    tree = _tree(tmp_path)
    home = MailHome(tree)
    with pytest.raises(ConfigError, match="name of a folder"):
        home.upload("127.0.0.1", "ali", "secret", to_folder=" / ")
    with pytest.raises(ConfigError, match="not both"):
        home.upload("127.0.0.1", "ali", "secret", to_folder="A", folder_prefix="B")
    assert main(_upload_args(tree, port, "--to-folder", "/")) == 2
    both = ("--to-folder", "A", "--folder-prefix", "B")
    assert main(_upload_args(tree, port, *both)) == 2


def test_the_command_uploads_to_one_folder(
    tmp_path: Path, imap: tuple[FakeImap, int], capsys: pytest.CaptureFixture[str]
) -> None:
    state, port = imap
    state.folders["projects"] = ""
    options = ("--to-folder", "Projects", "--oauth2-token-env", "TOKEN")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TOKEN", "good")
        assert main(_upload_args(_tree(tmp_path), port, *options)) == 0
    assert "[folder] Inbox -> projects" in capsys.readouterr().out
    assert "Projects" not in state.folders
