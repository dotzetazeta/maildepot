"""Guess the account and the folder of a mail file from its path."""

from __future__ import annotations

import re
from collections.abc import Sequence

from maildepot._messages.folder_names import strip_subfolder_suffix
from maildepot._scan.kinds import MBOX_EXTENSIONS
from maildepot._scan.mailbox import MailboxKind

__all__ = [
    "apple_account",
    "directory_parts",
    "guess_account",
    "is_apple_export",
    "maildir_account",
    "mbox_folder",
]

_PST_EXTENSIONS = (".pst", ".ost")
_APPLE_FOLDER_EXTENSION = ".mbox"
_THUNDERBIRD_MAIL_DIRS = frozenset({"mail", "imapmail"})
_SUBFOLDER_SUFFIX = ".sbd"
_MAILDIR_ROOT_NAMES = frozenset({"maildir", ".maildir", "mail"})
# A date stamp in a data file name, such as "09.03.2005", "2005-03-09",
# "20050309" or "2005", with an optional time, in brackets or not.
_DATE = (
    r"(?:\d{1,2}[._/-]\d{1,2}[._/-](?:\d{4}|\d{2})"
    r"|(?:19|20)\d{2}(?:[._/-]?\d{2}[._/-]?\d{2})?)"
    r"(?:[ T_-]+\d{1,2}[.:-]\d{2}(?:[.:-]\d{2})?)?"
)
_TRAILING_DATE = re.compile(rf"[\s._-]*[(\[]?{_DATE}[)\]]?$")
_LEADING_DATE = re.compile(rf"^[(\[]?{_DATE}[)\]]?[\s._-]*")

# What `scan --copy-to` with `--name-by-account` calls the email folder of someone:
# `emma@example.com-Inbox-1.mbox`.
_OWNED_NAME = re.compile(
    r"(?P<owner>[^@\s]+@[^@\s]+?\.[a-z]{2,})-(?P<folder>.+)-\d{1,3}\.mbox$",
    re.IGNORECASE,
)


def guess_account(
    parts: Sequence[str], kind: MailboxKind
) -> tuple[str, tuple[str, ...]]:
    """Return the account and folder of a mail file from its path parts."""
    name = parts[-1]
    if kind is not MailboxKind.MBOX:
        return _data_file_account(_strip_extension(name, _PST_EXTENSIONS)), ()
    owned = _OWNED_NAME.match(name)
    if owned is not None:
        return owned["owner"], (owned["folder"],)
    if is_apple_export(parts):
        parts = parts[:-1]
        name = parts[-1]
    for index, part in enumerate(parts[:-2]):
        if part.lower() in _THUNDERBIRD_MAIL_DIRS:
            account = parts[index + 1]
            folder: list[str] = []
            for directory in parts[index + 2 : -1]:
                folder.append(strip_subfolder_suffix(directory))
            folder.append(_strip_extension(name, MBOX_EXTENSIONS))
            return account, tuple(folder)
    # Subfolders in Thunderbird's "<folder>.sbd" directories, outside a profile.
    start = len(parts) - 1
    while start >= 1 and parts[start - 1].lower().endswith(_SUBFOLDER_SUFFIX):
        start -= 1
    folder = []
    for directory in parts[start:-1]:
        folder.append(strip_subfolder_suffix(directory))
    folder.append(_strip_extension(name, MBOX_EXTENSIONS))
    parent = "mail"
    if start >= 1:
        parent = _strip_archive_extension(parts[start - 1])
    return parent, tuple(folder)


def mbox_folder(name: str) -> str:
    """Return the email folder that the name of an mbox file says."""
    owned = _OWNED_NAME.match(name)
    if owned is not None:
        return owned["folder"]
    return _strip_extension(name, MBOX_EXTENSIONS)


def is_apple_export(parts: Sequence[str]) -> bool:
    """Return whether Apple Mail exported this file: `<folder>.mbox/mbox`."""
    if len(parts) < 2 or parts[-1].lower() != "mbox":
        return False
    return parts[-2].lower().endswith(_APPLE_FOLDER_EXTENSION)


def apple_account(parts: list[str]) -> tuple[str, tuple[str, ...]]:
    """Return the account and folder of a directory of Apple Mail.

    The files are in `<account>/Archive.mbox/2019.mbox/<id>/Data/3/Messages`.
    """
    folder: list[str] = []
    account = "mail"
    for index, part in enumerate(parts):
        name = _strip_extension(part, (_APPLE_FOLDER_EXTENSION,))
        if name == part:
            continue
        if not folder and index > 0:
            account = parts[index - 1]
        folder.append(name)
    if not folder:
        return guess_account(parts, MailboxKind.MBOX)
    return account, tuple(folder)


def _data_file_account(stem: str) -> str:
    """Return the account of an Outlook data file named `stem`.

    Backups of one mail file are often named by their date, such as
    `Outlook 09.03.2005` and `Outlook 17.12.2004`, so a date stamp at the end
    or the start of the name is left out and they share the account `Outlook`.
    A name that is only a date is kept as it is.
    """
    account = _TRAILING_DATE.sub("", stem)
    account = _LEADING_DATE.sub("", account).strip(" ._-")
    if not account:
        return stem
    return account


def _strip_extension(name: str, extensions: Sequence[str]) -> str:
    lowered = name.lower()
    for extension in extensions:
        if lowered.endswith(extension) and len(name) > len(extension):
            return name[: -len(extension)]
    return name


def _strip_archive_extension(name: str) -> str:
    return _strip_extension(name, (".tar.gz", ".tgz", ".zip", ".gz", ".7z"))


def directory_parts(container: str | None, directory: str) -> list[str]:
    if container is None:
        return directory.split("/")
    parts = container.split("/")
    # The archive name stands in for the directory that was packed.
    parts[-1] = _strip_archive_extension(parts[-1])
    inner = directory.strip("/")
    if inner:
        parts.extend(inner.split("/"))
    return parts


def maildir_account(
    container: str | None,
    directory: str,
    maildirs: set[tuple[str | None, str]],
) -> tuple[str, tuple[str, ...]]:
    """Return the account and folder of a maildir folder.

    The outermost maildir is the inbox of its account. A maildir inside it is
    a subfolder: Maildir++ names such as `.Archive.2019` become `Archive/2019`.
    """
    root = directory
    for candidate_container, candidate in maildirs:
        if candidate_container != container or candidate == directory:
            continue
        if _is_inside(directory, candidate) and len(candidate) < len(root):
            root = candidate
    root_parts = directory_parts(container, root)
    account = root_parts[-1] if root_parts else "mail"
    if account.lower() in _MAILDIR_ROOT_NAMES and len(root_parts) >= 2:
        account = root_parts[-2]
    if root == directory:
        return account, ("Inbox",)
    relative = directory[len(root) :].strip("/")
    return account, _maildir_folder(relative)


def _maildir_folder(relative: str) -> tuple[str, ...]:
    folder: list[str] = []
    for part in relative.split("/"):
        names = part[1:].split(".") if part.startswith(".") else [part]
        for name in names:
            if name:
                folder.append(name)
    return tuple(folder)


def _is_inside(directory: str, ancestor: str) -> bool:
    if ancestor == "":
        return directory != ""
    prefix = ancestor if ancestor.endswith("/") else f"{ancestor}/"
    return directory.startswith(prefix)
