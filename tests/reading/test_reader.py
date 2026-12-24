from __future__ import annotations

import shutil
import zipfile
from collections import namedtuple
from pathlib import Path

import pytest

from helpers import FakePff
from helpers import make_email
from helpers import outlook_tree
from helpers import write_maildir
from helpers import write_mbox
from maildepot._reading.item import SourceItem
from maildepot._reading.reader import SourceReader
from maildepot._reading.reader import _strip_from_line
from maildepot._reading.reader import _with_status
from maildepot._scan.find import find_sources


def _zipped_pst(tmp_path: Path, fake_pff: FakePff) -> Path:
    root, store = outlook_tree()
    pst = fake_pff.add(tmp_path / "ayse.pst", root, store=store)
    archive = tmp_path / "src" / "backup.zip"
    archive.parent.mkdir()
    with zipfile.ZipFile(archive, "w") as zip_file:
        zip_file.write(pst, "ayse.pst")
    return archive


def test_folder_counts_of_an_outlook_file_in_an_archive(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    _zipped_pst(tmp_path, fake_pff)
    (source,) = find_sources([tmp_path / "src"])
    reader = SourceReader(temporary_dir=tmp_path / "unpacked")

    counts = reader.folder_counts(source)

    assert counts[0] == (("Posteingang",), 3)
    assert list((tmp_path / "unpacked").iterdir()) == []


def test_reading_an_archived_outlook_file_needs_room_to_unpack(
    tmp_path: Path, fake_pff: FakePff, monkeypatch: pytest.MonkeyPatch
) -> None:
    _zipped_pst(tmp_path, fake_pff)
    (source,) = find_sources([tmp_path / "src"])
    usage = namedtuple("usage", "total used free")

    with SourceReader() as reader:
        assert reader.folder_counts(source)[0] == (("Posteingang",), 3)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage(0, 0, 1024))
    with pytest.raises(OSError, match="not enough free space"):
        list(SourceReader(temporary_dir=tmp_path / "tmp").iter_items(source))


def test_a_missing_archive_member_is_reported(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    _zipped_pst(tmp_path, fake_pff)
    write_mbox(tmp_path / "box" / "Inbox", [make_email("1")])
    with zipfile.ZipFile(tmp_path / "src" / "mail.zip", "w") as zip_file:
        zip_file.write(tmp_path / "box" / "Inbox", "Inbox")
    mbox, pst = sorted(find_sources([tmp_path / "src"]), key=lambda s: s.is_pst)
    # The archives change after they were found: their mailboxes are gone.
    for archive in (tmp_path / "src").iterdir():
        with zipfile.ZipFile(archive, "w") as zip_file:
            zip_file.writestr("other.txt", b"x")
    reader = SourceReader(temporary_dir=tmp_path / "tmp")

    with pytest.raises(FileNotFoundError, match="member not found"):
        reader.folder_counts(pst)
    with pytest.raises(FileNotFoundError, match="member not found"):
        list(reader.iter_items(mbox))
    with pytest.raises(ValueError, match="not a PST"):
        reader.folder_counts(mbox)


def test_maildir_and_eml_files_inside_an_archive(tmp_path: Path) -> None:
    write_maildir(
        tmp_path / "box" / "Maildir",
        {
            "cur/1700000000.M1P1.host!2,": make_email("m1"),
            "new/1700000001.M2P1.host": make_email("m2"),
        },
    )
    (tmp_path / "box" / "Saved").mkdir()
    (tmp_path / "box" / "Saved" / "one.eml").write_bytes(make_email("e1"))
    (tmp_path / "src").mkdir()
    with zipfile.ZipFile(tmp_path / "src" / "box.zip", "w") as zip_file:
        for path in sorted((tmp_path / "box").rglob("*")):
            zip_file.write(path, path.relative_to(tmp_path / "box").as_posix())
    reader = SourceReader()

    items: list[SourceItem] = []
    for source in find_sources([tmp_path / "src"]):
        items.extend(reader.iter_items(source))

    assert len(items) == 3
    statuses = sorted(item.data.split(b"\n", 1)[0] for item in items)
    assert statuses[0] == b"From: Ali Veli <ali@acme.com>"
    assert b"Status: O" in statuses


def test_with_status_keeps_existing_headers_and_line_ends() -> None:
    crlf = make_email("1").replace(b"\n", b"\r\n")
    flagged = b"Status: R\n" + make_email("2")

    assert _with_status("1.host:2,S", crlf).startswith(b"Status: RO\r\n")
    assert _with_status("2.host:2,S", flagged) == flagged
    assert _with_status("3.host", crlf) == crlf
    assert _with_status("4.host:2,", b"Subject: x") == b"Status: O\nSubject: x"


def test_strip_from_line_needs_a_whole_line() -> None:
    assert _strip_from_line(b"From - x") == b"From - x"
    assert _strip_from_line(b"From - x\nSubject: y") == b"Subject: y"
