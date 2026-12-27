"""The options that choose emails, shared by `find` and `summary`."""

from __future__ import annotations

import argparse

from maildepot._cli.common import AppendAction
from maildepot._cli.common import parse_date
from maildepot._cli.common import parse_size
from maildepot._search.filters import MessageFilter

__all__ = ["add_filters", "message_filter_from"]


def add_filters(command: argparse.ArgumentParser) -> None:
    """Add the filter options to a command."""
    _add_text_filters(command)
    _add_other_filters(command)


def message_filter_from(args: argparse.Namespace) -> MessageFilter:
    """Return the filter the find options describe."""
    return MessageFilter(
        senders=tuple(args.senders or ()),
        recipients=tuple(args.recipients or ()),
        people=tuple(args.people or ()),
        subjects=tuple(args.subjects or ()),
        bodies=tuple(args.bodies or ()),
        texts=tuple(args.texts or ()),
        has_attachments=args.has_attachments,
        attachment_names=tuple(args.attachment_names or ()),
        min_size=args.min_size,
        max_size=args.max_size,
        after=args.after,
        before=args.before,
        accounts=tuple(args.accounts or ()),
        folders=tuple(args.folders or ()),
        unread=args.unread,
        regex=args.regex,
    )


def _add_text_filters(command: argparse.ArgumentParser) -> None:
    group = command.add_argument_group("filters")
    texts = (
        ("--person", "people", "TEXT", "the sender or a recipient"),
        ("--from", "senders", "TEXT", "the sender, name or address"),
        ("--to", "recipients", "TEXT", "a recipient (To, Cc, Bcc), name or address"),
        ("--subject", "subjects", "TEXT", "the subject"),
        ("--body", "bodies", "TEXT", "the body text"),
        ("--text", "texts", "TEXT", "any of these or an attachment name"),
    )
    for flag, dest, metavar, what in texts:
        group.add_argument(
            flag,
            dest=dest,
            action=AppendAction,
            metavar=metavar,
            help=f"{what} contains TEXT; repeat for more (default: any)",
        )
    group.add_argument(
        "--regex",
        action="store_true",
        help="the TEXT values are regular expressions, matched without regard"
        " to case (default: plain text)",
    )
    group.add_argument(
        "--attachment-name",
        dest="attachment_names",
        action=AppendAction,
        metavar="PATTERN",
        help="an attachment is named like PATTERN, such as *.pdf; repeat for"
        " more (default: any)",
    )


def _add_other_filters(command: argparse.ArgumentParser) -> None:
    group = command.add_argument_group("more filters")
    attachments = group.add_mutually_exclusive_group()
    attachments.add_argument(
        "--has-attachments",
        dest="has_attachments",
        action="store_const",
        const=True,
        help="only emails with attachments (default: any)",
    )
    attachments.add_argument(
        "--no-attachments",
        dest="has_attachments",
        action="store_const",
        const=False,
        help="only emails without attachments (default: any)",
    )
    reading = group.add_mutually_exclusive_group()
    reading.add_argument(
        "--unread",
        dest="unread",
        action="store_const",
        const=True,
        help="only unread emails (default: any)",
    )
    reading.add_argument(
        "--read",
        dest="unread",
        action="store_const",
        const=False,
        help="only read emails (default: any)",
    )
    group.add_argument(
        "--min-size",
        type=parse_size,
        metavar="SIZE",
        help="at least SIZE, such as 5M (default: any)",
    )
    group.add_argument(
        "--max-size",
        type=parse_size,
        metavar="SIZE",
        help="at most SIZE, such as 100K (default: any)",
    )
    group.add_argument(
        "--after",
        type=parse_date,
        metavar="DATE",
        help="sent on or after DATE, such as 2019-03-05, 2019-03"
        " or 2019 (default: any)",
    )
    group.add_argument(
        "--before",
        type=parse_date,
        metavar="DATE",
        help="sent before DATE (default: any)",
    )
    group.add_argument(
        "--account",
        dest="accounts",
        action=AppendAction,
        metavar="PATTERN",
        help="the account is like PATTERN, such as emma@*; repeat"
        " for more (default: any)",
    )
    group.add_argument(
        "--folder",
        dest="folders",
        action=AppendAction,
        metavar="PATTERN",
        help="the email folder is like PATTERN, such as Inbox or"
        " Inbox/*; repeat for more (default: any)",
    )
