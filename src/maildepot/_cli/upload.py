"""The `upload` command."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Callable
from collections.abc import Sequence
from dataclasses import dataclass

from crawler.tools import ProgressMeter
from crawler.tools import human_size

from maildepot._cli.common import AppendAction
from maildepot._cli.common import Commands
from maildepot._cli.common import add_microsoft_options
from maildepot._cli.common import command_parser
from maildepot._cli.common import microsoft_login
from maildepot._cli.common import positive_number
from maildepot._cli.common import shows_progress
from maildepot._exceptions import ConfigError
from maildepot._exceptions import UploadError
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._scan.tree import tree_accounts
from maildepot._server.imap import ImapSettings
from maildepot._server.providers import MICROSOFT_HOST
from maildepot._server.providers import Server
from maildepot._server.providers import server_for
from maildepot._upload.logins import read_logins
from maildepot._upload.upload import UploadReport
from maildepot._upload.upload import upload_tree

__all__ = [
    "add_upload_command",
]

_SECURITY_CHOICES = ("ssl", "starttls", "none")


# Options of which only one can be given.
_SECRET_CHOICES = ("password_env", "oauth2", "oauth2_token_env")
_FOLDER_CHOICES = ("folder_prefix", "to_folder")

_UPLOAD_EXAMPLES = """\
examples:
  maildepot upload E:/Mail --user you@gmail.com --dry-run
  maildepot upload E:/Mail --user you@gmail.com --to-folder GitHub
  maildepot upload E:/Mail --account you@gmail.com --user you@gmail.com \\
      --password-env MAIL_PASSWORD
  maildepot upload E:/Mail --account emma@example.com --user emma@example.com \\
      --oauth2 microsoft --oauth2-client-id CLIENT_ID \\
      --oauth2-cache D:/Keys/token.json
  maildepot upload E:/Mail --account you@outlook.com --user you@outlook.com \\
      --oauth2 microsoft --oauth2-client-id CLIENT_ID --oauth2-tenant consumers
  maildepot upload E:/Mail --imap imap.example.com --user emma \\
      --oauth2-token-env MAIL_TOKEN
  maildepot upload E:/Mail --imap mail.example.com --user emma --folder Inbox \\
      --folder Sent/2019 --folder-prefix "Old mail"
  maildepot upload E:/Mail --imap localhost --port 1143 --security none --user emma
  maildepot upload E:/Mail --imap imap.example.com --user archive \\
      --account emma@example.com --account daniel@example.com
  maildepot upload E:/Mail --imap imap.example.com --logins logins.csv

Without --password-env, --oauth2 or --oauth2-token-env the password is asked
for. Gmail needs an app password (2-Step Verification on). Microsoft 365 and
Outlook.com accept no passwords: --oauth2 microsoft prints a code to enter at
microsoft.com/devicelogin, with the client ID of an app registration (see
docs/online.md). An email is sent once: run the command again after an interruption.

logins.csv sends each account to a login of its own. It names environment
variables and holds no passwords:
  account,user,password-env
  emma@example.com,emma,EMMA_PASSWORD
  daniel@example.com,daniel,DANIEL_PASSWORD
"""


def add_upload_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `upload` command."""
    command = command_parser(
        commands,
        parents,
        "upload",
        "upload MAIL_HOME (--user NAME | --logins FILE) [--imap HOST] [options]",
        "Copy the mail of one or more accounts of a mail home to an IMAP server",
        "Each email folder becomes one on the server; Sent, Drafts,"
        " Trash, Junk and Archives go to the server's own folders of that"
        " kind. Emails keep their read state and date. What was sent is"
        f" kept in MAIL_HOME/{STATE_DIR_NAME}/upload-state.sqlite, so a second run"
        " sends only what is new. Contacts and calendars are not uploaded.",
        _UPLOAD_EXAMPLES,
    )
    command.add_argument(
        "tree", nargs="?", metavar="MAIL_HOME", help="the mail home a merge wrote"
    )
    _add_server_options(command)
    command.add_argument(
        "--account",
        dest="accounts",
        action=AppendAction,
        metavar="NAME",
        help="the account of MAIL_HOME to upload; repeat to send several to"
        " the same login (default: the only one, or those in --logins)",
    )
    command.add_argument(
        "--folder",
        dest="folders",
        action=AppendAction,
        metavar="FOLDER",
        help="upload only this email folder and those in it, such as Inbox or"
        " Sent/2019; repeat for more (default: all)",
    )
    command.add_argument(
        "--dry-run",
        action="store_true",
        help="log in and list the email folders that would be used, send nothing"
        " (default: send)",
    )
    command.set_defaults(
        handler=_run_upload,
        interrupt_note="run the same command again to send the rest",
    )
    return command


