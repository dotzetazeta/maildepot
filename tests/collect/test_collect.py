"""Copy and move the files found. No file may ever be lost or overwritten."""

from __future__ import annotations

import csv
import errno
import os
import shutil
import zipfile
from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_maildir
from helpers import write_mbox
from maildepot import ConfigError
from maildepot import DestinationError
from maildepot import IncompleteError
from maildepot import MailData
from maildepot._cli import main
from maildepot._collect import collector
from maildepot._collect import transfer


def _write(path: Path, number: int) -> Path:
    write_mbox(path, [make_email(str(number))])
    return path


@pytest.fixture
def disk(tmp_path: Path) -> Path:
    """Three different files called `Inbox`, and a copy of the first."""
    root = tmp_path / "disk"
    _write(root / "a" / "Inbox", 1)
    _write(root / "b" / "Inbox", 2)
    _write(root / "c" / "deep" / "Inbox", 3)
    _write(root / "d" / "Inbox", 1)
    return root


def _contents(root: Path) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.name != "mail-files.csv":
            found[path.relative_to(root).as_posix()] = path.read_bytes()
    return found


def _rows(directory: Path, name: str = "mail-files.csv") -> list[dict[str, str]]:
    with (directory / name).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def test_copies_keep_their_directories(disk: Path, tmp_path: Path) -> None:
    before = _contents(disk)

    placed = MailData(disk).copy_to(tmp_path / "all")

    assert _contents(disk) == before
    expected = dict(before)
    del expected["d/Inbox"]
    assert _contents(tmp_path / "all" / "disk") == expected
    assert placed[disk / "a" / "Inbox"] == tmp_path / "all" / "disk" / "a" / "Inbox"
    status = (disk / "a" / "Inbox").stat()
    assert placed[disk / "a" / "Inbox"].stat().st_mtime_ns == status.st_mtime_ns


def test_flat_gives_files_of_one_name_numbers(disk: Path, tmp_path: Path) -> None:
    placed = MailData(disk).copy_to(tmp_path / "all", flat=True)

    names = [path.name for path in placed.values()]
    assert names == ["Inbox", "Inbox-01", "Inbox-02"]
    for origin, place in placed.items():
        assert place.read_bytes() == origin.read_bytes()


def test_a_file_that_is_there_is_never_changed(disk: Path, tmp_path: Path) -> None:
    target = tmp_path / "all"
    target.mkdir()
    (target / "Inbox").write_text("mine")
    (target / "inbox-01").write_text("mine too")

    MailData(disk).move_to(target, flat=True)

    assert (target / "Inbox").read_text() == "mine"
    assert (target / "inbox-01").read_text() == "mine too"
    assert len(_contents(target)) == 5


def test_a_second_run_finds_its_files_there(disk: Path, tmp_path: Path) -> None:
    first = MailData(disk).copy_to(tmp_path / "all", flat=True)
    _write(disk / "e" / "Inbox", 9)
    second = MailData(disk).copy_to(tmp_path / "all", flat=True)

    assert {**second, **first} == second
    assert second[disk / "e" / "Inbox"].name == "Inbox-03"
    assert len(_rows(tmp_path / "all")) == 4


def test_moved_files_are_no_longer_there(disk: Path, tmp_path: Path) -> None:
    before = _contents(disk)
    data = MailData(disk)

    placed = data.move_to(tmp_path / "all")

    # The identical copy stays, so that nothing has to be deleted.
    assert list(_contents(disk)) == ["d/Inbox"]
    assert len(placed) == 3
    after = _contents(tmp_path / "all" / "disk")
    assert after == {name: before[name] for name in after}
    assert [box.path for box in data] == [(disk / "d" / "Inbox").as_posix()]
    assert _rows(tmp_path / "all")[0]["action"] == "moved"


def test_a_dry_run_plans_the_same_and_writes_nothing(
    disk: Path, tmp_path: Path
) -> None:
    for flat in (True, False):
        target = tmp_path / f"all-{flat}"
        planned = MailData(disk).move_to(target, flat=flat, dry_run=True)
        assert not target.exists()
        assert planned == MailData(disk).copy_to(target, flat=flat)


