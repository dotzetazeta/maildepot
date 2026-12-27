"""Sign in to Microsoft 365 and Outlook.com mail with msal, Microsoft's own package.

Microsoft accepts no passwords for IMAP, only access tokens of OAuth 2.0. A person
signs in once in a browser. After that, msal renews the sign-in at each run, without
asking, until it was not used for 90 days, the password changes, or an administrator
ends it.

The sign-in is kept in a file, or in the password store of the computer. It needs the
client ID of an app registration in Microsoft Entra; docs/online.md explains how to
make one.
"""

from __future__ import annotations

import importlib
import json
import os
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from crawler.tools import atomic_path

from maildepot._common.values import full_path
from maildepot._exceptions import ConfigError
from maildepot._exceptions import MissingPackageError
from maildepot._exceptions import UploadError
from maildepot._server.passwords import saved_secret
from maildepot._server.passwords import store_secret

__all__ = ["MicrosoftApp", "MicrosoftLogin"]

_SCOPES = ["https://outlook.office.com/IMAP.AccessAsUser.All"]
_AUTHORITY = "https://login.microsoftonline.com"
_HTTP_TIMEOUT = 30
_BROWSER_TIMEOUT = 300
# What msal needs to renew a sign-in. The rest is large, and valid for an hour.
_LASTING = ("Account", "RefreshToken", "AppMetadata")
# What else msal keeps.
_PASSING = ("AccessToken", "IdToken")
# What to do about the errors that a new app registration usually meets.
_ADVICE = {
    "AADSTS53003": "your organization blocks this way to sign in; try it in the browser"
    " (--oauth2-browser, in Python browser=True), or ask its administrator",
    "AADSTS65001": "nobody has allowed the app to read mail yet",
    "AADSTS90094": "an administrator of your organization has to approve the app first",
    "AADSTS90095": "an administrator of your organization has to approve the app first",
    "AADSTS700016": "check the client ID, and give the tenant of your organization",
    "AADSTS7000218": 'set "Allow public client flows" to Yes in the app registration',
    "AADSTS50194": "the app is for one organization only; give its tenant",
    "AADSTS9002346": "the app is for personal accounts only; give the tenant consumers",
    "AADSTS50011": "add the redirect URI http://localhost to the app registration, for"
    " mobile and desktop applications",
}


@dataclass(frozen=True)
class MicrosoftApp:
    """The app registration to sign in with, and where the sign-in is kept.

    That is the file `cache`, or without one the password store of the computer.
    """

    client_id: str
    tenant: str = "common"
    cache: str | None = None
    browser: bool = False


