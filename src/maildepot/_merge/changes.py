"""Notice what was done to a mail home since the last merge, and accept it.

A mail program that opens the mail home adds mail to it, and files are moved or
deleted. A merge that went on regardless could cut new mail off, or leave out
mail as a duplicate of an email that is no longer there. `find_changes` names
the files that are not as the last merge left them, and `accept_changes` makes
the state describe the mail home as it is.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from maildepot._merge.state import FileRecord
from maildepot._merge.state import Fingerprint
from maildepot._merge.state import MergeState
from maildepot._messages.duplicates import MessageSummary
from maildepot._messages.duplicates import summarize
from maildepot._messages.mbox import iter_mbox

__all__ = [
    "KEY_SEPARATOR",
    "UNDATED_FOLDER",
    "TreeChange",
    "TreeLayout",
    "accept_changes",
    "adopt_file",
    "changes_text",
    "find_changes",
    "scope_key",
    "year_name",
]

# Between the account and the folder names in the keys of files and scopes.
KEY_SEPARATOR = "\x1f"
UNDATED_FOLDER = "undated"
_SHOWN_CHANGES = 5


@dataclass(frozen=True)
class TreeLayout:
    """The options of a tree that decide what a file and a scope stand for."""

    scope: str
    split_by_year: bool
    fallback_charset: str | None = None


@dataclass(frozen=True)
class TreeChange:
    """A mail file that is not as the last merge left it.

    `size` is its size now, or `None` if it is gone.
    """

    record: FileRecord
    size: int | None

    @property
    def text(self) -> str:
        """What is different, in a few words."""
        if self.size is None:
            return f"{self.record.path} (gone)"
        difference = self.size - self.record.size
        if difference > 0:
            return f"{self.record.path} ({difference:,} bytes longer)"
        return f"{self.record.path} ({-difference:,} bytes shorter)"


def find_changes(
    root: Path, state: MergeState, *, was_interrupted: bool
) -> list[TreeChange]:
    """Return the mail files of the mail home that somebody changed.

    After an interrupted run a file may be longer than recorded without
    anybody having touched it.
    """
    changes: list[TreeChange] = []
    for record in state.files():
        if record.key is None:
            continue
        path = root / record.path
        if not path.is_file():
            if record.size:
                changes.append(TreeChange(record, None))
            continue
        size = path.stat().st_size
        if size < record.size or (size > record.size and not was_interrupted):
            changes.append(TreeChange(record, size))
    return changes


def changes_text(changes: Sequence[TreeChange]) -> str:
    """Return the changed files in one line."""
    shown: list[str] = []
    for change in changes[:_SHOWN_CHANGES]:
        shown.append(change.text)
    text = ", ".join(shown)
    if len(changes) > _SHOWN_CHANGES:
        text += f" and {len(changes) - _SHOWN_CHANGES:,} more"
    return text


def accept_changes(
    root: Path,
    state: MergeState,
    layout: TreeLayout,
    changes: Sequence[TreeChange],
    *,
    dry_run: bool,
) -> None:
    """Record the mail home as it is now: the changed files are read again.

    Mail that is no longer in the mail home is forgotten, so that a source that
    holds it adds it again; mail that is new in the mail home counts as merged.
    """
    affected: set[str] = set()
    changed: set[str] = set()
    for change in changes:
        path = root / change.record.path
        affected.add(_scope_of(change.record, layout))
        changed.add(change.record.path)
        if change.size is None:
            state.forget_file(change.record.path)
        elif not dry_run:
            _end_with_blank_line(path)
    contents: dict[str, _ScopeContent] = {}
    for scope in affected:
        contents[scope] = _ScopeContent()
    folders: dict[str, dict[str, tuple[int, int]]] = {}
    for change in changes:
        folders.setdefault(_folder_key(change.record, layout), {})
    for record in _files_of_scopes(state, layout, affected):
        content = contents[_scope_of(record, layout)]
        years = folders.get(_folder_key(record, layout))
        count = _read_file(root, record, layout, content, years)
        if record.path in changed:
            size = (root / record.path).stat().st_size
            state.save_file(
                FileRecord(record.path, record.key, record.part, size, count)
            )
    for scope, content in contents.items():
        _update_fingerprints(state, scope, content)
    names = state.names()
    for key, years in folders.items():
        account, folder = _display_name(key, names)
        state.set_folder_stats(account, folder, years)
    state.commit()


def _files_of_scopes(
    state: MergeState, layout: TreeLayout, scopes: set[str]
) -> list[FileRecord]:
    found: list[FileRecord] = []
    for record in state.files():
        if record.key is not None and _scope_of(record, layout) in scopes:
            found.append(record)
    return found


def adopt_file(path: Path, record: FileRecord) -> None:
    """Fill the record of a mail file that a merge did not write."""
    _end_with_blank_line(path)
    record.size = path.stat().st_size
    with path.open("rb") as stream:
        for _message in iter_mbox(stream):
            record.messages += 1


def scope_key(scope: str, account: str, folder: Iterable[str]) -> str:
    """Return the scope duplicates are looked for in, for one account and folder."""
    if scope == "all":
        return ""
    if scope == "account":
        return account.lower()
    parts: list[str] = [account.lower()]
    for name in folder:
        parts.append(name.lower())
    return KEY_SEPARATOR.join(parts)


def year_name(timestamp: float | None) -> str:
    """Return the year of a message, or `undated`."""
    if timestamp is None:
        return UNDATED_FOLDER
    try:
        return str(time.gmtime(timestamp).tm_year)
    except (OverflowError, OSError, ValueError):
        return UNDATED_FOLDER


@dataclass
class _ScopeContent:
    """The messages the files of one scope hold, by fingerprint."""

    found: dict[bytes, Fingerprint] = field(default_factory=dict)

    def add(
        self, account: str, location: str, number: int, summary: MessageSummary
    ) -> None:
        known = self.found.get(summary.fingerprint)
        if known is None or summary.text_length > known[5]:
            self.found[summary.fingerprint] = (
                "",
                summary.fingerprint,
                account,
                location,
                number,
                summary.text_length,
            )


def _read_file(
    root: Path,
    record: FileRecord,
    layout: TreeLayout,
    content: _ScopeContent,
    years: dict[str, tuple[int, int]] | None,
) -> int:
    """Add the messages of a file to `content` and `years`; return how many."""
    path = root / record.path
    account = (record.key or "").split(KEY_SEPARATOR)[0]
    count = 0
    with path.open("rb") as stream:
        for number, message in enumerate(iter_mbox(stream), start=1):
            summary = summarize(message.data, fallback_charset=layout.fallback_charset)
            content.add(account, path.as_posix(), number, summary)
            count = number
            if years is not None:
                year = year_name(summary.timestamp)
                messages, size = years.get(year, (0, 0))
                years[year] = (messages + 1, size + len(message.data))
    return count


def _update_fingerprints(state: MergeState, scope: str, content: _ScopeContent) -> None:
    gone: list[tuple[str, bytes]] = []
    sources: set[str] = set()
    known: set[bytes] = set()
    for (stored_scope, digest), location in state.fingerprints_in(scope).items():
        if digest in content.found:
            known.add(digest)
        else:
            gone.append((stored_scope, digest))
            sources.add(location)
    state.forget_fingerprints(gone)
    state.read_again(sorted(sources))
    fresh: list[Fingerprint] = []
    for digest, row in content.found.items():
        if digest not in known:
            fresh.append((scope, *row[1:]))
    state.add_fingerprints(fresh)


def _folder_key(record: FileRecord, layout: TreeLayout) -> str:
    """Return the key of the folder a file belongs to, without its year."""
    parts = (record.key or "").split(KEY_SEPARATOR)
    if layout.split_by_year:
        parts = parts[:-1]
    return KEY_SEPARATOR.join(parts)


def _scope_of(record: FileRecord, layout: TreeLayout) -> str:
    account, *folder = _folder_key(record, layout).split(KEY_SEPARATOR)
    return scope_key(layout.scope, account, folder)


def _display_name(key: str, names: dict[str, str]) -> tuple[str, str]:
    """Return the account and folder of a folder key as they are spelled."""
    spelled: list[str] = []
    prefix = ""
    for part in key.split(KEY_SEPARATOR):
        prefix = f"{prefix}{KEY_SEPARATOR}{part}" if prefix else part
        spelled.append(names.get(prefix, part))
    return spelled[0], "/".join(spelled[1:])


def _end_with_blank_line(path: Path) -> None:
    """Make sure that a message can be added after the last one."""
    with path.open("r+b") as handle:
        size = handle.seek(0, 2)
        handle.seek(max(0, size - 4))
        tail = handle.read()
        if not tail or tail.endswith((b"\n\n", b"\n\r\n")):
            return
        handle.seek(0, 2)
        handle.write(b"\n" if tail.endswith(b"\n") else b"\n\n")
