"""Keep a search index of mail files in one SQLite file.

`build_index` reads every source once and stores the headers, the body text
and the attachment names of each message, so that `search_index` answers in
a moment where `find_messages` reads every mail file again. The index is
updated in place: a source whose size and modification time did not change
is not read again. The message bytes are not stored; `load_messages` reads
them from the sources when they are needed, such as for an export.

Words are matched from their start, without regard to case or accents, so
that `zoe` finds `Zoë` and `istanbul` finds `İSTANBUL`.
"""

from __future__ import annotations

import datetime
import json
import logging
import sqlite3
from collections.abc import Generator
from collections.abc import Iterator
from collections.abc import Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from crawler.archives import ExtractionLimits

from maildepot._common.progress import ByteCounter
from maildepot._common.progress import reading_meter
from maildepot._common.values import PathLike
from maildepot._common.values import full_path
from maildepot._exceptions import SearchIndexError
from maildepot._messages.duplicates import has_more_text
from maildepot._messages.duplicates import summarize
from maildepot._reading.reader import SourceItem
from maildepot._reading.reader import SourceReader
from maildepot._scan.copies import with_known_paths
from maildepot._scan.copies import with_originals
from maildepot._scan.limits import ARCHIVE_LIMITS
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind
from maildepot._search.filters import MessageFilter
from maildepot._search.filters import message_matches
from maildepot._search.message import FoundMessage
from maildepot._search.message import describe_message

__all__ = [
    "INDEX_FILE_NAME",
    "IndexReport",
    "build_index",
    "load_messages",
    "search_index",
]

logger = logging.getLogger(__name__)


INDEX_FILE_NAME = "maildepot-index.sqlite"

_SCHEMA_VERSION = "1"
_APPLICATION = "maildepot-index"
_COMMIT_EVERY = 500
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    location TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    member TEXT,
    size INTEGER,
    account TEXT NOT NULL,
    folder TEXT NOT NULL,
    named INTEGER NOT NULL,
    mtime REAL,
    messages INTEGER NOT NULL DEFAULT 0,
    complete INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    source INTEGER NOT NULL REFERENCES sources (id),
    number INTEGER NOT NULL,
    account TEXT NOT NULL,
    folder TEXT NOT NULL,
    date REAL,
    utc_offset INTEGER,
    sender TEXT NOT NULL,
    recipients TEXT NOT NULL,
    subject TEXT NOT NULL,
    size INTEGER NOT NULL,
    unread INTEGER NOT NULL,
    message_id TEXT NOT NULL,
    attachments TEXT NOT NULL,
    fingerprint BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_source ON messages (source);
