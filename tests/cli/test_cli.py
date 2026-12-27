from __future__ import annotations

import csv
import io
import json
import runpy
import shutil
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from helpers import FakePff
from helpers import make_email
from helpers import outlook_tree
from helpers import write_mbox
from maildepot._cli import entry
from maildepot._cli import main
from maildepot._cli import scan as scan_command
from maildepot._cli.entry import configure_output
from maildepot._exceptions import MaildepotError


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


def test_cli_scan_shows_the_folders_of_an_outlook_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], fake_pff: FakePff
) -> None:
    root, store = outlook_tree()
    fake_pff.add(tmp_path / "src" / "ayse.pst", root, store=store)
    source = str(tmp_path / "src")

    assert main(["scan", source, "--tree", "--no-progress"]) == 0
    tree = capsys.readouterr().out
    assert main(["scan", source, "--stats", "--json", "--no-progress"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert main(["scan", source, "--stats", "--no-progress"]) == 0
    stats = capsys.readouterr().out.splitlines()

    assert "Posteingang" in tree
    assert "2019" in tree
    folders = {tuple(row["folder"]): row for row in rows[0]["folders"]}
    assert folders[("Posteingang",)]["unreadable"] == 1
    assert folders[("Kalender",)]["other_items"] == 1
    assert _line_starting(stats, "total").split()[1] == "7"
    assert "1 unreadable" in _line_starting(stats, "Posteingang")
    assert "1 other items" in _line_starting(stats, "Kalender")


def test_cli_scan_reports_an_outlook_file_it_cannot_open(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], fake_pff: FakePff
) -> None:
    path = fake_pff.add(tmp_path / "src" / "broken.pst", outlook_tree()[0])
    fake_pff.stores.clear()

    assert main(["scan", str(tmp_path / "src"), "--tree", "--no-progress"]) == 1

    assert "scanpst" in capsys.readouterr().out
    assert path.is_file()


def test_cli_merge_reports_each_outcome(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], fake_pff: FakePff
) -> None:
    root, store = outlook_tree()
    fake_pff.add(tmp_path / "src" / "ayse.pst", root, store=store)
    (tmp_path / "src" / "copy").mkdir()
    shutil.copy(tmp_path / "src" / "ayse.pst", tmp_path / "src" / "copy" / "ayse.pst")
    write_mbox(tmp_path / "src" / "box" / "Inbox", [make_email("1")])
    broken = tmp_path / "src" / "broken.pst"
    broken.write_bytes((tmp_path / "src" / "ayse.pst").read_bytes()[:512] + b"x")
    out = str(tmp_path / "out")
    source = str(tmp_path / "src")

    dry = main(["merge", source, "--to", out, "--dry-run", "--no-progress"])
    dry_run = capsys.readouterr()
    first = main(["merge", source, "--to", out, "--include", "all", "--no-progress"])
    first_run = capsys.readouterr()
    again = main(["merge", source, "--to", out, "--include", "all", "--no-progress"])
    second_run = capsys.readouterr()

    assert (dry, first, again) == (1, 1, 1)
    assert "would be written" in dry_run.err
    assert "[FAIL]" in first_run.err and "broken.pst" in first_run.err
    assert "(same as" in first_run.out
    assert "[addr] ayse@acme.com: from sent mail" in first_run.out
    assert "1 calendar" in first_run.err
    assert "[done]" in second_run.out
    assert "reports:" in second_run.err


def test_cli_merge_needs_a_destination_and_mailboxes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "empty").mkdir()

    assert main(["merge", str(tmp_path), "--no-progress"]) == 2
    empty = ["merge", str(tmp_path / "empty"), "--to", str(tmp_path / "out")]
    assert main([*empty, "--no-progress"]) == 1
    assert "no mail files found" in capsys.readouterr().err


@pytest.mark.parametrize(
    "option",
    [["--include", "nothing"], ["--collapse", ","], ["--workers", "0"]],
)
def test_cli_merge_refuses_bad_option_values(
    tmp_path: Path, option: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["merge", str(tmp_path), "--to", str(tmp_path / "out"), *option])

    assert stopped.value.code == 2
    assert f"argument {option[0]}" in capsys.readouterr().err


