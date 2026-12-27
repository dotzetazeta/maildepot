"""The `summary` command."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Callable
from collections.abc import Iterable
from dataclasses import dataclass

from crawler.tools import human_size

from maildepot._cli.common import Commands
from maildepot._cli.common import add_sources
from maildepot._cli.common import add_workers
from maildepot._cli.common import command_parser
from maildepot._cli.common import failure_status
from maildepot._cli.common import find_mailboxes
from maildepot._cli.common import positive_number
from maildepot._cli.filters import add_filters
from maildepot._cli.filters import message_filter_from
from maildepot._cli.find import add_index_option
from maildepot._cli.find import prefer_typed_input
from maildepot._cli.find import search_sources
from maildepot._cli.output import add_form_options
from maildepot._exceptions import ConfigError
from maildepot._messages.headers import address_of
from maildepot._search.index import search_index
from maildepot._search.message import FoundMessage

__all__ = ["add_summary_command"]

_SUMMARY_EXAMPLES = """\
examples:
  maildepot summary E:/Mail
  maildepot summary E:/Mail --by sender,year
  maildepot summary E:/Mail --by account,folder --csv > folders.csv
  maildepot summary D:/Backups --by month --after 2019 --before 2021
  maildepot summary E:/Mail --by sender --has-attachments --limit 20
  maildepot summary --index mail.sqlite --by sender --text invoice
"""


@dataclass
class _Row:
    emails: int = 0
    size: int = 0


def _sender(found: FoundMessage) -> str:
    return address_of(found.sender) or found.sender or "(none)"


def _year(found: FoundMessage) -> str:
    return "undated" if found.date is None else f"{found.date.year:04d}"


def _month(found: FoundMessage) -> str:
    if found.date is None:
        return "undated"
    return f"{found.date.year:04d}-{found.date.month:02d}"


def _account(found: FoundMessage) -> str:
    return found.account


def _folder(found: FoundMessage) -> str:
    return "/".join(found.folder) or "-"


_FIELDS: dict[str, Callable[[FoundMessage], str]] = {
    "sender": _sender,
    "year": _year,
    "month": _month,
    "account": _account,
    "folder": _folder,
}
# Dates are listed in their order, everything else by the number of emails.
_DATE_FIELDS = frozenset({"year", "month"})


def add_summary_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `summary` command."""
    command = command_parser(
        commands,
        parents,
        "summary",
        "summary [SOURCE...] [--by FIELDS] [filters] [options]",
        "Count the emails in SOURCE, or in a search index, and their size per"
        " sender, year, month, account or email folder",
        "Each email is counted once, even if several backups hold it. The filters"
        " are those of the find command.",
        _SUMMARY_EXAMPLES,
    )
    add_sources(command)
    add_index_option(command)
    command.add_argument(
        "--by",
        type=_fields,
        default=("account", "year"),
        metavar="FIELDS",
        help="what to count by, comma separated: sender, year, month, account,"
        " folder (default: account,year)",
    )
    command.add_argument(
        "--limit",
        type=positive_number,
        metavar="N",
        help="show only the first N rows (default: all)",
    )
    add_form_options(command)
    add_filters(command)
    add_workers(command)
    command.set_defaults(
        handler=_run_summary,
        interrupt_note="nothing was changed",
        all=False,
        keep_folder_names=False,
        no_gmail_labels=False,
    )
    return command


def _fields(text: str) -> tuple[str, ...]:
    names: list[str] = []
    for part in text.split(","):
        name = part.strip().lower()
        if name not in _FIELDS:
            choices = ", ".join(_FIELDS)
            raise argparse.ArgumentTypeError(f"unknown field {name!r}; use {choices}")
        if name not in names:
            names.append(name)
    return tuple(names)


def _run_summary(args: argparse.Namespace) -> int:
    prefer_typed_input(args)
    if not args.sources and not args.index:
        raise ConfigError(
            "give at least one SOURCE, or --index FILE (or sources in maildepot.toml)"
        )
    failed: dict[str, str] = {}
    message_filter = message_filter_from(args)
    if args.index:
        charset = args.fallback_charset
        found = search_index(args.index, message_filter, fallback_charset=charset)
    else:
        found = search_sources(args, find_mailboxes(args), message_filter, failed)
    rows, total = _count(found, args.by)
    shown = rows if args.limit is None else rows[: args.limit]
    if args.json:
        _print_json(args.by, shown)
    elif args.csv:
        _print_csv(args.by, shown)
    else:
        _print_table(args.by, shown)
    print(f"{total.emails:,} emails, {human_size(total.size)}", file=sys.stderr)
    if len(shown) < len(rows):
        print(f"{len(rows) - len(shown):,} more rows", file=sys.stderr)
    return failure_status(failed)


def _count(
    found: Iterable[FoundMessage], fields: tuple[str, ...]
) -> tuple[list[tuple[tuple[str, ...], _Row]], _Row]:
    """Return the rows in the order to show them, and the total."""
    counts: dict[tuple[str, ...], _Row] = {}
    total = _Row()
    for message in found:
        key: list[str] = []
        for name in fields:
            key.append(_FIELDS[name](message))
        for row in (counts.setdefault(tuple(key), _Row()), total):
            row.emails += 1
            row.size += message.size
    rows = list(counts.items())
    if fields[0] in _DATE_FIELDS or "account" in fields:
        rows.sort(key=_by_name)
    else:
        rows.sort(key=_by_count)
    return rows, total


def _by_name(row: tuple[tuple[str, ...], _Row]) -> tuple[str, ...]:
    return tuple(name.lower() for name in row[0])


def _by_count(row: tuple[tuple[str, ...], _Row]) -> tuple[int, tuple[str, ...]]:
    return -row[1].emails, _by_name(row)


def _print_json(
    fields: tuple[str, ...], rows: list[tuple[tuple[str, ...], _Row]]
) -> None:
    listed: list[dict[str, object]] = []
    for key, row in rows:
        entry: dict[str, object] = dict(zip(fields, key, strict=True))
        entry["emails"] = row.emails
        entry["size"] = row.size
        listed.append(entry)
    print(json.dumps(listed, indent=2, ensure_ascii=False))


def _print_csv(
    fields: tuple[str, ...], rows: list[tuple[tuple[str, ...], _Row]]
) -> None:
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow([*fields, "emails", "size"])
    for key, row in rows:
        writer.writerow([*key, row.emails, row.size])


def _print_table(
    fields: tuple[str, ...], rows: list[tuple[tuple[str, ...], _Row]]
) -> None:
    widths: list[int] = []
    for position, name in enumerate(fields):
        width = len(name)
        for key, _row in rows:
            width = max(width, len(key[position]))
        widths.append(width)
    print(_table_line(fields, widths, "emails", "size"))
    for key, row in rows:
        print(_table_line(key, widths, f"{row.emails:,}", human_size(row.size)))


def _table_line(
    cells: tuple[str, ...], widths: list[int], emails: str, size: str
) -> str:
    parts: list[str] = []
    for cell, width in zip(cells, widths, strict=True):
        parts.append(f"{cell:<{width}}")
    parts.append(f"{emails:>9}")
    parts.append(f"{size:>9}")
    return "  ".join(parts)
