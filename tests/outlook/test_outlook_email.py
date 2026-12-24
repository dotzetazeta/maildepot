from __future__ import annotations

import base64
from email.header import decode_header
from email.header import make_header

import pytest

from helpers import PR_ATTACH_CONTENT_ID
from helpers import PR_ATTACH_LONG_FILENAME
from helpers import PR_ATTACH_LONG_PATHNAME
from helpers import PR_ATTACH_METHOD
from helpers import PR_ATTACH_MIME_TAG
from helpers import PR_BODY
from helpers import PR_CLIENT_SUBMIT_TIME
from helpers import PR_DISPLAY_NAME
from helpers import PR_HTML
from helpers import PR_INTERNET_CPID
from helpers import PR_INTERNET_MESSAGE_ID
from helpers import PR_MESSAGE_CLASS
from helpers import PR_MESSAGE_FLAGS
from helpers import PR_RECIPIENT_TYPE
from helpers import PR_SENDER_EMAIL_ADDRESS
from helpers import PR_SENDER_NAME
from helpers import PR_SENDER_SMTP_ADDRESS
from helpers import PR_SMTP_ADDRESS
from helpers import PR_SUBJECT
from helpers import PR_TRANSPORT_MESSAGE_HEADERS
from helpers import SUBMITTED_TICKS
from helpers import bag
from helpers import long_value
from helpers import parse
from helpers import subparts
from helpers import text_value
from helpers import time_value
from maildepot._messages.duplicates import summarize
from maildepot._outlook import email as email_module
from maildepot._outlook.email import MapiAttachment
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.email import build_email
from maildepot._outlook.properties import PR_DISPLAY_TO
from maildepot._outlook.properties import PR_IMPORTANCE
from maildepot._outlook.properties import PR_IN_REPLY_TO_ID
from maildepot._outlook.properties import PR_INTERNET_REFERENCES
from maildepot._outlook.properties import PT_BINARY
from maildepot._outlook.properties import PropertyBag
from maildepot._outlook.properties import PropertyValue


def test_build_email_synthesizes_headers_for_sent_mail() -> None:
    message = MapiMessage(
        properties=bag(
            {
                PR_MESSAGE_CLASS: text_value("IPM.Note"),
                PR_SUBJECT: text_value("Bütçe özeti"),
                PR_SENDER_NAME: text_value("Ali Veli"),
                PR_SENDER_EMAIL_ADDRESS: text_value("ali@acme.com"),
                PR_CLIENT_SUBMIT_TIME: time_value(SUBMITTED_TICKS),
                PR_INTERNET_MESSAGE_ID: text_value("<m1@acme.com>"),
                PR_MESSAGE_FLAGS: long_value(1),
                PR_BODY: text_value("Merhaba\r\nNotlar ekte.\r\n"),
            }
        ),
        recipients=[
            bag(
                {
                    PR_RECIPIENT_TYPE: long_value(1),
                    PR_DISPLAY_NAME: text_value("Ayşe"),
                    PR_SMTP_ADDRESS: text_value("ayse@acme.com"),
                }
            ),
            bag(
                {
                    PR_RECIPIENT_TYPE: long_value(2),
                    PR_DISPLAY_NAME: text_value("Boss"),
                    PR_SMTP_ADDRESS: text_value("boss@acme.com"),
                }
            ),
        ],
    )

    parsed = parse(build_email(message))

    assert parsed["From"] == "Ali Veli <ali@acme.com>"
    assert "ayse@acme.com" in parsed["To"]
    assert parsed["Cc"] == "Boss <boss@acme.com>"
    assert parsed["Message-ID"] == "<m1@acme.com>"
    assert parsed["Date"] == "Mon, 04 Mar 2019 08:00:00 +0000"
    assert parsed["Status"] == "RO"
    assert parsed.get_payload(decode=True) == b"Merhaba\nNotlar ekte.\n"
    assert parsed.get_content_charset() == "utf-8"


