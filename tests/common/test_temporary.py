"""Nothing stays in the temporary directory of the system."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import pytest

from helpers import FakePff
from helpers import make_email
from helpers import outlook_tree
from helpers import write_mbox
from maildepot import MailData
from maildepot._cli import main
from maildepot._common import temporary
from maildepot._common.temporary import TemporaryDirectory
from maildepot._common.temporary import remove_leftovers

_MAKE_AND_WAIT = """
import sys, time
from maildepot._common.temporary import TemporaryDirectory
directory = TemporaryDirectory()
(directory.path / "big.pst").write_bytes(b"mail")
print(directory.path, flush=True)
time.sleep(60)
"""


@pytest.fixture
def system_temporary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "system-temporary"
    directory.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(directory))
    return directory


def _make_old(directory: Path) -> None:
    long_ago = time.time() - 3600
    os.utime(directory, (long_ago, long_ago))


def test_the_directory_is_gone_after_the_block(system_temporary: Path) -> None:
    with TemporaryDirectory() as directory:
        (directory / "deep" / "er").mkdir(parents=True)
        (directory / "deep" / "er" / "file").write_bytes(b"x")
        assert directory.parent == system_temporary

    assert list(system_temporary.iterdir()) == []


def test_the_directory_is_gone_with_its_object(system_temporary: Path) -> None:
    owner = TemporaryDirectory()
    assert owner.path.is_dir()

    del owner

    assert list(system_temporary.iterdir()) == []


def test_what_a_killed_run_left_goes_with_the_next_run(system_temporary: Path) -> None:
    process = subprocess.Popen(
        [sys.executable, "-c", _MAKE_AND_WAIT], stdout=subprocess.PIPE, text=True
    )
    assert process.stdout is not None
    left = Path(process.stdout.readline().strip())
    try:
        _make_old(left)
        remove_leftovers()
        assert (left / "big.pst").is_file(), "a run still uses it"
    finally:
        process.kill()
        process.communicate()
    assert left.is_dir()

    remove_leftovers()

    assert not left.exists()


def test_a_new_directory_and_those_of_others_stay(system_temporary: Path) -> None:
    young = system_temporary / "maildepot-tmp-young"
    without_lock = system_temporary / "maildepot-tmp-mine"
    named_alike = system_temporary / "maildepot-backup"
    for directory in (young, without_lock, named_alike):
        directory.mkdir()
    for directory in (young, named_alike):
        (directory / "in-use.lock").write_bytes(b"")
    for directory in (without_lock, named_alike):
        _make_old(directory)

    remove_leftovers()

    assert len(list(system_temporary.iterdir())) == 3


def test_a_directory_in_use_is_named_and_removed_later(
    system_temporary: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    directory = TemporaryDirectory()
    (directory.path / "open.pst").write_bytes(b"x")
    monkeypatch.setattr(temporary, "_WAIT_SECONDS", 0)
    with monkeypatch.context() as patch:

        def refuse(_path: Path, *, missing_ok: bool = False) -> None:
            raise PermissionError("in use")

        patch.setattr(Path, "unlink", refuse)
        with caplog.at_level(logging.WARNING):
            directory.close()

    assert "is in use; the next run removes it" in caplog.text
    assert (directory.path / "in-use.lock").is_file()
    _make_old(directory.path)
    remove_leftovers()
    assert list(system_temporary.iterdir()) == []


def test_commands_leave_nothing(
    tmp_path: Path,
    system_temporary: Path,
    fake_pff: FakePff,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, store = outlook_tree()
    pst = fake_pff.add(tmp_path / "emma.pst", root, store=store)
    source = tmp_path / "src"
    source.mkdir()
    with zipfile.ZipFile(source / "backup.zip", "w") as archive:
        archive.write(pst, "emma.pst")
    write_mbox(source / "Inbox", [make_email("1")])
    home = str(tmp_path / "home")

    for arguments in (
        ["scan", str(source), "--stats", "--guess-addresses"],
        ["merge", str(source), "--to", home, "--dry-run"],
        ["merge", str(source), "--to", home],
        ["verify", home, "--deep"],
        ["find", str(source), "--export", str(tmp_path / "found.zip")],
    ):
        # 1, as an email of this Outlook file cannot be read.
        assert main(arguments) in (0, 1), capsys.readouterr().err
        assert list(system_temporary.iterdir()) == [], arguments


def test_a_search_that_is_given_up_leaves_nothing(
    tmp_path: Path, system_temporary: Path, fake_pff: FakePff
) -> None:
    root, store = outlook_tree()
    pst = fake_pff.add(tmp_path / "emma.pst", root, store=store)
    with zipfile.ZipFile(tmp_path / "backup.zip", "w") as archive:
        archive.write(pst, "emma.pst")

    for _email in MailData(tmp_path / "backup.zip").find():
        break

    del _email
    assert list(system_temporary.iterdir()) == []
