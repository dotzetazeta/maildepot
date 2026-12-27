"""The `update` command."""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from maildepot._cli.common import AppendAction
from maildepot._cli.common import Commands
from maildepot._cli.common import add_microsoft_options
from maildepot._cli.common import add_workers
from maildepot._cli.common import command_parser
from maildepot._cli.common import microsoft_login
from maildepot._cli.common import parse_size
from maildepot._cli.common import positive_number
from maildepot._cli.common import show_sign_in
from maildepot._cli.common import shows_progress
from maildepot._common.values import full_path
from maildepot._exceptions import ConfigError
from maildepot._server.passwords import is_installed
from maildepot._update.logins import Passwords
from maildepot._update.logins import add_login
from maildepot._update.logins import add_microsoft_login
from maildepot._update.logins import new_login
from maildepot._update.logins import remove_login
from maildepot._update.online_state import Login
from maildepot._update.report import SourceUpdate
from maildepot._update.report import UpdateReport
from maildepot._update.sources import add_source
from maildepot._update.sources import list_sources
from maildepot._update.sources import remove_source
from maildepot._update.update import UpdateOptions
from maildepot._update.update import update_home

__all__ = ["add_update_command", "terminal_passwords"]

_UPDATE_EXAMPLES = """\
examples:
  maildepot update E:/Mail
  maildepot update E:/Mail --dry-run
  maildepot update E:/Mail --show-sources
  maildepot update E:/Mail --add-source D:/Thunderbird
  maildepot update E:/Mail --add-login emma@gmail.com
  maildepot update E:/Mail --add-login emma --imap imap.example.com
  maildepot update E:/Online --add-login emma@gmail.com
  maildepot update E:/Mail --add-login emma@company.example --oauth2 microsoft \\
      --oauth2-client-id CLIENT_ID --oauth2-browser
  maildepot update E:/Mail --local-only
  maildepot update E:/Mail --max-per-day 1G
  maildepot update E:/Mail --remove-login emma@gmail.com

E:/Online need not exist: the first account makes a mail home there.
Gmail and iCloud need an app password, and Microsoft 365 and Outlook.com a sign-in;
docs/online.md shows how to get either.
Run the command every week, by hand or with the Windows Task Scheduler.
"""


