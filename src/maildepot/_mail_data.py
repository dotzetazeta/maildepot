"""`MailData`: scattered mail in one or more paths, to merge or to search."""

from __future__ import annotations

import os
from collections.abc import Iterator
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from crawler.archives import ExtractionLimits
from crawler.tools import ProgressMeter
from crawler.tools import normalize_path

from maildepot._collect.collect import collect_files
from maildepot._collect.collector import CollectOptions
from maildepot._common.values import PathLike
from maildepot._common.values import parse_size
from maildepot._common.values import to_texts
from maildepot._config import takes_config
from maildepot._config import uses_config
from maildepot._exceptions import ConfigError
from maildepot._exceptions import IncompleteError
from maildepot._exceptions import MaildepotError
from maildepot._mail_home import MailHome
from maildepot._merge.options import MergeOptions
from maildepot._merge.places import remember_merge
from maildepot._merge.results import MergeReport
from maildepot._merge.run import merge_mailboxes
from maildepot._messages.duplicates import DedupScope
from maildepot._owners.guess import guess_addresses
from maildepot._owners.naming import name_accounts_by_address
from maildepot._owners.naming import owners_of
from maildepot._reading.settings import ReadingSettings
from maildepot._scan.choice import choose_sources
from maildepot._scan.limits import ARCHIVE_LIMITS
from maildepot._scan.mailbox import AccountMap
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.members import not_opened_text
from maildepot._scan.search import MailSearch
from maildepot._scan.search import find_mail_files
from maildepot._search.email import Email
from maildepot._search.email import EmailLoader
from maildepot._search.filters import MessageFilter
from maildepot._search.missing import find_missing
from maildepot._search.searchable import Searchable
from maildepot._search.searchable import Size
from maildepot._search.searchable import Texts
from maildepot._search.searchable import search_mailboxes

__all__ = ["MailData", "search_of"]


