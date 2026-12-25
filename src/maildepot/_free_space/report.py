"""Which emails online are safe in the mail home, and which stay online."""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

__all__ = ["FreeSpaceReport", "HomeFile", "KeptEmail", "OnlineCopy"]


@dataclass(frozen=True)
class HomeFile:
    """A mail file with a copy of an email, as it was when the copy was read."""

    path: Path
    size: int
    mtime_ns: int

    @property
    def is_unchanged(self) -> bool:
        """Whether nobody wrote to the file since."""
        try:
            status = self.path.stat()
        except OSError:
            return False
        return (status.st_size, status.st_mtime_ns) == (self.size, self.mtime_ns)


@dataclass(frozen=True)
class OnlineCopy:
    """An email that is online and also in the mail home.

    `account` is the one in the mail home, `user` and `host` say where it is online.
    `size` is its size there, in bytes. `files` are the files here that hold it.
    """

    id: int
    account: str
    user: str
    host: str
    folder: tuple[str, ...]
    date: datetime.datetime | None
    sender: str
    subject: str
    size: int
    attachments: tuple[str, ...] = ()
    uid: int = 0
    online_folder: str = ""
    digest: bytes = b""
    message_id: str = ""
    files: tuple[HomeFile, ...] = ()


@dataclass(frozen=True)
class KeptEmail:
    """An email that stays online, and the reason."""

    email: OnlineCopy
    reason: str


@dataclass
class FreeSpaceReport:
    """What `MailHome.free_space` found; nothing is deleted yet.

    `emails` can be moved to the trash online, `kept` match too but stay there, and
    `not_downloaded` counts emails that the next `update` downloads first.
    `include_starred` tells whether starred emails can go too. `failures`
    has the accounts that could not be read. After `MailHome.move_to_trash`, `moved`
    lists the emails that are in the trash now.
    """

    emails: list[OnlineCopy] = field(default_factory=list)
    kept: list[KeptEmail] = field(default_factory=list)
    not_downloaded: int = 0
    include_starred: bool = False
    failures: dict[str, str] = field(default_factory=dict)
    moved: list[OnlineCopy] = field(default_factory=list)

    @property
    def size(self) -> int:
        """How many bytes the emails in `emails` take online."""
        total = 0
        for email in self.emails:
            total += email.size
        return total
