"""Turn Outlook appointments and tasks into iCalendar (RFC 5545).

An appointment becomes a `VEVENT`, a task a `VTODO`. A recurring appointment
keeps its rule: the recurrence pattern of [MS-OXOCAL] 2.2.1.44 becomes an
`RRULE`, its deleted occurrences `EXDATE`s and its changed occurrences extra
`VEVENT`s with a `RECURRENCE-ID`. Such an appointment is written in its own
time zone, which Outlook stores beside it, so that a weekly meeting at 8:00
stays at 8:00 across daylight saving time.
"""

from __future__ import annotations

import datetime
import hashlib
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field

from maildepot._outlook.email import MapiMessage
from maildepot._outlook.named_properties import PSETID_APPOINTMENT
from maildepot._outlook.named_properties import PSETID_COMMON
from maildepot._outlook.named_properties import PSETID_MEETING
from maildepot._outlook.named_properties import PSETID_TASK
from maildepot._outlook.named_properties import NamedProperties
from maildepot._outlook.named_properties import NamedValues
from maildepot._outlook.properties import PR_BODY
from maildepot._outlook.properties import PR_CREATION_TIME
from maildepot._outlook.properties import PR_DISPLAY_NAME
from maildepot._outlook.properties import PR_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_IMPORTANCE
from maildepot._outlook.properties import PR_LAST_MODIFICATION_TIME
from maildepot._outlook.properties import PR_RECIPIENT_TYPE
from maildepot._outlook.properties import PR_SENT_REPRESENTING_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_SENT_REPRESENTING_NAME
from maildepot._outlook.properties import PR_SENT_REPRESENTING_SMTP_ADDRESS
from maildepot._outlook.properties import PR_SMTP_ADDRESS
from maildepot._outlook.properties import PropertyBag

__all__ = [
    "CalendarEntry",
    "appointment_entry",
    "calendar_document",
    "escape_text",
    "fold_line",
    "task_entry",
]

_EPOCH_1601 = datetime.datetime(1601, 1, 1)
_UTC_FORMAT = "%Y%m%dT%H%M%SZ"
_LOCAL_FORMAT = "%Y%m%dT%H%M%S"
_DATE_FORMAT = "%Y%m%d"
_PRODUCT_ID = "-//maildepot//maildepot//EN"
_PR_SEARCH_KEY = 0x300B

# PSETID_Appointment.
_LID_BUSY_STATUS = 0x8205
_LID_LOCATION = 0x8208
_LID_START_WHOLE = 0x820D
_LID_END_WHOLE = 0x820E
_LID_SUB_TYPE = 0x8215
_LID_RECURRENCE = 0x8216
_LID_RECURRING = 0x8223
_LID_TIME_ZONE_STRUCT = 0x8233
_LID_TIME_ZONE_DESCRIPTION = 0x8234
# PSETID_Meeting.
_LID_CLEAN_GLOBAL_OBJECT_ID = 0x23
# PSETID_Common.
_LID_REMINDER_DELTA = 0x8501
_LID_REMINDER_SET = 0x8503
_LID_PRIVATE = 0x8506
# PSETID_Task.
_LID_TASK_STATUS = 0x8101
_LID_PERCENT_COMPLETE = 0x8102
_LID_TASK_START = 0x8104
_LID_TASK_DUE = 0x8105
_LID_TASK_COMPLETED = 0x810F

_BUSY_STATUS = {0: "FREE", 1: "TENTATIVE", 2: "BUSY", 3: "OOF"}
_TASK_STATUS = {0: "NEEDS-ACTION", 1: "IN-PROCESS", 2: "COMPLETED", 4: "CANCELLED"}
_PRIORITY = {0: 9, 1: 5, 2: 1}
# Recipient types: required and optional attendees, and resources such as rooms.
_ATTENDEE_ROLES = {1: "REQ-PARTICIPANT", 2: "OPT-PARTICIPANT", 3: "NON-PARTICIPANT"}
_DAY_NAMES = ("SU", "MO", "TU", "WE", "TH", "FR", "SA")

