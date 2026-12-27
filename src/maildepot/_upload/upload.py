"""Upload a mail home to an IMAP account.

`upload_tree` copies every message of one account of a tree, as `merge`
writes it, to an IMAP server, folder by folder. Well-known folders go to the
folders the server marks as special (RFC 6154), so `Sent` lands in Gmail's
`[Gmail]/Sent Mail` or Outlook.com's `Sent Items`, and the other folders are
created as needed. Each message keeps its date and its read state.

An upload can be stopped and run again: the messages already uploaded are
remembered in a small SQLite file beside the mail home and skipped.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from email.utils import parsedate_to_datetime

from crawler.tools import ProgressMeter

from maildepot._common.values import PathLike
from maildepot._common.values import full_path
from maildepot._exceptions import UploadError
from maildepot._messages.headers import is_unread
from maildepot._messages.headers import parse_headers
from maildepot._messages.mbox import unquote_from_lines
from maildepot._reading.reader import SourceReader
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.tree import account_sources
from maildepot._scan.tree import with_whole_folders
from maildepot._server.imap import IMAP_SPECIAL_USE
from maildepot._server.imap import ImapSession
from maildepot._server.imap import ImapSettings
from maildepot._upload.state import UploadState

__all__ = [
    "UploadReport",
    "upload_tree",
]

_HEADER_END = re.compile(rb"\r?\n\r?\n")


@dataclass
class UploadReport:
    """What `upload_tree` did.

    `uploaded` counts the messages sent, `already` those skipped because an
    earlier run sent them, and `failed` those the server refused, which are
    listed in `failures` as `(folder, reason)`. `folders` maps each folder of
    the mail home to the server folder it went to.
    """

    account: str
    dry_run: bool
    uploaded: int = 0
    already: int = 0
    failed: int = 0
    bytes_uploaded: int = 0
    folders: dict[str, str] = field(default_factory=dict)
    failures: list[tuple[str, str]] = field(default_factory=list)


def upload_tree(
    tree: PathLike,
    settings: ImapSettings,
    *,
    account: str | None = None,
    folders: Sequence[str] = (),
    dry_run: bool = False,
    progress: ProgressMeter | None = None,
) -> UploadReport:
    """Upload the messages of one account of `tree` to an IMAP server.

    `account` names the account directory, and may be left out when the mail home
    has only one. `folders` limits the upload to folders such as `Inbox` or
    `Sent/2019` (with subfolders); one that the account does not have raises
    `UploadError`. All emails go into one folder of the server when `settings` has a
    `to_folder`. With `dry_run`, the server is asked for its
    folders, but nothing is created or uploaded. Raises `UploadError` when the
    login fails or a folder cannot be created; a message the server refuses
    is counted and the upload goes on. `progress` advances by one per message.
    """
    root = full_path(tree)
    sources = with_whole_folders(account_sources(root, account))
    chosen = sources[0].account if sources else (account or "")
    if isinstance(folders, str):
        folders = (folders,)
    _check_folders(folders, sources)
    report = UploadReport(account=chosen, dry_run=dry_run)
    target = f"{settings.user}@{settings.host}"
    with ImapSession(settings) as session, UploadState(root, dry_run) as state:
        folder_names = _FolderNames(session, settings)
        for source in sources:
            folder = source.folder_path
            if not _is_selected(folder, folders):
                continue
            server_folder = folder_names.server_name(folder)
            report.folders["/".join(folder)] = server_folder
            if not dry_run:
                folder_names.create(server_folder)
            if source.error is not None:
                report.failed += 1
                report.failures.append(("/".join(folder), source.error))
                continue
            _upload_source(session, state, source, server_folder, target, report)
            if progress is not None:
                progress.advance()
    return report


def _check_folders(wanted: Sequence[str], sources: Sequence[Mailbox]) -> None:
    """Raise `UploadError` for a folder that selects nothing, such as a typo."""
    names: set[str] = set()
    for source in sources:
        names.add("/".join(source.folder_path))
    for name in wanted:
        is_known = False
        for known in names:
            if _is_selected(tuple(known.split("/")), [name]):
                is_known = True
                break
        if not is_known:
            raise UploadError(
                f"no folder {name!r} in this account; it has: "
                + ", ".join(sorted(names, key=str.lower))
            )


def _is_selected(folder: tuple[str, ...], wanted: Sequence[str]) -> bool:
    if not wanted:
        return True
    path = "/".join(folder).lower()
    for name in wanted:
        prefix = name.strip("/").lower()
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def _upload_source(
    session: ImapSession,
    state: UploadState,
    source: Mailbox,
    server_folder: str,
    target: str,
    report: UploadReport,
) -> None:
    reader = SourceReader()
    for item in reader.iter_items(source):
        if item.error is not None:
            report.failed += 1
            report.failures.append((source.folder, item.error))
            continue
        data = unquote_from_lines(item.data) if item.is_quoted else item.data
        digest = hashlib.blake2b(data, digest_size=16).digest()
        if state.has(target, server_folder, digest):
            report.already += 1
            continue
        if report.dry_run:
            report.uploaded += 1
            report.bytes_uploaded += len(data)
            continue
        flags, moment = _flags_and_date(data)
        try:
            session.append(server_folder, flags, moment, data)
        except UploadError as exc:
            report.failed += 1
            report.failures.append((source.folder, str(exc)))
            continue
        state.add(target, server_folder, digest)
        report.uploaded += 1
        report.bytes_uploaded += len(data)


def _flags_and_date(data: bytes) -> tuple[str, float | None]:
    headers = parse_headers(data)
    flags = "" if is_unread(headers) else "\\Seen"
    value = headers.get("Date")
    if not value:
        return flags, None
    try:
        return flags, parsedate_to_datetime(str(value)).timestamp()
    except (TypeError, ValueError, IndexError, OverflowError):
        return flags, None


class _FolderNames:
    """The folders of the server and the server name of each tree folder."""

    def __init__(self, session: ImapSession, settings: ImapSettings) -> None:
        self.session = session
        self.prefix = settings.folder_prefix.strip()
        self.to_folder = _parts_of(settings.to_folder)
        self.delimiter = "/"
        self.existing: dict[str, str] = {}
        self.special: dict[str, str] = {}
        for flags, delimiter, name in session.list_folders():
            if delimiter:
                self.delimiter = delimiter
            self.existing[name.lower()] = name
            for flag in flags:
                self.special.setdefault(flag.lower(), name)

    def server_name(self, folder: tuple[str, ...]) -> str:
        """Return the server folder for an email folder, as the server spells it."""
        if self.to_folder:
            name = self._name_of(self.to_folder)
        else:
            name = self._name_of(folder, self.prefix)
        if name in self.existing.values():
            return name
        # A server may tell `Projects` from `projects`; do not make a second one.
        return self.existing.get(name.lower(), name)

    def _name_of(self, folder: tuple[str, ...], prefix: str = "") -> str:
        if not folder:
            return "INBOX"
        top = folder[0]
        rest = [_clean_name(name, self.delimiter) for name in folder[1:]]
        if top.lower() == "inbox":
            return self.delimiter.join(["INBOX", *rest])
        special = IMAP_SPECIAL_USE.get(top)
        if special is not None and special.lower() in self.special:
            return self.delimiter.join([self.special[special.lower()], *rest])
        parts = [_clean_name(top, self.delimiter), *rest]
        if prefix:
            parts.insert(0, _clean_name(prefix, self.delimiter))
        return self.delimiter.join(parts)

    def create(self, server_folder: str) -> None:
        """Create `server_folder` and its parents unless they exist."""
        parts = server_folder.split(self.delimiter)
        for end in range(1, len(parts) + 1):
            name = self.delimiter.join(parts[:end])
            if name.lower() in self.existing or name.upper() == "INBOX":
                continue
            self.session.create(name)
            self.existing[name.lower()] = name


def _parts_of(folder: str) -> tuple[str, ...]:
    """Return the names in a path such as `Projects/GitHub`."""
    parts: list[str] = []
    for part in folder.split("/"):
        if part.strip():
            parts.append(part.strip())
    return tuple(parts)


def _clean_name(name: str, delimiter: str) -> str:
    return name.replace(delimiter, "-")