CREATE INDEX IF NOT EXISTS messages_fingerprint ON messages (fingerprint);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5 (
    subject, sender, recipients, body, attachments,
    tokenize = "unicode61 remove_diacritics 2"
);
"""
# The FTS columns a filter field searches; `texts` searches all of them.
_FIELD_COLUMNS = {
    "senders": "sender",
    "recipients": "recipients",
    "people": "sender recipients",
    "subjects": "subject",
    "bodies": "body",
}


@dataclass
class IndexReport:
    """What `build_index` did.

    `indexed` counts the sources read, `unchanged` those left as they were,
    `failed` those that could not be read, with the reasons by location in
    `failures`, and `messages` the messages added.
    """

    path: str
    indexed: int = 0
    unchanged: int = 0
    failed: int = 0
    messages: int = 0
    failures: dict[str, str] = field(default_factory=dict)


def build_index(
    index_path: PathLike,
    sources: Sequence[Mailbox],
    *,
    keep_folder_names: bool = False,
    gmail_labels: bool = True,
    limits: ExtractionLimits | None = None,
    temporary_dir: Path | None = None,
    fallback_charset: str | None = None,
    workers: int = 1,
    show_progress: bool = False,
) -> IndexReport:
    """Add `sources` to the index at `index_path`, creating it if needed.

    A source already in the index is read again only when its size or
    modification time changed, or when an earlier run did not finish it.
    Sources with `copy_of` set are not read. Folders are named as a merge
    names them (see `find_messages`). A source that cannot be opened keeps what
    the index holds of it. Raises `SearchIndexError` if the file
    exists and is not a maildepot index. Large PST and OST files are read with
    `workers` processes. `show_progress` shows a meter in megabytes, with a
    percentage.
    """
    report = IndexReport(path=full_path(index_path).as_posix())
    active = limits if limits is not None else ARCHIVE_LIMITS
    with (
        _connect(index_path, create=True) as connection,
        SourceReader(
            limits=active,
            temporary_dir=temporary_dir,
            workers=workers,
            fallback_charset=fallback_charset,
        ) as reader,
    ):
        rows = connection.execute("SELECT DISTINCT path FROM sources ORDER BY path")
        known = [str(row["path"]) for row in rows]
        sources = with_known_paths(sources, known)
        waiting = _waiting_sources(connection, sources, report)
        reader.expect(waiting)
        sizes: list[int | None] = []
        for source in waiting:
            sizes.append(source.size)
        indexer = _Indexer(
            connection,
            report,
            keep_folder_names=keep_folder_names,
            gmail_labels=gmail_labels,
            fallback_charset=fallback_charset,
        )
        with reading_meter("Indexing", sizes, enabled=show_progress) as counter:
            for source in waiting:
                indexer.add(source, reader.iter_items(source), counter)
                reader.release(source)
                counter.end_part(source.size)
    return report


class _Indexer:
    """Put mail files into an open index."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        report: IndexReport,
        *,
        keep_folder_names: bool,
        gmail_labels: bool,
        fallback_charset: str | None,
    ) -> None:
        self.connection = connection
        self.report = report
        self.keep_folder_names = keep_folder_names
        self.gmail_labels = gmail_labels
        self.fallback_charset = fallback_charset

    def add(
        self, source: Mailbox, items: Iterator[SourceItem], counter: ByteCounter
    ) -> None:
        """Index one source; note it as failed if it cannot be read."""
        source_id = _replace_source(self.connection, source, _modification_time(source))
        try:
            for item in items:
                counter.add(item.size_share)
                if item.error is not None:
                    logger.warning("%s: %s", source.location, item.error)
                elif item.is_mail:
                    self._add_message(source_id, source, item)
        except SOURCE_ERRORS as exc:
            _note_failure(self.report, source, str(exc))
            self.connection.commit()
            return
        _finish_source(self.connection, source_id)
        self.report.indexed += 1

    def _add_message(self, source_id: int, source: Mailbox, item: SourceItem) -> None:
        found = describe_message(
            source,
            item,
            with_content=True,
            keep_folder_names=self.keep_folder_names,
            gmail_labels=self.gmail_labels,
            fallback_charset=self.fallback_charset,
        )
        _insert_message(self.connection, source_id, found, self.fallback_charset)
        self.report.messages += 1
        if self.report.messages % _COMMIT_EVERY == 0:
            self.connection.commit()


def _waiting_sources(
    connection: sqlite3.Connection,
    sources: Sequence[Mailbox],
    report: IndexReport,
) -> list[Mailbox]:
    """Return the sources to read; count the others."""
    waiting: list[Mailbox] = []
    for source in with_originals(sources):
        if source.copy_of is not None:
            continue
        if source.error is not None:
            _note_failure(report, source, source.error)
        elif _is_current(connection, source, _modification_time(source)):
            report.unchanged += 1
        else:
            waiting.append(source)
    return waiting


def _note_failure(report: IndexReport, source: Mailbox, reason: str) -> None:
    logger.warning("%s: %s", source.location, reason)
    report.failed += 1
    report.failures[source.location] = reason


