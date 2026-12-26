"""One mail file: its kind, its place, and the account it belongs to."""

from __future__ import annotations

import fnmatch
import json
import tarfile
import zipfile
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from crawler import CrawlerError

from maildepot._common.values import PathLike
from maildepot._common.values import full_path
from maildepot._common.values import full_pattern
from maildepot._exceptions import ConfigError
from maildepot._exceptions import MissingPackageError

__all__ = [
    "MEMBER_SEPARATOR",
    "MESSAGE_EXTENSIONS",
    "SOURCE_ERRORS",
    "AccountMap",
    "Mailbox",
    "MailboxKind",
]

# Errors of reading a source or an archive that skip it instead of stopping:
# damaged files and archives, and zip compression methods Python cannot unpack
# (older crawler versions raise NotImplementedError for those).
SOURCE_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    ValueError,
    EOFError,
    CrawlerError,
    MissingPackageError,
    zipfile.BadZipFile,
    tarfile.TarError,
    zlib.error,
    NotImplementedError,
    RuntimeError,
)
MEMBER_SEPARATOR = "!/"


class MailboxKind(str, Enum):
    """The format of a mail file: a file, or a directory of message files."""

    PST = "pst"
    OST = "ost"
    MBOX = "mbox"
    EML = "eml"
    EMLX = "emlx"
    MSG = "msg"
    MAILDIR = "maildir"
    # Something that could not be opened to see what it is.
    UNKNOWN = "unknown"

    def __str__(self) -> str:
        """Show the value, such as `pst`."""
        return self.value


# The kinds that are a directory of files with one email each.
MESSAGE_EXTENSIONS = {
    MailboxKind.EML: ".eml",
    MailboxKind.EMLX: ".emlx",
    MailboxKind.MSG: ".msg",
}


@dataclass(frozen=True)
class Mailbox:
    """One mail file, on disk or inside an archive.

    A PST, OST or mbox source is one file. An EML source is a directory of
    `.eml` files, one message each, an EMLX source one of Apple Mail's `.emlx`
    files, an MSG source one of Outlook `.msg` files, and a MAILDIR source is
    one maildir (its `cur` and `new` subdirectories). `path` is the file
    or directory, or the archive that holds it, as an absolute posix-style
    path. `member` is the member name inside the archive (for a directory, its
    name with a
    trailing `/`, or `""` for the top of the archive), or `None`. `size` is
    the size in bytes, of all message files for a directory. `account` is the
    account its messages belong to, and `folder_path` the names of its email folder
    from the top (empty for PST and OST files, whose folders are inside).
    `copy_of` is the `location` of an identical file found earlier, if any.
    `named` is true when the account was given by an account map or by the
    address of the mail, and is not guessed from the path. `error` says why
    the source cannot be read, if that is known already; its kind is `UNKNOWN`
    when it could not even be
    looked at, as for a damaged archive or a directory without permission.
    `warning` says what is wrong with a source that can still be read in part,
    such as an Outlook file that is cut off.
    """

    kind: MailboxKind
    path: str
    member: str | None
    size: int | None
    account: str
    folder_path: tuple[str, ...] = ()
    copy_of: str | None = None
    named: bool = False
    error: str | None = None
    warning: str | None = None

    def __str__(self) -> str:
        """Show the location."""
        return self.location

    @property
    def location(self) -> str:
        """The file, or `archive!/member` for a member of an archive."""
        if self.member is None:
            return self.path
        return f"{self.path}{MEMBER_SEPARATOR}{self.member}"

    @property
    def folder(self) -> str:
        """The email folder, such as `Inbox/2019`; empty for PST and OST files."""
        return "/".join(self.folder_path)

    @property
    def is_pst(self) -> bool:
        """Whether the source is a PST or OST file."""
        return self.kind in (MailboxKind.PST, MailboxKind.OST)

    @property
    def is_directory(self) -> bool:
        """Whether the source is a directory with a file per message."""
        return self.kind in MESSAGE_EXTENSIONS or self.kind is MailboxKind.MAILDIR


class AccountMap:
    """Account names chosen by pattern, overriding the names `find_sources` guesses.

    Each pattern is matched against the source `location`, case-insensitive,
    with `*`, `?` and `[...]` as in `fnmatch`. The first matching pattern wins.
    """

    def __init__(self, patterns: Mapping[str, str] | None = None) -> None:
        self.patterns: dict[str, str] = dict(patterns or {})
        # Each pattern as it was given, and with the full path it stands for.
        self._lowered: list[tuple[str, str]] = []
        for pattern, account in self.patterns.items():
            for text in dict.fromkeys([pattern, full_pattern(pattern)]):
                self._lowered.append((text.lower(), account))

    @classmethod
    def from_file(cls, path: PathLike) -> AccountMap:
        """Load a JSON object of pattern to account name from `path`."""
        try:
            with full_path(path).open(encoding="utf-8") as handle:
                loaded = json.load(handle)
        except FileNotFoundError:
            raise ConfigError(f"account map not found: {path}") from None
        except json.JSONDecodeError as error:
            raise ConfigError(f"{path}: not valid JSON: {error}") from None
        if not isinstance(loaded, dict):
            raise ConfigError(f"{path}: expected a JSON object of pattern to account")
        patterns: dict[str, str] = {}
        for pattern, account in loaded.items():
            if not isinstance(account, str) or not account.strip():
                raise ConfigError(f"{path}: account for {pattern!r} must be a name")
            patterns[str(pattern)] = account.strip()
        return cls(patterns)

    def account_for(self, location: str) -> str | None:
        """Return the account of the first pattern matching `location`, or `None`."""
        lowered = location.lower()
        for pattern, account in self._lowered:
            if fnmatch.fnmatchcase(lowered, pattern):
                return account
        return None
