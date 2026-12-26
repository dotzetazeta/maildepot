"""The `free-space` command."""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from crawler.tools import human_size

from maildepot._cli.common import Commands
from maildepot._cli.common import command_parser
from maildepot._cli.common import failure_status
from maildepot._cli.common import shows_progress
from maildepot._cli.filters import add_filters
from maildepot._cli.filters import message_filter_from
from maildepot._cli.update import terminal_passwords
from maildepot._common.values import full_path
from maildepot._exceptions import ConfigError
from maildepot._free_space.lists import new_list_path
from maildepot._free_space.lists import read_list
from maildepot._free_space.lists import write_kept
from maildepot._free_space.lists import write_list
from maildepot._free_space.plan import FreeSpaceOptions
from maildepot._free_space.plan import plan_free_space
from maildepot._free_space.report import FreeSpaceReport
from maildepot._free_space.report import OnlineCopy
from maildepot._free_space.trash import LOG_NAME
from maildepot._free_space.trash import move_to_trash
from maildepot._merge.places import home_state
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._reading.settings import ReadingSettings
from maildepot._search.filters import MessageFilter
from maildepot._server.providers import GOOGLE_HOST
from maildepot._update.logins import Passwords

__all__ = ["add_free_space_command"]

KEPT_NAME = "kept-online.csv"
_FILTERS = (
    "people",
    "senders",
    "recipients",
    "subjects",
    "bodies",
    "texts",
    "attachment_names",
    "has_attachments",
    "unread",
    "min_size",
    "max_size",
    "after",
    "before",
    "accounts",
    "folders",
)

_FREE_SPACE_EXAMPLES = """\
examples:
  maildepot free-space E:/Mail
  maildepot free-space E:/Mail --before 2020-01-01
  maildepot free-space E:/Mail --min-size 10M --write-list big.csv
  maildepot free-space E:/Mail --delete-list big.csv
  maildepot free-space E:/Mail --before 2020-01-01 --delete
  maildepot free-space E:/Mail --before 2020-01-01 --delete --second-copy F:/Mail

A list is a CSV file for Excel or any editor, one email per row. To keep an email
online, change delete to keep in its row, or remove the row. --delete-list then
moves only the rows that still say delete.
"""


