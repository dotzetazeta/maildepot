"""Turn Outlook contacts into vCards (vCard 3.0, RFC 2426).

vCard 3.0 is what Thunderbird, Gmail, iCloud, Outlook.com and phones all
import. A contact keeps its names, company, e-mail addresses, phone numbers,
postal addresses, web pages, birthday, notes, categories and photo.
"""

from __future__ import annotations

import base64
import datetime
import struct

from maildepot._outlook.calendar import escape_text
from maildepot._outlook.calendar import fold_line
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.named_properties import PS_PUBLIC_STRINGS
from maildepot._outlook.named_properties import PSETID_ADDRESS
from maildepot._outlook.named_properties import NamedProperties
from maildepot._outlook.named_properties import NamedValues
from maildepot._outlook.properties import PR_ATTACH_LONG_FILENAME
from maildepot._outlook.properties import PR_BODY
from maildepot._outlook.properties import PR_DISPLAY_NAME
from maildepot._outlook.properties import PropertyBag

__all__ = ["contact_card", "distribution_list_members"]

_PR_GIVEN_NAME = 0x3A06
_PR_SURNAME = 0x3A11
_PR_MIDDLE_NAME = 0x3A44
_PR_PREFIX = 0x3A45
_PR_GENERATION = 0x3A05
_PR_NICKNAME = 0x3A4F
_PR_COMPANY = 0x3A16
_PR_DEPARTMENT = 0x3A18
_PR_TITLE = 0x3A17
_PR_BIRTHDAY = 0x3A42
_PR_ANNIVERSARY = 0x3A41
_PR_BUSINESS_HOME_PAGE = 0x3A51
_PR_PERSONAL_HOME_PAGE = 0x3A50
_PR_ATTACHMENT_CONTACT_PHOTO = 0x7FFF

# Phone properties and their vCard types.
_PHONES = (
    (0x3A08, "WORK,VOICE"),
    (0x3A1B, "WORK,VOICE"),
    (0x3A09, "HOME,VOICE"),
    (0x3A2F, "HOME,VOICE"),
    (0x3A1C, "CELL,VOICE"),
    (0x3A1A, "PREF,VOICE"),
    (0x3A1F, "VOICE"),
    (0x3A24, "WORK,FAX"),
    (0x3A25, "HOME,FAX"),
    (0x3A21, "PAGER"),
    (0x3A1E, "CAR,VOICE"),
    (0x3A1D, "ISDN"),
)
# Postal addresses: vCard type, then street, city, region, postal code, country.
_HOME_ADDRESS = ("HOME", 0x3A5D, 0x3A59, 0x3A5C, 0x3A5B, 0x3A5A)
_WORK_ADDRESS = ("WORK", 0x3A29, 0x3A27, 0x3A28, 0x3A2A, 0x3A26)
_OTHER_ADDRESS = ("POSTAL", 0x3A63, 0x3A5F, 0x3A62, 0x3A61, 0x3A60)
_EMAIL_ADDRESSES = (0x8083, 0x8093, 0x80A3)
_LID_FILE_UNDER = 0x8005
_LID_INSTANT_MESSAGING = 0x8062
_KEYWORDS = "Keywords"
_LID_ONE_OFF_MEMBERS = 0x8054
_ONE_OFF_PROVIDER = bytes.fromhex("812b1fa4bea310199d6e00dd010f5402")
_ONE_OFF_UNICODE = 0x8000


def contact_card(message: MapiMessage, names: NamedProperties) -> str:
    """Return the vCard of an Outlook contact, with CRLF line ends."""
    properties = message.properties
    named = NamedValues(properties, names)
    lines = ["BEGIN:VCARD", "VERSION:3.0"]
    lines.append(f"N:{_structured_name(properties)}")
    lines.append(f"FN:{escape_text(_full_name(properties, named))}")
    _add(lines, "NICKNAME", properties.text(_PR_NICKNAME))
    company = _clean(properties.text(_PR_COMPANY))
    department = _clean(properties.text(_PR_DEPARTMENT))
    if company or department:
        lines.append(f"ORG:{escape_text(company)};{escape_text(department)}")
    _add(lines, "TITLE", properties.text(_PR_TITLE))
    for key in _EMAIL_ADDRESSES:
        _add(lines, "EMAIL;TYPE=INTERNET", named.text(PSETID_ADDRESS, key))
    for prop_id, kinds in _PHONES:
        _add(lines, f"TEL;TYPE={kinds}", properties.text(prop_id))
    for address in (_HOME_ADDRESS, _WORK_ADDRESS, _OTHER_ADDRESS):
        line = _address_line(properties, address)
        if line is not None:
            lines.append(line)
    _add(lines, "URL", properties.text(_PR_BUSINESS_HOME_PAGE))
    _add(lines, "URL", properties.text(_PR_PERSONAL_HOME_PAGE))
    _add(lines, "X-IM", named.text(PSETID_ADDRESS, _LID_INSTANT_MESSAGING))
    _add_date(lines, "BDAY", properties.time(_PR_BIRTHDAY))
    _add_date(lines, "X-ANNIVERSARY", properties.time(_PR_ANNIVERSARY))
    categories = named.texts(PS_PUBLIC_STRINGS, _KEYWORDS)
    if categories:
        escaped: list[str] = []
        for category in categories:
            escaped.append(escape_text(category))
        lines.append(f"CATEGORIES:{','.join(escaped)}")
    _add(lines, "NOTE", properties.text(PR_BODY))
    photo = _photo(message)
    if photo is not None:
        encoded = base64.b64encode(photo).decode("ascii")
        lines.append(f"PHOTO;ENCODING=b;TYPE=JPEG:{encoded}")
    lines.append("END:VCARD")
    folded: list[str] = []
    for line in lines:
        folded.append(fold_line(line))
    return "\r\n".join(folded) + "\r\n"


