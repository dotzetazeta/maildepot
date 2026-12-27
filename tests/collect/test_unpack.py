"""Take only the mail files out of archives, and lose or overwrite none."""

from __future__ import annotations

import csv
import gzip
import tarfile
import zipfile
from pathlib import Path

import pytest
from crawler.archives import ExtractionLimits

from helpers import make_email
from helpers import mbox_bytes
from maildepot import ConfigError
from maildepot import IncompleteError
from maildepot import MailData
from maildepot._cli import main
from maildepot._collect import collector
from maildepot._collect import unpack

TAKEOUT = "Takeout/Mail/All mail Including Spam and Trash.mbox"


def _zip(path: Path, files: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            info = zipfile.ZipInfo(name, (2020, 5, 4, 12, 0, 0))
            archive.writestr(info, content)
    return path


def _contents(root: Path) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.name != "mail-files.csv":
            found[path.relative_to(root).as_posix()] = path.read_bytes()
    return found


@pytest.fixture
def disk(tmp_path: Path) -> Path:
    """Two Takeouts with photos, emails of a phone, and a copy on the disk."""
    root = tmp_path / "disk"
    first = mbox_bytes([make_email("1"), make_email("2")])
    _zip(
        root / "Downloads" / "takeout-1.zip",
        {TAKEOUT: first, "Takeout/Photos/beach.jpg": b"\xff\xd8" * 500},
    )
    _zip(root / "takeout-2.zip", {TAKEOUT: mbox_bytes([make_email("3")])})
    _zip(root / "again.zip", {"copy/Mail.mbox": first})
    _zip(
        root / "phone.zip",
        {"sms.xml": b"<sms/>", "mail/1.eml": make_email("4"), "mail/2.eml": b"x"},
    )
    (root / "Inbox").write_bytes(mbox_bytes([make_email("5")]))
    return root


def test_only_the_mail_files_are_taken(disk: Path, tmp_path: Path) -> None:
    before = _contents(disk)
    planned = MailData(disk).copy_to(tmp_path / "all", unpack=True, dry_run=True)
    assert not (tmp_path / "all").exists()

    placed = MailData(disk).copy_to(tmp_path / "all", unpack=True)

    assert placed == planned
    assert _contents(disk) == before
    found = _contents(tmp_path / "all" / "disk")
    assert set(found) == {
        "Inbox",
        f"Downloads/takeout-1/{TAKEOUT}",
        "phone/mail/1.eml",
        "phone/mail/2.eml",
        f"takeout-2/{TAKEOUT}",
    }
    # `again.zip` has the same mail as the first Takeout.
    first = mbox_bytes([make_email("1"), make_email("2")])
    assert found[f"Downloads/takeout-1/{TAKEOUT}"] == first


def test_the_list_says_where_a_file_was(disk: Path, tmp_path: Path) -> None:
    placed = MailData(disk).copy_to(tmp_path / "all", unpack=True)

    with (tmp_path / "all" / "mail-files.csv").open(encoding="utf-8-sig") as handle:
        rows = {row["origin"]: row for row in csv.DictReader(handle)}
    origin = f"{(disk / 'takeout-2.zip').as_posix()}!/{TAKEOUT}"
    assert rows[origin]["action"] == "unpacked"
    assert len(rows[origin]["sha256"]) == 64
    assert len(rows) == len(placed)
    assert placed[Path(origin)].stat().st_mtime > 1_500_000_000


def test_flat_numbers_files_of_one_name(disk: Path, tmp_path: Path) -> None:
    (disk / "again.zip").unlink()
    target = tmp_path / "all"
    target.mkdir()
    name = "All mail Including Spam and Trash"
    (target / f"{name}.mbox").write_text("mine")

    MailData(disk).copy_to(target, unpack=True, flat=True)
    first = _contents(target)
    MailData(disk).copy_to(target, unpack=True, flat=True)

    assert _contents(target) == first
    assert first[f"{name}.mbox"] == b"mine"
    assert f"{name}-01.mbox" in first
    assert f"{name}-02.mbox" in first
    assert "disk/phone/mail/1.eml" in first


def test_a_file_that_is_also_on_the_disk_is_not_unpacked(
    disk: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (disk / "old.mbox").write_bytes(mbox_bytes([make_email("3")]))
    command = ["scan", str(disk), "--copy-to", str(tmp_path / "all"), "--unpack"]

    assert main([*command, "--dry-run", "--no-progress"]) == 0
    planned = capsys.readouterr().out
    assert main([*command, "--no-progress"]) == 0

    assert capsys.readouterr().out == planned
    assert "takeout-2.zip!/" in planned
    assert f"left there, same as {(disk / 'old.mbox').as_posix()}" in planned
    assert "phone.zip!/mail: 2 files" in planned


def test_names_cannot_lead_out_of_the_directory(tmp_path: Path) -> None:
    names = ["../../up.mbox", "/root.mbox", "C:/drive.mbox", "a/../b.mbox", "CON.mbox"]
    files = {}
    for number, name in enumerate(names):
        files[name] = mbox_bytes([make_email(str(number))])
    _zip(tmp_path / "in" / "odd.zip", files)

    placed = MailData(tmp_path / "in").copy_to(tmp_path / "all", unpack=True)

    assert len(placed) == 5
    assert sorted(path.name for path in tmp_path.iterdir()) == ["all", "in"]
    inside = _contents(tmp_path / "all" / "in" / "odd")
    assert set(inside) == {
        "up.mbox",
        "root.mbox",
        "C_/drive.mbox",
        "a/b.mbox",
        "CON_.mbox",
    }


def test_an_archive_named_like_a_file_beside_it(tmp_path: Path) -> None:
    root = tmp_path / "in"
    root.mkdir()
    (root / "Inbox").write_bytes(mbox_bytes([make_email("1")]))
    with gzip.open(root / "Inbox.gz", "wb") as handle:
        handle.write(mbox_bytes([make_email("2")]))
    data = MailData(root)

    planned = data.copy_to(tmp_path / "all", unpack=True, dry_run=True)
    placed = data.copy_to(tmp_path / "all", unpack=True)

    assert placed == planned
    assert set(_contents(tmp_path / "all")) == {"in/Inbox", "in/Inbox-01/Inbox"}


def test_maildir_apple_mail_and_exports_in_a_tar(tmp_path: Path) -> None:
    part = b"Content-Type: text/plain\n\nattached"
    emlx = make_email("3")
    files = {
        "phone/Maildir/cur/1400000000.M1P1.host:2,S": make_email("1"),
        "Work.mbox/mbox": mbox_bytes([make_email("2")]),
        "V10/Box.mbox/Data/Messages/7.emlx": b"%d\n%s" % (len(emlx), emlx),
        "V10/Box.mbox/Data/Messages/7.2.emlxpart": part,
        "V10/Box.mbox/Data/Attachments/7/2/bill.pdf": b"%PDF",
        "V10/other.txt": b"no mail",
    }
    source = tmp_path / "files"
    (tmp_path / "in").mkdir()
    with tarfile.open(tmp_path / "in" / "mac.tar.gz", "w:gz") as archive:
        for number, (name, content) in enumerate(files.items()):
            path = source / str(number)
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(content)
            archive.add(path, name)

    MailData(tmp_path / "in").copy_to(tmp_path / "all", unpack=True)
    MailData(tmp_path / "in").copy_to(tmp_path / "flat", unpack=True, flat=True)

    assert set(_contents(tmp_path / "all" / "in" / "mac")) == {
        "phone/Maildir/cur/1400000000.M1P1.host!2,S",
        "Work.mbox/mbox",
        "V10/Box.mbox/Data/Messages/7.emlx",
        "V10/Box.mbox/Data/Messages/7.2.emlxpart",
        "V10/Box.mbox/Data/Attachments/7/2/bill.pdf",
    }
    assert "Work.mbox" in _contents(tmp_path / "flat")
    packed = MailData(tmp_path / "in").merge(tmp_path / "home-1")
    unpacked = MailData(tmp_path / "all").merge(tmp_path / "home-2")
    assert packed.written == unpacked.written == 3


def test_a_damaged_file_is_named_and_the_rest_is_taken(
    disk: Path, tmp_path: Path
) -> None:
    path = disk / "bad.zip"
    good = mbox_bytes([make_email("7")])
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "bad.mbox", mbox_bytes([make_email("6", body="find me" * 9999)])
        )
        archive.writestr("good.mbox", good)
    data = bytearray(path.read_bytes())
    place = data.rindex(b"find me")
    data[place : place + 4] = b"lose"
    path.write_bytes(data)

    with pytest.raises(IncompleteError) as caught:
        MailData(disk).copy_to(tmp_path / "all", unpack=True)

    assert list(caught.value.failed) == [f"{path.as_posix()}!/bad.mbox"]
    found = _contents(tmp_path / "all" / "disk")
    assert found["bad/good.mbox"] == good
    assert "bad/bad.mbox" not in found
    assert not list((tmp_path / "all").glob(".maildepot-*"))


def test_what_goes_wrong_leaves_no_half_file(
    disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def stop(*_args: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(unpack, "move_file", stop)

    with pytest.raises(KeyboardInterrupt):
        MailData(disk).copy_to(tmp_path / "all", unpack=True)

    assert list(_contents(tmp_path / "all")) == ["disk/Inbox"]


def test_an_archive_that_changed_since_the_scan(disk: Path, tmp_path: Path) -> None:
    data = MailData(disk)
    assert len(data) == 5
    _zip(disk / "takeout-2.zip", {"nothing.txt": b"x"})
    (disk / "phone.zip").write_bytes(b"PK")

    with pytest.raises(IncompleteError) as caught:
        data.copy_to(tmp_path / "all", unpack=True)

    assert set(caught.value.failed) == {
        f"{(disk / 'takeout-2.zip').as_posix()}!/{TAKEOUT}",
        f"{(disk / 'phone.zip').as_posix()}!/mail/",
    }


def test_the_limits_of_the_caller_hold(disk: Path, tmp_path: Path) -> None:
    limits = ExtractionLimits(max_total_bytes=300)

    with pytest.raises(IncompleteError) as caught:
        MailData(disk, limits=limits).copy_to(tmp_path / "all", unpack=True)

    assert "more than 300 uncompressed bytes" in str(caught.value.failed)


def test_the_size_of_an_archive_is_not_limited(tmp_path: Path) -> None:
    # Before 2.2.0, a Takeout with more than 16 GB could not be merged.
    limits = MailData(tmp_path)._settings.limits

    assert limits.max_total_bytes is None
    assert limits.max_members is None
    assert limits.max_ratio == 200


def test_unpack_is_only_for_copies(
    disk: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from maildepot._collect.collect import collect_files
    from maildepot._collect.collector import CollectOptions

    with pytest.raises(ConfigError):
        collect_files([], [disk], tmp_path, CollectOptions(move=True, unpack=True))
    command = ["scan", str(disk), "--unpack"]
    assert main([*command, "--move-to", str(tmp_path / "all")]) == 2
    assert main(command) == 2
    assert "--unpack needs --copy-to" in capsys.readouterr().err


def test_a_reason_has_words() -> None:
    assert collector.failure_reason(EOFError()) == "EOFError"


def test_names_that_differ_only_in_case(tmp_path: Path) -> None:
    for number, name in enumerate(("INBOX", "Inbox", "inbox")):
        content = mbox_bytes([make_email(str(number))])
        _zip(tmp_path / "in" / f"{number}.zip", {name: content})
    data = MailData(tmp_path / "in")

    first = data.copy_to(tmp_path / "all", unpack=True, flat=True)
    second = data.copy_to(tmp_path / "all", unpack=True, flat=True)

    assert second == first
    names = [path.name for path in first.values()]
    assert names == ["INBOX", "Inbox-01", "inbox-02"]


def test_a_file_left_by_an_interruption_is_no_problem(
    disk: Path, tmp_path: Path
) -> None:
    (tmp_path / "all").mkdir()
    left = tmp_path / "all" / ".maildepot-unpacking"
    left.write_bytes(b"half")

    placed = MailData(disk).copy_to(tmp_path / "all", unpack=True)

    assert len(placed) == 5
    assert left.read_bytes() == b"half"
    assert len(_contents(tmp_path / "all")) == 6
