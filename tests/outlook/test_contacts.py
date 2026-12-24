from __future__ import annotations

import struct

from helpers import bag
from helpers import binary_value
from helpers import long_value
from helpers import named_map
from helpers import text_value
from maildepot._outlook.contacts import contact_card
from maildepot._outlook.contacts import distribution_list_members
from maildepot._outlook.email import MapiAttachment
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.named_properties import PS_PUBLIC_STRINGS
from maildepot._outlook.named_properties import PSETID_ADDRESS
from maildepot._outlook.named_properties import read_multi_strings
from maildepot._outlook.properties import PropertyValue

PT_MV_UNICODE = 0x101F
ONE_OFF_PROVIDER = bytes.fromhex("812b1fa4bea310199d6e00dd010f5402")


def multi_strings(values: list[str]) -> bytes:
    encoded = [value.encode("utf-16-le") + b"\0\0" for value in values]
    offset = 4 + 4 * len(values)
    offsets: list[int] = []
    for data in encoded:
        offsets.append(offset)
        offset += len(data)
    header = struct.pack(f"<I{len(values)}I", len(values), *offsets)
    return header + b"".join(encoded)


def one_off_entry(name: str, address: str) -> bytes:
    text = f"{name}\0SMTP\0{address}\0".encode("utf-16-le")
    return b"\0\0\0\0" + ONE_OFF_PROVIDER + struct.pack("<HH", 0, 0x8000) + text


def test_contact_card_holds_names_addresses_and_categories() -> None:
    names = named_map(
        {
            (PSETID_ADDRESS, 0x8083): 0x8001,
            (PSETID_ADDRESS, 0x8093): 0x8002,
            (PS_PUBLIC_STRINGS, "Keywords"): 0x8003,
        }
    )
    message = MapiMessage(
        properties=bag(
            {
                0x001A: text_value("IPM.Contact"),
                0x3001: text_value("Ayşe Yılmaz"),
                0x3A06: text_value("Ayşe"),
                0x3A11: text_value("Yılmaz"),
                0x3A16: text_value("Acme; Ltd"),
                0x3A1C: text_value("+90 532 000 00 00"),
                0x3A29: text_value("Main St 1"),
                0x3A27: text_value("İstanbul"),
                0x8001: text_value("ayse@acme.com"),
                0x8002: text_value("ayse@example.org"),
                0x8003: PropertyValue(PT_MV_UNICODE, multi_strings(["Work", "VIP"])),
            }
        )
    )

    card = contact_card(message, names)

    lines = card.split("\r\n")
    assert lines[:2] == ["BEGIN:VCARD", "VERSION:3.0"]
    assert "N:Yılmaz;Ayşe;;;" in lines
    assert "FN:Ayşe Yılmaz" in lines
    assert r"ORG:Acme\; Ltd;" in lines
    assert "EMAIL;TYPE=INTERNET:ayse@acme.com" in lines
    assert "EMAIL;TYPE=INTERNET:ayse@example.org" in lines
    assert "TEL;TYPE=CELL,VOICE:+90 532 000 00 00" in lines
    assert "ADR;TYPE=WORK:;;Main St 1;İstanbul;;;" in lines
    assert "CATEGORIES:Work,VIP" in lines
    assert card.endswith("END:VCARD\r\n")


def test_contact_without_a_name_gets_a_placeholder() -> None:
    message = MapiMessage(properties=bag({0x001A: text_value("IPM.Contact")}))

    card = contact_card(message, named_map({}))

    assert "FN:(no name)" in card.split("\r\n")


def test_distribution_list_members_are_read_from_one_off_entries() -> None:
    names = named_map({(PSETID_ADDRESS, 0x8054): 0x8001})
    entries = [one_off_entry("Ali", "ali@acme.com"), one_off_entry("Veli", "v@x.org")]
    offsets = [4 + 4 * len(entries), 4 + 4 * len(entries) + len(entries[0])]
    data = struct.pack("<III", len(entries), *offsets) + b"".join(entries)
    message = MapiMessage(
        properties=bag(
            {
                0x001A: text_value("IPM.DistList"),
                0x8001: binary_value(data),
            }
        )
    )

    members = distribution_list_members(message, names)

    assert members == [("Ali", "ali@acme.com"), ("Veli", "v@x.org")]


def test_read_multi_strings_ignores_damaged_data() -> None:
    assert read_multi_strings(multi_strings(["a", "bc"])) == ["a", "bc"]
    assert read_multi_strings(b"\x09\0\0\0") == []


def test_contact_photo_comes_from_the_picture_attachment() -> None:
    def card_with(*attachments: MapiAttachment) -> str:
        message = MapiMessage(
            properties=bag({0x001A: text_value("IPM.Contact")}),
            attachments=list(attachments),
        )
        return contact_card(message, named_map({}))

    flagged = MapiAttachment(
        properties=bag({0x7FFF: PropertyValue(0x000B, b"\x01\x00")}), data=b"JPG1"
    )
    named = MapiAttachment(
        properties=bag({0x3707: text_value("ContactPicture.jpg")}), data=b"JPG2"
    )
    other = MapiAttachment(properties=bag({0x3707: text_value("cv.pdf")}), data=b"P")
    empty = MapiAttachment(properties=bag({0x7FFF: long_value(1)}), data=b"")

    assert "PHOTO;ENCODING=b;TYPE=JPEG:SlBHMQ==" in card_with(other, flagged)
    assert "PHOTO;ENCODING=b;TYPE=JPEG:SlBHMg==" in card_with(empty, named)
    assert "PHOTO" not in card_with(other, empty)


def test_damaged_distribution_lists_give_what_can_be_read() -> None:
    names = named_map({(PSETID_ADDRESS, 0x8054): 0x8001})
    ansi = (
        b"\0\0\0\0"
        + ONE_OFF_PROVIDER
        + struct.pack("<HH", 0, 0)
        + "Zoë\0SMTP\0z@x.org\0".encode("cp1252")
    )
    short = b"\0" * 10
    stranger = b"\0" * 4 + b"\1" * 16 + b"\0" * 8
    no_fields = b"\0\0\0\0" + ONE_OFF_PROVIDER + struct.pack("<HH", 0, 0) + b"Ali"
    entries = [ansi, short, stranger, no_fields]
    offsets = []
    offset = 4 + 4 * len(entries)
    for entry in entries:
        offsets.append(offset)
        offset += len(entry)
    data = struct.pack(f"<I{len(entries)}I", len(entries), *offsets)

    def members(blob: bytes) -> list[tuple[str, str]]:
        message = MapiMessage(properties=bag({0x8001: binary_value(blob)}))
        return distribution_list_members(message, names)

    assert members(data + b"".join(entries)) == [("Zoë", "z@x.org")]
    assert members(b"\1\0") == []
    assert members(struct.pack("<I", 50)) == []
