from __future__ import annotations

import datetime
import struct

import pytest

from helpers import bag
from helpers import binary_value
from helpers import boolean_value
from helpers import double_value
from helpers import filetime
from helpers import long_value
from helpers import named_map
from helpers import text_value
from helpers import time_value
from maildepot._calendar import CalendarEntry
from maildepot._calendar import appointment_entry
from maildepot._calendar import calendar_document
from maildepot._calendar import escape_text
from maildepot._calendar import fold_line
from maildepot._calendar import task_entry
from maildepot._mime import MapiMessage
from maildepot._named import PSETID_APPOINTMENT
from maildepot._named import PSETID_COMMON
from maildepot._named import PSETID_MEETING
from maildepot._named import PSETID_TASK
from maildepot._named import NamedProperties
from maildepot._properties import PropertyValue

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


def recurrence_blob(
    frequency: int,
    pattern_type: int,
    period: int,
    pattern: tuple[int, ...] = (),
    *,
    end_type: int = 0x2023,
    end: datetime.datetime | None = None,
    exception_flags: int = 0,
    writer_version: int = 0x3009,
) -> bytes:
    """Return a recurrence pattern from 2019-03-05 10:00, as Outlook stores one.

    `pattern` holds the pattern-specific values, `end_type` is 0x2021 (until
    `end`), 0x2022 (5 occurrences) or 0x2023 (never ends). With
    `exception_flags`, the second occurrence is changed: subject `Moved`,
    location `Room 9`, busy status free and every other override it names.
    """
    first = datetime.datetime(2019, 3, 5)
    blob = struct.pack(
        "<HHHHHIII", 0x3004, 0x3004, frequency, pattern_type, 0, 0, period, 0
    )
    for value in pattern:
        blob += struct.pack("<I", value)
    end_day = minutes(end or datetime.datetime(4500, 8, 31))
    blob += struct.pack("<III", end_type, 5, 1)
    blob += struct.pack("<I", 0)  # No deleted occurrences.
    blob += struct.pack("<I", 0)  # No changed ones listed.
    blob += struct.pack("<II", minutes(first), end_day)
    blob += struct.pack("<IIII", 0x3006, writer_version, 600, 660)
    if not exception_flags:
        return blob + struct.pack("<HI", 0, 0) + struct.pack("<I", 0)
    moved = minutes(first + datetime.timedelta(days=7)) + 600
    blob += struct.pack("<H", 1)
    blob += struct.pack("<IIIH", moved + 60, moved + 120, moved, exception_flags)
    if exception_flags & 0x0001:
        blob += struct.pack("<HH", 6, 5) + b"Moved"
    for flag in (0x0002, 0x0004, 0x0008):
        if exception_flags & flag:
            blob += struct.pack("<I", 0)
    if exception_flags & 0x0010:
        blob += struct.pack("<HH", 7, 6) + b"Room 9"
    if exception_flags & 0x0020:
        blob += struct.pack("<I", 0)  # Busy status: free.
    for flag in (0x0040, 0x0080, 0x0100):
        if exception_flags & flag:
            blob += struct.pack("<I", 0)
    blob += struct.pack("<I", 0)  # Reserved block 1.
    if writer_version >= 0x3009:
        blob += struct.pack("<I", 0)
    blob += struct.pack("<I", 0)
    blob += struct.pack("<III", moved + 60, moved + 120, moved)
    blob += struct.pack("<H", 5) + "Moved".encode("utf-16-le")
    blob += struct.pack("<H", 6) + "Room 9".encode("utf-16-le")
    blob += struct.pack("<I", 0)
    return blob + struct.pack("<I", 0)


def _rule_of(blob: bytes, **extra: PropertyValue) -> CalendarEntry:
    names = named_map(APPOINTMENT_NAMES)
    message = appointment(names, recurring=True)
    message.properties.values[0x8004] = binary_value(blob)
    for key, value in extra.items():
        message.properties.values[int(key[1:], 16)] = value
    return appointment_entry(message, names)


def _rrule(entry: CalendarEntry) -> str:
    for line in entry.lines:
        if line.startswith("RRULE:"):
            return line
    raise AssertionError(f"no rule in {entry.lines}")


@pytest.mark.parametrize(
    ("blob", "rule"),
    [
        (
            recurrence_blob(0x200A, 0x0, 2 * 1440, end_type=0x2022),
            "RRULE:FREQ=DAILY;INTERVAL=2;COUNT=5",
        ),
        (
            recurrence_blob(0x200A, 0x1, 1, (0b0111110,)),
            "RRULE:FREQ=WEEKLY;INTERVAL=1;BYDAY=MO,TU,WE,TH,FR;WKST=MO",
        ),
        (
            recurrence_blob(0x200C, 0x2, 2, (15,)),
            "RRULE:FREQ=MONTHLY;INTERVAL=2;BYMONTHDAY=15",
        ),
        (
            recurrence_blob(0x200C, 0x3, 1, (31,)),
            "RRULE:FREQ=MONTHLY;INTERVAL=1;BYMONTHDAY=-1",
        ),
        (
            recurrence_blob(0x200C, 0x4, 1, (0b0000100, 5)),
            "RRULE:FREQ=MONTHLY;INTERVAL=1;BYDAY=TU;BYSETPOS=-1",
        ),
        (
            recurrence_blob(
                0x200D,
                0x4,
                12,
                (0b0000100, 1),
                end_type=0x2021,
                end=datetime.datetime(2024, 3, 5),
            ),
            "RRULE:FREQ=YEARLY;INTERVAL=1;BYMONTH=3;BYDAY=TU;BYSETPOS=1;"
            "UNTIL=20240305T100000",
        ),
    ],
)
def test_recurrence_patterns_become_rules(blob: bytes, rule: str) -> None:
    assert _rrule(_rule_of(blob)) == rule


