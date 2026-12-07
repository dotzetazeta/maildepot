"""The commands that search mail: find and index."""

from __future__ import annotations

import argparse
import csv
import json
import sys
import tempfile
from collections.abc import Iterable
from collections.abc import Iterator
from pathlib import Path

from crawler import ProgressMeter
from crawler import human_size

from maildepot._cli_common import AppendAction
from maildepot._cli_common import command_parser
from maildepot._cli_common import find_mailboxes
from maildepot._cli_common import parse_date
from maildepot._cli_common import parse_size
from maildepot._cli_common import shows_progress
from maildepot._exceptions import ConfigError
from maildepot._export import EXPORT_FORMATS
from maildepot._export import RENDERERS
from maildepot._export import AttachmentStore
from maildepot._export import Exporter
from maildepot._find import FoundMessage
from maildepot._find import MessageFilter
from maildepot._find import find_messages
from maildepot._index import INDEX_FILE_NAME
from maildepot._index import build_index
from maildepot._index import load_messages
from maildepot._index import search_index

__all__ = ["add_find_command", "add_index_command"]

Commands = argparse._SubParsersAction  # type: ignore[type-arg]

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

_FIND_EXAMPLES = """\
examples:
  maildepot find D:/Backups --from ali --after 2019-01-01
  maildepot find E:/Mail --subject invoice --subject fatura --has-attachments
  maildepot find E:/Mail --text "quarterly report" --account "ali@*"
  maildepot find E:/Mail --body "çağrı" --folder "Inbox/*" --unread
  maildepot find E:/Mail --regex --subject "^(re|fw): .*contract"
  maildepot find E:/Mail --attachment-name "*.pdf" --min-size 5M --csv > big.csv
  maildepot find E:/Mail --to boss@acme.com --before 2015 --json --limit 20
  maildepot find E:/Mail --from bank --export D:/Found --format pdf
  maildepot find E:/Mail --from bank --export D:/Found --format html
  maildepot find E:/Mail --from bank --export D:/Found --format pdf \\
      --renderer browser
  maildepot find E:/Mail --subject offer --export D:/Found --format png \\
      --renderer xhtml2pdf
  maildepot find E:/Mail --from bank --export D:/Found --format eml --flat \\
      --with-attachments
  maildepot find E:/Mail --attachment-name "*.jpg" --attachments-to D:/Photos
  maildepot find --index mail.sqlite --text invoice --export D:/Found --dry-run
  maildepot find D:/Backups --all --keep-folder-names --no-gmail-labels

Text is found without regard to case or accents: "cagri" finds "Çağrı".
Repeat an option to accept any of its values; give several options to need
all of them. Each email is listed once, even if several backups hold it,
unless --all is given.
"""

_INDEX_EXAMPLES = """\
examples:
  maildepot index E:/Mail
  maildepot index D:/Backups E:/Mail --index D:/mail.sqlite
  maildepot find --index D:/mail.sqlite --from ali --subject invoice

Run the same command again to bring the index up to date: only sources that
changed are read again.
"""