def add_free_space_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `free-space` command."""
    command = command_parser(
        commands,
        parents,
        "free-space",
        "free-space MAIL_HOME [filters] [options]",
        "Find emails online that the mail home holds, and move them to the trash there",
        "Compares the online accounts of update with the mail files of the mail home,"
        " which are read for this. Without --delete or --delete-list it only reports."
        " With one of them, it shows the list, asks for the number of emails, checks"
        " each email again and moves it to the trash of the online account. The trash"
        " is never emptied; Gmail and iCloud do that after 30 days. Exits with 1 when"
        " something could not be read or moved.",
        _FREE_SPACE_EXAMPLES,
    )
    command.add_argument(
        "tree", nargs="?", metavar="MAIL_HOME", help="the mail home a merge wrote"
    )
    add_filters(command)
    group = command.add_argument_group("deleting online")
    group.add_argument(
        "--write-list",
        metavar="FILE",
        help="write the emails that can go to this new CSV file, to look at and edit"
        " (default: only count them)",
    )
    group.add_argument(
        "--delete",
        action="store_true",
        help="move the emails found to the trash online, after you typed their number;"
        " needs at least one filter (default: only report)",
    )
    group.add_argument(
        "--delete-list",
        metavar="FILE",
        help="move the emails of an edited list to the trash online, after you typed"
        " their number (default: only report)",
    )
    group.add_argument(
        "--include-starred",
        action="store_true",
        help="starred emails can go too (default: they stay online)",
    )
    group.add_argument(
        "--second-copy",
        metavar="DIR",
        help="only emails that this copy of the mail home, such as one on another"
        " disk, holds too (default: the mail home is enough)",
    )
    command.set_defaults(
        handler=_run_free_space,
        interrupt_note=f"emails moved so far are in {STATE_DIR_NAME}/{LOG_NAME};"
        " run the same command again for the rest",
    )
    return command


def _run_free_space(args: argparse.Namespace) -> int:
    message_filter = _checked_filter(args)
    home = full_path(args.tree)
    with home_state(home):
        pass
    only: frozenset[int] | None = None
    if args.delete_list:
        only = read_list(home, full_path(args.delete_list))
    passwords = terminal_passwords()
    second = full_path(args.second_copy) if args.second_copy else None
    report = plan_free_space(
        home,
        FreeSpaceOptions(
            message_filter,
            passwords,
            ReadingSettings(
                fallback_charset=args.fallback_charset, progress=shows_progress(args)
            ),
            include_starred=args.include_starred,
            second_copy=second,
            only=only,
        ),
    )
    _print_plan(home, report)
    if only is not None and len(report.emails) < len(only):
        missing = len(only) - len(report.emails)
        print(f"{missing:,} emails of the list stay online; they are not safe or gone")
    path = _write_list(home, args, report)
    status = failure_status(report.failures)
    if not (args.delete or args.delete_list) or not report.emails:
        return status
    question = _question(report, path, has_second_copy=second is not None)
    if not _is_confirmed(question, len(report.emails)):
        print("nothing was moved", file=sys.stderr)
        return 1
    return _move(home, report, passwords, args)


def _checked_filter(args: argparse.Namespace) -> MessageFilter:
    """Return the filter; raises `ConfigError` for options that do not go together."""
    if not args.tree:
        raise ConfigError("give the MAIL_HOME to compare with")
    config = args.config_values
    for name in ("delete", "delete_list"):
        if name in config:
            option = name.replace("_", "-")
            raise ConfigError(f"--{option} works only when it is typed, not in a file")
    given = _given_filters(args)
    typed = [name for name in given if getattr(args, name) is not config.get(name)]
    if args.delete_list:
        if typed or args.delete or args.write_list:
            raise ConfigError(
                "--delete-list moves what the list says; leave out filters, --delete"
                " and --write-list"
            )
        _check_terminal()
        return MessageFilter()
    if args.delete and not given:
        raise ConfigError(
            "--delete needs at least one filter, such as --before 2020-01-01, so that a"
            " whole account is never emptied by accident"
        )
    if args.delete:
        _check_terminal()
    if args.write_list and full_path(args.write_list).exists():
        raise ConfigError(f"{args.write_list} exists; nothing is overwritten")
    return message_filter_from(args)


def _given_filters(args: argparse.Namespace) -> list[str]:
    """Return the filters that choose something, by the names in `args`."""
    given: list[str] = []
    for name in _FILTERS:
        if getattr(args, name) is not None:
            given.append(name)
    return given


def _print_plan(home: Path, report: FreeSpaceReport) -> None:
    safe: dict[str, list[OnlineCopy]] = {}
    for email in report.emails:
        safe.setdefault(email.user, []).append(email)
    for user, emails in safe.items():
        size = human_size(sum(email.size for email in emails))
        print(f"{user}: {len(emails):,} emails, {size}, are safe in the mail home")
    if not safe:
        print("no email online that matches is safe in the mail home")
    reasons = Counter(item.reason for item in report.kept)
    for reason, count in reasons.most_common():
        print(f"{count:,} stay online: {reason}")
    if report.kept:
        path = home / STATE_DIR_NAME / KEPT_NAME
        write_kept(path, report.kept)
        print(f"they are listed in {path.as_posix()}")
    if report.not_downloaded:
        print(
            f"{report.not_downloaded:,} emails are not downloaded yet; run maildepot"
            " update first"
        )


def _write_list(
    home: Path, args: argparse.Namespace, report: FreeSpaceReport
) -> Path | None:
    """Write the list that was asked for, or the one a deletion always writes."""
    if args.delete_list:
        return full_path(args.delete_list)
    if not report.emails:
        return None
    if args.write_list:
        path = full_path(args.write_list)
    elif args.delete:
        path = new_list_path(home)
    else:
        return None
    write_list(home, path, report.emails)
    print(f"the list of the {len(report.emails):,} emails: {path.as_posix()}")
    return path


def _question(
    report: FreeSpaceReport, path: Path | None, *, has_second_copy: bool
) -> str:
    count = len(report.emails)
    lines = [""]
    if not has_second_copy:
        lines.append(
            "After this, the mail home is the only copy. With --second-copy DIR, a copy"
            " on another disk is checked too."
        )
    hosts = {email.host.lower() for email in report.emails}
    if GOOGLE_HOST in hosts:
        lines.append("In Gmail, an email in the trash is gone from all its labels.")
    ending = "stop"
    if path is not None:
        ending = f"stop and look at {path.as_posix()}"
    lines.append(
        f"Type {count} to move them to the trash online, or press Enter to {ending}: "
    )
    return "\n".join(lines)


def _check_terminal() -> None:
    """Raise `ConfigError` when nobody is there to confirm a deletion."""
    if not sys.stdin.isatty():
        raise ConfigError(
            "a person has to type the number of emails, so this needs a terminal;"
            " a scheduled run cannot delete"
        )


def _is_confirmed(question: str, count: int) -> bool:
    """Return whether a person typed the number; there is no way around it."""
    try:
        answer = input(question)
    except EOFError:
        return False
    return answer.strip().replace(",", "") == str(count)


def _move(
    home: Path, report: FreeSpaceReport, passwords: Passwords, args: argparse.Namespace
) -> int:
    kept_before = len(report.kept)
    report.failures.clear()
    move_to_trash(home, report, passwords, show_progress=shows_progress(args))
    size = human_size(sum(email.size for email in report.moved))
    print(f"moved {len(report.moved):,} emails, {size}, to the trash online")
    for item in report.kept[kept_before:]:
        print(f"[kept] {item.email.subject}: {item.reason}")
    log = home / STATE_DIR_NAME / LOG_NAME
    if report.moved:
        print(f"each of them is named in {log.as_posix()}")
        print("the space is free when the trash is emptied, by you or after 30 days")
    if failure_status(report.failures) or len(report.kept) > kept_before:
        return 1
    return 0
