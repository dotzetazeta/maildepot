from __future__ import annotations

from email import policy
from email.parser import BytesParser

import pytest

from helpers import PARSE_SAMPLES
from helpers import _slow_summary
from helpers import _with_attachment
from helpers import make_email
from maildepot._messages.duplicates import fingerprint
from maildepot._messages.duplicates import parse_message
from maildepot._messages.duplicates import summarize


def test_fingerprint_ignores_status_headers_and_structure() -> None:
    plain = make_email("123@acme.com")
    other = make_email("123@ACME.COM", extra="X-Mozilla-Status: 0001\nStatus: RO")
    assert fingerprint(plain) == fingerprint(other)


def test_fingerprint_includes_attachments() -> None:
    first = _with_attachment(b"version 1")
    second = _with_attachment(b"version 2")
    assert fingerprint(first) != fingerprint(second)
    assert fingerprint(first) == fingerprint(_with_attachment(b"version 1"))


def test_fingerprint_without_message_id_uses_content() -> None:
    assert fingerprint(make_email(None)) == fingerprint(make_email(None))
    assert fingerprint(make_email(None)) != fingerprint(make_email(None, body="Hi"))


def test_summarize_decodes_raw_8bit_subjects() -> None:
    utf8 = "Subject: Toplant\u0131 \u0131ş\u0131k\n\nx\n".encode()
    windows = "Subject: Café\n\nx\n".encode("cp1252")

    assert summarize(utf8, quoted=False).subject == "Toplant\u0131 \u0131ş\u0131k"
    assert summarize(windows, quoted=False).subject == "Café"


@pytest.mark.parametrize("data", PARSE_SAMPLES)
def test_parse_message_matches_the_standard_parser(data: bytes) -> None:
    fast = parse_message(data)
    slow = BytesParser(policy=policy.compat32).parsebytes(data)

    assert summarize(data, quoted=False) == _slow_summary(data)
    assert [part.get_content_type() for part in fast.walk()] == [
        part.get_content_type() for part in slow.walk()
    ]
    for fast_part, slow_part in zip(fast.walk(), slow.walk(), strict=True):
        if not fast_part.is_multipart():
            assert fast_part.get_payload(decode=True) == slow_part.get_payload(
                decode=True
            )
