from __future__ import annotations

import io

import pytest

from helpers import _Reader
from maildepot._messages import mbox as mbox_module
from maildepot._messages.mbox import iter_mbox
from maildepot._messages.mbox import quote_from_lines
from maildepot._messages.mbox import unquote_from_lines


def test_iter_mbox_splits_messages_and_keeps_bytes() -> None:
    first = b"Subject: one\n\nbody\n>From the start\n"
    second = b"Subject: two\r\n\r\nbody two\r\n"
    data = (
        b"From - Mon Jan 01 00:00:00 2024\n"
        + first
        + b"\nFrom - Tue Jan 02 00:00:00 2024\r\n"
        + second
    )

    messages = list(iter_mbox(_Reader(data)))

    assert [message.data for message in messages] == [first, second]
    assert messages[1].from_line == b"From - Tue Jan 02 00:00:00 2024"


def test_from_quoting_round_trips() -> None:
    body = b"From me\n>From you\nFromage\n"
    quoted = quote_from_lines(body)
    assert quoted == b">From me\n>>From you\nFromage\n"
    assert unquote_from_lines(quoted) == body


@pytest.mark.parametrize("chunk", [1, 2, 3, 7, 64])
def test_iter_mbox_finds_separators_across_chunks(
    chunk: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mbox_module, "_CHUNK_BYTES", chunk)
    data = (
        b"junk\nFrom not a separator\n\nFrom - first\nSubject: a\n\nbody\n"
        b"From inside\n\r\nFrom - second\r\nSubject: b\r\n\r\n\r\n"
        b"From - third\n\nFrom - fourth"
    )

    messages = list(iter_mbox(io.BytesIO(data)))

    assert [message.from_line for message in messages] == [
        b"From - first",
        b"From - second",
        b"From - third",
        b"From - fourth",
    ]
    assert messages[0].data == b"Subject: a\n\nbody\nFrom inside\n"
    assert messages[1].data == b"Subject: b\r\n\r\n"
    assert messages[2].data == b""
    assert messages[3].data == b""
