from __future__ import annotations

import json
from pathlib import Path

import pytest

from helpers import bag
from helpers import named_map
from helpers import text_value
from maildepot import ITEM_KINDS
from maildepot import ConfigError
from maildepot import MapiMessage
from maildepot import parse_item_kinds
from maildepot._items import ItemWriter
from maildepot._items import item_kind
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
