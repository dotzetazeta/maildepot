from __future__ import annotations

import locale
from email import message_from_bytes
from email import policy
from email.header import Header

import pytest

from maildepot._messages import text as text_module
from maildepot._messages.text import body_text
from maildepot._messages.text import decode_bytes
from maildepot._messages.text import decode_header_value
from maildepot._messages.text import html_to_text
from maildepot._messages.text import iter_attachments
from maildepot._messages.text import part_text
from maildepot._messages.text import system_fallback_charset


def _message(data: bytes):  # noqa: ANN202 - email.message.Message
    return message_from_bytes(data, policy=policy.compat32)


def test_system_fallback_charset_uses_the_system_code_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(locale, "getencoding", lambda: "cp1254", raising=False)
    assert system_fallback_charset() == "cp1254"
    monkeypatch.setattr(locale, "getencoding", lambda: "UTF-8", raising=False)
    assert system_fallback_charset() == "cp1252"
    monkeypatch.setattr(locale, "getencoding", lambda: "no-such-codec", raising=False)
    assert system_fallback_charset() == "cp1252"


def test_system_fallback_charset_on_python_3_10(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(locale, "getencoding", raising=False)
    monkeypatch.setattr(locale, "getpreferredencoding", lambda _set: "cp1251")
    assert system_fallback_charset() == "cp1251"


def test_decode_bytes_falls_back_step_by_step() -> None:
    turkish = "Şükrü".encode("cp1254")

    assert decode_bytes(turkish, "cp1254") == "Şükrü"
    assert decode_bytes("Grüße".encode(), "no-such-charset") == "Grüße"
    assert decode_bytes(turkish, "unknown-8bit", "cp1254") == "Şükrü"
    assert decode_bytes(turkish, "ascii", "cp1254") == "Şükrü"
    assert decode_bytes(b"caf\xe9", None, "no-such-charset") == "café"


def test_decode_header_value_handles_every_form() -> None:
    mixed = Header("Grüße", "utf-8")
    mixed.append(" an alle")
    surrogates = "Gr\udcc3\udcbc\udcc3\udc9fe"

    assert decode_header_value(None) == ""
    assert decode_header_value(mixed) == "Grüße an alle"
    assert decode_header_value("=?utf-8?q?Gr=C3=BC=C3=9Fe?=") == "Grüße"
    assert decode_header_value(surrogates) == "Grüße"
    assert decode_header_value("=?no-such?q?x?=") == "=?no-such?q?x?="


def test_part_text_and_body_text() -> None:
    multipart = _message(
        b"Content-Type: multipart/mixed; boundary=b\n\n--b\n"
        b"Content-Type: text/plain\n\n \n--b\n"
        b"Content-Type: text/html\n\n<p>Hello<br>there</p><ul><li>one</li></ul>"
        b"<table><tr><td>a</td><th>b</th></tr></table>\n--b\n"
        b"Content-Type: message/rfc822\n\nSubject: inner\n\ninner body\n--b--\n"
    )
    empty = _message(b"Content-Type: text/plain\n\n")
    nothing = _message(b"Content-Type: multipart/mixed; boundary=b\n\n--b--\n")

    text = body_text(multipart)
    assert text.startswith("Hello\nthere")
    assert "- one" in text
    assert "a b" in text
    assert "inner body" not in text
    assert part_text(multipart) == ""
    assert body_text(empty) == ""
    assert body_text(_message(b"Subject: x\n\nline 1\r\nline 2\r\n")) == (
        "line 1\nline 2\n"
    )
    assert body_text(nothing) == ""


def test_html_to_text_skips_scripts_and_survives_broken_markup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert html_to_text("<style>p{}</style><p>Text</p></style>") == "Text\n"

    def broken(_self: object, _data: str) -> None:
        raise AssertionError("bad markup")

    monkeypatch.setattr(text_module._TextExtractor, "feed", broken)
    assert html_to_text("<p>a &amp; b</p>") == "a & b\n"


def test_iter_attachments_names_every_kind() -> None:
    message = _message(
        b"Content-Type: multipart/mixed; boundary=b\n\n--b\n"
        b"Content-Type: text/plain\n\nbody\n--b\n"
        b"Content-Type: application/rtf\n\n{\\rtf1}\n--b\n"
        b"Content-Type: text/plain\nContent-Disposition: attachment\n\nnotes\n--b\n"
        b'Content-Type: application/pdf; name="=?utf-8?q?R=C3=A9sum=C3=A9.pdf?="\n'
        b"\nPDF\n--b\n"
        b"Content-Type: application/octet-stream\n"
        b"Content-Disposition: attachment; filename*=iso-8859-9''%D6zlem.txt\n"
        b"\nx\n--b\n"
        b"Content-Type: message/rfc822\n\nSubject: Inner news\n\ninner\n--b\n"
        b"Content-Type: message/rfc822; name=named.eml\n\nSubject: x\n\ny\n--b--\n"
    )

    infos = list(iter_attachments(message))

    names = [info.filename for info in infos]
    assert names == [None, "Résumé.pdf", "Özlem.txt", "Inner news.eml", "named.eml"]
    assert infos[0].data == b"notes"
    assert infos[3].content_type == "message/rfc822"
