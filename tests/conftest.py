"""Fixtures shared by the tests."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from fake_mail_server import MailServer
from fake_mail_server import running_server
from helpers import FakePff
from maildepot._outlook import pst as pst_module
from maildepot._server import passwords
from maildepot._server import reading


@pytest.fixture
def fake_pff(monkeypatch: pytest.MonkeyPatch) -> FakePff:
    """Read PST files from fake folder trees instead of with libpff."""
    fake = FakePff()
    monkeypatch.setattr(pst_module, "pypff", fake)
    return fake


@pytest.fixture
def mail_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[MailServer]:
    """Run a mail server, and reconnect to it without waiting."""
    monkeypatch.setattr(reading, "time", _NoPause())
    with running_server() as server:
        yield server


@pytest.fixture(autouse=True)
def keyring_store(monkeypatch: pytest.MonkeyPatch) -> FakeKeyring:
    """Keep tests away from the password store of the computer."""
    store = FakeKeyring()
    monkeypatch.setattr(passwords, "_keyring", lambda: store)
    return store


class _NoPause:
    def sleep(self, _seconds: float) -> None:
        return


class FakeKeyring:
    """The part of keyring that maildepot uses; `priority` 0 means no store."""

    class errors:
        class KeyringError(Exception):
            """What keyring raises when the store refuses."""

    def __init__(self) -> None:
        self.saved: dict[str, str] = {}
        self.priority = 5.0
        self.is_locked = False

    def get_keyring(self) -> FakeKeyring:
        return self

    def get_password(self, _service: str, name: str) -> str | None:
        self._check()
        return self.saved.get(name)

    def set_password(self, _service: str, name: str, password: str) -> None:
        self._check()
        self.saved[name] = password

    def delete_password(self, _service: str, name: str) -> None:
        self._check()
        if name not in self.saved:
            raise self.errors.KeyringError("not found")
        del self.saved[name]

    def _check(self) -> None:
        if self.is_locked:
            raise self.errors.KeyringError("the store is locked")