def test_cli_verify_finds_a_damaged_tree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "src" / "box" / "Inbox", [make_email("1")])
    out = tmp_path / "out"
    assert (
        main(["merge", str(tmp_path / "src"), "--to", str(out), "--no-progress"]) == 0
    )
    capsys.readouterr()
    (out / "ayse@acme.com" / "Inbox").write_bytes(b"not an mbox\n")

    assert main(["verify", "--no-progress"]) == 2
    assert main(["verify", str(out), "--deep", "--no-progress"]) == 1

    captured = capsys.readouterr()
    assert "problems found" in captured.err


def test_cli_find_reads_dates_sizes_and_repeated_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(
        tmp_path / "box" / "Inbox",
        [make_email("1"), make_email("2", date="Sat, 01 Jan 2022 10:00:00 +0000")],
    )
    source = str(tmp_path / "box")
    window = ["--after", "2019-03", "--before", "2020-01-01 12:00", "--max-size", "1k"]

    assert main(["find", source, *window, "--no-progress"]) == 0
    one_year = capsys.readouterr().out
    senders = ["--from", "nobody", "--from", "ali", "--max-size", "1.5MB"]
    assert main(["find", source, *senders, "--no-progress"]) == 0
    both = capsys.readouterr().out

    assert one_year.count("2019-03-05") == 1
    assert "2022-01-01" not in one_year
    assert "2022-01-01" in both


