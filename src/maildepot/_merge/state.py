"""Remember what a merge did, so that it can resume and add to its tree.

The state lives in `DEST/_maildepot/state.sqlite`. It records the options of
the mail home, every source read (and how far), the fingerprint of every message
written, and the size of every file at the last checkpoint. A run commits
the state only at checkpoints, after flushing its files, so the files and the
state always agree as of the last checkpoint: a resumed run first truncates
the files to their committed sizes and then carries on from there. Only a run
that did not end does that: files that differ after a finished run were
changed by somebody else, and are never cut.
"""

from __future__ import annotations

import datetime
import json
import sqlite3
from collections.abc import Iterable
from collections.abc import Iterator
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from maildepot._exceptions import DestinationError
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind
from maildepot._scan.tree import REPORT_DIR_NAME
from maildepot._scan.tree import STATE_FILE_NAME

__all__ = [
    "DOWNLOAD_DIR",
    "STATE_DIR_NAME",
    "STATE_FILE_NAME",
    "FileRecord",
    "Fingerprint",
    "MergeState",
    "SourceRecord",
    "now_text",
    "source_scope",
]

STATE_DIR_NAME = REPORT_DIR_NAME
# Where downloaded emails wait for their merge.
DOWNLOAD_DIR = f"{STATE_DIR_NAME}/online"

# A message written: scope, digest, account, location, number and text length.
Fingerprint = tuple[str, bytes, str, str, int, int]