_FREQUENCY_DAILY = 0x200A
_FREQUENCY_WEEKLY = 0x200B
_FREQUENCY_MONTHLY = 0x200C
_FREQUENCY_YEARLY = 0x200D
_PATTERN_DAY = 0x0
_PATTERN_WEEK = 0x1
_PATTERN_MONTH = 0x2
_PATTERN_MONTH_END = 0x3
_PATTERN_MONTH_NTH = 0x4
_END_AFTER_DATE = 0x2021
_END_AFTER_COUNT = 0x2022
_MINUTES_PER_DAY = 1440
_LAST_WEEK = 5
_OVERRIDE_SUBJECT = 0x0001
_OVERRIDE_MEETING_TYPE = 0x0002
_OVERRIDE_REMINDER_DELTA = 0x0004
_OVERRIDE_REMINDER = 0x0008
_OVERRIDE_LOCATION = 0x0010
_OVERRIDE_BUSY_STATUS = 0x0020
_OVERRIDE_ATTACHMENT = 0x0040
_OVERRIDE_SUB_TYPE = 0x0080
_OVERRIDE_COLOR = 0x0100
_WRITER_WITH_HIGHLIGHT = 0x3009


@dataclass
class CalendarEntry:
    """One `VEVENT` or `VTODO` with what it needs from the calendar.

    `lines` are the content lines of the components, unfolded. `timezone`
    holds the `VTIMEZONE` lines the components refer to, and `tzid` its id.
    `issues` lists what could not be converted.
    """

    uid: str
    lines: list[str]
    tzid: str | None = None
    timezone: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)


def appointment_entry(message: MapiMessage, names: NamedProperties) -> CalendarEntry:
    """Return the `VEVENT` lines of an Outlook appointment."""
    properties = message.properties
    named = NamedValues(properties, names)
    start = named.time(PSETID_APPOINTMENT, _LID_START_WHOLE)
    end = named.time(PSETID_APPOINTMENT, _LID_END_WHOLE)
    all_day = bool(named.integer(PSETID_APPOINTMENT, _LID_SUB_TYPE))
    zone = _TimeZone.parse(
        named.binary(PSETID_APPOINTMENT, _LID_TIME_ZONE_STRUCT),
        named.text(PSETID_APPOINTMENT, _LID_TIME_ZONE_DESCRIPTION),
    )
    uid = _uid(message, named)
    entry = CalendarEntry(uid=uid, lines=[])
    event = ["BEGIN:VEVENT", f"UID:{uid}"]
    event.extend(_stamp_lines(properties))
    recurrence = None
    if named.integer(PSETID_APPOINTMENT, _LID_RECURRING):
        blob = named.binary(PSETID_APPOINTMENT, _LID_RECURRENCE)
        recurrence = _parse_recurrence(blob, entry.issues)
    if recurrence is not None and zone is not None:
        entry.tzid = zone.tzid
        entry.timezone = zone.lines()
        event.extend(_recurring_times(recurrence, zone, all_day))
    else:
        event.extend(_single_times(start, end, all_day, zone))
    event.extend(_appointment_details(properties, named))
    event.extend(_people_lines(message))
    event.append("END:VEVENT")
    entry.lines.extend(event)
    if recurrence is not None and zone is not None:
        base = _Occurrence(
            properties.subject(),
            named.text(PSETID_APPOINTMENT, _LID_LOCATION),
        )
        entry.lines.extend(
            _exception_events(uid, recurrence, zone, all_day=all_day, base=base)
        )
    return entry


