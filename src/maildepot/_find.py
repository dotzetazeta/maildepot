"""Search the messages of any mailbox source by sender, text, date and size.

`find_messages` reads every source (PST, OST, mbox, `.eml`, maildir, also
inside archives, or a merged tree) and yields the messages that pass a
`MessageFilter`. Text is matched without regard to case, and Turkish `İ`,
`I`, `ı` and `i` all match each other.
"""

from __future__ import annotations

import datetime
import fnmatch
import logging
import re
import unicodedata
from collections.abc import Iterator
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from email import policy
from email.message import Message
from email.parser import BytesHeaderParser
from email.utils import getaddresses
from email.utils import parseaddr
from email.utils import parsedate_to_datetime
from pathlib import Path

from crawler.archives import DEFAULT_EXTRACTION_LIMITS
from crawler.archives import ExtractionLimits

from maildepot._dedup import has_more_text
from maildepot._dedup import parse_message
from maildepot._dedup import summarize
from maildepot._folders import FOLDER_TRASH
from maildepot._folders import canonical_folder
from maildepot._folders import gmail_label_folder
from maildepot._mbox import unquote_from_lines
from maildepot._progress import ByteCounter
from maildepot._reading import SourceItem
from maildepot._reading import SourceReader
from maildepot._sources import SOURCE_ERRORS
from maildepot._sources import Mailbox
from maildepot._sources import with_originals
from maildepot._text import body_text
from maildepot._text import decode_header_value
from maildepot._text import iter_attachments
from maildepot._values import compile_pattern
from maildepot._values import parse_date
from maildepot._values import parse_size
from maildepot._values import to_texts

__all__ = [
    "FoundMessage",
    "MessageFilter",
    "address_of",
    "describe_message",
    "find_messages",
    "fold_text",
    "is_deleted",
    "is_unread",
    "matches_any",
    "message_date",
    "message_folder",
    "message_matches",
    "parse_headers",
    "without_deleted_mark",
]

logger = logging.getLogger(__name__)

_HEADER_PARSER = BytesHeaderParser(policy=policy.compat32)
_HEADER_END = re.compile(rb"\r?\n\r?\n")
_GMAIL_LABELS = "X-Gmail-Labels"
_ANGLE_ADDRESS = re.compile(r"<\s*([^<>\s]+@[^<>\s]+)\s*>")
_MOZILLA_READ = 0x0001
_MOZILLA_DELETED = 0x0008
_MOZILLA_STATUS = re.compile(
    rb"^(X-Mozilla-Status:[ \t]*)([0-9a-f]{1,4})\b", re.IGNORECASE | re.MULTILINE
)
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
_RECIPIENT_HEADERS = ("To", "Cc", "Bcc", "Delivered-To", "X-Original-To")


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
    and `folders` are patterns such as `ali@*` or `Inbox/*`, matched without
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


@dataclass
class FoundMessage:
    """One message that matched.

    `data` is the email as plain bytes (unquoted), `account` and `folder` the
    names a merge would give it. `sender` and `recipients` are decoded header
    text, `date` is timezone-aware or `None`, `size` is `len(data)` and
    `attachments` lists the attachment file names and `body` holds the body
    as text; both are filled only when a filter or the caller needed them.
    """

    source: Mailbox
    account: str
    folder: tuple[str, ...]
    number: int
    data: bytes
    date: datetime.datetime | None
    sender: str
    recipients: str
    subject: str
    size: int
    unread: bool
    message_id: str = ""
    attachments: list[str] = field(default_factory=list)
    from_line: bytes | None = None
    body: str = ""
    has_content: bool = False