class MicrosoftLogin:
    """Get and renew the access tokens that Microsoft wants instead of a password.

    `client_id` is the application (client) ID of an app registration.
    `tenant` is `common` (work, school and personal accounts), `consumers`
    (Outlook.com, Hotmail and Live), `organizations`, or a tenant ID or
    domain. `cache` is a file that keeps the sign-in between runs; anyone who can
    read it can read the mail, so keep it private, and use one for each person.

    To sign in, `show` receives a text with a code to enter on a page of Microsoft;
    it prints it by default. With `browser`, the page opens on this computer and needs
    no code. With `show=None`, nobody is asked: `token` then raises an error when
    there is no sign-in that can be renewed.
    """

    def __init__(
        self,
        client_id: str,
        *,
        tenant: str = "common",
        cache: str | os.PathLike[str] | None = None,
        browser: bool = False,
        show: Callable[[str], None] | None = print,
    ) -> None:
        if not client_id:
            raise ConfigError(
                "the Microsoft sign-in needs the client ID of an app registration;"
                " give it with --oauth2-client-id (see docs/online.md)"
            )
        self.client_id = client_id
        self.tenant = tenant or "common"
        self.cache = full_path(cache) if cache is not None else None
        self.browser = browser
        self.show = show
        self._memory: Any = None
        self._app: Any = None
        self._stored_for: tuple[str, str] | None = None

    @property
    def app(self) -> MicrosoftApp:
        """What a mail home notes, to sign in again later."""
        cache = self.cache.as_posix() if self.cache is not None else None
        return MicrosoftApp(self.client_id, self.tenant, cache, self.browser)

    def token(self) -> str:
        """Return an access token that is valid for a few minutes more at least.

        Raises `UploadError`, a `ServerError`, when Microsoft refuses the sign-in, and
        `MissingPackageError` without the extra `online`.
        """
        try:
            self._open()
            result = self._renewed() or self._signed_in()
        except (OSError, ValueError) as exc:
            if isinstance(exc, (ConfigError, MissingPackageError)):
                raise
            raise UploadError(f"cannot sign in to Microsoft: {exc}") from exc
        token = result.get("access_token")
        if not token:
            raise UploadError(_reason(result))
        self._save()
        return str(token)

    def keep_in_store(self, host: str, user: str, *, load: bool = False) -> bool:
        """Keep the sign-in in the password store from now on; return whether it is.

        With `load`, begin with the one that is there. A `cache` file goes first.
        """
        if self.cache is not None:
            return True
        self._stored_for = (host, user)
        if load:
            return True
        return self._save(always=True)

    def _open(self) -> None:
        """Load the sign-in once, and connect msal with it."""
        if self._app is not None:
            return
        msal = _msal()
        self._memory = msal.SerializableTokenCache()
        text = self._saved_text()
        if text:
            self._memory.deserialize(text)
        self._app = msal.PublicClientApplication(
            self.client_id,
            authority=f"{_AUTHORITY}/{self.tenant}",
            token_cache=self._memory,
            timeout=_HTTP_TIMEOUT,
        )

    def _saved_text(self) -> str | None:
        if self.cache is not None:
            return _read_sign_in(self.cache)
        if self._stored_for is None:
            return None
        text = saved_secret(*self._stored_for)
        return text if text and _is_sign_in(text) else None

    def _renewed(self) -> dict[str, Any] | None:
        """Return the answer for a sign-in that is known, if it still works."""
        for account in self._app.get_accounts():
            result = self._app.acquire_token_silent_with_error(_SCOPES, account)
            if not result:
                continue
            if "access_token" in result:
                return dict(result)
            if self.show is None:
                return dict(result)
            self.show(f"the saved sign-in no longer works; {_reason(result)}")
        return None

    def _signed_in(self) -> dict[str, Any]:
        """Let a person sign in, and return the answer."""
        if self.show is None:
            raise UploadError(
                "there is no sign-in to Microsoft that still works; add the login again"
                " (--add-login, in Python add_login)"
            )
        if self.browser:
            return self._signed_in_with_browser(self.show)
        flow = self._app.initiate_device_flow(scopes=_SCOPES)
        if "user_code" not in flow:
            return dict(flow)
        self.show(str(flow["message"]))
        return dict(self._app.acquire_token_by_device_flow(flow))

    def _signed_in_with_browser(self, show: Callable[[str], None]) -> dict[str, Any]:
        try:
            webbrowser.get()
        except webbrowser.Error as exc:
            raise UploadError(
                "this computer has no browser to sign in with; leave out"
                " --oauth2-browser (in Python browser=True) to get a code instead"
            ) from exc
        show("sign in to Microsoft in the browser window that opens now")
        try:
            result = self._app.acquire_token_interactive(
                _SCOPES, prompt="select_account", timeout=_BROWSER_TIMEOUT
            )
        except RuntimeError as exc:
            # msal has a class of its own for "nobody finished in time".
            raise UploadError(f"the sign-in was not finished: {exc}") from exc
        return dict(result)

    def _save(self, *, always: bool = False) -> bool:
        """Keep the sign-in for the next run, if something of it is new."""
        if self._memory is None or not (always or self._memory.has_state_changed):
            return True
        text = _lasting_part(self._memory.serialize())
        if self.cache is not None:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            with atomic_path(self.cache) as temporary:
                temporary.touch(mode=0o600)
                temporary.write_text(text, encoding="utf-8")
                temporary.chmod(0o600)
            return True
        if self._stored_for is None:
            return False
        return store_secret(*self._stored_for, text)


def _lasting_part(text: str) -> str:
    """Return what msal keeps, without the tokens that are valid for an hour."""
    everything = json.loads(text)
    kept = {name: everything[name] for name in _LASTING if name in everything}
    return json.dumps(kept, separators=(",", ":"))


def _read_sign_in(path: Path) -> str | None:
    """Return the text of a sign-in file; raises `ConfigError` for another file."""
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path} is no sign-in file: {exc}") from exc
    if not text.strip() or _is_old_sign_in(text):
        return None
    if not _is_sign_in(text):
        raise ConfigError(f"{path} is no sign-in file; nothing is overwritten")
    return text


def _is_sign_in(text: str) -> bool:
    try:
        content = json.loads(text)
    except ValueError:
        return False
    if not isinstance(content, dict):
        return False
    for name, entries in content.items():
        if name not in _LASTING + _PASSING or not isinstance(entries, dict):
            return False
    return True


def _is_old_sign_in(text: str) -> bool:
    """Whether maildepot 2.3 or older wrote it, which means one new sign-in."""
    try:
        content = json.loads(text)
    except ValueError:
        return False
    return isinstance(content, dict) and {"client_id", "tenant"} <= content.keys()


def _reason(result: dict[str, Any]) -> str:
    """Return what Microsoft says, with advice for the usual errors."""
    error = str(result.get("error") or "no access token was sent")
    lines = str(result.get("error_description") or "").splitlines()
    text = f"Microsoft refuses the sign-in: {error}"
    if lines:
        text += f": {lines[0]}"
        code = lines[0].partition(":")[0].strip()
        if code in _ADVICE:
            text += f" ({_ADVICE[code]})"
    return text


def _msal() -> Any:
    try:
        return importlib.import_module("msal")
    except ImportError as exc:
        raise MissingPackageError(
            'the Microsoft sign-in needs msal: pip install "maildepot[online]"'
        ) from exc
