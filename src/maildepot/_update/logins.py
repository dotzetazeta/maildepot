"""Add and remove online accounts, and find the password of one."""

from __future__ import annotations

import os
from collections.abc import Callable
from collections.abc import Mapping
from pathlib import Path

from maildepot._exceptions import ConfigError
from maildepot._exceptions import ServerError
from maildepot._merge.places import check_place
from maildepot._merge.places import make_home
from maildepot._server.imap import ImapSession
from maildepot._server.imap import ImapSettings
from maildepot._server.imap import Security
from maildepot._server.passwords import forget_password
from maildepot._server.passwords import saved_password
from maildepot._server.passwords import store_password
from maildepot._server.providers import check_password_login
from maildepot._server.providers import server_for
from maildepot._update.online_state import Login
from maildepot._update.online_state import OnlineState

__all__ = ["Passwords", "add_login", "connect", "new_login", "remove_login"]


class Passwords:
    """Where the password of a login comes from, in this order.

    `given` has passwords by user. Then come the environment variable that the login
    names, the password store of the computer, and `ask`, which may ask a person.
    """

    def __init__(
        self,
        given: Mapping[str, str] | None = None,
        ask: Callable[[Login], str | None] | None = None,
    ) -> None:
        self.given = dict(given or {})
        self.ask = ask

    def of(self, login: Login, *, use_saved: bool = True) -> str:
        """Return the password; raises `ServerError` if there is none.

        Without `use_saved`, the password store is left out, to replace what it has.
        """
        password = self.given.get(login.user)
        if password is None and login.password_env:
            password = os.environ.get(login.password_env)
            if not password:
                raise ServerError(
                    f"the environment variable {login.password_env} is not set"
                )
        if password is None and use_saved:
            password = saved_password(login.host, login.user)
        if password is None and self.ask is not None:
            password = self.ask(login)
        if not password:
            raise ServerError(
                "no password is saved for it; add the login again, with its password"
            )
        # The rest of this run needs it again, and nobody wants to type it twice.
        self.given[login.user] = password
        return password


def new_login(
    user: str,
    *,
    host: str | None = None,
    account: str | None = None,
    port: int | None = None,
    security: Security | None = None,
    password_env: str | None = None,
) -> Login:
    """Return a login; the server of a well-known provider follows from the address.

    Raises `ConfigError` when it does not, or the server accepts no passwords.
    """
    server = server_for(user, host, port, security)
    check_password_login(server.host)
    if account is None:
        account = user if "@" in user else f"{user}@{server.host}"
    return Login(
        0, server.host, user, account, server.port, server.security, password_env
    )


def add_login(home: Path, login: Login, passwords: Passwords) -> bool:
    """Log in once, then remember the login; return whether the password was saved.

    A mail home that does not exist yet is made, once the login has worked.
    A password in an environment variable is not saved. Raises `ServerError` when the
    server refuses, and then nothing is remembered.
    """
    check_place(home)
    password = passwords.of(login, use_saved=False)
    with connect(login, passwords):
        pass
    make_home(home)
    with OnlineState(home) as state:
        state.add_login(login)
    if login.password_env:
        return False
    return store_password(login.host, login.user, password)


def remove_login(home: Path, user: str) -> bool:
    """Forget a login and its password; return whether it was known.

    What was downloaded from it stays in the mail home.
    """
    if not OnlineState.exists(home):
        return False
    is_known = False
    with OnlineState(home) as state:
        for login in state.logins():
            if login.user.lower() == user.lower():
                state.remove_login(login)
                forget_password(login.host, login.user)
                is_known = True
    return is_known


def connect(login: Login, passwords: Passwords) -> ImapSession:
    """Log in; raises `ServerError` when the server refuses."""
    try:
        return ImapSession(
            ImapSettings(
                host=login.host,
                user=login.user,
                password=passwords.of(login),
                port=login.port,
                security=_security(login.security),
            )
        )
    except ConfigError as exc:
        raise ServerError(str(exc)) from exc


def _security(name: str) -> Security:
    if name == "starttls":
        return "starttls"
    if name == "none":
        return "none"
    return "ssl"