def test_build_email_keeps_transport_headers_and_rebuilds_structure() -> None:
    headers = (
        "Received: from mx.acme.com\r\n\tby mail.acme.com\r\n"
        "From: Ali <ali@acme.com>\r\nSubject: Hello\r\n"
        'Content-Type: multipart/alternative;\r\n\tboundary="old"\r\n'
        "MIME-Version: 1.0\r\nMessage-ID: <h1@acme.com>\r\n\r\n"
    )
    html = "<p>Grüße</p>".encode("cp1252")
    message = MapiMessage(
        properties=bag(
            {
                PR_TRANSPORT_MESSAGE_HEADERS: text_value(headers),
                PR_BODY: text_value("Grüße"),
                PR_HTML: PropertyValue(PT_BINARY, html),
                PR_INTERNET_CPID: long_value(1252),
            }
        )
    )

    data = build_email(message)
    parsed = parse(data)

    assert data.startswith(b"Received: from mx.acme.com\n\tby mail.acme.com\n")
    assert b"old" not in data
    assert data.count(b"MIME-Version") == 1
    assert parsed.get_content_type() == "multipart/alternative"
    parts = subparts(parsed)
    assert parts[1].get_content_type() == "text/html"
    assert parts[1].get_content_charset() == "windows-1252"
    assert parts[1].get_payload(decode=True) == html


def test_build_email_keeps_attachments_byte_for_byte() -> None:
    payload = bytes(range(256)) * 50
    image = b"\x89PNG fake image"
    message = MapiMessage(
        properties=bag(
            {
                PR_SUBJECT: text_value("Files"),
                PR_HTML: PropertyValue(PT_BINARY, b'<img src="cid:logo@acme">'),
            }
        ),
        attachments=[
            MapiAttachment(
                properties=bag(
                    {
                        PR_ATTACH_LONG_FILENAME: text_value("Bütçe 2019.xlsx"),
                        PR_ATTACH_METHOD: long_value(1),
                    }
                ),
                data=payload,
            ),
            MapiAttachment(
                properties=bag(
                    {
                        PR_ATTACH_LONG_FILENAME: text_value("logo.png"),
                        PR_ATTACH_MIME_TAG: text_value("image/png"),
                        PR_ATTACH_CONTENT_ID: text_value("logo@acme"),
                    }
                ),
                data=image,
            ),
        ],
    )

    parsed = parse(build_email(message))

    assert parsed.get_content_type() == "multipart/mixed"
    related, attachment = subparts(parsed)
    assert related.get_content_type() == "multipart/related"
    assert subparts(related)[1]["Content-ID"] == "<logo@acme>"
    assert subparts(related)[1].get_payload(decode=True) == image
    assert attachment.get_filename() == "Bütçe 2019.xlsx"
    assert attachment.get_payload(decode=True) == payload


def test_build_email_reports_linked_attachments() -> None:
    message = MapiMessage(
        properties=bag({PR_SUBJECT: text_value("Link")}),
        attachments=[
            MapiAttachment(
                properties=bag(
                    {
                        PR_ATTACH_METHOD: long_value(2),
                        PR_ATTACH_LONG_PATHNAME: text_value("\\\\server\\a.doc"),
                    }
                )
            )
        ],
    )
    issues: list[str] = []

    build_email(message, issues=issues)

    assert issues == ["attachment is a link to a file, not stored: \\\\server\\a.doc"]


def test_build_email_copies_clear_signed_messages() -> None:
    entity = (
        b'Content-Type: multipart/signed; boundary="b1"\r\n\r\n'
        b"--b1\r\nContent-Type: text/plain\r\n\r\nsigned text\r\n--b1--\r\n"
    )
    message = MapiMessage(
        properties=bag(
            {
                PR_MESSAGE_CLASS: text_value("IPM.Note.SMIME.MultipartSigned"),
                PR_SUBJECT: text_value("Signed"),
            }
        ),
        attachments=[
            MapiAttachment(
                properties=bag({PR_ATTACH_LONG_FILENAME: text_value("smime.p7m")}),
                data=entity,
            )
        ],
    )

    data = build_email(message)

    assert data.endswith(entity.replace(b"\r\n", b"\n"))
    assert parse(data).get_content_type() == "multipart/signed"


