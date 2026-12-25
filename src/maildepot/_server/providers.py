"""The mail server that belongs to an address, and what is special about it."""

from __future__ import annotations

from maildepot._exceptions import ConfigError

__all__ = ["GOOGLE_HOST", "check_password_login", "daily_limit", "host_for"]

GOOGLE_HOST = "imap.gmail.com"
APPLE_HOST = "imap.mail.me.com"
_HOSTS = {
    "gmail.com": GOOGLE_HOST,
    "googlemail.com": GOOGLE_HOST,
    "icloud.com": APPLE_HOST,
    "me.com": APPLE_HOST,
    "mac.com": APPLE_HOST,
    "fastmail.com": "imap.fastmail.com",
    "yandex.com": "imap.yandex.com",
}
_MICROSOFT = ("office365.com", "outlook.com", "hotmail.com", "live.com")
# Google Workspace stops an account for up to a day after 2,500 MB in one day; for
# personal accounts Google names no number. This stays below it.
_GOOGLE_DAILY_LIMIT = 2_000_000_000


def host_for(user: str) -> str:
    """Return the IMAP server for an address of a well-known provider.

    Raises `ConfigError` when the address does not tell.
    """
    domain = user.rpartition("@")[2].lower()
    if domain.endswith(_MICROSOFT):
        check_password_login(domain)
    host = _HOSTS.get(domain)
    if host is None:
        raise ConfigError(f"the server for {user} is not known; name it (--imap HOST)")
    return host


def check_password_login(host: str) -> None:
    """Raise `ConfigError` for a server that accepts no passwords."""
    if host.lower().endswith(_MICROSOFT):
        raise ConfigError(
            "Microsoft 365 and Outlook.com accept no passwords, and update cannot sign"
            " in to Microsoft yet; only upload can"
        )


def daily_limit(host: str) -> int | None:
    """Return how many bytes to download from a server in a day, if it has a limit."""
    if host.lower() == GOOGLE_HOST:
        return _GOOGLE_DAILY_LIMIT
    return None