def _add_server_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--imap",
        metavar="HOST",
        help="the IMAP server (default: known for the --user of Gmail, iCloud,"
        " Outlook.com, Yahoo, AOL, Yandex, Fastmail, and Proton Mail Bridge)",
    )
    command.add_argument("--user", metavar="NAME", help="the login name (required)")
    command.add_argument(
        "--logins",
        metavar="FILE",
        help="upload several accounts, each to its own login: a CSV file with the"
        " columns account, user and password-env, the name of an environment"
        " variable (default: --user)",
    )
    command.add_argument(
        "--port",
        type=positive_number,
        metavar="N",
        help="the server port (default: that of the provider, otherwise 993 for ssl"
        " and 143 for the others)",
    )
    command.add_argument(
        "--security",
        choices=_SECURITY_CHOICES,
        help="ssl, starttls, or none for a server on this computer (default: that of"
        " the provider, otherwise ssl)",
    )
    command.add_argument(
        "--password-env",
        metavar="VAR",
        help="read the password from this environment variable (default: ask)",
    )
    command.add_argument(
        "--oauth2-token-env",
        metavar="VAR",
        help="log in with the OAuth 2.0 access token in this environment"
        " variable (default: a password)",
    )
    add_microsoft_options(command)
    command.add_argument(
        "--folder-prefix",
        default="",
        metavar="NAME",
        help="put every email folder that is not special below this one, such as"
        ' "Old mail"; Inbox, Sent and the like stay out of it (default: none)',
    )
    command.add_argument(
        "--to-folder",
        metavar="NAME",
        help="put all emails into this one folder of the server, such as GitHub or"
        " Projects/GitHub, also those of Inbox and Sent; it is made if it is not there"
        " (default: a folder for each email folder)",
    )


def _run_upload(args: argparse.Namespace) -> int:
    _prefer_typed_login(args)
    _prefer_typed(args, _FOLDER_CHOICES)
    _prefer_typed(args, _SECRET_CHOICES)
    _check_login_options(args)
    _check_folder_options(args)
    if args.logins:
        uploads = _uploads_from_file(args)
    else:
        accounts = _chosen_accounts(args)
        settings = _imap_settings(args, args.user, _login_secret(args))
        uploads = [(account, settings) for account in accounts]
    status = 0
    for account, settings in uploads:
        try:
            report = _upload_account(args, account, settings)
        except UploadError as exc:
            if len(uploads) == 1:
                raise
            # The other accounts have logins or folders of their own.
            print(f"[FAIL] {account}: {exc}", file=sys.stderr)
            status = 1
            continue
        _print_upload_report(report)
        if report.failed:
            status = 1
    return status


def _prefer_typed_login(args: argparse.Namespace) -> None:
    """Let a typed --user or --logins override the other one from the config file."""
    config = args.config_values
    if not (args.user and args.logins):
        return
    user_from_file = args.user is config.get("user")
    logins_from_file = args.logins is config.get("logins")
    if user_from_file and not logins_from_file:
        args.user = None
        args.password_env = None
    elif logins_from_file and not user_from_file:
        args.logins = None


def _prefer_typed(args: argparse.Namespace, names: Sequence[str]) -> None:
    """Of options that exclude each other, drop those from the config file.

    That is only when another one of them was typed.
    """
    config = args.config_values
    given = [name for name in names if getattr(args, name)]
    typed = [name for name in given if getattr(args, name) is not config.get(name)]
    if not typed:
        return
    for name in given:
        if name not in typed:
            setattr(args, name, None)


def _check_login_options(args: argparse.Namespace) -> None:
    if not args.tree:
        raise ConfigError("give the MAIL_HOME to upload")
    if not (args.user or args.logins):
        raise ConfigError("give the login with --user NAME or --logins FILE")
    secrets = [name for name in _SECRET_CHOICES if getattr(args, name)]
    if len(secrets) > 1:
        raise ConfigError(
            "give only one of --password-env, --oauth2 and --oauth2-token-env"
        )
    if not args.logins:
        # Before a password is typed.
        _server_of(args, args.user)
        return
    if args.user or args.password_env:
        raise ConfigError(
            "--logins names the users and passwords; leave out --user and"
            " --password-env"
        )
    if args.oauth2 or args.oauth2_token_env:
        raise ConfigError(
            "--logins works with passwords; with OAuth 2.0, upload one login at a"
            " time with --user"
        )


def _check_folder_options(args: argparse.Namespace) -> None:
    if args.to_folder is not None and not args.to_folder.strip(" /"):
        raise ConfigError("--to-folder needs the name of a folder")
    if args.to_folder and args.folder_prefix:
        raise ConfigError("give --to-folder or --folder-prefix, not both")


