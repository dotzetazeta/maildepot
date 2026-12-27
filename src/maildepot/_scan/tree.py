"""The mail files of a mail home, by account."""

from __future__ import annotations

import re
from collections.abc import Iterator
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from maildepot._common.values import PathLike
from maildepot._common.values import full_path
from maildepot._exceptions import UploadError
from maildepot._scan.find import find_sources
from maildepot._scan.mailbox import Mailbox

__all__ = [
    "REPORT_DIR_NAME",
    "STATE_FILE_NAME",
    "account_sources",
    "home_of",
    "mail_files",
    "tree_accounts",
    "with_whole_folders",
]

REPORT_DIR_NAME = "_maildepot"
STATE_FILE_NAME = "state.sqlite"
# What a merge writes beside the accounts; every other folder is mail.
_OTHER_DIR_NAMES = frozenset({REPORT_DIR_NAME, "_items"})
_PART_SUFFIX = re.compile(r"^(?P<base>.+)-\d{3}$")


def home_of(directory: Path) -> Path | None:
    """Return the mail home that `directory` is, or is in, if any."""
    for place in (directory, *directory.parents):
        if (place / REPORT_DIR_NAME / STATE_FILE_NAME).is_file():
            return place
    return None


def tree_accounts(tree: PathLike) -> list[str]:
    """Return the accounts of a mail home: its directories of mail."""
    accounts: set[str] = set()
    for source in mail_files(full_path(tree)):
        accounts.add(source.account)
    return sorted(accounts, key=str.lower)


def mail_files(root: Path) -> Iterator[Mailbox]:
    """Yield the mail of a tree, without its reports and other items."""
    for source in find_sources([root], include_archives=False):
        if source.error is not None and source.size == 0:
            # An empty email folder with a name such as `Old.pst`.
            continue
        parts = Path(source.path).relative_to(root).parts
        if not parts or parts[0] not in _OTHER_DIR_NAMES:
            yield source


def account_sources(root: Path, account: str | None) -> list[Mailbox]:
    by_account: dict[str, list[Mailbox]] = {}
    for source in mail_files(root):
        by_account.setdefault(source.account.lower(), []).append(source)
    if account is None:
        if len(by_account) > 1:
            names = ", ".join(sorted(by_account))
            raise UploadError(
                f"the mail home has several accounts; choose one: {names}"
            )
        for only in by_account.values():
            return only
        return []
    chosen = by_account.get(account.lower())
    if chosen is None:
        raise UploadError(f"no account {account!r} in {root}")
    return chosen


def with_whole_folders(files: Sequence[Mailbox]) -> list[Mailbox]:
    """Return the files of a tree with the folder each belongs to.

    A folder that was split by size is in `Inbox`, `Inbox-002` and so on; all
    of them are `Inbox`.
    """
    folders: set[tuple[str, tuple[str, ...]]] = set()
    for source in files:
        folders.add((source.account, source.folder_path))
    whole: list[Mailbox] = []
    for source in files:
        folder = source.folder_path
        match = _PART_SUFFIX.match(folder[-1]) if folder else None
        if match is not None:
            base = (*folder[:-1], match.group("base"))
            if (source.account, base) in folders:
                source = replace(source, folder_path=base)
        whole.append(source)
    return whole
