"""Save the attachments of emails, each file once, with a list of them."""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path
from string import Formatter
from typing import TYPE_CHECKING

from crawler.names import UniqueNames
from crawler.names import safe_filename
from crawler.tools import atomic_path

from maildepot._common.matching import matches_any
from maildepot._common.values import check_encoding
from maildepot._exceptions import ConfigError
from maildepot._messages.duplicates import parse_message
from maildepot._messages.headers import address_of
from maildepot._messages.text import AttachmentInfo
from maildepot._messages.text import iter_attachments
from maildepot._search.message import FoundMessage

if TYPE_CHECKING:
    pass

__all__ = [
    "ATTACHMENT_NAME_LENGTH",
    "MANIFEST_NAME",
    "SUBFOLDER_FIELDS",
    "AttachmentStore",
]

# What a subfolder for attachments can be named after.
SUBFOLDER_FIELDS = ("year", "month", "sender", "account")
# fpdf2: start every cell on a new line at the left margin.
ATTACHMENT_NAME_LENGTH = 150
_HASH_PREFIX = 12
MANIFEST_NAME = "manifest.csv"
_MANIFEST_COLUMNS = (
    "file",
    "attached_as",
    "size",
    "blake2b",
    "date",
    "from",
    "subject",
    "account",
    "folder",
    "source",
    "number",
)


class AttachmentStore:
    """Save attachments once per content, with a `manifest.csv` of where each was.

    Files go to `directory`, named as attached, with `-01`, `-02` added when a
    different file has the same name. The manifest lists every attachment
    found, with the file it was saved as, and is written by `close`. The
    manifest of an earlier run is continued: what it lists is not saved again.
    Another file called `manifest.csv` is left alone, and the manifest gets a
    number. With `dry_run`, the names are chosen but nothing is written.

    `names` are patterns such as `*.pdf`; other attachments are left out.
    `subfolder` sorts the files into folders, such as `{year}/{sender}`; it can
    name the parts in `SUBFOLDER_FIELDS`. A file is then saved once per folder.
    """

    def __init__(
        self,
        directory: Path,
        *,
        names: tuple[str, ...] = (),
        subfolder: str = "",
        csv_encoding: str = "utf-8-sig",
        dry_run: bool = False,
    ) -> None:
        check_encoding(csv_encoding)
        _check_subfolder(subfolder)
        self._patterns = names
        self._subfolder = subfolder
        self.directory = directory
        self.dry_run = dry_run
        if not dry_run:
            self.directory.mkdir(parents=True, exist_ok=True)
        self.csv_encoding = csv_encoding
        self._names: dict[Path, UniqueNames] = {}
        # The file each content was saved as, by folder and digest.
        self._saved: dict[tuple[Path, str], str] = {}
        self.paths: list[Path] = []
        self._rows: list[tuple[str, ...]] = []
        # The rows of the earlier manifest, not to be listed twice.
        self._listed: set[tuple[str, ...]] = set()
        self.files = 0
        self.duplicates = 0
        # Reserved first: an attachment may have this name too.
        self._manifest = directory / MANIFEST_NAME
        reserved = self._reserve(directory, MANIFEST_NAME)
        if not self._read_manifest():
            self._manifest = directory / reserved

    def _read_manifest(self) -> bool:
        """Take over the manifest of an earlier run; return whether there is one."""
        try:
            with self._manifest.open(encoding=self.csv_encoding, newline="") as handle:
                rows = list(csv.reader(handle))
        except (OSError, UnicodeError, csv.Error):
            return False
        if not rows or tuple(rows[0]) != _MANIFEST_COLUMNS:
            return False
        for row in rows[1:]:
            if len(row) != len(_MANIFEST_COLUMNS):
                continue
            self._rows.append(tuple(row))
            self._listed.add(tuple(row))
            name, _attached_as, size, digest = row[:4]
            path = self.directory / name
            if path.is_file() and str(path.stat().st_size) == size:
                self._saved[path.parent, digest] = name
        return True

    def _add(self, found: FoundMessage, attachment: AttachmentInfo) -> str:
        """Save one attachment unless its content was saved before; return its name."""
        digest = hashlib.blake2b(attachment.data, digest_size=16).hexdigest()
        folder = self.directory
        if self._subfolder:
            folder = folder / _subfolder_of(found, self._subfolder)
        name = self._saved.get((folder, digest))
        if name is None:
            wanted = attachment.filename or f"attachment-{digest[:_HASH_PREFIX]}"
            path = folder / self._reserve(
                folder, safe_filename(wanted, max_length=ATTACHMENT_NAME_LENGTH)
            )
            name = path.relative_to(self.directory).as_posix()
            if not self.dry_run:
                folder.mkdir(parents=True, exist_ok=True)
                path.write_bytes(attachment.data)
            self._saved[folder, digest] = name
            self.paths.append(path)
            self.files += 1
        else:
            self.duplicates += 1
        row = (
            name,
            attachment.filename or "",
            str(len(attachment.data)),
            digest,
            _iso(found),
            found.sender,
            found.subject,
            found.account,
            "/".join(found.folder),
            found.source.location,
            str(found.number),
        )
        if row not in self._listed:
            self._rows.append(row)
        return name

    def add_all(
        self, found: FoundMessage, fallback_charset: str | None = None
    ) -> list[str]:
        """Save the wanted attachments of a message; return the names saved as."""
        names: list[str] = []
        message = parse_message(found.data)
        for attachment in iter_attachments(message, fallback_charset):
            if matches_any(attachment.filename or "", self._patterns):
                names.append(self._add(found, attachment))
        return names

    def _reserve(self, folder: Path, name: str) -> str:
        names = self._names.get(folder)
        if names is None:
            names = UniqueNames(str(folder))
            self._names[folder] = names
        return names.reserve(name)

    def close(self) -> None:
        """Write `manifest.csv`."""
        if self.dry_run:
            return
        with (
            atomic_path(self._manifest) as temporary,
            temporary.open(
                "w", encoding=self.csv_encoding, newline="", errors="replace"
            ) as handle,
        ):
            writer = csv.writer(handle)
            writer.writerow(_MANIFEST_COLUMNS)
            writer.writerows(self._rows)


def _check_subfolder(template: str) -> None:
    """Raise `ConfigError` for a part in braces that does not exist."""
    known = ", ".join("{" + name + "}" for name in SUBFOLDER_FIELDS)
    try:
        parts = list(Formatter().parse(template))
    except ValueError as exc:
        raise ConfigError(f"not a subfolder: {template!r}: {exc}") from None
    for _text, name, _format, _conversion in parts:
        if name is not None and name not in SUBFOLDER_FIELDS:
            raise ConfigError(f"unknown part {{{name}}} in subfolder; use {known}")


def _subfolder_of(found: FoundMessage, template: str) -> Path:
    """Return the folder for the attachments of a message."""
    year = month = "undated"
    if found.date is not None:
        year = f"{found.date.year:04d}"
        month = f"{found.date.year:04d}-{found.date.month:02d}"
    values = {
        "year": year,
        "month": month,
        "sender": address_of(found.sender) or found.sender or "unknown",
        "account": found.account,
    }
    folder = Path()
    for part in template.replace("\\", "/").split("/"):
        name = part.format_map(values).strip()
        if name:
            folder = folder / safe_filename(name)
    return folder


def _iso(found: FoundMessage) -> str:
    if found.date is None:
        return ""
    return found.date.isoformat()
