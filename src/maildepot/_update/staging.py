"""Downloaded emails wait in an mbox file inside the mail home until they are merged.

The order of the steps keeps every email safe when the run stops anywhere. The file is
written and flushed first, then the state notes the emails as staged. They are merged,
then noted as held, and only then the file is deleted. A run that stopped in between
leaves the file, and the next one goes on with it.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from crawler.names import safe_filename

from maildepot._exceptions import MaildepotError
from maildepot._merge.changes import year_name
from maildepot._merge.options import MergeOptions
from maildepot._merge.places import home_state
from maildepot._merge.run import merge_mailboxes
from maildepot._merge.state import DOWNLOAD_DIR
from maildepot._messages.duplicates import summarize
from maildepot._messages.folder_names import FOLDER_ARCHIVES
from maildepot._messages.folder_names import collapse_folder
from maildepot._messages.folder_names import is_gmail_view
from maildepot._messages.headers import message_folder
from maildepot._messages.headers import parse_headers
from maildepot._messages.mbox import format_from_line
from maildepot._messages.mbox import quote_from_lines
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind
from maildepot._server.reading import OnlineEmail
from maildepot._server.reading import OnlineFolder
from maildepot._server.reading import message_id_of
from maildepot._update.labels import with_status_headers
from maildepot._update.online_state import DAMAGED
from maildepot._update.online_state import HELD
from maildepot._update.online_state import STAGED
from maildepot._update.online_state import UNREADABLE
from maildepot._update.online_state import KnownEmail
from maildepot._update.online_state import KnownFolder
from maildepot._update.online_state import Login
from maildepot._update.online_state import OnlineState

__all__ = ["Staging"]

# Emails with their bytes, which are empty when the server sent none.
Downloaded = Sequence[tuple[OnlineEmail, bytes]]


@dataclass
class _Waiting:
    """A folder with downloads that are not merged yet."""

    folder: KnownFolder
    parts: tuple[str, ...]
    path: Path


class Staging:
    """The downloads of one online account."""

    def __init__(
        self, home: Path, login: Login, state: OnlineState, options: MergeOptions
    ) -> None:
        self.home = home
        self.login = login
        self.state = state
        self.options = options
        self.added = 0
        self._waiting: dict[int, _Waiting] = {}

    @property
    def size(self) -> int:
        """How many bytes wait to be merged."""
        total = 0
        for waiting in self._waiting.values():
            total += waiting.folder.staged_bytes
        return total

    def expect(self, online: OnlineFolder, folder: KnownFolder) -> None:
        """Get ready for a folder, and cut off what a stopped run left half written."""
        name = safe_filename(f"{'.'.join(online.parts)}-{folder.id}.mbox")
        directory = self.home / DOWNLOAD_DIR / safe_filename(self.login.user)
        path = directory / name
        if path.is_file() and path.stat().st_size > folder.staged_bytes:
            with path.open("r+b") as handle:
                handle.truncate(folder.staged_bytes)
        if folder.staged_bytes and not path.is_file():
            raise MaildepotError(f"{path.as_posix()} is gone; it held downloaded mail")
        self._waiting[folder.id] = _Waiting(folder, online.parts, path)

    def add(self, folder: KnownFolder, emails: Downloaded) -> None:
        """Write downloaded emails, and note them as staged."""
        waiting = self._waiting[folder.id]
        known: list[KnownEmail] = []
        waiting.path.parent.mkdir(parents=True, exist_ok=True)
        with waiting.path.open("ab") as handle:
            for online, data in emails:
                if not data:
                    known.append(KnownEmail(online.uid, UNREADABLE, size=online.size))
                    continue
                record, email = self._prepare(waiting.parts, online, data)
                handle.write(record)
                folder.staged_bytes += len(record)
                known.append(email)
            handle.flush()
            os.fsync(handle.fileno())
        self.state.add_emails(folder, known)
        for email in known:
            folder.last_uid = max(folder.last_uid, email.uid)
        self.state.save_folder(folder)
        self.state.commit()

    def _prepare(
        self, parts: tuple[str, ...], online: OnlineEmail, data: bytes
    ) -> tuple[bytes, KnownEmail]:
        """Return the mbox record of an email, and what to remember of it."""
        complete = with_status_headers(online, data)
        summary = summarize(
            complete, quoted=False, fallback_charset=self.options.fallback_charset
        )
        headers = parse_headers(complete)
        folder = message_folder(
            parts,
            None,
            headers,
            keep_folder_names=self.options.keep_folder_names,
            gmail_labels=self.options.gmail_labels,
        )
        has_labels = online.labels is not None and self.options.gmail_labels
        renames = not self.options.keep_folder_names
        if renames and not has_labels and is_gmail_view(parts):
            folder = (FOLDER_ARCHIVES,)
        folder = collapse_folder(folder, self.options.collapse)
        if self.options.split_by_year:
            folder = (*folder, year_name(summary.timestamp))
        known = KnownEmail(
            uid=online.uid,
            status=STAGED if summary.problem is None else DAMAGED,
            digest=summary.fingerprint,
            text_length=summary.text_length,
            size=online.size,
            message_id=message_id_of(data),
            folder=folder,
        )
        line = format_from_line(summary.timestamp or online.received)
        record = line + b"\n" + quote_from_lines(complete)
        if not record.endswith(b"\n"):
            record += b"\n"
        return record + b"\n", known

    def merge(self) -> None:
        """Merge what waits into the mail home, and note what it holds now."""
        ready: list[_Waiting] = []
        for waiting in self._waiting.values():
            if waiting.folder.staged_bytes:
                ready.append(waiting)
        if not ready:
            return
        sources: list[Mailbox] = []
        for waiting in ready:
            sources.append(self._mailbox(waiting))
        report = merge_mailboxes(sources, self.home, self.options)
        for path, reason in report.failures.items():
            raise MaildepotError(f"{path}: {reason}")
        self.added += report.added
        for waiting in ready:
            self._settle(waiting)

    def _mailbox(self, waiting: _Waiting) -> Mailbox:
        return Mailbox(
            kind=MailboxKind.MBOX,
            path=waiting.path.as_posix(),
            member=None,
            size=waiting.path.stat().st_size,
            account=self.login.account,
            folder_path=waiting.parts,
            named=True,
        )

    def _settle(self, waiting: _Waiting) -> None:
        """Note which emails the mail home has, then delete the download."""
        folder = waiting.folder
        held: list[int] = []
        lost: list[int] = []
        with home_state(self.home) as state:
            for email in self.state.emails(folder, STAGED):
                is_held = email.digest is not None and state.has_digest(email.digest)
                (held if is_held else lost).append(email.uid)
            self.state.set_status(folder, held, HELD)
            self.state.set_status(folder, lost, UNREADABLE)
            folder.staged_bytes = 0
            self.state.save_folder(folder)
            self.state.commit()
            # The download is no source to look at again: the server is.
            state.forget_source(waiting.path.as_posix())
            state.commit()
        waiting.path.unlink()
