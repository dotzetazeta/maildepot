"""Read the emails of an account online, and move emails to its trash.

An email folder is opened for reading only (`EXAMINE`), so that the server marks
nothing as read. Only `move_to_trash` opens one to change it.
"""

from __future__ import annotations

import datetime
import imaplib
import logging
import time
from collections.abc import Callable
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from typing import TypeVar

from maildepot._exceptions import ServerError
from maildepot._messages.folder_names import FOLDER_JUNK
from maildepot._messages.folder_names import FOLDER_TRASH
from maildepot._messages.folder_names import canonical_folder
from maildepot._messages.folder_names import folders_without_email
from maildepot._messages.headers import parse_headers
from maildepot._server.imap import ImapSession
from maildepot._server.imap import decode_imap_folder
from maildepot._server.imap import encode_imap_folder
from maildepot._server.imap import quote_imap
from maildepot._server.responses import Value
from maildepot._server.responses import parse_fetch

__all__ = ["OnlineEmail", "OnlineFolder", "ServerReader", "message_id_of"]

logger = logging.getLogger(__name__)

_GMAIL_EXTENSION = "X-GM-EXT-1"
_LEFT_OUT = {"\\noselect", "\\nonexistent", "\\all", "\\flagged", "\\important"}
_TRASH = "\\trash"
_JUNK = "\\junk"
_MESSAGE_ID = "BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)]"
_ATTEMPTS = 3
# Servers refuse longer lines than about 8,000 characters.
_DESCRIBED_AT_ONCE = 500

_Result = TypeVar("_Result")


@dataclass(frozen=True)
class OnlineFolder:
    """An email folder on the server: its name there, and the parts of the name."""

    name: str
    parts: tuple[str, ...]


@dataclass(frozen=True)
class OnlineEmail:
    """What the server says of an email without sending it.

    `size` is the size the server names. `labels` are Gmail's.
    """

    uid: int
    size: int
    flags: frozenset[str] = frozenset()
    received: float | None = None
    labels: tuple[str, ...] | None = None
    message_id: str = ""

    @property
    def is_unread(self) -> bool:
        """Whether nobody has read it."""
        return "\\seen" not in self.flags

    @property
    def is_starred(self) -> bool:
        """Whether it has a star, or a flag."""
        return "\\flagged" in self.flags

    @property
    def is_draft(self) -> bool:
        """Whether it was never sent."""
        if "\\draft" in self.flags:
            return True
        return "\\draft" in {label.lower() for label in self.labels or ()}


@dataclass
class _Opened:
    folder: OnlineFolder
    validity: int
    readonly: bool
    is_empty: bool = False


