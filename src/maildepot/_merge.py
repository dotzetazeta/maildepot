"""Merge mailbox files into one deduplicated mbox tree per account.

Sources are read one message at a time: mbox, `.eml` and maildir sources
first, because they hold the original bytes of each email, then PST and OST
files, whose messages are rebuilt. The first copy of every email is written;
later copies are listed in `duplicates.csv`.

The tree remembers what was merged into it in `_maildepot/state.sqlite`. A
run that is stopped can be started again and carries on from its last
checkpoint, and a later run with more sources adds to the tree, leaving out
the messages it holds already.
"""

from __future__ import annotations

import csv
import datetime
import json
import logging
import os
import shutil
import tempfile
import time
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from dataclasses import replace
from email.message import Message
from email.utils import parseaddr
from pathlib import Path
from typing import IO

from crawler import DEFAULT_EXTRACTION_LIMITS
from crawler import ExtractionLimits
from crawler import ProgressMeter
from crawler import atomic_path

from maildepot._addresses import AddressGuess
from maildepot._addresses import AddressTally
from maildepot._addresses import guess_addresses
from maildepot._addresses import merge_alias_accounts
from maildepot._addresses import name_accounts_by_address
from maildepot._dedup import DedupScope
from maildepot._dedup import summarize
from maildepot._exceptions import DestinationError
from maildepot._find import message_folder
from maildepot._find import parse_headers
from maildepot._folders import FOLDER_ARCHIVES
from maildepot._folders import VIRTUAL_FOLDERS
from maildepot._folders import canonical_folder
from maildepot._folders import collapse_folder
from maildepot._folders import folder_file_path
from maildepot._items import ItemWriter
from maildepot._mbox import format_from_line
from maildepot._mbox import quote_from_lines
from maildepot._mbox import unquote_from_lines
from maildepot._progress import ByteCounter
from maildepot._progress import megabytes
from maildepot._reading import SourceItem
from maildepot._reading import SourceReader
from maildepot._report import write_html_report
from maildepot._sources import SOURCE_ERRORS
from maildepot._sources import MailboxSource
from maildepot._state import STATE_DIR_NAME
from maildepot._state import STATE_FILE_NAME
from maildepot._state import FileRecord
from maildepot._state import MergeState
from maildepot._state import SourceRecord
from maildepot._text import decode_header_value
from maildepot._version import __version__

__all__ = [
    "REPORT_DIR_NAME",
    "MergeOptions",
    "MergeReport",
    "SourceResult",
    "merge_mailboxes",
]

logger = logging.getLogger(__name__)

PathLike = str | os.PathLike[str]

REPORT_DIR_NAME = STATE_DIR_NAME
UNDATED_FOLDER = "undated"

_TEMPORARY_DIR_NAME = ".tmp"
_MAX_OPEN_FILES = 32
_LARGEST_PER_CHECKPOINT = 50
_KEY_SEPARATOR = "\x1f"
_VIRTUAL_PATHS = frozenset((name,) for name in VIRTUAL_FOLDERS)
# Options that decide where a message goes: a tree keeps them for good.
_STRUCTURAL_OPTIONS = (
    "deduplicate",
    "scope",
    "keep_folder_names",
    "split_by_year",
    "max_file_size",
    "gmail_labels",
    "collapse",
)


@dataclass(frozen=True)
class MergeOptions:
    """Settings of a merge.

    `deduplicate` turns duplicate removal on, within `scope`: `"folder"` (the
    same account and folder), `"account"` or `"all"`. `keep_folder_names`
    keeps well-known folders under their original names. `gmail_labels`
    puts each message of a Gmail Takeout file in the folder of its labels.
    `split_by_year` writes each folder as one subfolder per year, and
    `max_file_size` starts a new file (`Inbox-002`, ...) when a file would
    grow past that many bytes. `collapse` holds lowercase top-level folder
    names, or `COLLAPSE_ALL`, whose subfolders are merged into them (see
    `parse_collapse`). These seven options are kept with the tree: a later
    run must use the same ones.

    `limits` bounds what is read from archives. `name_by_address` names each
    account by the address of its mail (see `guess_addresses`), and
    `merge_aliases` also makes one account of addresses that the mail shows
    to belong to one person. `include` lists the kinds of other Outlook
    items to keep (`contacts`, `calendar`, `tasks`, `notes`, `other`).
    `workers` reads PST and OST files with that many processes.
    `checkpoint_every` is the number of items between checkpoints.
    `csv_encoding` is the encoding of the CSV reports: by default UTF-8 with
    a byte order mark, which Excel needs to show characters such as `ğ` or
    `ж`. `fallback_charset` decodes 8-bit text without a charset (default:
    the system's code page).
    """

    deduplicate: bool = True
    scope: DedupScope = "folder"
    keep_folder_names: bool = False
    gmail_labels: bool = True
    collapse: frozenset[str] = frozenset()
    split_by_year: bool = False
    max_file_size: int | None = None
    limits: ExtractionLimits = DEFAULT_EXTRACTION_LIMITS
    name_by_address: bool = True
    merge_aliases: bool = False
    include: frozenset[str] = frozenset()
    workers: int = 1
    checkpoint_every: int = 1000
    csv_encoding: str = "utf-8-sig"
    fallback_charset: str | None = None


