"""The `verify` command."""

from __future__ import annotations

import argparse
import sys

from maildepot._cli.common import Commands
from maildepot._cli.common import add_workers
from maildepot._cli.common import command_parser
from maildepot._cli.common import shows_progress
from maildepot._cli.common import usual_workers
from maildepot._exceptions import ConfigError
from maildepot._merge.verify import VerifyReport
from maildepot._merge.verify import verify_tree

__all__ = [
    "add_verify_command",
]

_VERIFY_EXAMPLES = """\
examples:
  maildepot verify E:/Mail
  maildepot verify E:/Mail --deep
  maildepot verify E:/Mail --deep --fallback-charset cp1254
"""


def add_verify_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `verify` command."""
    command = command_parser(
        commands,
        parents,
        "verify",
        "verify MAIL_HOME [options]",
        "Check that a mail home is complete and unchanged",
        "Every file the merges wrote must exist with its size, and every mbox"
        " file must hold the number of emails written to it. With --deep,"
        " every source is read again and each of its emails must be in the"
        " mail home, as itself or as a duplicate left out. A mail file the merge could"
        " not read is a problem too. Changes nothing. Exits"
        " with 1 when a problem is found.",
        _VERIFY_EXAMPLES,
    )
    command.add_argument(
        "tree", nargs="?", metavar="MAIL_HOME", help="the mail home a merge wrote"
    )
    command.add_argument(
        "--deep",
        action="store_true",
        help="also read every source again (default: check the mail home only)",
    )
    add_workers(command, default=usual_workers())
    command.set_defaults(handler=_run_verify, interrupt_note="nothing was changed")
    return command


def _run_verify(args: argparse.Namespace) -> int:
    if not args.tree:
        raise ConfigError("give the MAIL_HOME to verify")
    report = verify_tree(
        args.tree,
        deep=args.deep,
        fallback_charset=args.fallback_charset,
        workers=args.workers,
        show_progress=shows_progress(args),
    )
    _print_verify_report(report)
    if report.is_ok:
        return 0
    return 1


def _print_verify_report(report: VerifyReport) -> None:
    for problem in report.problems:
        print(f"[{problem.kind}] {problem.path}: {problem.detail}")
    text = f"{report.files:,} files and {report.messages:,} emails checked"
    if report.sources:
        text += (
            f", {report.sources:,} sources with {report.source_messages:,}"
            " emails read again"
        )
    if report.is_ok:
        text += "; no problems found"
    else:
        text += f"; {len(report.problems):,} problems found"
    print(text, file=sys.stderr)
