"""An archive is unpacked once, however many mailboxes it holds."""

from __future__ import annotations

import io
import shutil
import tarfile
import zipfile
from collections import namedtuple
from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot._merge.options import MergeOptions
from maildepot._merge.run import merge_mailboxes
from maildepot._merge.verify import verify_tree
from maildepot._reading import reader as reader_module
from maildepot._reading import unpacking as unpacking_module
from maildepot._reading.reader import SourceReader
from maildepot._scan.find import find_sources
from maildepot._search.find import find_messages


def _tar(path: Path, members: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


def _mbox(tmp_path: Path, name: str, count: int) -> bytes:
    path = tmp_path / "scratch" / name
    messages: list[bytes] = []
    for number in range(count):
        messages.append(make_email(f"{name}-{number}", subject=f"{name}-{number}"))
    write_mbox(path, messages)
    return path.read_bytes()


def _members(tmp_path: Path) -> dict[str, bytes]:
    return {
        "a/Inbox": _mbox(tmp_path, "Inbox", 3),
        "a/Sent": _mbox(tmp_path, "Sent", 2),
        "letters/1.eml": make_email("e1", subject="e1"),
        "letters/readme.txt": b"not mail",
        "letters/2.eml": make_email("e2", subject="e2"),
        "md/cur/1262304000.M1.host": make_email("d1", subject="d1"),
        "md/new/1262304001.M2.host": make_email("d2", subject="d2"),
        "md/new/index.lock": b"\0\0",
    }


def _count_passes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    passes: list[str] = []
    original = unpacking_module.iter_archive_members

    def count(path: str, **options: object) -> object:
        passes.append(path)
        return original(path, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(unpacking_module, "iter_archive_members", count)
    monkeypatch.setattr(reader_module, "iter_archive_members", count)
    return passes


def _subjects(source: Path, temporary_dir: Path | None = None) -> list[str]:
    found: list[str] = []
    sources = find_sources([source])
    for message in find_messages(sources, temporary_dir=temporary_dir):
        found.append(message.subject)
    return sorted(found)


EXPECTED = ["Inbox-0", "Inbox-1", "Inbox-2", "Sent-0", "Sent-1", "d1", "d2", "e1", "e2"]


def test_the_mailboxes_of_a_tar_gz_archive_are_read_in_one_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tar(tmp_path / "src" / "old.tar.gz", _members(tmp_path))
    passes = _count_passes(monkeypatch)
    unpacked = tmp_path / "unpacked"

    assert _subjects(tmp_path / "src", unpacked) == EXPECTED

    assert len(passes) == 1
    assert list(unpacked.iterdir()) == []


def test_a_merge_with_addresses_and_a_check_read_an_archive_once_each(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tar(tmp_path / "src" / "old.tar.gz", _members(tmp_path))
    sources = find_sources([tmp_path / "src"])
    passes = _count_passes(monkeypatch)

    report = merge_mailboxes(sources, tmp_path / "mail")
    assert (report.written, len(passes)) == (9, 1)

    assert verify_tree(tmp_path / "mail", deep=True).is_ok
    assert len(passes) == 2


def test_a_zip_archive_with_message_files_is_read_in_one_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "src").mkdir()
    with zipfile.ZipFile(tmp_path / "src" / "old.zip", "w") as archive:
        for name, data in _members(tmp_path).items():
            archive.writestr(name, data)
    passes = _count_passes(monkeypatch)

    assert _subjects(tmp_path / "src") == EXPECTED
    assert len(passes) == 1


def test_an_archive_is_read_piece_by_piece_when_the_disk_is_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tar(tmp_path / "src" / "old.tar.gz", _members(tmp_path))
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage(0, 0, 1024))
    passes = _count_passes(monkeypatch)

    assert _subjects(tmp_path / "src") == EXPECTED
    assert len(passes) == 4


def test_a_damaged_archive_gives_the_mail_before_the_damage(tmp_path: Path) -> None:
    path = tmp_path / "src" / "old.tar.gz"
    _tar(path, _members(tmp_path))
    sources = find_sources([tmp_path / "src"])
    # Damaged after it was found, as by a download that goes on.
    data = {name: value for name, value in _members(tmp_path).items() if name[0] == "a"}
    _tar(path, data)

    options = MergeOptions(name_by_address=False)
    report = merge_mailboxes(sources, tmp_path / "mail", options)

    assert report.written == 5
    statuses = {result.source.member: result.status for result in report.results}
    assert statuses["a/Inbox"] == "merged"
    assert statuses["a/Sent"] == "merged"


def test_a_cut_off_archive_fails_what_it_does_not_reach(tmp_path: Path) -> None:
    path = tmp_path / "src" / "old.tar.gz"
    noise = "".join(f"{number * 7919 % 65536:04x}" for number in range(60_000))
    members = _members(tmp_path)
    members["z/Big"] = _mbox(tmp_path, "Big", 1) + noise.encode()
    _tar(path, members)
    sources = find_sources([tmp_path / "src"])
    data = path.read_bytes()
    path.write_bytes(data[: len(data) - 20_000])

    failed: dict[str, str] = {}
    subjects = [found.subject for found in find_messages(sources, failed=failed)]

    assert "Inbox-2" in subjects
    assert "Sent-1" in subjects
    assert f"{path.as_posix()}!/z/Big" in failed


def test_a_message_file_that_cannot_be_read_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Broken:
        def read(self, _size: int = -1) -> bytes:
            raise OSError("bad block")

    _tar(tmp_path / "src" / "old.tar.gz", _members(tmp_path))
    sources = find_sources([tmp_path / "src"])
    original = unpacking_module.iter_archive_members

    def break_one(path: str, **options: object) -> object:
        for member, reader in original(path, **options):  # type: ignore[arg-type]
            yield member, Broken() if member.name.endswith("1.eml") else reader

    monkeypatch.setattr(unpacking_module, "iter_archive_members", break_one)
    errors: list[str | None] = []
    with SourceReader() as reader:
        reader.expect(sources)
        for source in sources:
            for item in reader.iter_items(source):
                if item.error is not None:
                    errors.append(item.error)

    assert errors == ["1.eml cannot be read: bad block"]