def add_find_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `find` command."""
    command = command_parser(
        commands,
        parents,
        "find",
        "find [SOURCE...] [filters] [options]",
        "Search the mailboxes in SOURCE, or a search index, and export what is"
        " found",
        "Lists each matching email with its date, sender, subject, account and"
        " folder; with --export, writes them as .eml, mbox, text, Markdown,"
        " HTML, PDF or PNG files. Sources are read as they are, so any backup"
        " or a merged tree can be searched; an index made with the index"
        " command answers at once.",
        _FIND_EXAMPLES,
    )
    command.add_argument(
        "sources",
        nargs="*",
        metavar="SOURCE",
        help="a directory to search, or a single file (not with --index)",
    )
    _add_text_filters(command)
    _add_other_filters(command)
    _add_output_options(command)
    _add_export_options(command)
    command.set_defaults(handler=_run_find, interrupt_note="the export is partial")
    return command


def add_index_command(
    commands: Commands, parents: list[argparse.ArgumentParser]
) -> argparse.ArgumentParser:
    """Add the `index` command."""
    command = command_parser(
        commands,
        parents,
        "index",
        "index SOURCE... [--index FILE] [options]",
        "Build or update a search index of the mailboxes in SOURCE",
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
    _add_naming_options(command)
    command.set_defaults(
        handler=_run_index,
        interrupt_note="run the same command again to finish the index",
    )
    return command


def _add_text_filters(command: argparse.ArgumentParser) -> None:
    group = command.add_argument_group("filters")
    texts = (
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
        help="the account is like PATTERN, such as ali@*; repeat"
        " for more (default: any)",
    )
    group.add_argument(
        "--folder",
        dest="folders",
        action=AppendAction,
        metavar="PATTERN",
        help="the folder is like PATTERN, such as Inbox or"
        " Inbox/*; repeat for more (default: any)",
    )


def _add_output_options(command: argparse.ArgumentParser) -> None:
    group = command.add_argument_group("output")
    group.add_argument(
        "--index",
        metavar="FILE",
        help="search this index instead of reading SOURCE (default: read)",
    )
    group.add_argument(
        "--all",
        action="store_true",
        help="list an email once per copy found (default: once)",
    )
    form = group.add_mutually_exclusive_group()
    form.add_argument(
        "--csv", action="store_true", help="print CSV rows (default: lines)"
    )
    form.add_argument(
        "--json", action="store_true", help="print a JSON list (default: lines)"
    )
    group.add_argument(
        "--limit",
        type=int,
        metavar="N",
        help="stop after N emails (default: no limit)",
    )
    _add_naming_options(group)


def _add_naming_options(
    command: argparse.ArgumentParser | argparse._ArgumentGroup,
) -> None:
    command.add_argument(
        "--keep-folder-names",
        action="store_true",
        help="show folders by their original names, not as merge renames them"
        " (default: rename)",
    )
    command.add_argument(
        "--no-gmail-labels",
        action="store_true",
        help="show a Gmail Takeout file as one folder (default: place each"
        " message by its labels)",
    )


def _add_export_options(command: argparse.ArgumentParser) -> None:
    group = command.add_argument_group("export")
    group.add_argument(
        "--export",
        metavar="DIR",
        help="write the emails found to DIR/<account>/<folder> (default: only"
        " list them)",
    )
    group.add_argument(
        "--format",
        choices=EXPORT_FORMATS,
        default="eml",
        help="the export format: eml, mbox, txt, md, html (the email as written,"
        " with its images), pdf or png (default: eml)",
    )
    group.add_argument(
        "--renderer",
        choices=RENDERERS,
        default="text",
        help="how pdf and png files are made: text (the body as text, images"
        " below; pdf extra), browser (as on screen, printed by Edge or Chrome;"
        " browser extra) or xhtml2pdf (the email's layout without a browser,"
        " simpler; xhtml2pdf extra) (default: text)",
    )
    group.add_argument(
        "--browser",
        metavar="NAME",
        help="for --renderer browser: msedge, chrome, chromium or a browser"
        " program file (default: Edge, then Chrome, then Playwright's Chromium)",
    )
    group.add_argument(
        "--remote-content",
        action="store_true",
        help="let html, pdf and png files load images and styles from the"
        " internet, which tells senders the email was opened (default: block"
        " them, as mail programs do)",
    )
    group.add_argument(
        "--flat",
        action="store_true",
        help="write every file straight into DIR (default: by account and" " folder)",
    )
    group.add_argument(
        "--with-attachments",
        action="store_true",
        help="save the attachments of each email in a directory next to it"
        " (default: no)",
    )
    group.add_argument(
        "--pdf-font",
        metavar="FILE",
        help="a TrueType font for the text and xhtml2pdf renderers (default:"
        " Arial, Segoe UI, Calibri or DejaVu Sans, the first found)",
    )
    group.add_argument(
        "--attachments-to",
        metavar="DIR",
        help="save each different attachment once in DIR, with a manifest.csv"
        " of where each was found (default: no)",
    )
    group.add_argument(
        "--dry-run",
        action="store_true",
        help="list what would be written, write nothing (default: write)",
    )
    group.add_argument(
        "--csv-encoding",
        default="utf-8-sig",
        metavar="NAME",
        help="the encoding of --csv output and manifest.csv (default:"
        " utf-8-sig, UTF-8 that Excel opens)",
    )


def message_filter_from(args: argparse.Namespace) -> MessageFilter:
    """Return the filter the find options describe."""
    return MessageFilter(
        senders=tuple(args.senders or ()),
        recipients=tuple(args.recipients or ()),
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


def _run_find(args: argparse.Namespace) -> int:
    _prefer_typed_input(args)
    if args.index and args.sources:
        raise ConfigError("give either SOURCE or --index, not both")
    if args.limit is not None and args.limit < 1:
        raise ConfigError("--limit must be 1 or more")
    message_filter = message_filter_from(args)
    with tempfile.TemporaryDirectory(prefix="maildepot-") as temporary:
        temporary_dir = Path(temporary)
        if args.index:
            found = _search_index(args, message_filter, temporary_dir)
        else:
            found = _search_sources(args, message_filter, temporary_dir)
        count = _write_results(args, found)
    noun = "email" if count == 1 else "emails"
    print(f"{count:,} {noun} found", file=sys.stderr)
    return 0


def _search_sources(
    args: argparse.Namespace, message_filter: MessageFilter, temporary_dir: Path
) -> Iterator[FoundMessage]:
    sources = find_mailboxes(args)
    meter = ProgressMeter("Reading", unit="messages", enabled=shows_progress(args))
    with meter:
        found = find_messages(
            sources,
            message_filter,
            unique=not args.all,
            keep_folder_names=args.keep_folder_names,
            gmail_labels=not args.no_gmail_labels,
            temporary_dir=temporary_dir,
            fallback_charset=args.fallback_charset,
            progress=meter,
        )
        yield from _limited(found, args.limit)


def _prefer_typed_input(args: argparse.Namespace) -> None:
    """Let a typed --index or SOURCE override the other one from the config file."""
    config = getattr(args, "config_values", {})
    sources_from_file = args.sources is config.get("sources")
    index_from_file = args.index is not None and args.index is config.get("index")
    if args.index and args.sources and sources_from_file and not index_from_file:
        args.sources = []
    elif args.index and args.sources and index_from_file and not sources_from_file:
        args.index = None


def _search_index(
    args: argparse.Namespace, message_filter: MessageFilter, temporary_dir: Path
) -> Iterator[FoundMessage]:
    found = search_index(
        args.index,
        message_filter,
        unique=not args.all,
        fallback_charset=args.fallback_charset,
    )
    listed = list(_limited(found, args.limit))
    if not _needs_data(args):
        yield from listed
        return
    yield from load_messages(listed, temporary_dir=temporary_dir)


def _needs_data(args: argparse.Namespace) -> bool:
    if args.export:
        return True
    return bool(args.attachments_to)


def _limited(
    found: Iterable[FoundMessage], limit: int | None
) -> Iterator[FoundMessage]:
    if limit is None:
        yield from found
        return
    for count, message in enumerate(found):
        if count >= limit:
            return
        yield message


def _write_results(args: argparse.Namespace, found: Iterable[FoundMessage]) -> int:
    exporter = None
    if args.export:
        exporter = Exporter(
            args.export,
            args.format,
            flat=args.flat,
            save_attachments=args.with_attachments,
            pdf_font=args.pdf_font,
            renderer=args.renderer,
            browser=args.browser,
            remote_content=args.remote_content,
            fallback_charset=args.fallback_charset,
            dry_run=args.dry_run,
        )
    store = None
    if args.attachments_to:
        store = AttachmentStore(
            Path(args.attachments_to),
            csv_encoding=args.csv_encoding,
            dry_run=args.dry_run,
        )
    printer = _Printer(args)
    try:
        for message in found:
            printer.add(message)
            if exporter is not None:
                exporter.add(message)
            if store is not None:
                store.add_all(message, args.fallback_charset)
    finally:
        printer.close()
        if exporter is not None:
            exporter.close()
        if store is not None:
            store.close()
    _print_export_summary(args, exporter, store)
    return printer.count


def _print_export_summary(
    args: argparse.Namespace,
    exporter: Exporter | None,
    store: AttachmentStore | None,
) -> None:
    verb = "would be written" if args.dry_run else "written"
    if exporter is not None:
        print(f"{len(exporter.files):,} files {verb} to {args.export}", file=sys.stderr)
    if store is not None:
        print(
            f"{store.files:,} attachments {verb} to {args.attachments_to},"
            f" {store.duplicates:,} copies left out",
            file=sys.stderr,
        )


class _Printer:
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
        self.count += 1
        row = _row(found)
        if self._json:
            self._rows.append(row)
        elif self._csv is not None:
            self._csv.writerow([row[column] for column in _CSV_COLUMNS])
        else:
            print(_line(found))

    def close(self) -> None:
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


def _run_index(args: argparse.Namespace) -> int:
    sources = find_mailboxes(args)
    meter = ProgressMeter("Indexing", unit="messages", enabled=shows_progress(args))
    with tempfile.TemporaryDirectory(prefix="maildepot-") as temporary, meter:
        report = build_index(
            args.index,
            sources,
            keep_folder_names=args.keep_folder_names,
            gmail_labels=not args.no_gmail_labels,
            temporary_dir=Path(temporary),
            fallback_charset=args.fallback_charset,
            progress=meter,
        )
    print(
        f"{report.path}: {report.messages:,} emails added from"
        f" {report.indexed:,} sources, {report.unchanged:,} sources unchanged,"
        f" {report.failed:,} unreadable",
        file=sys.stderr,
    )
    if report.failed:
        return 1
    return 0