@pytest.mark.parametrize("option", [["--after", "yesterday"], ["--min-size", "big"]])
def test_cli_find_refuses_bad_dates_and_sizes(
    tmp_path: Path, option: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        main(["find", str(tmp_path), *option])

    assert "try" in capsys.readouterr().err


def test_cli_scan_uses_an_account_map(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "box" / "Inbox", [make_email("1")])
    account_map = tmp_path / "accounts.json"
    account_map.write_text('{"*box*": "home"}', encoding="utf-8")

    assert main(["scan", "--no-progress"]) == 2
    args = ["scan", str(tmp_path / "box"), "--account-map", str(account_map)]
    assert main([*args, "--json", "--no-progress"]) == 0

    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["account"] == "home"


def test_cli_scan_writes_the_account_map_the_config_file_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "box" / "Inbox", [make_email("1")])
    (tmp_path / "maildepot.toml").write_text(
        '[common]\nno-progress = true\naccount-map = "accounts.json"\n\n'
        f'[scan]\nsources = ["{(tmp_path / "box").as_posix()}"]\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    assert main(["scan", "--tree"]) == 0
    assert "account map accounts.json does not exist yet" in capsys.readouterr().err
    assert main(["scan", "--write-account-map", "accounts.json"]) == 0
    assert (tmp_path / "accounts.json").is_file()
    capsys.readouterr()

    assert main(["scan"]) == 0
    assert "does not exist" not in capsys.readouterr().err


def test_cli_merge_needs_an_existing_account_map(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "box" / "Inbox", [make_email("1")])
    missing = tmp_path / "accounts.json"
    args = ["merge", str(tmp_path / "box"), "--to", str(tmp_path / "out")]

    assert main([*args, "--account-map", str(missing), "--no-progress"]) == 2
    assert f"account map not found: {missing}" in capsys.readouterr().err


def test_cli_turns_failures_into_exit_codes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_with(error: BaseException) -> Callable[[object], int]:
        def run(_args: object) -> int:
            raise error

        return run

    silenced: list[bool] = []
    monkeypatch.setattr(entry, "_silence_stdout", lambda: silenced.append(True))
    scan = ["scan", str(tmp_path), "--no-progress"]
    codes = []
    for error in (
        BrokenPipeError(),
        KeyboardInterrupt(),
        MaildepotError("the tree is locked"),
    ):
        monkeypatch.setattr(scan_command, "_run_scan", fail_with(error))
        codes.append(main([*scan, "--verbose"]))

    assert codes == [1, 130, 1]
    assert silenced == [True]
    err = capsys.readouterr().err
    assert "interrupted; nothing was written" in err
    assert "maildepot: error: the tree is locked" in err


def test_cli_refuses_an_unknown_config_section(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "maildepot.toml").write_text("[mege]\nto = 'x'\n", encoding="utf-8")

    assert main(["scan", "."]) == 2
    assert "unknown section [mege]" in capsys.readouterr().err


def test_configure_output_writes_redirected_output_as_utf8(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Stream:
        def __init__(self, tty: bool) -> None:
            self.tty = tty
            self.settings: dict[str, str] = {}

        def isatty(self) -> bool:
            return self.tty

        def reconfigure(self, **settings: str) -> None:
            if self.settings:
                raise ValueError("already set")
            self.settings = settings

    console = Stream(tty=True)
    redirected = Stream(tty=False)
    monkeypatch.setattr(sys, "stdout", console)
    monkeypatch.setattr(sys, "stderr", redirected)

    configure_output()
    configure_output()
    monkeypatch.setattr(sys, "stdout", object())
    configure_output()

    assert console.settings == {"errors": "replace"}
    assert redirected.settings == {"encoding": "utf-8", "errors": "replace"}


def test_python_m_maildepot_runs_the_command_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["maildepot", "--version"])

    with pytest.raises(SystemExit) as stopped:
        runpy.run_module("maildepot", run_name="__main__")

    assert stopped.value.code == 0
    assert "maildepot" in capsys.readouterr().out


@pytest.fixture
def mail_tree(tmp_path: Path) -> Path:
    file = make_email(
        "2",
        subject="Invoice",
        date="Wed, 01 Jan 2020 10:00:00 +0000",
        extra='Content-Type: text/plain; name="a.pdf"\n'
        'Content-Disposition: attachment; filename="a.pdf"',
    )
    undated = make_email("3", date="never").replace(b"Ali Veli <ali@acme.com>", b"Nil")
    write_mbox(tmp_path / "src" / "a" / "Inbox", [make_email("1"), file, undated])
    out = tmp_path / "out"
    assert main(["merge", str(tmp_path / "src"), "--to", str(out)]) == 0
    return out


def test_cli_summary_counts_by_field(
    mail_tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = str(mail_tree)
    capsys.readouterr()

    assert main(["summary", tree, "--by", "Sender, year,sender"]) == 0
    table = capsys.readouterr()
    assert main(["summary", tree, "--by", "month", "--csv"]) == 0
    months = list(csv.reader(io.StringIO(capsys.readouterr().out)))
    assert main(["summary", tree, "--by", "account,folder", "--json"]) == 0
    folders = json.loads(capsys.readouterr().out)
    assert main(["summary", tree, "--by", "sender", "--limit", "1"]) == 0
    first = capsys.readouterr()

    lines = [line.split() for line in table.out.splitlines()]
    assert lines[0] == ["sender", "year", "emails", "size"]
    assert [line[:3] for line in lines[1:]] == [
        ["ali@acme.com", "2019", "1"],
        ["ali@acme.com", "2020", "1"],
        ["Nil", "undated", "1"],
    ]
    assert table.err.startswith("3 emails, ")
    assert [row[:2] for row in months] == [
        ["month", "emails"],
        ["2019-03", "1"],
        ["2020-01", "1"],
        ["undated", "1"],
    ]
    assert (folders[0]["folder"], folders[0]["emails"]) == ("Inbox", 3)
    assert "1 more rows" in first.err


def test_cli_summary_refuses_an_unknown_field(
    mail_tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        main(["summary", str(mail_tree), "--by", "weekday"])
    assert "use sender, year, month" in capsys.readouterr().err
    assert main(["summary"]) == 2


def test_cli_missing_compares_a_backup_with_a_tree(
    mail_tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "src"
    tree = ["--from", str(mail_tree)]
    assert main(["missing", str(source), *tree]) == 0
    assert "nothing is missing" in capsys.readouterr().err

    write_mbox(source / "Late", [make_email("8", subject="Late one")])
    assert main(["missing", str(source), *tree]) == 1
    late = capsys.readouterr()
    (source / "Late").unlink()
    (source / "more.rar").write_bytes(b"Rar!\x1a\x07\x00")
    assert main(["missing", str(source), *tree]) == 1
    unopened = capsys.readouterr()

    assert "Late one" in late.out
    assert "1 email is missing" in late.err
    assert "may hold more" in unopened.err
    assert "more.rar" in unopened.err
    assert main(["missing", str(source)]) == 2


def test_cli_find_writes_one_zip_and_sorted_attachments(
    mail_tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = str(mail_tree)
    zipped = tmp_path / "found.zip"
    files = tmp_path / "files"
    save = ["--attachments-to", str(files), "--save-names", "*.pdf"]

    assert main(["find", tree, "--person", "ALI@", "--export", str(zipped)]) == 0
    assert main(["find", tree, *save, "--subfolder", "{year}/{sender}"]) == 0
    capsys.readouterr()
    again = main(["find", tree, "--export", str(zipped)])
    wrong = main(["find", tree, *save, "--subfolder", "{colour}"])

    with zipfile.ZipFile(zipped) as archive:
        assert len(archive.namelist()) == 2
    assert (files / "2020" / "ali@acme.com" / "a.pdf").is_file()
    assert again == 1
    assert wrong == 2
    errors = capsys.readouterr().err
    assert "exists" in errors
    assert "unknown part {colour}" in errors


def test_cli_names_many_archives_it_does_not_open(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "Inbox", [make_email("1")])
    for number in range(12):
        (tmp_path / f"{number}.rar").write_bytes(b"7z")

    assert main(["scan", str(tmp_path)]) == 0

    errors = capsys.readouterr().err
    assert "0.rar: not opened; unpack it" in errors
    assert " more" in errors


def test_scan_names_files_that_are_cut_off_or_cannot_be_opened(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], fake_pff: FakePff
) -> None:
    root, store = outlook_tree()
    half = fake_pff.add(tmp_path / "half.pst", root, store=store)
    data = bytearray(half.read_bytes())
    data[184:192] = (9000).to_bytes(8, "little")
    half.write_bytes(data)

    assert main(["scan", str(half), "--no-progress"]) == 1
    listed = capsys.readouterr().err
    fake_pff.stores.clear()
    assert main(["scan", str(half), "--tree", "--no-progress"]) == 1
    opened = capsys.readouterr().err

    assert f"[WARN] {half.as_posix()}: the file is cut off" in listed
    assert "[FAIL]" not in listed
    assert f"[FAIL] {half.as_posix()}" in opened


def test_merge_lists_a_file_that_is_cut_off_as_an_issue(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    root, store = outlook_tree()
    half = fake_pff.add(tmp_path / "half.pst", root, store=store)
    data = bytearray(half.read_bytes())
    data[184:192] = (9000).to_bytes(8, "little")
    half.write_bytes(data)

    main(["merge", str(half), "--to", str(tmp_path / "home"), "--no-progress"])

    issues = (tmp_path / "home" / "_maildepot" / "issues.csv").read_text("utf-8-sig")
    assert "the file is cut off" in issues


def test_cli_summary_counts_an_index_like_its_sources(
    mail_tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    index = str(tmp_path / "mail.sqlite")
    assert main(["index", str(mail_tree), "--index", index]) == 0
    by = ("--by", "sender,year", "--csv")
    capsys.readouterr()

    assert main(["summary", str(mail_tree), *by]) == 0
    read = capsys.readouterr()
    assert main(["summary", "--index", index, *by]) == 0
    indexed = capsys.readouterr()

    assert indexed.out == read.out
    assert indexed.err == read.err
    assert main(["summary", "--index", index, str(mail_tree)]) == 2
    assert "not both" in capsys.readouterr().err
