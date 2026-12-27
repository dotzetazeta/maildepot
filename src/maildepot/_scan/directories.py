"""Folders that are one mail file: maildir, and folders of message files."""

from __future__ import annotations

from collections.abc import Iterable

from maildepot._scan.kinds import is_maildir_name
from maildepot._scan.kinds import is_message_head
from maildepot._scan.kinds import message_kind
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind
from maildepot._scan.path_accounts import apple_account
from maildepot._scan.path_accounts import directory_parts
from maildepot._scan.path_accounts import guess_account
from maildepot._scan.path_accounts import maildir_account

__all__ = [
    "APPLE_ATTACHMENTS_NAME",
    "APPLE_PART_EXTENSION",
    "MAILDIR_SUBDIRECTORIES",
    "DirectoryGroups",
    "apple_directory_of",
]

# A maildir folder keeps its messages in these subdirectories (and tmp/).
MAILDIR_SUBDIRECTORIES = ("cur", "new")
# Apple Mail keeps `Attachments` beside `Messages`, with a directory per email.
APPLE_ATTACHMENTS_NAME = "Attachments"
APPLE_PART_EXTENSION = ".emlxpart"


class DirectoryGroups:
    """Collect the message files of EML directories and maildir folders.

    Each group is keyed by its container (`None` on disk, else the archive)
    and its directory: a path on disk, or a member prefix ending with `/` (or
    `""`) in an archive.
    """

    def __init__(self) -> None:
        self._sizes: dict[tuple[MailboxKind, str | None, str], int] = {}

    def add(
        self, container: str | None, name: str, size: int, head: bytes | None = None
    ) -> bool:
        """Count `name` if it is a file with one email; return whether it is.

        Maildir file names differ between programs. A file in `cur` or `new`
        with a name that says nothing counts when its `head` is an email.
        """
        parent, _separator, file_name = name.rstrip("/").rpartition("/")
        grandparent, _separator, parent_name = parent.rpartition("/")
        in_maildir = parent_name in MAILDIR_SUBDIRECTORIES
        if head is not None:
            is_maildir_file = in_maildir and is_message_head(head)
        else:
            is_maildir_file = in_maildir and is_maildir_name(file_name)
        if is_maildir_file:
            directory = _directory_key(container, grandparent, has_parent="/" in parent)
            self._count(MailboxKind.MAILDIR, container, directory, size)
            return True
        kind = message_kind(file_name, head)
        if kind is not None and (head is not None or not in_maildir):
            directory = _directory_key(container, parent, has_parent="/" in name)
            self._count(kind, container, directory, size)
            return True
        return False

    def sources(self) -> list[Mailbox]:
        """Return one source per EML directory and per maildir folder."""
        maildirs: set[tuple[str | None, str]] = set()
        for kind, container, directory in self._sizes:
            if kind is MailboxKind.MAILDIR:
                maildirs.add((container, directory))
        found: list[Mailbox] = []
        for (kind, container, directory), size in self._sizes.items():
            parts = directory_parts(container, directory)
            if kind is MailboxKind.MAILDIR:
                account, folder = maildir_account(container, directory, maildirs)
            elif kind is MailboxKind.EMLX:
                account, folder = apple_account(parts)
            else:
                account, folder = guess_account(parts, MailboxKind.MBOX)
            if container is None:
                path, member = directory, None
            else:
                path, member = container, directory
            found.append(
                Mailbox(
                    kind=kind,
                    path=path,
                    member=member,
                    size=size,
                    account=account,
                    folder_path=folder,
                )
            )
        return found

    def _count(
        self, kind: MailboxKind, container: str | None, directory: str, size: int
    ) -> None:
        key = (kind, container, directory)
        self._sizes[key] = self._sizes.get(key, 0) + size


def apple_directory_of(name: str, directories: Iterable[str]) -> str | None:
    """Return the directory of Apple Mail whose emails a file is a part of.

    `directories` are member prefixes in an archive, which end with `/`.
    """
    for directory in directories:
        if name.lower().endswith(APPLE_PART_EXTENSION) and name.startswith(directory):
            return directory
        parent, _separator, _name = directory.rstrip("/").rpartition("/")
        prefix = f"{parent}/" if parent else ""
        if directory and name.startswith(f"{prefix}{APPLE_ATTACHMENTS_NAME}/"):
            return directory
    return None


def _directory_key(container: str | None, directory: str, *, has_parent: bool) -> str:
    """Return a directory as a group key: a path on disk, a prefix in an archive."""
    if container is None:
        return directory
    if not has_parent or not directory:
        return ""
    return f"{directory}/"
