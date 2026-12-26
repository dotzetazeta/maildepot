"""Sign in to Microsoft 365 and Outlook.com mail with OAuth 2.0, no library needed.

Microsoft turned off passwords and app passwords for IMAP: Exchange Online
(Microsoft 365, `outlook.office365.com`) and Outlook.com accept only OAuth
2.0 access tokens. `MicrosoftLogin` gets one with the device code flow of
the Microsoft identity platform: it prints a short code, the user signs in
with it at https://microsoft.com/devicelogin in any browser (with two-step
verification as usual), and the token arrives. A refresh token renews the
access token when it runs out during a long upload, and can be kept in a
cache file so that the next run signs in without a code.

The flow needs the client ID of an app registration in Microsoft Entra that
allows public client flows and has the delegated permission
`IMAP.AccessAsUser.All`; docs/upload.md explains how to make one.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from crawler.tools import atomic_path

from maildepot._common.values import full_path
from maildepot._exceptions import UploadError

__all__ = ["MICROSOFT_IMAP_SCOPE", "MicrosoftLogin"]

MICROSOFT_IMAP_SCOPE = "https://outlook.office.com/IMAP.AccessAsUser.All offline_access"
_AUTHORITY = "https://login.microsoftonline.com"
_DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
_EXPIRY_MARGIN = 300  # Renew a token five minutes before it runs out.
_HTTP_TIMEOUT = 30

Poster = Callable[[str, dict[str, str]], dict[str, Any]]


class MicrosoftLogin:
    """Get and renew OAuth 2.0 access tokens for Microsoft IMAP.

    `client_id` is the application (client) ID of an app registration.
    `tenant` is `common` (work, school and personal accounts), `consumers`
    (Outlook.com, Hotmail and Live), `organizations`, or a tenant ID or
    domain. `cache` is a JSON file that keeps the refresh token between runs;
    anyone who can read it can read the mail, so keep it private. `show`
    receives the sign-in instructions; it prints them by default.
    """

    def __init__(
        self,
        client_id: str,
        *,
        tenant: str = "common",
        cache: str | os.PathLike[str] | None = None,
        show: Callable[[str], None] = print,
        post: Poster | None = None,
    ) -> None:
        if not client_id:
            raise UploadError(
                "Microsoft sign-in needs the client ID of an app registration;"
                " give it with --oauth2-client-id (see docs/upload.md)"
            )
        self.client_id = client_id
        self.tenant = tenant or "common"
        self.cache = full_path(cache) if cache is not None else None
        self.show = show
        self._post = post or _post_form
        self._access_token = ""
        self._expires_at = 0.0
        self._refresh_token = ""
        self._load_cache()

    def token(self) -> str:
        """Return an access token that is valid for a few minutes more at least."""
        if self._access_token and time.time() < self._expires_at - _EXPIRY_MARGIN:
            return self._access_token
        if self._refresh_token:
            try:
                self._accept(self._request_token(self._refresh_grant()))
                return self._access_token
            except UploadError as exc:
                self.show(f"the saved sign-in no longer works ({exc}); sign in again")
                self._refresh_token = ""
        self._device_sign_in()
        return self._access_token

    def _device_sign_in(self) -> None:
        answer = self._post(
            f"{self._base()}/devicecode",
            {"client_id": self.client_id, "scope": MICROSOFT_IMAP_SCOPE},
        )
        _raise_for_error(answer)
        message = str(answer.get("message") or "")
        if not message:
            message = (
                f"To sign in, open {answer.get('verification_uri')} and enter the"
                f" code {answer.get('user_code')}"
            )
        self.show(message)
        interval = float(answer.get("interval", 5))
        deadline = time.monotonic() + float(answer.get("expires_in") or 900)
        grant = {
            "grant_type": _DEVICE_GRANT,
            "client_id": self.client_id,
            "device_code": str(answer.get("device_code") or ""),
        }
        while time.monotonic() < deadline:
            time.sleep(interval)
            reply = self._post(f"{self._base()}/token", grant)
            error = reply.get("error")
            if error == "authorization_pending":
                continue
            if error == "slow_down":
                interval += 5
                continue
            _raise_for_error(reply)
            self._accept(reply)
            return
        raise UploadError("the sign-in code expired before it was used")

    def _refresh_grant(self) -> dict[str, str]:
        return {
            "grant_type": "refresh_token",
            "client_id": self.client_id,
            "refresh_token": self._refresh_token,
            "scope": MICROSOFT_IMAP_SCOPE,
        }

    def _request_token(self, grant: dict[str, str]) -> dict[str, Any]:
        reply = self._post(f"{self._base()}/token", grant)
        _raise_for_error(reply)
        return reply

    def _accept(self, reply: dict[str, Any]) -> None:
        token = reply.get("access_token")
        if not token:
            raise UploadError("Microsoft sent no access token")
        self._access_token = str(token)
        self._expires_at = time.time() + float(reply.get("expires_in") or 3600)
        if reply.get("refresh_token"):
            self._refresh_token = str(reply["refresh_token"])
        self._save_cache()

    def _base(self) -> str:
        return f"{_AUTHORITY}/{urllib.parse.quote(self.tenant)}/oauth2/v2.0"

    def _load_cache(self) -> None:
        if self.cache is None or not self.cache.is_file():
            return
        try:
            saved = json.loads(self.cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(saved, dict):
            return
        if saved.get("client_id") != self.client_id:
            return
        if saved.get("tenant") != self.tenant:
            return
        self._refresh_token = str(saved.get("refresh_token") or "")
        self._access_token = str(saved.get("access_token") or "")
        self._expires_at = float(saved.get("expires_at") or 0)

    def _save_cache(self) -> None:
        if self.cache is None:
            return
        saved = {
            "client_id": self.client_id,
            "tenant": self.tenant,
            "refresh_token": self._refresh_token,
            "access_token": self._access_token,
            "expires_at": self._expires_at,
        }
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        with atomic_path(self.cache) as temporary:
            temporary.write_text(json.dumps(saved), encoding="utf-8")
            temporary.chmod(0o600)


def _raise_for_error(reply: dict[str, Any]) -> None:
    error = reply.get("error")
    if not error:
        return
    description = str(reply.get("error_description") or "").splitlines()
    detail = description[0] if description else ""
    raise UploadError(f"Microsoft sign-in failed: {error}: {detail}".rstrip(": "))


def _post_form(url: str, fields: dict[str, str]) -> dict[str, Any]:
    """POST a form and return the JSON reply, error replies included."""
    body = urllib.parse.urlencode(fields).encode("ascii")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT) as response:
            text = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", errors="replace")
    except OSError as exc:
        raise UploadError(f"cannot reach Microsoft sign-in: {exc}") from exc
    try:
        reply = json.loads(text)
    except ValueError as exc:
        raise UploadError(
            f"unexpected answer from Microsoft sign-in: {text[:200]}"
        ) from exc
    if not isinstance(reply, dict):
        raise UploadError("unexpected answer from Microsoft sign-in")
    return reply
