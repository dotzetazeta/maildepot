from __future__ import annotations

import os
from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot import MessageFilter
from maildepot import SearchIndexError
from maildepot import build_index
from maildepot import find_sources
from maildepot import load_messages
from maildepot import mark_copies
from maildepot import search_index
from test_find import _sources


def test_index_finds_what_find_finds(tmp_path: Path) -> None:
    index = tmp_path / "index.sqlite"
    report = build_index(index, _sources(tmp_path))

    assert report.indexed == 2
    assert report.messages == 4
    subjects = [
        found.subject
        for found in search_index(index, MessageFilter(subjects=("cagri",)))
    ]
    assert subjects == ["Çağrı notları"]
    names = MessageFilter(attachment_names=("*.pdf",))
    assert [found.subject for found in search_index(index, names)] == ["Ekstre"]
    regex = MessageFilter(subjects=(r"invoice \d+",), regex=True)
    assert [found.subject for found in search_index(index, regex)] == ["Invoice 2018"]


def test_index_lists_by_date_and_keeps_the_time_zone(tmp_path: Path) -> None:
    index = tmp_path / "index.sqlite"
    build_index(index, _sources(tmp_path))

    found = list(search_index(index))

    assert found[0].subject == "Invoice 2018"
    last = found[-1]
    assert last.subject == "Ekstre"
    assert last.date is not None
    assert last.date.strftime("%H:%M %z") == "09:00 +0300"


def test_index_reads_only_changed_sources_again(tmp_path: Path) -> None:
    index = tmp_path / "index.sqlite"
    build_index(index, _sources(tmp_path))
    inbox = tmp_path / "src" / "b" / "Sent"
    write_mbox(inbox, [make_email("7"), make_email("8")])
    os.utime(inbox, (1, 1))

    report = build_index(index, mark_copies(find_sources([tmp_path / "src"])))

    assert (report.indexed, report.unchanged, report.messages) == (1, 1, 2)
    assert len(list(search_index(index, unique=False))) == 5


def test_load_messages_reads_the_data(tmp_path: Path) -> None:
    index = tmp_path / "index.sqlite"
    build_index(index, _sources(tmp_path))
    listed = list(search_index(index, MessageFilter(senders=("bank",))))

    loaded = list(load_messages(listed))

    assert len(loaded) == 1
    assert b"ekstre.pdf" in loaded[0].data


def test_search_index_needs_an_index(tmp_path: Path) -> None:
    with pytest.raises(SearchIndexError):
        list(search_index(tmp_path / "missing.sqlite"))
    other = tmp_path / "other.sqlite"
    other.write_bytes(b"not a database at all, just text" * 10)
    with pytest.raises(SearchIndexError):
        build_index(other, [])
