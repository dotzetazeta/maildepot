"""Find PST, OST and mbox files in a directory tree and inside archives.

Mailbox files are recognized by their content, not by their extension:
Thunderbird keeps its mbox files without one (`Inbox`, next to `Inbox.msf`).
Members of zip and tar.gz archives are read as streams within crawler's
extraction limits; nothing is unpacked to disk while searching.

What may hold mail but cannot be read, such as a damaged archive, an Outlook
file whose start is damaged or a folder without permission, is returned too,
with an `error`, so that no result looks complete when it is not.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import os
import re
import stat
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
from pathlib import PurePosixPath

from crawler import CrawlerError
from crawler.archives import DEFAULT_EXTRACTION_LIMITS
from crawler.archives import ExtractionLimits
from crawler.archives import is_archive_name
from crawler.archives import iter_archive_members
from crawler.tools import HEAD_HASH_BYTES
from crawler.tools import ProgressMeter
from crawler.tools import iter_paths
from crawler.tools import normalize_path

from maildepot._exceptions import ConfigError
from maildepot._exceptions import MissingPackageError
from maildepot._folders import strip_subfolder_suffix
from maildepot._progress import ByteCounter

__all__ = [
    "SOURCE_ERRORS",
    "AccountMap",
    "Mailbox",
    "MailboxKind",
    "detect_kind",
    "find_sources",
    "is_maildir_name",
    "is_message_head",
    "is_message_name",
    "mark_copies",
    "with_originals",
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
    MissingPackageError,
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
# What an mbox file may have before its first "From " line.
_MBOX_LEAD = re.compile(rb"^(?:\xef\xbb\xbf)?[\r\n]*")
# Files that are not mail when they cannot be opened to look. An unreadable
# file of any other name is reported, because it may be a mailbox.
_OTHER_EXTENSION_LIST = """
    .7z .avi .bak .bat .bin .bmp .cab .cer .cfg .cmd .com .conf .css .csv .cur .dat
    .db .dll .dmg .doc .docx .dotx .drv .epub .etl .exe .flac .gif .heic .htm .html
    .ico .img .ini .iso .jar .jpeg .jpg .js .json .key .lnk .lock .log .m4a .mkv
    .mov .mp3 .mp4 .msf .msi .mui .odp .ods .odt .ogg .otf .pdf .pem .png .ppt .pptx
    .ps1 .psd .py .rar .reg .rtf .so .sqlite .sqlite-shm .sqlite-wal .svg .sys .tif
    .tiff .tmp .toml .ttf .txt .url .vhd .vhdx .wav .webp .wmv .woff .xls .xlsx .xml
    .yaml .yml
