"""`MailHome`: the organized mail that a merge wrote, in one directory."""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Iterator
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from crawler.tools import ProgressMeter

from maildepot._common.values import PathLike
from maildepot._common.values import parse_size
from maildepot._common.values import to_texts
from maildepot._config import takes_config
from maildepot._config import uses_config
from maildepot._exceptions import ConfigError
from maildepot._exceptions import IncompleteError
from maildepot._free_space.plan import FreeSpaceOptions
from maildepot._free_space.plan import plan_free_space
from maildepot._free_space.report import FreeSpaceReport
from maildepot._free_space.trash import move_to_trash
from maildepot._merge.verify import VerifyReport
from maildepot._merge.verify import verify_tree
from maildepot._reading.settings import ReadingSettings
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.tree import mail_files
from maildepot._scan.tree import tree_accounts
from maildepot._scan.tree import with_whole_folders
from maildepot._search.email import Email
from maildepot._search.filters import MessageFilter
from maildepot._search.searchable import Date
from maildepot._search.searchable import Searchable
from maildepot._search.searchable import Size
from maildepot._search.searchable import Texts
from maildepot._search.searchable import message_filter_of
from maildepot._search.searchable import search_mailboxes
from maildepot._server.imap import ImapSettings
from maildepot._server.imap import Security
from maildepot._update.logins import Passwords
from maildepot._update.logins import add_login
from maildepot._update.logins import new_login
from maildepot._update.logins import remove_login
from maildepot._update.report import UpdateReport
from maildepot._update.sources import add_source
from maildepot._update.sources import list_sources
from maildepot._update.sources import remove_source
from maildepot._update.update import UpdateOptions
from maildepot._update.update import update_home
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

    `MailHome(config="maildepot.toml")` opens the `mailhome` in `[common]` of that
    file. `find`, `verify`, `update` and `free_space` then take what you do not give
    from their tables; the login of `upload` is always given in Python.
    """

    @takes_config("verify", common_only=True)
    def __init__(
        self,
        path: PathLike | None = None,
        *,
        config: PathLike | None = None,
        fallback_charset: str | None = None,
        workers: int = 1,
        progress: bool = False,
    ) -> None:
        if path is None:
            raise ConfigError(_no_path(config))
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

    @uses_config("verify")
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

    @property
    def sources(self) -> list[str]:
        """Where `update` looks: the paths, then the users of the online accounts."""
        paths, logins = list_sources(self.path)
        return [*paths, *(login.user for login in logins)]

    def add_source(self, path: PathLike) -> None:
        """Let `update` look at this directory or file too, from now on."""
        add_source(self.path, path)

    def add_login(
        self,
        user: str,
        password: str | None = None,
        *,
        host: str | None = None,
        account: str | None = None,
        port: int | None = None,
        security: Security = "ssl",
        password_env: str | None = None,
    ) -> bool:
        """Let `update` download from this online account too, from now on.

        `user` is its address, such as `emma@gmail.com`, and `password` an app
        password. It is kept in the password store of the computer, which needs the
        extra `online`; the method returns whether that worked. With `password_env`,
        it is read from this environment variable each time instead.

        `host` is needed only for servers that maildepot does not know. `account`
        names the account in the mail home, which is otherwise the address. Raises
        `ServerError` when the login fails.
        """
        login = new_login(
            user,
            host=host,
            account=account,
            port=port,
            security=security,
            password_env=password_env,
        )
        given = {} if password is None else {user: password}
        return add_login(self.path, login, Passwords(given))

    def remove_source(self, name: str) -> bool:
        """Forget a path or online account of `sources`; return whether it was one.

        The emails that came from it stay in the mail home.
        """
        if remove_login(self.path, name):
            return True
        return remove_source(self.path, name)

    @uses_config("update")
    def update(
        self,
        *,
        online: bool = True,
        max_per_day: Size | None = None,
        accept_changes: bool = False,
        dry_run: bool = False,
        passwords: Mapping[str, str] | None = None,
    ) -> UpdateReport:
        """Add what is new in the `sources` to the mail home.

        Only new and changed mail files are read, and only new emails downloaded.
        Nothing is changed online, and nothing is taken out of the mail home. The files
        written are checked. With `online=False`, only the paths are looked at.

        `max_per_day`, such as `"1 GB"`, limits what is downloaded from one account in
        24 hours; Gmail has a limit of 2 GB without it. `passwords` maps users to app
        passwords that are not in the password store. `accept_changes` and `dry_run`
        are as for `MailData.merge`.

        Raises `IncompleteError` at the end when something could not be read or is
        wrong; its `done` is the report.
        """
        limit = parse_size(max_per_day) if max_per_day is not None else None
        report = update_home(
            self.path,
            UpdateOptions(
                dry_run=dry_run,
                online=online,
                accept_changes=accept_changes,
                max_per_day=limit,
                workers=self._settings.workers,
                fallback_charset=self._settings.fallback_charset,
                show_progress=self._settings.progress,
                passwords=Passwords(passwords),
            ),
        )
        if report.failures:
            raise IncompleteError(report, report.failures)
        return report

    @uses_config("free-space")
    def free_space(
        self,
        text: Texts | None = None,
        *,
        sender: Texts | None = None,
        to: Texts | None = None,
        person: Texts | None = None,
        subject: Texts | None = None,
        body: Texts | None = None,
        attachment: Texts | None = None,
        after: Date | None = None,
        before: Date | None = None,
        min_size: Size | None = None,
        max_size: Size | None = None,
        account: Texts | None = None,
        folder: Texts | None = None,
        unread: bool | None = None,
        has_attachments: bool | None = None,
        regex: bool = False,
        include_starred: bool = False,
        second_copy: PathLike | None = None,
        passwords: Mapping[str, str] | None = None,
    ) -> FreeSpaceReport:
        """Return which emails online are safe in the mail home; nothing is deleted.

        The filters are those of `find`. An email is safe when `update` downloaded all
        of it, and a mail file that was read just now holds it. Starred emails stay
        online unless `include_starred`, and drafts always do. With `second_copy`, the
        path of another copy of the mail home, that copy must hold the email too.

        Look at `emails` of the report, take out what should stay online, and give the
        report to `move_to_trash`.
        """
        message_filter = message_filter_of(
            text=text,
            sender=sender,
            to=to,
            person=person,
            subject=subject,
            body=body,
            attachment=attachment,
            after=after,
            before=before,
            min_size=min_size,
            max_size=max_size,
            account=account,
            folder=folder,
            unread=unread,
            has_attachments=has_attachments,
            regex=regex,
        )
        second = Path(second_copy).expanduser() if second_copy is not None else None
        options = FreeSpaceOptions(
            message_filter,
            Passwords(passwords),
            self._settings,
            include_starred=include_starred,
            second_copy=second,
        )
        return plan_free_space(self.path, options)

    def move_to_trash(
        self, report: FreeSpaceReport, *, passwords: Mapping[str, str] | None = None
    ) -> int:
        """Move the `emails` of a `free_space` report to the trash online.

        Each email is checked again just before: one that changed online, or whose mail
        file changed here, stays and is added to `kept`. The trash is not emptied;
        Gmail and iCloud do that after 30 days. Returns how many emails were moved;
        they are in `moved`, and in `_maildepot/moved-to-trash.csv`.
        """
        before = len(report.moved)
        move_to_trash(
            self.path,
            report,
            Passwords(passwords),
            show_progress=self._settings.progress,
        )
        return len(report.moved) - before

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


def _no_path(config: PathLike | None) -> str:
    if config is None:
        return "give the directory of the mail home"
    return f"give the directory of the mail home, or mailhome in [common] of {config}"
