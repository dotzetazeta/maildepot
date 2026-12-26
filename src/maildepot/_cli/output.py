"""Print found emails as lines, CSV rows or JSON."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Sequence
from typing import Any

from crawler.tools import human_size

from maildepot._search.message import FoundMessage

__all__ = ["EmailPrinter", "add_form_options"]

_CSV_COLUMNS = (
    "date",
    "from",
    "to",
    "subject",
    "size",
    "unread",
    "attachments",
    "account",
    "folder",
    "source",
    "number",
    "message_id",
)


class _FormAction(argparse.Action):
    """A flag for one form, which takes back the other one of the configuration file."""

    def __init__(self, option_strings: list[str], dest: str, help: str) -> None:
        super().__init__(
            option_strings, dest, nargs=0, const=True, default=False, help=help
        )

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        namespace.csv = self.dest == "csv"
        namespace.json = self.dest == "json"


def add_form_options(
    command: argparse.ArgumentParser | argparse._ArgumentGroup,
) -> None:
    """Add --csv and --json."""
    form = command.add_mutually_exclusive_group()
    form.add_argument(
        "--csv", action=_FormAction, help="print CSV rows (default: lines)"
    )
    form.add_argument(
        "--json", action=_FormAction, help="print a JSON list (default: lines)"
    )


class EmailPrinter:
    """Print found messages as lines, CSV rows or one JSON list."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.count = 0
        self._json = args.json
        self._rows: list[dict[str, object]] = []
        self._csv = None
        if args.csv:
            self._csv = csv.writer(sys.stdout)
            self._csv.writerow(_CSV_COLUMNS)

    def add(self, found: FoundMessage) -> None:
        """Print one email, or keep it for `close`."""
        self.count += 1
        row = _row(found)
        if self._json:
            self._rows.append(row)
        elif self._csv is not None:
            self._csv.writerow([row[column] for column in _CSV_COLUMNS])
        else:
            print(_line(found))

    def close(self) -> None:
        """Print the JSON list."""
        if self._json:
            print(json.dumps(self._rows, indent=2, ensure_ascii=False))


def _row(found: FoundMessage) -> dict[str, object]:
    date = found.date.isoformat() if found.date is not None else ""
    return {
        "date": date,
        "from": found.sender,
        "to": found.recipients,
        "subject": found.subject,
        "size": found.size,
        "unread": found.unread,
        "attachments": "; ".join(found.attachments),
        "account": found.account,
        "folder": "/".join(found.folder),
        "source": found.source.location,
        "number": found.number,
        "message_id": found.message_id,
    }


def _line(found: FoundMessage) -> str:
    date = found.date.strftime("%Y-%m-%d %H:%M") if found.date else "????-??-??"
    folder = "/".join(found.folder) or "-"
    subject = found.subject or "(no subject)"
    return (
        f"{date}  {found.sender}  {subject}  [{found.account}/{folder},"
        f" {human_size(found.size)}]"
    )
