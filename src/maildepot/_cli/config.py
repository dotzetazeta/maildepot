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

Options given on the command line win over the file.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from maildepot._common.values import full_path
from maildepot._exceptions import ConfigError

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

__all__ = [
    "COMMON_SECTION",
    "CONFIG_FILE_NAME",
    "SEVERAL_MEANINGS",
    "find_config",
    "load_config",
    "without_rivals",
]

CONFIG_FILE_NAME = "maildepot.toml"
COMMON_SECTION = "common"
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
        path = full_path(explicit)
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
        with full_path(path).open("rb") as handle:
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


def without_rivals(
    command: str, common: Mapping[str, object], section: Mapping[str, object]
) -> dict[str, object]:
    """Return `common` without what the table of a command replaces by another key.

    A list is printed as CSV or as JSON, so `csv` of the command takes back `json` of
    `common`, and the other way round. In the same way, `find` and `summary` have
    either `sources` or an `index`. Raises `ConfigError` when a table has both forms.
    """
    for name, table in ((COMMON_SECTION, common), (command, section)):
        if table.get("csv") is True and table.get("json") is True:
            raise ConfigError(f"[{name}] has both csv and json; keep one of them")
    pairs = [("csv", "json"), ("json", "csv")]
    if command in _INDEX_READERS:
        pairs += [("sources", "index"), ("index", "sources")]
    shared = dict(common)
    for key, rival in pairs:
        if section.get(key):
            shared.pop(rival, None)
    return shared
