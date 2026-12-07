from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot._cli import main


def test_cli_scan_lists_sources(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "box" / "Inbox", [make_email("1")])

    assert main(["scan", str(tmp_path), "--json"]) == 0

    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["kind"] == "mbox"
    assert rows[0]["folder"] == ["Inbox"]


def test_cli_scan_guesses_addresses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "laptop" / "Sent", [make_email("1")])
    map_path = tmp_path / "accounts.json"

    status = main(
        [
            "scan",
            str(tmp_path),
            "--guess-addresses",
            "--write-account-map",
            str(map_path),
        ]
    )

    assert status == 0
    location = (tmp_path / "laptop" / "Sent").as_posix()
    assert f"[addr] {location}: ali@acme.com" in capsys.readouterr().out
    assert json.loads(map_path.read_text("utf-8")) == {location: "ali@acme.com"}


def test_cli_merge_with_split_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "src" / "box" / "Inbox", [make_email("1"), make_email("1")])
    destination = tmp_path / "out"

    status = main(
        [
            "merge",
            str(tmp_path / "src"),
            "--to",
            str(destination),
            "--split-by-year",
            "--max-size",
            "1M",
        ]
    )

    assert status == 0
    assert (destination / "ayse@acme.com" / "Inbox.sbd" / "2019").is_file()
    assert "1 duplicates" in capsys.readouterr().err


def test_cli_merge_without_sources_fails(tmp_path: Path) -> None:
    assert main(["merge", str(tmp_path), "--to", str(tmp_path / "out")]) == 1


def test_cli_rejects_bad_sizes() -> None:
    with pytest.raises(SystemExit):
        main(["merge", "D:/Backups", "--to", "E:/Mail", "--max-size", "big"])


def _merged_tree(tmp_path: Path) -> Path:
    write_mbox(tmp_path / "src" / "box" / "Inbox", [make_email("1"), make_email("2")])
    assert main(["merge", str(tmp_path / "src"), "--to", str(tmp_path / "out")]) == 0
    return tmp_path / "out"


def test_cli_verify_reports_problems(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = _merged_tree(tmp_path)
    assert main(["verify", str(tree), "--deep"]) == 0
    with (tree / "ayse@acme.com" / "Inbox").open("ab") as handle:
        handle.write(b"x")

    assert main(["verify", str(tree)]) == 1
    assert "[size]" in capsys.readouterr().out


def test_cli_find_prints_csv_and_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(
        tmp_path / "box" / "Inbox",
        [make_email("1", subject="Fatura"), make_email("2", subject="Rapor")],
    )
    capsys.readouterr()

    assert main(["find", str(tmp_path), "--subject", "fatura", "--csv"]) == 0
    rows = list(csv.reader(io.StringIO(capsys.readouterr().out)))
    assert rows[0][0] == "date"
    assert [row[3] for row in rows[1:]] == ["Fatura"]

    assert main(["find", str(tmp_path), "--json", "--limit", "1"]) == 0
    found = json.loads(capsys.readouterr().out)
    assert len(found) == 1


def test_cli_find_exports_from_an_index(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = _merged_tree(tmp_path)
    index = tmp_path / "mail.sqlite"
    assert main(["index", str(tree), "--index", str(index)]) == 0
    export = tmp_path / "found"

    status = main(
        ["find", "--index", str(index), "--text", "numbers", "--export", str(export)]
    )

    assert status == 0
    assert len(list(export.rglob("*.eml"))) == 2
    assert "2 emails found" in capsys.readouterr().err


def test_cli_find_refuses_sources_with_an_index(tmp_path: Path) -> None:
    assert main(["find", str(tmp_path), "--index", str(tmp_path / "x")]) == 2


def test_cli_reads_defaults_from_the_config_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(
        tmp_path / "box" / "Inbox",
        [make_email("1", subject="Fatura"), make_email("2", subject="Rapor")],
    )
    config = tmp_path / "maildepot.toml"
    config.write_text(
        f'[common]\nno-progress = true\n\n[find]\nsources = "{tmp_path.as_posix()}"\n'
        'subject = "fatura"\njson = true\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    assert main(["find"]) == 0
    assert [row["subject"] for row in json.loads(capsys.readouterr().out)] == ["Fatura"]
    assert main(["find", "--subject", "rapor"]) == 0
    assert [row["subject"] for row in json.loads(capsys.readouterr().out)] == ["Rapor"]


def test_cli_rejects_unknown_config_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "custom.toml"
    config.write_text("[merge]\nsplit-by-month = true\n", encoding="utf-8")

    assert main(["merge", "--config", str(config)]) == 2
    assert "has no option 'split-by-month'" in capsys.readouterr().err


def test_cli_upload_needs_a_server(tmp_path: Path) -> None:
    tree = _merged_tree(tmp_path)
    assert main(["upload", str(tree)]) == 2


def test_cli_merge_needs_a_destination(tmp_path: Path) -> None:
    assert main(["merge", str(tmp_path)]) == 2


def test_cli_merge_collapse(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "box" / "Sent.sbd" / "X", [make_email("1")])

    status = main(
        [
            "merge",
            str(tmp_path / "src"),
            "--to",
            str(tmp_path / "out"),
            "--collapse",
            "all",
            "--keep-account-names",
        ]
    )

    assert status == 0
    assert (tmp_path / "out" / "box" / "Sent").is_file()


def test_cli_scan_tree_and_stats(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "box" / "Inbox", [make_email("1"), make_email("2")])
    write_mbox(
        tmp_path / "box" / "Inbox.sbd" / "Work",
        [make_email("3", date="Sat, 01 Jan 2022 10:00:00 +0000", extra="Status: O")],
    )

    assert main(["scan", str(tmp_path), "--stats", "--no-progress"]) == 0

    lines = capsys.readouterr().out.splitlines()
    inbox = _line_starting(lines, "Inbox")
    work = _line_starting(lines, "Work")
    total = _line_starting(lines, "total")
    assert inbox.split()[1] == "2"
    assert work.startswith("    Work") and "2022-01-01" in work
    assert work.split()[2] == "1"  # unread
    assert total.split()[1] == "3"
    assert "2019-03-05 .. 2022-01-01" in total


def test_cli_scan_tree_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_mbox(tmp_path / "box" / "Inbox", [make_email("1")])

    assert main(["scan", str(tmp_path), "--tree", "--json", "--no-progress"]) == 0

    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["folders"] == [{"folder": ["Inbox"], "items": 1}]


def _line_starting(lines: list[str], word: str) -> str:
    for line in lines:
        if line.strip().startswith(word):
            return line
    raise AssertionError(f"no line starts with {word!r}")


def test_cli_typed_index_overrides_config_sources(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    write_mbox(tmp_path / "box" / "Inbox", [make_email("1")])
    index = tmp_path / "mail.sqlite"
    assert main(["index", str(tmp_path / "box"), "--index", str(index)]) == 0
    config = tmp_path / "maildepot.toml"
    config.write_text(f'[find]\nsources = ["{(tmp_path / "nowhere").as_posix()}"]\n')
    monkeypatch.chdir(tmp_path)

    assert main(["find", "--index", str(index), "--no-progress"]) == 0
    assert "1 email found" in capsys.readouterr().err