def search_index(
    index_path: PathLike,
    message_filter: MessageFilter | None = None,
    *,
    unique: bool = True,
    fallback_charset: str | None = None,
) -> Iterator[FoundMessage]:
    """Yield the indexed messages that match `message_filter`, by date.

    The messages have no `data`; pass them to `load_messages` to read it.
    Their `body` and `attachments` are filled. With `unique`, a message that
    is in the index more than once is yielded once. With `regex`, the values
    are matched against the stored text. Raises `SearchIndexError` if the
    file is missing or not a maildepot index.
    """
    active = message_filter if message_filter is not None else MessageFilter()
    if not full_path(index_path).is_file():
        raise SearchIndexError(f"no search index at {index_path}")
    seen: dict[bytes, int] = {}
    with _connect(index_path, create=False) as connection:
        sources = _load_sources(connection)
        for row in _candidate_rows(connection, active):
            fingerprint = bytes(row["fingerprint"])
            length = len(row["body"])
            known = seen.get(fingerprint)
            if unique and known is not None and not has_more_text(length, known):
                continue
            found = _found_from_row(row, sources[row["source"]])
            if not _matches_rest(found, active, fallback_charset):
                continue
            seen[fingerprint] = length
            yield found


def load_messages(
    messages: Sequence[FoundMessage],
    *,
    limits: ExtractionLimits | None = None,
    temporary_dir: Path | None = None,
    failed: dict[str, str] | None = None,
) -> Iterator[FoundMessage]:
    """Yield `messages` with their `data` read from their sources.

    Each source is read once, so the messages come back grouped by source,
    in the order the source stores them. A message whose source changed or
    cannot be read is left out with a logged warning, and the source is added
    to `failed` with the reason, by location.
    """
    by_source: dict[str, dict[int, FoundMessage]] = {}
    sources: dict[str, Mailbox] = {}
    for found in messages:
        location = found.source.location
        sources[location] = found.source
        by_source.setdefault(location, {})[found.number] = found
    active = limits if limits is not None else ARCHIVE_LIMITS
    with SourceReader(limits=active, temporary_dir=temporary_dir) as reader:
        reader.expect(sources.values())
        for location, wanted in by_source.items():
            source = sources[location]
            problem = yield from _load_from_source(reader, source, wanted)
            reader.release(source)
            if problem is None:
                continue
            logger.warning("%s: %s", location, problem)
            if failed is not None:
                failed[location] = problem


def _load_from_source(
    reader: SourceReader, source: Mailbox, wanted: dict[int, FoundMessage]
) -> Generator[FoundMessage, None, str | None]:
    """Yield the wanted messages of one source; return what went wrong, if any."""
    remaining = dict(wanted)
    try:
        for item in reader.iter_items(source):
            found = remaining.pop(item.number, None)
            if found is None or item.error is not None or not item.is_mail:
                continue
            fresh = describe_message(source, item)
            found.data = fresh.data
            found.from_line = fresh.from_line
            yield found
            if not remaining:
                return None
    except SOURCE_ERRORS as exc:
        return str(exc)
    if remaining:
        return f"{len(remaining)} indexed messages not found; update the index"
    return None


@contextmanager
def _connect(index_path: PathLike, *, create: bool) -> Iterator[sqlite3.Connection]:
    """Open the index database, check that it is a maildepot index, and commit."""
    path = full_path(index_path)
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        connection = sqlite3.connect(path)
    except sqlite3.Error as exc:
        raise SearchIndexError(f"{path}: cannot open the index: {exc}") from exc
    try:
        connection.row_factory = sqlite3.Row
        try:
            _prepare(connection, create=create)
        except sqlite3.DatabaseError as exc:
            raise SearchIndexError(f"{path}: not a search index: {exc}") from exc
        yield connection
        connection.commit()
    finally:
        connection.close()


def _prepare(connection: sqlite3.Connection, *, create: bool) -> None:
    tables = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
    ).fetchone()
    if tables is None:
        if not create:
            raise SearchIndexError("the file holds no search index")
        connection.executescript(_SCHEMA)
        connection.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [("application", _APPLICATION), ("schema", _SCHEMA_VERSION)],
        )
        connection.commit()
        return
    meta = dict(connection.execute("SELECT key, value FROM meta").fetchall())
    if meta.get("application") != _APPLICATION:
        raise SearchIndexError("the file is not a maildepot search index")
    if meta.get("schema") != _SCHEMA_VERSION:
        raise SearchIndexError(
            f"the index has schema {meta.get('schema')}; build it again"
        )


