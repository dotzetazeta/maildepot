"""Download the new emails of one online account, and merge them."""

from __future__ import annotations

from collections.abc import Iterator
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from crawler.tools import ProgressMeter

from maildepot._exceptions import MaildepotError
from maildepot._merge.options import MergeOptions
from maildepot._merge.places import home_state
from maildepot._server.providers import daily_limit
from maildepot._server.reading import OnlineEmail
from maildepot._server.reading import OnlineFolder
from maildepot._server.reading import ServerReader
from maildepot._update.logins import Passwords
from maildepot._update.logins import connect
from maildepot._update.online_state import HELD
from maildepot._update.online_state import UNREADABLE
from maildepot._update.online_state import KnownFolder
from maildepot._update.online_state import Login
from maildepot._update.online_state import OnlineState
from maildepot._update.report import SourceUpdate
from maildepot._update.staging import Staging

__all__ = ["OnlineOptions", "update_login"]

_DESCRIBED_AT_ONCE = 500
_MOST_IN_BATCH = 50
_BATCH_BYTES = 16 * 1024 * 1024
# Downloads are merged when they reach this size, so that they need little room.
_MERGE_AT = 256 * 1024 * 1024


@dataclass(frozen=True)
class OnlineOptions:
    """How to download. `max_per_day` is in bytes; `None` is the provider's limit."""

    merge: MergeOptions
    passwords: Passwords
    max_per_day: int | None = None
    dry_run: bool = False
    show_progress: bool = False


def update_login(
    home: Path, login: Login, state: OnlineState, options: OnlineOptions
) -> SourceUpdate:
    """Add the new emails of an online account to the mail home.

    An error ends this account only, and is in the result. What was downloaded before
    it is merged.
    """
    result = SourceUpdate(login.user, is_online=True)
    try:
        with connect(login, options.passwords) as session:
            download = _Download(home, login, state, options, ServerReader(session))
            if options.dry_run:
                result.added = download.count()
            else:
                download.run(result)
    except (MaildepotError, OSError) as exc:
        result.error = str(exc)
    return result


class _Download:
    def __init__(
        self,
        home: Path,
        login: Login,
        state: OnlineState,
        options: OnlineOptions,
        reader: ServerReader,
    ) -> None:
        self.login = login
        self.state = state
        self.reader = reader
        self.staging = Staging(home, login, state, options.merge)
        self.show_progress = options.show_progress
        limit = options.max_per_day or daily_limit(login.host)
        self._allowed = None if limit is None else limit - state.traffic(login)
        self._lost = self._find_lost(home)

    def _find_lost(self, home: Path) -> dict[int, list[int]]:
        """Return the emails that were in the mail home and are not now, by folder.

        They went with a mail file that was deleted or cut, which was then accepted with
        `accept_changes`.
        """
        held: list[tuple[int, int, bytes]] = []
        for folder in self.state.folders(self.login):
            # Not the damaged ones: a mail file changes a few bytes of an email, and
            # those have no other mark to be recognized by.
            for email in self.state.emails(folder, HELD):
                if email.digest is not None:
                    held.append((folder.id, email.uid, email.digest))
        with home_state(home) as state:
            missing = state.missing_digests(digest for _, _, digest in held)
        lost: dict[int, list[int]] = {}
        for folder_id, uid, digest in held:
            if digest in missing:
                lost.setdefault(folder_id, []).append(uid)
        return lost

    def count(self) -> int:
        """Return how many emails are new, without downloading one."""
        total = 0
        for online in self.reader.folders():
            validity = self.reader.open(online)
            last_uid = 0
            for known in self.state.folders(self.login):
                if known.name == online.name and known.validity == validity:
                    last_uid = known.last_uid
                    total += len(self.reader.describe(self._lost.get(known.id, [])))
            total += len(self.reader.uids(last_uid + 1))
        return total

    def run(self, result: SourceUpdate) -> None:
        """Download and merge; `result` is filled in also when an error ends it."""
        try:
            for online in self.reader.folders():
                folder = self.state.folder(
                    self.login, online.name, self.reader.open(online)
                )
                self.staging.expect(online, folder)
                self._download(online, folder, result)
        finally:
            self.staging.merge()
            result.added = self.staging.added
            for folder in self.state.folders(self.login):
                result.unreadable += len(self.state.emails(folder, UNREADABLE))

    def _download(
        self, online: OnlineFolder, folder: KnownFolder, result: SourceUpdate
    ) -> None:
        uids = self._wanted(folder)
        with ProgressMeter(
            f"{self.login.user}: {online.name}",
            total=len(uids),
            unit="emails",
            enabled=self.show_progress and bool(uids),
        ) as meter:
            done = 0
            for start in range(0, len(uids), _DESCRIBED_AT_ONCE):
                chunk = uids[start : start + _DESCRIBED_AT_ONCE]
                for batch in _batches(self.reader.describe(chunk)):
                    if not self._may_download(batch):
                        result.waiting += len(uids) - done
                        return
                    self._fetch(folder, batch)
                    done += len(batch)
                    meter.advance(len(batch))

    def _wanted(self, folder: KnownFolder) -> list[int]:
        """Return the new emails, and older ones that the mail home does not have.

        Those are the ones that the server could not send before, and lost ones.
        """
        absent = [email.uid for email in self.state.emails(folder, UNREADABLE)]
        absent.extend(self._lost.get(folder.id, []))
        again = {email.uid for email in self.reader.describe(sorted(absent))}
        gone = [uid for uid in absent if uid not in again]
        if gone:
            self.state.forget_emails(folder, gone)
            self.state.commit()
        return sorted(again | set(self.reader.uids(folder.last_uid + 1)))

    def _may_download(self, batch: Sequence[OnlineEmail]) -> bool:
        if self._allowed is None:
            return True
        size = sum(email.size for email in batch)
        if size > self._allowed:
            return False
        self._allowed -= size
        return True

    def _fetch(self, folder: KnownFolder, batch: Sequence[OnlineEmail]) -> None:
        bodies = self.reader.bodies([email.uid for email in batch])
        received = 0
        pairs: list[tuple[OnlineEmail, bytes]] = []
        for email in batch:
            data = bodies.get(email.uid, b"")
            received += len(data)
            pairs.append((email, data))
        self.state.add_traffic(self.login, received)
        self.staging.add(folder, pairs)
        if self.staging.size >= _MERGE_AT:
            self.staging.merge()


def _batches(emails: Sequence[OnlineEmail]) -> Iterator[list[OnlineEmail]]:
    """Yield groups of emails to ask for at once: a few large ones, or many small."""
    batch: list[OnlineEmail] = []
    size = 0
    for email in emails:
        if batch and (len(batch) == _MOST_IN_BATCH or size + email.size > _BATCH_BYTES):
            yield batch
            batch, size = [], 0
        batch.append(email)
        size += email.size
    if batch:
        yield batch
