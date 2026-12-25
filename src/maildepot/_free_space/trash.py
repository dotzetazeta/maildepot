"""Move emails to the trash of their online account, each checked once more."""

from __future__ import annotations

import csv
import datetime
from collections.abc import Sequence
from pathlib import Path

from crawler.tools import ProgressMeter

from maildepot._exceptions import MaildepotError
from maildepot._exceptions import ServerError
from maildepot._free_space.lists import csv_text
from maildepot._free_space.report import FreeSpaceReport
from maildepot._free_space.report import KeptEmail
from maildepot._free_space.report import OnlineCopy
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._server.reading import OnlineEmail
from maildepot._server.reading import OnlineFolder
from maildepot._server.reading import ServerReader
from maildepot._update.logins import Passwords
from maildepot._update.logins import connect
from maildepot._update.online_state import HELD
from maildepot._update.online_state import MOVING
from maildepot._update.online_state import TRASHED
from maildepot._update.online_state import KnownFolder
from maildepot._update.online_state import Login
from maildepot._update.online_state import OnlineState

__all__ = ["LOG_NAME", "move_to_trash"]

LOG_NAME = "moved-to-trash.csv"
_AT_ONCE = 100
_COLUMNS = [
    "moved",
    "account",
    "server",
    "user",
    "folder",
    "date",
    "from",
    "subject",
    "size",
    "message_id",
]
CHANGED_ONLINE = "it is not the same online any more"
CHANGED_HERE = "its mail file was changed since it was checked"
STILL_THERE = "the server did not move it"


def move_to_trash(
    home: Path,
    report: FreeSpaceReport,
    passwords: Passwords,
    *,
    show_progress: bool = False,
) -> None:
    """Move the `emails` of a plan to the trash online; `moved` lists what went.

    Just before, the server is asked again for each email, and the mail file here must
    not have changed. An email that fails this stays online and is added to `kept`.
    What was moved is written to `moved-to-trash.csv` in the mail home. An account that
    fails is in `failures`, and the others go on.
    """
    waiting: dict[str, list[OnlineCopy]] = {}
    for email in report.emails:
        waiting.setdefault(f"{email.user}\n{email.host}", []).append(email)
    meter = ProgressMeter(
        "Moving to the trash",
        total=len(report.emails),
        unit="emails",
        enabled=show_progress,
    )
    with OnlineState(home) as state, meter:
        for login in state.logins():
            emails = waiting.get(f"{login.user}\n{login.host}", [])
            if not emails:
                continue
            try:
                with connect(login, passwords) as session:
                    reader = ServerReader(session)
                    mover = _Mover(home, state, reader, report)
                    mover.move(login, emails, meter)
            except (MaildepotError, OSError) as exc:
                report.failures[login.user] = str(exc)


class _Mover:
    """Moves the emails of one account."""

    def __init__(
        self,
        home: Path,
        state: OnlineState,
        reader: ServerReader,
        report: FreeSpaceReport,
    ) -> None:
        self.log = home / STATE_DIR_NAME / LOG_NAME
        self.state = state
        self.reader = reader
        self.report = report

    def move(
        self, login: Login, emails: Sequence[OnlineCopy], meter: ProgressMeter
    ) -> None:
        folders = {folder.name: folder for folder in self.reader.folders()}
        by_folder: dict[str, list[OnlineCopy]] = {}
        for email in emails:
            by_folder.setdefault(email.online_folder, []).append(email)
        for known in self.state.folders(login):
            wanted = by_folder.get(known.name, [])
            online = folders.get(known.name)
            if not wanted or online is None:
                self._keep(wanted, CHANGED_ONLINE)
                continue
            self._open(online, known)
            for start in range(0, len(wanted), _AT_ONCE):
                batch = wanted[start : start + _AT_ONCE]
                self._move_batch(known, batch)
                meter.advance(len(batch))

    def _open(self, online: OnlineFolder, known: KnownFolder) -> None:
        if self.reader.open(online, readonly=False) != known.validity:
            raise ServerError(f"{online.name}: was made anew; run update first")

    def _move_batch(self, folder: KnownFolder, batch: Sequence[OnlineCopy]) -> None:
        ready = self._still_safe(batch)
        if not ready:
            return
        uids = [email.uid for email in ready]
        # Noted first: when the run stops now, the next one finds out what happened.
        self.state.set_status(folder, uids, MOVING)
        self.state.commit()
        error: ServerError | None = None
        try:
            self.reader.move_to_trash(uids)
        except ServerError as exc:
            error = exc
        remaining = {email.uid for email in self.reader.describe(uids)}
        moved = [email for email in ready if email.uid not in remaining]
        stayed = [email for email in ready if email.uid in remaining]
        self._write_log(moved)
        self.state.set_status(folder, [email.uid for email in moved], TRASHED)
        self.state.set_status(folder, [email.uid for email in stayed], HELD)
        self.state.commit()
        self.report.moved.extend(moved)
        self._keep(stayed, STILL_THERE)
        if error is not None:
            raise error

    def _still_safe(self, batch: Sequence[OnlineCopy]) -> list[OnlineCopy]:
        """Return the emails that are online as they were, and unchanged here."""
        online: dict[int, OnlineEmail] = {}
        uids = [email.uid for email in batch]
        for now in self.reader.describe(uids, with_message_id=True):
            online[now.uid] = now
        checked: dict[Path, bool] = {}
        safe: list[OnlineCopy] = []
        for email in batch:
            now_online = online.get(email.uid)
            if now_online is None or not self._is_same(email, now_online):
                self._keep([email], CHANGED_ONLINE)
                continue
            is_here = bool(email.files)
            for file in email.files:
                if file.path not in checked:
                    checked[file.path] = file.is_unchanged
                is_here = is_here and checked[file.path]
            if is_here:
                safe.append(email)
            else:
                self._keep([email], CHANGED_HERE)
        return safe

    def _is_same(self, email: OnlineCopy, online: OnlineEmail) -> bool:
        if online.is_draft or (online.is_starred and not self.report.include_starred):
            return False
        same_size = online.size == email.size
        return same_size and online.message_id == email.message_id

    def _keep(self, emails: Sequence[OnlineCopy], reason: str) -> None:
        for email in emails:
            self.report.kept.append(KeptEmail(email, reason))

    def _write_log(self, emails: Sequence[OnlineCopy]) -> None:
        if not emails:
            return
        is_new = not self.log.exists()
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        encoding = "utf-8-sig" if is_new else "utf-8"
        with self.log.open("a", encoding=encoding, newline="") as handle:
            writer = csv.writer(handle)
            if is_new:
                writer.writerow(_COLUMNS)
            for email in emails:
                writer.writerow(
                    [
                        now,
                        csv_text(email.account),
                        email.host,
                        csv_text(email.user),
                        csv_text("/".join(email.folder)),
                        email.date.isoformat(" ") if email.date else "",
                        csv_text(email.sender),
                        csv_text(email.subject),
                        email.size,
                        csv_text(email.message_id),
                    ]
                )
