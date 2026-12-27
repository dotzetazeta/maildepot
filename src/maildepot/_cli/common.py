"""What the commands of the command line share: options, parsers, sources."""

from __future__ import annotations

import argparse
import datetime
import os
import sys
import textwrap
from collections.abc import Sequence

from maildepot._common import values as _values
from maildepot._common.values import full_path
from maildepot._exceptions import ConfigError
from maildepot._mail_data import MailData
from maildepot._owners.decision import BASIS_RECEIVED
from maildepot._owners.decision import BASIS_STORE
from maildepot._scan.choice import KINDS
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.members import not_opened_text
from maildepot._server.microsoft import MicrosoftLogin

__all__ = [
    "AppendAction",
    "Commands",
    "add_microsoft_options",
    "add_naming_options",
    "add_sources",
    "add_workers",
    "aliases_text",
    "basis_text",
    "command_parser",
    "failure_status",
    "find_mailboxes",
    "general_options",
    "mailboxes_from",
    "microsoft_login",
    "note_not_opened",
    "parse_date",
    "parse_size",
    "positive_number",
    "reading_options",
    "show_sign_in",
    "shows_progress",
    "usual_workers",
]

_HELP_WIDTH = 79
_MOST_WORKERS = 4
_SHOWN_ARCHIVES = 10


class AppendAction(argparse.Action):
    """Collect a repeated option; values from the command line replace the default.

    argparse's own `append` adds to the default, so a list from the
    configuration file could not be overridden.
    """

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        current = getattr(namespace, self.dest, None)
        items: list[object] = []
        if current is not None and current is not self.default:
            items = list(current)
        items.append(values)
        setattr(namespace, self.dest, items)


def parse_size(text: str) -> int:
    """Return a size such as `500M`, `2G` or `1.5GB` in bytes."""
    try:
        return _values.parse_size(text)
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def parse_date(text: str) -> datetime.datetime:
    """Return a date such as `2019-03-05`, `2019-03` or `2019` as a time in UTC."""
    try:
        return _values.parse_date(text)
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def find_mailboxes(
    args: argparse.Namespace, *, map_may_be_missing: bool = False
) -> list[Mailbox]:
    """Return the mail files in the command's SOURCE arguments, copies marked.

    Archives that were not looked into are named on standard error. With
    `map_may_be_missing`, an --account-map file that does not exist yet is
    skipped with a note: scan is the command that writes it.
    """
    mailboxes = mailboxes_from(args, map_may_be_missing=map_may_be_missing)
    found = list(mailboxes)
    note_not_opened(mailboxes.not_opened)
    return found


def mailboxes_from(
    args: argparse.Namespace, *, map_may_be_missing: bool = False
) -> MailData:
    """Return the `MailData` that the options of a command describe."""
    if not args.sources:
        raise ConfigError("give at least one SOURCE (or sources in maildepot.toml)")
    accounts = args.account_map or None
    if accounts and map_may_be_missing and not full_path(accounts).exists():
        print(
            f"maildepot: note: account map {accounts} does not exist"
            " yet, so accounts are named by the address their mail shows",
            file=sys.stderr,
        )
        accounts = None
    return MailData(
        *args.sources,
        kinds=args.kind or (),
        min_size=getattr(args, "min_file_size", None),
        exclude=args.exclude or (),
        archives=not args.no_archives,
        accounts=accounts,
        fallback_charset=args.fallback_charset,
        workers=getattr(args, "workers", 1),
        progress=shows_progress(args),
    )


def note_not_opened(paths: Sequence[str]) -> None:
    """Name archives that may hold mail but were not looked into."""
    for path in paths[:_SHOWN_ARCHIVES]:
        print(f"[note] {path}: {not_opened_text(path)}", file=sys.stderr)
    if len(paths) > _SHOWN_ARCHIVES:
        print(f"[note] {len(paths) - _SHOWN_ARCHIVES:,} more", file=sys.stderr)


def shows_progress(args: argparse.Namespace) -> bool:
    """Return whether progress meters are wanted and standard error is a terminal."""
    return not args.no_progress and sys.stderr.isatty()


def general_options() -> list[argparse.ArgumentParser]:
    """Return the options every command has, as argparse parents."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--config",
        metavar="FILE",
        help="read default options from FILE (default: maildepot.toml in the"
        " current directory, if there is one)",
    )
    parent.add_argument(
        "--no-progress",
        action="store_true",
        help="never show progress meters (default: shown on a terminal)",
    )
    parent.add_argument(
        "--fallback-charset",
        metavar="NAME",
        help="the charset of 8-bit text that says none and is not UTF-8, such as"
        " cp1254 (default: the code page of this system)",
    )
    parent.add_argument(
        "-v", "--verbose", action="store_true", help="also log debug messages"
    )
    return [parent]


def reading_options() -> list[argparse.ArgumentParser]:
    """Return the options of the commands that search directories for mail files."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--account-map",
        metavar="FILE",
        help="a JSON file of path pattern to account name (default: accounts"
        " are guessed)",
    )
    parent.add_argument(
        "--kind",
        action=AppendAction,
        metavar="KIND",
        help=f"use only files of this kind: {', '.join(KINDS)}; repeat for more"
        " (default: all)",
    )
    parent.add_argument(
        "--exclude",
        action=AppendAction,
        metavar="PATTERN",
        help="leave out files and directories named like PATTERN, such as"
        " node_modules or *.bak, or, with a slash, whose path is like it, such"
        " as D:/Windows; repeat for more (default: none)",
    )
    parent.add_argument(
        "--no-archives",
        action="store_true",
        help="do not look inside zip, tar.gz, gz and .7z archives (default: look;"
        " .7z needs the 7z extra)",
    )
    parent.add_argument(
        "--folder-names",
        metavar="FILE",
        help="a JSON file of more names of email folders to unify, such as"
        ' {"Skickat": "Sent"} (default: none)',
    )
    return [*general_options(), parent]


