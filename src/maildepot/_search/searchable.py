"""The search that mail files, mail homes and indexes have in common."""

from __future__ import annotations

import datetime
from abc import ABC
from abc import abstractmethod
from collections.abc import Iterable
from collections.abc import Iterator
from collections.abc import Sequence

from maildepot._common.progress import reading_meter
from maildepot._common.values import parse_date
from maildepot._common.values import parse_size
from maildepot._common.values import to_texts
from maildepot._config import FileOptions
from maildepot._config import uses_config
from maildepot._exceptions import ConfigError
from maildepot._exceptions import IncompleteError
from maildepot._owners.choice import choose_accounts
from maildepot._reading.settings import ReadingSettings
from maildepot._scan.mailbox import Mailbox
from maildepot._search.email import Email
from maildepot._search.filters import MessageFilter
from maildepot._search.find import find_messages

__all__ = [
    "Date",
    "Searchable",
    "Size",
    "Texts",
    "message_filter_of",
    "search_mailboxes",
]

Texts = str | Iterable[str]
Date = str | datetime.date
Size = str | int


class Searchable(ABC):
    """Something with emails to search."""

    # What the file of `config=` says, for the arguments that are not given.
    _config: FileOptions | None = None

    @uses_config("find")
    def find(
        self,
        text: Texts | None = None,
        *,
        sender: Texts | None = None,
        to: Texts | None = None,
        person: Texts | None = None,
        subject: Texts | None = None,
        body: Texts | None = None,
        attachment: Texts | None = None,
        after: Date | None = None,
        before: Date | None = None,
        min_size: Size | None = None,
        max_size: Size | None = None,
        account: Texts | None = None,
        folder: Texts | None = None,
        unread: bool | None = None,
        has_attachments: bool | None = None,
        regex: bool = False,
        unique: bool = True,
        skip_unreadable: bool = False,
    ) -> Iterator[Email]:
        """Yield the emails that match everything given; all emails without it.

        Text is found anywhere, whatever its case and accents: `text` in the
        subject, body, sender, recipients or attachment names, `person` in the
        sender or a recipient, and the others where their name says. A list
        matches when one of its texts does. With `regex`, these are regular
        expressions.

        `attachment`, `account` and `folder` are patterns such as `*.pdf`,
        `emma@*` or `Inbox/*`. Dates are such as `2019`, `2019-03` or
        `2019-03-05`; `after` includes that day and `before` does not. Sizes
        are such as `5 MB`.

        An email that several mail files hold comes once, unless `unique` is
        false. When a mail file cannot be read, the emails of the others come
        first and `IncompleteError` is raised at the end; with
        `skip_unreadable` it is only logged.
        """
        message_filter = message_filter_of(
            text=text,
            sender=sender,
            to=to,
            person=person,
            subject=subject,
            body=body,
            attachment=attachment,
            after=after,
            before=before,
            min_size=min_size,
            max_size=max_size,
            account=account,
            folder=folder,
            unread=unread,
            has_attachments=has_attachments,
            regex=regex,
        )
        return self._search(
            message_filter, unique=unique, skip_unreadable=skip_unreadable
        )

    @abstractmethod
    def _search(
        self, message_filter: MessageFilter, *, unique: bool, skip_unreadable: bool
    ) -> Iterator[Email]:
        """Yield the emails that match."""


def message_filter_of(
    *,
    text: Texts | None = None,
    sender: Texts | None = None,
    to: Texts | None = None,
    person: Texts | None = None,
    subject: Texts | None = None,
    body: Texts | None = None,
    attachment: Texts | None = None,
    after: Date | None = None,
    before: Date | None = None,
    min_size: Size | None = None,
    max_size: Size | None = None,
    account: Texts | None = None,
    folder: Texts | None = None,
    unread: bool | None = None,
    has_attachments: bool | None = None,
    regex: bool = False,
) -> MessageFilter:
    """Return the filter that the arguments of `Searchable.find` describe."""
    return MessageFilter(
        texts=_texts(text, "text"),
        senders=_texts(sender, "sender"),
        recipients=_texts(to, "to"),
        people=_texts(person, "person"),
        subjects=_texts(subject, "subject"),
        bodies=_texts(body, "body"),
        attachment_names=_texts(attachment, "attachment"),
        after=parse_date(after) if after is not None else None,
        before=parse_date(before) if before is not None else None,
        min_size=parse_size(min_size) if min_size is not None else None,
        max_size=parse_size(max_size) if max_size is not None else None,
        accounts=_texts(account, "account"),
        folders=_texts(folder, "folder"),
        unread=unread,
        has_attachments=has_attachments,
        regex=regex,
    )


def search_mailboxes(
    sources: Sequence[Mailbox],
    message_filter: MessageFilter,
    settings: ReadingSettings,
    *,
    unique: bool,
    skip_unreadable: bool,
) -> Iterator[Email]:
    """Yield the emails of `sources` that match (see `Searchable.find`)."""
    failed: dict[str, str] = {}
    count = 0
    chosen = choose_accounts(sources, message_filter.accounts, limits=settings.limits)
    sizes: list[int | None] = []
    for source in chosen:
        if source.copy_of is None:
            sizes.append(source.size)
    with reading_meter("Reading", sizes, enabled=settings.progress) as counter:
        for found in find_messages(
            chosen,
            message_filter,
            unique=unique,
            keep_folder_names=settings.keep_folder_names,
            gmail_labels=settings.gmail_labels,
            limits=settings.limits,
            fallback_charset=settings.fallback_charset,
            workers=settings.workers,
            failed=failed,
            counter=counter,
        ):
            count += 1
            yield Email(found, fallback_charset=settings.fallback_charset)
    if failed and not skip_unreadable:
        raise IncompleteError(count, failed)


def _texts(value: Texts | None, name: str) -> tuple[str, ...]:
    """Return one or more texts; an empty list would otherwise match everything."""
    texts = to_texts(value, name)
    if value is not None and not texts:
        raise ConfigError(f"{name} is an empty list; leave it out to match any")
    return texts