def test_build_email_attaches_outlook_items_and_reports_gaps() -> None:
    embedded = MapiMessage(
        properties=PropertyBag(
            values={
                PR_SUBJECT: text_value("Original"),
                PR_MESSAGE_CLASS: text_value("IPM.Note"),
            },
            missing={PR_BODY},
        )
    )
    message = MapiMessage(
        properties=bag({PR_SUBJECT: text_value("Fwd: Original")}),
        attachments=[
            MapiAttachment(
                properties=bag({PR_ATTACH_METHOD: long_value(5)}), embedded=embedded
            )
        ],
    )
    issues: list[str] = []

    parsed = parse(build_email(message, issues=issues))

    attached = subparts(parsed)[1]
    assert attached.get_content_type() == "message/rfc822"
    assert subparts(attached)[0]["Subject"] == "Original"
    assert issues == ["attached item 'Original' is incomplete: missing text body"]


def test_build_email_encodes_non_ascii_senders() -> None:
    embedded = MapiMessage(
        properties=bag(
            {
                PR_MESSAGE_CLASS: text_value("IPM.Note"),
                PR_SUBJECT: text_value("Toplant\u0131"),
                PR_SENDER_NAME: text_value("Iş\u0131k Çelik"),
            }
        )
    )
    message = MapiMessage(
        properties=bag(
            {
                PR_MESSAGE_CLASS: text_value("IPM.Note"),
                PR_SENDER_NAME: text_value("Ayşe"),
                PR_SENDER_SMTP_ADDRESS: text_value("ayşe@örnek.com"),
            }
        ),
        attachments=[
            MapiAttachment(
                properties=bag({PR_ATTACH_METHOD: long_value(5)}), embedded=embedded
            )
        ],
    )

    data = build_email(
        message, extra_headers=[("X-Maildepot-Folder", "Gelen Kutusu/Iğd\u0131r")]
    )

    parsed = parse(data)
    assert "ayşe@örnek.com".encode() in data
    attached = subparts(subparts(parsed)[1])[0]
    assert str(make_header(decode_header(attached["From"]))) == "Iş\u0131k Çelik"


@pytest.mark.parametrize(
    "mime_tag",
    ["message/delivery-status", "message/disposition-notification", "message/partial"],
)
def test_build_email_keeps_report_attachments(mime_tag: str) -> None:
    report = b"Reporting-MTA: dns; mx.example.org\n\nAction: failed\n"
    message = MapiMessage(
        properties=bag({PR_SUBJECT: text_value("Undeliverable")}),
        attachments=[
            MapiAttachment(
                properties=bag(
                    {
                        PR_ATTACH_METHOD: long_value(1),
                        PR_ATTACH_MIME_TAG: text_value(mime_tag),
                    }
                ),
                data=report,
            )
        ],
    )

    data = build_email(message)

    header = f"Content-Type: {mime_tag}\nContent-Transfer-Encoding: base64\n"
    _before, _header, rest = data.partition(header.encode("ascii"))
    encoded = rest.split(b"\n\n", 1)[1].split(b"\n--", 1)[0]
    assert base64.b64decode(encoded) == report
    assert summarize(data, quoted=False).subject == "Undeliverable"


def test_build_email_finds_inline_images_in_a_unicode_html_body() -> None:
    # Outlook may store the HTML body as UTF-16 and the Content-ID in brackets.
    message = MapiMessage(
        properties=bag(
            {
                PR_SUBJECT: text_value("Logo"),
                PR_HTML: text_value('<p>Hi</p><img src="CID:Logo@Acme">'),
            }
        ),
        attachments=[
            MapiAttachment(
                properties=bag(
                    {
                        PR_ATTACH_LONG_FILENAME: text_value("logo.png"),
                        PR_ATTACH_MIME_TAG: text_value("image/png"),
                        PR_ATTACH_CONTENT_ID: text_value("<logo@acme>"),
                    }
                ),
                data=b"\x89PNG fake image",
            ),
        ],
    )

    parsed = parse(build_email(message))

    assert parsed.get_content_type() == "multipart/related"


def _mapi(values: dict[int, PropertyValue], **parts: object) -> MapiMessage:
    return MapiMessage(properties=bag(values), **parts)  # type: ignore[arg-type]


def _attachment(values: dict[int, PropertyValue], data: bytes | None) -> MapiAttachment:
    return MapiAttachment(properties=bag(values), data=data)


