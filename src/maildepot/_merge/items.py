"""Write the Outlook items that are not email: contacts, calendars, tasks, notes.

A merge can keep them beside the mail tree, in `_items/<account>/`:

- `contacts/<folder>.vcf`: one vCard 3.0 per contact;
- `calendar/<folder>.ics` and `tasks/<folder>.ics`: one iCalendar file per
  folder of appointments or tasks;
- `notes/<folder>/<subject>.md`: one Markdown file per note;
- `other/<folder>.jsonl`: distribution lists, journal entries and any other
  item, one JSON object per line.

Thunderbird, Gmail, iCloud, Outlook.com and phones import `.vcf` and `.ics`
files. An item found again, in another backup, is written once.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import re
from collections.abc import Collection
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

from crawler.names import UniqueNames
from crawler.names import safe_filename
from crawler.tools import atomic_path

from maildepot._exceptions import ConfigError
from maildepot._outlook.calendar import CalendarEntry
from maildepot._outlook.calendar import appointment_entry
from maildepot._outlook.calendar import calendar_document
from maildepot._outlook.calendar import task_entry
from maildepot._outlook.contacts import contact_card
from maildepot._outlook.contacts import distribution_list_members
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.email import attachment_filename
from maildepot._outlook.named_properties import NamedProperties
from maildepot._outlook.properties import PR_BODY
from maildepot._outlook.properties import PR_CREATION_TIME
from maildepot._outlook.properties import PR_LAST_MODIFICATION_TIME

__all__ = [
    "ITEMS_DIR_NAME",
    "ITEM_KINDS",
    "ItemWriter",
    "item_kind",
    "parse_item_kinds",
]

logger = logging.getLogger(__name__)

ITEMS_DIR_NAME = "_items"
KIND_CONTACTS = "contacts"
KIND_CALENDAR = "calendar"
KIND_TASKS = "tasks"
KIND_NOTES = "notes"
KIND_OTHER = "other"
ITEM_KINDS = (KIND_CONTACTS, KIND_CALENDAR, KIND_TASKS, KIND_NOTES, KIND_OTHER)

_CLASS_KINDS = (
    ("ipm.contact", KIND_CONTACTS),
    ("ipm.appointment", KIND_CALENDAR),
    ("ipm.task", KIND_TASKS),
    ("ipm.stickynote", KIND_NOTES),
)
_CALENDAR_END = re.compile(r"^END:VCALENDAR[ \t]*(?:\r?\n|\Z)", re.MULTILINE)
_DIGEST_BYTES = 16
_MAX_NOTE_NAME = 80


def item_kind(message_class: str) -> str:
    """Return the kind of an Outlook item: `contacts`, `calendar` and so on."""
    lowered = message_class.lower()
    for prefix, kind in _CLASS_KINDS:
        if lowered == prefix or lowered.startswith(prefix + "."):
            return kind
    return KIND_OTHER


def parse_item_kinds(text: str) -> frozenset[str]:
    """Return the kinds in a list such as `"contacts,calendar"` or `"all"`.

    Raises `ConfigError` for an unknown kind.
    """
    kinds: set[str] = set()
    for part in text.split(","):
        name = part.strip().lower()
        if not name:
            continue
        if name == "all":
            kinds.update(ITEM_KINDS)
        elif name in ITEM_KINDS:
            kinds.add(name)
        else:
            choices = ", ".join(ITEM_KINDS)
            raise ConfigError(f"unknown item kind {name!r}; use {choices} or all")
    return frozenset(kinds)


@dataclass
class _Calendar:
    path: Path
    entries: list[CalendarEntry] = field(default_factory=list)


class ItemWriter:
    """Collect the items of a merge and write them below `root`/_items.

    Only items of `kinds` are written. `seen` holds the keys of items written
    before, such as by an earlier run; new keys are added to it. Items are
    kept in memory until `flush` writes them. With `dry_run`, items are
    counted, but nothing is written. `written` counts the items per kind,
    `duplicates` those found again and `issues` lists `(account, folder,
    subject, problem)` for content that was lost.
    """

    def __init__(
        self,
        root: Path,
        kinds: Collection[str],
        *,
        seen: set[str] | None = None,
        dry_run: bool = False,
    ) -> None:
        self.root = root / ITEMS_DIR_NAME
        self.kinds = frozenset(kinds)
        self.seen = seen if seen is not None else set()
        self.dry_run = dry_run
        self.written: dict[str, int] = {}
        self.duplicates = 0
        self.issues: list[tuple[str, str, str, str]] = []
        self.files: set[Path] = set()
        self._calendars: dict[Path, _Calendar] = {}
        self._note_names: dict[Path, UniqueNames] = {}
        self._appends: dict[Path, list[str]] = {}
        self._notes: list[tuple[Path, str]] = []
        self._new_keys: set[str] = set()
        self._issues_taken = 0

    def add(
        self,
        account: str,
        folder: Sequence[str],
        message: MapiMessage,
        names: NamedProperties,
    ) -> bool:
        """Write one item; return whether it was new and of a wanted kind."""
        kind = item_kind(message.message_class)
        if kind not in self.kinds:
            return False
        if not self._add_kind(kind, account, folder, message, names):
            return False
        subject = message.properties.subject() or ""
        for attachment in message.attachments:
            name = attachment_filename(attachment.properties) or "?"
            issue = f"attachment of the {kind} item not kept: {name}"
            self.issues.append((account, "/".join(folder), subject, issue))
        return True

    def _add_kind(
        self,
        kind: str,
        account: str,
        folder: Sequence[str],
        message: MapiMessage,
        names: NamedProperties,
    ) -> bool:
        if kind == KIND_CONTACTS:
            return self._add_contact(account, folder, message, names)
        if kind in (KIND_CALENDAR, KIND_TASKS):
            return self._add_calendar_entry(kind, account, folder, message, names)
        if kind == KIND_NOTES:
            return self._add_note(account, folder, message)
        return self._add_other(account, folder, message, names)

    def flush(self) -> list[tuple[Path, int]]:
        """Write the items kept so far; return `(path, size)` of appended files.

        Contacts and other items are appended to their files, notes written
        as new files, and calendar files written again with the new entries
        after what they held.
        """
        sizes: list[tuple[Path, int]] = []
        if self.dry_run:
            self._appends.clear()
            self._notes.clear()
            self._calendars.clear()
            return sizes
        for path, texts in self._appends.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", newline="") as handle:
                handle.write("".join(texts))
            sizes.append((path, path.stat().st_size))
        for path, text in self._notes:
            path.parent.mkdir(parents=True, exist_ok=True)
            with atomic_path(path) as temporary:
                temporary.write_text(text, encoding="utf-8")
        for calendar in self._calendars.values():
            _write_calendar(calendar.path, calendar.entries)
        self._appends.clear()
        self._notes.clear()
        self._calendars.clear()
        return sizes

    def take_issues(self) -> list[str]:
        """Return the content lost since the last call, one line per loss."""
        texts: list[str] = []
        for _account, _folder, _subject, issue in self.issues[self._issues_taken :]:
            texts.append(issue)
        self._issues_taken = len(self.issues)
        return texts

    def close(self) -> None:
        """Write the items kept so far."""
        self.flush()

    def take_new_keys(self) -> set[str]:
        """Return the keys of the items added since the last call."""
        keys = self._new_keys
        self._new_keys = set()
        return keys

    def _is_new(self, kind: str, account: str, content: str) -> bool:
        digest = hashlib.blake2b(content.encode("utf-8"), digest_size=_DIGEST_BYTES)
        key = f"{account.lower()}:{kind}:{digest.hexdigest()}"
        if key in self.seen:
            self.duplicates += 1
            return False
        self.seen.add(key)
        self._new_keys.add(key)
        self.written[kind] = self.written.get(kind, 0) + 1
        return True

    def _add_contact(
        self,
        account: str,
        folder: Sequence[str],
        message: MapiMessage,
        names: NamedProperties,
    ) -> bool:
        card = contact_card(message, names)
        if not self._is_new(KIND_CONTACTS, account, card):
            return False
        path = self._folder_file(account, KIND_CONTACTS, folder, ".vcf")
        self._append(path, card)
        return True

    def _add_calendar_entry(
        self,
        kind: str,
        account: str,
        folder: Sequence[str],
        message: MapiMessage,
        names: NamedProperties,
    ) -> bool:
        if kind == KIND_CALENDAR:
            entry = appointment_entry(message, names)
        else:
            entry = task_entry(message, names)
        if not self._is_new(kind, account, "\n".join(entry.lines)):
            return False
        subject = message.properties.subject() or ""
        for issue in entry.issues:
            self.issues.append((account, "/".join(folder), subject, issue))
        path = self._folder_file(account, kind, folder, ".ics")
        calendar = self._calendars.setdefault(path, _Calendar(path))
        calendar.entries.append(entry)
        self.files.add(path)
        return True

    def _add_note(
        self, account: str, folder: Sequence[str], message: MapiMessage
    ) -> bool:
        properties = message.properties
        subject = (properties.subject() or "").strip()
        body = (properties.text(PR_BODY) or "").strip()
        modified = properties.time(PR_LAST_MODIFICATION_TIME)
        created = properties.time(PR_CREATION_TIME)
        lines = [f"# {subject or '(no subject)'}", ""]
        if created is not None:
            lines.append(f"Created: {created:%Y-%m-%d %H:%M} UTC  ")
        if modified is not None:
            lines.append(f"Modified: {modified:%Y-%m-%d %H:%M} UTC")
        lines.extend(["", body, ""])
        text = "\n".join(lines)
        if not self._is_new(KIND_NOTES, account, text):
            return False
        directory = self._kind_dir(account, KIND_NOTES) / _folder_name(folder)
        names = self._note_names.get(directory)
        if names is None:
            names = UniqueNames(str(directory))
            self._note_names[directory] = names
        stem = safe_filename(subject or "note", max_length=_MAX_NOTE_NAME)
        path = directory / f"{stem}.md"
        if _holds(path, text):
            # Written by a run that was stopped before it could note that.
            return True
        path = directory / names.reserve(path.name)
        self.files.add(path)
        self._notes.append((path, text))
        return True

    def _add_other(
        self,
        account: str,
        folder: Sequence[str],
        message: MapiMessage,
        names: NamedProperties,
    ) -> bool:
        properties = message.properties
        record: dict[str, object] = {
            "class": message.message_class,
            "subject": properties.subject(),
            "created": _time_text(properties.time(PR_CREATION_TIME)),
            "modified": _time_text(properties.time(PR_LAST_MODIFICATION_TIME)),
            "body": properties.text(PR_BODY),
        }
        if message.message_class.lower().startswith("ipm.distlist"):
            members: list[dict[str, str]] = []
            for name, address in distribution_list_members(message, names):
                members.append({"name": name, "address": address})
            record["members"] = members
        line = json.dumps(record, ensure_ascii=False) + "\n"
        if not self._is_new(KIND_OTHER, account, line):
            return False
        path = self._folder_file(account, KIND_OTHER, folder, ".jsonl")
        self._append(path, line)
        return True

    def _kind_dir(self, account: str, kind: str) -> Path:
        return self.root / safe_filename(account) / kind

    def _folder_file(
        self, account: str, kind: str, folder: Sequence[str], extension: str
    ) -> Path:
        return self._kind_dir(account, kind) / f"{_folder_name(folder)}{extension}"

    def _append(self, path: Path, text: str) -> None:
        self.files.add(path)
        self._appends.setdefault(path, []).append(text)


def _folder_name(folder: Sequence[str]) -> str:
    if not folder:
        return "items"
    parts: list[str] = []
    for name in folder:
        parts.append(name.strip())
    return safe_filename(" - ".join(parts))


def _time_text(moment: datetime.datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.isoformat()


def _holds(path: Path, text: str) -> bool:
    """Return whether a file has exactly this text."""
    try:
        # Text mode: on Windows the note was written with CRLF line ends.
        return path.read_text(encoding="utf-8") == text
    except (OSError, UnicodeDecodeError):
        return False


def _write_calendar(path: Path, entries: list[CalendarEntry]) -> None:
    """Write `entries` to `path`, after what is there already."""
    old_text = None
    if path.exists():
        # Read the bytes: text mode would turn the CRLF line ends into LF.
        old_text = path.read_bytes().decode("utf-8", errors="surrogateescape")
        entries = _missing_entries(old_text, entries)
        if not entries:
            return
        if _CALENDAR_END.search(old_text) is None:
            # Not a calendar any more: leave it as it is and start another file.
            logger.warning("%s: no calendar; writing a new file beside it", path)
            names = UniqueNames(str(path.parent))
            path = path.with_name(names.reserve(path.name))
            old_text = None
    new_text = calendar_document(entries)
    if old_text is not None:
        new_text = _join_calendars(old_text, new_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(path) as temporary:
        temporary.write_bytes(new_text.encode("utf-8", errors="surrogateescape"))


def _missing_entries(
    old_text: str, entries: list[CalendarEntry]
) -> list[CalendarEntry]:
    """Return the entries that are not in the file, word for word, already."""
    missing: list[CalendarEntry] = []
    for entry in entries:
        document = calendar_document([entry])
        start = document.rfind("BEGIN:VEVENT")
        if start == -1:
            start = document.rfind("BEGIN:VTODO")
        block = _CALENDAR_END.sub("", document[start:])
        if block not in old_text:
            missing.append(entry)
    return missing


def _join_calendars(old_text: str, new_text: str) -> str:
    """Return the old calendar with the components of the new one at its end."""
    last_end = len(old_text)
    for match in _CALENDAR_END.finditer(old_text):
        last_end = match.start()
    head = old_text[:last_end]
    if head and not head.endswith("\n"):
        head += "\r\n"
    marker = "BEGIN:VTIMEZONE\r\n"
    body_start = new_text.find("BEGIN:", new_text.find("PRODID:"))
    body = _CALENDAR_END.sub("", new_text[body_start:])
    kept: list[str] = []
    for block in body.split(marker):
        if not block:
            continue
        if block.startswith("TZID:"):
            tzid_line = block.split("\r\n", 1)[0]
            if tzid_line in head:
                # The time zone is in the file already: keep what follows it.
                rest = block.split("END:VTIMEZONE\r\n", 1)
                if len(rest) == 2:
                    kept.append(rest[1])
                continue
            kept.append(marker + block)
        else:
            kept.append(block)
    return head + "".join(kept) + "END:VCALENDAR\r\n"
