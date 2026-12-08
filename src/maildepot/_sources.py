"""Find PST, OST and mbox files in a directory tree and inside archives.

Mailbox files are recognized by their content, not by their extension:
Thunderbird keeps its mbox files without one (`Inbox`, next to `Inbox.msf`).
Members of zip and tar.gz archives are read as streams within crawler's
extraction limits; nothing is unpacked to disk while searching.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import os
import re
import tarfile
import zipfile
import zlib
from collections.abc import Iterable
from collections.abc import Iterator
from collections.abc import Mapping
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import replace
from enum import Enum
from pathlib import Path

from crawler import DEFAULT_EXTRACTION_LIMITS
from crawler import HEAD_HASH_BYTES
from crawler import CrawlerError
from crawler import ExtractionLimits
from crawler import ProgressMeter
from crawler import is_archive_name
from crawler import iter_archive_members
from crawler import iter_paths
from crawler import normalize_path

from maildepot._exceptions import ConfigError
from maildepot._folders import strip_subfolder_suffix
from maildepot._progress import ByteCounter

__all__ = [
    "SOURCE_ERRORS",
    "AccountMap",
    "MailboxKind",
    "MailboxSource",
    "detect_kind",
    "find_sources",
    "is_eml_name",
    "is_maildir_name",
    "mark_copies",
]

logger = logging.getLogger(__name__)

PathLike = str | os.PathLike[str]

# Errors of reading a source or an archive that skip it instead of stopping:
# damaged files and archives, and zip compression methods Python cannot unpack
# (older crawler versions raise NotImplementedError for those).
SOURCE_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    ValueError,
    EOFError,
    CrawlerError,
    zipfile.BadZipFile,
    tarfile.TarError,
    zlib.error,
    NotImplementedError,
    RuntimeError,
)
_LINK_REASON = "link or special file"

# The first bytes of a file that `detect_kind` looks at.
HEAD_BYTES = 4096

_PST_MAGIC = b"!BDN"
_PST_CONTENT_TYPE = b"SM"
_OST_CONTENT_TYPE = b"SO"
_MBOX_HEADER = re.compile(rb"^[!-9;-~]+:", re.MULTILINE)
# Thunderbird and other mail programs keep index and settings files next to
# their mbox files; they are never mailboxes.
_SKIPPED_EXTENSIONS = frozenset(
    {".msf", ".dat", ".json", ".sqlite", ".html", ".htm", ".js", ".txt", ".xml"}
)
_PST_EXTENSIONS = (".pst", ".ost")
_MBOX_EXTENSIONS = (".mbox", ".mbx")
_THUNDERBIRD_MAIL_DIRS = frozenset({"mail", "imapmail"})
_SUBFOLDER_SUFFIX = ".sbd"
_MEMBER_SEPARATOR = "!/"
# A maildir folder keeps its messages in these subdirectories (and tmp/).
MAILDIR_SUBDIRECTORIES = ("cur", "new")
# Maildir file names start with the Unix time of delivery.
_MAILDIR_NAME = re.compile(r"^\d{9,}\.")
_MAILDIR_ROOT_NAMES = frozenset({"maildir", ".maildir", "mail"})
_EML_EXTENSION = ".eml"
_HASH_CHUNK_BYTES = 1024 * 1024
# A date stamp in a data file name, such as "09.03.2005", "2005-03-09",
# "20050309" or "2005", with an optional time, in brackets or not.
_DATE = (
    r"(?:\d{1,2}[._/-]\d{1,2}[._/-](?:\d{4}|\d{2})"
    r"|(?:19|20)\d{2}(?:[._/-]?\d{2}[._/-]?\d{2})?)"
    r"(?:[ T_-]+\d{1,2}[.:-]\d{2}(?:[.:-]\d{2})?)?"
)
_TRAILING_DATE = re.compile(rf"[\s._-]*[(\[]?{_DATE}[)\]]?$")
_LEADING_DATE = re.compile(rf"^[(\[]?{_DATE}[)\]]?[\s._-]*")


class MailboxKind(str, Enum):
    """The format of a mailbox: a file, or a directory of message files."""

    PST = "pst"
    OST = "ost"
    MBOX = "mbox"
    EML = "eml"
    MAILDIR = "maildir"


@dataclass(frozen=True)
class MailboxSource:
    """One mailbox, on disk or inside an archive.

    A PST, OST or mbox source is one file. An EML source is a directory of
    `.eml` files, one message each, and a MAILDIR source is one maildir folder
    (its `cur` and `new` subdirectories). `path` is the file or directory, or
    the archive that holds it, as an absolute posix-style path. `member` is
    the member name inside the archive (for a directory, its name with a
    trailing `/`, or `""` for the top of the archive), or `None`. `size` is
    the size in bytes, of all message files for a directory. `account` is the
    account its messages belong to, and `folder` the folder path (empty for
    PST and OST files, whose folders are inside). `copy_of` is the `location`
    of an identical file found earlier, if any. `named` is true when the
    account was given by an account map or by the address of the mail, and
    is not guessed from the path.
    """

    kind: MailboxKind
    path: str
    member: str | None
    size: int | None
    account: str
    folder: tuple[str, ...] = ()
    copy_of: str | None = None
    named: bool = False

    @property
    def location(self) -> str:
        """The file, or `archive!/member` for a member of an archive."""
        if self.member is None:
            return self.path
        return f"{self.path}{_MEMBER_SEPARATOR}{self.member}"

    @property
    def is_pst(self) -> bool:
        """Whether the source is a PST or OST file."""
        return self.kind in (MailboxKind.PST, MailboxKind.OST)

    @property
    def is_directory(self) -> bool:
        """Whether the source is a directory of message files (EML or MAILDIR)."""
        return self.kind in (MailboxKind.EML, MailboxKind.MAILDIR)


class AccountMap:
    """Account names chosen by pattern, overriding the names `find_sources` guesses.

    Each pattern is matched against the source `location`, case-insensitive,
    with `*`, `?` and `[...]` as in `fnmatch`. The first matching pattern wins.
    """

    def __init__(self, patterns: Mapping[str, str] | None = None) -> None:
        self.patterns: dict[str, str] = dict(patterns or {})

    @classmethod
    def from_file(cls, path: PathLike) -> AccountMap:
        """Load a JSON object of pattern to account name from `path`."""
        try:
            with Path(path).open(encoding="utf-8") as handle:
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
        for pattern, account in self.patterns.items():
            if fnmatch.fnmatchcase(lowered, pattern.lower()):
                return account
        return None


def detect_kind(head: bytes, name: str = "") -> MailboxKind | None:
    """Return the mailbox format of a file from its first bytes, or `None`.

    `head` is the start of the file, at least 512 bytes when the file is that
    long. `name` is the file name; index files such as `Inbox.msf` are never
    mailboxes.
    """
    if head.startswith(_PST_MAGIC) and len(head) >= 10:
        content_type = head[8:10]
        if content_type == _PST_CONTENT_TYPE:
            return MailboxKind.PST
        if content_type == _OST_CONTENT_TYPE:
            return MailboxKind.OST
        return None
    extension = Path(name).suffix.lower()
    if extension in _SKIPPED_EXTENSIONS:
        return None
    if _is_mbox_head(head):
        return MailboxKind.MBOX
    return None


def is_eml_name(name: str) -> bool:
    """Return whether `name` is the name of an `.eml` file."""
    return name.lower().endswith(_EML_EXTENSION) and len(name) > len(_EML_EXTENSION)


def is_maildir_name(name: str) -> bool:
    """Return whether `name` looks like a maildir message file name."""
    return _MAILDIR_NAME.match(name) is not None


def find_sources(
    roots: Iterable[PathLike],
    *,
    include_archives: bool = True,
    account_map: AccountMap | None = None,
    limits: ExtractionLimits | None = None,
    progress: ProgressMeter | None = None,
) -> list[MailboxSource]:
    """Return every mailbox below `roots`, in location order.

    Each root is a directory or a single file. PST, OST and mbox files are
    found by content. Every directory with `.eml` files becomes one EML source
    and every maildir folder one MAILDIR source. Mailboxes inside zip, tar.gz
    and gz archives are found too, unless `include_archives` is false;
    archives inside archives are not opened. Unreadable files are logged and
    skipped. Accounts are guessed from the path (see `MailboxSource`) and then
    overridden by `account_map`. `progress` is advanced by one per file looked
    at.
    """
    active_limits = limits if limits is not None else DEFAULT_EXTRACTION_LIMITS
    sources: list[MailboxSource] = []
    directories = _DirectoryGroups()
    for path in _iter_files(roots):
        if progress is not None:
            progress.advance()
        if include_archives and is_archive_name(path):
            sources.extend(_archive_sources(path, active_limits, directories))
            continue
        if directories.add(None, path, _file_size(path)):
            continue
        source = _file_source(path)
        if source is not None:
            sources.append(source)
    sources.extend(directories.sources())
    sources.sort(key=_location_key)
    if account_map is not None:
        sources = _apply_account_map(sources, account_map)
    return sources


def mark_copies(
    sources: Sequence[MailboxSource], *, progress: ProgressMeter | None = None
) -> list[MailboxSource]:
    """Return `sources` with `copy_of` set on files identical to an earlier one.

    Only files on disk are compared: first by size, then by a hash of their
    first and last 64 KiB, and only then by a hash of all their content. So a
    file is read in full only when another file has the same size, start and
    end. `progress`, counted in megabytes, is advanced as files are read.
    """
    by_size: dict[int, list[int]] = {}
    for index, source in enumerate(sources):
        if (
            source.member is None
            and source.size is not None
            and not source.is_directory
        ):
            by_size.setdefault(source.size, []).append(index)
    marked = list(sources)
    counter = ByteCounter(progress)
    for indexes in by_size.values():
        if len(indexes) < 2:
            continue
        for group in _same_ends(sources, indexes, counter):
            _mark_group(sources, group, marked, counter)
    return marked


def _same_ends(
    sources: Sequence[MailboxSource], indexes: list[int], counter: ByteCounter
) -> list[list[int]]:
    """Return the groups of two or more files with the same first and last bytes."""
    by_ends: dict[bytes, list[int]] = {}
    for index in indexes:
        path = sources[index].path
        try:
            digest = _ends_digest(path, counter)
        except OSError as exc:
            logger.warning("cannot read %s: %s", path, exc)
            continue
        by_ends.setdefault(digest, []).append(index)
    groups: list[list[int]] = []
    for group in by_ends.values():
        if len(group) >= 2:
            groups.append(group)
    return groups


def _mark_group(
    sources: Sequence[MailboxSource],
    group: list[int],
    marked: list[MailboxSource],
    counter: ByteCounter,
) -> None:
    first_by_hash: dict[bytes, str] = {}
    for index in group:
        source = sources[index]
        try:
            digest = _file_digest(source.path, counter)
        except OSError as exc:
            logger.warning("cannot read %s: %s", source.path, exc)
            continue
        original = first_by_hash.get(digest)
        if original is None:
            first_by_hash[digest] = source.location
        else:
            marked[index] = replace(source, copy_of=original)


def _ends_digest(path: str, counter: ByteCounter) -> bytes:
    digest = hashlib.blake2b(digest_size=16)
    with Path(path).open("rb") as handle:
        head = handle.read(HEAD_HASH_BYTES)
        digest.update(head)
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        tail_start = max(len(head), size - HEAD_HASH_BYTES)
        handle.seek(tail_start)
        tail = handle.read()
        digest.update(tail)
    counter.add(len(head) + len(tail))
    return digest.digest()


def _file_digest(path: str, counter: ByteCounter) -> bytes:
    digest = hashlib.blake2b()
    buffer = bytearray(_HASH_CHUNK_BYTES)
    view = memoryview(buffer)
    with Path(path).open("rb", buffering=0) as handle:
        while count := handle.readinto(buffer):
            digest.update(view[:count])
            counter.add(count)
    return digest.digest()


def _iter_files(roots: Iterable[PathLike]) -> Iterator[str]:
    for root in roots:
        start = normalize_path(root)
        if Path(start).is_file():
            yield start
            continue
        if not Path(start).is_dir():
            raise FileNotFoundError(f"not found: {start}")
        yield from sorted(iter_paths(start))


def _file_source(path: str) -> MailboxSource | None:
    try:
        file_path = Path(path)
        with file_path.open("rb") as handle:
            head = handle.read(HEAD_BYTES)
        size = file_path.stat().st_size
    except OSError as exc:
        logger.warning("cannot read %s: %s", path, exc)
        return None
    kind = detect_kind(head, file_path.name)
    if kind is None:
        return None
    account, folder = _guess_account(path.split("/"), kind)
    return MailboxSource(
        kind=kind, path=path, member=None, size=size, account=account, folder=folder
    )


def _archive_sources(
    path: str, limits: ExtractionLimits, directories: _DirectoryGroups
) -> list[MailboxSource]:
    sources: list[MailboxSource] = []
    archive_parts = path.split("/")
    unreadable: list[str] = []
    reasons: set[str] = set()
    try:
        for member, reader in iter_archive_members(path, limits=limits):
            if reader is None:
                reason = getattr(member, "reason", None)
                if reason is not None and reason != _LINK_REASON:
                    unreadable.append(member.name)
                    reasons.add(reason)
                continue
            if directories.add(path, member.name, member.size or 0):
                continue
            head = reader.read(HEAD_BYTES)
            kind = detect_kind(head, member.name.rsplit("/", 1)[-1])
            if kind is None:
                continue
            # The archive name stands in for the directory that was packed.
            parts = [*archive_parts, *member.name.strip("/").split("/")]
            account, folder = _guess_account(parts, kind)
            sources.append(
                MailboxSource(
                    kind=kind,
                    path=path,
                    member=member.name,
                    size=member.size,
                    account=account,
                    folder=folder,
                )
            )
    except SOURCE_ERRORS as exc:
        logger.warning("cannot read archive %s: %s", path, exc)
    if unreadable:
        logger.warning(
            "%s: %d files cannot be read (%s), such as %s",
            path,
            len(unreadable),
            "; ".join(sorted(reasons)),
            unreadable[0],
        )
    return sources


def _guess_account(
    parts: Sequence[str], kind: MailboxKind
) -> tuple[str, tuple[str, ...]]:
    """Return the account and folder of a mailbox file from its path parts."""
    name = parts[-1]
    if kind is not MailboxKind.MBOX:
        return _data_file_account(_strip_extension(name, _PST_EXTENSIONS)), ()
    for index, part in enumerate(parts[:-2]):
        if part.lower() in _THUNDERBIRD_MAIL_DIRS:
            account = parts[index + 1]
            folder: list[str] = []
            for directory in parts[index + 2 : -1]:
                folder.append(strip_subfolder_suffix(directory))
            folder.append(_strip_extension(name, _MBOX_EXTENSIONS))
            return account, tuple(folder)
    # Subfolders in Thunderbird's "<folder>.sbd" directories, outside a profile.
    start = len(parts) - 1
    while start >= 1 and parts[start - 1].lower().endswith(_SUBFOLDER_SUFFIX):
        start -= 1
    folder = []
    for directory in parts[start:-1]:
        folder.append(strip_subfolder_suffix(directory))
    folder.append(_strip_extension(name, _MBOX_EXTENSIONS))
    parent = "mail"
    if start >= 1:
        parent = _strip_archive_extension(parts[start - 1])
    return parent, tuple(folder)


def _data_file_account(stem: str) -> str:
    """Return the account of an Outlook data file named `stem`.

    Backups of one mailbox are often named by their date, such as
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
    return _strip_extension(name, (".tar.gz", ".tgz", ".zip", ".gz"))