@pytest.fixture
def other_drive(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let every rename fail as one to another drive does."""

    def replace(_self: Path, _target: Path) -> Path:
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(Path, "replace", replace)


@pytest.mark.usefixtures("other_drive")
def test_a_move_to_another_drive_copies_and_compares(
    disk: Path, tmp_path: Path
) -> None:
    before = _contents(disk)

    MailData(disk).move_to(tmp_path / "all")

    assert list(_contents(disk)) == ["d/Inbox"]
    after = _contents(tmp_path / "all" / "disk")
    assert after == {name: before[name] for name in after}
    assert len(_rows(tmp_path / "all")[0]["sha256"]) == 64


@pytest.mark.usefixtures("other_drive")
def test_a_bad_copy_deletes_nothing(
    disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _contents(disk)
    monkeypatch.setattr(transfer, "hash_of", lambda _path: "other")

    with pytest.raises(IncompleteError, match="not the same") as caught:
        MailData(disk).move_to(tmp_path / "all")

    assert _contents(disk) == before
    assert _contents(tmp_path / "all") == {}
    assert caught.value.done == {}


@pytest.mark.usefixtures("other_drive")
def test_a_file_that_cannot_be_deleted_is_not_left_twice(
    disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _contents(disk)
    unlink = Path.unlink

    def in_use(self: Path, missing_ok: bool = False) -> None:
        if self.is_relative_to(disk):
            error = PermissionError(errno.EACCES, "in use")
            error.winerror = 32  # type: ignore[attr-defined, unused-ignore]
            raise error
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", in_use)

    with pytest.raises(IncompleteError, match="another program has it open"):
        MailData(disk).move_to(tmp_path / "all")

    assert _contents(disk) == before
    assert _contents(tmp_path / "all") == {}


@pytest.mark.usefixtures("other_drive")
def test_an_interruption_after_the_delete_keeps_the_copy(
    disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unlink = Path.unlink

    def stopped(self: Path, missing_ok: bool = False) -> None:
        unlink(self, missing_ok=missing_ok)
        if self.is_relative_to(disk):
            raise KeyboardInterrupt

    before = (disk / "a" / "Inbox").read_bytes()
    monkeypatch.setattr(Path, "unlink", stopped)

    with pytest.raises(KeyboardInterrupt):
        MailData(disk).move_to(tmp_path / "all", flat=True)

    assert (tmp_path / "all" / "Inbox").read_bytes() == before


def test_a_rename_that_reports_an_error_too_late_loses_nothing(
    disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = disk / "a" / "Inbox"
    before = source.read_bytes()
    counted: list[int] = []

    def replace(self: Path, target: Path) -> Path:
        os.replace(self, target)  # noqa: PTH105
        raise OSError(errno.EIO, "network error")

    monkeypatch.setattr(Path, "replace", replace)

    with pytest.raises(OSError, match="network error"):
        transfer.move_file(source, tmp_path / "Inbox", counted.append)

    assert (tmp_path / "Inbox").read_bytes() == before


def test_a_file_that_changes_meanwhile_is_not_taken(disk: Path, tmp_path: Path) -> None:
    source = disk / "a" / "Inbox"

    def grows(_size: int) -> None:
        with source.open("ab") as handle:
            handle.write(b"more\n")

    with pytest.raises(OSError, match="changed while"):
        transfer.copy_file(source, tmp_path / "new", grows)

    assert not (tmp_path / "new").exists()


def test_a_name_taken_at_the_last_moment_is_not_overwritten(
    disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = transfer.copy_file

    def too_late(source: Path, target: Path, counted: transfer.Counted) -> str:
        if target.name == "Inbox":
            target.write_text("from another program")
        return copy(source, target, counted)

    monkeypatch.setattr(collector, "copy_file", too_late)

    placed = MailData(disk / "a").copy_to(tmp_path / "all", flat=True)

    assert (tmp_path / "all" / "Inbox").read_text() == "from another program"
    assert [path.name for path in placed.values()] == ["Inbox-01"]


def test_directories_of_emails_stay_together(tmp_path: Path) -> None:
    disk = tmp_path / "disk"
    for name in ("x", "y"):
        (disk / name).mkdir(parents=True)
        (disk / name / "1.eml").write_bytes(make_email(name))
        (disk / name / "notes.txt").write_text("not mail")
    write_maildir(disk / "maildir", {"cur/1600000000.a": make_email("m")})
    messages = disk / "V10" / "INBOX.mbox" / "Data" / "Messages"
    kept = messages.parent / "Attachments" / "7" / "2"
    kept.mkdir(parents=True)
    messages.mkdir()
    (kept / "report.pdf").write_bytes(b"%PDF")
    (messages.parent / "Attachments" / "8").mkdir()
    (messages.parent / "Attachments" / "8" / "other.pdf").write_bytes(b"%PDF")
    data = make_email("7")
    (messages / "7.partial.emlx").write_bytes(b"%d\n" % len(data) + data)
    (messages / "7.2.emlxpart").write_bytes(b"part")

    MailData(disk).copy_to(tmp_path / "all", flat=True)

    base = "disk/V10/INBOX.mbox/Data"
    assert sorted(_contents(tmp_path / "all")) == [
        f"{base}/Attachments/7/2/report.pdf",
        f"{base}/Messages/7.2.emlxpart",
        f"{base}/Messages/7.partial.emlx",
        "disk/maildir/cur/1600000000.a",
        "disk/x/1.eml",
        "disk/y/1.eml",
    ]


def test_an_archive_is_taken_once_and_as_it_is(disk: Path, tmp_path: Path) -> None:
    with zipfile.ZipFile(tmp_path / "old.zip", "w") as archive:
        archive.write(disk / "a" / "Inbox", "a/Inbox")
        archive.write(disk / "b" / "Inbox", "b/Inbox")

    placed = MailData(tmp_path / "old.zip").copy_to(tmp_path / "all")

    assert list(placed.values()) == [tmp_path / "all" / "old.zip"]
    assert _rows(tmp_path / "all")[0]["kind"] == "archive"


def test_an_apple_mail_export_gets_the_name_of_its_directory(tmp_path: Path) -> None:
    _write(tmp_path / "in" / "Holiday.mbox" / "mbox", 1)
    _write(tmp_path / "in" / "Work.mbox" / "mbox", 2)

    placed = MailData(tmp_path / "in").copy_to(tmp_path / "all", flat=True)

    assert [path.name for path in placed.values()] == ["Holiday.mbox", "Work.mbox"]


def test_directories_of_one_name_are_kept_apart(tmp_path: Path) -> None:
    for number, drive in enumerate(("c", "d"), start=1):
        _write(tmp_path / drive / "Backup" / "Inbox", number)

    data = MailData(tmp_path / "c" / "Backup", tmp_path / "d" / "Backup")
    data.copy_to(tmp_path / "all")

    assert set(_contents(tmp_path / "all")) == {"Backup/Inbox", "Backup-01/Inbox"}


def test_a_whole_drive_has_a_name() -> None:
    root = Path(Path.cwd().anchor)
    # `D` for `D:/` on Windows; elsewhere the only drive has no name.
    expected = root.drive.strip(":") or "root"

    assert collector._named_roots([root])[0][1] == expected


def test_overlapping_paths_do_not_take_a_file_twice(disk: Path, tmp_path: Path) -> None:
    placed = MailData(disk / "a", disk).move_to(tmp_path / "all")

    assert len(placed) == 3


def test_a_mail_home_is_left_alone(disk: Path, tmp_path: Path) -> None:
    home = disk / "home"
    MailData(disk / "a").merge(home)
    before = _contents(home)

    with pytest.raises(DestinationError, match="is a mail home"):
        MailData(disk).copy_to(home / "me")
    placed = MailData(disk).move_to(tmp_path / "all")

    assert _contents(home) == before
    assert len(placed) == 3


def test_what_is_in_the_new_directory_already_stays(disk: Path) -> None:
    MailData(disk).move_to(disk / "all")

    assert MailData(disk, exclude="d").move_to(disk / "all") == {}


def test_a_target_that_cannot_be_used_is_refused(
    disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "file").write_text("x")
    with pytest.raises(DestinationError, match="not a directory"):
        MailData(disk).copy_to(tmp_path / "file")
    with pytest.raises(ConfigError, match="already"):
        MailData(disk).copy_to(disk)
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage._replace(free=10))
    with pytest.raises(DestinationError, match="not enough free space"):
        MailData(disk).copy_to(tmp_path / "all")
    # On the same drive a move needs no space.
    assert len(MailData(disk).move_to(tmp_path / "all")) == 3


def test_a_link_is_not_moved(tmp_path: Path) -> None:
    real = _write(tmp_path / "real" / "Inbox", 1)
    (tmp_path / "in").mkdir()
    try:
        (tmp_path / "in" / "Inbox").symlink_to(real)
    except OSError:
        pytest.skip("this system makes no links")

    with pytest.raises(IncompleteError, match="it is a link"):
        MailData(tmp_path / "in").move_to(tmp_path / "all")

    assert len(MailData(tmp_path / "in").copy_to(tmp_path / "all")) == 1
    assert real.is_file()


def test_a_list_of_somebody_else_is_kept(disk: Path, tmp_path: Path) -> None:
    (tmp_path / "all").mkdir()
    (tmp_path / "all" / "mail-files.csv").write_bytes(b"\xff\xfe not mine")

    MailData(disk).copy_to(tmp_path / "all")

    assert (tmp_path / "all" / "mail-files.csv").read_bytes() == b"\xff\xfe not mine"
    assert len(_rows(tmp_path / "all", "mail-files-01.csv")) == 3


def test_names_run_out_with_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transfer, "_MOST_NUMBERS", 2)

    with pytest.raises(FileExistsError, match="no free name"):
        list(transfer.numbered(tmp_path / "a.tar.gz"))


def test_files_of_the_same_size_are_compared(tmp_path: Path) -> None:
    (tmp_path / "a").write_bytes(b"one")
    (tmp_path / "b").write_bytes(b"two")

    assert not transfer.is_same_file(tmp_path / "a", tmp_path / "b")
    assert not transfer.is_same_file(tmp_path / "a", tmp_path)


def test_scan_copies_and_says_what_it_did(
    disk: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (disk / "letters").mkdir()
    (disk / "letters" / "1.eml").write_bytes(make_email("8"))
    (disk / "letters" / "2.eml").write_bytes(make_email("9"))
    MailData(disk / "a").merge(disk / "home")
    target = (tmp_path / "all").as_posix()
    command = ["scan", str(disk), "--copy-to", target, "--no-progress"]

    assert main([*command, "--dry-run"]) == 0
    planned = capsys.readouterr()
    assert main(command) == 0
    done = capsys.readouterr()
    assert main([*command, "--json"]) == 0
    again = capsys.readouterr()

    assert "5 files" in planned.err
    assert "would be copied" in planned.err
    assert planned.out == done.out
    assert f"letters: 2 files -> {target}/disk/letters" in done.out
    assert "[copy]" in done.out
    assert "[home]" in done.out
    assert "[there]" in again.err


def test_scan_moves_and_reports_failures(
    disk: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (disk / "bad.pst").write_bytes(b"nothing")
    target = str(tmp_path / "all")

    assert main(["scan", str(disk), "--move-to", target, "--flat"]) == 1

    output = capsys.readouterr()
    assert output.err.count("[FAIL]") == 1
    assert "[moved]" in output.out
    assert (disk / "bad.pst").is_file()


@pytest.mark.parametrize(
    "options", [["--flat"], ["--dry-run"], ["--copy-to", "a", "--move-to", "b"]]
)
def test_scan_refuses_options_that_make_no_sense(
    disk: Path, options: list[str]
) -> None:
    assert main(["scan", str(disk), *options]) == 2