def task_entry(message: MapiMessage, names: NamedProperties) -> CalendarEntry:
    """Return the `VTODO` lines of an Outlook task."""
    properties = message.properties
    named = NamedValues(properties, names)
    uid = _uid(message, named)
    lines = ["BEGIN:VTODO", f"UID:{uid}"]
    lines.extend(_stamp_lines(properties))
    _add_text(lines, "SUMMARY", properties.subject())
    _add_text(lines, "DESCRIPTION", properties.text(PR_BODY))
    start = named.time(PSETID_TASK, _LID_TASK_START)
    if start is not None:
        lines.append(f"DTSTART;VALUE=DATE:{start.strftime(_DATE_FORMAT)}")
    due = named.time(PSETID_TASK, _LID_TASK_DUE)
    if due is not None:
        lines.append(f"DUE;VALUE=DATE:{due.strftime(_DATE_FORMAT)}")
    completed = named.time(PSETID_TASK, _LID_TASK_COMPLETED)
    if completed is not None:
        lines.append(f"COMPLETED:{completed.strftime(_UTC_FORMAT)}")
    status = _TASK_STATUS.get(named.integer(PSETID_TASK, _LID_TASK_STATUS) or 0)
    if status is not None:
        lines.append(f"STATUS:{status}")
    percent = named.double(PSETID_TASK, _LID_PERCENT_COMPLETE)
    if percent is not None:
        lines.append(f"PERCENT-COMPLETE:{round(percent * 100)}")
    importance = properties.integer(PR_IMPORTANCE)
    if importance in _PRIORITY:
        lines.append(f"PRIORITY:{_PRIORITY[importance]}")
    lines.append("END:VTODO")
    return CalendarEntry(uid=uid, lines=lines)


def calendar_document(entries: Sequence[CalendarEntry]) -> str:
    """Return a whole `VCALENDAR` with `entries` and their time zones."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{_PRODUCT_ID}"]
    seen: set[str] = set()
    for entry in entries:
        if entry.tzid is None or entry.tzid in seen:
            continue
        seen.add(entry.tzid)
        lines.extend(entry.timezone)
    for entry in entries:
        lines.extend(entry.lines)
    lines.append("END:VCALENDAR")
    folded: list[str] = []
    for line in lines:
        folded.append(fold_line(line))
    return "\r\n".join(folded) + "\r\n"


def escape_text(text: str) -> str:
    """Escape a TEXT value of iCalendar or vCard."""
    escaped = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return escaped.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def fold_line(line: str) -> str:
    """Fold a content line into pieces of at most 75 bytes (RFC 5545 3.1)."""
    pieces: list[str] = []
    current = ""
    size = 0
    limit = 75
    for character in line:
        width = len(character.encode("utf-8"))
        if size + width > limit:
            pieces.append(current)
            current = " "
            size = 1
            limit = 75
        current += character
        size += width
    pieces.append(current)
    return "\r\n".join(pieces)


@dataclass(frozen=True)
class _Exception:
    """A changed occurrence of a recurring appointment."""

    start: int
    end: int
    original_start: int
    subject: str | None = None
    location: str | None = None
    busy_status: int | None = None


@dataclass
class _Recurrence:
    """The parts of an appointment recurrence pattern that iCalendar needs.

    Dates are minutes since 1601-01-01 in the appointment's own time zone.
    """

    frequency: int
    pattern_type: int
    period: int
    pattern_value: int
    week_of_month: int
    end_type: int
    occurrences: int
    first_weekday: int
    deleted: list[int]
    start_date: int
    end_date: int
    start_offset: int
    end_offset: int
    exceptions: list[_Exception]


class _Reader:
    """Read little-endian values from a byte string, front to back."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.offset = 0

    def u16(self) -> int:
        value = int(struct.unpack_from("<H", self.data, self.offset)[0])
        self.offset += 2
        return value

    def u32(self) -> int:
        value = int(struct.unpack_from("<I", self.data, self.offset)[0])
        self.offset += 4
        return value

    def skip(self, size: int) -> None:
        if self.offset + size > len(self.data):
            raise struct.error("recurrence data ends early")
        self.offset += size

    def raw(self, size: int) -> bytes:
        if self.offset + size > len(self.data):
            raise struct.error("recurrence data ends early")
        value = self.data[self.offset : self.offset + size]
        self.offset += size
        return value


