"""The `missing` command."""

from __future__ import annotations

import argparse
import sys

from maildepot._cli.common import Commands
from maildepot._cli.common import add_sources
from maildepot._cli.common import add_workers
from maildepot._cli.common import command_parser
from maildepot._cli.common import failure_status
from maildepot._cli.common import mailboxes_from
from maildepot._cli.common import usual_workers
from maildepot._cli.output import EmailPrinter
from maildepot._cli.output import add_form_options
from maildepot._exceptions import ConfigError
from maildepot._exceptions import IncompleteError
from maildepot._mail_home import MailHome
from maildepot._search.email import found_message_facts

__all__ = ["add_missing_command"]

_MISSING_EXAMPLES = """\
examples:
  maildepot missing D:/Old --from E:/Mail
  maildepot missing D:/Old/outlook.pst F:/Backup --from E:/Mail --csv > missing.csv
  maildepot missing D:/Old --from E:/Mail --json --workers 4

To add what is missing, merge the same SOURCE into the mail home:
  maildepot merge D:/Old --to E:/Mail
"""


def add_missing_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `missing` command."""
    command = command_parser(
        commands,
        parents,
        "missing",
        "missing SOURCE... --from MAIL_HOME [options]",
        "List the emails in SOURCE that MAIL_HOME does not hold",
        "Use it before you delete an old backup. The mail files of MAIL_HOME are read,"
        " not the records of a merge. Exits with 0 only when nothing is missing"
        " and everything could be read.",
        _MISSING_EXAMPLES,
    )
    add_sources(command)
    command.add_argument(
        "--from",
        dest="tree",
        metavar="MAIL_HOME",
        help="the mail home a merge wrote (required)",
    )
    add_form_options(command)
    add_workers(command, default=usual_workers())
    command.set_defaults(handler=_run_missing, interrupt_note="nothing was changed")
    return command


def _run_missing(args: argparse.Namespace) -> int:
    if not args.tree:
        raise ConfigError("give the mail home to compare with, as --from MAIL_HOME")
    mailboxes = mailboxes_from(args)
    failed: dict[str, str] = {}
    try:
        missing = mailboxes.missing_from(MailHome(args.tree))
    except IncompleteError as exc:
        missing = exc.done
        failed = exc.failed
    printer = EmailPrinter(args)
    for email in missing:
        printer.add(found_message_facts(email))
    printer.close()
    if missing:
        noun = "email is" if len(missing) == 1 else "emails are"
        text = f"{len(missing):,} {noun} missing from {args.tree}"
    else:
        text = f"nothing is missing from {args.tree}"
    if failed:
        text += "; what could not be read may hold more"
    print(text, file=sys.stderr)
    status = failure_status(failed)
    if missing:
        return 1
    return status
