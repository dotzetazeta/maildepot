"""`MailIndex`: search the same mail again and again without reading it all."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from maildepot._email import Email
from maildepot._email import EmailLoader
from maildepot._exceptions import ConfigError
from maildepot._exceptions import IncompleteError
from maildepot._exceptions import SearchIndexError
from maildepot._find import FoundMessage
from maildepot._find import MessageFilter
from maildepot._index import INDEX_FILE_NAME
from maildepot._index import IndexReport
from maildepot._index import build_index
from maildepot._index import search_index
from maildepot._mail_tree import MailTree
from maildepot._mailboxes import Mailboxes
from maildepot._searching import Searchable
from maildepot._settings import ReadingSettings

__all__ = ["MailIndex"]

PathLike = str | os.PathLike[str]


class MailIndex(Searchable):
    """A search index of mailboxes, kept in one file::

        index = MailIndex("mail.sqlite")
        index.update(Mailboxes("D:/Backups"))
        for email in index.find("quarterly report"):
            print(email.date, email.subject)

    Searching it takes a moment, however large the mailboxes are. Words are
    found from their start, so `invoice` finds `invoices` but `voice` does
    not. The emails come by date; the mailboxes are read only for the `data`
    and `attachments` of an email. `fallback_charset` is as for `Mailboxes`.
    """

    def __init__(
        self, path: PathLike = INDEX_FILE_NAME, *, fallback_charset: str | None = None
    ) -> None:
        self.path = Path(path)
        self._settings = ReadingSettings(fallback_charset=fallback_charset)

    def __repr__(self) -> str:
        """Show the path."""
        return f"MailIndex({self.path.as_posix()!r})"

    def update(self, mailboxes: Mailboxes | MailTree | PathLike) -> IndexReport:
        """Add mailboxes to the index, and read those again that changed.

        A path means `Mailboxes(path)`.
        The file is made if there is none. Mailboxes that did not change since
        the last time are skipped. Raises `IncompleteError` at the end if one
        could not be read; its `done` is the report.
        """
        if isinstance(mailboxes, (str, os.PathLike)):
            mailboxes = Mailboxes(mailboxes)
        if not isinstance(mailboxes, (Mailboxes, MailTree)):
            raise ConfigError(f"not mailboxes: {mailboxes!r}; give Mailboxes(a, b)")
        settings = mailboxes._settings
        report = build_index(
            self.path,
            list(mailboxes),
            keep_folder_names=settings.keep_folder_names,
            gmail_labels=settings.gmail_labels,
            limits=settings.limits,
            fallback_charset=settings.fallback_charset,
            workers=settings.workers,
            show_progress=settings.progress,
        )
        if report.failures:
            raise IncompleteError(report, report.failures)
        return report

    def _search(
        self, message_filter: MessageFilter, *, unique: bool, skip_unreadable: bool
    ) -> Iterator[Email]:
        # What could not be indexed was reported by `update`, so nothing is
        # unreadable here.
        del skip_unreadable
        if not self.path.is_file():
            raise SearchIndexError(
                f"no search index at {self.path}; make one with update()"
            )
        return self._emails(message_filter, unique=unique)

    def _emails(
        self, message_filter: MessageFilter, *, unique: bool
    ) -> Iterator[Email]:
        charset = self._settings.fallback_charset
        found: list[FoundMessage] = list(
            search_index(
                self.path, message_filter, unique=unique, fallback_charset=charset
            )
        )
        loader = EmailLoader(found, self._settings.reader())
        for message in found:
            yield Email(message, loader=loader, fallback_charset=charset)