def find_messages(
    sources: Sequence[Mailbox],
    message_filter: MessageFilter | None = None,
    *,
    unique: bool = True,
    keep_folder_names: bool = False,
    gmail_labels: bool = True,
    limits: ExtractionLimits | None = None,
    temporary_dir: Path | None = None,
    fallback_charset: str | None = None,
    workers: int = 1,
    failed: dict[str, str] | None = None,
    counter: ByteCounter | None = None,
) -> Iterator[FoundMessage]:
    """Yield the messages of `sources` that match `message_filter`.

    Sources with `copy_of` set are not read again. With `unique`, a message
    found again (in another backup, by the same fingerprint a merge uses) is
    yielded only once, unless the other copy has more text. Folders are named
    as a merge names them, unless `keep_folder_names`; with `gmail_labels`, a
    message from a Gmail Takeout file is placed by its labels. Sources that
    cannot be read are skipped with a logged warning, and added to `failed`
    with the reason, by location. Large PST and OST files are read with
    `workers` processes. `counter` counts the bytes read.
    """
    active = message_filter if message_filter is not None else MessageFilter()
    matcher = _Matcher(active, fallback_charset, keep_folder_names, gmail_labels)
    wanted = _wanted_sources(sources, matcher)
    seen: dict[bytes, int] = {}
    active_limits = limits if limits is not None else DEFAULT_EXTRACTION_LIMITS
    bytes_read = counter if counter is not None else ByteCounter(None)
    with SourceReader(
        limits=active_limits,
        temporary_dir=temporary_dir,
        workers=workers,
        fallback_charset=fallback_charset,
    ) as reader:
        reader.expect(wanted)
        for source in wanted:
            try:
                for found in _matching(reader, source, matcher, bytes_read):
                    if unique and _was_seen(found, seen, fallback_charset):
                        continue
                    yield found
            except SOURCE_ERRORS as exc:
                logger.warning("%s: %s", source.location, exc)
                if failed is not None:
                    failed[source.location] = str(exc)
            reader.release(source)
            bytes_read.end_part(source.size)


def _wanted_sources(sources: Sequence[Mailbox], matcher: _Matcher) -> list[Mailbox]:
    wanted: list[Mailbox] = []
    for source in with_originals(sources):
        if source.copy_of is not None:
            continue
        # Nobody knows whose mail is in an archive that cannot be read.
        if source.error is not None or matcher.matches_account(source.account):
            wanted.append(source)
    return wanted


def _matching(
    reader: SourceReader, source: Mailbox, matcher: _Matcher, counter: ByteCounter
) -> Iterator[FoundMessage]:
    """Yield the emails of one source that match."""
    for item in reader.iter_items(source):
        counter.add(item.size_share)
        if item.error is not None:
            logger.warning("%s: %s", source.location, item.error)
            continue
        if not item.is_mail:
            continue
        found = matcher.match(source, item)
        if found is not None:
            yield found


def _was_seen(
    found: FoundMessage, seen: dict[bytes, int], fallback_charset: str | None
) -> bool:
    """Return whether a copy with as much text was found before; remember this one."""
    summary = summarize(found.data, quoted=False, fallback_charset=fallback_charset)
    known = seen.get(summary.fingerprint)
    if known is not None and not has_more_text(summary.text_length, known):
        return True
    seen[summary.fingerprint] = summary.text_length
    return False


def fold_text(text: str) -> str:
    """Return `text` for comparing without regard to case and accents.

    `İ` and `I` fold to `i`, and so does the dotless `ı`; accents are dropped,
    so that a search for `cagri` finds `Çağrı` and `istanbul` finds
    `İSTANBUL`. The search index folds text the same way.
    """
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    kept: list[str] = []
    for character in decomposed:
        if not unicodedata.combining(character):
            kept.append(character)
    return "".join(kept)


def is_unread(headers: Message) -> bool:
    """Return whether a message is marked unread by its status headers."""
    mozilla = headers.get("X-Mozilla-Status")
    if mozilla is not None:
        try:
            return not int(str(mozilla).strip(), 16) & _MOZILLA_READ
        except ValueError:
            pass
    status = headers.get("Status")
    if status is not None:
        return "R" not in str(status).upper()
    return False


def is_deleted(headers: Message) -> bool:
    """Return whether Thunderbird marked a message as deleted."""
    return bool(_mozilla_flags(headers) & _MOZILLA_DELETED)


def _mozilla_flags(headers: Message) -> int:
    value = headers.get("X-Mozilla-Status")
    try:
        return int(str(value or "0").strip(), 16)
    except ValueError:
        return 0


def without_deleted_mark(data: bytes) -> bytes:
    """Return a message without the mark, which would hide it in `Trash` too."""
    head = _header_block(data)
    match = _MOZILLA_STATUS.search(head)
    if match is None:
        return data
    flags = int(match.group(2), 16) & ~_MOZILLA_DELETED
    start, end = match.span(2)
    return data[:start] + b"%04x" % flags + data[end:]


def message_folder(
    item: SourceItem,
    headers: Message | None,
    *,
    keep_folder_names: bool = False,
    gmail_labels: bool = True,
) -> tuple[str, ...]:
    """Return the folder a merge puts a message in.

    That is the source's folder with well-known names unified, or, for a
    message of a Gmail Takeout file, the folder of its labels. Thunderbird
    leaves a deleted message in its file until the folder is compacted; it goes
    to `Trash`.
    """
    if headers is not None and is_deleted(headers):
        return (FOLDER_TRASH,)
    if gmail_labels and headers is not None:
        labels = headers.get(_GMAIL_LABELS)
        if labels is not None:
            # Takeout writes labels with letters outside ASCII as encoded words.
            text = decode_header_value(labels)
            return gmail_label_folder(_split_labels(text))
    return canonical_folder(item.folder, role=item.role, keep_names=keep_folder_names)


