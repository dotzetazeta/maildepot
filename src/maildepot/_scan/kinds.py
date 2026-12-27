"""Tell what a file is by its first bytes and its name."""

from __future__ import annotations

import re
import struct
from pathlib import PurePosixPath

from maildepot._scan.mailbox import MESSAGE_EXTENSIONS
from maildepot._scan.mailbox import MailboxKind

__all__ = [
    "HEAD_BYTES",
    "MBOX_EXTENSIONS",
    "OLE_MAGIC",
    "detect_kind",
    "is_archive",
    "is_maildir_name",
    "is_message_head",
    "is_message_name",
    "lost_bytes",
    "may_be_mail",
    "message_kind",
    "outlook_kind",
]

# The first bytes of a file that `detect_kind` looks at.
HEAD_BYTES = 4096
_PST_MAGIC = b"!BDN"
_PST_CONTENT_TYPE = b"SM"
_OST_CONTENT_TYPE = b"SO"
# Where the header of an Outlook file has its version and the size of the file.
_PST_VERSION = struct.Struct("<10xH")
_ANSI_SIZE = struct.Struct("<168xI")
_UNICODE_SIZE = struct.Struct("<184xQ")
_ANSI_VERSIONS = (14, 15)
_FIRST_UNICODE_VERSION = 20
_MBOX_HEADER = re.compile(rb"^[!-9;-~]+:", re.MULTILINE)
# What an mbox file may have before its first "From " line.
_MBOX_LEAD = re.compile(rb"^(?:\xef\xbb\xbf)?[\r\n]*")
# Files that are not mail when they cannot be opened to look. An unreadable
# file of any other name is reported, because it may be a mail file.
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
_ARCHIVE_EXTENSIONS = (
    ".7z",
    ".zip",
    ".gz",
    ".tgz",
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
MBOX_EXTENSIONS = (".mbox", ".mbx")
# Maildir file names start with the Unix time of delivery.
_MAILDIR_NAME = re.compile(r"^\d{9,}\.")
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def detect_kind(head: bytes, name: str = "") -> MailboxKind | None:
    """Return the mail file format of a file from its first bytes, or `None`.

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
        return outlook_kind(name)
    if _is_mbox_head(head):
        return MailboxKind.MBOX
    return None


def lost_bytes(head: bytes, size: int | None) -> int:
    """Return how many bytes an Outlook file is shorter than its header says.

    A copy or a download that stopped early leaves such a file. Much of its mail
    can often still be read.
    """
    if size is None or len(head) < _UNICODE_SIZE.size:
        return 0
    version = _PST_VERSION.unpack_from(head)[0]
    if version in _ANSI_VERSIONS:
        expected = _ANSI_SIZE.unpack_from(head)[0]
    elif version >= _FIRST_UNICODE_VERSION:
        expected = _UNICODE_SIZE.unpack_from(head)[0]
    else:
        return 0
    return max(0, int(expected) - size)


def outlook_kind(name: str) -> MailboxKind | None:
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
    extension = MESSAGE_EXTENSIONS[kind]
    return name.lower().endswith(extension) and len(name) > len(extension)


def message_kind(name: str, head: bytes | None) -> MailboxKind | None:
    """Return the kind of a file with one email, or `None` for another file.

    Other programs have `.msg` files too, so for those the `head` decides.
    """
    for kind in MESSAGE_EXTENSIONS:
        if not is_message_name(name, kind):
            continue
        if kind is MailboxKind.MSG and (head is None or head[:8] != OLE_MAGIC):
            return None
        return kind
    return None


def is_maildir_name(name: str) -> bool:
    """Return whether `name` looks like a maildir message file name."""
    return _MAILDIR_NAME.match(name) is not None


def may_be_mail(name: str) -> bool:
    return PurePosixPath(name).suffix.lower() not in _OTHER_EXTENSIONS


def is_archive(name: str) -> bool:
    """Return whether a file is an archive, whether it can be opened or not."""
    return name.lower().endswith(_ARCHIVE_EXTENSIONS)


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