@dataclass
class ServerReader:
    """Reads one account; a connection that breaks is opened again.

    Raises `ServerError` when that does not help, or the server refuses.
    """

    session: ImapSession
    pause: float = 2.0
    _opened: _Opened | None = None
    _trash: OnlineFolder | None = None
    _capabilities: set[str] = field(default_factory=set)

    @property
    def is_gmail(self) -> bool:
        """Whether the server knows Gmail's labels."""
        return _GMAIL_EXTENSION in self.capabilities

    @property
    def capabilities(self) -> set[str]:
        """What the server can do, asked once after the login."""
        if not self._capabilities:
            lines = self._ask(self._ask_capabilities)
            for line in lines:
                if isinstance(line, bytes):
                    self._capabilities.update(line.decode("ascii", "replace").split())
        return self._capabilities

    def folders(self) -> list[OnlineFolder]:
        """Return the email folders to read: without trash, junk and mere views.

        Gmail shows an email in each of its labels; there, `All Mail` has each once.
        Exchange shows the calendar and the contacts too, which are left out.
        """
        found: list[OnlineFolder] = []
        everything: OnlineFolder | None = None
        listed = self._listed()
        others: set[str] = set()
        if self.session.is_exchange:
            others = folders_without_email(name for _flags, _delimiter, name in listed)
        for flags, delimiter, name in listed:
            parts = tuple(name.split(delimiter)) if delimiter else (name,)
            if parts[0] in others:
                continue
            folder = OnlineFolder(name, parts)
            lowered = {flag.lower() for flag in flags}
            role = canonical_folder(parts)
            if _TRASH in lowered or (role == (FOLDER_TRASH,) and self._trash is None):
                self._trash = folder
            if "\\all" in lowered:
                everything = folder
            if lowered & (_LEFT_OUT | {_TRASH, _JUNK}):
                continue
            if role[0] not in (FOLDER_TRASH, FOLDER_JUNK):
                found.append(folder)
        if not self.is_gmail:
            return found
        if everything is None:
            raise ServerError(
                "Gmail does not show All Mail to mail programs: in Gmail, open"
                ' Settings > Labels, and tick "Show in IMAP" for All Mail'
            )
        return [everything]

    def open(self, folder: OnlineFolder, *, readonly: bool = True) -> int:
        """Open a folder and return its UIDVALIDITY.

        The numbers of its emails (UIDs) hold as long as this stays the same.
        """
        self._opened = None
        validity = self._again(lambda: self._select(folder, readonly=readonly))
        _code, counts = self.session.client.response("EXISTS")
        is_empty = bool(counts) and counts[-1] == b"0"
        self._opened = _Opened(folder, validity, readonly, is_empty)
        return validity

    def uids(self, first: int = 1) -> list[int]:
        """Return the numbers of the emails from `first` on, ascending."""
        if self._opened is not None and self._opened.is_empty:
            # Some servers refuse to list the emails of an empty folder.
            return []
        found: set[int] = set()
        for items in self._fetch(f"{first}:*", "(UID)"):
            uid = _number(items.get("UID"))
            # The server answers with the last email even if its number is lower.
            if uid >= first:
                found.add(uid)
        return sorted(found)

    def describe(
        self, uids: Sequence[int], *, with_message_id: bool = False
    ) -> list[OnlineEmail]:
        """Return what the server says of these emails; ones that are gone lack."""
        if not uids:
            return []
        wanted = ["UID", "FLAGS", "INTERNALDATE", "RFC822.SIZE"]
        if self.is_gmail:
            wanted.append("X-GM-LABELS")
        if with_message_id:
            wanted.append(_MESSAGE_ID)
        found: list[OnlineEmail] = []
        asked = set(uids)
        ordered = sorted(asked)
        for start in range(0, len(ordered), _DESCRIBED_AT_ONCE):
            numbers = _uid_set(ordered[start : start + _DESCRIBED_AT_ONCE])
            for items in self._fetch(numbers, f"({' '.join(wanted)})"):
                # A server may tell of other emails too, whose flags just changed.
                if _number(items.get("UID")) in asked and "RFC822.SIZE" in items:
                    found.append(_online_email(items))
        return sorted(found, key=_uid_of)

    def bodies(self, uids: Sequence[int]) -> dict[int, bytes]:
        """Return the whole emails, as the server has them."""
        found: dict[int, bytes] = {}
        for items in self._fetch(_uid_set(uids), "(UID BODY.PEEK[])"):
            data = items.get("BODY[]")
            if isinstance(data, bytes) and data:
                found[_number(items.get("UID"))] = data
        return found

    @property
    def trash(self) -> OnlineFolder:
        """The trash of the account."""
        if self._trash is None:
            self.folders()
        if self._trash is None:
            raise ServerError("the server names no trash, so nothing was moved")
        return self._trash

    def move_to_trash(self, uids: Sequence[int]) -> None:
        """Move emails of the open folder to the trash.

        This is asked once and never again by itself: after an error, look which
        emails are still there.
        """
        target = quote_imap(encode_imap_folder(self.trash.name))
        numbers = _uid_set(uids)
        if "MOVE" in self.capabilities:
            self._once(lambda: self.session.client.uid("MOVE", numbers, target))
            return
        if "UIDPLUS" not in self.capabilities:
            # A plain EXPUNGE would also delete what others marked as deleted.
            raise ServerError("the server cannot move emails, so nothing was moved")
        self._once(lambda: self.session.client.uid("COPY", numbers, target))
        self._once(
            lambda: self.session.client.uid("STORE", numbers, "+FLAGS", "(\\Deleted)")
        )
        self._once(lambda: self.session.client.uid("EXPUNGE", numbers))

    def _ask_capabilities(self) -> tuple[str, list[object]]:
        status, lines = self.session.client.capability()
        return status, list(lines)

    def _listed(self) -> list[tuple[list[str], str, str]]:
        return self._again(lambda: list(self.session.list_folders()))

    def _select(self, folder: OnlineFolder, *, readonly: bool) -> int:
        client = self.session.client
        name = quote_imap(encode_imap_folder(folder.name))
        status, lines = client.select(name, readonly=readonly)
        if status != "OK":
            raise ServerError(f"{folder.name}: cannot be opened: {_text(lines)}")
        _code, values = client.response("UIDVALIDITY")
        if not values or not values[0]:
            raise ServerError(f"{folder.name}: the server gives no lasting numbers")
        return int(values[0])

    def _fetch(self, numbers: str, items: str) -> list[dict[str, Value]]:
        def ask() -> tuple[str, list[object]]:
            # Answers left from before belong to another request.
            self.session.client.untagged_responses.pop("FETCH", None)
            status, lines = self.session.client.uid("FETCH", numbers, items)
            return status, list(lines)

        return list(parse_fetch(self._ask(ask)))

    def _ask(self, call: Callable[[], tuple[str, list[object]]]) -> list[object]:
        """Return the answer to a request that may be repeated."""
        status, lines = self._again(call)
        if status != "OK":
            raise ServerError(f"the server refuses: {_text(lines)}")
        return lines

    def _again(self, call: Callable[[], _Result]) -> _Result:
        """Call, and after a lost connection connect and call again."""
        attempt = 1
        while True:
            try:
                return call()
            except (imaplib.IMAP4.abort, OSError) as exc:
                if attempt == _ATTEMPTS:
                    raise ServerError(f"the connection was lost: {exc}") from exc
                logger.info("connection lost (%s); connecting again", exc)
            except imaplib.IMAP4.error as exc:
                raise ServerError(str(exc)) from exc
            time.sleep(self.pause * attempt)
            attempt += 1
            self._reopen()

    def _reopen(self) -> None:
        try:
            self.session.reconnect()
            if self._opened is None:
                return
            opened = self._opened
            validity = self._select(opened.folder, readonly=opened.readonly)
        except (imaplib.IMAP4.error, OSError) as exc:
            raise ServerError(f"the connection was lost: {exc}") from exc
        if validity != opened.validity:
            raise ServerError(f"{opened.folder.name}: was made anew; run it again")

    def _once(self, call: Callable[[], tuple[str, Sequence[object]]]) -> None:
        try:
            status, lines = call()
        except (imaplib.IMAP4.error, OSError) as exc:
            raise ServerError(f"the server did not confirm: {exc}") from exc
        if status != "OK":
            raise ServerError(f"the server refuses: {_text(lines)}")