def command_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    parents: list[argparse.ArgumentParser],
    name: str,
    usage: str,
    summary: str,
    details: str,
    examples: str,
) -> argparse.ArgumentParser:
    """Add one command with its usage line, description and examples."""
    return commands.add_parser(
        name,
        prog=f"maildepot {name}",
        help=summary,
        usage=f"maildepot {usage}",
        description=textwrap.fill(
            f"{summary}. {details}", width=_HELP_WIDTH, break_on_hyphens=False
        ),
        epilog=examples,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=parents,
    )


Commands = argparse._SubParsersAction  # type: ignore[type-arg]


def add_sources(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "sources",
        nargs="*",
        metavar="SOURCE",
        help="a directory to search, or a single file",
    )


def positive_number(text: str) -> int:
    try:
        number = int(text)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"not a whole number above 0: {text!r}")
    return number


def usual_workers() -> int:
    """Return how many processes to use when nothing else is asked for."""
    return max(1, min(_MOST_WORKERS, (os.cpu_count() or 1) // 2))


def add_workers(
    command: argparse.ArgumentParser | argparse._ArgumentGroup, *, default: int = 1
) -> None:
    """Add --workers to a command that reads mail files."""
    text = str(default)
    if default > 1:
        text = "half the processors, at most 4"
    command.add_argument(
        "--workers",
        type=positive_number,
        default=default,
        metavar="N",
        help="read large PST and OST files with N processes; the result is the"
        f" same (default: {text})",
    )


def basis_text(basis: str) -> str:
    if basis == BASIS_RECEIVED:
        return "from received mail"
    if basis == BASIS_STORE:
        return "named by the data file"
    return "from sent mail"


def aliases_text(aliases: list[str]) -> str:
    if not aliases:
        return ""
    return "; also " + ", ".join(aliases)


def add_naming_options(
    command: argparse.ArgumentParser | argparse._ArgumentGroup,
) -> None:
    command.add_argument(
        "--keep-folder-names",
        action="store_true",
        help="show email folders by their original names, not as merge renames them"
        " (default: rename)",
    )
    command.add_argument(
        "--no-gmail-labels",
        action="store_true",
        help="show a Gmail Takeout file as one email folder (default: place each"
        " email by its labels)",
    )


def failure_status(failed: dict[str, str]) -> int:
    """Name the mail files that could not be read; return the exit status."""
    for location, reason in failed.items():
        print(f"[FAIL] {location}: {reason}", file=sys.stderr)
    if failed:
        return 1
    return 0


def add_microsoft_options(group: argparse._ActionsContainer) -> None:
    """Add `--oauth2` and what belongs to it."""
    group.add_argument(
        "--oauth2",
        choices=("microsoft",),
        metavar="PROVIDER",
        help="sign in with OAuth 2.0 in a browser: microsoft, for Microsoft 365"
        " and Outlook.com, which accept no passwords (default: a password)",
    )
    group.add_argument(
        "--oauth2-client-id",
        metavar="ID",
        help="the application (client) ID of your app registration in Microsoft"
        " Entra, for --oauth2 microsoft (required with it; see docs/online.md)",
    )
    group.add_argument(
        "--oauth2-tenant",
        default="common",
        metavar="NAME",
        help="common, consumers (Outlook.com), organizations, or your tenant ID"
        " or domain (default: common)",
    )
    group.add_argument(
        "--oauth2-browser",
        action="store_true",
        help="open the sign-in page on this computer, without a code, as many"
        " organizations require (default: show a code to enter on any device)",
    )
    group.add_argument(
        "--oauth2-cache",
        metavar="FILE",
        help="keep the sign-in in FILE, so that the next run asks nothing; keep"
        " FILE private, and use one for each person (default: update keeps it in the"
        " password store of the computer, and upload signs in at each run)",
    )


def microsoft_login(args: argparse.Namespace) -> MicrosoftLogin | None:
    """Return the sign-in that was asked for with `--oauth2`, if any."""
    if args.oauth2 is None:
        if args.oauth2_client_id and args.oauth2_client_id != args.config_values.get(
            "oauth2_client_id"
        ):
            raise ConfigError("--oauth2-client-id belongs to --oauth2 microsoft")
        return None
    return MicrosoftLogin(
        args.oauth2_client_id or "",
        tenant=args.oauth2_tenant,
        cache=args.oauth2_cache,
        browser=args.oauth2_browser,
        show=show_sign_in,
    )


def show_sign_in(message: str) -> None:
    """Show a text of the sign-in, at once and apart from the output."""
    print(message, file=sys.stderr, flush=True)
