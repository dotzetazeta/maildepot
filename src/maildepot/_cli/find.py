"""The `find` command."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from collections.abc import Iterator
from collections.abc import Sequence
from contextlib import ExitStack
from pathlib import Path
from types import TracebackType

from maildepot._cli.common import AppendAction
from maildepot._cli.common import Commands
from maildepot._cli.common import add_naming_options
from maildepot._cli.common import add_workers
from maildepot._cli.common import command_parser
from maildepot._cli.common import failure_status
from maildepot._cli.common import find_mailboxes
from maildepot._cli.common import shows_progress
from maildepot._cli.filters import add_filters
from maildepot._cli.filters import message_filter_from
from maildepot._cli.output import EmailPrinter
from maildepot._cli.output import add_form_options
from maildepot._common.progress import reading_meter
from maildepot._exceptions import ConfigError
from maildepot._export.attachments import AttachmentStore
from maildepot._export.emails import EXPORT_FORMATS
from maildepot._export.emails import Exporter
from maildepot._export.one_file import OutputTarget
from maildepot._export.one_file import export_format_for
from maildepot._export.one_file import output_target
from maildepot._export.render import RENDERERS
from maildepot._owners.choice import choose_accounts
from maildepot._scan.mailbox import Mailbox
from maildepot._search.filters import MessageFilter
from maildepot._search.find import find_messages
from maildepot._search.index import load_messages
from maildepot._search.index import search_index
from maildepot._search.message import FoundMessage

__all__ = [
    "add_find_command",
    "add_index_option",
    "prefer_typed_input",
    "search_sources",
]

_FIND_EXAMPLES = """\
examples:
  maildepot find D:/Backups --from grace --after 2019-01-01
  maildepot find E:/Mail --subject invoice --subject receipt --has-attachments
  maildepot find E:/Mail --text "quarterly report" --account "emma@*"
  maildepot find E:/Mail --body "zoe" --folder "Inbox/*" --unread
  maildepot find E:/Mail --regex --subject "^(re|fw): .*contract"
  maildepot find E:/Mail --attachment-name "*.pdf" --min-size 5M --csv > big.csv
  maildepot find E:/Mail --to boss@example.org --before 2015 --json --limit 20
  maildepot find E:/Mail --from bank --export D:/Found --format pdf
  maildepot find E:/Mail --from bank --export D:/Found --format html
  maildepot find E:/Mail --from bank --export D:/Found --format pdf \\
      --renderer browser
  maildepot find E:/Mail --subject offer --export D:/Found --format png \\
      --renderer xhtml2pdf
  maildepot find E:/Mail --from bank --export D:/Found --format eml --flat \\
      --with-attachments
  maildepot find E:/Mail --attachment-name "*.jpg" --attachments-to D:/Photos
  maildepot find E:/Mail --person grace --after 2019 --export grace.zip
  maildepot find E:/Mail --person grace --after 2019 --export grace.pdf
  maildepot find E:/Mail --attachment-name "*.pdf" --attachments-to D:/PDF \\
      --save-names "*.pdf" --subfolder "{year}/{sender}"
  maildepot find --index mail.sqlite --text invoice --export D:/Found --dry-run
  maildepot find D:/Backups --all --keep-folder-names --no-gmail-labels

Text is found without regard to case or accents: "zoe" finds "Zoë".
Repeat an option to accept any of its values; give several options to need
all of them. Each email is listed once, even if several backups hold it,
unless --all is given.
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
        "Search the emails in SOURCE, or a search index, and export what is found",
        "Lists each matching email with its date, sender, subject, account and"
        " email folder; with --export, writes them as .eml, mbox, text, Markdown,"
        " HTML, PDF or PNG files. Sources are read as they are, so any backup"
        " or a mail home can be searched; an index made with the index"
        " command answers at once.",
        _FIND_EXAMPLES,
    )
    command.add_argument(
        "sources",
        nargs="*",
        metavar="SOURCE",
        help="a directory to search, or a single file (not with --index)",
    )
    add_filters(command)
    _add_output_options(command)
    _add_export_options(command)
    command.set_defaults(handler=_run_find, interrupt_note="the export is partial")
    return command


def _add_output_options(command: argparse.ArgumentParser) -> None:
    group = command.add_argument_group("output")
    add_index_option(group)
    group.add_argument(
        "--all",
        action="store_true",
        help="list an email once per copy found (default: once)",
    )
    add_form_options(group)
    group.add_argument(
        "--limit",
        type=int,
        metavar="N",
        help="stop after N emails (default: no limit)",
    )
    add_naming_options(group)
    add_workers(group)


def add_index_option(
    command: argparse.ArgumentParser | argparse._ArgumentGroup,
) -> None:
    """Add --index to a command that can search an index instead of SOURCE."""
    command.add_argument(
        "--index",
        metavar="FILE",
        help="search this index instead of reading SOURCE (default: read)",
    )