def test_transport_headers_survive_damaged_lines() -> None:
    transport = (
        "\r\n"
        "From: a@x\r\n"
        "Subject: one\r\n two\r\n"
        "this line is broken\r\n"
        "Content-Type: multipart/mixed;\r\n boundary=old\r\n"
        "To: b@x\r\n"
        "\r\n"
        "X-After-The-Block: ignored\r\n"
    )
    message = _mapi({PR_TRANSPORT_MESSAGE_HEADERS: text_value(transport)})

    headers = build_email(message).split(b"MIME-Version")[0]

    assert b"Subject: one\n two\n this line is broken\n" in headers
    assert b"boundary=old" not in headers
    assert b"To: b@x" in headers
    assert b"X-After-The-Block" not in headers


def test_headers_without_transport_headers() -> None:
    names = {PR_DISPLAY_TO: text_value("Team")}
    recipients = [
        bag(
            {
                PR_RECIPIENT_TYPE: long_value(2),
                PR_SMTP_ADDRESS: text_value("çağrı@x.com"),
            }
        ),
        bag(
            {
                PR_RECIPIENT_TYPE: long_value(2),
                PR_DISPLAY_NAME: text_value("Ayşe"),
                PR_SMTP_ADDRESS: text_value("ayşe@x.com"),
            }
        ),
        bag(
            {
                PR_RECIPIENT_TYPE: long_value(3),
                PR_DISPLAY_NAME: text_value("b@x.com"),
                PR_SMTP_ADDRESS: text_value("b@x.com"),
            }
        ),
        bag({PR_RECIPIENT_TYPE: long_value(3), PR_DISPLAY_NAME: text_value("Gizli Ş")}),
    ]
    message = _mapi(
        {
            **names,
            PR_IN_REPLY_TO_ID: text_value("<a@x>"),
            PR_INTERNET_REFERENCES: text_value("<0@x> <a@x>"),
            PR_IMPORTANCE: long_value(2),
        },
        recipients=recipients,
    )

    headers = build_email(message).split(b"MIME-Version")[0].decode()

    assert "To: Team" in headers
    assert "Cc: çağrı@x.com, =?utf-8?b?QXnFn2U=?= <ayşe@x.com>" in headers
    assert "Bcc: b@x.com, =?utf-8?q?Gizli_=C5=9E?=" in headers
    assert "In-Reply-To: <a@x>" in headers
    assert "References: <0@x> <a@x>" in headers
    assert "Importance: high" in headers


def test_clear_signed_messages_keep_the_original_entity() -> None:
    entity = b"Content-Type: multipart/signed; boundary=s\r\n\r\n--s--\r\n"
    signed = "IPM.Note.SMIME.MultipartSigned"

    def built(*attachments: MapiAttachment) -> bytes:
        message = _mapi(
            {PR_MESSAGE_CLASS: text_value(signed), PR_BODY: text_value("x")},
            attachments=list(attachments),
        )
        return build_email(message)

    kept = built(_attachment({}, entity))
    assert kept.endswith(
        b"MIME-Version: 1.0\nContent-Type: multipart/signed;" b" boundary=s\n\n--s--\n"
    )
    for rebuilt in (
        built(),
        built(_attachment({}, b"")),
        built(_attachment({}, b"not a header\n")),
        built(_attachment({}, entity), _attachment({}, entity)),
    ):
        assert b"Content-Type: text/plain" in rebuilt


def test_rtf_bodies_are_kept_only_when_they_add_something() -> None:
    def types(rtf: bytes, html: str | None) -> list[str]:
        values = {PR_BODY: text_value("plain")}
        if html is not None:
            values[PR_HTML] = text_value(html)
        message = parse(build_email(_mapi(values, rtf_body=rtf)))
        if not message.is_multipart():
            return [message.get_content_type()]
        return [part.get_content_type() for part in subparts(message)]

    assert types(b"{\\rtf1\\fromtext x}", None) == ["text/plain"]
    assert types(b"{\\rtf1\\fromhtml1 x}", "<p>x</p>") == ["text/plain", "text/html"]
    assert types(b"{\\rtf1 x}\0", None) == ["text/plain", "application/rtf"]
    empty = parse(build_email(_mapi({})))
    assert empty.get_content_type() == "text/plain"


