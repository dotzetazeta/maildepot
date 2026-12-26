"""Merge mail files into one deduplicated mbox tree per account.

Sources are read one message at a time: mbox, `.eml` and maildir sources
first, because they hold the original bytes of each email, then PST and OST
files, whose messages are rebuilt. The first copy of every email is written;
later copies are listed in `duplicates.csv`.

The mail home remembers what was merged into it in `_maildepot/state.sqlite`. A
run that is stopped can be started again and carries on from its last
checkpoint, and a later run with more sources adds to the mail home, leaving out
the messages it holds already. A tree whose files were changed since, as by a
mail program that opened it, is left alone until the changes are accepted.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
from collections.abc import Sequence
from dataclasses import replace
from email.message import Message
from pathlib import Path

from crawler.tools import ProgressMeter

from maildepot._common.progress import ByteCounter
from maildepot._common.progress import reading_meter
from maildepot._common.temporary import TemporaryDirectory
from maildepot._common.values import PathLike
from maildepot._common.values import full_path
from maildepot._exceptions import DestinationError
from maildepot._merge.changes import TreeLayout
from maildepot._merge.changes import accept_changes as accept_tree_changes
from maildepot._merge.changes import changes_text
from maildepot._merge.changes import find_changes
from maildepot._merge.changes import scope_key
from maildepot._merge.changes import year_name
from maildepot._merge.html_report import write_html_report
from maildepot._merge.items import ItemWriter
from maildepot._merge.items import item_kind
from maildepot._merge.mail_files import MailFiles
from maildepot._merge.options import MergeOptions
from maildepot._merge.options import check_options
from maildepot._merge.pending import Pending
from maildepot._merge.pending import Written
from maildepot._merge.reports import REPORT_DIR_NAME
from maildepot._merge.reports import CsvLog
from maildepot._merge.reports import write_sources_csv
from maildepot._merge.reports import write_summary
from maildepot._merge.results import MergeReport
from maildepot._merge.results import SourceResult
from maildepot._merge.results import result_of
from maildepot._merge.state import DOWNLOAD_DIR
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._merge.state import STATE_FILE_NAME
from maildepot._merge.state import FileRecord
from maildepot._merge.state import MergeState
from maildepot._merge.state import SourceRecord
from maildepot._merge.state import now_text
from maildepot._merge.state import source_scope
from maildepot._messages.duplicates import MessageSummary
from maildepot._messages.duplicates import has_more_text
from maildepot._messages.duplicates import summarize
from maildepot._messages.folder_names import FOLDER_ARCHIVES
from maildepot._messages.folder_names import canonical_folder
from maildepot._messages.folder_names import collapse_folder
from maildepot._messages.folder_names import is_gmail_view
from maildepot._messages.headers import is_deleted
from maildepot._messages.headers import message_folder
from maildepot._messages.headers import parse_headers
from maildepot._messages.headers import without_deleted_mark
from maildepot._messages.mbox import format_from_line
from maildepot._messages.mbox import quote_from_lines
from maildepot._messages.mbox import unquote_from_lines
from maildepot._messages.text import TEXT_ERRORS
from maildepot._owners.decision import AddressGuess
from maildepot._owners.evidence import AddressTally
from maildepot._owners.guess import guess_addresses
from maildepot._owners.naming import merge_alias_accounts
from maildepot._owners.naming import name_accounts_by_address
from maildepot._reading.reader import SourceItem
from maildepot._reading.reader import SourceReader
from maildepot._scan.copies import with_known_paths
from maildepot._scan.copies import with_originals
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind

__all__ = [
    "merge_mailboxes",
]

logger = logging.getLogger(__name__)


_TEMPORARY_DIR_NAME = ".tmp"


def merge_mailboxes(
    sources: Sequence[Mailbox],
    destination: PathLike,
    options: MergeOptions | None = None,
    *,
    dry_run: bool = False,
    accept_changes: bool = False,
    not_opened: Sequence[str] = (),
    show_progress: bool = False,
) -> MergeReport:
    """Merge `sources` into one mbox tree per account below `destination`.

    `destination` must be missing, empty, or a tree an earlier merge wrote;
    then the run resumes it or adds to it, and sources merged before and not
    changed since are not read again. Sources with `copy_of` set are not read,
    unless the file they are copies of is not among `sources`. If somebody
    changed the mail files of the mail home since the last merge, nothing is
    written and `DestinationError` names the files. With `accept_changes` the
    tree is taken as it is: mail added to it counts as merged, and mail no
    longer in it is added again when a source holds it.
    `not_opened` names archives that were not looked into, for the report.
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
    target = full_path(destination)
    state_path = target / STATE_DIR_NAME / STATE_FILE_NAME
    _check_destination(target, state_path)
    sources = _outside(sources, target)
    report = MergeReport(
        destination=target.as_posix(), dry_run=dry_run, not_opened=list(not_opened)
    )
    # PST files inside archives are unpacked here; a dry run must not touch
    # the destination, so it uses the system's temporary directory.
    own: TemporaryDirectory | None = None
    if dry_run:
        own = TemporaryDirectory()
        temporary_dir = own.path
    else:
        temporary_dir = target / REPORT_DIR_NAME / _TEMPORARY_DIR_NAME
    try:
        with MergeState(state_path, in_memory=dry_run) as state:
            report.resumed = not state.is_new
            check_options(state, settings)
            known = [record.source.path for record in state.sources()]
            sources = with_known_paths(sources, known)
            run = _MergeRun(
                sources,
                target,
                settings,
                state,
                report,
                temporary_dir=temporary_dir,
                dry_run=dry_run,
            )
            run.prepare_tree(accept_changes=accept_changes)
            run.execute(show_progress=show_progress)
    finally:
        if own is not None:
            own.close()
        else:
            shutil.rmtree(temporary_dir, ignore_errors=True)
    return report