def _modification_time(source: Mailbox) -> float | None:
    try:
        return Path(source.path).stat().st_mtime
    except OSError:
        return None


def _is_current(
    connection: sqlite3.Connection, source: Mailbox, mtime: float | None
) -> bool:
    row = connection.execute(
        "SELECT size, mtime, account, folder, complete FROM sources"
        " WHERE location = ?",
        (source.location,),
    ).fetchone()
    if row is None or not row["complete"]:
        return False
    if row["size"] != source.size or row["mtime"] != mtime:
        return False
    if row["account"] != source.account:
        return False
    return bool(row["folder"] == json.dumps(list(source.folder_path)))


def _replace_source(
    connection: sqlite3.Connection, source: Mailbox, mtime: float | None
) -> int:
    """Remove what the index holds of `source` and return its new row id."""
    old = connection.execute(
        "SELECT id FROM sources WHERE location = ?", (source.location,)
    ).fetchone()
    if old is not None:
        connection.execute(
            "DELETE FROM search WHERE rowid IN"
            " (SELECT id FROM messages WHERE source = ?)",
            (old["id"],),
        )
        connection.execute("DELETE FROM messages WHERE source = ?", (old["id"],))
        connection.execute("DELETE FROM sources WHERE id = ?", (old["id"],))
    cursor = connection.execute(
        "INSERT INTO sources (location, kind, path, member, size, account, folder,"
        " named, mtime) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            source.location,
            source.kind.value,
            source.path,
            source.member,
            source.size,
            source.account,
            json.dumps(list(source.folder_path)),
            int(source.named),
            mtime,
        ),
    )
    if cursor.lastrowid is None:
        raise SearchIndexError(f"cannot add {source.location} to the index")
    return cursor.lastrowid


def _finish_source(connection: sqlite3.Connection, source_id: int) -> None:
    connection.execute(
        "UPDATE sources SET complete = 1, messages ="
        " (SELECT count(*) FROM messages WHERE source = ?) WHERE id = ?",
        (source_id, source_id),
    )
    connection.commit()


def _insert_message(
    connection: sqlite3.Connection,
    source_id: int,
    found: FoundMessage,
    fallback_charset: str | None,
) -> None:
    summary = summarize(found.data, quoted=False, fallback_charset=fallback_charset)
    timestamp = None
    offset = None
    if found.date is not None:
        timestamp = found.date.timestamp()
        offset = _offset_seconds(found.date)
    cursor = connection.execute(
        "INSERT INTO messages (source, number, account, folder, date, utc_offset,"
        " sender, recipients, subject, size, unread, message_id, attachments,"
        " fingerprint) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            source_id,
            found.number,
            found.account,
            json.dumps(list(found.folder)),
            timestamp,
            offset,
            found.sender,
            found.recipients,
            found.subject,
            found.size,
            int(found.unread),
            found.message_id,
            json.dumps(found.attachments),
            summary.fingerprint,
        ),
    )
    connection.execute(
        "INSERT INTO search (rowid, subject, sender, recipients, body, attachments)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            cursor.lastrowid,
            _searchable(found.subject),
            _searchable(found.sender),
            _searchable(found.recipients),
            _searchable(found.body),
            _searchable(" ".join(found.attachments)),
        ),
    )


def _searchable(text: str) -> str:
    # The tokenizer folds case and accents but keeps the Turkish dotless i.
    return text.replace("ı", "i")


def _load_sources(connection: sqlite3.Connection) -> dict[int, Mailbox]:
    sources: dict[int, Mailbox] = {}
    for row in connection.execute("SELECT * FROM sources"):
        sources[row["id"]] = Mailbox(
            kind=MailboxKind(row["kind"]),
            path=row["path"],
            member=row["member"],
            size=row["size"],
            account=row["account"],
            folder_path=tuple(json.loads(row["folder"])),
            named=bool(row["named"]),
        )
    return sources