@dataclass
class SourceResult:
    """What a merge did with one source.

    `status` is `"merged"`, `"done"` (merged by an earlier run and not
    changed since, so not read again), `"copy"` (identical to an earlier
    file, not read again) or `"failed"` (with `error`). `messages` counts the
    items read, `written` the emails written, `duplicates` the copies left
    out, `items` the contacts, appointments and other items written,
    `skipped` the other items that are not email, and `errors` the items that
    could not be read. A resumed source counts what all runs did.
    """

    source: MailboxSource
    status: str = "merged"
    messages: int = 0
    written: int = 0
    duplicates: int = 0
    items: int = 0
    skipped: int = 0
    errors: int = 0
    error: str | None = None


@dataclass
class MergeReport:
    """The result of a merge: one `SourceResult` per source, in input order.

    `files` lists the mbox files of the tree, relative to the destination,
    and `issues` counts the messages written with lost or incomplete content.
    `addresses` maps each account to its address, as `guess_addresses`
    decides it from the account's mail. `address_bases` tells what decided it:
    `"sent"`, `"received"` or `"store"` (see `AddressGuess`), and
    `address_aliases` lists the other addresses of accounts that have some.
    `items` counts the other Outlook items written, by kind, and `resumed`
    tells whether the run added to a tree an earlier run started.
    """

    destination: str
    dry_run: bool
    results: list[SourceResult] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    bytes_written: int = 0
    issues: int = 0
    addresses: dict[str, str] = field(default_factory=dict)
    address_bases: dict[str, str] = field(default_factory=dict)
    address_aliases: dict[str, list[str]] = field(default_factory=dict)
    items: dict[str, int] = field(default_factory=dict)
    resumed: bool = False

    @property
    def messages(self) -> int:
        """Items read from all sources."""
        return _total(self.results, "messages")

    @property
    def written(self) -> int:
        """Emails written."""
        return _total(self.results, "written")

    @property
    def duplicates(self) -> int:
        """Duplicate copies left out."""
        return _total(self.results, "duplicates")

    @property
    def skipped(self) -> int:
        """Items that are not email and were not kept."""
        return _total(self.results, "skipped")

    @property
    def errors(self) -> int:
        """Items that could not be read, plus sources that failed."""
        count = _total(self.results, "errors")
        for result in self.results:
            if result.status == "failed":
                count += 1
        return count


def merge_mailboxes(
    sources: Sequence[MailboxSource],
    destination: PathLike,
    options: MergeOptions | None = None,
    *,
    dry_run: bool = False,
    show_progress: bool = False,
) -> MergeReport:
    """Merge `sources` into one mbox tree per account below `destination`.

    `destination` must be missing, empty, or a tree an earlier merge wrote;
    then the run resumes it or adds to it, and sources merged before and not
    changed since are not read again. Sources with `copy_of` set are not read.
    With `dry_run`, every message is read and counted, but nothing is written
    and `destination` is left as it was. The reports (`sources.csv`,
    `duplicates.csv`, `issues.csv`, `summary.json` and `report.html`) go to
    `destination/_maildepot`. Raises `DestinationError` if `destination` is a
    file or another directory that is not empty, or if its options differ
    from `options`. With `show_progress`, standard error shows a meter while
    addresses are guessed (in messages) and while the sources are merged (in
    megabytes of the sources, with a percentage).
    """
    settings = options if options is not None else MergeOptions()
    target = Path(destination).expanduser().resolve()
    state_path = target / STATE_DIR_NAME / STATE_FILE_NAME
    _check_destination(target, state_path)
    report = MergeReport(destination=target.as_posix(), dry_run=dry_run)
    # PST files inside archives are unpacked here; a dry run must not touch
    # the destination, so it uses the system's temporary directory.
    if dry_run:
        temporary_dir = Path(tempfile.mkdtemp(prefix="maildepot-"))
    else:
        temporary_dir = target / REPORT_DIR_NAME / _TEMPORARY_DIR_NAME
    try:
        with MergeState(state_path, in_memory=dry_run) as state:
            report.resumed = not state.is_new
            _check_options(state, settings)
            run = _MergeRun(
                sources,
                target,
                settings,
                state,
                report,
                temporary_dir=temporary_dir,
                dry_run=dry_run,
            )
            run.execute(show_progress=show_progress)
    finally:
        shutil.rmtree(temporary_dir, ignore_errors=True)
    return report


