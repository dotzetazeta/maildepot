"""The `upload` command."""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from crawler.tools import ProgressMeter
from crawler.tools import human_size

from maildepot._cli.common import AppendAction
from maildepot._cli.common import Commands
from maildepot._cli.common import command_parser
from maildepot._cli.common import positive_number
from maildepot._cli.common import shows_progress
from maildepot._exceptions import ConfigError
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._scan.tree import tree_accounts
from maildepot._upload.imap import ImapSettings
from maildepot._upload.microsoft import MicrosoftLogin
from maildepot._upload.upload import UploadReport
from maildepot._upload.upload import upload_tree

__all__ = [
    "add_upload_command",
]

_SECURITY_CHOICES = ("ssl", "starttls", "none")


_UPLOAD_EXAMPLES = """\
examples:
  maildepot upload E:/Mail --imap imap.gmail.com --user ali@gmail.com --dry-run
  maildepot upload E:/Mail --account ali@gmail.com --imap imap.gmail.com \\
      --user ali@gmail.com --password-env MAIL_PASSWORD
  maildepot upload E:/Mail --account ali@acme.com --imap outlook.office365.com \\
      --user ali@acme.com --oauth2 microsoft --oauth2-client-id CLIENT_ID \\
      --oauth2-cache D:/Keys/acme-token.json
  maildepot upload E:/Mail --account ali@outlook.com --imap outlook.office365.com \\
      --user ali@outlook.com --oauth2 microsoft --oauth2-client-id CLIENT_ID \\
      --oauth2-tenant consumers
  maildepot upload E:/Mail --imap imap.example.com --user ali \\
      --oauth2-token-env MAIL_TOKEN
  maildepot upload E:/Mail --imap mail.example.com --user ali --folder Inbox \\
      --folder Sent/2019 --folder-prefix "Old mail"
  maildepot upload E:/Mail --imap localhost --port 1143 --security none --user ali

Without --password-env, --oauth2 or --oauth2-token-env the password is asked
for. Gmail needs an app password (2-Step Verification on). Microsoft 365 and
Outlook.com accept no passwords: --oauth2 microsoft prints a code to enter at
microsoft.com/devicelogin, with the client ID of an app registration (see the
README). A message is sent once: run the command again after an interruption.
"""


def add_upload_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `upload` command."""
    command = command_parser(
        commands,
        parents,
        "upload",
        "upload TREE --imap HOST --user NAME [options]",
        "Copy the mail of one account of a merged tree to an IMAP server",
        "Each folder of the tree becomes a folder on the server; Sent, Drafts,"
        " Trash, Junk and Archives go to the server's own folders of that"
        " kind. Messages keep their read state and date. What was sent is"
        f" kept in TREE/{STATE_DIR_NAME}/upload-state.sqlite, so a second run"
        " sends only what is new. Contacts and calendars are not uploaded.",
        _UPLOAD_EXAMPLES,
    )
    command.add_argument(
        "tree", nargs="?", metavar="TREE", help="the tree a merge wrote"
    )
    _add_server_options(command)
    command.add_argument(
        "--account",
        metavar="NAME",
        help="the account directory of TREE to upload (default: the only one)",
    )
    command.add_argument(
        "--folder",
        dest="folders",
        action=AppendAction,
        metavar="FOLDER",
        help="upload only this folder and its subfolders, such as Inbox or"
        " Sent/2019; repeat for more (default: every folder)",
    )
    command.add_argument(
        "--dry-run",
        action="store_true",
        help="log in and list the folders that would be used, send nothing"
        " (default: send)",
    )
    command.set_defaults(
        handler=_run_upload,
        interrupt_note="run the same command again to send the rest",
    )
    return command


def _add_server_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("--imap", metavar="HOST", help="the IMAP server (required)")
    command.add_argument("--user", metavar="NAME", help="the login name (required)")
    command.add_argument(
        "--port",
        type=positive_number,
        metavar="N",
        help="the server port (default: 993 for ssl, 143 otherwise)",
    )
    command.add_argument(
        "--security",
        choices=_SECURITY_CHOICES,
        default="ssl",
        help="ssl, starttls, or none for a server on this computer" " (default: ssl)",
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
    command.add_argument(
        "--oauth2",
        choices=("microsoft",),
        metavar="PROVIDER",
        help="sign in with OAuth 2.0 in a browser: microsoft, for Microsoft 365"
        " and Outlook.com, which accept no passwords (default: a password)",
    )
    command.add_argument(
        "--oauth2-client-id",
        metavar="ID",
        help="the application (client) ID of your app registration in Microsoft"
        " Entra, for --oauth2 microsoft (required with it; see docs/upload.md)",
    )
    command.add_argument(
        "--oauth2-tenant",
        default="common",
        metavar="NAME",
        help="common, consumers (Outlook.com), organizations, or your tenant ID"
        " or domain (default: common)",
    )
    command.add_argument(
        "--oauth2-cache",
        metavar="FILE",
        help="keep the sign-in in FILE, so that the next run needs no code; keep"
        " FILE private (default: sign in each run)",
    )
    command.add_argument(
        "--folder-prefix",
        default="",
        metavar="NAME",
        help="put every folder that is not special below this folder, such as"
        ' "Old mail" (default: none)',
    )


def _run_upload(args: argparse.Namespace) -> int:
    if not args.tree:
        raise ConfigError("give the TREE to upload")
    if not args.imap or not args.user:
        raise ConfigError("give the server with --imap HOST and --user NAME")
    account = args.account
    if account is None:
        account = _only_account(args.tree)
    settings = _imap_settings(args)
    meter = ProgressMeter("Uploading", unit="files", enabled=shows_progress(args))
    with meter:
        report = upload_tree(
            args.tree,
            settings,
            account=account,
            folders=args.folders or (),
            dry_run=args.dry_run,
            progress=meter,
        )
    _print_upload_report(report)
    if report.failed:
        return 1
    return 0


def _only_account(tree: str) -> str:
    accounts = tree_accounts(tree)
    if len(accounts) == 1:
        return accounts[0]
    if not accounts:
        raise ConfigError(f"no mail found in {tree}")
    raise ConfigError(
        "the tree has several accounts; choose one with --account: "
        + ", ".join(accounts)
    )


def _imap_settings(args: argparse.Namespace) -> ImapSettings:
    password = None
    token = None
    provider = None
    if args.oauth2 == "microsoft":
        login = MicrosoftLogin(
            args.oauth2_client_id or "",
            tenant=args.oauth2_tenant,
            cache=args.oauth2_cache,
            show=_show_sign_in,
        )
        provider = login.token
    elif args.oauth2_token_env:
        token = _environment_value(args.oauth2_token_env)
    elif args.password_env:
        password = _environment_value(args.password_env)
    else:
        password = getpass.getpass(f"Password for {args.user} at {args.imap}: ")
    return ImapSettings(
        host=args.imap,
        user=args.user,
        password=password,
        oauth2_token=token,
        oauth2_token_provider=provider,
        port=args.port,
        security=args.security,
        folder_prefix=args.folder_prefix,
    )


def _show_sign_in(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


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
        f"{report.account}: {report.uploaded:,} messages {verb}"
        f" ({human_size(report.bytes_uploaded)}), {report.already:,} sent"
        f" before, {report.failed:,} refused",
        file=sys.stderr,
    )