def _candidate_rows(
    connection: sqlite3.Connection, message_filter: MessageFilter
) -> Iterator[sqlite3.Row]:
    """Yield the rows that the full-text query and the plain columns allow."""
    conditions: list[str] = []
    parameters: list[object] = []
    match = _match_expression(message_filter)
    if match:
        conditions.append(
            "messages.id IN (SELECT rowid FROM search WHERE search MATCH ?)"
        )
        parameters.append(match)
    _add_column_conditions(message_filter, conditions, parameters)
    where = ""
    if conditions:
        where = "WHERE " + " AND ".join(conditions)
    query = (
        "SELECT messages.*, search.body AS body FROM messages"
        " JOIN search ON search.rowid = messages.id"
        f" {where} ORDER BY messages.date IS NULL, messages.date, messages.id"
    )
    try:
        yield from connection.execute(query, parameters)
    except sqlite3.OperationalError as exc:
        raise SearchIndexError(f"cannot search the index: {exc}") from exc


def _match_expression(message_filter: MessageFilter) -> str:
    """Return the FTS5 query for the text fields, or `""` when there is none."""
    if message_filter.regex:
        return ""
    groups: list[str] = []
    for field_name, column in _FIELD_COLUMNS.items():
        values: tuple[str, ...] = getattr(message_filter, field_name)
        if values:
            groups.append(f"{{{column}}} : ({_any_phrase(values)})")
    if message_filter.texts:
        groups.append(f"({_any_phrase(message_filter.texts)})")
    return " AND ".join(groups)


def _any_phrase(values: tuple[str, ...]) -> str:
    phrases: list[str] = []
    for value in values:
        words = _searchable(value).split()
        if not words:
            continue
        quoted = " ".join(word.replace('"', '""') for word in words)
        phrases.append(f'"{quoted}" *')
    if not phrases:
        return '""'
    return " OR ".join(phrases)


def _add_column_conditions(
    message_filter: MessageFilter, conditions: list[str], parameters: list[object]
) -> None:
    if message_filter.min_size is not None:
        conditions.append("messages.size >= ?")
        parameters.append(message_filter.min_size)
    if message_filter.max_size is not None:
        conditions.append("messages.size <= ?")
        parameters.append(message_filter.max_size)
    if message_filter.after is not None:
        conditions.append("messages.date >= ?")
        parameters.append(_utc(message_filter.after).timestamp())
    if message_filter.before is not None:
        conditions.append("messages.date < ?")
        parameters.append(_utc(message_filter.before).timestamp())
    if message_filter.unread is not None:
        conditions.append("messages.unread = ?")
        parameters.append(int(message_filter.unread))


def _offset_seconds(moment: datetime.datetime) -> int:
    offset = moment.utcoffset()
    if offset is None:
        return 0
    return int(offset.total_seconds())


def _found_from_row(row: sqlite3.Row, source: Mailbox) -> FoundMessage:
    date = None
    if row["date"] is not None:
        zone = datetime.timezone(datetime.timedelta(seconds=row["utc_offset"] or 0))
        date = datetime.datetime.fromtimestamp(row["date"], tz=zone)
    return FoundMessage(
        source=source,
        account=row["account"],
        folder=tuple(json.loads(row["folder"])),
        number=row["number"],
        data=b"",
        date=date,
        sender=row["sender"],
        recipients=row["recipients"],
        subject=row["subject"],
        size=row["size"],
        unread=bool(row["unread"]),
        message_id=row["message_id"],
        attachments=json.loads(row["attachments"]),
        body=row["body"],
        has_content=True,
    )


def _matches_rest(
    found: FoundMessage, message_filter: MessageFilter, fallback_charset: str | None
) -> bool:
    """Check what the SQL query could not: patterns, regexes and attachments."""
    if message_filter.regex:
        return message_matches(found, message_filter, fallback_charset=fallback_charset)
    # The text fields were matched by the full-text query, word by word.
    rest = MessageFilter(
        has_attachments=message_filter.has_attachments,
        attachment_names=message_filter.attachment_names,
        accounts=message_filter.accounts,
        folders=message_filter.folders,
    )
    return message_matches(found, rest, fallback_charset=fallback_charset)


def _utc(moment: datetime.datetime) -> datetime.datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=datetime.timezone.utc)
    return moment
