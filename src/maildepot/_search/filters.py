"""What to look for, and whether an email matches it."""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass

from maildepot._common.matching import fold_text
from maildepot._common.matching import matches_any
from maildepot._common.values import compile_pattern
from maildepot._common.values import parse_date
from maildepot._common.values import parse_size
from maildepot._common.values import to_texts
from maildepot._messages.headers import aware
from maildepot._reading.reader import SourceItem
from maildepot._scan.mailbox import Mailbox
from maildepot._search.message import FoundMessage
from maildepot._search.message import describe_message
from maildepot._search.message import fill_content

__all__ = [
    "Matcher",
    "MessageFilter",
    "message_matches",
]

# The fields of a filter that take several texts; the first group are regular
# expressions when the filter says so.
_PATTERN_FIELDS = (
    "senders",
    "recipients",
    "people",
    "subjects",
    "bodies",
    "texts",
)
_TEXT_FIELDS = (*_PATTERN_FIELDS, "attachment_names", "accounts", "folders")


@dataclass(frozen=True)
class MessageFilter:
    """What a message must match; an empty filter matches every message.

    Each field takes several values, of which one must match; all fields that
    are set must match. `senders` match the `From` header (name or address),
    `recipients` the `To`, `Cc`, `Bcc` and delivery headers, `subjects` the
    subject and `bodies` the body text; `people` match the sender or a
    recipient, and `texts` any of those and the attachment names. With
    `regex` the values are regular expressions, otherwise text that is
    contained. `attachment_names` are patterns such as
    `*.pdf`. Sizes are in bytes of the whole message, dates are compared with
    the `Date` header (`after` is inclusive, `before` exclusive). `accounts`
    and `folders` are patterns such as `emma@*` or `Inbox/*`, matched without
    regard to case. One text may be given instead of a tuple, a size as `5M`
    and a date as `2019-03`. Raises `ConfigError` for a value that is not
    valid.
    """

    senders: tuple[str, ...] = ()
    recipients: tuple[str, ...] = ()
    subjects: tuple[str, ...] = ()
    bodies: tuple[str, ...] = ()
    texts: tuple[str, ...] = ()
    people: tuple[str, ...] = ()
    has_attachments: bool | None = None
    attachment_names: tuple[str, ...] = ()
    min_size: int | None = None
    max_size: int | None = None
    after: datetime.datetime | None = None
    before: datetime.datetime | None = None
    accounts: tuple[str, ...] = ()
    folders: tuple[str, ...] = ()
    unread: bool | None = None
    regex: bool = False

    def __post_init__(self) -> None:
        """Convert the values given as text, and check them."""
        for name in _TEXT_FIELDS:
            values = to_texts(getattr(self, name), name)
            self._set(name, values)
            if self.regex and name in _PATTERN_FIELDS:
                for value in values:
                    compile_pattern(value)
        for name in ("min_size", "max_size"):
            size = getattr(self, name)
            if size is not None:
                self._set(name, parse_size(size))
        for name in ("after", "before"):
            date = getattr(self, name)
            if date is not None:
                self._set(name, parse_date(date))

    def _set(self, name: str, value: object) -> None:
        # The filter is frozen for everybody else.
        object.__setattr__(self, name, value)

    @property
    def needs_body(self) -> bool:
        """Whether matching needs the body and attachments, not only headers."""
        if self.bodies or self.texts or self.attachment_names:
            return True
        return self.has_attachments is not None


class _Needles:
    """The values of one filter field, ready to search text for."""

    def __init__(self, values: tuple[str, ...], *, regex: bool) -> None:
        self.patterns: list[re.Pattern[str]] = []
        self.folded: list[str] = []
        for value in values:
            if regex:
                self.patterns.append(re.compile(value, re.IGNORECASE))
            else:
                self.folded.append(fold_text(value))

    @property
    def is_empty(self) -> bool:
        return not self.patterns and not self.folded

    def found_in(self, haystacks: list[str]) -> bool:
        """Return whether any value occurs in any of `haystacks`."""
        if self.is_empty:
            return True
        for pattern in self.patterns:
            for text in haystacks:
                if pattern.search(text):
                    return True
        if not self.folded:
            return False
        folded_haystacks: list[str] = []
        for text in haystacks:
            folded_haystacks.append(fold_text(text))
        for needle in self.folded:
            for text in folded_haystacks:
                if needle in text:
                    return True
        return False


