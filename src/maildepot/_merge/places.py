"""Remember where the mail of a mail home came from, and how it was merged.

`maildepot update` looks at the same places again, with the same choice of files and
the same options. Merges of 2.2 and earlier did not note the places; for such a mail
home, the mail files themselves are known.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from maildepot._common.values import PathLike
from maildepot._common.values import full_path
from maildepot._exceptions import DestinationError
from maildepot._merge.options import STRUCTURAL_OPTIONS
from maildepot._merge.options import MergeOptions
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._merge.state import STATE_FILE_NAME
from maildepot._merge.state import MergeState
from maildepot._messages.folder_names import register_folder_names
from maildepot._messages.folder_names import registered_folder_names
from maildepot._scan.mailbox import MailboxKind
from maildepot._scan.search import MailSearch
from maildepot._scan.tree import home_of

__all__ = [
    "add_search",
    "check_place",
    "home_state",
    "known_files",
    "make_home",
    "options_of",
    "remember_merge",
    "remove_path",
    "searches_of",
]

# Options of a merge that an update uses again although a merge may change them.
_RUN_OPTIONS = ("name_by_address", "merge_aliases", "fallback_charset", "csv_encoding")


def home_state(home: PathLike) -> MergeState:
    """Open the state of a mail home; raises `DestinationError` if it is none."""
    root = full_path(home)
    path = root / STATE_DIR_NAME / STATE_FILE_NAME
    if not path.is_file():
        raise DestinationError(
            f"no mail home at {root}; a merge makes one, or the first online account or"
            " source that is added to it"
        )
    return MergeState(path)


def check_place(home: PathLike) -> None:
    """Raise `DestinationError` if there is something else than a mail home."""
    root = full_path(home)
    if not root.exists():
        return
    if not root.is_dir():
        raise DestinationError(f"destination is a file: {root}")
    if (root / STATE_DIR_NAME / STATE_FILE_NAME).is_file():
        return
    for entry in root.iterdir():
        # maildepot's own directory may be there first, as with an index file in it.
        if entry.name != STATE_DIR_NAME:
            raise DestinationError(
                f"destination is not empty and holds no mail home: {root}"
            )


def make_home(home: PathLike) -> None:
    """Make an empty mail home, unless there is one.

    It has no options yet: the first merge or update sets them.
    """
    root = full_path(home)
    check_place(root)
    path = root / STATE_DIR_NAME / STATE_FILE_NAME
    if path.is_file():
        return
    outer = home_of(root.parent)
    if outer is not None:
        raise DestinationError(f"{root} is in another mail home, {outer}")
    with MergeState(path) as state:
        state.commit()


def remember_merge(home: PathLike, search: MailSearch, options: MergeOptions) -> None:
    """Note where a merge looked for mail files, and its options."""
    with home_state(home) as state:
        _add(state, search)
        kept = state.run_options()
        include = set(options.include)
        include.update(_texts(kept.get("include")))
        kept["include"] = sorted(include)
        kept["folder_names"] = registered_folder_names()
        for name in _RUN_OPTIONS:
            kept[name] = getattr(options, name)
        state.set_run_options(kept)
        state.commit()


def add_search(state: MergeState, search: MailSearch) -> None:
    """Add places to look at; ones that are known already stay as they are."""
    known: set[str] = set()
    for other in searches_of(state):
        known.update(other.paths)
    paths = tuple(path for path in search.paths if path not in known)
    if paths:
        # The known ones come first, so their files keep the names they have.
        _save(state, [*searches_of(state), MailSearch(paths)])
        state.commit()


def remove_path(state: MergeState, path: str) -> bool:
    """Forget one place; return whether it was known."""
    kept: list[MailSearch] = []
    is_known = False
    for search in searches_of(state):
        paths = tuple(other for other in search.paths if other != path)
        is_known = is_known or paths != search.paths
        kept.append(_with_paths(search, paths))
    if is_known:
        _save(state, kept)
        state.commit()
    return is_known


def searches_of(state: MergeState) -> list[MailSearch]:
    """Return the places that merges into this mail home looked at.

    When merges did not note them, these are the mail files that they read.
    """
    if not state.has_searches():
        files = known_files(state)
        return [files] if files.paths else []
    searches: list[MailSearch] = []
    for text in state.searches():
        searches.append(MailSearch.from_text(text))
    return searches


def known_files(state: MergeState) -> MailSearch:
    """Return the mail files merged so far as places to look at again."""
    paths: dict[str, None] = {}
    accounts: dict[str, str] = {}
    for record in state.sources():
        source = record.source
        if source.kind is MailboxKind.UNKNOWN:
            continue
        paths[source.path] = None
        if source.named:
            accounts[_literal(source.location)] = source.account
    return MailSearch(tuple(paths), accounts=tuple(accounts.items()))


def options_of(
    state: MergeState, *, workers: int = 1, fallback_charset: str | None = None
) -> MergeOptions:
    """Return the options to merge more mail into this mail home with.

    A `fallback_charset` takes the place of the one that was used before.
    """
    values: dict[str, Any] = {}
    for name, value in (state.options() or {}).items():
        if name in STRUCTURAL_OPTIONS:
            values[name] = frozenset(_texts(value)) if name == "collapse" else value
    kept = state.run_options()
    for name in _RUN_OPTIONS:
        if name in kept:
            values[name] = kept[name]
    if fallback_charset is not None:
        values["fallback_charset"] = fallback_charset
    names = kept.get("folder_names")
    if isinstance(names, dict):
        register_folder_names(names)
    include = frozenset(_texts(kept.get("include")))
    return MergeOptions(include=include, workers=workers, **values)


def _add(state: MergeState, search: MailSearch) -> None:
    """Add a search; its paths are no longer looked at the way they were before."""
    kept: list[MailSearch] = []
    for other in searches_of(state):
        paths = tuple(path for path in other.paths if not _covers(search, path))
        kept.append(_with_paths(other, paths))
    _save(state, [*kept, search])


def _save(state: MergeState, searches: Iterable[MailSearch]) -> None:
    texts: list[str] = []
    for search in searches:
        if search.paths:
            texts.append(search.to_text())
    state.set_searches(texts)
    state.set_run_options({**state.run_options(), "searches": "noted"})


def _covers(search: MailSearch, path: str) -> bool:
    """Return whether a search looks at `path`, itself or in a directory above it."""
    for place in search.paths:
        if path == place or path.startswith(f"{place.rstrip('/')}/"):
            return True
    return False


def _with_paths(search: MailSearch, paths: tuple[str, ...]) -> MailSearch:
    return MailSearch(
        paths=paths,
        kinds=search.kinds,
        min_size=search.min_size,
        exclude=search.exclude,
        archives=search.archives,
        accounts=search.accounts,
    )


def _literal(path: str) -> str:
    """Return a pattern that matches only `path`."""
    return path.replace("[", "[[]").replace("*", "[*]").replace("?", "[?]")


def _texts(value: object) -> list[str]:
    texts: list[str] = []
    if isinstance(value, list):
        for item in value:
            texts.append(str(item))
    return texts
