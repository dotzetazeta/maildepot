"""The files that make up one mail file, to copy or move them together."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from maildepot._scan.directories import MAILDIR_SUBDIRECTORIES
from maildepot._scan.kinds import HEAD_BYTES
from maildepot._scan.kinds import message_kind
from maildepot._scan.mailbox import Mailbox
from maildepot._scan.mailbox import MailboxKind
from maildepot._scan.path_accounts import is_apple_export

__all__ = ["APPLE_ATTACHMENTS_NAME", "MailParts", "parts_of"]

# Apple Mail keeps `Attachments` beside `Messages`, with a directory per email.
APPLE_ATTACHMENTS_NAME = "Attachments"
_APPLE_PART_EXTENSION = ".emlxpart"


@dataclass(frozen=True)
class MailParts:
    """The files of one mail file.

    `base` is the directory they are kept in, and `name` what one file is called
    when it is taken out of it. `is_directory` tells that it is a directory of
    emails, whose files belong together.
    """

    base: Path
    files: tuple[Path, ...]
    kind: str
    name: str
    is_directory: bool = False


def parts_of(source: Mailbox) -> MailParts:
    """Return the files of a mail file on disk."""
    path = Path(source.path)
    kind = source.kind.value
    if not source.is_directory:
        name = path.name
        if is_apple_export(path.parts):
            # Every one of these is called `mbox`.
            name = path.parent.name
        return MailParts(path.parent, (path,), kind, name)
    files = tuple(sorted(_message_files(path, source.kind)))
    return MailParts(path, files, kind, path.name, is_directory=True)


def _message_files(directory: Path, kind: MailboxKind) -> Iterator[Path]:
    if kind is MailboxKind.MAILDIR:
        for name in MAILDIR_SUBDIRECTORIES:
            if (directory / name).is_dir():
                yield from _files_in(directory / name)
        return
    for path in _files_in(directory):
        if kind is MailboxKind.EMLX and path.name.lower().endswith(
            _APPLE_PART_EXTENSION
        ):
            yield path
        elif message_kind(path.name, _head(path, kind)) is kind:
            yield path
            if kind is MailboxKind.EMLX:
                yield from _apple_attachments(path)


def _apple_attachments(message: Path) -> Iterator[Path]:
    """Yield what Apple Mail keeps apart from the email in `message`."""
    number = message.name.partition(".")[0]
    kept = message.parent.parent / APPLE_ATTACHMENTS_NAME / number
    if not kept.is_dir():
        return
    for path in kept.rglob("*"):
        if path.is_file():
            yield path


def _files_in(directory: Path) -> Iterator[Path]:
    for path in directory.iterdir():
        if path.is_file():
            yield path


def _head(path: Path, kind: MailboxKind) -> bytes | None:
    """Return the start of a `.msg` file; other names say enough."""
    if kind is not MailboxKind.MSG:
        return None
    try:
        with path.open("rb") as handle:
            return handle.read(HEAD_BYTES)
    except OSError:
        return None
