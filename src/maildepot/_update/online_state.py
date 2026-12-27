"""Remember the online accounts, and which of their emails the mail home has.

This is `_maildepot/online.sqlite`. For each email online it has the number that the
server gave it (its UID, which holds as long as the UIDVALIDITY of the email folder
does) and the fingerprint of the email here. `free-space` deletes only what is noted as
held here, and checks it once more. No password and no sign-in is in this file.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from collections.abc import Iterable
from collections.abc import Sequence
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import replace
from pathlib import Path

from maildepot._merge.state import STATE_DIR_NAME
from maildepot._server.microsoft import MicrosoftApp

__all__ = [
    "DAMAGED",
    "HELD",
    "MOVING",
    "STAGED",
    "TRASHED",
    "UNREADABLE",
    "KnownEmail",
    "KnownFolder",
    "Login",
    "OnlineState",
]

STATE_FILE = "online.sqlite"
# What became of an email: downloaded but not merged yet; in the mail home; the server
# sent nothing, so that the next update asks again; kept here as it is, but broken, so
# that it must stay online; about to be moved to the trash; moved there.
STAGED = "staged"
HELD = "held"
UNREADABLE = "unreadable"
DAMAGED = "damaged"
MOVING = "moving"
TRASHED = "trashed"
_DAY = 24 * 60 * 60
_SCHEMA = """
CREATE TABLE IF NOT EXISTS logins (
    id INTEGER PRIMARY KEY,
    host TEXT NOT NULL,
    user TEXT NOT NULL,
    account TEXT NOT NULL,
    port INTEGER,
    security TEXT NOT NULL,
    password_env TEXT,
    microsoft TEXT,
    UNIQUE (host, user)
);
CREATE TABLE IF NOT EXISTS folders (
    id INTEGER PRIMARY KEY,
    login INTEGER NOT NULL,
    name TEXT NOT NULL,
    validity INTEGER NOT NULL,
    last_uid INTEGER NOT NULL,
    staged_bytes INTEGER NOT NULL DEFAULT 0,
    UNIQUE (login, name)
);
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY,
    folder INTEGER NOT NULL,
    uid INTEGER NOT NULL,
    status TEXT NOT NULL,
    digest BLOB,
    text_length INTEGER NOT NULL,
    size INTEGER NOT NULL,
    message_id TEXT NOT NULL,
    home_folder TEXT NOT NULL,
    UNIQUE (folder, uid)
);
CREATE TABLE IF NOT EXISTS traffic (
    login INTEGER NOT NULL,
    moment REAL NOT NULL,
    bytes INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS lists (id INTEGER PRIMARY KEY, secret TEXT NOT NULL);
"""


@dataclass(frozen=True)
class Login:
    """An online account: where it is, and the account here that its mail goes to."""

    id: int
    host: str
    user: str
    account: str
    port: int | None = None
    security: str = "ssl"
    password_env: str | None = None
    microsoft: MicrosoftApp | None = None


@dataclass
class KnownFolder:
    """An email folder online. Emails up to `last_uid` were downloaded.

    `staged_bytes` is how much of the mbox file with its downloads is valid.
    """

    id: int
    name: str
    validity: int
    last_uid: int
    staged_bytes: int


@dataclass(frozen=True)
class KnownEmail:
    """An email online, and how to recognize it here.

    `size` is the size that the server named, `folder` the email folder that a merge
    puts it in, and `text_length` that of its `MessageSummary`.
    """

    uid: int
    status: str
    digest: bytes | None = None
    text_length: int = 0
    size: int = 0
    message_id: str = ""
    folder: tuple[str, ...] = ()
    id: int = 0


class OnlineState:
    """The online accounts of one mail home."""

    def __init__(self, home: Path) -> None:
        self.connection = sqlite3.connect(home / STATE_DIR_NAME / STATE_FILE)
        self.connection.executescript(_SCHEMA)
        columns = self.connection.execute("PRAGMA table_info(logins)").fetchall()
        if "microsoft" not in {str(column[1]) for column in columns}:
            # A mail home of a version that could not sign in to Microsoft.
            self.connection.execute("ALTER TABLE logins ADD COLUMN microsoft TEXT")
            self.connection.commit()

    @classmethod
    def exists(cls, home: Path) -> bool:
        """Return whether a mail home has online accounts noted, without a change."""
        return (home / STATE_DIR_NAME / STATE_FILE).is_file()

    def __enter__(self) -> OnlineState:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.connection.close()

    def commit(self) -> None:
        """Make everything recorded so far durable."""
        self.connection.commit()

    def logins(self) -> list[Login]:
        """Return the online accounts, in the order they were added."""
        rows = self.connection.execute(
            "SELECT id, host, user, account, port, security, password_env, microsoft"
            " FROM logins ORDER BY id"
        )
        found: list[Login] = []
        for row in rows:
            login = Login(*row[:-1])
            if row[-1]:
                login = replace(login, microsoft=MicrosoftApp(**json.loads(row[-1])))
            found.append(login)
        return found

    def add_login(self, login: Login) -> Login:
        """Add an online account, or change the one of the same server and user."""
        self.connection.execute(
            "INSERT INTO logins (host, user, account, port, security, password_env,"
            " microsoft) VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (host, user) DO UPDATE SET"
            " account = excluded.account, port = excluded.port,"
            " security = excluded.security, password_env = excluded.password_env,"
            " microsoft = excluded.microsoft",
            (
                login.host,
                login.user,
                login.account,
                login.port,
                login.security,
                login.password_env,
                json.dumps(asdict(login.microsoft)) if login.microsoft else None,
            ),
        )
        self.commit()
        for known in self.logins():
            if (known.host, known.user) == (login.host, login.user):
                return known
        raise AssertionError("the login was just added")

    def remove_login(self, login: Login) -> None:
        """Forget an online account. The emails downloaded from it stay."""
        self.connection.execute(
            "DELETE FROM emails WHERE folder IN"
            " (SELECT id FROM folders WHERE login = ?)",
            (login.id,),
        )
        self.connection.execute("DELETE FROM folders WHERE login = ?", (login.id,))
        self.connection.execute("DELETE FROM logins WHERE id = ?", (login.id,))
        self.commit()

    def folder(self, login: Login, name: str, validity: int) -> KnownFolder:
        """Return a folder as it is known; with another `validity`, it starts anew."""
        for known in self.folders(login):
            if known.name != name:
                continue
            if known.validity != validity:
                self.connection.execute(
                    "DELETE FROM emails WHERE folder = ?", (known.id,)
                )
                known.validity, known.last_uid, known.staged_bytes = validity, 0, 0
                self.save_folder(known)
                self.commit()
            return known
        cursor = self.connection.execute(
            "INSERT INTO folders (login, name, validity, last_uid) VALUES (?, ?, ?, 0)",
            (login.id, name, validity),
        )
        self.commit()
        return KnownFolder(int(cursor.lastrowid or 0), name, validity, 0, 0)

    def folders(self, login: Login) -> list[KnownFolder]:
        """Return the folders of an account that were downloaded from."""
        rows = self.connection.execute(
            "SELECT id, name, validity, last_uid, staged_bytes FROM folders"
            " WHERE login = ? ORDER BY id",
            (login.id,),
        )
        return [KnownFolder(*row) for row in rows]

    def save_folder(self, folder: KnownFolder) -> None:
        """Record how far a folder was downloaded."""
        self.connection.execute(
            "UPDATE folders SET validity = ?, last_uid = ?, staged_bytes = ?"
            " WHERE id = ?",
            (folder.validity, folder.last_uid, folder.staged_bytes, folder.id),
        )

    def add_emails(self, folder: KnownFolder, emails: Iterable[KnownEmail]) -> None:
        """Record emails of a folder; one with the same number is replaced."""
        rows: list[tuple[object, ...]] = []
        for email in emails:
            rows.append(
                (
                    folder.id,
                    email.uid,
                    email.status,
                    email.digest,
                    email.text_length,
                    email.size,
                    email.message_id,
                    json.dumps(email.folder),
                )
            )
        self.connection.executemany(
            "INSERT OR REPLACE INTO emails (folder, uid, status, digest, text_length,"
            " size, message_id, home_folder) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )

    def emails(self, folder: KnownFolder, status: str) -> list[KnownEmail]:
        """Return the emails of a folder with this status, by number."""
        rows = self.connection.execute(
            "SELECT uid, status, digest, text_length, size, message_id, home_folder, id"
            " FROM emails WHERE folder = ? AND status = ? ORDER BY uid",
            (folder.id, status),
        )
        found: list[KnownEmail] = []
        for row in rows:
            uid, status_now, digest, text_length, size, message_id, names, number = row
            found.append(
                KnownEmail(
                    uid=uid,
                    status=status_now,
                    digest=digest,
                    text_length=text_length,
                    size=size,
                    message_id=message_id,
                    folder=tuple(json.loads(names)),
                    id=number,
                )
            )
        return found

    def set_status(self, folder: KnownFolder, uids: Sequence[int], status: str) -> None:
        """Change what became of some emails of a folder."""
        rows = [(status, folder.id, uid) for uid in uids]
        self.connection.executemany(
            "UPDATE emails SET status = ? WHERE folder = ? AND uid = ?", rows
        )

    def forget_emails(self, folder: KnownFolder, uids: Sequence[int]) -> None:
        """Forget emails that are no longer online."""
        rows = [(folder.id, uid) for uid in uids]
        self.connection.executemany(
            "DELETE FROM emails WHERE folder = ? AND uid = ?", rows
        )

    def add_traffic(self, login: Login, size: int) -> None:
        """Count bytes that were downloaded now."""
        self.connection.execute(
            "INSERT INTO traffic (login, moment, bytes) VALUES (?, ?, ?)",
            (login.id, time.time(), size),
        )

    def traffic(self, login: Login) -> int:
        """Return how many bytes were downloaded in the last 24 hours."""
        since = time.time() - _DAY
        self.connection.execute("DELETE FROM traffic WHERE moment < ?", (since,))
        row = self.connection.execute(
            "SELECT coalesce(sum(bytes), 0) FROM traffic WHERE login = ?", (login.id,)
        ).fetchone()
        return int(row[0])

    def new_list(self) -> tuple[int, str]:
        """Return the number and the secret of a new list of emails to delete."""
        secret = secrets.token_hex(16)
        cursor = self.connection.execute(
            "INSERT INTO lists (secret) VALUES (?)", (secret,)
        )
        self.commit()
        return int(cursor.lastrowid or 0), secret

    def list_secret(self, number: int) -> str | None:
        """Return the secret of a list that was written before."""
        row = self.connection.execute(
            "SELECT secret FROM lists WHERE id = ?", (number,)
        ).fetchone()
        return None if row is None else str(row[0])
