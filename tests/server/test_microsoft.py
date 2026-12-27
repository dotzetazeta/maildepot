from __future__ import annotations

import base64
import json
import stat
import sys
from collections.abc import Callable
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from conftest import FakeKeyring
from fake_mail_server import MailServer
from helpers import make_email
from maildepot import ConfigError
from maildepot import IncompleteError
from maildepot import MailHome
from maildepot import MicrosoftLogin
from maildepot import ServerError
from maildepot import UploadError
from maildepot._cli import main
from maildepot._exceptions import MissingPackageError
from maildepot._server import microsoft
from maildepot._server.imap import _login_hint
from maildepot._server.passwords import saved_secret

msal = pytest.importorskip("msal", reason="the Microsoft sign-in needs msal")

USER = "emma@company.example"
_HOME = "https://login.microsoftonline.com"


class _Answer:
    def __init__(self, status: int, content: Mapping[str, object]) -> None:
        self.status_code = status
        self.text = json.dumps(content)
        self.headers: dict[str, str] = {}

    def raise_for_status(self) -> None:
        assert self.status_code < 500


class FakeMicrosoft:
    """The pages of Microsoft that msal asks; msal itself is the real one."""

    def __init__(self) -> None:
        self.asked: list[dict[str, str]] = []
        self.issued = 0
        self.refresh_tokens: set[str] = set()
        self.error: dict[str, str] | None = None
        self.is_reachable = True
        # As large as those of an office.
        self.filling = "x" * 1500

    def get(self, url: str, **_options: object) -> _Answer:
        self._reach()
        tenant = url.split("/")[3]
        return _Answer(
            200,
            {
                "issuer": f"{_HOME}/{tenant}/v2.0",
                "authorization_endpoint": f"{_HOME}/{tenant}/oauth2/v2.0/authorize",
                "token_endpoint": f"{_HOME}/{tenant}/oauth2/v2.0/token",
                "device_authorization_endpoint": (
                    f"{_HOME}/{tenant}/oauth2/v2.0/devicecode"
                ),
                "tenant_discovery_endpoint": f"{_HOME}/{tenant}/v2.0/openid",
                "metadata": [],
            },
        )

    def post(self, url: str, data: object = None, **_options: object) -> _Answer:
        self._reach()
        fields: dict[str, str] = {}
        if isinstance(data, Mapping):
            fields.update(data)
        elif isinstance(data, (str, bytes)):
            text = data.decode() if isinstance(data, bytes) else data
            fields = {name: values[0] for name, values in parse_qs(text).items()}
        self.asked.append({"url": url, **fields})
        if self.error is not None:
            return _Answer(400, self.error)
        if url.endswith("/devicecode"):
            return _Answer(
                200,
                {
                    "device_code": "device",
                    "user_code": "ABCD",
                    "verification_uri": "https://microsoft.com/devicelogin",
                    "interval": 0,
                    "expires_in": 60,
                    "message": "open the page and enter ABCD",
                },
            )
        refresh = fields.get("refresh_token")
        if refresh is not None and refresh not in self.refresh_tokens:
            text = "AADSTS70043: The refresh token has expired.\r\nTrace ID: 1"
            return _Answer(400, {"error": "invalid_grant", "error_description": text})
        return _Answer(200, self.tokens())

    def tokens(self) -> dict[str, object]:
        self.issued += 1
        refresh = f"refresh-{self.issued}-{self.filling}"
        self.refresh_tokens.add(refresh)
        return {
            "token_type": "Bearer",
            "scope": microsoft._SCOPES[0],
            "expires_in": 3600,
            "access_token": f"access-{self.issued}",
            "refresh_token": refresh,
            "id_token": f"{_part({'alg': 'none'})}.{_part(self.person())}.",
            "client_info": _part({"uid": "1", "utid": "2"}),
        }

    def person(self) -> dict[str, object]:
        return {
            "iss": f"{_HOME}/2/v2.0",
            "aud": "app",
            "exp": 4_000_000_000,
            "iat": 1_000_000_000,
            "sub": "emma",
            "oid": "1",
            "tid": "2",
            "preferred_username": USER,
        }

    def close(self) -> None:
        return

    def _reach(self) -> None:
        if not self.is_reachable:
            raise ConnectionError("no network")


