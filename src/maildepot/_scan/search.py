"""Where to look for mail files, and with which choice, kept as a text."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from dataclasses import replace
from pathlib import Path

from crawler.archives import ExtractionLimits
from crawler.tools import ProgressMeter

from maildepot._scan.choice import choose_sources
from maildepot._scan.copies import mark_copies
from maildepot._scan.find import find_sources
from maildepot._scan.limits import ARCHIVE_LIMITS
from maildepot._scan.mailbox import AccountMap
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.tree import REPORT_DIR_NAME
from maildepot._scan.tree import STATE_FILE_NAME
from maildepot._scan.tree import with_whole_folders

__all__ = ["FoundFiles", "MailSearch", "find_mail_files"]


@dataclass(frozen=True)
class MailSearch:
    """Some places to look for mail files, and which files to take there.

    `paths` are absolute. `accounts` maps path patterns to account names, in
    their order (see `AccountMap`).
    """

    paths: tuple[str, ...]
    kinds: tuple[str, ...] = ()
    min_size: int | None = None
    exclude: tuple[str, ...] = ()
    archives: bool = True
    accounts: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_text(cls, text: str) -> MailSearch:
        """Return the search that `to_text` wrote."""
        loaded = json.loads(text)
        accounts: list[tuple[str, str]] = []
        for pattern, account in loaded["accounts"]:
            accounts.append((pattern, account))
        return cls(
            paths=tuple(loaded["paths"]),
            kinds=tuple(loaded["kinds"]),
            min_size=loaded["min_size"],
            exclude=tuple(loaded["exclude"]),
            archives=loaded["archives"],
            accounts=tuple(accounts),
        )

    def to_text(self) -> str:
        """Return the search as JSON; the same search gives the same text."""
        return json.dumps(
            {
                "paths": self.paths,
                "kinds": self.kinds,
                "min_size": self.min_size,
                "exclude": self.exclude,
                "archives": self.archives,
                "accounts": self.accounts,
            },
            ensure_ascii=False,
            sort_keys=True,
        )


@dataclass
class FoundFiles:
    """The mail files found, and the archives that were not looked into."""

    sources: list[Mailbox] = field(default_factory=list)
    not_opened: list[str] = field(default_factory=list)


def find_mail_files(
    searches: Sequence[MailSearch],
    *,
    limits: ExtractionLimits = ARCHIVE_LIMITS,
    show_progress: bool = False,
) -> FoundFiles:
    """Return the mail files of all `searches`, each once, with copies marked."""
    found = FoundFiles()
    by_location: dict[str, Mailbox] = {}
    with ProgressMeter("Searching", unit="files", enabled=show_progress) as meter:
        for search in searches:
            for source in find_sources(
                search.paths,
                include_archives=search.archives,
                account_map=AccountMap(dict(search.accounts)),
                limits=limits,
                not_opened=found.not_opened,
                choice=choose_sources(search.kinds, search.min_size, search.exclude),
                progress=meter,
            ):
                by_location.setdefault(source.location, source)
    sources = sorted(by_location.values(), key=_location_of)
    with ProgressMeter("Comparing files", unit="MB", enabled=show_progress) as meter:
        found.sources = mark_copies(sources, progress=meter)
    for search in searches:
        found.sources = _with_tree_folders(found.sources, search.paths)
    found.not_opened = list(dict.fromkeys(found.not_opened))
    return found


def _with_tree_folders(found: list[Mailbox], paths: Sequence[str]) -> list[Mailbox]:
    """Take the accounts and email folders of a mail home as they are.

    The accounts have their names already, and files such as `Inbox-002` belong to the
    folder `Inbox`.
    """
    for path in paths:
        root = Path(path)
        if not (root / REPORT_DIR_NAME / STATE_FILE_NAME).is_file():
            continue
        inside: list[Mailbox] = []
        outside: list[Mailbox] = []
        for source in found:
            is_inside = source.path.startswith(f"{root.as_posix()}/")
            (inside if is_inside else outside).append(source)
        named = [replace(source, named=True) for source in with_whole_folders(inside)]
        found = sorted(outside + named, key=_location_of)
    return found


def _location_of(source: Mailbox) -> str:
    return source.location