def _upload_account(
    args: argparse.Namespace, account: str, settings: ImapSettings
) -> UploadReport:
    meter = ProgressMeter("Uploading", unit="files", enabled=shows_progress(args))
    with meter:
        return upload_tree(
            args.tree,
            settings,
            account=account,
            folders=args.folders or (),
            dry_run=args.dry_run,
            progress=meter,
        )


def _chosen_accounts(args: argparse.Namespace) -> list[str]:
    """Return the accounts of --account, or the only one there is."""
    existing = _existing_accounts(args.tree)
    if args.accounts:
        return _known_accounts(args.accounts, existing)
    if len(existing) == 1:
        return existing
    raise ConfigError(
        "the mail home has several accounts; choose with --account: "
        + ", ".join(existing)
    )


def _existing_accounts(tree: str) -> list[str]:
    accounts = tree_accounts(tree)
    if not accounts:
        raise ConfigError(f"no mail found in {tree}")
    return accounts


def _known_accounts(wanted: Sequence[str], existing: Sequence[str]) -> list[str]:
    """Return the names as `existing` has them, each once.

    Raises `ConfigError` for one that is not there, before anybody has to type a
    password.
    """
    by_name = {name.lower(): name for name in existing}
    known: list[str] = []
    for name in wanted:
        account = by_name.get(name.lower())
        if account is None:
            raise ConfigError(f"no account {name!r}; there are: {', '.join(existing)}")
        if account not in known:
            known.append(account)
    return known


def _uploads_from_file(args: argparse.Namespace) -> list[tuple[str, ImapSettings]]:
    """Return each account of --logins with its login, all passwords known."""
    logins = read_logins(args.logins)
    listed = [login.account for login in logins]
    existing = _existing_accounts(args.tree)
    _known_accounts(listed, existing)
    chosen = _known_accounts(args.accounts or listed, listed)
    names = {name.lower() for name in chosen}
    uploads: list[tuple[str, ImapSettings]] = []
    for login in logins:
        if login.account.lower() not in names:
            continue
        if login.password_env:
            password = _environment_value(login.password_env)
        else:
            password = _ask_password(login.user, _server_of(args, login.user).host)
        settings = _imap_settings(args, login.user, _Secret(password=password))
        uploads.append((login.account, settings))
    return uploads


@dataclass(frozen=True)
class _Secret:
    """What a login takes: one of the three."""

    password: str | None = None
    token: str | None = None
    provider: Callable[[], str] | None = None


def _login_secret(args: argparse.Namespace) -> _Secret:
    login = microsoft_login(args)
    if login is not None:
        return _Secret(provider=login.token)
    if args.oauth2_token_env:
        return _Secret(token=_environment_value(args.oauth2_token_env))
    if args.password_env:
        return _Secret(password=_environment_value(args.password_env))
    return _Secret(password=_ask_password(args.user, _server_of(args, args.user).host))


def _ask_password(user: str, host: str) -> str:
    return getpass.getpass(f"Password for {user} at {host}: ")


def _imap_settings(
    args: argparse.Namespace, user: str, secret: _Secret
) -> ImapSettings:
    server = _server_of(args, user)
    return ImapSettings(
        host=server.host,
        user=user,
        password=secret.password,
        oauth2_token=secret.token,
        oauth2_token_provider=secret.provider,
        port=server.port,
        security=server.security,
        folder_prefix=args.folder_prefix or "",
        to_folder=args.to_folder or "",
    )


def _server_of(args: argparse.Namespace, user: str) -> Server:
    host = args.imap
    if host is None and args.oauth2 == "microsoft":
        host = MICROSOFT_HOST
    return server_for(user, host, args.port, args.security)


def _environment_value(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ConfigError(
            f"the environment variable {name} is not set in this window. Set it"
            f" in the same window before the command: in PowerShell"
            f' $env:{name} = "...", in Command Prompt set {name}=..., on'
            f" macOS and Linux export {name}=... (a variable made with setx is"
            f" seen only by windows opened afterwards). Or leave out the option"
            f" to be asked."
        )
    return value


def _print_upload_report(report: UploadReport) -> None:
    for folder, server_folder in report.folders.items():
        print(f"[folder] {folder} -> {server_folder}")
    for folder, reason in report.failures:
        print(f"[FAIL] {folder}: {reason}", file=sys.stderr)
    verb = "would be uploaded" if report.dry_run else "uploaded"
    print(
        f"{report.account}: {report.uploaded:,} emails {verb}"
        f" ({human_size(report.bytes_uploaded)}), {report.already:,} sent"
        f" before, {report.failed:,} refused",
        file=sys.stderr,
    )