def _outside(sources: Sequence[Mailbox], target: Path) -> list[Mailbox]:
    """Return the sources that are not part of the mail home itself.

    The mail home may lie below a folder that is merged; read as a source, it would
    be merged into itself at each run. Only what `update` downloaded waits there
    to be merged.
    """
    inside = f"{target.as_posix().rstrip('/')}/"
    downloads = f"{(target / DOWNLOAD_DIR).as_posix()}/"
    kept: list[Mailbox] = []
    for source in sources:
        if source.path.startswith(inside) and not source.path.startswith(downloads):
            logger.info("%s: part of the mail home, not merged", source.location)
        else:
            kept.append(source)
    return kept


class _MergeRun:
    """The work of one merge: the output tree, the duplicate check, the reports."""

    def __init__(
        self,
        sources: Sequence[Mailbox],
        target: Path,
        options: MergeOptions,
        state: MergeState,
        report: MergeReport,
        *,
        temporary_dir: Path,
        dry_run: bool,
    ) -> None:
        self.sources = with_originals(sources)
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
            fallback_charset=options.fallback_charset,
        )
        self.senders = AddressTally()
        self.guesses: dict[str, AddressGuess] = {}
        self.records: list[SourceRecord] = []
        self.pending = Pending()
        self.tree = MailFiles(target, options, state, dry_run=dry_run)
        self.items = ItemWriter(
            target, options.include, seen=state.item_keys(), dry_run=dry_run
        )
        self.since_checkpoint = 0
        # The messages this source gave to a tree that keeps every copy.
        self._merged_before: set[bytes] = set()
        self._duplicates = CsvLog(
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
        self._issues = CsvLog(
            self.report_dir / "issues.csv",
            ["source", "folder", "number", "subject", "issue"],
            options.csv_encoding,
            dry_run=dry_run,
        )

    def execute(self, *, show_progress: bool) -> None:
        """Read every pending source in order and write the mail home and reports."""
        run_id = self.state.start_run(now_text(), dry_run=self.dry_run)
        self.records = self._source_records(show_progress=show_progress)
        results: list[SourceResult] = []
        for record in self.records:
            results.append(result_of(record))
        self.report.results = results
        sizes: list[int | None] = []
        for record in self.records:
            if self._is_waiting(record):
                sizes.append(record.source.size)
        try:
            with reading_meter("Merging", sizes, enabled=show_progress) as counter:
                for position in _reading_order(self.records):
                    record = self.records[position]
                    self._merge_source(record, counter)
                    results[position] = result_of(record)
            self._checkpoint(None)
        except BaseException:
            self._close_files()
            self._stop_cleanly(run_id)
            raise
        self._close_files()
        self.state.finish_run(run_id, now_text(), self.report.written)
        self._finish_report()

    def _close_files(self) -> None:
        self.tree.close()
        self._duplicates.close()
        self._issues.close()

    def _stop_cleanly(self, run_id: int) -> None:
        """Leave the mail home as the last checkpoint describes it.

        Then nothing has to be cut off by the next run, which could not tell
        what this run wrote from mail that a mail program added since. Only
        when the program is killed is that left to the next run.
        """
        if self.dry_run:
            return
        try:
            self.state.rollback()
            self._cut_files()
            self.state.finish_run(run_id, now_text(), self.report.written)
            self.state.commit()
        except (OSError, sqlite3.Error) as exc:
            logger.warning("the next merge will tidy up the mail home: %s", exc)

    def prepare_tree(self, *, accept_changes: bool) -> None:
        """Make the files and the state agree before anything is written."""
        was_interrupted = self.state.was_interrupted()
        changes = find_changes(self.target, self.state, was_interrupted=was_interrupted)
        if changes and not accept_changes:
            raise DestinationError(
                "the mail home was changed since the last merge:"
                f" {changes_text(changes)}."
                " Nothing was written. To go on with the mail home as it is now, merge"
                " with accept_changes=True (--accept-changes)"
            )
        if was_interrupted and not self.dry_run:
            self._cut_files()
        if changes:
            layout = TreeLayout(
                self.options.scope,
                self.options.split_by_year,
                self.options.fallback_charset,
            )
            accept_tree_changes(
                self.target, self.state, layout, changes, dry_run=self.dry_run
            )
        self.tree = MailFiles(
            self.target, self.options, self.state, dry_run=self.dry_run
        )
        self.tree.add_missing_parents()

    def _cut_files(self) -> None:
        """Cut every file back to its size at the last checkpoint."""
        for record in self.state.files():
            path = self.target / record.path
            if path.exists() and path.stat().st_size > record.size:
                with path.open("r+b") as handle:
                    handle.truncate(record.size)

    def _source_records(self, *, show_progress: bool) -> list[SourceRecord]:
        """Return a record per source: earlier ones as stored, new ones named."""
        self._forget_repaired()
        known: list[SourceRecord | None] = []
        fresh: list[Mailbox] = []
        for source in self.sources:
            record = _earlier_record(self.state, source)
            known.append(record)
            if record is None:
                fresh.append(self._with_known_account(source))
        waiting: list[Mailbox] = []
        for source, record in zip(self.sources, known, strict=True):
            if record is None or self._is_waiting(record):
                waiting.append(source)
        self.reader.expect(waiting)
        by_location: dict[str, Mailbox] = {}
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

    def _with_known_account(self, source: Mailbox) -> Mailbox:
        """Return a changed source with the account its mail went to before.

        Guessed again from other mail, the account could be another one, and
        all its mail would be written there a second time.
        """
        if source.named or not self.options.name_by_address:
            return source
        earlier = self.state.source(source.location)
        if earlier is None or not earlier.source.named:
            return source
        return replace(source, account=earlier.source.account, named=True)

    def _forget_repaired(self) -> None:
        """Forget archives and folders that could not be read, but now can."""
        failed: set[str] = set()
        readable: list[str] = []
        for source in self.sources:
            if source.error is not None:
                failed.add(source.location)
            else:
                readable.append(source.path)
        for record in self.state.sources():
            path = record.source.path
            if record.source.kind is not MailboxKind.UNKNOWN or path in failed:
                continue
            for other in readable:
                if other == path or other.startswith(f"{path}/"):
                    self.state.forget_source(record.source.location)
                    break

    def _named_sources(
        self, sources: list[Mailbox], *, show_progress: bool
    ) -> list[Mailbox]:
        if not self.options.name_by_address or not sources:
            return sources
        with ProgressMeter(
            "Guessing addresses",
            total=len(sources),
            unit="mail files",
            enabled=show_progress,
        ) as guess_meter:
            self.guesses = guess_addresses(
                sources,
                find_aliases=self.options.merge_aliases,
                limits=self.options.limits,
                spool=self.reader.spool,
                progress=guess_meter,
            )
        named = name_accounts_by_address(sources, self.guesses)
        if self.options.merge_aliases:
            named = merge_alias_accounts(named, self.guesses)
        return named

    def _is_waiting(self, record: SourceRecord) -> bool:
        """Return whether this run has to read a source."""
        if record.source.copy_of is not None:
            return False
        return not record.done or bool(self._later_kinds(record))

    def _later_kinds(self, record: SourceRecord) -> frozenset[str]:
        """Return the kinds of items wanted now that were left out before."""
        source = record.source
        if not record.skipped or not (source.is_pst or source.kind is MailboxKind.MSG):
            return frozenset()
        return self.options.include - record.included

    def _merge_source(self, record: SourceRecord, counter: ByteCounter) -> None:
        source = record.source
        if not self._is_waiting(record):
            return
        record.error = None
        try:
            if not record.done:
                self._merge_items(record, counter)
                record.done = True
            self._merge_later_kinds(record, counter)
        except SOURCE_ERRORS as exc:
            logger.warning("%s: %s", source.location, exc)
            record.status = "failed"
            record.error = str(exc)
        else:
            record.status = "merged"
        self.reader.release(source)
        self._checkpoint(record)
        counter.end_part(source.size)

    def _merge_items(self, record: SourceRecord, counter: ByteCounter) -> None:
        """Merge every item of a source that no run has read yet."""
        self._merged_before = set()
        if record.progress == 0:
            record.included = self.options.include
            if not self.options.deduplicate:
                self._merged_before = self.state.digests_from(record.source.location)
        else:
            record.included &= self.options.include
        source = record.source
        if source.warning is not None and record.progress == 0:
            self.report.issues += 1
            self._issue(source, source.folder_path, 0, "", source.warning)
        for item in self.reader.iter_items(source, start=record.progress):
            self._merge_item(record, item)
            record.progress = item.number
            self._advance(record, item, counter)

    def _merge_later_kinds(self, record: SourceRecord, counter: ByteCounter) -> None:
        """Merge the contacts and other items that an earlier run left out."""
        kinds = self._later_kinds(record)
        if not kinds:
            return
        for item in self.reader.iter_other_items(record.source):
            message = item.message
            if message is not None and item_kind(message.message_class) in kinds:
                before = record.skipped
                self._merge_other_item(record, item)
                # It was counted as skipped when it was left out.
                record.skipped = min(before, record.skipped - 1)
            self._advance(record, item, counter)
        record.included |= kinds

    def _advance(
        self, record: SourceRecord, item: SourceItem, counter: ByteCounter
    ) -> None:
        counter.add(item.size_share)
        self.since_checkpoint += 1
        if self.since_checkpoint >= self.options.checkpoint_every:
            self._checkpoint(record)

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
        folder = self._folder_of(item, headers)
        account = source.account
        digest = summary.fingerprint
        if self.options.deduplicate and self._is_view(item, headers):
            first = self._first_in_account(account, digest)
            if first is not None:
                self._duplicate(record, item, folder, summary.subject, first)
                return
            # Mail that only a view holds is in no folder: keep it in Archives.
            folder = (FOLDER_ARCHIVES,)
        scope = scope_key(self.options.scope, account, folder)
        if not self.options.deduplicate:
            # Recorded also without deduplication, for `verify --deep` and to
            # add only what is new when the source is read again.
            scope = source_scope(scope, source.location)
            if digest in self._merged_before:
                first = (source.location, item.number)
                self._duplicate(record, item, folder, summary.subject, first)
                return
        elif self._is_duplicate(record, item, folder, summary, scope):
            return
        self.pending.add(
            (
                scope,
                digest,
                account.lower(),
                source.location,
                item.number,
                summary.text_length,
            )
        )
        quoted = item.data if item.is_quoted else quote_from_lines(item.data)
        if is_deleted(headers):
            quoted = without_deleted_mark(quoted)
        from_line = item.from_line or format_from_line(summary.timestamp)
        year = year_name(summary.timestamp)
        size = self.tree.write(account, folder, year, from_line, quoted)
        self.pending.count(
            Written(account, folder, year, size, summary.subject), headers
        )
        self._tally_address(account, item)
        record.written += 1
        self.report.added += 1
        self._note_issues(source, item, folder, summary)

    def _folder_of(self, item: SourceItem, headers: Message) -> tuple[str, ...]:
        folder = message_folder(
            item.folder,
            item.role,
            headers,
            keep_folder_names=self.options.keep_folder_names,
            gmail_labels=self.options.gmail_labels,
        )
        return collapse_folder(folder, self.options.collapse)

    def _note_issues(
        self,
        source: Mailbox,
        item: SourceItem,
        folder: tuple[str, ...],
        summary: MessageSummary,
    ) -> None:
        """List what is wrong with an email that was written all the same."""
        issues = list(item.issues)
        if summary.problem is not None:
            issues.append(f"kept as it is, but it {summary.problem}")
        for issue in issues:
            self.report.issues += 1
            self._issue(source, folder, item.number, summary.subject, issue)

    def _is_view(self, item: SourceItem, headers: Message) -> bool:
        """Return whether an item comes from a Gmail view, not from a folder."""
        if self.options.keep_folder_names:
            return False
        if self.options.gmail_labels and "X-Gmail-Labels" in headers:
            return False
        return is_gmail_view(item.folder, role=item.role)

    def _is_duplicate(
        self,
        record: SourceRecord,
        item: SourceItem,
        folder: tuple[str, ...],
        summary: MessageSummary,
        scope: str,
    ) -> bool:
        """Return whether a message is a copy to leave out, and report it.

        A copy with more text than the one kept is not left out: the one kept
        was cut off, or somebody changed one of them.
        """
        digest = summary.fingerprint
        first = self.pending.first(scope, digest)
        length = self.pending.text_length(scope, digest)
        if first is None:
            first = self.state.first_copy(scope, digest)
            length = self.state.text_length(scope, digest)
        if first is None:
            return False
        if not has_more_text(summary.text_length, length):
            self._duplicate(record, item, folder, summary.subject, first)
            return True
        self.report.issues += 1
        location, number = first
        self._issue(
            record.source,
            folder,
            item.number,
            summary.subject,
            "has the Message-ID of an email merged before, but more text;"
            f" both are kept (the other is item {number} of {location})",
        )
        return False

    def _merge_other_item(self, record: SourceRecord, item: SourceItem) -> None:
        message = item.message
        if message is None or item.names is None or not self.options.include:
            record.skipped += 1
            return
        folder = canonical_folder(
            item.folder, role=item.role, keep_names=self.options.keep_folder_names
        )
        folder = collapse_folder(folder, self.options.collapse)
        source = record.source
        subject = message.properties.subject() or ""
        try:
            is_new = self.items.add(source.account, folder, message, item.names)
        except TEXT_ERRORS as exc:
            # One item that cannot be converted must not stop the file.
            record.errors += 1
            reason = f"cannot be converted: {exc}"
            self._issue(source, folder, item.number, subject, reason)
            return
        if is_new:
            record.items += 1
        else:
            record.skipped += 1
        for issue in self.items.take_issues():
            self.report.issues += 1
            self._issue(source, folder, item.number, subject, issue)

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
        source: Mailbox,
        folder: Sequence[str],
        number: int,
        subject: str,
        issue: str,
    ) -> None:
        self._issues.write([source.location, "/".join(folder), number, subject, issue])

    def _tally_address(self, account: str, item: SourceItem) -> None:
        # A sample is enough for the address and keeps large mail files fast.
        if not self.senders.wants(account, item.folder):
            return
        try:
            self.senders.add(
                account,
                item.data,
                folder=item.folder,
                role=item.role,
                message=item.message,
            )
        except TEXT_ERRORS as exc:
            logger.debug("no address read from item %d: %s", item.number, exc)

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
        self.pending = Pending()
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
        write_sources_csv(self.report_dir / "sources.csv", all_records, encoding)
        write_summary(self.report_dir / "summary.json", report, self.options)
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


