"""Describe a file as a mail file, or note why it cannot be read."""

from __future__ import annotations

import logging
from pathlib import Path

from maildepot._scan.kinds import HEAD_BYTES
from maildepot._scan.kinds import MBOX_EXTENSIONS
from maildepot._scan.kinds import detect_kind
from maildepot._scan.kinds import lost_bytes
from maildepot._scan.kinds import may_be_mail
from maildepot._scan.kinds import outlook_kind
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind
from maildepot._scan.path_accounts import guess_account

__all__ = [
    "add_unreadable",
    "failed_source",
    "file_size",
    "file_source",
    "read_head",
]

logger = logging.getLogger(__name__)


def read_head(path: str, sources: list[Mailbox]) -> bytes | None:
    """Return the first bytes of a file; add it to `sources` if that fails."""
    try:
        with Path(path).open("rb") as handle:
            return handle.read(HEAD_BYTES)
    except OSError as exc:
        add_unreadable(path, exc, sources)
        return None


def add_unreadable(path: str, exc: OSError, sources: list[Mailbox]) -> None:
    logger.warning("cannot read %s: %s", path, exc)
    if not may_be_mail(path):
        return
    reason = f"cannot be read: {exc.strerror or exc}"
    kind = outlook_kind(path) or MailboxKind.UNKNOWN
    sources.append(failed_source(path, reason, kind=kind))


def failed_source(
    path: str,
    error: str,
    *,
    kind: MailboxKind = MailboxKind.UNKNOWN,
    member: str | None = None,
    size: int | None = None,
) -> Mailbox:
    """Return a source for something that cannot be read, with the reason."""
    parts = path.split("/")
    if member is not None:
        parts.extend(member.strip("/").split("/"))
    account, folder = guess_account(parts, kind)
    return Mailbox(
        kind=kind,
        path=path,
        member=member,
        size=size,
        account=account,
        folder_path=folder,
        error=error,
    )


def file_source(
    path: str, member: str | None, head: bytes, size: int | None
) -> Mailbox | None:
    """Return the source for a PST, OST or mbox file, or `None` if it is neither.

    A file that is named as one, but does not start as one, gets an error.
    """
    parts = path.split("/")
    if member is not None:
        # The archive name stands in for the directory that was packed.
        parts.extend(member.strip("/").split("/"))
    name = parts[-1]
    kind = detect_kind(head, name)
    if kind is not None:
        account, folder = guess_account(parts, kind)
        return Mailbox(
            kind=kind,
            path=path,
            member=member,
            size=size,
            account=account,
            folder_path=folder,
            warning=_warning(kind, head, size),
        )
    outlook = outlook_kind(name)
    if outlook is not None:
        reason = "the file is empty"
        if head:
            reason = "not an Outlook data file, or its first bytes are damaged"
        return failed_source(path, reason, kind=outlook, member=member, size=size)
    if head and name.lower().endswith(MBOX_EXTENSIONS):
        reason = 'not an mbox file: it does not start with a "From " line'
        return failed_source(
            path, reason, kind=MailboxKind.MBOX, member=member, size=size
        )
    return None


def _warning(kind: MailboxKind, head: bytes, size: int | None) -> str | None:
    if kind is MailboxKind.MBOX:
        return None
    lost = lost_bytes(head, size)
    if not lost:
        return None
    return (
        f"the file is cut off: its last {lost:,} bytes are missing, and mail may be"
        " missing with them; copy it again from its source if you can"
    )


def file_size(path: str) -> int:
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0