def add_update_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `update` command."""
    command = command_parser(
        commands,
        parents,
        "update",
        "update MAIL_HOME [options]",
        "Add new emails from the places a mail home was made from",
        "Searches the directories and files of earlier merges again, reads only mail"
        " files that are new or changed, and downloads new emails from the online"
        " accounts added with --add-login. Online, everything is only read. Emails"
        " that you delete there or on the disk stay in the mail home. Checks the files"
        " it wrote, and exits with 1 when something could not be read or is wrong.",
        _UPDATE_EXAMPLES,
    )
    command.add_argument(
        "tree",
        nargs="?",
        metavar="MAIL_HOME",
        help="the mail home a merge wrote, or a new directory for --add-login",
    )
    _add_source_options(command)
    _add_login_options(command)
    _add_run_options(command)
    command.set_defaults(
        handler=_run_update,
        interrupt_note="run the same command again to go on",
    )
    return command


def _add_source_options(command: argparse.ArgumentParser) -> None:
    group = command.add_argument_group("where to look")
    group.add_argument(
        "--show-sources",
        action="store_true",
        help="list the places and online accounts, and do nothing else"
        " (default: update)",
    )
    group.add_argument(
        "--add-source",
        action=AppendAction,
        metavar="PATH",
        help="from now on also look at this directory or file; repeat for more"
        " (default: those of earlier merges)",
    )
    group.add_argument(
        "--remove-source",
        action=AppendAction,
        metavar="PATH",
        help="no longer look at this directory or file, and do nothing else; its"
        " emails stay in the mail home; repeat for more (default: none)",
    )


def _add_login_options(command: argparse.ArgumentParser) -> None:
    group = command.add_argument_group("online accounts")
    group.add_argument(
        "--add-login",
        metavar="USER",
        help="from now on also download from this online account, such as"
        " emma@gmail.com; asks for its app password, or signs in with --oauth2; with an"
        " account that was added before, change that (default: those added before)",
    )
    group.add_argument(
        "--remove-login",
        metavar="USER",
        help="forget this online account and its password, and do nothing else; its"
        " emails stay in the mail home (default: none)",
    )
    group.add_argument(
        "--imap",
        metavar="HOST",
        help="the IMAP server of --add-login (default: known for Gmail, iCloud,"
        " Outlook.com, Yahoo, AOL, Yandex, Fastmail, and Proton Mail Bridge)",
    )
    group.add_argument(
        "--account",
        metavar="NAME",
        help="the account of the mail home for the emails of --add-login (default: its"
        " address)",
    )
    group.add_argument(
        "--port",
        type=positive_number,
        metavar="N",
        help="the server port of --add-login (default: that of the provider,"
        " otherwise 993 for ssl and 143 for the others)",
    )
    group.add_argument(
        "--security",
        choices=("ssl", "starttls", "none"),
        help="for --add-login: ssl, starttls, or none for a server on this computer"
        " (default: that of the provider, otherwise ssl)",
    )
    group.add_argument(
        "--password-env",
        metavar="VAR",
        help="for --add-login: read the password from this environment variable at each"
        " update (default: ask once, and keep it in the password store of the"
        " computer)",
    )
    add_microsoft_options(group)


def _add_run_options(command: argparse.ArgumentParser) -> None:
    group = command.add_argument_group("this run")
    group.add_argument(
        "--dry-run",
        action="store_true",
        help="count what is new, write nothing (default: write)",
    )
    group.add_argument(
        "--local-only",
        action="store_true",
        help="leave out the online accounts (default: update them too)",
    )
    group.add_argument(
        "--max-per-day",
        type=parse_size,
        metavar="SIZE",
        help="download at most SIZE from each online account in 24 hours, such as 1G;"
        " the next run goes on (default: 2 GB for Gmail, no limit for others)",
    )
    group.add_argument(
        "--accept-changes",
        action="store_true",
        help="go on although the mail files of the mail home were changed since the"
        " last merge, as by a mail program, and add the emails that are"
        " gone from them again (default: stop and name them)",
    )
    add_workers(group)


def terminal_passwords() -> Passwords:
    """Return passwords from the store, or typed by the person at the terminal."""

    def ask(login: Login) -> str | None:
        if not sys.stdin.isatty():
            return None
        return getpass.getpass(f"App password for {login.user} at {login.host}: ")

    # A scheduled run must not wait for a sign-in that nobody does.
    return Passwords(ask=ask, show=show_sign_in if sys.stdin.isatty() else None)


def _run_update(args: argparse.Namespace) -> int:
    if not args.tree:
        raise ConfigError("give the MAIL_HOME to update")
    home = full_path(args.tree)
    if args.remove_source or args.remove_login:
        _remove(home, args)
        return 0
    if args.show_sources:
        _show_sources(home)
        return 0
    if not args.add_login:
        _check_login_only(args)
    for path in args.add_source or ():
        add_source(home, path)
    passwords = terminal_passwords()
    if args.add_login:
        _add_login(home, args, passwords)
    report = update_home(
        home,
        UpdateOptions(
            dry_run=args.dry_run,
            online=not args.local_only,
            accept_changes=args.accept_changes,
            max_per_day=args.max_per_day,
            workers=args.workers,
            fallback_charset=args.fallback_charset,
            show_progress=shows_progress(args),
            passwords=passwords,
        ),
    )
    _print_update_report(report)
    if report.failures:
        return 1
    return 0


def _check_login_only(args: argparse.Namespace) -> None:
    for name in ("imap", "account", "port", "password_env", "oauth2"):
        if getattr(args, name) is not None:
            option = name.replace("_", "-")
            raise ConfigError(f"--{option} belongs to --add-login USER")


def _remove(home: Path, args: argparse.Namespace) -> None:
    for path in args.remove_source or ():
        if not remove_source(home, path):
            raise ConfigError(f"{path} is not one of the places; see --show-sources")
        print(f"no longer looks at {path}; its emails stay")
    if args.remove_login:
        if not remove_login(home, args.remove_login):
            raise ConfigError(
                f"{args.remove_login} is not one of the online accounts; see"
                " --show-sources"
            )
        print(f"forgot {args.remove_login} and its password; its emails stay")


def _show_sources(home: Path) -> None:
    paths, logins = list_sources(home)
    for path in paths:
        note = "" if Path(path).exists() else "  (not there now)"
        print(f"{path}{note}")
    for login in logins:
        print(f"{login.user} at {login.host}, account {login.account}")
    if not paths and not logins:
        print("no places; add one with --add-source PATH or --add-login USER")


def _add_login(home: Path, args: argparse.Namespace, passwords: Passwords) -> None:
    microsoft = microsoft_login(args)
    if microsoft is not None and args.password_env:
        raise ConfigError("give --oauth2 microsoft or --password-env, not both")
    login = new_login(
        args.add_login,
        host=args.imap,
        account=args.account,
        port=args.port,
        security=args.security,
        password_env=args.password_env,
        microsoft=microsoft.app if microsoft is not None else None,
    )
    if microsoft is not None:
        add_microsoft_login(home, login, microsoft)
        print(f"added {login.user} at {login.host}", file=sys.stderr)
        if microsoft.cache is not None:
            print("the sign-in is kept in the configured cache file", file=sys.stderr)
        else:
            print(
                "the sign-in is kept in the password store of this computer",
                file=sys.stderr,
            )
        return
    is_saved = add_login(home, login, passwords)
    print(f"added {login.user} at {login.host}", file=sys.stderr)
    if is_saved:
        print("its password is in the password store of this computer", file=sys.stderr)
    elif login.password_env is None:
        advice = "this computer has no password store that can be used"
        if not is_installed():
            advice = (
                'to save it, run pip install "maildepot[online]", then add the account'
                " again"
            )
        print(
            f"its password is not saved, so each update asks for it; {advice}",
            file=sys.stderr,
        )


def _print_update_report(report: UpdateReport) -> None:
    width = max([len(source.name) for source in report.sources], default=0)
    for source in report.sources:
        print(f"{source.name:<{width}}  {_source_text(source)}")
    for problem in report.problems:
        print(f"[FAIL] {problem}", file=sys.stderr)
    if report.dry_run:
        end = "nothing was written"
    elif report.problems:
        end = f"{len(report.problems):,} files are not as they were just written"
    elif report.failures:
        end = "what was written is checked; the lines marked [FAIL] need a look"
    else:
        end = "what was written is checked"
    print(f"{report.added:,} new emails; {end}", file=sys.stderr)


def _source_text(source: SourceUpdate) -> str:
    text = f"{source.added:,} new emails"
    if source.waiting:
        text += f", {source.waiting:,} wait for the next run (daily limit)"
    if source.unreadable:
        text += f", {source.unreadable:,} cannot be read"
    if source.error is not None:
        text = f"[FAIL] {source.error}"
        if source.added:
            text += f" ({source.added:,} new emails before that)"
    return text
