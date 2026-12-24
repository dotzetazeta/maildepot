from __future__ import annotations

import datetime
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from helpers import FakePff
from helpers import find_test_sources
from helpers import make_email
from helpers import outlook_tree
from helpers import write_mbox
from maildepot._exceptions import SearchIndexError
from maildepot._scan.copies import mark_copies
from maildepot._scan.find import find_sources
from maildepot._search.filters import MessageFilter
from maildepot._search.index import build_index
from maildepot._search.index import load_messages
from maildepot._search.index import search_index


def test_index_finds_what_find_finds(tmp_path: Path) -> None:
    index = tmp_path / "index.sqlite"
    report = build_index(index, find_test_sources(tmp_path))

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
    build_index(index, find_test_sources(tmp_path))

    found = list(search_index(index))

    assert found[0].subject == "Invoice 2018"
    last = found[-1]
    assert last.subject == "Ekstre"
    assert last.date is not None
    assert last.date.strftime("%H:%M %z") == "09:00 +0300"


def test_index_reads_only_changed_sources_again(tmp_path: Path) -> None:
    index = tmp_path / "index.sqlite"
    build_index(index, find_test_sources(tmp_path))
    inbox = tmp_path / "src" / "b" / "Sent"
    write_mbox(inbox, [make_email("7"), make_email("8")])
    os.utime(inbox, (1, 1))

    report = build_index(index, mark_copies(find_sources([tmp_path / "src"])))

    assert (report.indexed, report.unchanged, report.messages) == (1, 1, 2)
    assert len(list(search_index(index, unique=False))) == 5


def test_load_messages_reads_the_data(tmp_path: Path) -> None:
    index = tmp_path / "index.sqlite"
    build_index(index, find_test_sources(tmp_path))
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


def test_index_holds_outlook_files_and_skips_what_it_cannot_read(
    tmp_path: Path, fake_pff: FakePff, caplog: pytest.LogCaptureFixture
) -> None:
    root, store = outlook_tree()
    fake_pff.add(tmp_path / "src" / "ayse.pst", root, store=store)
    fake_pff.add(tmp_path / "src" / "broken.pst", outlook_tree()[0])
    fake_pff.stores.popitem()
    shutil.copy(tmp_path / "src" / "ayse.pst", tmp_path / "src" / "copy.pst")
    index = tmp_path / "index.sqlite"
    sources = mark_copies(find_sources([tmp_path / "src"]))

    report = build_index(index, sources)
    found = list(search_index(index, MessageFilter(subjects=("greetings",))))
    loaded = list(load_messages(found))

    assert (report.indexed, report.failed, report.messages) == (1, 1, 5)
    assert [message.subject for message in found] == ["Greetings"]
    assert b"Body of message 2." in loaded[0].data


def test_load_messages_warns_about_changed_and_unreadable_sources(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    index = tmp_path / "index.sqlite"
    build_index(index, find_test_sources(tmp_path))
    listed = list(search_index(index))
    inbox = Path(listed[0].source.path)
    write_mbox(inbox, [make_email("other")])
    gone = Path(listed[-1].source.path)

    loaded = list(load_messages(listed[:1]))
    gone.unlink()
    lost = list(load_messages(listed[-1:]))

    assert loaded == [] and lost == []
    assert "indexed messages not found" in caplog.text


def test_search_index_filters_by_columns_and_fields(tmp_path: Path) -> None:
    index = tmp_path / "index.sqlite"
    build_index(index, find_test_sources(tmp_path))
    after = datetime.datetime(2019, 1, 1)
    before = datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc)

    def subjects(message_filter: MessageFilter) -> list[str]:
        return [found.subject for found in search_index(index, message_filter)]

    everything = subjects(MessageFilter())
    assert subjects(MessageFilter(min_size=1, max_size=10**9)) == everything
    assert "Invoice 2018" not in subjects(MessageFilter(after=after, before=before))
    assert subjects(MessageFilter(unread=True, max_size=1)) == []
    assert subjects(MessageFilter(texts=("!!!",), bodies=("   ",))) == []
    assert subjects(MessageFilter(recipients=('"quoted"',))) == []


def test_search_index_refuses_an_index_of_another_kind(tmp_path: Path) -> None:
    index = tmp_path / "index.sqlite"
    build_index(index, [])
    with sqlite3.connect(index) as connection:
        connection.execute("UPDATE meta SET value = '0' WHERE key = 'schema'")
    connection.close()
    other = tmp_path / "other.sqlite"
    build_index(other, [])
    with sqlite3.connect(other) as connection:
        connection.execute("UPDATE meta SET value = 'x' WHERE key = 'application'")
    connection.close()
    empty = tmp_path / "empty.sqlite"
    sqlite3.connect(empty).close()

    with pytest.raises(SearchIndexError, match="build it again"):
        list(search_index(index))
    with pytest.raises(SearchIndexError, match="not a maildepot"):
        list(search_index(other))
    with pytest.raises(SearchIndexError, match="no search index"):
        list(search_index(empty))
