"""A later merge can keep the contacts and appointments that the first left out."""

from __future__ import annotations

import sqlite3
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from helpers import PR_BODY
from helpers import PR_DISPLAY_NAME
from helpers import PR_MESSAGE_CLASS
from helpers import PR_SUBJECT
from helpers import FakePff
from helpers import FakePffFolder
from helpers import FakePffMessage
from helpers import pst_mail
from helpers import text_value
from maildepot import Mailbox
from maildepot import MailData
from maildepot import MergeReport
from maildepot._reading.reader import SourceItem
from maildepot._reading.reader import SourceReader


def _item(message_class: str, name: str) -> FakePffMessage:
    return FakePffMessage(
        {
            PR_MESSAGE_CLASS: text_value(message_class),
            PR_SUBJECT: text_value(name),
            PR_DISPLAY_NAME: text_value(name),
            PR_BODY: text_value(f"About {name}"),
        }
    )


@pytest.fixture
def outlook(tmp_path: Path, fake_pff: FakePff) -> Path:
    items: list[FakePffMessage | None] = [
        pst_mail(1),
        _item("IPM.Contact", "Daniel Reed"),
        _item("IPM.Contact", "Grace Hill"),
        _item("IPM.StickyNote", "Shopping"),
    ]
    top = FakePffFolder("Top", [], [FakePffFolder("Inbox", items)])
    root = FakePffFolder(None, [], [top])
    return fake_pff.add(tmp_path / "in" / "outlook.pst", root)


def _merge(
    tmp_path: Path, source: Path, **options: str | bool | int | list[str]
) -> MergeReport:
    return MailData(source).merge(tmp_path / "home", **options)  # type: ignore[arg-type]


def test_a_later_include_is_read_from_merged_files(
    tmp_path: Path, outlook: Path
) -> None:
    first = _merge(tmp_path, outlook)
    contacts = _merge(tmp_path, outlook, include="contacts")
    everything = _merge(tmp_path, outlook, include="all")
    again = _merge(tmp_path, outlook, include="all")

    assert (first.items, first.skipped) == ({}, 3)
    assert (contacts.items, contacts.skipped, contacts.added) == ({"contacts": 2}, 1, 0)
    assert contacts.results[0].status == "merged"
    assert (everything.items, everything.skipped) == ({"notes": 1}, 0)
    assert (again.items, again.results[0].status) == ({}, "done")
    assert again.results[0].items == 3
    cards = list((tmp_path / "home" / "_items").rglob("*.vcf"))
    assert cards[0].read_text(encoding="utf-8").count("BEGIN:VCARD") == 2


def test_a_dry_run_counts_them_and_writes_nothing(
    tmp_path: Path, outlook: Path
) -> None:
    _merge(tmp_path, outlook)

    planned = _merge(tmp_path, outlook, include="contacts", dry_run=True)

    assert planned.items == {"contacts": 2}
    assert not (tmp_path / "home" / "_items").exists()


def test_a_home_of_an_older_version_is_completed_without_doubles(
    tmp_path: Path, outlook: Path
) -> None:
    _merge(tmp_path, outlook, include="contacts")
    state = sqlite3.connect(tmp_path / "home" / "_maildepot" / "state.sqlite")
    state.execute("ALTER TABLE sources DROP COLUMN included")
    state.commit()
    state.close()

    report = _merge(tmp_path, outlook, include=["contacts", "notes"])

    assert report.items == {"notes": 1}
    assert (report.results[0].items, report.skipped) == (3, 0)


def test_an_outlook_file_in_an_archive_is_read_again_too(
    tmp_path: Path, outlook: Path
) -> None:
    packed = tmp_path / "old.zip"
    with zipfile.ZipFile(packed, "w") as archive:
        archive.write(outlook, "outlook.pst")

    _merge(tmp_path, packed)

    assert _merge(tmp_path, packed, include="notes").items == {"notes": 1}


def test_a_stopped_run_that_goes_on_with_more_kinds_misses_none(
    tmp_path: Path, outlook: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = SourceReader.iter_items

    def stops(
        self: SourceReader, source: Mailbox, *, start: int = 0
    ) -> Iterator[SourceItem]:
        for item in read(self, source, start=start):
            if item.number == 4:
                raise KeyboardInterrupt
            yield item

    with monkeypatch.context() as patched:
        patched.setattr(SourceReader, "iter_items", stops)
        with pytest.raises(KeyboardInterrupt):
            _merge(tmp_path, outlook, checkpoint_every=1)

    report = _merge(tmp_path, outlook, include="all")

    assert report.items == {"contacts": 2, "notes": 1}
    assert report.skipped == 0


def test_a_file_that_cannot_be_read_again_is_named(
    tmp_path: Path, outlook: Path, fake_pff: FakePff
) -> None:
    _merge(tmp_path, outlook)
    stores = dict(fake_pff.stores)
    fake_pff.stores.clear()

    report = MailData(outlook)
    with pytest.raises(Exception, match=r"outlook\.pst"):
        report.merge(tmp_path / "home", include="notes")
    fake_pff.stores.update(stores)

    assert _merge(tmp_path, outlook, include="notes").items == {"notes": 1}