def _part(content: Mapping[str, object]) -> str:
    data = base64.urlsafe_b64encode(json.dumps(content).encode())
    return data.decode().rstrip("=")


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeMicrosoft:
    fake = FakeMicrosoft()
    make: Callable[..., object] = msal.PublicClientApplication

    def application(client_id: str, **options: object) -> object:
        return make(client_id, http_client=fake, **options)

    monkeypatch.setattr(msal, "PublicClientApplication", application)
    return fake


@pytest.fixture
def exchange(server: FakeMicrosoft, mail_server: MailServer) -> MailServer:
    """Make the mail server the one of an office."""
    mail_server.greeting = "The Microsoft Exchange IMAP4 service is ready. [abc]"
    mail_server.folders["Deleted Items"] = mail_server.folders.pop("Trash")
    for number in range(1, 4):
        mail_server.inbox.add(_email(number))
    return mail_server


def _email(number: int) -> bytes:
    return make_email(
        f"{number}@example.com",
        subject=f"Email {number}",
        body=f"The text of email {number}.",
    )


def _add_login(home: MailHome, server: MailServer, token: MicrosoftLogin) -> bool:
    return home.add_login(
        USER, token=token, host="127.0.0.1", port=server.port, security="none"
    )


def test_a_person_signs_in_once(server: FakeMicrosoft, tmp_path: Path) -> None:
    shown: list[str] = []
    cache = tmp_path / "keys" / "token.json"
    login = MicrosoftLogin("app", tenant="consumers", cache=cache, show=shown.append)

    assert login.token() == "access-1"
    assert login.token() == "access-1"  # It is valid for an hour.
    assert shown == ["open the page and enter ABCD"]
    assert "/consumers/" in server.asked[0]["url"]
    assert "IMAP.AccessAsUser.All" in server.asked[0]["scope"]
    text = cache.read_text(encoding="utf-8")
    assert "refresh-1" in text
    assert "access-1" not in text
    if sys.platform != "win32":
        assert stat.S_IMODE(cache.stat().st_mode) == 0o600

    # The next run renews the sign-in, and keeps what is new.
    later = MicrosoftLogin("app", tenant="consumers", cache=cache, show=None)
    assert later.token() == "access-2"
    assert "refresh-2" in cache.read_text(encoding="utf-8")


def test_a_sign_in_that_ended_is_done_again(
    server: FakeMicrosoft, tmp_path: Path
) -> None:
    cache = tmp_path / "token.json"
    MicrosoftLogin("app", cache=cache, show=lambda _text: None).token()
    server.refresh_tokens.clear()

    with pytest.raises(ServerError, match="AADSTS70043"):
        MicrosoftLogin("app", cache=cache, show=None).token()

    shown: list[str] = []
    assert MicrosoftLogin("app", cache=cache, show=shown.append).token() == "access-2"
    assert "no longer works" in shown[0]
    assert "ABCD" in shown[1]


@pytest.mark.parametrize(
    ("description", "advice"),
    [
        ("AADSTS53003: Access has been blocked.", "browser=True"),
        ("AADSTS90094: The grant requires admin permission.", "administrator"),
        ("AADSTS7000218: The request body must contain", "public client flows"),
        ("AADSTS50194: Application is not configured", "tenant"),
        ("AADSTS99999: Something else", "Something else"),
        ("", "invalid_client"),
    ],
)
def test_advice_for_refusals(
    server: FakeMicrosoft, description: str, advice: str
) -> None:
    server.error = {"error": "invalid_client", "error_description": description}
    with pytest.raises(UploadError, match=advice):
        MicrosoftLogin("app", show=lambda _text: None).token()


def test_microsoft_that_cannot_be_reached(server: FakeMicrosoft) -> None:
    server.is_reachable = False
    with pytest.raises(UploadError, match="cannot sign in to Microsoft: no network"):
        MicrosoftLogin("app").token()