def test_inline_images_join_the_html_alternative() -> None:
    image = _attachment(
        {
            PR_ATTACH_LONG_FILENAME: text_value("logo.png"),
            PR_ATTACH_CONTENT_ID: text_value("<Logo@X>"),
        },
        b"PNG",
    )
    html = PropertyValue(PT_BINARY, b'<img src="cid:logo@x">')
    message = _mapi({PR_BODY: text_value("text"), PR_HTML: html}, attachments=[image])

    built = parse(build_email(message))

    assert built.get_content_type() == "multipart/alternative"
    _plain, related = subparts(built)
    assert related.get_content_type() == "multipart/related"
    assert [part.get_content_type() for part in subparts(related)] == [
        "text/html",
        "image/png",
    ]


def test_attachment_kinds_and_their_issues() -> None:
    attachments = [
        _attachment(
            {
                PR_ATTACH_METHOD: long_value(4),
                PR_ATTACH_LONG_PATHNAME: text_value("\\\\server\\a.doc"),
            },
            None,
        ),
        _attachment({PR_ATTACH_LONG_FILENAME: text_value("gone.pdf")}, None),
        _attachment({PR_ATTACH_METHOD: long_value(5)}, b"raw"),
        _attachment({PR_ATTACH_METHOD: long_value(6)}, b"ole"),
        _attachment({PR_ATTACH_LONG_FILENAME: text_value("photo.png")}, b"png"),
        _attachment({PR_ATTACH_MIME_TAG: text_value("/broken")}, b"?"),
        _attachment(
            {PR_ATTACH_MIME_TAG: text_value("message/delivery-status")},
            b"Reporting-MTA: dns; x\n",
        ),
    ]
    issues: list[str] = []

    built = parse(build_email(_mapi({}, attachments=attachments), issues=issues))

    types = [part.get_content_type() for part in subparts(built)[1:]]
    assert types == [
        "application/octet-stream",
        "application/x-ole-storage",
        "image/png",
        "application/octet-stream",
        "message/delivery-status",
    ]
    assert issues == [
        "attachment is a link to a file, not stored: \\\\server\\a.doc",
        "attachment has no readable data: gone.pdf",
        "attached item kept as raw Outlook data: ?",
    ]


def test_an_incomplete_attached_item_is_reported() -> None:
    embedded = MapiMessage(
        properties=PropertyBag(
            values={
                PR_SUBJECT: PropertyValue(0x001F, "Inner".encode("utf-16-le")),
                PR_MESSAGE_FLAGS: long_value(0x10),
            },
            missing={PR_BODY},
        )
    )
    attachment = MapiAttachment(properties=bag({}), embedded=embedded)
    issues: list[str] = []

    build_email(_mapi({}, attachments=[attachment]), issues=issues)

    assert issues[0].startswith("attached item 'Inner' is incomplete: missing")
    assert issues[1] == "attached item 'Inner' has attachments that were not read"


def _multipart_message(note: str) -> MapiMessage:
    attachments = [
        _attachment({PR_ATTACH_LONG_FILENAME: text_value("a.txt")}, note.encode()),
        _attachment({PR_ATTACH_LONG_FILENAME: text_value("b.png")}, b"png"),
    ]
    values = {
        PR_BODY: text_value("Hello"),
        PR_HTML: PropertyValue(PT_BINARY, b"<p>Hello</p>"),
    }
    return _mapi(values, attachments=attachments)


def test_boundaries_are_the_same_for_the_same_item() -> None:
    first = build_email(_multipart_message("one"))
    again = build_email(_multipart_message("one"))
    other = build_email(_multipart_message("two"))

    assert first == again
    assert parse(first).get_boundary() != parse(other).get_boundary()


def test_nested_parts_get_their_own_boundaries() -> None:
    built = parse(build_email(_multipart_message("one")))

    boundaries: list[str] = []
    for part in built.walk():
        boundary = part.get_boundary()
        if boundary is not None:
            boundaries.append(boundary)

    assert len(boundaries) >= 2
    assert len(set(boundaries)) == len(boundaries)


class _FixedHash:
    def digest(self) -> bytes:
        return bytes(32)


def test_a_boundary_found_in_the_text_is_numbered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(email_module.hashlib, "sha256", lambda data: _FixedHash())
    boundary = "=" * 15 + "0" * 19 + "=="

    assert email_module._Generator._make_boundary(None) == boundary
    assert email_module._Generator._make_boundary("--" + boundary) == boundary + ".0"
    text = f"--{boundary}\n--{boundary}.0\n".encode()
    assert email_module._Generator._make_boundary(text) == boundary + ".1"
