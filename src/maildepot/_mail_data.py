"""`MailData`: scattered mail in one or more paths, to merge or to search."""

from __future__ import annotations

import os
from collections.abc import Iterator
from collections.abc import Mapping
from pathlib import Path

from crawler.archives import DEFAULT_EXTRACTION_LIMITS
from crawler.archives import ExtractionLimits
from crawler.tools import ProgressMeter

from maildepot._common.values import PathLike
from maildepot._common.values import parse_size
from maildepot._common.values import to_texts
from maildepot._exceptions import ConfigError
from maildepot._exceptions import IncompleteError
from maildepot._exceptions import MaildepotError
from maildepot._mail_home import MailHome
from maildepot._merge.options import MergeOptions
from maildepot._merge.results import MergeReport
from maildepot._merge.run import merge_mailboxes
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._merge.state import STATE_FILE_NAME
from maildepot._messages.duplicates import DedupScope
from maildepot._reading.settings import ReadingSettings
from maildepot._scan.copies import mark_copies
from maildepot._scan.find import find_sources
from maildepot._scan.mailbox import AccountMap
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.tree import with_whole_folders
from maildepot._search.email import Email
from maildepot._search.email import EmailLoader
from maildepot._search.filters import MessageFilter
from maildepot._search.missing import find_missing
from maildepot._search.searchable import Searchable
from maildepot._search.searchable import Size
from maildepot._search.searchable import Texts
from maildepot._search.searchable import search_mailboxes

__all__ = ["MailData"]


_NOT_OPENED = "maildepot does not open this archive; unpack it to look inside"


