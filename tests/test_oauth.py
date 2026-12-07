from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from maildepot._exceptions import UploadError
from maildepot._oauth import MicrosoftLogin
from maildepot._upload import _login_hint


class FakeMicrosoft:
    """Answers the device code and token requests of the identity platform."""

    def __init__(self, pending: int = 1) -> None:
        self.pending = pending
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.issued = 0

    def __call__(self, url: str, fields: dict[str, str]) -> dict[str, Any]:
        self.calls.append((url, dict(fields)))
        if url.endswith("/devicecode"):
            return {
                "device_code": "DEV",
                "user_code": "ABCD-EFGH",
                "verification_uri": "https://microsoft.com/devicelogin",
                "interval": 0,
                "expires_in": 60,
                "message": "enter ABCD-EFGH",
            }
        if fields["grant_type"].endswith("device_code") and self.pending:
            self.pending -= 1
            return {"error": "authorization_pending"}
        if fields.get("refresh_token") == "revoked":
            return {"error": "invalid_grant", "error_description": "revoked\nmore"}
        self.issued += 1
        return {
            "access_token": f"token-{self.issued}",
            "refresh_token": f"refresh-{self.issued}",
            "expires_in": 3600,
        }


def test_device_sign_in_then_cached_token(tmp_path: Path) -> None:
    fake = FakeMicrosoft()
    shown: list[str] = []
    cache = tmp_path / "token.json"
    login = MicrosoftLogin(
        "client", tenant="consumers", cache=cache, show=shown.append, post=fake
    )

    assert login.token() == "token-1"
    assert login.token() == "token-1"  # still valid, no new request
    assert shown == ["enter ABCD-EFGH"]
    assert fake.calls[0][0].endswith("/consumers/oauth2/v2.0/devicecode")
    assert "IMAP.AccessAsUser.All" in fake.calls[0][1]["scope"]
    saved = json.loads(cache.read_text())
    assert saved["refresh_token"] == "refresh-1"


def test_cached_refresh_token_signs_in_without_a_code(tmp_path: Path) -> None:
    cache = tmp_path / "token.json"
    cache.write_text(
        json.dumps(
            {
                "client_id": "client",
                "tenant": "common",
                "refresh_token": "old",
                "access_token": "expired",
                "expires_at": 0,
            }
        )
    )
    fake = FakeMicrosoft()
    shown: list[str] = []

    login = MicrosoftLogin("client", cache=cache, show=shown.append, post=fake)

    assert login.token() == "token-1"
    assert shown == []
    assert fake.calls[0][1]["grant_type"] == "refresh_token"


def test_a_revoked_refresh_token_falls_back_to_a_code(tmp_path: Path) -> None:
    cache = tmp_path / "token.json"
    cache.write_text(
        json.dumps(
            {"client_id": "client", "tenant": "common", "refresh_token": "revoked"}
        )
    )
    fake = FakeMicrosoft(pending=0)
    shown: list[str] = []

    login = MicrosoftLogin("client", cache=cache, show=shown.append, post=fake)

    assert login.token() == "token-1"
    assert "sign in again" in shown[0]
    assert shown[1] == "enter ABCD-EFGH"


def test_a_cache_of_another_app_is_ignored(tmp_path: Path) -> None:
    cache = tmp_path / "token.json"
    cache.write_text(
        json.dumps({"client_id": "other", "tenant": "common", "refresh_token": "x"})
    )
    fake = FakeMicrosoft(pending=0)

    MicrosoftLogin("client", cache=cache, show=lambda _: None, post=fake).token()

    assert fake.calls[0][0].endswith("/devicecode")


def test_sign_in_errors_and_missing_client_id() -> None:
    def declined(url: str, fields: dict[str, str]) -> dict[str, Any]:
        if url.endswith("/devicecode"):
            return {"device_code": "D", "interval": 0, "expires_in": 60}
        return {"error": "authorization_declined", "error_description": "no"}

    with pytest.raises(UploadError, match="authorization_declined"):
        MicrosoftLogin("client", show=lambda _: None, post=declined).token()
    with pytest.raises(UploadError, match="client ID"):
        MicrosoftLogin("")


def test_login_hints_name_the_way_in() -> None:
    assert "--oauth2 microsoft" in _login_hint("outlook.office365.com", None)
    assert "app password" in _login_hint("imap.gmail.com", None)
    assert _login_hint("outlook.office365.com", "token") == ""
    assert _login_hint("mail.example.com", None) == ""