def test_changed_occurrence_with_every_override() -> None:
    blob = recurrence_blob(
        0x200B, 0x1, 1, (0b0000100,), exception_flags=0x01FF, writer_version=0x3008
    )

    entry = _rule_of(blob)

    second = entry.lines[entry.lines.index("END:VEVENT") + 1 :]
    assert "SUMMARY:Moved" in second
    assert "LOCATION:Room 9" in second
    assert "X-MICROSOFT-CDO-BUSYSTATUS:FREE" in second
    assert entry.issues == []


def test_recurrence_problems_are_reported() -> None:
    unknown = _rule_of(recurrence_blob(0x200B, 0x7, 1))
    names = named_map(APPOINTMENT_NAMES)
    without = appointment(names, recurring=True)
    del without.properties.values[0x8004]

    assert "pattern type 0x7 is not supported" in unknown.issues[0]
    assert appointment_entry(without, names).issues == [
        "recurring appointment without a recurrence pattern"
    ]


def test_all_day_events_use_dates() -> None:
    names = named_map(APPOINTMENT_NAMES)
    single = appointment(names, recurring=False)
    single.properties.values[0x8009] = boolean_value(True)
    zoneless = appointment(names, recurring=False)
    zoneless.properties.values[0x8009] = boolean_value(True)
    del zoneless.properties.values[0x8006]
    start = datetime.datetime(2019, 3, 5, 23, tzinfo=datetime.timezone.utc)
    zoneless.properties.values[0x8002] = time_value(filetime(start))
    zoneless.properties.values[0x8003] = time_value(filetime(start))
    series = recurrence_blob(0x200B, 0x1, 1, (0b0000100,), exception_flags=0x0011)

    one_day = appointment_entry(single, names)
    no_zone = appointment_entry(zoneless, names)
    repeated = _rule_of(series, x8009=boolean_value(True))

    assert "DTSTART;VALUE=DATE:20190305" in one_day.lines
    assert "DTEND;VALUE=DATE:20190306" in one_day.lines
    assert "DTEND;VALUE=DATE:20190306" in no_zone.lines
    assert "DTSTART;VALUE=DATE:20190305" in repeated.lines
    assert "RECURRENCE-ID;VALUE=DATE:20190312" in repeated.lines


def test_a_time_zone_without_summer_time_and_an_odd_name() -> None:
    names = named_map(APPOINTMENT_NAMES)
    zone = struct.pack("<iiiH", -180, 0, 0, 0) + b"\0" * 34
    entry = _rule_of(
        recurrence_blob(0x200A, 0x0, 1440),
        x8006=binary_value(zone),
        x8007=text_value("Istanbul; Turkey"),
    )
    nameless = _rule_of(
        recurrence_blob(0x200A, 0x0, 1440),
        x8006=binary_value(zone),
        x8007=text_value(" "),
    )

    assert entry.tzid == "Istanbul; Turkey"
    assert 'DTSTART;TZID="Istanbul; Turkey":20190305T100000' in entry.lines
    assert "TZOFFSETTO:+0300" in entry.timezone
    assert nameless.tzid == "UTC+0300"
    assert names


def test_reminder_privacy_and_busy_status() -> None:
    names = named_map(
        {
            **APPOINTMENT_NAMES,
            (PSETID_APPOINTMENT, 0x8205): 0x800A,
            (PSETID_COMMON, 0x8501): 0x800B,
            (PSETID_COMMON, 0x8503): 0x800C,
            (PSETID_COMMON, 0x8506): 0x800D,
        }
    )
    message = appointment(names, recurring=False)
    day = datetime.datetime(2019, 1, 1, tzinfo=datetime.timezone.utc)
    message.properties.values.update(
        {
            0x800A: long_value(0),
            0x800B: long_value(15),
            0x800C: boolean_value(True),
            0x800D: boolean_value(True),
            0x3007: time_value(filetime(day)),
        }
    )

    lines = appointment_entry(message, names).lines

    assert "TRANSP:TRANSPARENT" in lines
    assert "CLASS:PRIVATE" in lines
    assert "TRIGGER:-PT15M" in lines
    assert "CREATED:20190101T000000Z" in lines
    assert "DTSTAMP:20190101T000000Z" in lines


def test_task_start_completion_and_unknown_status() -> None:
    names = named_map(
        {
            (PSETID_TASK, 0x8101): 0x8001,
            (PSETID_TASK, 0x8104): 0x8002,
            (PSETID_TASK, 0x810F): 0x8003,
        }
    )
    day = datetime.datetime(2019, 4, 1, tzinfo=datetime.timezone.utc)
    message = MapiMessage(
        properties=bag(
            {
                PR_SUBJECT: text_value("Plan trip"),
                0x8001: long_value(3),
                0x8002: time_value(filetime(day)),
                0x8003: time_value(filetime(day)),
            }
        )
    )

    lines = task_entry(message, names).lines

    assert "DTSTART;VALUE=DATE:20190401" in lines
    assert "COMPLETED:20190401T000000Z" in lines
    assert not [line for line in lines if line.startswith("STATUS:")]