def _parse_recurrence(blob: bytes | None, issues: list[str]) -> _Recurrence | None:
    if not blob:
        issues.append("recurring appointment without a recurrence pattern")
        return None
    try:
        return _read_recurrence(_Reader(blob))
    except (struct.error, ValueError, UnicodeDecodeError) as exc:
        issues.append(f"recurrence pattern not understood: {exc}")
        return None


def _read_recurrence(reader: _Reader) -> _Recurrence:
    reader.skip(4)  # Reader and writer version.
    frequency = reader.u16()
    pattern_type = reader.u16()
    reader.skip(2)  # Calendar type: Gregorian is assumed.
    reader.skip(4)  # First date and time, derived from the start.
    period = reader.u32()
    reader.skip(4)  # Sliding flag, only for tasks.
    pattern_value = 0
    week_of_month = 0
    if pattern_type in (_PATTERN_WEEK, _PATTERN_MONTH, _PATTERN_MONTH_END):
        pattern_value = reader.u32()
    elif pattern_type == _PATTERN_MONTH_NTH:
        pattern_value = reader.u32()
        week_of_month = reader.u32()
    elif pattern_type != _PATTERN_DAY:
        raise ValueError(f"pattern type {pattern_type:#x} is not supported")
    end_type = reader.u32()
    occurrences = reader.u32()
    first_weekday = reader.u32()
    deleted = _read_dates(reader)
    _read_dates(reader)  # Modified dates; the exceptions give more.
    start_date = reader.u32()
    end_date = reader.u32()
    reader.skip(4)  # Reader version 2.
    writer_version = reader.u32()
    start_offset = reader.u32()
    end_offset = reader.u32()
    exceptions = _read_exceptions(reader, writer_version)
    return _Recurrence(
        frequency=frequency,
        pattern_type=pattern_type,
        period=period,
        pattern_value=pattern_value,
        week_of_month=week_of_month,
        end_type=end_type,
        occurrences=occurrences,
        first_weekday=first_weekday,
        deleted=deleted,
        start_date=start_date,
        end_date=end_date,
        start_offset=start_offset,
        end_offset=end_offset,
        exceptions=exceptions,
    )


def _read_dates(reader: _Reader) -> list[int]:
    count = reader.u32()
    dates: list[int] = []
    for _ in range(count):
        dates.append(reader.u32())
    return dates


def _read_exceptions(reader: _Reader, writer_version: int) -> list[_Exception]:
    count = reader.u16()
    infos: list[tuple[_Exception, int]] = []
    for _ in range(count):
        infos.append(_read_exception_info(reader))
    reader.skip(reader.u32())  # Reserved block 1.
    exceptions: list[_Exception] = []
    for exception, flags in infos:
        exceptions.append(_read_extended(reader, exception, flags, writer_version))
    return exceptions


def _read_exception_info(reader: _Reader) -> tuple[_Exception, int]:
    start = reader.u32()
    end = reader.u32()
    original_start = reader.u32()
    flags = reader.u16()
    subject = None
    location = None
    busy_status = None
    if flags & _OVERRIDE_SUBJECT:
        reader.skip(2)
        subject = reader.raw(reader.u16()).decode("cp1252", errors="replace")
    if flags & _OVERRIDE_MEETING_TYPE:
        reader.skip(4)
    if flags & _OVERRIDE_REMINDER_DELTA:
        reader.skip(4)
    if flags & _OVERRIDE_REMINDER:
        reader.skip(4)
    if flags & _OVERRIDE_LOCATION:
        reader.skip(2)
        location = reader.raw(reader.u16()).decode("cp1252", errors="replace")
    if flags & _OVERRIDE_BUSY_STATUS:
        busy_status = reader.u32()
    for flag in (_OVERRIDE_ATTACHMENT, _OVERRIDE_SUB_TYPE, _OVERRIDE_COLOR):
        if flags & flag:
            reader.skip(4)
    exception = _Exception(start, end, original_start, subject, location, busy_status)
    return exception, flags