def _check_destination(target: Path, state_path: Path) -> None:
    if not target.exists():
        return
    if not target.is_dir():
        raise DestinationError(f"destination is a file: {target}")
    if state_path.exists():
        return
    for _entry in target.iterdir():
        raise DestinationError(
            f"destination is not empty and holds no mail home: {target}"
        )


def _earlier_record(state: MergeState, source: Mailbox) -> SourceRecord | None:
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
    # The same size is not enough: a repaired file can have the size it had, and
    # the numbers of its items are then others.
    is_same = record.source.size == source.size and record.mtime == mtime
    if record.progress > 0 and is_same:
        record.status = "merged"
        return record
    return None


def _modification_time(source: Mailbox) -> float | None:
    try:
        return Path(source.path).stat().st_mtime
    except OSError:
        return None


def _reading_order(records: Sequence[SourceRecord]) -> list[int]:
    """Return positions: original emails first, then PST, OST and .msg files.

    Sources of virtual folders, such as Gmail's `All Mail`, come last, so
    that their messages are checked against every other folder.
    """
    mime: list[int] = []
    pst: list[int] = []
    virtual: list[int] = []
    for position, record in enumerate(records):
        source = record.source
        if is_gmail_view(source.folder_path):
            virtual.append(position)
        elif source.is_pst or source.kind is MailboxKind.MSG:
            pst.append(position)
        else:
            mime.append(position)
    return mime + pst + virtual
