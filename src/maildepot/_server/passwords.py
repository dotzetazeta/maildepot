"""Keep app passwords in the password store of the computer, with keyring.

That is the Credential Manager on Windows, the Keychain on macOS, and the Secret
Service, such as GNOME Keyring, on Linux. Nothing is kept anywhere else.
"""

from __future__ import annotations

import importlib
import logging
from typing import Any

__all__ = [
    "forget_password",
    "has_store",
    "is_installed",
    "saved_password",
    "store_password",
]

logger = logging.getLogger(__name__)

_SERVICE = "maildepot"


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


def _name(host: str, user: str) -> str:
    return f"{user} at {host}"


def _keyring() -> Any:
    try:
        keyring = importlib.import_module("keyring")
        importlib.import_module("keyring.errors")
    except ImportError:
        return None
    return keyring
