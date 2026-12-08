"""What the commands of the command line share: options, parsers, sources."""

from __future__ import annotations

import argparse
import datetime
import re
import sys
import textwrap
from pathlib import Path

from crawler import ProgressMeter

from maildepot._exceptions import ConfigError
from maildepot._sources import AccountMap
from maildepot._sources import MailboxSource
from maildepot._sources import find_sources
from maildepot._sources import mark_copies

__all__ = [
    "AppendAction",
    "command_parser",
    "find_mailboxes",
    "general_options",
    "parse_date",
    "parse_size",
    "reading_options",
    "shows_progress",
]

_HELP_WIDTH = 79
_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?)i?b?\s*$", re.IGNORECASE)
_SIZE_FACTORS = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}
_DATE_FORMATS = ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m", "%Y")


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
    match = _SIZE.match(text)
    if match is None:
        raise argparse.ArgumentTypeError(f"not a size: {text!r} (try 500M or 2G)")
    number = float(match.group(1))
    factor = _SIZE_FACTORS[match.group(2).lower()]
    return int(number * factor)


def parse_date(text: str) -> datetime.datetime:
    """Return a date such as `2019-03-05`, `2019-03` or `2019` as a time in UTC."""
    cleaned = text.strip()
    for pattern in _DATE_FORMATS:
        try:
            moment = datetime.datetime.strptime(cleaned, pattern)
        except ValueError:
            continue
        return moment.replace(tzinfo=datetime.timezone.utc)
    raise argparse.ArgumentTypeError(
        f"not a date: {text!r} (try 2019-03-05, 2019-03 or 2019)"
    )


def find_mailboxes(
    args: argparse.Namespace, *, map_may_be_missing: bool = False
) -> list[MailboxSource]:
    """Return the mailboxes in the command's SOURCE arguments, copies marked.

    With `map_may_be_missing`, an --account-map file that does not exist yet is
    skipped with a note: scan is the command that writes it.
    """
    if not args.sources:
        raise ConfigError("give at least one SOURCE (or sources in maildepot.toml)")
    account_map = None
    if args.account_map:
        if map_may_be_missing and not Path(args.account_map).exists():
            print(
                f"maildepot: note: account map {args.account_map} does not exist"
                " yet, so accounts are named by the address their mail shows",
                file=sys.stderr,
            )
        else:
            account_map = AccountMap.from_file(args.account_map)
    enabled = shows_progress(args)
    with ProgressMeter("Searching", unit="files", enabled=enabled) as meter:
        sources = find_sources(
            args.sources,
            include_archives=not args.no_archives,
            account_map=account_map,
            progress=meter,
        )
    with ProgressMeter("Comparing files", unit="MB", enabled=enabled) as meter:
        return mark_copies(sources, progress=meter)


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
    """Return the options of the commands that search directories for mailboxes."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--account-map",
        metavar="FILE",
        help="a JSON file of path pattern to account name (default: accounts"
        " are guessed)",
    )
    parent.add_argument(
        "--no-archives",
        action="store_true",
        help="do not look inside zip, tar.gz and gz archives (default: look)",
    )
    parent.add_argument(
        "--folder-names",
        metavar="FILE",
        help="a JSON file of more folder names to unify, such as"
        ' {"Envoyés": "Sent"} (default: none)',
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