class _MergeRun:
    """The work of one merge: the output tree, the duplicate check, the reports."""

    def __init__(
        self,
        sources: Sequence[MailboxSource],
        target: Path,
        options: MergeOptions,
        state: MergeState,
        report: MergeReport,
        *,
        temporary_dir: Path,
        dry_run: bool,
    ) -> None:
        self.sources = list(sources)
        self.target = target
        self.options = options
        self.state = state
        self.report = report
        self.dry_run = dry_run
        self.report_dir = target / REPORT_DIR_NAME
        self.temporary_dir = temporary_dir
        self.reader = SourceReader(
            limits=options.limits,
            temporary_dir=self.temporary_dir,
            workers=options.workers,
        )
        self.senders = AddressTally()
        self.guesses: dict[str, AddressGuess] = {}
        self.records: list[SourceRecord] = []
        self.pending = _Pending()
        self.tree = _MailTree(target, options, state, dry_run=dry_run)
        self.items = ItemWriter(
            target, options.include, seen=state.item_keys(), dry_run=dry_run
        )
        self.since_checkpoint = 0
        self._duplicates = _CsvLog(
            self.report_dir / "duplicates.csv",
            [
                "source",
                "folder",
                "number",
                "subject",
                "kept_source",
                "kept_number",
            ],
            options.csv_encoding,
            dry_run=dry_run,
        )
        self._issues = _CsvLog(
            self.report_dir / "issues.csv",
            ["source", "folder", "number", "subject", "issue"],
            options.csv_encoding,
            dry_run=dry_run,
        )

    def execute(self, *, show_progress: bool) -> None:
        """Read every pending source in order and write the tree and the reports."""
        run_id = self.state.start_run(_now(), dry_run=self.dry_run)
        self._restore_files()
        self.records = self._source_records(show_progress=show_progress)
        results: list[SourceResult] = []
        for record in self.records:
            results.append(_result_of(record))
        self.report.results = results
        total = 0
        for record in self.records:
            if not record.done and record.source.copy_of is None:
                total += record.source.size or 0
        try:
            with ProgressMeter(
                "Merging", total=megabytes(total), unit="MB", enabled=show_progress
            ) as meter:
                counter = ByteCounter(meter)
                for position in _reading_order(self.records):
                    record = self.records[position]
                    self._merge_source(record, counter)
                    results[position] = _result_of(record)
            self._checkpoint(None)
        finally:
            self.tree.close()
            self._duplicates.close()
            self._issues.close()
        self.state.finish_run(run_id, _now(), self.report.written)
        self._finish_report()

    def _restore_files(self) -> None:
        """Cut every file back to its size at the last checkpoint."""
        if self.dry_run:
            return
        for record in self.state.files():
            path = self.target / record.path
            if not path.exists():
                if record.size:
                    logger.warning("%s: missing; run verify", path)
                continue
            size = path.stat().st_size
            if size > record.size:
                with path.open("r+b") as handle:
                    handle.truncate(record.size)
            elif size < record.size:
                logger.warning("%s: shorter than recorded; run verify", path)

    def _source_records(self, *, show_progress: bool) -> list[SourceRecord]:
        """Return a record per source: earlier ones as stored, new ones named."""
        known: list[SourceRecord | None] = []
        fresh: list[MailboxSource] = []
        for source in self.sources:
            record = _earlier_record(self.state, source)
            known.append(record)
            if record is None:
                fresh.append(source)
        by_location: dict[str, MailboxSource] = {}
        for source in self._named_sources(fresh, show_progress=show_progress):
            by_location[source.location] = source
        records: list[SourceRecord] = []
        for position, source in enumerate(self.sources):
            record = known[position]
            if record is None:
                chosen = by_location[source.location]
                record = SourceRecord(chosen, position, _modification_time(chosen))
                if chosen.copy_of is not None:
                    record.status = "copy"
            record.position = position
            records.append(record)
        return records

    def _named_sources(
        self, sources: list[MailboxSource], *, show_progress: bool
    ) -> list[MailboxSource]:
        if not self.options.name_by_address or not sources:
            return sources
        with ProgressMeter(
            "Guessing addresses", unit="messages", enabled=show_progress
        ) as guess_meter:
            self.guesses = guess_addresses(
                sources,
                limits=self.options.limits,
                temporary_dir=self.temporary_dir,
                progress=guess_meter,
            )
        named = name_accounts_by_address(sources, self.guesses)
        if self.options.merge_aliases:
            named = merge_alias_accounts(named, self.guesses)
        return named

    def _merge_source(self, record: SourceRecord, counter: ByteCounter) -> None:
        source = record.source
        if record.done or source.copy_of is not None:
            return
        counted = 0
        record.error = None
        try:
            for item in self.reader.iter_items(source, start=record.progress):
                self._merge_item(record, item)
                record.progress = item.number
                counter.add(item.size_share)
                counted += item.size_share
                self.since_checkpoint += 1
                if self.since_checkpoint >= self.options.checkpoint_every:
                    self._checkpoint(record)
        except SOURCE_ERRORS as exc:
            logger.warning("%s: %s", source.location, exc)
            record.status = "failed"
            record.error = str(exc)
        else:
            record.done = True
            record.status = "merged"
        self._checkpoint(record)
        # Count what the shares left out, so the meter ends each source in full.
        if source.size is not None and counted < source.size:
            counter.add(source.size - counted)

    def _merge_item(self, record: SourceRecord, item: SourceItem) -> None:
        source = record.source
        record.messages += 1
        if item.error is not None:
            record.errors += 1
            self._issue(source, item.folder, item.number, "", item.error)
            return
        if not item.is_mail:
            self._merge_other_item(record, item)
            return
        data = unquote_from_lines(item.data) if item.is_quoted else item.data
        summary = summarize(
            data, quoted=False, fallback_charset=self.options.fallback_charset
        )
        headers = parse_headers(data)
        folder = message_folder(
            item,
            headers,
            keep_folder_names=self.options.keep_folder_names,
            gmail_labels=self.options.gmail_labels,
        )
        folder = collapse_folder(folder, self.options.collapse)
        account = source.account
        if self.options.deduplicate and folder[:1] in _VIRTUAL_PATHS:
            first = self._first_in_account(account, summary.fingerprint)
            if first is not None:
                self._duplicate(record, item, folder, summary.subject, first)
                return
            # Mail that only a view holds is in no folder: keep it in Archives.
            folder = (FOLDER_ARCHIVES,)
        scope = _scope_key(self.options.scope, account, folder)
        if self.options.deduplicate:
            first = self.pending.first(scope, summary.fingerprint)
            if first is None:
                first = self.state.first_copy(scope, summary.fingerprint)
            if first is not None:
                self._duplicate(record, item, folder, summary.subject, first)
                return
        # Recorded also without deduplication, for `verify --deep`.
        self.pending.add(
            scope, summary.fingerprint, account, source.location, item.number
        )
        quoted = item.data if item.is_quoted else quote_from_lines(item.data)
        from_line = item.from_line or format_from_line(summary.timestamp)
        year = _year_of(summary.timestamp)
        size = self.tree.write(account, folder, year, from_line, quoted)
        self.pending.count(
            _Written(account, folder, year, size, summary.subject), headers
        )
        self._tally_address(account, item)
        record.written += 1
        for issue in item.issues:
            self.report.issues += 1
            self._issue(source, folder, item.number, summary.subject, issue)

    def _merge_other_item(self, record: SourceRecord, item: SourceItem) -> None:
        message = item.message
        if message is None or item.names is None or not self.options.include:
            record.skipped += 1
            return
        folder = canonical_folder(
            item.folder, role=item.role, keep_names=self.options.keep_folder_names
        )
        folder = collapse_folder(folder, self.options.collapse)
        if self.items.add(record.source.account, folder, message, item.names):
            record.items += 1
        else:
            record.skipped += 1

    def _first_in_account(self, account: str, digest: bytes) -> tuple[str, int] | None:
        first = self.pending.first_in_account(account, digest)
        if first is not None:
            return first
        return self.state.first_in_account(account.lower(), digest)

    def _duplicate(
        self,
        record: SourceRecord,
        item: SourceItem,
        folder: tuple[str, ...],
        subject: str,
        first: tuple[str, int],
    ) -> None:
        record.duplicates += 1
        kept_location, kept_number = first
        self._duplicates.write(
            [
                record.source.location,
                "/".join(folder),
                item.number,
                subject,
                kept_location,
                kept_number,
            ]
        )

    def _issue(
        self,
        source: MailboxSource,
        folder: Sequence[str],
        number: int,
        subject: str,
        issue: str,
    ) -> None:
        self._issues.write([source.location, "/".join(folder), number, subject, issue])

    def _tally_address(self, account: str, item: SourceItem) -> None:
        # A sample is enough for the address and keeps large mailboxes fast.
        if self.senders.wants(account, item.folder):
            self.senders.add(
                account,
                item.data,
                folder=item.folder,
                role=item.role,
                message=item.message,
            )

    def _checkpoint(self, record: SourceRecord | None) -> None:
        """Flush every file and commit the state that describes them."""
        self.since_checkpoint = 0
        for file_record in self.tree.flush():
            self.state.save_file(file_record)
        for log in (self._duplicates, self._issues):
            log_record = log.flush(self.target)
            if log_record is not None:
                self.state.save_file(log_record)
        for path, size in self.items.flush():
            relative = path.relative_to(self.target).as_posix()
            self.state.save_file(FileRecord(relative, None, 1, size, 0))
        self.state.save_item_keys(self.items.take_new_keys())
        self.state.add_fingerprints(self.pending.fingerprints)
        self.state.save_names(self.tree.take_new_names())
        self.state.add_stats(
            self.pending.folders, self.pending.senders, self.pending.largest
        )
        self.pending = _Pending()
        if record is not None:
            self.state.save_source(record)
        self.state.commit()

    def _finish_report(self) -> None:
        report = self.report
        for record in self.records:
            if record.status != "copy":
                self.state.save_source(record)
        self.state.commit()
        report.files = self.tree.files()
        report.bytes_written = self.tree.bytes_written
        report.items = dict(self.items.written)
        self._report_addresses()
        if self.dry_run:
            return
        self.report_dir.mkdir(parents=True, exist_ok=True)
        encoding = self.options.csv_encoding
        all_records = self.state.sources()
        _write_sources_csv(self.report_dir / "sources.csv", all_records, encoding)
        _write_summary(self.report_dir / "summary.json", report, self.options)
        write_html_report(self.report_dir / "report.html", report, self.state)

    def _report_addresses(self) -> None:
        """Fill in the address of each account, its basis and its aliases.

        Accounts named by a guess keep that guess, with the aliases of all
        their files; the others get what their merged mail shows.
        """
        decided = self.senders.guesses()
        for record in self.records:
            source = record.source
            guess = self.guesses.get(source.location)
            if guess is None or source.account != guess.address:
                continue
            known = decided.get(source.account)
            aliases = list(guess.aliases)
            if known is not None and known.address == guess.address:
                aliases.extend(known.aliases)
                basis = known.basis
            else:
                basis = guess.basis
            unique = tuple(dict.fromkeys(aliases))
            decided[source.account] = AddressGuess(guess.address, basis, unique)
        for account, guess in sorted(decided.items()):
            self.report.addresses[account] = guess.address
            self.report.address_bases[account] = guess.basis
            if guess.aliases:
                self.report.address_aliases[account] = list(guess.aliases)