def _read_extended(
    reader: _Reader, exception: _Exception, flags: int, writer_version: int
) -> _Exception:
    """Read the extended exception, which holds the subject and place in Unicode."""
    if writer_version >= _WRITER_WITH_HIGHLIGHT:
        reader.skip(reader.u32())
    reader.skip(reader.u32())  # Reserved block EE1.
    if not flags & (_OVERRIDE_SUBJECT | _OVERRIDE_LOCATION):
        return exception
    reader.skip(12)  # Start, end and original start again.
    subject = exception.subject
    location = exception.location
    if flags & _OVERRIDE_SUBJECT:
        subject = reader.raw(2 * reader.u16()).decode("utf-16-le")
    if flags & _OVERRIDE_LOCATION:
        location = reader.raw(2 * reader.u16()).decode("utf-16-le")
    reader.skip(reader.u32())  # Reserved block EE2.
    return _Exception(
        exception.start,
        exception.end,
        exception.original_start,
        subject,
        location,
        exception.busy_status,
    )


class _TimeZone:
    """A time zone as Outlook stores it: a bias and two yearly rules."""

    def __init__(
        self,
        tzid: str,
        bias: int,
        standard: tuple[int, int, int, int, int],
        daylight: tuple[int, int, int, int, int] | None,
    ) -> None:
        self.tzid = tzid
        self.bias = bias
        self.standard = standard
        self.daylight = daylight

    @classmethod
    def parse(cls, data: bytes | None, description: str | None) -> _TimeZone | None:
        """Read a PidLidTimeZoneStruct; `None` if there is none."""
        if data is None or len(data) < 48:
            return None
        bias, standard_bias, daylight_bias = struct.unpack_from("<iii", data, 0)
        standard_date = struct.unpack_from("<8H", data, 14)
        daylight_date = struct.unpack_from("<8H", data, 32)
        standard = (
            -(bias + standard_bias),
            standard_date[1],
            standard_date[3],
            standard_date[2],
            standard_date[4] * 60 + standard_date[5],
        )
        daylight = None
        if daylight_date[1]:
            daylight = (
                -(bias + daylight_bias),
                daylight_date[1],
                daylight_date[3],
                daylight_date[2],
                daylight_date[4] * 60 + daylight_date[5],
            )
        tzid = (description or "").strip() or _offset_name(-bias)
        return cls(tzid, bias, standard, daylight)

    def lines(self) -> list[str]:
        """Return the `VTIMEZONE` component of this time zone."""
        lines = ["BEGIN:VTIMEZONE", f"TZID:{escape_text(self.tzid)}"]
        if self.daylight is None:
            offset = _offset_text(self.standard[0])
            lines.extend(
                [
                    "BEGIN:STANDARD",
                    "DTSTART:16010101T000000",
                    f"TZOFFSETFROM:{offset}",
                    f"TZOFFSETTO:{offset}",
                    "END:STANDARD",
                ]
            )
        else:
            lines.extend(_transition("STANDARD", self.standard, self.daylight[0]))
            lines.extend(_transition("DAYLIGHT", self.daylight, self.standard[0]))
        lines.append("END:VTIMEZONE")
        return lines


def _transition(
    kind: str, rule: tuple[int, int, int, int, int], offset_from: int
) -> list[str]:
    offset_to, month, week, weekday, minutes = rule
    position = "-1" if week >= _LAST_WEEK else str(week)
    start = datetime.datetime(1601, month, 1) + datetime.timedelta(minutes=minutes)
    return [
        f"BEGIN:{kind}",
        f"DTSTART:{start.strftime(_LOCAL_FORMAT)}",
        f"RRULE:FREQ=YEARLY;BYMONTH={month};BYDAY={position}{_DAY_NAMES[weekday]}",
        f"TZOFFSETFROM:{_offset_text(offset_from)}",
        f"TZOFFSETTO:{_offset_text(offset_to)}",
        f"END:{kind}",
    ]


