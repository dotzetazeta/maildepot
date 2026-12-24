from __future__ import annotations

from email.message import Message

import pytest

from maildepot._messages.headers import address_of
from maildepot._messages.headers import is_deleted
from maildepot._messages.headers import is_unread
from maildepot._messages.headers import message_folder
from maildepot._messages.headers import parse_headers
from maildepot._messages.headers import without_deleted_mark


def _headers(*lines: str) -> Message:
    return parse_headers("\n".join(lines).encode() + b"\n\n")


def test_a_damaged_mozilla_status_counts_as_none() -> None:
    headers = _headers("X-Mozilla-Status: what", "Status: O")

    assert is_unread(headers)
    assert not is_deleted(headers)


def test_only_a_deleted_message_loses_its_mark() -> None:
    kept = b"Subject: a\n\nX-Mozilla-Status: 0009\n"
    deleted = b"X-Mozilla-Status: 0009\nSubject: a\n\nbody\n"

    assert without_deleted_mark(kept) == kept
    assert without_deleted_mark(deleted) == (
        b"X-Mozilla-Status: 0001\nSubject: a\n\nbody\n"
    )


def test_a_gmail_label_may_have_a_comma() -> None:
    headers = _headers('X-Gmail-Labels: "Work, old",Opened')

    assert message_folder((), None, headers) == ("Work, old",)


@pytest.mark.parametrize(
    ("sender", "address"),
    [
        ("Ali <Ali@Acme.com>", "ali@acme.com"),
        ("Ali@Acme.com", "ali@acme.com"),
        ("Ali", ""),
    ],
)
def test_the_address_of_a_sender(sender: str, address: str) -> None:
    assert address_of(sender) == address