@dataclass(frozen=True)
class _Written:
    """A message written to the tree, as the report counts it."""

    account: str
    folder: tuple[str, ...]
    year: int | None
    size: int
    subject: str


class _Pending:
    """What happened since the last checkpoint, not yet in the state."""

    def __init__(self) -> None:
        self.fingerprints: list[tuple[str, bytes, str, str, int]] = []
        self.folders: dict[tuple[str, str, str], tuple[int, int]] = {}
        self.senders: dict[tuple[str, str], int] = {}
        self.largest: list[tuple[str, str, str, str, str, int]] = []
        self._scopes: dict[tuple[str, bytes], tuple[str, int]] = {}
        self._accounts: dict[tuple[str, bytes], tuple[str, int]] = {}

    def first(self, scope: str, digest: bytes) -> tuple[str, int] | None:
        """Return the first copy of `digest` in `scope` since the checkpoint."""
        return self._scopes.get((scope, digest))

    def first_in_account(self, account: str, digest: bytes) -> tuple[str, int] | None:
        """Return the first copy of `digest` in `account` since the checkpoint."""
        return self._accounts.get((account.lower(), digest))

    def add(
        self, scope: str, digest: bytes, account: str, location: str, number: int
    ) -> None:
        """Remember the fingerprint of a message about to be written."""
        self._scopes[(scope, digest)] = (location, number)
        self._accounts.setdefault((account.lower(), digest), (location, number))
        self.fingerprints.append((scope, digest, account.lower(), location, number))

    def count(self, written: _Written, headers: Message) -> None:
        """Count a written message for the report."""
        folder_name = "/".join(written.folder)
        year_name = UNDATED_FOLDER
        if written.year is not None:
            year_name = str(written.year)
        key = (written.account, folder_name, year_name)
        messages, total = self.folders.get(key, (0, 0))
        self.folders[key] = (messages + 1, total + written.size)
        sender = _sender_address(headers)
        if sender:
            sender_key = (written.account, sender)
            self.senders[sender_key] = self.senders.get(sender_key, 0) + 1
        self.largest.append(
            (
                written.account,
                folder_name,
                written.subject,
                sender,
                year_name,
                written.size,
            )
        )
        if len(self.largest) > 2 * _LARGEST_PER_CHECKPOINT:
            self.largest.sort(key=_size_of, reverse=True)
            del self.largest[_LARGEST_PER_CHECKPOINT:]


