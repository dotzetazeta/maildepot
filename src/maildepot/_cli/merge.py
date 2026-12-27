"""The `merge` command."""

from __future__ import annotations

import argparse
import sys

from crawler.tools import human_size

from maildepot._cli.common import Commands
from maildepot._cli.common import add_sources
from maildepot._cli.common import add_workers
from maildepot._cli.common import aliases_text
from maildepot._cli.common import basis_text
from maildepot._cli.common import command_parser
from maildepot._cli.common import mailboxes_from
from maildepot._cli.common import note_not_opened
from maildepot._cli.common import parse_size
from maildepot._cli.common import positive_number
from maildepot._cli.common import shows_progress
from maildepot._exceptions import ConfigError
from maildepot._mail_data import search_of
from maildepot._merge.items import parse_item_kinds
from maildepot._merge.options import MergeOptions
from maildepot._merge.places import remember_merge
from maildepot._merge.results import MergeReport
from maildepot._merge.run import merge_mailboxes
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._messages.duplicates import DEDUP_SCOPES
from maildepot._messages.folder_names import parse_collapse

__all__ = [
    "add_merge_command",
]

_MERGE_EXAMPLES = """\
examples:
  maildepot merge D:/Backups --to E:/Mail --dry-run
  maildepot merge D:/Backups --to E:/Mail
  maildepot merge D:/Backups E:/Old --to E:/Mail --workers 4
  maildepot merge D:/Old/outlook.pst --to E:/Outlook --no-dedup
  maildepot merge D:/Backups --to E:/Mail --scope account --merge-aliases
  maildepot merge D:/Backups --to E:/Mail --account-map accounts.json
  maildepot merge D:/Backups --to E:/Mail --split-by-year --max-size 2G
  maildepot merge D:/Backups --to E:/Mail --include contacts,calendar
  maildepot merge D:/Backups --to E:/Mail --collapse Inbox,Sent
  maildepot merge D:/Backups --to E:/Mail --keep-folder-names --no-gmail-labels
  maildepot merge D:/Backups --to E:/Mail --keep-account-names --no-archives
  maildepot merge D:/Backups --to E:/Mail --csv-encoding utf-8
  maildepot merge E:/New --to E:/Mail --accept-changes

Run the same command again after an interruption: the merge goes on from its
last checkpoint. Run it with more sources to add them to the mail home. If a mail
program changed the mail home since, the merge stops before it writes anything and
names the files; --accept-changes goes on with the mail home as it is now.

An account map is a JSON object of pattern to account name, matched against
each source path (archive!/member for archive members), first match wins:
  {"*/outlook*.pst": "emma@example.com", "*/imap.gmail.com/*": "you@gmail.com"}
"""