class Matcher:
    """Check messages against a filter, cheap facts first."""

    def __init__(
        self,
        message_filter: MessageFilter,
        fallback: str | None,
        keep_folder_names: bool = False,
        gmail_labels: bool = True,
    ) -> None:
        self.filter = message_filter
        self.fallback = fallback
        self.keep_folder_names = keep_folder_names
        self.gmail_labels = gmail_labels
        regex = message_filter.regex
        self._senders = _Needles(message_filter.senders, regex=regex)
        self._recipients = _Needles(message_filter.recipients, regex=regex)
        self._people = _Needles(message_filter.people, regex=regex)
        self._subjects = _Needles(message_filter.subjects, regex=regex)
        self._bodies = _Needles(message_filter.bodies, regex=regex)
        self._texts = _Needles(message_filter.texts, regex=regex)

    def match(self, source: Mailbox, item: SourceItem) -> FoundMessage | None:
        """Return the facts of an item if it matches."""
        found = describe_message(
            source,
            item,
            keep_folder_names=self.keep_folder_names,
            gmail_labels=self.gmail_labels,
            fallback_charset=self.fallback,
        )
        if self.matches(found):
            return found
        return None

    def matches(self, found: FoundMessage) -> bool:
        if not self.matches_account(found.account):
            return False
        if not matches_any("/".join(found.folder), self.filter.folders):
            return False
        if not self.matches_headers(
            found.sender,
            found.recipients,
            found.subject,
            found.date,
            found.size,
            found.unread,
        ):
            return False
        if not self.filter.needs_body:
            return True
        fill_content(found, self.fallback)
        return self.matches_content(
            found.sender,
            found.recipients,
            found.subject,
            found.body,
            found.attachments,
        )

    def matches_account(self, account: str) -> bool:
        return matches_any(account, self.filter.accounts)

    def matches_headers(
        self,
        sender: str,
        recipients: str,
        subject: str,
        date: datetime.datetime | None,
        size: int,
        unread: bool,
    ) -> bool:
        wanted = self.filter
        if wanted.min_size is not None and size < wanted.min_size:
            return False
        if wanted.max_size is not None and size > wanted.max_size:
            return False
        if wanted.unread is not None and unread != wanted.unread:
            return False
        if not _is_between(date, wanted.after, wanted.before):
            return False
        if not self._senders.found_in([sender]):
            return False
        if not self._recipients.found_in([recipients]):
            return False
        if not self._people.found_in([sender, recipients]):
            return False
        return self._subjects.found_in([subject])

    def matches_content(
        self,
        sender: str,
        recipients: str,
        subject: str,
        body: str,
        attachments: list[str],
    ) -> bool:
        wanted = self.filter
        has_attachments = bool(attachments)
        if wanted.has_attachments is not None and has_attachments != (
            wanted.has_attachments
        ):
            return False
        if wanted.attachment_names:
            found = False
            for name in attachments:
                if matches_any(name, wanted.attachment_names):
                    found = True
                    break
            if not found:
                return False
        if not self._bodies.found_in([body]):
            return False
        everything = [sender, recipients, subject, body, *attachments]
        return self._texts.found_in(everything)


def _is_between(
    date: datetime.datetime | None,
    after: datetime.datetime | None,
    before: datetime.datetime | None,
) -> bool:
    if after is None and before is None:
        return True
    if date is None:
        return False
    if after is not None and date < aware(after):
        return False
    return before is None or date < aware(before)


def message_matches(
    found: FoundMessage,
    message_filter: MessageFilter,
    *,
    fallback_charset: str | None = None,
) -> bool:
    """Return whether a found message matches `message_filter`.

    The body and attachments are read when the filter needs them.
    """
    return Matcher(message_filter, fallback_charset).matches(found)