class _MailTree:
    """The mbox files of the output, opened on demand and split as configured."""

    def __init__(
        self, root: Path, options: MergeOptions, state: MergeState, *, dry_run: bool
    ) -> None:
        self.root = root
        self.options = options
        self.state = state
        self.dry_run = dry_run
        self.bytes_written = 0
        self._names = state.names()
        self._new_names: dict[str, str] = {}
        self._current: dict[str, FileRecord] = {}
        self._records: dict[str, FileRecord] = {}
        self._handles: OrderedDict[Path, IO[bytes]] = OrderedDict()
        for record in state.files():
            if record.key is None:
                continue
            self._records[record.path] = record
            current = self._current.get(record.key)
            if current is None or record.part > current.part:
                self._current[record.key] = record

    def write(
        self,
        account: str,
        folder: tuple[str, ...],
        year: int | None,
        from_line: bytes,
        data: bytes,
    ) -> int:
        """Append one message to the file of its account, folder and year.

        Returns the size of the record written.
        """
        record = _mbox_record(from_line, data)
        display_account, display_folder = self._display_names(account, folder)
        if self.options.split_by_year:
            year_name = str(year) if year is not None else UNDATED_FOLDER
            display_folder = (*display_folder, year_name)
        lowered = [display_account.lower()]
        for name in display_folder:
            lowered.append(name.lower())
        key = _KEY_SEPARATOR.join(lowered)
        current = self._current.get(key)
        if current is None:
            path = folder_file_path(self.root, display_account, display_folder)
            current = self._register(path, key, 1)
        if self._is_full(current, len(record)):
            base = folder_file_path(self.root, display_account, display_folder)
            path = _part_path(base, current.part + 1)
            current = self._register(path, key, current.part + 1)
        current.size += len(record)
        current.messages += 1
        self.bytes_written += len(record)
        if not self.dry_run:
            self._handle(self.root / current.path).write(record)
        return len(record)

    def _is_full(self, current: FileRecord, size: int) -> bool:
        """Return whether a record of `size` bytes must start the next part."""
        limit = self.options.max_file_size
        if limit is None or current.size == 0:
            return False
        return current.size + size > limit

    def flush(self) -> list[FileRecord]:
        """Flush the open files to disk and return the records of every file."""
        for handle in self._handles.values():
            handle.flush()
            os.fsync(handle.fileno())
        records: list[FileRecord] = []
        for record in self._records.values():
            records.append(replace(record))
        return records

    def take_new_names(self) -> dict[str, str]:
        """Return the spellings first seen since the last call."""
        names = self._new_names
        self._new_names = {}
        return names

    def files(self) -> list[str]:
        """Return every mbox file of the tree, relative to the root."""
        return list(self._records)

    def close(self) -> None:
        """Close every open file."""
        while self._handles:
            _path, handle = self._handles.popitem(last=False)
            handle.close()

    def _register(self, path: Path, key: str, part: int) -> FileRecord:
        """Start a file, and record it at once so that a resumed run knows it."""
        relative = path.relative_to(self.root).as_posix()
        record = self._records.get(relative)
        if record is None:
            record = FileRecord(relative, key, part, 0, 0)
            self._records[relative] = record
            self.state.save_file(replace(record))
            self.state.commit()
        self._current[key] = record
        return record

    def _display_names(
        self, account: str, folder: tuple[str, ...]
    ) -> tuple[str, tuple[str, ...]]:
        """Return the spelling first seen for the account and each folder level.

        Windows file names ignore case, so `INBOX` and `Inbox` must be one
        folder: the first spelling seen is used for both, in this run and in
        later runs.
        """
        account_key = account.lower()
        display_account = self._name(account_key, account)
        names: list[str] = []
        prefix = account_key
        for name in folder:
            prefix = f"{prefix}{_KEY_SEPARATOR}{name.lower()}"
            names.append(self._name(prefix, name))
        return display_account, tuple(names)

    def _name(self, key: str, name: str) -> str:
        known = self._names.get(key)
        if known is not None:
            return known
        self._names[key] = name
        self._new_names[key] = name
        return name

    def _handle(self, path: Path) -> IO[bytes]:
        handle = self._handles.get(path)
        if handle is not None:
            self._handles.move_to_end(path)
            return handle
        if len(self._handles) >= _MAX_OPEN_FILES:
            _oldest, oldest_handle = self._handles.popitem(last=False)
            oldest_handle.close()
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("ab")
        self._handles[path] = handle
        return handle


