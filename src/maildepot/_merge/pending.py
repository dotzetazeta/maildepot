"""What a merge wrote since its last checkpoint and has not recorded yet."""

from __future__ import annotations

from dataclasses import dataclass
from email.message import Message
from email.utils import parseaddr

from maildepot._merge.state import Fingerprint
from maildepot._messages.text import decode_header_value

__all__ = [
    "Pending",
    "Written",
]

_LARGEST_PER_CHECKPOINT = 50


@dataclass(frozen=True)
class Written:
    """A message written to the mail home, as the report counts it."""

    account: str
    folder: tuple[str, ...]
    year: str
    size: int
    subject: str


class Pending:
    """What happened since the last checkpoint, not yet in the state."""

    def __init__(self) -> None:
        self.fingerprints: list[Fingerprint] = []
        self.folders: dict[tuple[str, str, str], tuple[int, int]] = {}
        self.senders: dict[tuple[str, str], int] = {}
        self.largest: list[tuple[str, str, str, str, str, int]] = []
        self._scopes: dict[tuple[str, bytes], tuple[str, int]] = {}
        self._accounts: dict[tuple[str, bytes], tuple[str, int]] = {}
        self._lengths: dict[tuple[str, bytes], int] = {}

    def first(self, scope: str, digest: bytes) -> tuple[str, int] | None:
        """Return the first copy of `digest` in `scope` since the checkpoint."""
        return self._scopes.get((scope, digest))

    def text_length(self, scope: str, digest: bytes) -> int | None:
        """Return the length of the text of that copy."""
        return self._lengths.get((scope, digest))

    def first_in_account(self, account: str, digest: bytes) -> tuple[str, int] | None:
        """Return the first copy of `digest` in `account` since the checkpoint."""
        return self._accounts.get((account.lower(), digest))

    def add(self, row: Fingerprint) -> None:
        """Remember the fingerprint of a message about to be written."""
        scope, digest, account, location, number, text_length = row
        self._scopes[(scope, digest)] = (location, number)
        self._lengths[(scope, digest)] = text_length
        self._accounts.setdefault((account, digest), (location, number))
        self.fingerprints.append(row)

    def count(self, written: Written, headers: Message) -> None:
        """Count a written message for the report."""
        folder_name = "/".join(written.folder)
        key = (written.account, folder_name, written.year)
        messages, total = self.folders.get(key, (0, 0))
        self.folders[key] = (messages + 1, total + written.size)
        sender = _sender_address(headers)
        if sender:
            sender_key = (written.account, sender)
            self.senders[sender_key] = self.senders.get(sender_key, 0) + 1
        self.largest.append(
            (
                written.account,
                folder_name,
                written.subject,
                sender,
                written.year,
                written.size,
            )
        )
        if len(self.largest) > 2 * _LARGEST_PER_CHECKPOINT:
            self.largest.sort(key=_size_of, reverse=True)
            del self.largest[_LARGEST_PER_CHECKPOINT:]


def _size_of(entry: tuple[str, str, str, str, str, int]) -> int:
    return entry[5]


def _sender_address(headers: Message) -> str:
    value = headers.get("From")
    if not value:
        return ""
    _name, address = parseaddr(decode_header_value(value))
    return address.lower()
