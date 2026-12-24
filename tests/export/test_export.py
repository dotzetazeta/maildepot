from __future__ import annotations

import csv
from pathlib import Path

import pytest

from helpers import find_test_sources
from maildepot._exceptions import ExportError
from maildepot._export.attachments import AttachmentStore
from maildepot._export.emails import Exporter
from maildepot._search.filters import MessageFilter
from maildepot._search.find import find_messages


def _found(tmp_path: Path) -> list:
    return list(find_messages(find_test_sources(tmp_path), MessageFilter()))


def test_export_eml_keeps_bytes_and_names_by_date(tmp_path: Path) -> None:
    found = _found(tmp_path)
    exporter = Exporter(tmp_path / "out", "eml")

    for message in found:
        exporter.add(message)
    exporter.close()

    names = sorted(path.name for path in exporter.files)
    assert names[0] == "2018-01-01 1000 Invoice 2018.eml"
    assert exporter.files[0].read_bytes() == found[0].data
    assert exporter.files[0].parent.parts[-2:] == ("a", "Inbox")


def test_export_markdown_and_text_hold_the_body(tmp_path: Path) -> None:
    found = _found(tmp_path)
    for export_format in ("md", "txt"):
        exporter = Exporter(tmp_path / export_format, export_format, flat=True)
        for message in found:
            exporter.add(message)
        texts = [path.read_text("utf-8") for path in exporter.files]
        assert any("Hesap özetiniz ektedir." in text for text in texts)
        assert any("ekstre.pdf" in text for text in texts)


def test_export_mbox_writes_one_file_per_folder(tmp_path: Path) -> None:
    exporter = Exporter(tmp_path / "out", "mbox")

    for message in _found(tmp_path):
        exporter.add(message)
    exporter.close()

    assert exporter.files == [tmp_path / "out" / "a" / "Inbox"]
    assert exporter.files[0].read_bytes().count(b"\nFrom ") + 1 == 3


def test_export_with_attachments_and_dry_run(tmp_path: Path) -> None:
    found = _found(tmp_path)
    exporter = Exporter(tmp_path / "out", "eml", flat=True, save_attachments=True)
    for message in found:
        exporter.add(message)
    folders = list((tmp_path / "out").glob("* - attachments"))
    assert [path.name for path in folders[0].iterdir()] == ["ekstre.pdf"]

    dry = Exporter(tmp_path / "dry", "eml", dry_run=True)
    dry.add(found[0])
    assert not (tmp_path / "dry").exists()


def test_export_rejects_unknown_formats(tmp_path: Path) -> None:
    with pytest.raises(ExportError):
        Exporter(tmp_path, "docx")


def test_attachment_store_saves_each_content_once(tmp_path: Path) -> None:
    found = [message for message in _found(tmp_path) if message.subject == "Ekstre"]
    store = AttachmentStore(tmp_path / "files")

    assert store.add_all(found[0]) == ["ekstre.pdf"]
    assert store.add_all(found[0]) == ["ekstre.pdf"]
    store.close()

    assert store.files == 1
    assert store.duplicates == 1
    with (tmp_path / "files" / "manifest.csv").open(encoding="utf-8-sig") as handle:
        rows = list(csv.reader(handle))
    assert rows[0][:2] == ["file", "attached_as"]
    assert [row[0] for row in rows[1:]] == ["ekstre.pdf", "ekstre.pdf"]
