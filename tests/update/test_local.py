from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot import DestinationError
from maildepot import IncompleteError
from maildepot import MailData
from maildepot import MailHome
from maildepot._cli import main
from maildepot._merge.state import STATE_DIR_NAME
from maildepot._merge.state import STATE_FILE_NAME
from maildepot._merge.state import MergeState


def _emails(*numbers: int) -> list[bytes]:
    found: list[bytes] = []
    for number in numbers:
        found.append(make_email(f"{number}@example.com", subject=f"Email {number}"))
    return found


def _home(tmp_path: Path) -> MailHome:
    write_mbox(tmp_path / "old" / "Inbox", _emails(1, 2))
    MailData(tmp_path / "old").merge(tmp_path / "home")
    return MailHome(tmp_path / "home")


def _forget_places(home: MailHome) -> None:
    """Make the state look like one of maildepot 2.2."""
    with MergeState(home.path / STATE_DIR_NAME / STATE_FILE_NAME) as state:
        state.connection.execute("DROP TABLE searches")
        state.connection.execute("DELETE FROM meta WHERE key LIKE 'run%'")
        state.commit()


def test_update_finds_new_files_and_new_emails(tmp_path: Path) -> None:
    home = _home(tmp_path)
    write_mbox(tmp_path / "old" / "Inbox", _emails(1, 2, 3))
    write_mbox(tmp_path / "old" / "Work", _emails(4))

    report = home.update()

    assert report.added == 2
    assert [source.name for source in report.sources] == home.sources
    assert len(list(home.find())) == 4
    assert home.verify(deep=True).is_ok


def test_update_without_news_writes_nothing(tmp_path: Path) -> None:
    home = _home(tmp_path)

    assert home.update().added == 0
    assert home.update(dry_run=True).added == 0


def test_a_dry_run_counts_only(tmp_path: Path) -> None:
    home = _home(tmp_path)
    write_mbox(tmp_path / "old" / "Work", _emails(3))

    assert home.update(dry_run=True).added == 1
    assert len(list(home.find())) == 2


def test_what_was_deleted_on_the_disk_stays_in_the_mail_home(tmp_path: Path) -> None:
    home = _home(tmp_path)
    write_mbox(tmp_path / "old" / "Inbox", _emails(2))

    home.update()

    assert len(list(home.find())) == 2


def test_a_place_that_is_not_there_does_not_stop_the_others(tmp_path: Path) -> None:
    home = _home(tmp_path)
    write_mbox(tmp_path / "disk" / "Inbox", _emails(3))
    home.add_source(tmp_path / "disk")
    shutil.move(tmp_path / "disk", tmp_path / "unplugged")
    write_mbox(tmp_path / "old" / "Work", _emails(4))

    with pytest.raises(IncompleteError, match="not there") as caught:
        home.update()

    assert caught.value.done.added == 1
    assert len(list(home.find())) == 3


def test_a_mail_home_of_an_earlier_version_knows_its_files(tmp_path: Path) -> None:
    home = _home(tmp_path)
    _forget_places(home)
    write_mbox(tmp_path / "old" / "Inbox", _emails(1, 2, 3))

    assert home.sources == [(tmp_path / "old" / "Inbox").as_posix()]
    assert home.update().added == 1


def test_adding_a_place_to_an_earlier_mail_home_keeps_its_files(tmp_path: Path) -> None:
    home = _home(tmp_path)
    _forget_places(home)
    write_mbox(tmp_path / "new" / "Inbox", _emails(5))

    home.add_source(tmp_path / "new")

    assert len(home.sources) == 2
    assert home.update().added == 1


def test_no_place_is_left_after_the_last_is_removed(tmp_path: Path) -> None:
    home = _home(tmp_path)

    assert home.remove_source((tmp_path / "old").as_posix())
    assert not home.remove_source((tmp_path / "old").as_posix())
    assert home.sources == []
    assert home.update().added == 0


def test_a_merge_adds_its_place(tmp_path: Path) -> None:
    home = _home(tmp_path)
    write_mbox(tmp_path / "new" / "Inbox", _emails(5))

    MailData(tmp_path / "new").merge(home.path)

    assert home.sources == [
        (tmp_path / "old").as_posix(),
        (tmp_path / "new").as_posix(),
    ]


def test_the_choice_of_a_merge_is_used_again(tmp_path: Path) -> None:
    write_mbox(tmp_path / "old" / "Inbox", _emails(1))
    MailData(tmp_path / "old", exclude=["Junk*"]).merge(
        tmp_path / "home", split_by_year=True
    )
    write_mbox(tmp_path / "old" / "Junk", _emails(2))
    write_mbox(tmp_path / "old" / "Work", _emails(3))
    home = MailHome(tmp_path / "home")

    assert home.update().added == 1
    assert len(list(home.find(folder="Work/2019"))) == 1


def test_a_place_must_exist_and_lie_outside(tmp_path: Path) -> None:
    home = _home(tmp_path)

    with pytest.raises(FileNotFoundError):
        home.add_source(tmp_path / "nowhere")
    with pytest.raises(ValueError, match="in the mail home itself"):
        home.add_source(home.path)


def test_changes_by_a_mail_program_stop_an_update(tmp_path: Path) -> None:
    home = _home(tmp_path)
    file = next(iter(home)).path
    with Path(file).open("ab") as handle:
        handle.write(b"From - Tue Mar 05 10:00:00 2019\n" + _emails(9)[0] + b"\n")
    write_mbox(tmp_path / "old" / "Work", _emails(4))

    with pytest.raises(DestinationError):
        home.update()

    assert home.update(accept_changes=True).added == 1
    assert len(list(home.find())) == 4


def test_the_command_reports_each_place(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = _home(tmp_path)
    write_mbox(tmp_path / "old" / "Inbox", _emails(1, 2, 3))
    write_mbox(tmp_path / "new" / "Inbox", _emails(4))

    status = main(["update", str(home.path), "--add-source", str(tmp_path / "new")])
    captured = capsys.readouterr()

    assert status == 0
    assert captured.out.count("1 new emails") == 2
    assert "2 new emails; what was written is checked" in captured.err


def test_the_command_lists_and_removes_places(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = _home(tmp_path)
    old = str(tmp_path / "old")

    assert main(["update", str(home.path), "--show-sources"]) == 0
    assert (tmp_path / "old").as_posix() in capsys.readouterr().out
    assert main(["update", str(home.path), "--remove-source", old]) == 0
    assert main(["update", str(home.path), "--remove-source", old]) == 2
    capsys.readouterr()
    main(["update", str(home.path), "--show-sources"])
    assert "no places" in capsys.readouterr().out


def test_the_command_fails_for_a_missing_place(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = _home(tmp_path)
    shutil.move(tmp_path / "old", tmp_path / "unplugged")

    assert main(["update", str(home.path)]) == 1
    assert "[FAIL] not there" in capsys.readouterr().out


@pytest.mark.parametrize(
    "arguments", [[], ["HOME", "--imap", "imap.example.com"], ["HOME", "--port", "9"]]
)
def test_options_that_say_too_little(tmp_path: Path, arguments: list[str]) -> None:
    home = _home(tmp_path)
    words = [str(home.path) if word == "HOME" else word for word in arguments]

    assert main(["update", *words]) == 2