def add_merge_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `merge` command."""
    command = command_parser(
        commands,
        parents,
        "merge",
        "merge SOURCE... --to DEST [options]",
        "Convert, deduplicate and merge the mail files in SOURCE into DEST",
        "Names each account by the address of its mail, so the files of one"
        " person merge into one account whatever they are called. Writes"
        " DEST/<account>/<folder> mbox files (those inside it in <folder>.sbd"
        f" directories), other Outlook items in DEST/_items/<account>, and the"
        f" reports DEST/{STATE_DIR_NAME}/sources.csv, duplicates.csv,"
        " issues.csv, summary.json and report.html. DEST must be new, empty"
        " or a mail home an earlier merge wrote: an interrupted merge goes on from"
        " its last checkpoint, and new sources are added.",
        _MERGE_EXAMPLES,
    )
    add_sources(command)
    command.add_argument(
        "--to",
        metavar="DEST",
        dest="destination",
        help="the mail home to write (required)",
    )
    command.add_argument(
        "--dry-run",
        action="store_true",
        help="read and count everything, write nothing (default: write)",
    )
    command.add_argument(
        "--accept-changes",
        action="store_true",
        help="go on although the mail files of DEST were changed since the last"
        " merge, as by a mail program: mail added to them counts as merged, and"
        " mail no longer in them is added again (default: stop and name them)",
    )
    _add_dedup_options(command)
    _add_layout_options(command)
    _add_run_options(command)
    command.set_defaults(
        handler=_run_merge,
        interrupt_note="run the same command again to go on from the last"
        " checkpoint",
    )
    return command


def _add_dedup_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--scope",
        choices=DEDUP_SCOPES,
        default="folder",
        help="where duplicates are looked for: the same email folder of an account,"
        " the whole account, or everywhere (default: folder)",
    )
    command.add_argument(
        "--no-dedup",
        action="store_true",
        help="keep every copy (default: remove duplicates)",
    )
    command.add_argument(
        "--keep-account-names",
        action="store_true",
        help="do not name accounts by the address of their mail; keep the names"
        " from the paths (default: name by address)",
    )
    command.add_argument(
        "--merge-aliases",
        action="store_true",
        help="make one account of addresses the mail shows to belong to one"
        " person (default: one account per address)",
    )


def _add_layout_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--keep-folder-names",
        action="store_true",
        help="do not rename well-known email folders such as Sent Items to Sent"
        " (default: rename)",
    )
    command.add_argument(
        "--no-gmail-labels",
        action="store_true",
        help="keep a Gmail Takeout file as one email folder (default: place each"
        " email by its labels)",
    )
    command.add_argument(
        "--split-by-year",
        action="store_true",
        help="write each email folder as one per year, such as"
        " Inbox.sbd/2019 (default: one file per email folder)",
    )
    command.add_argument(
        "--max-size",
        type=parse_size,
        metavar="SIZE",
        help="start a new file (Inbox-002, Inbox-003, ...) before a file grows"
        " past SIZE, such as 2G or 500M (default: no limit)",
    )
    command.add_argument(
        "--collapse",
        type=_collapse,
        default=frozenset(),
        metavar="FOLDERS",
        help="merge the email folders inside these into them, comma"
        " separated, such as Inbox,Sent (Inbox.sbd/A goes to Inbox), or all"
        " (default: keep them)",
    )
    command.add_argument(
        "--include",
        type=_item_kinds,
        default=frozenset(),
        metavar="KINDS",
        help="also keep these Outlook items, comma separated: contacts (.vcf),"
        " calendar and tasks (.ics), notes (.md), other (.jsonl), or all"
        " (default: email only)",
    )


def _add_run_options(command: argparse.ArgumentParser) -> None:
    add_workers(command)
    command.add_argument(
        "--checkpoint-every",
        type=positive_number,
        default=1000,
        metavar="N",
        help="save the progress every N items, to go on from after an"
        " interruption (default: 1000)",
    )
    command.add_argument(
        "--csv-encoding",
        default="utf-8-sig",
        metavar="NAME",
        help="the encoding of the CSV reports (default: utf-8-sig, UTF-8 that"
        " Excel opens)",
    )


def _item_kinds(text: str) -> frozenset[str]:
    try:
        return parse_item_kinds(text)
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _collapse(text: str) -> frozenset[str]:
    try:
        return parse_collapse(text)
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _run_merge(args: argparse.Namespace) -> int:
    if not args.destination:
        raise ConfigError("give the mail home to write with --to DEST")
    mailboxes = mailboxes_from(args)
    sources = list(mailboxes)
    note_not_opened(mailboxes.not_opened)
    if not sources:
        print("maildepot: no mail files found", file=sys.stderr)
        return 1
    options = MergeOptions(
        deduplicate=not args.no_dedup,
        scope=args.scope,
        keep_folder_names=args.keep_folder_names,
        gmail_labels=not args.no_gmail_labels,
        collapse=args.collapse,
        split_by_year=args.split_by_year,
        max_file_size=args.max_size,
        name_by_address=not args.keep_account_names,
        merge_aliases=args.merge_aliases,
        include=args.include,
        workers=args.workers,
        checkpoint_every=args.checkpoint_every,
        csv_encoding=args.csv_encoding,
        fallback_charset=args.fallback_charset,
    )
    report = merge_mailboxes(
        sources,
        args.destination,
        options,
        dry_run=args.dry_run,
        accept_changes=args.accept_changes,
        not_opened=mailboxes.not_opened,
        show_progress=shows_progress(args),
    )
    if not args.dry_run:
        remember_merge(args.destination, search_of(mailboxes), options)
    _print_merge_report(report)
    if report.errors:
        return 1
    return 0


def _print_merge_report(report: MergeReport) -> None:
    for result in report.results:
        source = result.source
        if result.status == "failed":
            print(f"[FAIL] {source.location}: {result.error}", file=sys.stderr)
        elif result.status == "copy":
            print(f"[copy] {source.location} (same as {source.copy_of})")
        elif result.status == "done":
            print(f"[done] {source.location}: merged before, not changed since")
        else:
            print(
                f"[ok]   {source.location}: {result.written:,} written,"
                f" {result.duplicates:,} duplicates, {result.items:,} items,"
                f" {result.skipped:,} not kept, {result.errors:,} unreadable"
            )
    _print_merge_addresses(report)
    verb = "would be written" if report.dry_run else "written"
    print(
        f"{report.messages:,} items read, {report.written:,} emails {verb}"
        f" ({human_size(report.bytes_written)} in {len(report.files):,} files),"
        f" {report.duplicates:,} duplicates, {_items_text(report)},"
        f" {report.skipped:,} not kept, {report.errors:,} errors,"
        f" {report.issues:,} with issues",
        file=sys.stderr,
    )
    if report.resumed:
        print(
            f"added to an earlier merge: {report.added:,} new emails {verb}",
            file=sys.stderr,
        )
    if not report.dry_run:
        print(f"reports: {report.destination}/{STATE_DIR_NAME}", file=sys.stderr)


def _print_merge_addresses(report: MergeReport) -> None:
    for account, address in sorted(report.addresses.items()):
        basis = basis_text(report.address_bases.get(account, ""))
        aliases = aliases_text(report.address_aliases.get(account, []))
        if account == address:
            print(f"[addr] {account}: {basis}{aliases}")
        else:
            print(f"[addr] {account}: {address}, {basis}{aliases}")


def _items_text(report: MergeReport) -> str:
    if not report.items:
        return "0 other items"
    parts = []
    for kind, count in sorted(report.items.items()):
        parts.append(f"{count:,} {kind}")
    return ", ".join(parts)
