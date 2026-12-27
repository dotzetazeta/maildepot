"""Name the files after the address of their mail, and lose or overwrite none."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from helpers import PST_HEADER
from helpers import mail_to
from helpers import mbox_bytes
from maildepot import MailData
from maildepot._cli import main
from maildepot._collect.transfer import numbered_for

TAKEOUT = "Takeout/Mail/All mail.mbox"


def _mail_of(address: str, first: int, *, gmail: bool = True) -> bytes:
    headers = [f"Delivered-To: {address}"]
    if gmail:
        headers.append("X-Gmail-Labels: Inbox")
    messages: list[bytes] = []
    for number in range(first, first + 3):
        messages.append(mail_to(number, to=address, headers=tuple(headers)))
    return mbox_bytes(messages)


def _takeout(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(TAKEOUT, content)


def _names(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


@pytest.fixture
def disk(tmp_path: Path) -> Path:
    root = tmp_path / "disk"
    _takeout(root / "takeout-1.zip", _mail_of("emma@example.com", 10))
    _takeout(root / "takeout-2.zip", _mail_of("daniel@example.com", 20))
    _takeout(root / "takeout-3.zip", _mail_of("emma@example.com", 30))
    return root


def test_each_account_has_its_own_numbers(disk: Path, tmp_path: Path) -> None:
    target = tmp_path / "originals"
    data = MailData(disk)
    planned = data.copy_to(target, unpack=True, name_by_account=True, dry_run=True)
    assert not target.exists()

    placed = data.copy_to(target, unpack=True, name_by_account=True)
    again = data.copy_to(target, unpack=True, name_by_account=True)

    assert placed == planned == again
    assert _names(target) == [
        "daniel@example.com-All mail-1.mbox",
        "emma@example.com-All mail-1.mbox",
        "emma@example.com-All mail-2.mbox",
        "mail-files.csv",
    ]


def test_a_merge_of_the_copies_is_the_same(disk: Path, tmp_path: Path) -> None:
    target = tmp_path / "originals"
    MailData(disk).copy_to(target, unpack=True, name_by_account=True)

    for name, source in (("one", disk), ("two", target)):
        MailData(source).merge(tmp_path / name)
        inbox = tmp_path / name / "emma@example.com" / "Inbox"
        assert inbox.read_bytes().count(b"\nMessage-ID:") == 6
        inbox = tmp_path / name / "daniel@example.com" / "Inbox"
        assert inbox.read_bytes().count(b"\nMessage-ID:") == 3


def test_the_name_says_the_email_folder(tmp_path: Path) -> None:
    source = tmp_path / "in" / "emma"
    source.mkdir(parents=True)
    content = _mail_of("emma@example.com", 1, gmail=False)
    (source / "Work.mbox").write_bytes(content)
    first = tmp_path / "first"
    MailData(source).copy_to(first, name_by_account=True)
    assert "emma@example.com-Work-1.mbox" in _names(first)

    # The name does not grow when a copy is copied again.
    second = tmp_path / "second"
    MailData(first).copy_to(second, name_by_account=True)
    assert _names(second) == _names(first)
    (found,) = MailData(second)
    assert (found.account, found.folder) == ("emma@example.com", "Work")


def test_a_file_that_says_nothing_keeps_its_name(tmp_path: Path) -> None:
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "old.pst").write_bytes(PST_HEADER)

    placed = MailData(tmp_path / "in").move_to(tmp_path / "all", name_by_account=True)

    assert [path.name for path in placed.values()] == ["old.pst"]


def test_an_account_map_gives_the_names(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / "in" / name).mkdir(parents=True)
        (tmp_path / "in" / name / "old.pst").write_bytes(PST_HEADER + name.encode())
    accounts = tmp_path / "accounts.json"
    accounts.write_text('{"*.pst": "emma@example.com"}', encoding="utf-8")
    target = tmp_path / "all"

    command = ["scan", str(tmp_path / "in"), "--account-map", str(accounts)]
    code = main([*command, "--copy-to", str(target), "--name-by-account"])

    assert code == 0
    assert _names(target) == [
        "emma@example.com-1.pst",
        "emma@example.com-2.pst",
        "mail-files.csv",
    ]
    assert main([*command, "--name-by-account"]) == 2


def test_a_long_name_keeps_its_number(tmp_path: Path) -> None:
    place = next(numbered_for(tmp_path, "emma@example.com", "x" * 300, "mbox"))

    assert place.name.endswith("x-1.mbox")
    assert len(place.name) < 210