def test_the_browser_instead_of_a_code(
    server: FakeMicrosoft, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[str] = []
    answers: list[object] = [server.tokens(), RuntimeError("nobody finished")]

    def interactive(_app: object, scopes: list[str], **options: object) -> object:
        assert scopes == microsoft._SCOPES
        assert options["timeout"]
        answer = answers.pop(0)
        if isinstance(answer, RuntimeError):
            raise answer
        return answer

    monkeypatch.setattr(
        msal.application.PublicClientApplication,
        "acquire_token_interactive",
        interactive,
    )
    monkeypatch.setattr(microsoft.webbrowser, "get", lambda: None)
    login = MicrosoftLogin("app", browser=True, show=shown.append)
    assert login.token() == "access-1"
    assert "browser" in shown[0]
    with pytest.raises(UploadError, match="not finished"):
        MicrosoftLogin("app", browser=True, show=shown.append).token()

    def no_browser() -> None:
        raise microsoft.webbrowser.Error("none")

    monkeypatch.setattr(microsoft.webbrowser, "get", no_browser)
    with pytest.raises(UploadError, match="no browser"):
        MicrosoftLogin("app", browser=True, show=shown.append).token()


@pytest.mark.parametrize("content", ["my notes", "[1]", '{"a": {}}', '{"Account": 1}'])
def test_another_file_is_not_overwritten(
    server: FakeMicrosoft, tmp_path: Path, content: str
) -> None:
    path = tmp_path / "file.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError, match="is no sign-in file"):
        MicrosoftLogin("app", cache=path).token()
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ConfigError, match="is no sign-in file"):
        MicrosoftLogin("app", cache=path).token()
    with pytest.raises(ConfigError, match="is no sign-in file"):
        MicrosoftLogin("app", cache=tmp_path).token()


@pytest.mark.parametrize("content", ["", '{"client_id": "app", "tenant": "common"}'])
def test_a_file_of_an_older_version_is_replaced(
    server: FakeMicrosoft, tmp_path: Path, content: str
) -> None:
    path = tmp_path / "token.json"
    path.write_text(content, encoding="utf-8")
    MicrosoftLogin("app", cache=path, show=lambda _text: None).token()
    assert "RefreshToken" in json.loads(path.read_text(encoding="utf-8"))


def test_what_is_missing_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConfigError, match="client ID"):
        MicrosoftLogin("")
    monkeypatch.setitem(sys.modules, "msal", None)
    with pytest.raises(MissingPackageError, match=r"maildepot\[online\]"):
        MicrosoftLogin("app").token()


def test_login_hints_name_the_way_in() -> None:
    assert "--oauth2 microsoft" in _login_hint("outlook.office365.com", None)
    assert "app password" in _login_hint("imap.gmail.com", None)
    assert "this address" in _login_hint("outlook.office365.com", "token")
    assert _login_hint("mail.example.com", None) == ""


def test_an_office_account_from_update_to_the_trash(
    exchange: MailServer, tmp_path: Path, keyring_store: FakeKeyring
) -> None:
    home = MailHome(tmp_path / "home")
    assert _add_login(home, exchange, MicrosoftLogin("app", show=lambda _text: None))
    assert home.sources == [USER]
    for name, password in keyring_store.saved.items():
        assert "sign-in" in name
        assert len(password.encode("utf-16-le")) <= 2560
    assert len(keyring_store.saved) > 1
    assert b"refresh-1" not in (home.path / "_maildepot/online.sqlite").read_bytes()

    # A run of its own, as from the Task Scheduler: nobody is asked.
    assert MailHome(home.path).update().added == 3
    plan = home.free_space(subject="Email 2")
    assert home.move_to_trash(plan) == 1
    assert len(exchange.folders["Deleted Items"].emails) == 1

    assert home.remove_source(USER)
    assert keyring_store.saved == {}


def test_a_token_that_runs_out_during_a_download(
    server: FakeMicrosoft, exchange: MailServer, tmp_path: Path
) -> None:
    home = MailHome(tmp_path / "home")
    cache = tmp_path / "token.json"
    token = MicrosoftLogin("app", cache=cache, show=lambda _text: None)
    assert _add_login(home, exchange, token)
    exchange.tokens = {"access-2"}
    exchange.drop_at = ["UID FETCH 1:3 (UID BODY"]
    assert home.update().added == 3


