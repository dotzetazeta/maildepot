"""Let `MailData`, `MailHome` and `MailLite` take their options from `maildepot.toml`.

The file is read only when a script asks for it with `config=`, and it is read by the
command line, so that an option means the same in both.
"""

from __future__ import annotations

import functools
import inspect
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any
from typing import Protocol
from typing import TypeVar

from maildepot._common.values import PathLike

__all__ = ["FileOptions", "takes_config", "uses_config"]

_Function = TypeVar("_Function", bound=Callable[..., Any])

# What the command line calls differently from the arguments in Python.
_NAMES = {
    "account_map": "accounts",
    "accounts": "account",
    "attachment_names": "attachment",
    "bodies": "body",
    "destination": "to",
    "folders": "folder",
    "index": "path",
    "kind": "kinds",
    "people": "person",
    "recipients": "to",
    "senders": "sender",
    "subjects": "subject",
    "texts": "text",
    "tree": "path",
}
# Flags that say the opposite of the argument in Python.
_OPPOSITES = {
    "all": "unique",
    "local_only": "online",
    "no_archives": "archives",
    "no_dedup": "dedup",
    "no_gmail_labels": "gmail_labels",
}


class FileOptions:
    """The options in one configuration file, as arguments for Python."""

    def __init__(self, path: PathLike) -> None:
        # Imported here because the command line is built on the objects.
        from maildepot._cli.config import find_config
        from maildepot._cli.config import load_config

        self.path = find_config(path) or Path(path)
        self._tables = load_config(self.path)

    def arguments(self, command: str, *, common_only: bool = False) -> dict[str, Any]:
        """Return the options of a command that the file sets, by argument name.

        With `common_only`, the table of the command itself is left out. Raises
        `ConfigError` for an option that does not exist or a value that is not valid.
        """
        from maildepot._cli.entry import option_values

        arguments: dict[str, Any] = {}
        values = option_values(self._tables, command, common_only=common_only)
        for name, value in values.items():
            if value is None or value == []:
                continue
            if name in _OPPOSITES:
                arguments[_OPPOSITES[name]] = not value
            else:
                arguments[_NAMES.get(name, name)] = value
        return arguments


class _Configured(Protocol):
    """An object that remembers the file it was made with."""

    _config: FileOptions | None


def takes_config(
    command: str, *, common_only: bool = False
) -> Callable[[_Function], _Function]:
    """Let `__init__` fill arguments that were not given from the file `config`."""

    def decorate(function: _Function) -> _Function:
        @functools.wraps(function)
        def init(self: _Configured, *args: object, **given: object) -> None:
            path = given.get("config")
            if isinstance(path, (str, os.PathLike)):
                options = FileOptions(path)
                self._config = options
                found = options.arguments(command, common_only=common_only)
                given = _fill(function, (self, *args), given, found)
            function(self, *args, **given)

        return init  # type: ignore[return-value]

    return decorate


def uses_config(command: str) -> Callable[[_Function], _Function]:
    """Let a method fill arguments that were not given from the file of its object."""

    def decorate(function: _Function) -> _Function:
        @functools.wraps(function)
        def call(self: _Configured, *args: object, **given: object) -> object:
            if self._config is not None:
                found = self._config.arguments(command)
                given = _fill(function, (self, *args), given, found)
            return function(self, *args, **given)

        return call  # type: ignore[return-value]

    return decorate


def _fill(
    function: Callable[..., Any],
    args: tuple[object, ...],
    given: dict[str, object],
    found: dict[str, object],
) -> dict[str, object]:
    """Return `given` with what `found` has for the arguments that are missing."""
    signature = inspect.signature(function)
    taken = signature.bind_partial(*args, **given).arguments
    filled = dict(given)
    for name, value in found.items():
        if name in signature.parameters and name not in taken:
            filled[name] = value
    return filled
