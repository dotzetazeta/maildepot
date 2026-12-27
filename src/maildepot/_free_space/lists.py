"""Write the emails that can be deleted as a CSV file, and read it after an edit.

The file can only make a deletion smaller. Each row has an ID with a check that nobody
can make up, so a row that was not in the list is noticed.
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Iterable
from collections.abc import Sequence
from pathlib import Path

from maildepot._exceptions import ConfigError
from maildepot._free_space.report import KeptEmail
from maildepot._free_space.report import OnlineCopy
from maildepot._merge.places import home_state
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._update.online_state import OnlineState

__all__ = ["csv_text", "new_list_path", "read_list", "write_kept", "write_list"]

DELETE = "delete"
KEEP = "keep"
_ACTION = "action"
_ID = "id"
_DETAILS = ["date", "from", "subject", "account", "folder", "size", "attachments"]
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def csv_text(value: str) -> str:
    """Return a text that a spreadsheet does not take for a formula."""
    if value.startswith(_FORMULA_STARTS):
        return f"'{value}"
    return value


def new_list_path(home: Path) -> Path:
    """Return a name for a list in the mail home that no file has."""
    number = 1
    while True:
        path = home / STATE_DIR_NAME / f"free-space-{number}.csv"
        if not path.exists():
            return path
        number += 1


def write_list(home: Path, path: Path, emails: Sequence[OnlineCopy]) -> None:
    """Write a new list, with only its first line when there are no emails.

    Raises `ConfigError` if the file exists, or for emails of another mail home.
    """
    with home_state(home):
        pass
    for email in emails:
        if not _is_from(home, email):
            raise ConfigError(f"the plan was not made by the mail home at {home}")
    if path.exists():
        raise ConfigError(f"{path} exists; nothing is overwritten")
    with OnlineState(home) as state:
        number, secret = state.new_list()
    rows: list[list[object]] = []
    for email in emails:
        name = f"id-{number}-{email.id}-{_check(secret, email.id)}"
        rows.append([DELETE, *_details(email), name])
    _write(path, [_ACTION, *_DETAILS, _ID], rows)


def write_kept(path: Path, kept: Iterable[KeptEmail]) -> None:
    """Write which emails stay online, and why; an earlier report is replaced."""
    rows: list[list[object]] = []
    for item in kept:
        rows.append([item.reason, *_details(item.email)])
    path.unlink(missing_ok=True)
    _write(path, ["reason", *_DETAILS], rows)


def read_list(home: Path, path: Path) -> frozenset[int]:
    """Return the emails that an edited list still says to delete.

    Raises `ConfigError` for a file that is no such list, for a row whose ID is not
    from the list, and for an action other than `delete` and `keep`.
    """
    with home_state(home):
        pass
    rows = _rows(path)
    chosen: set[int] = set()
    seen: set[int] = set()
    with OnlineState(home) as state:
        for line, row in rows:
            number = _email_number(state, row[_ID])
            if number is None:
                raise ConfigError(f"{path}, line {line}: not an ID of this mail home")
            if number in seen:
                raise ConfigError(f"{path}, line {line}: this email is there twice")
            seen.add(number)
            action = row[_ACTION].strip().lower()
            if action not in (DELETE, KEEP):
                raise ConfigError(
                    f"{path}, line {line}: the action must be delete or keep, not"
                    f" {row[_ACTION]!r}"
                )
            if action == DELETE:
                chosen.add(number)
    return frozenset(chosen)


def _is_from(home: Path, email: OnlineCopy) -> bool:
    """Whether a mail file of this mail home holds the email.

    Each mail home counts its emails itself, so the number of an email means another one
    in another mail home.
    """
    for file in email.files:
        if home in file.path.parents:
            return True
    return False


def _rows(path: Path) -> list[tuple[int, dict[str, str]]]:
    """Return the rows with their line numbers, whatever a spreadsheet made of them."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror}") from exc
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Excel saves "CSV" in the code page of Windows. Only the action and the ID
        # are used, which are plain letters in every code page.
        text = data.decode("latin-1")
    first_line = text.partition("\n")[0]
    delimiter = max(",;\t", key=first_line.count)
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
    names = [name.strip().lower() for name in reader.fieldnames or []]
    if _ACTION not in names or _ID not in names:
        raise ConfigError(f"{path}: has no columns {_ACTION} and {_ID}")
    reader.fieldnames = names
    rows: list[tuple[int, dict[str, str]]] = []
    try:
        for row in reader:
            values = {name: row.get(name) or "" for name in (_ACTION, _ID)}
            if values[_ACTION].strip() or values[_ID].strip():
                rows.append((reader.line_num, values))
    except csv.Error as exc:
        raise ConfigError(f"{path}: not a CSV file: {exc}") from exc
    return rows


def _email_number(state: OnlineState, name: str) -> int | None:
    parts = name.strip().split("-")
    if len(parts) != 4 or not (parts[1].isdecimal() and parts[2].isdecimal()):
        return None
    secret = state.list_secret(int(parts[1]))
    number = int(parts[2])
    if secret is None or parts[3] != _check(secret, number):
        return None
    return number


def _check(secret: str, number: int) -> str:
    return hashlib.blake2b(f"{secret} {number}".encode(), digest_size=6).hexdigest()


def _details(email: OnlineCopy) -> list[object]:
    return [
        email.date.strftime("%Y-%m-%d %H:%M") if email.date else "",
        csv_text(email.sender),
        csv_text(email.subject),
        csv_text(email.account),
        csv_text("/".join(email.folder)),
        email.size,
        csv_text(", ".join(email.attachments)),
    ]


def _write(path: Path, columns: list[str], rows: Iterable[Sequence[object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # UTF-8 with a mark at its start, so that Excel shows every letter.
        with path.open("x", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(columns)
            writer.writerows(rows)
    except FileExistsError:
        raise ConfigError(f"{path} exists; nothing is overwritten") from None