class MailData(Searchable):
    """The mail files below some directories, or given as files.

    PST, OST and mbox files, directories of `.eml` files and maildirs are
    found by their content, also inside zip, tar.gz and gz archives. They are
    only read, never changed::

        backups = MailData("D:/Backups", "E:/Old")
        backups.merge("E:/Mail")
        for email in backups.find(sender="bank", after="2019"):
            print(email.date, email.subject)

    The directories are searched when the mail files are first needed, and once.
    Iterating over the object gives a `Mailbox` for each.

    `kinds`, such as `"pst"` or `["pst", "mbox"]`, keeps only files of these kinds,
    and `min_size`, such as `"1 MB"`, only files that large. `exclude` leaves out
    files and directories by name, such as `"node_modules"`, or, with a slash, by
    path, such as `"D:/Windows"`; `*` and `?` stand for other characters.

    `archives=False` leaves archives alone. `accounts` names accounts by path
    pattern, such as `{"*/outlook*.pst": "emma@example.com"}`, or is a JSON file
    with such an object. `keep_folder_names` keeps names such as `Gesendete
    Elemente` that otherwise become `Sent`, and `gmail_labels=False` keeps a
    Gmail Takeout file as one email folder. `fallback_charset`, such as `cp1254`,
    reads 8-bit text that does not say its charset. `workers` processes read
    large PST and OST files; a script that sets it needs the usual
    `if __name__ == "__main__":` on Windows and macOS. `progress` shows meters
    on standard error, and `limits` bounds what is read from archives.

    `config`, such as `"maildepot.toml"`, is a file with these options for `merge`, in
    its tables `[common]` and `[merge]`. What you give in Python wins over the file.
    Without paths, its `sources` are taken. `merge` and `find` then take what you do
    not give from their tables too. No file is read unless you name it here.
    """

    @takes_config("merge")
    def __init__(
        self,
        *paths: PathLike,
        config: PathLike | None = None,
        kinds: Texts = (),
        min_size: Size | None = None,
        exclude: Texts = (),
        archives: bool = True,
        accounts: Mapping[str, str] | PathLike | None = None,
        keep_folder_names: bool = False,
        gmail_labels: bool = True,
        fallback_charset: str | None = None,
        workers: int = 1,
        progress: bool = False,
        limits: ExtractionLimits = ARCHIVE_LIMITS,
    ) -> None:
        if not paths and self._config is not None:
            paths = tuple(self._config.arguments("merge").get("sources", ()))
        if not paths:
            raise ConfigError("give at least one directory or file with mail")
        for path in paths:
            if not isinstance(path, (str, os.PathLike)):
                raise ConfigError(
                    f"not a path: {path!r}; give several as MailData(a, b)"
                )
            if not Path(path).exists():
                raise FileNotFoundError(f"not found: {path}")
        self.paths = [Path(path) for path in paths]
        choice = choose_sources(kinds, min_size, exclude)
        account_map = _account_map(accounts)
        self._where = MailSearch(
            paths=tuple(normalize_path(path) for path in self.paths),
            kinds=tuple(sorted(choice.kinds)),
            min_size=choice.min_size or None,
            exclude=to_texts(exclude, "exclude"),
            archives=archives,
            accounts=tuple(account_map.patterns.items()),
        )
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
        """Yield each mail file, by path."""
        return iter(self._mailboxes())

    def __len__(self) -> int:
        """Return how many mail files there are."""
        return len(self._mailboxes())

    @property
    def not_opened(self) -> list[str]:
        """Archives that were not looked into, such as `.rar` files."""
        self._mailboxes()
        return list(self._not_opened)

    @uses_config("merge")
    def merge(
        self,
        to: PathLike | None = None,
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
        """Merge the mail files into one tree of mbox files per account.

        `to` is a new or empty directory, or the mail home of an earlier merge, which
        goes on where it stopped and takes in new mail. Each email is written
        once per `scope`: `"folder"`, `"account"` or `"all"`; `dedup=False`
        keeps every copy. `dry_run` reads and counts, and writes nothing.

        `include` keeps other Outlook items too: `"contacts"`, `"calendar"`,
        `"tasks"`, `"notes"`, `"other"` or `"all"`. `split_by_year` makes a
        email folder per year, `max_size`, such as `"2 GB"`, starts a new file
        before one grows larger, and `collapse`, such as `"Inbox"`, puts the
        mail of the email folders inside into the outer one.

        Accounts are named by the address of their mail unless
        `keep_account_names`; `merge_aliases` puts the addresses of one person
        together. When a mail program changed the mail home since the last merge,
        nothing is written and `DestinationError` names the files;
        `accept_changes` goes on with the mail home as it is now.

        `checkpoint_every` is the number of items after which the work is
        saved, and `csv_encoding` the encoding of the CSV reports.

        Raises `IncompleteError` at the end if a mail file could not be read. Its
        `done` is the report, and its `failed` says why, by path.
        """
        if to is None:
            raise ConfigError("give the directory of the mail home to write")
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
        if not dry_run:
            remember_merge(to, self._where, options)
        if report.failures:
            raise IncompleteError(report, report.failures)
        return report

    def copy_to(
        self,
        directory: PathLike,
        *,
        flat: bool = False,
        unpack: bool = False,
        name_by_account: bool = False,
        dry_run: bool = False,
    ) -> dict[Path, Path]:
        """Copy the mail files to one directory; return where each file went.

        The files keep the directories they are in, below the name of the path
        they were found in: `D:/Backups/2009/outlook.pst` is copied to
        `<directory>/Backups/2009/outlook.pst`. With `flat`, files go straight into
        `directory`; only emails that are files of their own, such as `.eml`, keep
        their directory. No file is ever overwritten: when the name is taken, the
        file is called `outlook-01.pst`, or left out if the content is the same.

        An archive with mail in it is copied as it is. With `unpack`, only the mail
        files in it are copied, to a directory with the name of the archive; their
        old path has `!/` after the archive, as in `takeout.zip!/Mail/Inbox.mbox`.

        With `name_by_account`, files go straight into `directory` and are named after
        the address of their mail, as `merge` names accounts: `emma@example.com-1.pst`,
        and `emma@example.com-Inbox-1.mbox` for one email folder. A file without an
        address keeps its name.

        Files identical to another one (`copy_of`) and the files of a mail home are
        left out. The new directory gets a list of all files, `mail-files.csv`.
        `dry_run` returns the same and writes nothing. Raises `IncompleteError` at the
        end if a file could not be read or copied; its `done` is what was copied.
        """
        options = CollectOptions(flat=flat, unpack=unpack, dry_run=dry_run)
        return self._collect(directory, options, name_by_account=name_by_account)

    def move_to(
        self,
        directory: PathLike,
        *,
        flat: bool = False,
        name_by_account: bool = False,
        dry_run: bool = False,
    ) -> dict[Path, Path]:
        """Move the mail files to one directory; return where each file went.

        This is `copy_to`, but the files are no longer where they were. On another
        drive, a file is deleted only after its copy was read and compared. What is
        left out stays where it is. A file that a program such as Outlook has open
        cannot be moved.
        """
        options = CollectOptions(move=True, flat=flat, dry_run=dry_run)
        return self._collect(directory, options, name_by_account=name_by_account)

    def _collect(
        self, directory: PathLike, options: CollectOptions, *, name_by_account: bool
    ) -> dict[Path, Path]:
        options = replace(
            options,
            owners=self._owners() if name_by_account else None,
            show_progress=self._settings.progress,
            limits=self._settings.limits,
        )
        report = collect_files(self._mailboxes(), self.paths, Path(directory), options)
        if options.move and not options.dry_run:
            # The files are somewhere else now, so look again when asked.
            self._found = None
        placed: dict[Path, Path] = {}
        for origin, place in {**report.present, **report.placed}.items():
            placed[Path(origin)] = place
        if report.failed:
            raise IncompleteError(placed, report.failed)
        return placed

    def _owners(self) -> dict[str, str]:
        """Return whose mail each mail file holds, for those that tell."""
        sources = self._mailboxes()
        meter = ProgressMeter(
            "Guessing addresses",
            total=len(sources),
            unit="mail files",
            enabled=self._settings.progress,
        )
        with meter:
            guesses = guess_addresses(
                sources,
                limits=self._settings.limits,
                progress=meter,
            )
        return owners_of(name_accounts_by_address(sources, guesses))

    def missing_from(self, tree: PathLike | MailHome | MailData) -> list[Email]:
        """Return the emails that `tree` does not hold, each once.

        `tree` is the directory of a mail home, or other mail files. Use it before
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
            raise ConfigError(f"not a mail home: {tree!r}; give MailData(a, b)")
        failed: dict[str, str] = {}
        found = find_missing(self._mailboxes(), list(tree), self._settings, failed)
        for path in self.not_opened:
            failed.setdefault(path, not_opened_text(path))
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
            found = find_mail_files(
                [self._where],
                limits=self._settings.limits,
                show_progress=self._settings.progress,
            )
            self._found = found.sources
            self._not_opened = found.not_opened
        return self._found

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


def search_of(data: MailData) -> MailSearch:
    """Return where `data` looks for mail files, for a mail home to remember."""
    return data._where


def _account_map(
    accounts: Mapping[str, str] | PathLike | None,
) -> AccountMap:
    if isinstance(accounts, (str, os.PathLike)):
        return AccountMap.from_file(accounts)
    return AccountMap(accounts)
