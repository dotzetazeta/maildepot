from __future__ import annotations

from email.message import Message

import pytest

from helpers import bag
from helpers import text_value
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.properties import PR_SENDER_ADDRTYPE
from maildepot._outlook.properties import PR_SENDER_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_SENDER_SMTP_ADDRESS
from maildepot._outlook.properties import PR_SENT_REPRESENTING_EMAIL_ADDRESS
from maildepot._owners.addresses import is_bulk_mail
from maildepot._owners.addresses import sender_keys


@pytest.mark.parametrize(
    ("values", "keys"),
    [
        ({PR_SENDER_SMTP_ADDRESS: "Ali@Acme.com"}, ["ali@acme.com"]),
        ({PR_SENDER_EMAIL_ADDRESS: "Ali@Acme.com"}, ["ali@acme.com"]),
        (
            {PR_SENDER_EMAIL_ADDRESS: "/O=ACME/CN=ALI", PR_SENDER_ADDRTYPE: "EX"},
            ["ex:/o=acme/cn=ali"],
        ),
        (
            {
                PR_SENT_REPRESENTING_EMAIL_ADDRESS: "boss@acme.com",
                PR_SENDER_EMAIL_ADDRESS: "ali@acme.com",
            },
            ["boss@acme.com"],
        ),
        ({}, []),
    ],
)
def test_an_outlook_item_without_from_names_its_sender(
    values: dict[int, str], keys: list[str]
) -> None:
    properties = bag({number: text_value(text) for number, text in values.items()})

    assert sender_keys(Message(), MapiMessage(properties)) == keys


@pytest.mark.parametrize(
    ("name", "value", "is_bulk"),
    [
        ("Precedence", "bulk", True),
        ("Auto-Submitted", "auto-replied", True),
        ("Auto-Submitted", "no", False),
    ],
)
def test_bulk_mail_is_known_by_its_headers(
    name: str, value: str, is_bulk: bool
) -> None:
    headers = Message()
    headers[name] = value

    assert is_bulk_mail(headers) is is_bulk
