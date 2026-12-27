"""The places and online accounts that an update looks at."""

from __future__ import annotations

from pathlib import Path

from maildepot._common.values import PathLike
from maildepot._common.values import full_path
from maildepot._exceptions import ConfigError
from maildepot._merge.places import add_search
from maildepot._merge.places import home_state
from maildepot._merge.places import make_home
from maildepot._merge.places import remove_path
from maildepot._merge.places import searches_of
from maildepot._scan.search import MailSearch
from maildepot._update.online_state import Login
from maildepot._update.online_state import OnlineState

__all__ = ["add_source", "list_sources", "remove_source"]


def add_source(home: Path, path: PathLike) -> None:
    """Look at this directory or file too from now on; it must exist.

    A mail home that does not exist yet is made.
    """
    place = full_path(path)
    if not place.exists():
        raise FileNotFoundError(f"no such directory or file: {path}")
    if place == home or home in place.parents:
        raise ConfigError(f"{path} is in the mail home itself")
    make_home(home)
    with home_state(home) as state:
        add_search(state, MailSearch((place.as_posix(),)))


def remove_source(home: Path, path: PathLike) -> bool:
    """No longer look at this place; return whether it was one."""
    place = full_path(path).as_posix()
    with home_state(home) as state:
        return remove_path(state, place)


def list_sources(home: Path) -> tuple[list[str], list[Login]]:
    """Return the places and the online accounts of a mail home."""
    paths: list[str] = []
    with home_state(home) as state:
        for search in searches_of(state):
            paths.extend(search.paths)
    logins: list[Login] = []
    if OnlineState.exists(home):
        with OnlineState(home) as online:
            logins = online.logins()
    return paths, logins
