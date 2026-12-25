"""An email as a search returns it, read in full only when asked for."""

from __future__ import annotations

import datetime
import weakref
from collections import OrderedDict
from collections.abc import Iterable
from collections.abc import Iterator
from dataclasses import dataclass

from maildepot._exceptions import MaildepotError
from maildepot._messages.duplicates import parse_message
from maildepot._messages.headers import address_of
from maildepot._messages.text import iter_attachments
from maildepot._reading.reader import SourceItem
from maildepot._reading.reader import SourceReader
from maildepot._scan.mailbox import SOURCE_ERRORS
from maildepot._scan.mailbox import Mailbox
from maildepot._search.message import FoundMessage
from maildepot._search.message import describe_message
from maildepot._search.message import fill_content

__all__ = ["Attachment", "Email", "EmailLoader", "found_message", "found_message_facts"]

_MAX_CACHE_BYTES = 64 * 1024 * 1024
_MAX_OPEN_MAILBOXES = 8


@dataclass(frozen=True)
class Attachment:
    """A file attached to an email.

    `name` is its file name, or `unnamed`; `data` holds its bytes.
    """

    name: str
    content_type: str
    data: bytes

    @property
    def size(self) -> int:
        """The size in bytes."""
        return len(self.data)

    def __repr__(self) -> str:
        """Show the name and size, not the bytes."""
        return f"Attachment({self.name!r}, {self.size:,} bytes)"


class Email:
    """An email found in a mail file.

    The headers are there at once; the body and the attachments are taken out
    of the email when they are asked for. An email found with a `MailLite` is
    read from its mail file only when `data` or `attachments` is used.
    """

    def __init__(
        self,
        found: FoundMessage,
        *,
        loader: EmailLoader | None = None,
        fallback_charset: str | None = None,
    ) -> None:
        self._found = found
        self._loader = loader
        self._fallback = fallback_charset
        self._attachments: list[Attachment] | None = None

    def __repr__(self) -> str:
        """Show the date, sender and subject."""
        day = self.date.date().isoformat() if self.date is not None else "undated"
        return f"<Email {day} {self.sender!r} {self.subject!r}>"

    @property
    def date(self) -> datetime.datetime | None:
        """When it was sent, with a time zone, or `None` without a valid date."""
        return self._found.date

    @property
    def sender(self) -> str:
        """The `From` header, such as `Emma Clark <emma@example.com>`."""
        return self._found.sender

    @property
    def address(self) -> str:
        """The address of the sender in lower case, or `""` if it has none."""
        return address_of(self._found.sender)

    @property
    def recipients(self) -> str:
        """Everybody it was sent to: `To`, `Cc` and `Bcc`."""
        return self._found.recipients

    @property
    def subject(self) -> str:
        """The subject."""
        return self._found.subject

    @property
    def body(self) -> str:
        """The body as plain text, also when it was written as HTML."""
        if not self._found.has_content:
            self._load()
            fill_content(self._found, self._fallback)
        return self._found.body

    @property
    def attachments(self) -> list[Attachment]:
        """The files attached to it."""
        if self._attachments is None:
            files: list[Attachment] = []
            message = parse_message(self.data)
            for found in iter_attachments(message, self._fallback):
                name = found.filename or "unnamed"
                files.append(Attachment(name, found.content_type, found.data))
            self._attachments = files
        return self._attachments

    @property
    def data(self) -> bytes:
        """The whole email as bytes, as an `.eml` file holds it."""
        self._load()
        return self._found.data

    @property
    def size(self) -> int:
        """The size of the whole email in bytes."""
        return self._found.size

    @property
    def is_unread(self) -> bool:
        """Whether it is marked unread."""
        return self._found.unread

    @property
    def message_id(self) -> str:
        """The `Message-ID` header."""
        return self._found.message_id

    @property
    def account(self) -> str:
        """The account it belongs to."""
        return self._found.account

    @property
    def folder(self) -> str:
        """Its folder, such as `Inbox/2019`, by the name a merge gives it."""
        return "/".join(self._found.folder)

    @property
    def mailbox(self) -> Mailbox:
        """The mail file it was found in."""
        return self._found.source

    @property
    def is_loaded(self) -> bool:
        """Whether `data` is there without reading the mail file."""
        return bool(self._found.data) or self._loader is None

    def _load(self) -> None:
        if self._found.data or self._loader is None:
            return
        self._loader.load(self._found)


def found_message(email: Email) -> FoundMessage:
    """Return what the exporters need of an email, with its data."""
    email._load()
    return email._found


def found_message_facts(email: Email) -> FoundMessage:
    """Return what is known of an email without reading it again."""
    return email._found


class EmailLoader:
    """Read emails again whose place in their mail file is known.

    Emails are asked for one by one, in any order, but a mail file can only be
    read forwards. The loader therefore stays where it is in each mail file, and
    keeps the emails it passes that will be asked for, up to a limit.
    """

    def __init__(self, wanted: Iterable[FoundMessage], reader: SourceReader) -> None:
        self._reader = reader
        self._wanted: dict[str, set[int]] = {}
        sources: dict[str, Mailbox] = {}
        for found in wanted:
            sources[found.source.location] = found.source
            self._wanted.setdefault(found.source.location, set()).add(found.number)
        reader.expect(sources.values())
        self._open: OrderedDict[str, _Place] = OrderedDict()
        self._cache: OrderedDict[tuple[str, int], SourceItem] = OrderedDict()
        self._cached_bytes = 0
        weakref.finalize(self, _close, self._open, reader)

    def load(self, found: FoundMessage) -> None:
        """Fill in `data`; raises `MaildepotError` if it is no longer there."""
        location = found.source.location
        try:
            item = self._item(found.source, found.number)
        except SOURCE_ERRORS as exc:
            self._open.pop(location, None)
            raise MaildepotError(f"{location}: {exc}") from exc
        if item is not None:
            fresh = describe_message(found.source, item)
            if fresh.message_id == found.message_id and fresh.date == found.date:
                found.data = fresh.data
                found.from_line = fresh.from_line
                return
        raise MaildepotError(
            f"{location}: the email {found.subject!r} is no longer at its place;"
            " update the index"
        )

    def _item(self, source: Mailbox, number: int) -> SourceItem | None:
        location = source.location
        cached = self._cache.pop((location, number), None)
        if cached is not None:
            self._cached_bytes -= len(cached.data)
            return cached
        place = self._open.get(location)
        if place is None or place.number >= number:
            place = _Place(self._reader.iter_items(source, start=number - 1))
            self._open[location] = place
        self._open.move_to_end(location)
        while len(self._open) > _MAX_OPEN_MAILBOXES:
            self._open.popitem(last=False)
        wanted = self._wanted.get(location, set())
        for item in place.items:
            if item.error is not None:
                continue
            place.number = item.number
            if item.number == number:
                return item
            if item.number in wanted:
                self._keep(location, item)
        return None

    def _keep(self, location: str, item: SourceItem) -> None:
        self._cache[location, item.number] = item
        self._cached_bytes += len(item.data)
        while self._cached_bytes > _MAX_CACHE_BYTES and self._cache:
            _key, dropped = self._cache.popitem(last=False)
            self._cached_bytes -= len(dropped.data)


@dataclass
class _Place:
    """How far a mail file was read."""

    items: Iterator[SourceItem]
    number: int = 0


def _close(places: OrderedDict[str, _Place], reader: SourceReader) -> None:
    # The files must be closed before Windows lets them be removed.
    places.clear()
    reader.close()