def _online_email(items: dict[str, Value]) -> OnlineEmail:
    flags: set[str] = set()
    for flag in _values(items.get("FLAGS")):
        flags.add(flag.decode("ascii", "replace").lower())
    labels: tuple[str, ...] | None = None
    if "X-GM-LABELS" in items:
        names: list[str] = []
        for label in _values(items["X-GM-LABELS"]):
            names.append(decode_imap_folder(label.decode("utf-8", "replace")))
        labels = tuple(names)
    message_id = b""
    for name, value in items.items():
        if name.startswith("BODY[HEADER") and isinstance(value, bytes):
            message_id = value
    return OnlineEmail(
        uid=_number(items.get("UID")),
        size=_number(items.get("RFC822.SIZE")),
        flags=frozenset(flags),
        received=_time(items.get("INTERNALDATE")),
        labels=labels,
        message_id=message_id_of(message_id),
    )


def message_id_of(headers: bytes) -> str:
    """Return the Message-ID in the headers of an email, without line breaks."""
    value = parse_headers(headers).get("Message-ID", "")
    return "".join(str(value).split())


def _values(value: Value) -> list[bytes]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, bytes)]


def _number(value: Value) -> int:
    if isinstance(value, bytes) and value.isdigit():
        return int(value)
    return 0


def _time(value: Value) -> float | None:
    if not isinstance(value, bytes):
        return None
    try:
        text = value.decode("ascii").strip()
        return datetime.datetime.strptime(text, "%d-%b-%Y %H:%M:%S %z").timestamp()
    except (ValueError, OverflowError):
        return None


def _uid_of(email: OnlineEmail) -> int:
    return email.uid


def _uid_set(uids: Sequence[int]) -> str:
    """Return numbers the short way of IMAP, such as `3:7,9`."""
    ranges: list[str] = []
    start = previous = 0
    for uid in [*sorted(uids), 0]:
        if uid == previous + 1 and start:
            previous = uid
            continue
        if start:
            ranges.append(str(start) if start == previous else f"{start}:{previous}")
        start = previous = uid
    return ",".join(ranges)


def _text(lines: Sequence[object]) -> str:
    parts: list[str] = []
    for line in lines:
        if isinstance(line, bytes):
            parts.append(line.decode("utf-8", errors="replace"))
    return " ".join(parts)
