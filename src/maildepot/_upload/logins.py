"""The file of `upload --logins`: which account goes to which login.

It is a CSV file with a header line, as a spreadsheet writes it::

    account,user,password-env
    emma@example.com,emma,EMMA_PASSWORD
    daniel@example.com,daniel,DANIEL_PASSWORD

`password-env` names an environment variable. The file holds no passwords, so
that it can be kept and shared. A line without a variable asks for the password.
"""

from __future__ import annotations

import csv
from collections.abc import Mapping
from collections.abc import Sequence
from dataclasses import dataclass

from maildepot._common.values import full_path
from maildepot._exceptions import ConfigError

__all__ = ["AccountLogin", "read_logins"]

_NEEDED = ("account", "user")
_COLUMNS = (*_NEEDED, "password-env")


@dataclass(frozen=True)
class AccountLogin:
    """One line of the file; `password_env` is empty when none is named."""

    account: str
    user: str
    password_env: str


def read_logins(path: str) -> list[AccountLogin]:
    """Return the lines of the file. Raises `ConfigError` for one that is wrong."""
    try:
        text = full_path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read --logins {path}: {exc}") from exc
    lines = text.splitlines()
    header = lines[0] if lines else ""
    # Excel separates with semicolons where the comma is the decimal sign.
    separator = ";" if ";" in header else ","
    reader = csv.DictReader(lines, delimiter=separator, skipinitialspace=True)
    _check_columns(path, reader.fieldnames or ())
    logins: list[AccountLogin] = []
    for row in reader:
        logins.append(_login(f"{path}, line {reader.line_num}", row))
    if not logins:
        raise ConfigError(f"{path} names no account")
    return logins


def _check_columns(path: str, names: Sequence[str]) -> None:
    found = [name.strip() for name in names]
    for name in found:
        if name not in _COLUMNS:
            raise ConfigError(
                f"{path} has a column {name!r}; use {', '.join(_COLUMNS)}"
                " (a password belongs in an environment variable, not in this file)"
            )
    for name in _NEEDED:
        if name not in found:
            raise ConfigError(
                f"{path} has no column {name!r}; its first line must be"
                f" {','.join(_COLUMNS)}"
            )


def _login(place: str, row: Mapping[str | None, object]) -> AccountLogin:
    values: dict[str, str] = {}
    for name, value in row.items():
        if name is None:
            raise ConfigError(f"{place}: more values than columns")
        values[name.strip()] = str(value or "").strip()
    for name in _NEEDED:
        if not values[name]:
            raise ConfigError(f"{place}: no {name}")
    return AccountLogin(
        account=values["account"],
        user=values["user"],
        password_env=values.get("password-env", ""),
    )
