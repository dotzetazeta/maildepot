"""Leave files out by kind, size and name before anything is read."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot import ConfigError
from maildepot import MailData
from maildepot._cli import main


@pytest.fixture
def disk(tmp_path: Path) -> Path:
    # No directory is called Temp: on Windows, `tmp_path` is in one.
    root = tmp_path / "disk"
    write_mbox(root / "Mail" / "Inbox", [make_email("1")])
    write_mbox(root / "Mail" / "Large", [make_email("2", body="x" * 5000)])
    write_mbox(root / "node_modules" / "pkg" / "Inbox", [make_email("3")])
    (root / "Letters").mkdir()
    (root / "Letters" / "1.eml").write_bytes(make_email("4"))
    with zipfile.ZipFile(root / "old.zip", "w") as archive:
        archive.write(root / "Mail" / "Inbox", "Mail/Inbox")
        archive.write(root / "Mail" / "Large", "Scratch/Large")
    return root


def _found(disk: Path, **options: Any) -> list[str]:  # noqa: ANN401
    found: list[str] = []
    for box in MailData(disk, **options):
        found.append(box.location.removeprefix(f"{disk.as_posix()}/"))
    return found


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({"kinds": "eml"}, ["Letters"]),
        ({"kinds": ["EML", "pst,ost"]}, ["Letters"]),
        ({"min_size": "4K"}, ["Mail/Large", "old.zip!/Scratch/Large"]),
        (
            {"exclude": ["NODE_modules", "Inbox"]},
            ["Letters", "Mail/Large", "old.zip!/Scratch/Large"],
        ),
        (
            {"exclude": ["*/scratch/*", "*/Mail", "", "*\\node_modules\\"]},
            ["Letters"],
        ),
        ({"exclude": ["*.zip", "L*", "*/node*/pkg"]}, ["Mail/Inbox"]),
        (
            {"exclude": "scratch", "kinds": "mbox", "min_size": 2000},
            ["Mail/Large"],
        ),
    ],
)
def test_files_are_chosen(
    disk: Path, options: dict[str, Any], expected: list[str]
) -> None:
    assert _found(disk, **options) == expected


def test_a_path_that_was_given_is_searched_whatever_it_is_called(disk: Path) -> None:
    assert len(MailData(disk / "node_modules", exclude="node_modules")) == 1


def test_an_archive_that_cannot_be_read_stays_in_the_list(disk: Path) -> None:
    (disk / "bad.zip").write_bytes(b"PK\x03\x04 broken")

    assert _found(disk, kinds="pst") == ["bad.zip"]
    assert _found(disk, kinds="pst", exclude="bad.*") == []


def test_a_kind_that_does_not_exist_is_an_error(disk: Path) -> None:
    with pytest.raises(ConfigError, match="unknown kind 'doc'; use pst, ost"):
        MailData(disk, kinds="doc")


def test_the_command_line_has_them_too(
    disk: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = main(
        [
            *("scan", str(disk), "--kind", "mbox", "--min-size", "4K"),
            *("--exclude", "*.zip", "--no-progress"),
        ]
    )

    assert status == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert lines[0].endswith("Mail/Large")
    assert main(["find", str(disk), "--kind", "eml", "--no-progress"]) == 0