class _CsvLog:
    """A CSV report written row by row, appended to by later runs."""

    def __init__(
        self, path: Path, header: list[str], encoding: str, *, dry_run: bool
    ) -> None:
        self.path = path
        self.dry_run = dry_run
        self._handle: IO[str] | None = None
        self._encoding = encoding
        self._header = header

    def write(self, row: list[object]) -> None:
        """Add one row, starting the file with its header if it is new."""
        if self.dry_run:
            return
        if self._handle is None:
            self._handle = self._open()
        csv.writer(self._handle).writerow(row)

    def flush(self, root: Path) -> FileRecord | None:
        """Flush the file and return its record, or `None` if it was not written."""
        if self._handle is None:
            return None
        self._handle.flush()
        os.fsync(self._handle.fileno())
        relative = self.path.relative_to(root).as_posix()
        return FileRecord(relative, None, 1, self.path.stat().st_size, 0)

    def close(self) -> None:
        """Close the file."""
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def _open(self) -> IO[str]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        is_new = not self.path.exists() or self.path.stat().st_size == 0
        encoding = self._encoding
        if not is_new and encoding.lower().replace("_", "-") == "utf-8-sig":
            # The byte order mark belongs only at the start of the file.
            encoding = "utf-8"
        handle = self.path.open("a", encoding=encoding, newline="", errors="replace")
        if is_new:
            csv.writer(handle).writerow(self._header)
        return handle