def _add_export_options(command: argparse.ArgumentParser) -> None:
    group = command.add_argument_group("export")
    group.add_argument(
        "--export",
        metavar="DIR",
        help="write the emails found to DIR/<account>/<folder>; a name such as"
        " found.zip makes one zip file, and found.pdf one PDF, the oldest email"
        " first (default: only list them)",
    )
    group.add_argument(
        "--format",
        choices=EXPORT_FORMATS,
        default="eml",
        help="the export format: eml, mbox, txt, md, html (the email as written,"
        " with its images), pdf or png (default: eml, or pdf for --export"
        " found.pdf)",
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
        help="write every file straight into DIR (default: by account and"
        " email folder)",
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
        " of where each was found; a name such as files.zip makes one zip file"
        " (default: no)",
    )
    group.add_argument(
        "--save-names",
        action=AppendAction,
        metavar="PATTERN",
        help="with --attachments-to, save only files named like PATTERN, such as"
        " *.pdf; repeat for more (default: all)",
    )
    group.add_argument(
        "--subfolder",
        default="",
        metavar="NAME",
        help="with --attachments-to, sort the files into directories, such as"
        ' "{year}/{sender}"; also {month} and {account} (default: none)',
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


def _run_find(args: argparse.Namespace) -> int:
    prefer_typed_input(args)
    if args.limit is not None and args.limit < 1:
        raise ConfigError("--limit must be 1 or more")
    message_filter = message_filter_from(args)
    failed: dict[str, str] = {}
    if args.index:
        found = _search_index(args, message_filter, failed)
    else:
        sources = find_mailboxes(args)
        found = _limited(
            search_sources(args, sources, message_filter, failed), args.limit
        )
    count = _write_results(args, found)
    noun = "email" if count == 1 else "emails"
    print(f"{count:,} {noun} found", file=sys.stderr)
    return failure_status(failed)


def search_sources(
    args: argparse.Namespace,
    sources: Sequence[Mailbox],
    message_filter: MessageFilter,
    failed: dict[str, str],
) -> Iterator[FoundMessage]:
    """Yield the emails that match; add what cannot be read to `failed`."""
    chosen = choose_accounts(sources, message_filter.accounts)
    sizes: list[int | None] = []
    for source in chosen:
        if source.copy_of is None:
            sizes.append(source.size)
    with reading_meter("Reading", sizes, enabled=shows_progress(args)) as counter:
        yield from find_messages(
            chosen,
            message_filter,
            unique=not args.all,
            keep_folder_names=args.keep_folder_names,
            gmail_labels=not args.no_gmail_labels,
            fallback_charset=args.fallback_charset,
            workers=args.workers,
            failed=failed,
            counter=counter,
        )


def prefer_typed_input(args: argparse.Namespace) -> None:
    """Let a typed --index or SOURCE override the other one from the config file.

    Raises `ConfigError` when both were typed.
    """
    config = getattr(args, "config_values", {})
    sources_from_file = args.sources is config.get("sources")
    index_from_file = args.index is not None and args.index is config.get("index")
    if args.index and args.sources and sources_from_file and not index_from_file:
        args.sources = []
    elif args.index and args.sources and index_from_file and not sources_from_file:
        args.index = None
    if args.index and args.sources:
        raise ConfigError("give either SOURCE or --index, not both")


def _search_index(
    args: argparse.Namespace,
    message_filter: MessageFilter,
    failed: dict[str, str],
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
    yield from load_messages(listed, failed=failed)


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
    printer = EmailPrinter(args)
    try:
        with _Outputs(args) as outputs:
            for message in found:
                printer.add(message)
                outputs.add(message)
    finally:
        printer.close()
    _print_export_summary(args, outputs.exporter, outputs.store)
    return printer.count


class _Outputs:
    """The export and the attachments to write, each to a directory or one file."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.exporter: Exporter | None = None
        self.store: AttachmentStore | None = None
        self._args = args
        self._stack = ExitStack()
        self._export_target: OutputTarget | None = None
        self._store_target: OutputTarget | None = None

    def __enter__(self) -> _Outputs:
        with ExitStack() as stack:
            if self._args.export:
                self._export_target = stack.enter_context(
                    output_target(
                        self._args.export, dry_run=self._args.dry_run, one_pdf=True
                    )
                )
                self.exporter = self._new_exporter(self._export_target.folder)
                stack.callback(self.exporter.close)
            if self._args.attachments_to:
                self._store_target = stack.enter_context(
                    output_target(self._args.attachments_to, dry_run=self._args.dry_run)
                )
                self.store = self._new_store(self._store_target.folder)
                stack.callback(self.store.close)
            self._stack = stack.pop_all()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stack.__exit__(exc_type, exc_value, traceback)

    def add(self, found: FoundMessage) -> None:
        """Write one email and its attachments."""
        if self.exporter is not None and self._export_target is not None:
            self._export_target.note_email(self.exporter.add(found), found)
        if self.store is not None and self._store_target is not None:
            before = len(self.store.paths)
            self.store.add_all(found, self._args.fallback_charset)
            for path in self.store.paths[before:]:
                self._store_target.note_email(path, found)

    def _new_exporter(self, folder: Path) -> Exporter:
        args = self._args
        return Exporter(
            folder,
            export_format_for(
                args.export, args.format, attachments=args.with_attachments
            ),
            flat=args.flat,
            save_attachments=args.with_attachments,
            pdf_font=args.pdf_font,
            renderer=args.renderer,
            browser=args.browser,
            remote_content=args.remote_content,
            fallback_charset=args.fallback_charset,
            dry_run=args.dry_run,
        )

    def _new_store(self, folder: Path) -> AttachmentStore:
        return AttachmentStore(
            folder,
            names=tuple(self._args.save_names or ()),
            subfolder=self._args.subfolder,
            csv_encoding=self._args.csv_encoding,
            dry_run=self._args.dry_run,
        )


def _print_export_summary(
    args: argparse.Namespace,
    exporter: Exporter | None,
    store: AttachmentStore | None,
) -> None:
    verb = "would be written" if args.dry_run else "written"
    if exporter is not None:
        count = f"{len(exporter.files):,}"
        noun = "files"
        if Path(args.export).suffix.lower() == ".pdf":
            noun = "email" if count == "1" else "emails"
        print(f"{count} {noun} {verb} to {args.export}", file=sys.stderr)
    if store is not None:
        print(
            f"{store.files:,} attachments {verb} to {args.attachments_to},"
            f" {store.duplicates:,} copies left out",
            file=sys.stderr,
        )
