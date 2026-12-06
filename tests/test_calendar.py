from __future__ import annotations

import datetime
import struct

from helpers import bag
from helpers import binary_value
from helpers import boolean_value
from helpers import double_value
from helpers import filetime
from helpers import long_value
from helpers import named_map
from helpers import text_value
from helpers import time_value
from maildepot import MapiMessage
from maildepot._calendar import appointment_entry
from maildepot._calendar import calendar_document
from maildepot._calendar import escape_text
from maildepot._calendar import fold_line
from maildepot._calendar import task_entry
from maildepot._named import PSETID_APPOINTMENT
from maildepot._named import PSETID_MEETING
from maildepot._named import PSETID_TASK
from maildepot._named import NamedProperties

PR_SUBJECT = 0x0037
PR_BODY = 0x1000
PR_IMPORTANCE = 0x0017

MINUTE = datetime.timedelta(minutes=1)
EPOCH_1601 = datetime.datetime(1601, 1, 1)

APPOINTMENT_NAMES = {
    (PSETID_APPOINTMENT, 0x8208): 0x8001,  # Location.
    (PSETID_APPOINTMENT, 0x820D): 0x8002,  # Start.
    (PSETID_APPOINTMENT, 0x820E): 0x8003,  # End.
    (PSETID_APPOINTMENT, 0x8216): 0x8004,  # Recurrence.
    (PSETID_APPOINTMENT, 0x8223): 0x8005,  # Recurring.
    (PSETID_APPOINTMENT, 0x8233): 0x8006,  # Time zone.
    (PSETID_APPOINTMENT, 0x8234): 0x8007,  # Time zone name.
    (PSETID_MEETING, 0x23): 0x8008,  # Global object id.
    (PSETID_APPOINTMENT, 0x8215): 0x8009,  # All day.
}


def minutes(moment: datetime.datetime) -> int:
    """Return a local time in minutes since 1601, as recurrence blobs store it."""
    return (moment - EPOCH_1601) // MINUTE


def berlin_time_zone() -> bytes:
    """A PidLidTimeZoneStruct: UTC+1, summer time from the last Sunday of March."""
    standard = struct.pack("<8H", 0, 10, 0, 5, 3, 0, 0, 0)
    daylight = struct.pack("<8H", 0, 3, 0, 5, 2, 0, 0, 0)
    return struct.pack("<iiiH", -60, 0, -60, 0) + standard + b"\0\0" + daylight


def weekly_blob(*, writer_version: int = 0x3008) -> bytes:
    """A weekly series on Tuesdays at 10:00 for 10 weeks, from 2019-03-05.

    The second occurrence is deleted; the third moves to 14:00 with a new
    subject.
    """
    first = datetime.datetime(2019, 3, 5)
    deleted_day = minutes(first + datetime.timedelta(days=7))
    moved_day = minutes(first + datetime.timedelta(days=14))
    blob = struct.pack("<HHHHHIII", 0x3004, 0x3004, 0x200B, 0x1, 0, 0, 1, 0)
    blob += struct.pack("<IIII", 1 << 2, 0x2022, 10, 1)
    blob += struct.pack("<III", 2, deleted_day, moved_day)
    blob += struct.pack("<II", 1, moved_day)
    blob += struct.pack("<II", minutes(first), minutes(first) + 70 * 1440)
    blob += struct.pack("<IIII", 0x3006, writer_version, 600, 660)
    subject = "Moved review"
    blob += struct.pack("<H", 1)
    blob += struct.pack(
        "<IIIH", moved_day + 840, moved_day + 900, moved_day + 600, 0x0001
    )
    blob += struct.pack("<HH", len(subject) + 1, len(subject)) + subject.encode()
    blob += struct.pack("<I", 0)
    if writer_version >= 0x3009:
        blob += struct.pack("<I", 0)
    blob += struct.pack("<I", 0)
    blob += struct.pack("<III", moved_day + 840, moved_day + 900, moved_day + 600)
    blob += struct.pack("<H", len(subject)) + subject.encode("utf-16-le")
    blob += struct.pack("<I", 0)
    return blob + struct.pack("<I", 0)


def appointment(names: NamedProperties, *, recurring: bool) -> MapiMessage:
    start = datetime.datetime(2019, 3, 5, 9, tzinfo=datetime.timezone.utc)
    values = {
        0x001A: text_value("IPM.Appointment"),
        PR_SUBJECT: text_value("Weekly review"),
        PR_BODY: text_value("Bring the numbers; all of them."),
        names.get(PSETID_APPOINTMENT, 0x8208) or 0: text_value("Room 4"),
        names.get(PSETID_APPOINTMENT, 0x820D) or 0: time_value(filetime(start)),
        names.get(PSETID_APPOINTMENT, 0x820E)
        or 0: time_value(filetime(start + 60 * MINUTE)),
        names.get(PSETID_APPOINTMENT, 0x8223) or 0: boolean_value(recurring),
        names.get(PSETID_APPOINTMENT, 0x8233) or 0: binary_value(berlin_time_zone()),
        names.get(PSETID_APPOINTMENT, 0x8234) or 0: text_value("Berlin"),
        names.get(PSETID_MEETING, 0x23) or 0: binary_value(b"\x04\x00\xab"),
    }
    if recurring:
        blob_id = names.get(PSETID_APPOINTMENT, 0x8216) or 0
        values[blob_id] = binary_value(weekly_blob())
    return MapiMessage(properties=bag(values))


