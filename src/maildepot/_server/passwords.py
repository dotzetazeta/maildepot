"""Keep passwords and sign-ins in the password store of the computer, with keyring.

That is the Credential Manager on Windows, the Keychain on macOS, and the Secret
Service, such as GNOME Keyring, on Linux. Nothing is kept anywhere else.
"""

from __future__ import annotations

import importlib
import logging
from typing import Any

__all__ = [
    "forget_password",
    "forget_secret",
    "has_store",
    "is_installed",
    "saved_password",
    "saved_secret",
    "store_password",
    "store_secret",
]

logger = logging.getLogger(__name__)

_SERVICE = "maildepot"
# Windows keeps at most 2,560 bytes in one entry, with two for each letter.
_PART_LENGTH = 1000
_MOST_PARTS = 100


def is_installed() -> bool:
    """Return whether keyring is installed."""
    return _keyring() is not None


def has_store() -> bool:
    """Return whether keyring is installed and finds a password store."""
    keyring = _keyring()
    if keyring is None:
        return False
    # Without a store, keyring chooses a backend of priority 0 that only fails.
    return bool(keyring.get_keyring().priority > 0)


def saved_password(host: str, user: str) -> str | None:
    """Return the password kept for a login, or `None`."""
    keyring = _keyring()
    if keyring is None or not has_store():
        return None
    try:
        password = keyring.get_password(_SERVICE, _name(host, user))
    except keyring.errors.KeyringError as exc:
        logger.warning("the password store cannot be read: %s", exc)
        return None
    return str(password) if password else None


def store_password(host: str, user: str, password: str) -> bool:
    """Keep the password of a login; return whether that worked."""
    keyring = _keyring()
    if keyring is None or not has_store():
        return False
    try:
        keyring.set_password(_SERVICE, _name(host, user), password)
    except keyring.errors.KeyringError as exc:
        logger.warning("the password was not saved: %s", exc)
        return False
    return True


def forget_password(host: str, user: str) -> None:
    """Remove the password of a login from the store, if it is there."""
    keyring = _keyring()
    if keyring is None:
        return
    try:
        keyring.delete_password(_SERVICE, _name(host, user))
    except keyring.errors.KeyringError as exc:
        logger.debug("no password removed: %s", exc)


def saved_secret(host: str, user: str) -> str | None:
    """Return the long text that `store_secret` kept for a login, or `None`."""
    parts: list[str] = []
    for number in range(1, _MOST_PARTS + 1):
        part = saved_password(host, _part_of(user, number))
        if part is None:
            break
        parts.append(part)
    return "".join(parts) or None


def store_secret(host: str, user: str, text: str) -> bool:
    """Keep a text that is too long for one entry; return whether that worked."""
    pieces: list[str] = []
    for start in range(0, len(text), _PART_LENGTH):
        pieces.append(text[start : start + _PART_LENGTH])
    if len(pieces) > _MOST_PARTS:
        return False
    # Parts of a longer text from before would be read as the end of this one.
    forget_secret(host, user)
    for number, piece in enumerate(pieces, start=1):
        if not store_password(host, _part_of(user, number), piece):
            return False
    return True


def forget_secret(host: str, user: str) -> None:
    """Remove what `store_secret` kept."""
    for number in range(1, _MOST_PARTS + 1):
        if saved_password(host, _part_of(user, number)) is None:
            return
        forget_password(host, _part_of(user, number))


def _part_of(user: str, number: int) -> str:
    return f"{user} (sign-in, part {number})"


def _name(host: str, user: str) -> str:
    return f"{user} at {host}"


def _keyring() -> Any:
    try:
        keyring = importlib.import_module("keyring")
        importlib.import_module("keyring.errors")
    except ImportError:
        return None
    return keyring
