"""`MailLite`: an index in one SQLite file, to search the same mail often."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from maildepot._common.values import PathLike
from maildepot._config import takes_config
from maildepot._exceptions import ConfigError
from maildepot._exceptions import IncompleteError
from maildepot._exceptions import SearchIndexError
from maildepot._mail_data import MailData
from maildepot._mail_home import MailHome
from maildepot._reading.settings import ReadingSettings
from maildepot._search.email import Email
from maildepot._search.email import EmailLoader
from maildepot._search.filters import MessageFilter
from maildepot._search.index import INDEX_FILE_NAME
from maildepot._search.index import IndexReport
from maildepot._search.index import build_index
from maildepot._search.index import search_index
from maildepot._search.message import FoundMessage
from maildepot._search.searchable import Searchable

__all__ = ["MailLite"]


class MailLite(Searchable):
    """A search index of mail files, kept in one SQLite file::

        index = MailLite("mail.sqlite")
        index.update(MailData("D:/Backups"))
        for email in index.find("quarterly report"):
            print(email.date, email.subject)

    Searching it takes a moment, however large the mail files are. Words are
    found from their start, so `invoice` finds `invoices` but `voice` does
    not. The emails come by date; the mail files are read only for the `data`
    and `attachments` of an email. `fallback_charset` is as for `MailData`.

    `config`, such as `"maildepot.toml"`, is a file whose tables `[common]` and
    `[index]` name the `index`; `find` then uses the table `[find]`.
    """

    @takes_config("index")
    def __init__(
        self,
        path: PathLike = INDEX_FILE_NAME,
        *,
        config: PathLike | None = None,
        fallback_charset: str | None = None,
    ) -> None:
        self.path = Path(path)
        self._settings = ReadingSettings(fallback_charset=fallback_charset)

    def __repr__(self) -> str:
        """Show the path."""
        return f"MailLite({self.path.as_posix()!r})"

    def update(self, mailboxes: MailData | MailHome | PathLike) -> IndexReport:
        """Add mail files to the index, and read those again that changed.

        A path means `MailData(path)`.
        The file is made if there is none. Mail files that did not change since
        the last time are skipped. Raises `IncompleteError` at the end if one
        could not be read; its `done` is the report.
        """
        if isinstance(mailboxes, (str, os.PathLike)):
            mailboxes = MailData(mailboxes)
        if not isinstance(mailboxes, (MailData, MailHome)):
            raise ConfigError(f"not mail files: {mailboxes!r}; give MailData(a, b)")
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