def _check_destination(target: Path, state_path: Path) -> None:
    if not target.exists():
        return
    if not target.is_dir():
        raise DestinationError(f"destination is a file: {target}")
    if state_path.exists():
        return
    for _entry in target.iterdir():
        raise DestinationError(
            f"destination is not empty and holds no maildepot tree: {target}"
        )


def _check_options(state: MergeState, options: MergeOptions) -> None:
    wanted: dict[str, object] = {}
    for name in _STRUCTURAL_OPTIONS:
        value = getattr(options, name)
        if isinstance(value, frozenset):
            value = sorted(value)
        wanted[name] = value
    stored = state.options()
    if stored is None:
        state.set_options(wanted)
        return
    for name in _STRUCTURAL_OPTIONS:
        if name in stored and stored[name] != wanted[name]:
            raise DestinationError(
                f"the tree was merged with {name}={stored[name]!r};"
                f" use the same value, not {wanted[name]!r}"
            )


def _earlier_record(state: MergeState, source: MailboxSource) -> SourceRecord | None:
    """Return the record of a source an earlier run merged or began to merge.

    A source merged in full and not changed since is `done` and not read
    again. A source a stopped run was reading resumes with its account. A
    source that changed after it was merged is read again from the start.
    """
    record = state.source(source.location)
    if record is None:
        return None
    mtime = _modification_time(source)
    if record.done:
        if record.source.size == source.size and record.mtime == mtime:
            record.status = "done"
            return record
        return None
    if record.progress > 0 and record.source.size == source.size:
        record.mtime = mtime
        record.status = "merged"
        return record
    return None


