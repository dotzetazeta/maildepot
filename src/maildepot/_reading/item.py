"""One item of a mail file, and the conversion of PST items into them.

This module holds what both a `SourceReader` and its worker processes need,
so that the workers import as little as possible.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from collections.abc import Iterator
from dataclasses import dataclass
from dataclasses import field

from maildepot._messages.text import TEXT_ERRORS
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.email import build_email
from maildepot._outlook.email import build_headers
from maildepot._outlook.email import is_mail_class
from maildepot._outlook.named_properties import NamedProperties
from maildepot._outlook.pst import PstEntry
from maildepot._outlook.pst import PstFile
from maildepot._scan.mailbox import Mailbox

__all__ = [
    "PstSelection",
    "SourceItem",
    "convert_pst_entry",
    "iter_pst_file_items",
]

logger = logging.getLogger(__name__)


@dataclass
class SourceItem:
    """One item of a source.

    `folder` is the folder path as the source names it, `role` the well-known
    folder a PST names it as. `number` counts the items of the source from 1.
    `data` holds the email; `is_quoted` tells whether its `>From ` lines are
    quoted, as in an mbox file. `is_mail` is false for contacts, appointments
    and other items that are not email. `error` says why an item could not be
    read, and `issues` lists content that was lost while converting it.
    `size_share` is how many bytes of the source the item stands for, for a
    progress meter: its own size, or an even share of a PST or OST file.
    For PST and OST items, `message` keeps the Outlook item (the one an email
    was built from, or the contact, appointment or other item), `names` the
    named properties of the file and `store_name` the name Outlook shows for
    the data file.
    """

    folder: tuple[str, ...]
    role: str | None
    number: int
    data: bytes = b""
    is_quoted: bool = False
    from_line: bytes | None = None
    is_mail: bool = True
    error: str | None = None
    issues: list[str] = field(default_factory=list)
    size_share: int = 0
    message: MapiMessage | None = None
    names: NamedProperties | None = None
    store_name: str | None = None


@dataclass(frozen=True)
class PstSelection:
    """Which items of a PST or OST file to read, and how much of each.

    Without `with_mail`, only contacts, appointments and other items that are
    not email are converted.
    """

    only_folders: Collection[str] | None = None
    skip_folders: Collection[str] | None = None
    per_folder: int | None = None
    headers_only: bool = False
    with_mail: bool = True


def iter_pst_file_items(
    pst_file: PstFile,
    source: Mailbox,
    selection: PstSelection,
    start: int = 0,
    stop: int | None = None,
) -> Iterator[SourceItem]:
    """Yield the items of an open PST file numbered above `start`, up to `stop`."""
    entries = pst_file.iter_entries(
        only_folders=selection.only_folders,
        skip_folders=selection.skip_folders,
        per_folder=selection.per_folder,
        headers_only=selection.headers_only,
        start=start,
        stop=stop,
    )
    for entry in entries:
        if not selection.with_mail and _is_mail(entry):
            continue
        yield convert_pst_entry(entry, source, headers_only=selection.headers_only)


def _is_mail(entry: PstEntry) -> bool:
    if entry.message is None:
        return False
    return is_mail_class(entry.message.message_class)


def convert_pst_entry(
    entry: PstEntry, source: Mailbox, *, headers_only: bool = False
) -> SourceItem:
    """Return the item for one PST entry, with the email built for mail."""
    if entry.message is None:
        return SourceItem(entry.folder, entry.role, entry.number, error=entry.error)
    if not is_mail_class(entry.message.message_class):
        return SourceItem(
            entry.folder,
            entry.role,
            entry.number,
            is_mail=False,
            message=entry.message,
        )
    issues: list[str] = []
    headers = [
        ("X-Maildepot-Source", source.location),
        ("X-Maildepot-Folder", "/".join(entry.folder)),
    ]
    try:
        if headers_only:
            data = build_headers(entry.message, extra_headers=headers)
        else:
            data = build_email(entry.message, extra_headers=headers, issues=issues)
    except TEXT_ERRORS as exc:
        # One message that cannot be rebuilt must not stop the file.
        logger.warning(
            "%s: item %d: cannot convert: %s", source.location, entry.number, exc
        )
        return SourceItem(
            entry.folder, entry.role, entry.number, error=f"cannot convert: {exc}"
        )
    return SourceItem(
        entry.folder,
        entry.role,
        entry.number,
        data=data,
        issues=issues,
        message=entry.message,
    )