"""
_OTHER_EXTENSIONS = frozenset(_OTHER_EXTENSION_LIST.split())
_OTHER_ARCHIVE_EXTENSIONS = (
    ".7z",
    ".rar",
    ".tar",
    ".tar.bz2",
    ".tar.xz",
    ".tar.zst",
    ".tbz",
    ".tbz2",
    ".txz",
    ".bz2",
    ".xz",
    ".zst",
)
_WINDOWS_REPARSE_POINT = 0x400
_PST_EXTENSIONS = (".pst", ".ost")
_APPLE_FOLDER_EXTENSION = ".mbox"
_MBOX_EXTENSIONS = (".mbox", ".mbx")
_THUNDERBIRD_MAIL_DIRS = frozenset({"mail", "imapmail"})
_SUBFOLDER_SUFFIX = ".sbd"
_MEMBER_SEPARATOR = "!/"
# A maildir folder keeps its messages in these subdirectories (and tmp/).
MAILDIR_SUBDIRECTORIES = ("cur", "new")
# Maildir file names start with the Unix time of delivery.
_MAILDIR_NAME = re.compile(r"^\d{9,}\.")
_MAILDIR_ROOT_NAMES = frozenset({"maildir", ".maildir", "mail"})
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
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
    EMLX = "emlx"
    MSG = "msg"
    MAILDIR = "maildir"
    # Something that could not be opened to see what it is.
    UNKNOWN = "unknown"

    def __str__(self) -> str:
        """Show the value, such as `pst`."""
        return self.value


# The kinds that are a directory of files with one email each.
_MESSAGE_EXTENSIONS = {
    MailboxKind.EML: ".eml",
    MailboxKind.EMLX: ".emlx",
    MailboxKind.MSG: ".msg",
}


@dataclass(frozen=True)
class Mailbox:
    """One mailbox, on disk or inside an archive.

    A PST, OST or mbox source is one file. An EML source is a directory of
    `.eml` files, one message each, an EMLX source one of Apple Mail's `.emlx`
    files, an MSG source one of Outlook `.msg` files, and a MAILDIR source is
    one maildir folder (its `cur` and `new` subdirectories). `path` is the file
    or directory, or the archive that holds it, as an absolute posix-style
    path. `member` is the member name inside the archive (for a directory, its
    name with a
    trailing `/`, or `""` for the top of the archive), or `None`. `size` is
    the size in bytes, of all message files for a directory. `account` is the
    account its messages belong to, and `folder_path` the names of its folder
    from the top (empty for PST and OST files, whose folders are inside).
    `copy_of` is the `location` of an identical file found earlier, if any.
    `named` is true when the account was given by an account map or by the
    address of the mail, and is not guessed from the path. `error` says why
    the source cannot be read, if that is known already; its kind is `UNKNOWN`
    when it could not even be
    looked at, as for a damaged archive or a folder without permission.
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

    def __str__(self) -> str:
        """Show the location."""
        return self.location

    @property
    def location(self) -> str:
        """The file, or `archive!/member` for a member of an archive."""
        if self.member is None:
            return self.path
        return f"{self.path}{_MEMBER_SEPARATOR}{self.member}"

    @property
    def folder(self) -> str:
        """The folder as text, such as `Inbox/2019`; empty for PST and OST files."""
        return "/".join(self.folder_path)

    @property
    def is_pst(self) -> bool:
        """Whether the source is a PST or OST file."""
        return self.kind in (MailboxKind.PST, MailboxKind.OST)

    @property
    def is_directory(self) -> bool:
        """Whether the source is a directory with a file per message."""
        return self.kind in _MESSAGE_EXTENSIONS or self.kind is MailboxKind.MAILDIR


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
    long. `name` is the file name. Only the content decides, because a mail
    folder may be called `notes.txt` or `node.js`; the name matters only for
    an Outlook file whose content type is damaged.
    """
    if head.startswith(_PST_MAGIC):
        if head[8:10] == _OST_CONTENT_TYPE:
            return MailboxKind.OST
        if head[8:10] == _PST_CONTENT_TYPE:
            return MailboxKind.PST
        return _outlook_kind(name)
    if _is_mbox_head(head):
        return MailboxKind.MBOX
    return None


def _outlook_kind(name: str) -> MailboxKind | None:
    """Return the kind of Outlook file the extension of `name` stands for."""
    lowered = name.lower()
    if lowered.endswith(".pst"):
        return MailboxKind.PST
    if lowered.endswith(".ost"):
        return MailboxKind.OST
    return None


def is_message_head(head: bytes) -> bool:
    """Return whether a file starting with `head` starts with email headers."""
    return _MBOX_HEADER.match(head) is not None


def is_message_name(name: str, kind: MailboxKind) -> bool:
    """Return whether `name` is the name of a file with one email of `kind`."""
    extension = _MESSAGE_EXTENSIONS[kind]
    return name.lower().endswith(extension) and len(name) > len(extension)


def _message_kind(name: str, head: bytes | None) -> MailboxKind | None:
    """Return the kind of a file with one email, or `None` for another file.

    Other programs have `.msg` files too, so for those the `head` decides.
    """
    for kind in _MESSAGE_EXTENSIONS:
        if not is_message_name(name, kind):
            continue
        if kind is MailboxKind.MSG and (head is None or head[:8] != OLE_MAGIC):
            return None
        return kind
    return None


def is_maildir_name(name: str) -> bool:
    """Return whether `name` looks like a maildir message file name."""
    return _MAILDIR_NAME.match(name) is not None


def find_sources(
    roots: PathLike | Iterable[PathLike],
    *,
    include_archives: bool = True,
    account_map: AccountMap | None = None,
    limits: ExtractionLimits | None = None,
    not_opened: list[str] | None = None,
    progress: ProgressMeter | None = None,
) -> list[Mailbox]:
    """Return every mailbox below `roots`, in location order.

    Each root is a directory or a single file, and one root may be given
    alone. PST, OST and mbox files are found by content. Every directory with
    `.eml` files becomes one EML source, and so do those with `.emlx` and
    `.msg` files and every maildir folder. Mailboxes inside zip, tar.gz and gz
    archives are found too, unless `include_archives` is false. Archives inside
    archives, and of other formats such as `.7z` and `.rar`, are not opened;
    they are added to `not_opened`. What
    may be mail but cannot be read is returned with an `error` (see
    `Mailbox`). Accounts are guessed from the path (see `Mailbox`) and then
    overridden by `account_map`. `progress` is advanced by one per file looked
    at.
    """
    active_limits = limits if limits is not None else DEFAULT_EXTRACTION_LIMITS
    sources: list[Mailbox] = []
    directories = _DirectoryGroups()
    unopened = not_opened if not_opened is not None else []
    if isinstance(roots, (str, os.PathLike)):
        roots = [roots]
    for path, size in _iter_files(roots, sources):
        if progress is not None:
            progress.advance()
        if directories.add(None, path, size):
            continue
        head = _read_head(path, sources)
        if head is None:
            continue
        if directories.add(None, path, size, head):
            continue
        source = _file_source(path, None, head, size)
        if source is not None and source.error is None:
            sources.append(source)
        elif include_archives and is_archive_name(path):
            sources.extend(_archive_sources(path, active_limits, directories, unopened))
        elif source is not None:
            sources.append(source)
        elif include_archives and _is_other_archive(path):
            unopened.append(path)
    sources.extend(directories.sources())
    sources.sort(key=_location_key)
    if account_map is not None:
        sources = _apply_account_map(sources, account_map)
    return sources


def mark_copies(
    sources: Sequence[Mailbox], *, progress: ProgressMeter | None = None
) -> list[Mailbox]:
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
            and source.error is None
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


def with_originals(sources: Sequence[Mailbox]) -> list[Mailbox]:
    """Return `sources` with every copy pointing at a source that is among them.

    A caller may leave out files after `mark_copies`. When the file a copy
    points at is gone, the first copy left is read in its place, so that its
    mail is not lost.
    """
    present: set[str] = set()
    for source in sources:
        if source.copy_of is None and source.error is None:
            present.add(source.location)
    stand_ins: dict[str, str] = {}
    kept: list[Mailbox] = []
    for source in sources:
        original = source.copy_of
        if original is None or original in present:
            kept.append(source)
        elif original in stand_ins:
            kept.append(replace(source, copy_of=stand_ins[original]))
        else:
            stand_ins[original] = source.location
            kept.append(replace(source, copy_of=None))
    return kept


def _same_ends(
    sources: Sequence[Mailbox], indexes: list[int], counter: ByteCounter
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
    sources: Sequence[Mailbox],
    group: list[int],
    marked: list[Mailbox],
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


def _iter_files(
    roots: Iterable[PathLike], sources: list[Mailbox]
) -> Iterator[tuple[str, int]]:
    """Yield the path and size of every file below `roots`, sorted per root.

    A directory that cannot be listed is added to `sources` with its error.
    """
    for root in roots:
        start = normalize_path(root)
        if Path(start).is_file():
            yield start, _file_size(start)
            continue
        if not Path(start).is_dir():
            raise FileNotFoundError(f"not found: {start}")
        for path in [start, *sorted(iter_paths(start, include_dirs=True))]:
            try:
                status = Path(path).stat()
            except OSError as exc:
                _add_unreadable(path, exc, sources)
                continue
            if not stat.S_ISDIR(status.st_mode):
                yield path, status.st_size
                continue
            error = _listing_error(path)
            if error is not None:
                logger.warning("cannot read %s: %s", path, error)
                sources.append(_failed_source(path, f"cannot be listed: {error}"))


def _listing_error(directory: str) -> str | None:
    """Return why a directory cannot be listed, or `None` if it can."""
    try:
        with os.scandir(directory):
            return None
    except OSError as exc:
        # Windows keeps links such as "Application Data" that nobody may list;
        # what they point at is found under its own name.
        attributes = getattr(os.lstat(directory), "st_file_attributes", 0)
        if attributes & _WINDOWS_REPARSE_POINT:
            return None
        return exc.strerror or str(exc)


def _read_head(path: str, sources: list[Mailbox]) -> bytes | None:
    """Return the first bytes of a file; add it to `sources` if that fails."""
    try:
        with Path(path).open("rb") as handle:
            return handle.read(HEAD_BYTES)
    except OSError as exc:
        _add_unreadable(path, exc, sources)
        return None


def _add_unreadable(path: str, exc: OSError, sources: list[Mailbox]) -> None:
    logger.warning("cannot read %s: %s", path, exc)
    if not _may_be_mail(path):
        return
    reason = f"cannot be read: {exc.strerror or exc}"
    kind = _outlook_kind(path) or MailboxKind.UNKNOWN
    sources.append(_failed_source(path, reason, kind=kind))


def _may_be_mail(name: str) -> bool:
    return PurePosixPath(name).suffix.lower() not in _OTHER_EXTENSIONS


def _failed_source(
    path: str,
    error: str,
    *,
    kind: MailboxKind = MailboxKind.UNKNOWN,
    member: str | None = None,
    size: int | None = None,
) -> Mailbox:
    """Return a source for something that cannot be read, with the reason."""
    parts = path.split("/")
    if member is not None:
        parts.extend(member.strip("/").split("/"))
    account, folder = _guess_account(parts, kind)
    return Mailbox(
        kind=kind,
        path=path,
        member=member,
        size=size,
        account=account,
        folder_path=folder,
        error=error,
    )


def _file_source(
    path: str, member: str | None, head: bytes, size: int | None
) -> Mailbox | None:
    """Return the source for a PST, OST or mbox file, or `None` if it is neither.

    A file that is named as one, but does not start as one, gets an error.
    """
    parts = path.split("/")
    if member is not None:
        # The archive name stands in for the directory that was packed.
        parts.extend(member.strip("/").split("/"))
    name = parts[-1]
    kind = detect_kind(head, name)
    if kind is not None:
        account, folder = _guess_account(parts, kind)
        return Mailbox(
            kind=kind,
            path=path,
            member=member,
            size=size,
            account=account,
            folder_path=folder,
        )
    outlook = _outlook_kind(name)
    if outlook is not None:
        reason = "the file is empty"
        if head:
            reason = "not an Outlook data file, or its first bytes are damaged"
        return _failed_source(path, reason, kind=outlook, member=member, size=size)
    if head and name.lower().endswith(_MBOX_EXTENSIONS):
        reason = 'not an mbox file: it does not start with a "From " line'
        return _failed_source(
            path, reason, kind=MailboxKind.MBOX, member=member, size=size
        )
    return None


def _archive_sources(
    path: str,
    limits: ExtractionLimits,
    directories: _DirectoryGroups,
    not_opened: list[str],
) -> list[Mailbox]:
    """Return the mailboxes in an archive, and one failed source if parts fail."""
    sources: list[Mailbox] = []
    problems = _MemberProblems()
    try:
        for member, reader in iter_archive_members(path, limits=limits):
            if reader is None:
                problems.add(member.name, getattr(member, "reason", None))
                continue
            size = member.size or 0
            if directories.add(path, member.name, size):
                continue
            try:
                head = reader.read(HEAD_BYTES)
            except (OSError, EOFError, zipfile.BadZipFile, zlib.error) as exc:
                problems.add(member.name, str(exc) or "damaged")
                continue
            if directories.add(path, member.name, size, head):
                continue
            source = _file_source(path, member.name, head, member.size)
            if source is not None:
                sources.append(source)
            elif is_archive_name(member.name) or _is_other_archive(member.name):
                not_opened.append(f"{path}{_MEMBER_SEPARATOR}{member.name}")
    except SOURCE_ERRORS as exc:
        logger.warning("cannot read archive %s: %s", path, exc)
        sources.append(_failed_source(path, f"the archive cannot be read: {exc}"))
        return sources
    reason = problems.text()
    if reason is not None:
        logger.warning("%s: %s", path, reason)
        if problems.may_be_mail:
            sources.append(_failed_source(path, reason))
    return sources


def _is_other_archive(name: str) -> bool:
    """Return whether a file is an archive of a format that cannot be opened."""
    return name.lower().endswith(_OTHER_ARCHIVE_EXTENSIONS)


class _MemberProblems:
    """The members of one archive that cannot be read, and why."""

    def __init__(self) -> None:
        self.may_be_mail = False
        self._names: list[str] = []
        self._reasons: set[str] = set()

    def add(self, name: str, reason: str | None) -> None:
        """Note a member; links have no content of their own and do not count."""
        if reason is None or reason == _LINK_REASON:
            return
        # Name a member that may be mail, if there is one.
        if _may_be_mail(name) and not self.may_be_mail:
            self.may_be_mail = True
            self._names.insert(0, name)
        else:
            self._names.append(name)
        self._reasons.add(reason)

    def text(self) -> str | None:
        """Return what cannot be read in one line, or `None` if nothing."""
        if not self._names:
            return None
        count = len(self._names)
        noun = "file" if count == 1 else "files"
        reasons = "; ".join(sorted(self._reasons))
        return f"{count:,} {noun} cannot be read ({reasons}), such as {self._names[0]}"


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


def _apple_account(parts: list[str]) -> tuple[str, tuple[str, ...]]:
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
        return _guess_account(parts, MailboxKind.MBOX)
    return account, tuple(folder)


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
    sources: Sequence[Mailbox], account_map: AccountMap
) -> list[Mailbox]:
    mapped: list[Mailbox] = []
    for source in sources:
        account = account_map.account_for(source.location)
        if account is None:
            mapped.append(source)
        else:
            mapped.append(replace(source, account=account, named=True))
    return mapped


def _is_mbox_head(head: bytes) -> bool:
    lead = _MBOX_LEAD.match(head)
    if lead is not None:
        head = head[lead.end() :]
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
        kind = _message_kind(file_name, head)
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
            parts = _directory_parts(container, directory)
            if kind is MailboxKind.MAILDIR:
                account, folder = _maildir_account(container, directory, maildirs)
            elif kind is MailboxKind.EMLX:
                account, folder = _apple_account(parts)
            else:
                account, folder = _guess_account(parts, MailboxKind.MBOX)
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


def _file_size(path: str) -> int:
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


def _location_key(source: Mailbox) -> str:
    return source.location