def _modification_time(source: MailboxSource) -> float | None:
    try:
        return Path(source.path).stat().st_mtime
    except OSError:
        return None


def _result_of(record: SourceRecord) -> SourceResult:
    return SourceResult(
        source=record.source,
        status=record.status,
        messages=record.messages,
        written=record.written,
        duplicates=record.duplicates,
        items=record.items,
        skipped=record.skipped,
        errors=record.errors,
        error=record.error,
    )


def _reading_order(records: Sequence[SourceRecord]) -> list[int]:
    """Return positions: original MIME sources first, then PST and OST.

    Sources of virtual folders, such as Gmail's `All Mail`, come last, so
    that their messages are checked against every other folder.
    """
    mime: list[int] = []
    pst: list[int] = []
    virtual: list[int] = []
    for position, record in enumerate(records):
        source = record.source
        if canonical_folder(source.folder)[:1] in _VIRTUAL_PATHS:
            virtual.append(position)
        elif source.is_pst:
            pst.append(position)
        else:
            mime.append(position)
    return mime + pst + virtual


def _scope_key(scope: DedupScope, account: str, folder: tuple[str, ...]) -> str:
    if scope == "all":
        return ""
    if scope == "account":
        return account.lower()
    parts: list[str] = [account.lower()]
    for name in folder:
        parts.append(name.lower())
    return _KEY_SEPARATOR.join(parts)


def _sender_address(headers: Message) -> str:
    value = headers.get("From")
    if not value:
        return ""
    _name, address = parseaddr(decode_header_value(value))
    return address.lower()


def _size_of(entry: tuple[str, str, str, str, str, int]) -> int:
    return entry[5]


def _year_of(timestamp: float | None) -> int | None:
    if timestamp is None:
        return None
    try:
        return time.gmtime(timestamp).tm_year
    except (OverflowError, OSError, ValueError):
        return None


def _mbox_record(from_line: bytes, data: bytes) -> bytes:
    if data.endswith(b"\n"):
        return from_line + b"\n" + data + b"\n"
    return from_line + b"\n" + data + b"\n\n"


def _part_path(path: Path, part: int) -> Path:
    return path.with_name(f"{path.name}-{part:03d}")


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_sources_csv(
    path: Path, records: Sequence[SourceRecord], encoding: str
) -> None:
    with (
        atomic_path(path) as temporary,
        temporary.open("w", encoding=encoding, newline="", errors="replace") as handle,
    ):
        writer = csv.writer(handle)
        writer.writerow(
            [
                "kind",
                "location",
                "account",
                "folder",
                "size",
                "status",
                "copy_of",
                "messages",
                "written",
                "duplicates",
                "items",
                "skipped",
                "errors",
                "error",
            ]
        )
        for record in records:
            source = record.source
            writer.writerow(
                [
                    source.kind.value,
                    source.location,
                    source.account,
                    "/".join(source.folder),
                    source.size if source.size is not None else "",
                    record.status,
                    source.copy_of or "",
                    record.messages,
                    record.written,
                    record.duplicates,
                    record.items,
                    record.skipped,
                    record.errors,
                    record.error or "",
                ]
            )


def _write_summary(path: Path, report: MergeReport, options: MergeOptions) -> None:
    summary = {
        "tool": "maildepot",
        "version": __version__,
        "created": _now(),
        "dry_run": report.dry_run,
        "resumed": report.resumed,
        "options": {
            "deduplicate": options.deduplicate,
            "scope": options.scope,
            "keep_folder_names": options.keep_folder_names,
            "gmail_labels": options.gmail_labels,
            "collapse": sorted(options.collapse),
            "split_by_year": options.split_by_year,
            "max_file_size": options.max_file_size,
            "name_by_address": options.name_by_address,
            "merge_aliases": options.merge_aliases,
            "include": sorted(options.include),
        },
        "sources": len(report.results),
        "messages": report.messages,
        "written": report.written,
        "duplicates": report.duplicates,
        "skipped": report.skipped,
        "errors": report.errors,
        "issues": report.issues,
        "items": report.items,
        "addresses": report.addresses,
        "address_bases": report.address_bases,
        "address_aliases": report.address_aliases,
        "files": report.files,
        "bytes_written": report.bytes_written,
    }
    with atomic_path(path) as temporary:
        temporary.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )


def _total(results: Sequence[SourceResult], attribute: str) -> int:
    total = 0
    for result in results:
        total += int(getattr(result, attribute))
    return total