_APPLICATION = "maildepot-merge"
_SCOPE_SEPARATOR = "\x1f"
_SCHEMA_VERSION = "1"
_KEEP_LARGEST = 50
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sources (
    location TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    member TEXT,
    size INTEGER,
    mtime REAL,
    account TEXT NOT NULL,
    folder TEXT NOT NULL,
    named INTEGER NOT NULL,
    copy_of TEXT,
    status TEXT NOT NULL,
    done INTEGER NOT NULL,
    progress INTEGER NOT NULL,
    messages INTEGER NOT NULL,
    written INTEGER NOT NULL,
    duplicates INTEGER NOT NULL,
    skipped INTEGER NOT NULL,
    items INTEGER NOT NULL,
    errors INTEGER NOT NULL,
    error TEXT,
    included TEXT
);
CREATE TABLE IF NOT EXISTS fingerprints (
    scope TEXT NOT NULL,
    digest BLOB NOT NULL,
    account TEXT NOT NULL,
    location TEXT NOT NULL,
    number INTEGER NOT NULL,
    text_length INTEGER,
    PRIMARY KEY (scope, digest)
);
CREATE INDEX IF NOT EXISTS fingerprints_account
    ON fingerprints (account, digest);
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    key TEXT,
    part INTEGER NOT NULL,
    size INTEGER NOT NULL,
    messages INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS names (key TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS items (key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS stats (
    account TEXT NOT NULL,
    folder TEXT NOT NULL,
    year TEXT NOT NULL,
    messages INTEGER NOT NULL,
    bytes INTEGER NOT NULL,
    PRIMARY KEY (account, folder, year)
);
CREATE TABLE IF NOT EXISTS senders (
    account TEXT NOT NULL,
    address TEXT NOT NULL,
    messages INTEGER NOT NULL,
    PRIMARY KEY (account, address)
);
CREATE TABLE IF NOT EXISTS largest (
    account TEXT NOT NULL,
    folder TEXT NOT NULL,
    subject TEXT NOT NULL,
    sender TEXT NOT NULL,
    date TEXT NOT NULL,
    size INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    started TEXT NOT NULL,
    finished TEXT,
    dry_run INTEGER NOT NULL,
    written INTEGER NOT NULL
);
"""
# Added in 2.4; a mail home of an earlier version gets it when it is needed.
_SEARCHES_SCHEMA = """
CREATE TABLE IF NOT EXISTS searches (
    position INTEGER PRIMARY KEY,
    search TEXT NOT NULL UNIQUE
);
"""
_RUN_OPTIONS = "run_options"


def source_scope(scope: str, location: str) -> str:
    """Return the scope of one source in a tree that keeps every copy.

    The two separators keep it apart from the scope of a subfolder.
    """
    return f"{scope}{_SCOPE_SEPARATOR}{_SCOPE_SEPARATOR}{location}"


def now_text() -> str:
    """Return the time now, in UTC, as the state and the reports note it."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class SourceRecord:
    """What the state knows of one source; the counts add up over runs.

    `included` has the kinds of items other than email that were kept from it.
    """

    source: Mailbox
    position: int
    mtime: float | None
    status: str = "merged"
    done: bool = False
    progress: int = 0
    messages: int = 0
    written: int = 0
    duplicates: int = 0
    skipped: int = 0
    items: int = 0
    errors: int = 0
    error: str | None = None
    included: frozenset[str] = frozenset()


@dataclass
class FileRecord:
    """A file of the mail home: its committed size and number of messages.

    `key` names the folder an mbox file belongs to, and `part` its number
    when a folder is split by size; report files have no key.
    """

    path: str
    key: str | None
    part: int
    size: int
    messages: int


class MergeState:
    """The state database of one mail home.

    Without a `path`, or with `in_memory`, the state is kept in memory, for a
    dry run; an existing file is then copied into memory and never changed.
    Raises `DestinationError` if the file is not a maildepot state.
    """

    def __init__(self, path: Path | None, *, in_memory: bool = False) -> None:
        self.path = path
        self._known_accounts: list[str] | None = None
        if path is not None and not in_memory:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.connection = sqlite3.connect(path)
        else:
            self.connection = sqlite3.connect(":memory:")
            if path is not None and path.exists():
                # `with` on a connection only commits; closing() closes it.
                with closing(sqlite3.connect(path)) as stored:
                    stored.backup(self.connection)
        self.connection.row_factory = sqlite3.Row
        try:
            self._prepare()
        except sqlite3.DatabaseError as exc:
            self.connection.close()
            raise DestinationError(f"{path}: not a maildepot state: {exc}") from exc

    def __enter__(self) -> MergeState:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the database without committing what is pending."""
        self.connection.close()

    def commit(self) -> None:
        """Make everything recorded so far durable."""
        self.connection.commit()

    def rollback(self) -> None:
        """Forget everything recorded since the last `commit`."""
        self.connection.rollback()

    @property
    def is_new(self) -> bool:
        """Whether the state holds no options yet: no run has used it."""
        return self.options() is None

    def options(self) -> dict[str, object] | None:
        """Return the structural options of the mail home, or `None` for a new one."""
        row = self.connection.execute(
            "SELECT value FROM meta WHERE key = 'options'"
        ).fetchone()
        if row is None:
            return None
        loaded: dict[str, object] = json.loads(row[0])
        return loaded

    def set_options(self, options: Mapping[str, object]) -> None:
        """Record the structural options of the mail home."""
        self.connection.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('options', ?)",
            (json.dumps(dict(options), sort_keys=True),),
        )

    def run_options(self) -> dict[str, object]:
        """Return the options of the last merge that may change between merges."""
        row = self.connection.execute(
            "SELECT value FROM meta WHERE key = ?", (_RUN_OPTIONS,)
        ).fetchone()
        if row is None:
            return {}
        loaded: dict[str, object] = json.loads(row[0])
        return loaded

    def set_run_options(self, options: Mapping[str, object]) -> None:
        """Record the options that a later `update` uses again."""
        self.connection.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            (_RUN_OPTIONS, json.dumps(dict(options), sort_keys=True)),
        )

    def has_searches(self) -> bool:
        """Return whether it was noted where to look, even if that is nowhere now."""
        return "searches" in self.run_options()

    def searches(self) -> list[str]:
        """Return where merges looked for mail files, as `MailSearch` texts."""
        self.connection.execute(_SEARCHES_SCHEMA)
        texts: list[str] = []
        for row in self.connection.execute(
            "SELECT search FROM searches ORDER BY position"
        ):
            texts.append(str(row[0]))
        return texts

    def set_searches(self, searches: Iterable[str]) -> None:
        """Replace the places where an update looks for mail files."""
        self.connection.execute(_SEARCHES_SCHEMA)
        self.connection.execute("DELETE FROM searches")
        for text in searches:
            self.connection.execute(
                "INSERT OR IGNORE INTO searches (search) VALUES (?)", (text,)
            )

    def source(self, location: str) -> SourceRecord | None:
        """Return the record of a source, or `None` if no run read it."""
        row = self.connection.execute(
            f"SELECT {_SOURCE_COLUMNS} FROM sources WHERE location = ?", (location,)
        ).fetchone()
        if row is None:
            return None
        return _source_record(row)

    def sources(self) -> list[SourceRecord]:
        """Return the records of every source of every run, in reading order."""
        rows = self.connection.execute(
            f"SELECT {_SOURCE_COLUMNS} FROM sources ORDER BY position, location"
        ).fetchall()
        records: list[SourceRecord] = []
        for row in rows:
            records.append(_source_record(row))
        return records

    def save_source(self, record: SourceRecord) -> None:
        """Record what is known of a source."""
        source = record.source
        self.connection.execute(
            "INSERT OR REPLACE INTO sources (location, position, kind, path, member,"
            " size, mtime, account, folder, named, copy_of, status, done, progress,"
            " messages, written, duplicates, skipped, items, errors, error,"
            " included)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?)",
            (
                source.location,
                record.position,
                source.kind.value,
                source.path,
                source.member,
                source.size,
                record.mtime,
                source.account,
                json.dumps(list(source.folder_path)),
                int(source.named),
                source.copy_of,
                record.status,
                int(record.done),
                record.progress,
                record.messages,
                record.written,
                record.duplicates,
                record.skipped,
                record.items,
                record.errors,
                record.error,
                ",".join(sorted(record.included)),
            ),
        )

    def first_copy(self, scope: str, digest: bytes) -> tuple[str, int] | None:
        """Return `(location, number)` of the message with `digest` in `scope`."""
        row = self.connection.execute(
            "SELECT location, number FROM fingerprints WHERE scope = ? AND digest = ?",
            (scope, digest),
        ).fetchone()
        if row is None:
            return None
        return str(row[0]), int(row[1])

    def first_in_account(self, account: str, digest: bytes) -> tuple[str, int] | None:
        """Return the first copy of `digest` in any folder of `account`."""
        row = self.connection.execute(
            "SELECT location, number FROM fingerprints WHERE account = ? AND digest = ?"
            " LIMIT 1",
            (account, digest),
        ).fetchone()
        if row is None:
            return None
        return str(row[0]), int(row[1])

    def text_length(self, scope: str, digest: bytes) -> int | None:
        """Return the `text_length` of a message written, if it is known."""
        row = self.connection.execute(
            "SELECT text_length FROM fingerprints WHERE scope = ? AND digest = ?",
            (scope, digest),
        ).fetchone()
        if row is None or row[0] is None:
            return None
        return int(row[0])

    def has_digest(self, digest: bytes) -> bool:
        """Return whether any message with `digest` was written."""
        for account in self._accounts():
            if self.first_in_account(account, digest) is not None:
                return True
        return False

    def missing_digests(self, digests: Iterable[bytes]) -> set[bytes]:
        """Return those of `digests` that no message in the mail home has."""
        missing = set(digests)
        if missing:
            for row in self.connection.execute("SELECT digest FROM fingerprints"):
                missing.discard(bytes(row[0]))
        return missing

    def accounts_with(self, digests: Iterable[bytes]) -> set[str]:
        """Return the accounts, in lower case, that hold any of these messages."""
        waiting = set(self._accounts())
        found: set[str] = set()
        for digest in digests:
            for account in list(waiting):
                if self.first_in_account(account, digest) is not None:
                    waiting.remove(account)
                    found.add(account)
            if not waiting:
                break
        return found

    def _accounts(self) -> list[str]:
        """Return the accounts of all fingerprints.

        The index of fingerprints begins with the account, so asking for each
        account finds a digest at once, where asking for the digest alone would
        read the whole table.
        """
        if self._known_accounts is None:
            rows = self.connection.execute("SELECT DISTINCT account FROM fingerprints")
            self._known_accounts = [str(row[0]) for row in rows]
        return self._known_accounts

    def add_fingerprints(self, rows: list[Fingerprint]) -> None:
        """Record messages that were written.

        A fuller copy of a message recorded before takes its place.
        """
        self._known_accounts = None
        self.connection.executemany(
            "INSERT INTO fingerprints (scope, digest, account, location, number,"
            " text_length) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (scope, digest) DO UPDATE SET location = excluded.location,"
            " number = excluded.number, text_length = excluded.text_length"
            " WHERE excluded.text_length > fingerprints.text_length",
            rows,
        )

    def fingerprints_in(self, scope: str) -> dict[tuple[str, bytes], str]:
        """Return the location of each message of a scope, by scope and digest.

        That includes the scopes of a tree that keeps every copy, which are
        the folder's followed by the source (see `source_scope`).
        """
        rows = self.connection.execute(
            "SELECT scope, digest, location FROM fingerprints"
            " WHERE scope = ? OR substr(scope, 1, ?) = ?",
            (scope, len(scope) + 2, source_scope(scope, "")),
        )
        found: dict[tuple[str, bytes], str] = {}
        for row in rows:
            found[(str(row[0]), bytes(row[1]))] = str(row[2])
        return found

    def digests_from(self, location: str) -> set[bytes]:
        """Return the messages that were written from one source."""
        found: set[bytes] = set()
        for row in self.connection.execute(
            "SELECT digest FROM fingerprints WHERE location = ?", (location,)
        ):
            found.add(bytes(row[0]))
        return found

    def forget_fingerprints(self, keys: Iterable[tuple[str, bytes]]) -> None:
        """Forget messages, by scope and digest, so that they can be merged again."""
        self.connection.executemany(
            "DELETE FROM fingerprints WHERE scope = ? AND digest = ?", keys
        )

    def read_again(self, locations: Iterable[str]) -> None:
        """Let the next merge read these sources again although they are done."""
        rows: list[tuple[str]] = []
        for location in locations:
            rows.append((location,))
        self.connection.executemany(
            "UPDATE sources SET mtime = NULL, size = NULL WHERE location = ?", rows
        )

    def forget_source(self, location: str) -> None:
        """Forget a source that no longer exists."""
        self.connection.execute("DELETE FROM sources WHERE location = ?", (location,))

    def files(self) -> list[FileRecord]:
        """Return every file of the mail home with its committed size."""
        records: list[FileRecord] = []
        for row in self.connection.execute(
            "SELECT path, key, part, size, messages FROM files ORDER BY rowid"
        ):
            records.append(FileRecord(row[0], row[1], row[2], row[3], row[4]))
        return records

    def save_file(self, record: FileRecord) -> None:
        """Record a file and its size."""
        self.connection.execute(
            "INSERT OR REPLACE INTO files (path, key, part, size, messages)"
            " VALUES (?, ?, ?, ?, ?)",
            (record.path, record.key, record.part, record.size, record.messages),
        )

    def forget_file(self, path: str) -> None:
        """Forget a file that is no longer in the mail home."""
        self.connection.execute("DELETE FROM files WHERE path = ?", (path,))

    def set_folder_stats(
        self, account: str, folder: str, years: Mapping[str, tuple[int, int]]
    ) -> None:
        """Replace the counts of one folder, by year."""
        self.connection.execute(
            "DELETE FROM stats WHERE lower(account) = lower(?)"
            " AND lower(folder) = lower(?)",
            (account, folder),
        )
        for year, (messages, size) in years.items():
            self.connection.execute(
                "INSERT INTO stats (account, folder, year, messages, bytes)"
                " VALUES (?, ?, ?, ?, ?)",
                (account, folder, year, messages, size),
            )

    def names(self) -> dict[str, str]:
        """Return the spelling first seen for each account and folder level."""
        return dict(self.connection.execute("SELECT key, name FROM names"))

    def save_names(self, names: Mapping[str, str]) -> None:
        """Record spellings of accounts and folders."""
        self.connection.executemany(
            "INSERT OR IGNORE INTO names (key, name) VALUES (?, ?)", names.items()
        )

    def item_keys(self) -> set[str]:
        """Return the keys of the contacts, appointments and other items written."""
        keys: set[str] = set()
        for row in self.connection.execute("SELECT key FROM items"):
            keys.add(str(row[0]))
        return keys

    def save_item_keys(self, keys: set[str]) -> None:
        """Record keys of items written."""
        rows: list[tuple[str]] = []
        for key in keys:
            rows.append((key,))
        self.connection.executemany(
            "INSERT OR IGNORE INTO items (key) VALUES (?)", rows
        )

    def add_stats(
        self,
        folders: Mapping[tuple[str, str, str], tuple[int, int]],
        senders: Mapping[tuple[str, str], int],
        largest: list[tuple[str, str, str, str, str, int]],
    ) -> None:
        """Add counts per folder and year, per sender, and the largest messages."""
        for (account, folder, year), (messages, size) in folders.items():
            self.connection.execute(
                "INSERT INTO stats (account, folder, year, messages, bytes)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT (account, folder, year) DO UPDATE"
                " SET messages = messages + excluded.messages,"
                " bytes = bytes + excluded.bytes",
                (account, folder, year, messages, size),
            )
        for (account, address), messages in senders.items():
            self.connection.execute(
                "INSERT INTO senders (account, address, messages) VALUES (?, ?, ?)"
                " ON CONFLICT (account, address) DO UPDATE"
                " SET messages = messages + excluded.messages",
                (account, address, messages),
            )
        self.connection.executemany(
            "INSERT INTO largest (account, folder, subject, sender, date, size)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            largest,
        )
        self.connection.execute(
            "DELETE FROM largest WHERE rowid NOT IN"
            " (SELECT rowid FROM largest ORDER BY size DESC LIMIT ?)",
            (_KEEP_LARGEST,),
        )

    def folder_stats(self) -> Iterator[tuple[str, str, str, int, int]]:
        """Yield `(account, folder, year, messages, bytes)`, sorted."""
        yield from self.connection.execute(
            "SELECT account, folder, year, messages, bytes FROM stats"
            " ORDER BY lower(account), lower(folder), year"
        )

    def top_senders(self, account: str, limit: int) -> list[tuple[str, int]]:
        """Return the senders of the most messages of `account`."""
        rows = self.connection.execute(
            "SELECT address, messages FROM senders WHERE account = ?"
            " ORDER BY messages DESC, address LIMIT ?",
            (account, limit),
        ).fetchall()
        result: list[tuple[str, int]] = []
        for address, messages in rows:
            result.append((str(address), int(messages)))
        return result

    def largest_messages(self) -> list[tuple[str, str, str, str, str, int]]:
        """Return `(account, folder, subject, sender, date, size)`, largest first."""
        rows = self.connection.execute(
            "SELECT account, folder, subject, sender, date, size FROM largest"
            " ORDER BY size DESC"
        ).fetchall()
        result: list[tuple[str, str, str, str, str, int]] = []
        for row in rows:
            result.append((row[0], row[1], row[2], row[3], row[4], int(row[5])))
        return result

    def start_run(self, started: str, *, dry_run: bool) -> int:
        """Record the start of a run and return its id."""
        # Durable at once: a run that is stopped before its first checkpoint
        # must be seen as interrupted.
        cursor = self.connection.execute(
            "INSERT INTO runs (started, dry_run, written) VALUES (?, ?, 0)",
            (started, int(dry_run)),
        )
        self.connection.commit()
        return int(cursor.lastrowid or 0)

    def finish_run(self, run_id: int, finished: str, written: int) -> None:
        """Record the end of a run."""
        self.connection.execute(
            "UPDATE runs SET finished = ?, written = ? WHERE rowid = ?",
            (finished, written, run_id),
        )

    def was_interrupted(self) -> bool:
        """Return whether the last run that wrote did not reach its end."""
        row = self.connection.execute(
            "SELECT finished FROM runs WHERE dry_run = 0 ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        return row is not None and row[0] is None

    def _prepare(self) -> None:
        found = self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
        ).fetchone()
        if found is None:
            self.connection.executescript(_SCHEMA)
            self.connection.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                [("application", _APPLICATION), ("schema", _SCHEMA_VERSION)],
            )
            self.connection.commit()
            return
        meta = dict(self.connection.execute("SELECT key, value FROM meta"))
        if meta.get("application") != _APPLICATION:
            raise DestinationError(f"{self.path}: not a maildepot state")
        if meta.get("schema") != _SCHEMA_VERSION:
            raise DestinationError(
                f"{self.path}: state from another maildepot version"
                f" (schema {meta.get('schema')})"
            )
        # Homes of maildepot 1.1.4 and 2.1.0, and earlier ones, lack these.
        self._add_column("fingerprints", "text_length", "INTEGER")
        self._add_column("sources", "included", "TEXT")

    def _add_column(self, table: str, column: str, column_type: str) -> None:
        """Add a column to a table of an older state, unless it is there."""
        for row in self.connection.execute(f"PRAGMA table_info({table})"):
            if row["name"] == column:
                return
        self.connection.execute(
            f"ALTER TABLE {table} ADD COLUMN {column} {column_type}"
        )
        self.connection.commit()


_SOURCE_COLUMNS = (
    "location, position, kind, path, member, size, mtime, account, folder, named,"
    " copy_of, status, done, progress, messages, written, duplicates, skipped,"
    " items, errors, error, included"
)


def _source_record(row: sqlite3.Row) -> SourceRecord:
    source = Mailbox(
        kind=MailboxKind(row["kind"]),
        path=row["path"],
        member=row["member"],
        size=row["size"],
        account=row["account"],
        folder_path=tuple(json.loads(row["folder"])),
        copy_of=row["copy_of"],
        named=bool(row["named"]),
        error=row["error"] if row["kind"] == MailboxKind.UNKNOWN.value else None,
    )
    return SourceRecord(
        source=source,
        position=row["position"],
        mtime=row["mtime"],
        status=row["status"],
        done=bool(row["done"]),
        progress=row["progress"],
        messages=row["messages"],
        written=row["written"],
        duplicates=row["duplicates"],
        skipped=row["skipped"],
        items=row["items"],
        errors=row["errors"],
        error=row["error"],
        included=_kinds(row["included"]),
    )


def _kinds(text: str | None) -> frozenset[str]:
    if not text:
        return frozenset()
    return frozenset(text.split(","))
