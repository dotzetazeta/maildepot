"""The mail server that belongs to an address, and what is special about it."""

from __future__ import annotations

import re
from dataclasses import dataclass

from maildepot._exceptions import ConfigError
from maildepot._server.imap import Security

__all__ = [
    "GOOGLE_HOST",
    "MICROSOFT_HOST",
    "Server",
    "check_password_login",
    "daily_limit",
    "server_for",
]


@dataclass(frozen=True)
class Server:
    """An IMAP server; without a `port`, it is the usual one of `security`."""

    host: str
    port: int | None = None
    security: Security = "ssl"


GOOGLE_HOST = "imap.gmail.com"
MICROSOFT_HOST = "outlook.office365.com"
_GOOGLE = Server(GOOGLE_HOST)
_APPLE = Server("imap.mail.me.com")
_MICROSOFT = Server(MICROSOFT_HOST)
_YAHOO = Server("imap.mail.yahoo.com")
_YANDEX = Server("imap.yandex.com")
# Proton Mail has no server for others. Its program Bridge is one on this computer.
_PROTON = Server("127.0.0.1", 1143, "starttls")
# The domains of an address, each as a pattern for the whole domain.
_PROVIDERS = (
    (r"(gmail|googlemail)\.com", _GOOGLE),
    (r"(icloud|me|mac)\.com", _APPLE),
    (r"(outlook|hotmail|live)\.(com|[a-z]{2}|(com|co)\.[a-z]{2})", _MICROSOFT),
    (r"msn\.com", _MICROSOFT),
    # Yahoo Japan is another company, with other servers.
    (r"(?!yahoo\.co\.jp$)yahoo\.(com|[a-z]{2}|(com|co)\.[a-z]{2})", _YAHOO),
    (r"(ymail|rocketmail|myyahoo)\.com", _YAHOO),
    (r"aol\.com", Server("imap.aol.com")),
    (r"(proton\.me|protonmail\.com|protonmail\.ch|pm\.me)", _PROTON),
    (r"(yandex\.(com|ru|by|kz|uz|com\.tr)|ya\.ru|narod\.ru)", _YANDEX),
    (r"fastmail\.(com|fm)", Server("imap.fastmail.com")),
)
_MICROSOFT_HOST = re.compile(r"(.+\.)?(office365|outlook|hotmail|live)\.com")
# Google Workspace stops an account for up to a day after 2,500 MB in one day; for
# personal accounts Google names no number. This stays below it.
_GOOGLE_DAILY_LIMIT = 2_000_000_000


def server_for(
    user: str,
    host: str | None = None,
    port: int | None = None,
    security: Security | None = None,
) -> Server:
    """Return the server of a login; what is `None` follows from the address `user`.

    Raises `ConfigError` when the address is not one of a well-known provider.
    """
    known = Server(host) if host else _provider_of(user)
    if security is not None and security != known.security:
        # The port that is known belongs to the other kind of connection.
        return Server(known.host, port, security)
    return Server(known.host, port or known.port, known.security)


def _provider_of(user: str) -> Server:
    domain = user.strip().rpartition("@")[2].lower()
    for pattern, server in _PROVIDERS:
        if "@" in user and re.fullmatch(pattern, domain):
            return server
    raise ConfigError(
        f"the server for {user} is not known; name it (--imap HOST, in Python host=)."
        f" Google Workspace has {_GOOGLE.host}, Microsoft 365 {_MICROSOFT.host}"
    )


def check_password_login(host: str) -> None:
    """Raise `ConfigError` for a server that accepts no passwords."""
    if _MICROSOFT_HOST.fullmatch(host.lower()):
        raise ConfigError(
            "Microsoft 365 and Outlook.com accept no passwords; sign in with --oauth2"
            " microsoft --oauth2-client-id ID, in Python with token=MicrosoftLogin(ID)"
            " (see docs/online.md)"
        )


def daily_limit(host: str) -> int | None:
    """Return how many bytes to download from a server in a day, if it has a limit."""
    if host.lower() == GOOGLE_HOST:
        return _GOOGLE_DAILY_LIMIT
    return None