def _split_labels(value: str) -> list[str]:
    """Split a Gmail label list; labels with commas are quoted."""
    labels: list[str] = []
    current: list[str] = []
    quoted = False
    for character in " ".join(value.split()):
        if character == '"':
            quoted = not quoted
        elif character == "," and not quoted:
            labels.append("".join(current))
            current = []
        else:
            current.append(character)
    labels.append("".join(current))
    return labels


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


class _Matcher:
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
    if after is not None and date < _aware(after):
        return False
    return before is None or date < _aware(before)


def describe_message(
    source: Mailbox,
    item: SourceItem,
    *,
    with_content: bool = False,
    keep_folder_names: bool = False,
    gmail_labels: bool = True,
    fallback_charset: str | None = None,
) -> FoundMessage:
    """Return the facts of one message read from `source`.

    With `with_content`, the body text and the attachment names are read too,
    which needs the whole message parsed.
    """
    data = unquote_from_lines(item.data) if item.is_quoted else item.data
    headers = parse_headers(data)
    folder = message_folder(
        item, headers, keep_folder_names=keep_folder_names, gmail_labels=gmail_labels
    )
    fallback = fallback_charset
    found = FoundMessage(
        source=source,
        account=source.account,
        folder=folder,
        number=item.number,
        data=data,
        date=message_date(headers),
        sender=decode_header_value(headers.get("From", ""), fallback),
        recipients=_recipients(headers, fallback),
        subject=decode_header_value(headers.get("Subject", ""), fallback),
        size=len(data),
        unread=is_unread(headers),
        message_id=str(headers.get("Message-ID", "")).strip(),
        from_line=item.from_line,
    )
    if with_content:
        fill_content(found, fallback)
    return found


def parse_headers(data: bytes) -> Message:
    """Parse only the header block of an email, which is fast for large ones."""
    return _HEADER_PARSER.parsebytes(_header_block(data))


def fill_content(found: FoundMessage, fallback_charset: str | None = None) -> None:
    """Read the body text and attachment names of a found message."""
    if found.has_content:
        return
    message = parse_message(found.data)
    found.body = body_text(message, fallback_charset)
    for attachment in iter_attachments(message, fallback_charset):
        found.attachments.append(attachment.filename or "(unnamed)")
    found.has_content = True


def message_matches(
    found: FoundMessage,
    message_filter: MessageFilter,
    *,
    fallback_charset: str | None = None,
) -> bool:
    """Return whether a found message matches `message_filter`.

    The body and attachments are read when the filter needs them.
    """
    return _Matcher(message_filter, fallback_charset).matches(found)


def _header_block(data: bytes) -> bytes:
    end = _HEADER_END.search(data)
    if end is None:
        return data
    return data[: end.end()]


def _recipients(headers: Message, fallback: str | None) -> str:
    values: list[str] = []
    for name in _RECIPIENT_HEADERS:
        for value in headers.get_all(name) or []:
            values.append(decode_header_value(value, fallback))
    found: list[str] = []
    for display, address in getaddresses(values):
        if display and address:
            found.append(f"{display} <{address}>")
        elif address:
            found.append(address)
    return ", ".join(dict.fromkeys(found))


def address_of(sender: str) -> str:
    """Return the address in a decoded `From` header, in lower case."""
    match = _ANGLE_ADDRESS.search(sender)
    if match is not None:
        return match.group(1).lower()
    address = parseaddr(sender)[1]
    if "@" not in address:
        return ""
    return address.lower()


def message_date(headers: Message) -> datetime.datetime | None:
    """Return the `Date` header as a timezone-aware time, or `None`."""
    value = headers.get("Date")
    if not value:
        return None
    try:
        moment = parsedate_to_datetime(str(value))
    except (TypeError, ValueError, IndexError):
        return None
    if moment is None:
        return None
    return _aware(moment)


def _aware(moment: datetime.datetime) -> datetime.datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=datetime.timezone.utc)
    return moment


def matches_any(value: str, patterns: tuple[str, ...]) -> bool:
    """Return whether a name is like one of `patterns`, or there are none."""
    if not patterns:
        return True
    folded = fold_text(value)
    for pattern in patterns:
        if fnmatch.fnmatchcase(folded, fold_text(pattern)):
            return True
    return False