def _offset_text(minutes: int) -> str:
    sign = "+" if minutes >= 0 else "-"
    hours, rest = divmod(abs(minutes), 60)
    return f"{sign}{hours:02d}{rest:02d}"


def _offset_name(minutes: int) -> str:
    return f"UTC{_offset_text(minutes)}"


def _minutes_to_local(minutes: int) -> datetime.datetime:
    return _EPOCH_1601 + datetime.timedelta(minutes=minutes)


def _recurring_times(
    recurrence: _Recurrence, zone: _TimeZone, all_day: bool
) -> list[str]:
    start = _minutes_to_local(recurrence.start_date + recurrence.start_offset)
    end = _minutes_to_local(recurrence.start_date + recurrence.end_offset)
    lines = _zoned_times("DTSTART", "DTEND", start, end, zone, all_day)
    lines.append(f"RRULE:{_rule(recurrence)}")
    kept: set[int] = set()
    for exception in recurrence.exceptions:
        kept.add(exception.original_start - exception.original_start % _MINUTES_PER_DAY)
    for deleted in recurrence.deleted:
        if deleted in kept:
            continue
        moment = _minutes_to_local(deleted + recurrence.start_offset)
        lines.append(_zoned_value("EXDATE", moment, zone, all_day))
    return lines


def _zoned_times(
    start_name: str,
    end_name: str,
    start: datetime.datetime,
    end: datetime.datetime,
    zone: _TimeZone,
    all_day: bool,
) -> list[str]:
    return [
        _zoned_value(start_name, start, zone, all_day),
        _zoned_value(end_name, end, zone, all_day),
    ]


def _zoned_value(
    name: str, moment: datetime.datetime, zone: _TimeZone, all_day: bool
) -> str:
    if all_day:
        return f"{name};VALUE=DATE:{moment.strftime(_DATE_FORMAT)}"
    tzid = _parameter_value(zone.tzid)
    return f"{name};TZID={tzid}:{moment.strftime(_LOCAL_FORMAT)}"


def _parameter_value(value: str) -> str:
    cleaned = value.replace('"', "'")
    for character in ";:,":
        if character in cleaned:
            return f'"{cleaned}"'
    return cleaned


