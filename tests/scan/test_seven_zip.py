"""Mail inside `.7z` archives, read with the optional package py7zr."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from crawler.archives import ExtractionLimits
from crawler.archives import iter_archive_members

from helpers import FakePff
from helpers import make_email
from helpers import outlook_tree
from helpers import write_mbox
from maildepot import IncompleteError
from maildepot import MailData
from maildepot import MailHome
from maildepot._cli import main
from maildepot._scan import find

py7zr = pytest.importorskip("py7zr")

LIMITS = ExtractionLimits()


@pytest.fixture
def packed(tmp_path: Path, fake_pff: FakePff) -> Path:
    """An archive with an mbox file, an Outlook file, two emails and other files."""
    source = tmp_path / "source"
    write_mbox(source / "emma" / "Inbox", [make_email("1"), make_email("2")])
    root, store = outlook_tree()
    fake_pff.add(source / "old" / "ayse.pst", root, store=store)
    (source / "letters").mkdir()
    (source / "letters" / "1.eml").write_bytes(make_email("5"))
    (source / "letters" / "2.eml").write_bytes(make_email("6"))
    (source / "letters" / "empty.txt").write_bytes(b"")
    (source / "large.bin").write_bytes(bytes(range(256)) * 20_000)
    (source / "inner.zip").write_bytes(b"PK")
    target = tmp_path / "in" / "backup.7z"
    target.parent.mkdir()
    with py7zr.SevenZipFile(target, "w") as archive:
        archive.writeall(source, "")
    return target


def _pack(target: Path, names: list[str]) -> None:
    """Write an archive of mbox files with exactly these names."""
    with py7zr.SevenZipFile(target, "w") as archive:
        for number, _name in enumerate(names):
            archive.writestr(make_email(str(number)), f"file-{number}")
        for info, name in zip(archive.header.files_info.files, names, strict=True):
            info["filename"] = name


def test_full_paths_as_names_do_no_harm(tmp_path: Path) -> None:
    names = ["C:/Users/emma/1.eml", "/home/emma/2.eml", "../emma/3.eml", "4.eml"]
    (tmp_path / "in").mkdir()
    _pack(tmp_path / "in" / "full.7z", names)

    report = MailData(tmp_path / "in").merge(tmp_path / "home")

    assert report.failures == {}
    assert report.written == 4
    assert sorted(path.name for path in tmp_path.iterdir()) == ["home", "in"]


def test_files_of_one_name_are_all_read(tmp_path: Path) -> None:
    _pack(tmp_path / "twice.7z", ["mail.eml", "mail.eml", "mail.eml"])
    path = (tmp_path / "twice.7z").as_posix()
    names = [
        member.name for member, _reader in iter_archive_members(path, limits=LIMITS)
    ]

    assert names == ["mail.eml", "mail-01.eml", "mail-02.eml"]
    assert len(list(MailData(path).find())) == 3


def test_the_mail_in_it_is_found_and_merged(packed: Path, tmp_path: Path) -> None:
    data = MailData(packed.parent)

    assert [box.member for box in data] == ["emma/Inbox", "letters/", "old/ayse.pst"]
    assert data.not_opened == [f"{packed.as_posix()}!/inner.zip"]
    report = data.merge(tmp_path / "home")
    single = MailData(packed, kinds="eml").merge(tmp_path / "letters")

    assert report.failures == {}
    checked = MailHome(tmp_path / "home").verify(deep=True)
    # The Outlook file has an item that cannot be read; nothing else is missing.
    assert [problem.kind for problem in checked.problems] == ["unread"]
    assert single.written == 2


def test_one_file_of_several_is_read(packed: Path) -> None:
    for kind, expected in (("mbox", 2), ("pst", 5)):
        found = list(MailData(packed, kinds=kind).find(skip_unreadable=True))
        assert len(found) == expected


def test_reading_can_stop_at_any_point(packed: Path) -> None:
    before = threading.active_count()

    for member, reader in iter_archive_members(packed.as_posix(), limits=LIMITS):
        if member.name == "large.bin":
            assert reader is not None
            assert reader.read(4) == b"\0\1\2\3"
            break
    names = []
    for member, _reader in iter_archive_members(packed.as_posix(), limits=LIMITS):
        names.append(member.name)

    assert threading.active_count() == before
    assert "letters/empty.txt" in names
    assert len(names) == 7


def test_a_piece_is_as_long_as_was_asked_for(packed: Path) -> None:
    only = ["large.bin"]
    pieces: list[bytes] = []
    for _member, reader in iter_archive_members(
        packed.as_posix(), limits=LIMITS, only=only
    ):
        assert reader is not None
        while piece := reader.read(1000):
            pieces.append(piece)

    assert {len(piece) for piece in pieces} == {1000}
    assert b"".join(pieces) == bytes(range(256)) * 20_000


def test_a_damaged_archive_is_named(packed: Path, tmp_path: Path) -> None:
    data = bytearray(packed.read_bytes())
    data[60:90] = b"\xff" * 30
    packed.write_bytes(data)
    (packed.parent / "short.7z").write_bytes(b"7z\xbc\xaf\x27\x1c")

    with pytest.raises(IncompleteError) as caught:
        MailData(packed.parent).merge(tmp_path / "home")

    assert set(caught.value.failed) == {
        packed.as_posix(),
        (packed.parent / "short.7z").as_posix(),
    }


@pytest.mark.parametrize("hides_names", [True, False])
def test_an_encrypted_archive_says_so(tmp_path: Path, *, hides_names: bool) -> None:
    write_mbox(tmp_path / "Inbox", [make_email("1")])
    with py7zr.SevenZipFile(
        tmp_path / "secret.7z", "w", password="x", header_encryption=hides_names
    ) as archive:
        archive.write(tmp_path / "Inbox", "Inbox")

    box = next(iter(MailData(tmp_path / "secret.7z")))

    assert box.error is not None
    assert "encrypted" in box.error


def test_limits_hold(packed: Path) -> None:
    limits = ExtractionLimits(max_members=2)

    box = next(iter(MailData(packed, limits=limits, kinds="pst")))

    assert box.error is not None
    assert "more than 2 members" in box.error


def test_a_link_is_no_mail(tmp_path: Path) -> None:
    write_mbox(tmp_path / "in" / "Inbox", [make_email("1")])
    try:
        (tmp_path / "in" / "Link").symlink_to("Inbox")
    except OSError:
        pytest.skip("this system makes no links")
    with py7zr.SevenZipFile(tmp_path / "a.7z", "w") as archive:
        archive.writeall(tmp_path / "in", "")

    assert [box.member for box in MailData(tmp_path / "a.7z")] == ["Inbox"]


def test_without_py7zr_the_file_is_named(
    packed: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(find, "is_archive_name", lambda _name: False)

    assert MailData(packed.parent).not_opened == [packed.as_posix()]
    assert main(["scan", str(packed.parent), "--no-progress"]) == 0
    assert 'pip install "maildepot[7z]"' in capsys.readouterr().err
