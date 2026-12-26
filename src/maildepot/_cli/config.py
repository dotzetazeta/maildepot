"""Read default options from a `maildepot.toml` file.

A configuration file holds one table per command, with the long option names
of that command as keys, and a `common` table for the options every command
shares::

    [common]
    account-map = "D:/Mail/accounts.json"
    fallback-charset = "cp1254"

    [merge]
    sources = ["D:/Backups", "E:/Old"]
    to = "F:/Mail"
    split-by-year = true
    include = "contacts,calendar"

`mailhome` is the mail home, for every command that has one::

    [common]
    mailhome = "E:/MailHome"

Options given on the command line win over the file.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from maildepot._exceptions import ConfigError

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

__all__ = [
    "COMMON_SECTION",
    "CONFIG_FILE_NAME",
    "MAIL_HOME_KEY",
    "MAIL_HOME_OPTIONS",
    "SEVERAL_MEANINGS",
    "choose_form",
    "find_config",
    "load_config",
    "place_mail_home",
]

CONFIG_FILE_NAME = "maildepot.toml"
COMMON_SECTION = "common"
MAIL_HOME_KEY = "mailhome"
# The option that takes the mail home in each command; `scan` has none.
MAIL_HOME_OPTIONS = {
    "merge": "to",
    "update": "tree",
    "find": "sources",
    "free-space": "tree",
    "index": "sources",
    "missing": "from",
    "summary": "sources",
    "upload": "tree",
    "verify": "tree",
}
# Keys that mean one thing in one command and something else in another, so that they
# belong in the table of a command: `max-size` is that of a file for `merge`, and that
# of an email for `find`.
SEVERAL_MEANINGS = frozenset(
    {
        "account",
        "folder",
        "from",
        "imap",
        "limit",
        "max_size",
        "min_size",
        "password_env",
        "port",
        "security",
        "to",
        "tree",
    }
)
# These search either their sources or an index.
_INDEX_READERS = ("find", "summary")


def find_config(explicit: str | os.PathLike[str] | None) -> Path | None:
    """Return the configuration file to use, or `None`.

    That is `explicit` when given, which must exist, else `maildepot.toml` in
    the current directory when there is one. Raises `ConfigError` when an
    explicit file is missing.
    """
    if explicit is not None:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise ConfigError(f"configuration file not found: {path}")
        return path
    default = Path.cwd() / CONFIG_FILE_NAME
    if default.is_file():
        return default
    return None


def load_config(path: str | os.PathLike[str]) -> dict[str, dict[str, object]]:
    """Return the tables of a configuration file, keys with `-` as `_`.

    Raises `ConfigError` when the file is not valid TOML or a top-level value
    is not a table.
    """
    try:
        with Path(path).open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    sections: dict[str, dict[str, object]] = {}
    for name, table in data.items():
        if not isinstance(table, Mapping):
            raise ConfigError(f"{path}: {name!r} must be a table, such as [{name}]")
        values: dict[str, object] = {}
        for key, value in table.items():
            values[str(key).replace("-", "_")] = value
        sections[str(name)] = values
    return sections


def place_mail_home(
    command: str, common: Mapping[str, object], section: Mapping[str, object]
) -> tuple[dict[str, object], dict[str, object]]:
    """Return both tables with `mailhome` as the option that the command has for it.

    What the table of the command says about where to look wins over `common`. In
    `common`, `mailhome` wins over `sources`, which are the old mail then, and `index`
    wins over both. Raises `ConfigError` when one table names two places.
    """
    shared = dict(common)
    own = dict(section)
    option = MAIL_HOME_OPTIONS.get(command)
    if option is None:
        shared.pop(MAIL_HOME_KEY, None)
        return shared, own
    if MAIL_HOME_KEY in shared:
        shared[option] = _mail_home(shared.pop(MAIL_HOME_KEY))
    rivals = [option]
    if command in _INDEX_READERS:
        rivals.append("index")
        if "index" in shared:
            shared.pop(option, None)
    if MAIL_HOME_KEY in own:
        for name in rivals:
            if name in own:
                raise ConfigError(
                    f"[{command}] has both {MAIL_HOME_KEY} and {name}; keep one of them"
                )
        own[option] = _mail_home(own.pop(MAIL_HOME_KEY))
    for name in rivals:
        if name in own:
            for other in rivals:
                shared.pop(other, None)
            break
    return shared, own


def choose_form(
    command: str, common: Mapping[str, object], section: Mapping[str, object]
) -> dict[str, object]:
    """Return `common` without the output form that the table of a command replaces.

    A list is printed as CSV or as JSON, so `csv` of the command takes back `json` of
    `common`, and the other way round. Raises `ConfigError` when a table has both.
    """
    for name, table in ((COMMON_SECTION, common), (command, section)):
        if table.get("csv") is True and table.get("json") is True:
            raise ConfigError(f"[{name}] has both csv and json; keep one of them")
    shared = dict(common)
    if section.get("csv") is True:
        shared.pop("json", None)
    if section.get("json") is True:
        shared.pop("csv", None)
    return shared


def _mail_home(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{MAIL_HOME_KEY} must be one path, not {value!r}")
    return value