def _rule(recurrence: _Recurrence) -> str:
    parts: list[str] = []
    pattern = recurrence.pattern_type
    if recurrence.frequency == _FREQUENCY_DAILY and pattern == _PATTERN_DAY:
        interval = max(1, recurrence.period // _MINUTES_PER_DAY)
        parts.append(f"FREQ=DAILY;INTERVAL={interval}")
    elif pattern == _PATTERN_WEEK:
        interval = max(1, recurrence.period)
        days = _weekdays(recurrence.pattern_value)
        if recurrence.frequency == _FREQUENCY_DAILY:
            # "Every weekday" is stored as a daily pattern of the week kind.
            interval = 1
        parts.append(f"FREQ=WEEKLY;INTERVAL={interval};BYDAY={days}")
        parts.append(f"WKST={_DAY_NAMES[recurrence.first_weekday % 7]}")
    else:
        parts.append(_monthly_rule(recurrence))
    if recurrence.end_type == _END_AFTER_COUNT:
        parts.append(f"COUNT={recurrence.occurrences}")
    elif recurrence.end_type == _END_AFTER_DATE:
        until = _minutes_to_local(recurrence.end_date + recurrence.start_offset)
        parts.append(f"UNTIL={until.strftime(_LOCAL_FORMAT)}")
    return ";".join(parts)


def _monthly_rule(recurrence: _Recurrence) -> str:
    months = max(1, recurrence.period)
    if recurrence.frequency == _FREQUENCY_YEARLY or months % 12 == 0:
        start = _minutes_to_local(recurrence.start_date)
        base = f"FREQ=YEARLY;INTERVAL={max(1, months // 12)};BYMONTH={start.month}"
    else:
        base = f"FREQ=MONTHLY;INTERVAL={months}"
    if recurrence.pattern_type == _PATTERN_MONTH_END:
        return f"{base};BYMONTHDAY=-1"
    if recurrence.pattern_type == _PATTERN_MONTH_NTH:
        position = recurrence.week_of_month
        if position >= _LAST_WEEK:
            position = -1
        days = _weekdays(recurrence.pattern_value)
        return f"{base};BYDAY={days};BYSETPOS={position}"
    return f"{base};BYMONTHDAY={recurrence.pattern_value}"


def _weekdays(mask: int) -> str:
    days: list[str] = []
    for index, name in enumerate(_DAY_NAMES):
        if mask & (1 << index):
            days.append(name)
    return ",".join(days) or "MO"


@dataclass(frozen=True)
class _Occurrence:
    """What a changed occurrence keeps of its series unless it overrides it."""

    subject: str | None
    location: str | None


def _exception_events(
    uid: str,
    recurrence: _Recurrence,
    zone: _TimeZone,
    *,
    all_day: bool,
    base: _Occurrence,
) -> list[str]:
    lines: list[str] = []
    for exception in recurrence.exceptions:
        original = _minutes_to_local(exception.original_start)
        lines.extend(["BEGIN:VEVENT", f"UID:{uid}"])
        lines.append(_zoned_value("RECURRENCE-ID", original, zone, all_day))
        start = _minutes_to_local(exception.start)
        end = _minutes_to_local(exception.end)
        lines.extend(_zoned_times("DTSTART", "DTEND", start, end, zone, all_day))
        _add_text(lines, "SUMMARY", exception.subject or base.subject)
        _add_text(lines, "LOCATION", exception.location or base.location)
        busy = None
        if exception.busy_status is not None:
            # 0 is a real status (free), so it is not treated as missing.
            busy = _BUSY_STATUS.get(exception.busy_status)
        if busy is not None:
            lines.append(f"X-MICROSOFT-CDO-BUSYSTATUS:{busy}")
        lines.append("END:VEVENT")
    return lines


def _single_times(
    start: datetime.datetime | None,
    end: datetime.datetime | None,
    all_day: bool,
    zone: _TimeZone | None,
) -> list[str]:
    if start is None:
        return []
    if all_day:
        local_start = _to_local(start, zone)
        local_end = _to_local(end or start, zone)
        if local_end <= local_start:
            local_end = local_start + datetime.timedelta(days=1)
        return [
            f"DTSTART;VALUE=DATE:{local_start.strftime(_DATE_FORMAT)}",
            f"DTEND;VALUE=DATE:{local_end.strftime(_DATE_FORMAT)}",
        ]
    lines = [f"DTSTART:{start.strftime(_UTC_FORMAT)}"]
    if end is not None:
        lines.append(f"DTEND:{end.strftime(_UTC_FORMAT)}")
    return lines


def _to_local(moment: datetime.datetime, zone: _TimeZone | None) -> datetime.datetime:
    """Return a UTC time in the zone's standard time, rounded to its day."""
    naive = moment.replace(tzinfo=None)
    if zone is None:
        return naive
    local = naive + datetime.timedelta(minutes=zone.standard[0])
    if local.hour >= 12:
        # Daylight saving time moves local midnight back by an hour.
        local += datetime.timedelta(hours=1)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def _appointment_details(properties: PropertyBag, named: NamedValues) -> list[str]:
    lines: list[str] = []
    _add_text(lines, "SUMMARY", properties.subject())
    _add_text(lines, "LOCATION", named.text(PSETID_APPOINTMENT, _LID_LOCATION))
    _add_text(lines, "DESCRIPTION", properties.text(PR_BODY))
    busy = _BUSY_STATUS.get(named.integer(PSETID_APPOINTMENT, _LID_BUSY_STATUS) or 0)
    if busy is not None:
        lines.append(f"X-MICROSOFT-CDO-BUSYSTATUS:{busy}")
        transparency = "TRANSPARENT" if busy == "FREE" else "OPAQUE"
        lines.append(f"TRANSP:{transparency}")
    if named.integer(PSETID_COMMON, _LID_PRIVATE):
        lines.append("CLASS:PRIVATE")
    if named.integer(PSETID_COMMON, _LID_REMINDER_SET):
        minutes = named.integer(PSETID_COMMON, _LID_REMINDER_DELTA) or 0
        lines.extend(
            [
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "DESCRIPTION:Reminder",
                f"TRIGGER:-PT{max(0, minutes)}M",
                "END:VALARM",
            ]
        )
    return lines


def _people_lines(message: MapiMessage) -> list[str]:
    """Return the organizer and attendees of a meeting; none for an appointment."""
    if not message.recipients:
        return []
    lines: list[str] = []
    properties = message.properties
    organizer = _smtp_address(
        properties.text(PR_SENT_REPRESENTING_SMTP_ADDRESS),
        properties.text(PR_SENT_REPRESENTING_EMAIL_ADDRESS),
    )
    if organizer is not None:
        name = properties.text(PR_SENT_REPRESENTING_NAME)
        lines.append(f"ORGANIZER{_name_parameter(name)}:mailto:{organizer}")
    for recipient in message.recipients:
        address = _smtp_address(
            recipient.text(PR_SMTP_ADDRESS), recipient.text(PR_EMAIL_ADDRESS)
        )
        if address is None or address == organizer:
            continue
        role = _ATTENDEE_ROLES.get(recipient.integer(PR_RECIPIENT_TYPE) or 1)
        name = _name_parameter(recipient.text(PR_DISPLAY_NAME))
        lines.append(f"ATTENDEE;ROLE={role}{name}:mailto:{address}")
    return lines


def _smtp_address(*candidates: str | None) -> str | None:
    for candidate in candidates:
        if candidate and "@" in candidate:
            return candidate.strip()
    return None


def _name_parameter(name: str | None) -> str:
    if not name or not name.strip():
        return ""
    return f";CN={_parameter_value(name.strip())}"


def _stamp_lines(properties: PropertyBag) -> list[str]:
    lines: list[str] = []
    modified = properties.time(PR_LAST_MODIFICATION_TIME)
    created = properties.time(PR_CREATION_TIME)
    stamp = modified or created or datetime.datetime(2000, 1, 1)
    lines.append(f"DTSTAMP:{stamp.strftime(_UTC_FORMAT)}")
    if created is not None:
        lines.append(f"CREATED:{created.strftime(_UTC_FORMAT)}")
    if modified is not None:
        lines.append(f"LAST-MODIFIED:{modified.strftime(_UTC_FORMAT)}")
    return lines


def _add_text(lines: list[str], name: str, value: str | None) -> None:
    if value is None:
        return
    text = value.strip()
    if text:
        lines.append(f"{name}:{escape_text(text)}")


def _uid(message: MapiMessage, named: NamedValues) -> str:
    """Return the id Outlook gives the item in iCalendar, else a stable digest."""
    global_id = named.binary(PSETID_MEETING, _LID_CLEAN_GLOBAL_OBJECT_ID)
    if global_id:
        return global_id.hex().upper()
    properties = message.properties
    source = properties.binary(_PR_SEARCH_KEY) or b""
    if not source:
        subject = properties.subject() or ""
        created = properties.time(PR_CREATION_TIME)
        source = f"{subject}|{created}".encode()
    digest = hashlib.blake2b(source, digest_size=16).hexdigest()
    return f"{digest}@maildepot"