def _apply_account_map(
    sources: Sequence[MailboxSource], account_map: AccountMap
) -> list[MailboxSource]:
    mapped: list[MailboxSource] = []
    for source in sources:
        account = account_map.account_for(source.location)
        if account is None:
            mapped.append(source)
        else:
            mapped.append(replace(source, account=account, named=True))
    return mapped


def _is_mbox_head(head: bytes) -> bool:
    if not head.startswith(b"From "):
        return False
    first_end = head.find(b"\n")
    if first_end == -1:
        return False
    rest = head[first_end + 1 :]
    return _MBOX_HEADER.match(rest) is not None


class _DirectoryGroups:
    """Collect the message files of EML directories and maildir folders.

    Each group is keyed by its container (`None` on disk, else the archive)
    and its directory: a path on disk, or a member prefix ending with `/` (or
    `""`) in an archive.
    """

    def __init__(self) -> None:
        self._sizes: dict[tuple[MailboxKind, str | None, str], int] = {}

    def add(self, container: str | None, name: str, size: int) -> bool:
        """Count `name` if it is an `.eml` or maildir file; return whether it is."""
        parent, _separator, file_name = name.rstrip("/").rpartition("/")
        grandparent, _separator, parent_name = parent.rpartition("/")
        if parent_name in MAILDIR_SUBDIRECTORIES and is_maildir_name(file_name):
            directory = _directory_key(container, grandparent, has_parent="/" in parent)
            self._count(MailboxKind.MAILDIR, container, directory, size)
            return True
        if is_eml_name(file_name):
            directory = _directory_key(container, parent, has_parent="/" in name)
            self._count(MailboxKind.EML, container, directory, size)
            return True
        return False

    def sources(self) -> list[MailboxSource]:
        """Return one source per EML directory and per maildir folder."""
        maildirs: set[tuple[str | None, str]] = set()
        for kind, container, directory in self._sizes:
            if kind is MailboxKind.MAILDIR:
                maildirs.add((container, directory))
        found: list[MailboxSource] = []
        for (kind, container, directory), size in self._sizes.items():
            parts = _directory_parts(container, directory)
            if kind is MailboxKind.EML:
                account, folder = _guess_account(parts, MailboxKind.MBOX)
            else:
                account, folder = _maildir_account(container, directory, maildirs)
            if container is None:
                path, member = directory, None
            else:
                path, member = container, directory
            found.append(
                MailboxSource(
                    kind=kind,
                    path=path,
                    member=member,
                    size=size,
                    account=account,
                    folder=folder,
                )
            )
        return found

    def _count(
        self, kind: MailboxKind, container: str | None, directory: str, size: int
    ) -> None:
        key = (kind, container, directory)
        self._sizes[key] = self._sizes.get(key, 0) + size