def test_an_update_never_waits_for_a_sign_in(
    server: FakeMicrosoft, exchange: MailServer, tmp_path: Path
) -> None:
    home = MailHome(tmp_path / "home")
    _add_login(home, exchange, MicrosoftLogin("app", show=lambda _text: None))
    asked = len(server.asked)
    server.refresh_tokens.clear()

    with pytest.raises(IncompleteError, match="AADSTS70043"):
        home.update()
    assert len(server.asked) == asked + 1


def test_a_sign_in_needs_a_place(
    server: FakeMicrosoft,
    exchange: MailServer,
    tmp_path: Path,
    keyring_store: FakeKeyring,
) -> None:
    home = MailHome(tmp_path / "home")
    keyring_store.priority = 0
    with pytest.raises(ConfigError, match="no password store"):
        _add_login(home, exchange, MicrosoftLogin("app"))
    assert server.asked == []

    keyring_store.priority = 5
    keyring_store.is_locked = True
    with pytest.raises(ServerError, match="does not keep"):
        _add_login(home, exchange, MicrosoftLogin("app", show=lambda _text: None))
    assert not home.path.exists()


def test_the_sign_in_of_another_person(
    server: FakeMicrosoft, exchange: MailServer, tmp_path: Path
) -> None:
    exchange.tokens = set()
    home = MailHome(tmp_path / "home")
    with pytest.raises(ServerError, match="login to"):
        _add_login(home, exchange, MicrosoftLogin("app", show=lambda _text: None))
    assert not home.path.exists()


def test_a_password_and_a_sign_in(tmp_path: Path) -> None:
    home = MailHome(tmp_path / "home")
    token = MicrosoftLogin("app")
    with pytest.raises(ConfigError, match="not both"):
        home.add_login(USER, "secret", token=token)
    with pytest.raises(ConfigError, match="token=MicrosoftLogin"):
        home.add_login("emma@outlook.com", "secret")


def test_folders_without_email_are_left_out(
    exchange: MailServer, tmp_path: Path
) -> None:
    for name in ("Kalender", "Kalender/Feiertage", "Kontakte", "Notizen", "Notes"):
        exchange.folders[name] = type(exchange.inbox)()
        exchange.folders[name].add(make_email(name, subject=name, body=name))
    home = MailHome(tmp_path / "home")
    _add_login(home, exchange, MicrosoftLogin("app", show=lambda _text: None))
    home.update()
    # `Notes` is no name of Exchange in a German mailbox, so somebody made it.
    subjects = sorted(email.subject for email in home.find())
    assert subjects == ["Email 1", "Email 2", "Email 3", "Notes"]


def test_the_commands_sign_in(
    exchange: MailServer,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = str(tmp_path / "home")
    place = ["--imap", "127.0.0.1", "--port", str(exchange.port), "--security", "none"]
    sign_in = ["--oauth2", "microsoft", "--oauth2-client-id", "app"]
    add = ["update", home, "--add-login", USER, *place]

    assert main([*add, *sign_in]) == 0
    printed = capsys.readouterr()
    assert "enter ABCD" in printed.err
    assert "kept in the password store" in printed.err
    assert "3 new emails" in printed.out

    assert main([*add, *sign_in, "--password-env", "X"]) == 2
    assert main([*add, "--oauth2-client-id", "app"]) == 2
    assert main(["update", home, *sign_in]) == 2
    printed = capsys.readouterr()
    assert "belongs to --add-login" in printed.err


def test_long_secrets(keyring_store: FakeKeyring) -> None:
    from maildepot._server.passwords import store_secret

    assert store_secret("host", "emma", "a" * 2500)
    assert store_secret("host", "emma", "b" * 1500)
    assert saved_secret("host", "emma") == "b" * 1500
    assert not store_secret("host", "emma", "c" * 1_000_000)
    assert saved_secret("host", "other") is None


def test_a_mail_home_from_before_the_sign_in(
    exchange: MailServer, tmp_path: Path
) -> None:
    import sqlite3

    home = MailHome(tmp_path / "home")
    _add_login(home, exchange, MicrosoftLogin("app", show=lambda _text: None))
    connection = sqlite3.connect(home.path / "_maildepot" / "online.sqlite")
    connection.execute("ALTER TABLE logins DROP COLUMN microsoft")
    connection.commit()
    connection.close()
    assert home.sources == [USER]