class MailData(Searchable):
    """The mailboxes below some folders, or given as files.

    PST, OST and mbox files, folders of `.eml` files and maildir folders are
    found by their content, also inside zip, tar.gz and gz archives. They are
    only read, never changed::

        backups = MailData("D:/Backups", "E:/Old")
        backups.merge("E:/Mail")
        for email in backups.find(sender="bank", after="2019"):
            print(email.date, email.subject)

    The folders are searched when the mailboxes are first needed, and once.
    Iterating over the object gives a `Mailbox` for each.

    `archives=False` leaves archives alone. `accounts` names accounts by path
    pattern, such as `{"*/outlook*.pst": "ali@acme.com"}`, or is a JSON file
    with such an object. `keep_folder_names` keeps names such as `Gesendete
    Elemente` that otherwise become `Sent`, and `gmail_labels=False` keeps a
    Gmail Takeout file as one folder. `fallback_charset`, such as `cp1254`,
    reads 8-bit text that does not say its charset. `workers` processes read
    large PST and OST files; a script that sets it needs the usual
    `if __name__ == "__main__":` on Windows and macOS. `progress` shows meters
    on standard error, and `limits` bounds what is read from archives.
    """

    def __init__(
        self,
        *paths: PathLike,
        archives: bool = True,
        accounts: Mapping[str, str] | PathLike | None = None,
        keep_folder_names: bool = False,
        gmail_labels: bool = True,
        fallback_charset: str | None = None,
        workers: int = 1,
        progress: bool = False,
        limits: ExtractionLimits = DEFAULT_EXTRACTION_LIMITS,
    ) -> None:
        if not paths:
            raise ConfigError("give at least one folder or file with mail")
        for path in paths:
            if not isinstance(path, (str, os.PathLike)):
                raise ConfigError(
                    f"not a path: {path!r}; give several as MailData(a, b)"
                )
            if not Path(path).exists():
                raise FileNotFoundError(f"not found: {path}")
        self.paths = [Path(path) for path in paths]
        self._archives = archives
        self._account_map = _account_map(accounts)
        self._settings = ReadingSettings(
            keep_folder_names=keep_folder_names,
            gmail_labels=gmail_labels,
            fallback_charset=fallback_charset,
            workers=workers,
            progress=progress,
            limits=limits,
        )
        self._not_opened: list[str] = []
        self._found: list[Mailbox] | None = None

    def __repr__(self) -> str:
        """Show the paths."""
        names = ", ".join(repr(path.as_posix()) for path in self.paths)
        return f"MailData({names})"

    def __iter__(self) -> Iterator[Mailbox]:
        """Yield each mailbox, by path."""
        return iter(self._mailboxes())

    def __len__(self) -> int:
        """Return how many mailboxes there are."""
        return len(self._mailboxes())

    @property
    def not_opened(self) -> list[str]:
        """Archives that were not looked into, such as `.7z` and `.rar` files."""
        self._mailboxes()
        return list(self._not_opened)

    def merge(
        self,
        to: PathLike,
        *,
        dry_run: bool = False,
        include: Texts = (),
        dedup: bool = True,
        scope: DedupScope = "folder",
        split_by_year: bool = False,
        max_size: Size | None = None,
        collapse: Texts = (),
        keep_account_names: bool = False,
        merge_aliases: bool = False,
        accept_changes: bool = False,
        checkpoint_every: int = 1000,
        csv_encoding: str = "utf-8-sig",
    ) -> MergeReport:
        """Merge the mailboxes into one tree of mbox files per account.

        `to` is a new or empty folder, or the tree of an earlier merge, which
        goes on where it stopped and takes in new mail. Each email is written
        once per `scope`: `"folder"`, `"account"` or `"all"`; `dedup=False`
        keeps every copy. `dry_run` reads and counts, and writes nothing.

        `include` keeps other Outlook items too: `"contacts"`, `"calendar"`,
        `"tasks"`, `"notes"`, `"other"` or `"all"`. `split_by_year` makes a
        subfolder per year, `max_size`, such as `"2 GB"`, starts a new file
        before one grows larger, and `collapse`, such as `"Inbox"`, puts the
        mail of subfolders into the folder itself.

        Accounts are named by the address of their mail unless
        `keep_account_names`; `merge_aliases` puts the addresses of one person
        together. When a mail program changed the tree since the last merge,
        nothing is written and `DestinationError` names the files;
        `accept_changes` goes on with the tree as it is now.

        `checkpoint_every` is the number of items after which the work is
        saved, and `csv_encoding` the encoding of the CSV reports.

        Raises `IncompleteError` at the end if a mailbox could not be read. Its
        `done` is the report, and its `failed` says why, by path.
        """
        options = MergeOptions(
            deduplicate=dedup,
            scope=scope,
            keep_folder_names=self._settings.keep_folder_names,
            gmail_labels=self._settings.gmail_labels,
            collapse=frozenset(to_texts(collapse, "collapse")),
            split_by_year=split_by_year,
            max_file_size=parse_size(max_size) if max_size is not None else None,
            limits=self._settings.limits,
            name_by_address=not keep_account_names,
            merge_aliases=merge_aliases,
            include=frozenset(to_texts(include, "include")),
            workers=self._settings.workers,
            checkpoint_every=checkpoint_every,
            csv_encoding=csv_encoding,
            fallback_charset=self._settings.fallback_charset,
        )
        report = merge_mailboxes(
            self._mailboxes(),
            to,
            options,
            dry_run=dry_run,
            accept_changes=accept_changes,
            not_opened=self.not_opened,
            show_progress=self._settings.progress,
        )
        if report.failures:
            raise IncompleteError(report, report.failures)
        return report

    def missing_from(self, tree: PathLike | MailHome | MailData) -> list[Email]:
        """Return the emails that `tree` does not hold, each once.

        `tree` is the folder of a merged tree, or other mailboxes. Use it before
        you delete an old backup: nothing is missing when the list is empty. The
        mail files themselves are compared, not what a merge recorded.

        Raises `IncompleteError` if something could not be read or opened on
        either side, because it may hold more; its `done` is the list. Raises
        `MaildepotError` if no mail was found at all to compare.
        """
        if not self._mailboxes() and not self.not_opened:
            names = ", ".join(path.as_posix() for path in self.paths)
            raise MaildepotError(f"no mail found in {names}, so nothing was compared")
        if isinstance(tree, (str, os.PathLike)):
            tree = MailHome(tree)
        if not isinstance(tree, (MailData, MailHome)):
            raise ConfigError(f"not a mail tree: {tree!r}; give MailData(a, b)")
        failed: dict[str, str] = {}
        found = find_missing(self._mailboxes(), list(tree), self._settings, failed)
        for path in self.not_opened:
            failed.setdefault(path, _NOT_OPENED)
        loader = EmailLoader(found, self._settings.reader(workers=1))
        emails: list[Email] = []
        for message in found:
            emails.append(
                Email(
                    message,
                    loader=loader,
                    fallback_charset=self._settings.fallback_charset,
                )
            )
        if failed:
            raise IncompleteError(emails, failed)
        return emails

    def _mailboxes(self) -> list[Mailbox]:
        if self._found is None:
            enabled = self._settings.progress
            not_opened: list[str] = []
            with ProgressMeter("Searching", unit="files", enabled=enabled) as meter:
                found = find_sources(
                    self.paths,
                    include_archives=self._archives,
                    account_map=self._account_map,
                    limits=self._settings.limits,
                    not_opened=not_opened,
                    progress=meter,
                )
            with ProgressMeter("Comparing files", unit="MB", enabled=enabled) as meter:
                marked = mark_copies(found, progress=meter)
            self._found = self._with_tree_folders(marked)
            self._not_opened = not_opened
        return self._found

    def _with_tree_folders(self, found: list[Mailbox]) -> list[Mailbox]:
        """Give files such as `Inbox-002` of a merged tree the folder `Inbox`."""
        for path in self.paths:
            root = path.expanduser().resolve()
            if not (root / STATE_DIR_NAME / STATE_FILE_NAME).is_file():
                continue
            inside: list[Mailbox] = []
            outside: list[Mailbox] = []
            for source in found:
                is_inside = source.path.startswith(f"{root.as_posix()}/")
                (inside if is_inside else outside).append(source)
            found = sorted(outside + with_whole_folders(inside), key=_location_of)
        return found

    def _search(
        self, message_filter: MessageFilter, *, unique: bool, skip_unreadable: bool
    ) -> Iterator[Email]:
        return search_mailboxes(
            self._mailboxes(),
            message_filter,
            self._settings,
            unique=unique,
            skip_unreadable=skip_unreadable,
        )


def _location_of(source: Mailbox) -> str:
    return source.location


def _account_map(
    accounts: Mapping[str, str] | PathLike | None,
) -> AccountMap | None:
    if accounts is None:
        return None
    if isinstance(accounts, (str, os.PathLike)):
        return AccountMap.from_file(accounts)
    return AccountMap(accounts)
