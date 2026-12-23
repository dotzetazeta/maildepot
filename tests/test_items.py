from __future__ import annotations

import datetime
import json
from pathlib import Path

import pytest

from helpers import bag
from helpers import binary_value
from helpers import filetime
from helpers import named_map
from helpers import text_value
from helpers import time_value
from maildepot._exceptions import ConfigError
from maildepot._merge.items import ITEM_KINDS
from maildepot._merge.items import ItemWriter
from maildepot._merge.items import item_kind
from maildepot._merge.items import parse_item_kinds
from maildepot._mime import MapiMessage
from test_calendar import APPOINTMENT_NAMES
from test_calendar import appointment


def item(message_class: str, subject: str, body: str = "") -> MapiMessage:
    values = {0x001A: text_value(message_class), 0x0037: text_value(subject)}
    if body:
        values[0x1000] = text_value(body)
    return MapiMessage(properties=bag(values))


def test_item_kind_follows_the_message_class() -> None:
    assert item_kind("IPM.Contact") == "contacts"
    assert item_kind("IPM.Appointment.Occurrence") == "calendar"
    assert item_kind("IPM.Task") == "tasks"
    assert item_kind("IPM.StickyNote") == "notes"
    assert item_kind("IPM.DistList") == "other"
    assert item_kind("IPM.ContactX") == "other"


def test_parse_item_kinds_accepts_lists_and_all() -> None:
    assert parse_item_kinds("contacts, calendar") == {"contacts", "calendar"}
    assert parse_item_kinds("all") == set(ITEM_KINDS)
    with pytest.raises(ConfigError):
        parse_item_kinds("contacts,photos")


def test_item_writer_writes_each_kind_once(tmp_path: Path) -> None:
    writer = ItemWriter(tmp_path, ITEM_KINDS)
    names = named_map({})
    contact = item("IPM.Contact", "Ayşe")

    assert writer.add("ali@acme.com", ("Contacts",), contact, names)
    assert not writer.add("ali@acme.com", ("Contacts",), contact, names)
    assert writer.add("ali@acme.com", ("Notes",), item("IPM.StickyNote", "Call"), names)
    assert writer.add("ali@acme.com", ("Lists",), item("IPM.DistList", "Team"), names)
    writer.close()

    root = tmp_path / "_items" / "ali@acme.com"
    assert (root / "contacts" / "Contacts.vcf").read_bytes().count(b"BEGIN:VCARD") == 1
    assert len(list((root / "notes").iterdir())) == 1
    record = json.loads((root / "other" / "Lists.jsonl").read_text("utf-8"))
    assert record["class"] == "IPM.DistList"
    assert record["members"] == []
    assert writer.written == {"contacts": 1, "notes": 1, "other": 1}
    assert writer.duplicates == 1


def test_item_writer_skips_kinds_not_asked_for(tmp_path: Path) -> None:
    writer = ItemWriter(tmp_path, {"contacts"})

    added = writer.add("a", ("Tasks",), item("IPM.Task", "x"), named_map({}))

    assert not added
    assert writer.written == {}


def test_calendar_files_grow_across_flushes(tmp_path: Path) -> None:
    names = named_map(APPOINTMENT_NAMES)
    first = ItemWriter(tmp_path, {"calendar"})
    first.add("a", ("Calendar",), appointment(names, recurring=True), names)
    first.close()
    second = ItemWriter(tmp_path, {"calendar"})
    message = appointment(names, recurring=False)
    message.properties.values[0x8008] = text_value("other id")
    second.add("a", ("Calendar",), message, names)
    second.close()

    data = (tmp_path / "_items" / "a" / "calendar" / "Calendar.ics").read_bytes()
    assert data.count(b"BEGIN:VCALENDAR") == 1
    assert data.count(b"BEGIN:VTIMEZONE") == 1
    assert data.count(b"BEGIN:VEVENT") == 3
    assert data.endswith(b"END:VCALENDAR\r\n")
    assert b"\r\n" in data


def test_dry_run_writes_no_items(tmp_path: Path) -> None:
    writer = ItemWriter(tmp_path, ITEM_KINDS, dry_run=True)

    writer.add("a", ("Contacts",), item("IPM.Contact", "x"), named_map({}))
    writer.close()

    assert writer.written == {"contacts": 1}
    assert not (tmp_path / "_items").exists()


def test_tasks_notes_and_their_issues(tmp_path: Path) -> None:
    writer = ItemWriter(tmp_path, ITEM_KINDS)
    names = named_map(APPOINTMENT_NAMES)
    task = item("IPM.Task", "Pay rent")
    day = time_value(
        filetime(datetime.datetime(2019, 3, 5, tzinfo=datetime.timezone.utc))
    )
    note = item("IPM.StickyNote", "", "Call the bank")
    note.properties.values.update({0x3007: day, 0x3008: day})
    second_note = item("IPM.StickyNote", "", "Call the school")
    broken = appointment(names, recurring=True)
    broken.properties.values[0x8004] = binary_value(b"\x04\x30")

    assert writer.add("a", (), task, names)
    assert not writer.add("a", (), task, names)
    assert writer.add("a", (" Notes ", "Home"), note, names)
    assert writer.add("a", (" Notes ", "Home"), second_note, names)
    assert writer.add("a", ("Calendar",), broken, names)
    writer.close()

    root = tmp_path / "_items" / "a"
    assert (root / "tasks" / "items.ics").is_file()
    notes = sorted(path.name for path in (root / "notes" / "Notes - Home").iterdir())
    assert notes == ["note-01.md", "note.md"]
    text = (root / "notes" / "Notes - Home" / "note.md").read_text("utf-8")
    assert text.startswith("# (no subject)\n\nCreated: 2019-03-05 00:00 UTC")
    assert writer.issues[0][3].startswith("recurrence pattern not understood")


def test_a_calendar_file_without_an_end_is_left_alone(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    names = named_map(APPOINTMENT_NAMES)
    path = tmp_path / "_items" / "a" / "calendar" / "Calendar.ics"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\n")
    writer = ItemWriter(tmp_path, {"calendar"})

    writer.add("a", ("Calendar",), appointment(names, recurring=False), names)
    writer.close()

    assert path.read_bytes() == b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\n"
    data = path.with_name("Calendar-01.ics").read_bytes()
    assert data.count(b"BEGIN:VCALENDAR") == 1
    assert data.endswith(b"END:VCALENDAR\r\n")
    assert "no calendar" in caplog.text


def test_parse_item_kinds_skips_empty_names() -> None:
    assert parse_item_kinds("contacts,,") == {"contacts"}