def test_single_appointment_is_written_in_utc() -> None:
    names = named_map(APPOINTMENT_NAMES)

    entry = appointment_entry(appointment(names, recurring=False), names)

    assert entry.uid == "0400AB"
    assert "DTSTART:20190305T090000Z" in entry.lines
    assert "DTEND:20190305T100000Z" in entry.lines
    assert "SUMMARY:Weekly review" in entry.lines
    assert "LOCATION:Room 4" in entry.lines
    assert "DESCRIPTION:Bring the numbers\\; all of them." in entry.lines
    assert entry.tzid is None


def test_recurring_appointment_gets_rule_exdate_and_changed_occurrence() -> None:
    names = named_map(APPOINTMENT_NAMES)

    entry = appointment_entry(appointment(names, recurring=True), names)

    assert entry.tzid == "Berlin"
    assert "DTSTART;TZID=Berlin:20190305T100000" in entry.lines
    rules = [line for line in entry.lines if line.startswith("RRULE:")]
    assert rules == ["RRULE:FREQ=WEEKLY;INTERVAL=1;BYDAY=TU;WKST=MO;COUNT=10"]
    assert "EXDATE;TZID=Berlin:20190312T100000" in entry.lines
    assert "RECURRENCE-ID;TZID=Berlin:20190319T100000" in entry.lines
    assert "DTSTART;TZID=Berlin:20190319T140000" in entry.lines
    assert "SUMMARY:Moved review" in entry.lines
    assert entry.lines.count("BEGIN:VEVENT") == 2
    assert "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU" in entry.timezone
    assert "TZOFFSETTO:+0200" in entry.timezone


def test_changed_occurrence_keeps_the_series_location() -> None:
    names = named_map(APPOINTMENT_NAMES)

    entry = appointment_entry(appointment(names, recurring=True), names)

    second = entry.lines[entry.lines.index("END:VEVENT") + 1 :]
    assert "LOCATION:Room 4" in second


def test_damaged_recurrence_is_reported_not_raised() -> None:
    names = named_map(APPOINTMENT_NAMES)
    message = appointment(names, recurring=True)
    blob_id = names.get(PSETID_APPOINTMENT, 0x8216) or 0
    message.properties.values[blob_id] = binary_value(b"\x04\x30")

    entry = appointment_entry(message, names)

    assert entry.issues
    assert "DTSTART:20190305T090000Z" in entry.lines


def test_task_has_dates_status_and_priority() -> None:
    names = named_map(
        {
            (PSETID_TASK, 0x8101): 0x8001,
            (PSETID_TASK, 0x8102): 0x8002,
            (PSETID_TASK, 0x8105): 0x8003,
        }
    )
    due = datetime.datetime(2019, 4, 1, tzinfo=datetime.timezone.utc)
    message = MapiMessage(
        properties=bag(
            {
                PR_SUBJECT: text_value("File taxes"),
                PR_IMPORTANCE: long_value(2),
                0x8001: long_value(1),
                0x8002: double_value(0.5),
                0x8003: time_value(filetime(due)),
            }
        )
    )

    entry = task_entry(message, names)

    assert entry.lines[0] == "BEGIN:VTODO"
    assert "SUMMARY:File taxes" in entry.lines
    assert "DUE;VALUE=DATE:20190401" in entry.lines
    assert "STATUS:IN-PROCESS" in entry.lines
    assert "PERCENT-COMPLETE:50" in entry.lines
    assert "PRIORITY:1" in entry.lines


def test_calendar_document_lists_each_time_zone_once() -> None:
    names = named_map(APPOINTMENT_NAMES)
    first = appointment_entry(appointment(names, recurring=True), names)
    second = appointment_entry(appointment(names, recurring=True), names)

    document = calendar_document([first, second])

    assert document.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
    assert document.endswith("END:VCALENDAR\r\n")
    assert document.count("BEGIN:VTIMEZONE") == 1
    assert document.count("BEGIN:VEVENT") == 4


def test_fold_line_keeps_lines_within_75_bytes() -> None:
    line = "SUMMARY:" + "ğ" * 60

    folded = fold_line(line).split("\r\n")

    for piece in folded:
        assert len(piece.encode("utf-8")) <= 75
    assert "".join(piece.removeprefix(" ") for piece in folded) == line


def test_escape_text_escapes_separators_and_line_ends() -> None:
    assert escape_text("a;b,c\\d\r\ne") == "a\\;b\\,c\\\\d\\ne"


def test_meeting_lists_organizer_and_attendees() -> None:
    names = named_map(APPOINTMENT_NAMES)
    message = appointment(names, recurring=False)
    message.properties.values[0x0042] = text_value("Ali Veli")
    message.properties.values[0x5D02] = text_value("ali@acme.com")
    message.recipients = [
        bag({0x3001: text_value("Ali Veli"), 0x39FE: text_value("ali@acme.com")}),
        bag(
            {
                0x3001: text_value("Ayşe, Sales"),
                0x39FE: text_value("ayse@acme.com"),
                0x0C15: long_value(2),
            }
        ),
        bag({0x3001: text_value("No address")}),
    ]

    entry = appointment_entry(message, names)

    assert "ORGANIZER;CN=Ali Veli:mailto:ali@acme.com" in entry.lines
    assert (
        'ATTENDEE;ROLE=OPT-PARTICIPANT;CN="Ayşe, Sales":mailto:ayse@acme.com'
        in entry.lines
    )
    assert len([line for line in entry.lines if line.startswith("ATTENDEE")]) == 1
