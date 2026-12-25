"""The `index` command."""

from __future__ import annotations

import argparse
import sys

from maildepot._cli.common import Commands
from maildepot._cli.common import add_naming_options
from maildepot._cli.common import add_workers
from maildepot._cli.common import command_parser
from maildepot._cli.common import failure_status
from maildepot._cli.common import find_mailboxes
from maildepot._cli.common import shows_progress
from maildepot._search.index import INDEX_FILE_NAME
from maildepot._search.index import build_index

__all__ = [
    "add_index_command",
]

_INDEX_EXAMPLES = """\
examples:
  maildepot index E:/Mail
  maildepot index D:/Backups E:/Mail --index D:/mail.sqlite
  maildepot find --index D:/mail.sqlite --from grace --subject invoice

Run the same command again to bring the index up to date: only sources that
changed are read again.
"""


def add_index_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `index` command."""
    command = command_parser(
        commands,
        parents,
        "index",
        "index SOURCE... [--index FILE] [options]",
        "Build or update a search index of the mail files in SOURCE",
        "The index is an SQLite file of the headers, body text and attachment"
        " names of every email, for find --index. Sources already indexed and"
        " not changed since are not read again.",
        _INDEX_EXAMPLES,
    )
    command.add_argument(
        "sources",
        nargs="*",
        metavar="SOURCE",
        help="a directory to search, or a single file",
    )
    command.add_argument(
        "--index",
        default=INDEX_FILE_NAME,
        metavar="FILE",
        help=f"the index file to write (default: {INDEX_FILE_NAME} in the"
        " current directory)",
    )
    add_naming_options(command)
    add_workers(command)
    command.set_defaults(
        handler=_run_index,
        interrupt_note="run the same command again to finish the index",
    )
    return command


def _run_index(args: argparse.Namespace) -> int:
    sources = find_mailboxes(args)
    report = build_index(
        args.index,
        sources,
        keep_folder_names=args.keep_folder_names,
        gmail_labels=not args.no_gmail_labels,
        fallback_charset=args.fallback_charset,
        workers=args.workers,
        show_progress=shows_progress(args),
    )
    print(
        f"{report.path}: {report.messages:,} emails added from"
        f" {report.indexed:,} sources, {report.unchanged:,} sources unchanged,"
        f" {report.failed:,} unreadable",
        file=sys.stderr,
    )
    return failure_status(report.failures)