def _directory_key(container: str | None, directory: str, *, has_parent: bool) -> str:
    """Return a directory as a group key: a path on disk, a prefix in an archive."""
    if container is None:
        return directory
    if not has_parent or not directory:
        return ""
    return f"{directory}/"


def _directory_parts(container: str | None, directory: str) -> list[str]:
    if container is None:
        return directory.split("/")
    parts = container.split("/")
    # The archive name stands in for the directory that was packed.
    parts[-1] = _strip_archive_extension(parts[-1])
    inner = directory.strip("/")
    if inner:
        parts.extend(inner.split("/"))
    return parts


def _maildir_account(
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
    root_parts = _directory_parts(container, root)
    account = root_parts[-1] if root_parts else "mail"
    if account.lower() in _MAILDIR_ROOT_NAMES and len(root_parts) >= 2:
        account = root_parts[-2]
    if root == directory:
        return account, ("Inbox",)
    relative = directory[len(root) :].strip("/")
    folder: list[str] = []
    for part in relative.split("/"):
        if part.startswith("."):
            for name in part[1:].split("."):
                if name:
                    folder.append(name)
        elif part:
            folder.append(part)
    return account, tuple(folder)


def _is_inside(directory: str, ancestor: str) -> bool:
    if ancestor == "":
        return directory != ""
    prefix = ancestor if ancestor.endswith("/") else f"{ancestor}/"
    return directory.startswith(prefix)


def _file_size(path: str) -> int:
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


def _location_key(source: MailboxSource) -> str:
    return source.location