def _structured_name(properties: PropertyBag) -> str:
    parts = (
        properties.text(_PR_SURNAME),
        properties.text(_PR_GIVEN_NAME),
        properties.text(_PR_MIDDLE_NAME),
        properties.text(_PR_PREFIX),
        properties.text(_PR_GENERATION),
    )
    escaped: list[str] = []
    for part in parts:
        escaped.append(escape_text(_clean(part)))
    return ";".join(escaped)


def _full_name(properties: PropertyBag, named: NamedValues) -> str:
    candidates = (
        properties.text(PR_DISPLAY_NAME),
        properties.subject(),
        named.text(PSETID_ADDRESS, _LID_FILE_UNDER),
        named.text(PSETID_ADDRESS, _EMAIL_ADDRESSES[0]),
    )
    for candidate in candidates:
        cleaned = _clean(candidate)
        if cleaned:
            return cleaned
    return "(no name)"


def _address_line(
    properties: PropertyBag, address: tuple[str, int, int, int, int, int]
) -> str | None:
    kind = address[0]
    values: list[str] = []
    has_value = False
    for prop_id in address[1:]:
        value = _clean(properties.text(prop_id))
        if value:
            has_value = True
        values.append(escape_text(value))
    if not has_value:
        return None
    # Post office box and extended address stay empty.
    return f"ADR;TYPE={kind}:;;{';'.join(values)}"


def _photo(message: MapiMessage) -> bytes | None:
    for attachment in message.attachments:
        if not attachment.properties.integer(_PR_ATTACHMENT_CONTACT_PHOTO):
            name = attachment.properties.text(PR_ATTACH_LONG_FILENAME) or ""
            if name.lower() != "contactpicture.jpg":
                continue
        if attachment.data:
            return attachment.data
    return None


def _add(lines: list[str], name: str, value: str | None) -> None:
    cleaned = _clean(value)
    if cleaned:
        lines.append(f"{name}:{escape_text(cleaned)}")


def _add_date(lines: list[str], name: str, moment: datetime.datetime | None) -> None:
    if moment is None:
        return
    # Outlook stores the date at local midnight in UTC: noon finds the right day.
    day = (moment + datetime.timedelta(hours=12)).date()
    lines.append(f"{name}:{day.isoformat()}")


def _clean(value: str | None) -> str:
    if value is None:
        return ""
    return value.strip()


def distribution_list_members(
    message: MapiMessage, names: NamedProperties
) -> list[tuple[str, str]]:
    """Return `(name, address)` of each member of an Outlook distribution list.

    Members are read from the one-off entry ids Outlook keeps beside the
    member list, which hold the name and address of each member.
    """
    named = NamedValues(message.properties, names)
    data = named.binary(PSETID_ADDRESS, _LID_ONE_OFF_MEMBERS)
    if data is None or len(data) < 4:
        return []
    count = int(struct.unpack_from("<I", data, 0)[0])
    if 4 + 4 * count > len(data):
        return []
    offsets = list(struct.unpack_from(f"<{count}I", data, 4))
    offsets.append(len(data))
    members: list[tuple[str, str]] = []
    for index in range(count):
        member = _one_off_member(data[offsets[index] : offsets[index + 1]])
        if member is not None:
            members.append(member)
    return members


def _one_off_member(entry: bytes) -> tuple[str, str] | None:
    """Read a one-off entry id: flags, provider id, version, flags, strings."""
    if len(entry) < 24 or entry[4:20] != _ONE_OFF_PROVIDER:
        return None
    flags = int(struct.unpack_from("<H", entry, 22)[0])
    if flags & _ONE_OFF_UNICODE:
        text = entry[24:].decode("utf-16-le", errors="replace")
    else:
        text = entry[24:].decode("cp1252", errors="replace")
    fields = text.split("\x00")
    if len(fields) < 3:
        return None
    return fields[0], fields[2]
