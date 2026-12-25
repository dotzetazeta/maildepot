"""`MailHome`: the organized mail that a merge wrote, in one directory."""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

from crawler.tools import ProgressMeter

from maildepot._common.values import PathLike
from maildepot._common.values import to_texts
from maildepot._exceptions import ConfigError
from maildepot._merge.verify import VerifyReport
from maildepot._merge.verify import verify_tree
from maildepot._reading.settings import ReadingSettings
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.tree import mail_files
from maildepot._scan.tree import tree_accounts
from maildepot._scan.tree import with_whole_folders
from maildepot._search.email import Email
from maildepot._search.filters import MessageFilter
from maildepot._search.searchable import Searchable
from maildepot._search.searchable import Texts
from maildepot._search.searchable import search_mailboxes
from maildepot._upload.imap import ImapSettings
from maildepot._upload.imap import Security
from maildepot._upload.microsoft import MicrosoftLogin
from maildepot._upload.upload import UploadReport
from maildepot._upload.upload import upload_tree

__all__ = ["MailHome"]


class MailHome(Searchable):
    """The organized mail that `MailData.merge` wrote, a tree of mbox files::

        tree = MailHome("E:/Mail")
        if not tree.verify().is_ok:
            print("something is wrong with the mail home")
        tree.upload("imap.example.com", "emma@example.com", password)

    Iterating over the object gives a `Mailbox` for each mail file. The files
    are looked up each time, so the object stays right after another merge.
    `fallback_charset`, `workers` and `progress` are as for `MailData`.
    """

    def __init__(
        self,
        path: PathLike,
        *,
        fallback_charset: str | None = None,
        workers: int = 1,
        progress: bool = False,
    ) -> None:
        self.path = Path(path).expanduser().resolve()
        if not self.path.is_dir():
            raise FileNotFoundError(f"no mail home at {path}")
        self._settings = ReadingSettings(
            fallback_charset=fallback_charset, workers=workers, progress=progress
        )

    def __repr__(self) -> str:
        """Show the path."""
        return f"MailHome({self.path.as_posix()!r})"

    def __iter__(self) -> Iterator[Mailbox]:
        """Yield each mail file of the mail home.

        An email folder that was split by size, into `Inbox` and `Inbox-002`, has the
        name `Inbox` for all its files.
        """
        for source in with_whole_folders(list(mail_files(self.path))):
            yield replace(source, named=True)

    @property
    def accounts(self) -> list[str]:
        """The accounts in the mail home, by name."""
        return tree_accounts(self.path)

    def verify(self, *, deep: bool = False) -> VerifyReport:
        """Check that the mail home is as its merges left it; nothing is changed.

        Every file must exist, have the size it was written with and hold as
        many emails. With `deep`, every mail file that was merged is read again,
        and each of its emails must have been merged into the mail home. The report
        lists the `problems`; its `is_ok` is true when there are none. Raises
        `DestinationError` if no merge wrote the mail home.
        """
        return verify_tree(
            self.path,
            deep=deep,
            fallback_charset=self._settings.fallback_charset,
            workers=self._settings.workers,
            show_progress=self._settings.progress,
        )

    def upload(
        self,
        host: str,
        user: str,
        password: str | None = None,
        *,
        token: str | MicrosoftLogin | Callable[[], str] | None = None,
        account: str | None = None,
        folders: Texts = (),
        folder_prefix: str = "",
        port: int | None = None,
        security: Security = "ssl",
        timeout: float = 60.0,
        dry_run: bool = False,
    ) -> UploadReport:
        """Copy the mail of one account to an IMAP server.

        `account` may be left out when the mail home has only one. Give `password`,
        or a `token` for a server that takes none: a `MicrosoftLogin` for
        Outlook.com and Microsoft 365, an OAuth 2.0 access token, or a function
        that returns one. `folders`, such as `"Inbox"` or `["Sent/2019"]`,
        uploads only these email folders, and `folder_prefix` puts those the server
        has no place for below one of that name.

        `security` is `"ssl"`, `"starttls"` or `"none"`. `dry_run` asks the
        server for its folders and changes nothing. An upload that stopped goes
        on when it is run again, without sending an email twice. Raises
        `UploadError` when the server refuses the login or an email folder; single
        emails it refuses are in the `failures` of the report.
        """
        if (password is None) == (token is None):
            raise ConfigError("give a password or a token to log in with")
        if isinstance(token, MicrosoftLogin):
            token = token.token
        settings = ImapSettings(
            host=host,
            user=user,
            password=password,
            oauth2_token=token if isinstance(token, str) else None,
            oauth2_token_provider=token if callable(token) else None,
            port=port,
            security=security,
            folder_prefix=folder_prefix,
            timeout=timeout,
        )
        enabled = self._settings.progress
        with ProgressMeter("Uploading", unit="files", enabled=enabled) as meter:
            return upload_tree(
                self.path,
                settings,
                account=account,
                folders=to_texts(folders, "folders"),
                dry_run=dry_run,
                progress=meter,
            )

    def _search(
        self, message_filter: MessageFilter, *, unique: bool, skip_unreadable: bool
    ) -> Iterator[Email]:
        return search_mailboxes(
            list(self),
            message_filter,
            self._settings,
            unique=unique,
            skip_unreadable=skip_unreadable,
        )
