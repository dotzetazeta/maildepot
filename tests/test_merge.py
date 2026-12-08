from __future__ import annotations

import json
import mailbox
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from helpers import SAMPLE_PST_DIR
from helpers import FakePff
from helpers import make_email
from helpers import outlook_tree
from helpers import write_maildir
from helpers import write_mbox
from maildepot import ITEM_KINDS
from maildepot import AccountMap
from maildepot import DestinationError
from maildepot import MergeOptions
from maildepot import _merge as _merge_module
from maildepot import _parallel
from maildepot import find_sources
from maildepot import guess_addresses
from maildepot import iter_mbox
from maildepot import mark_copies
from maildepot import merge_mailboxes
from maildepot._cli import main
from maildepot._mbox import unquote_from_lines


def test_merge_removes_duplicates_and_keeps_original_bytes(tmp_path: Path) -> None:
    original = make_email("1@acme", body="From the start\nsecond line")
    write_mbox(tmp_path / "src" / "2019" / "Inbox.mbox", [original, make_email("2")])
    write_mbox(tmp_path / "src" / "2020" / "Inbox.mbox", [make_email("1@acme")])
    sources = find_sources([tmp_path / "src"], account_map=AccountMap({"*": "ali"}))

    report = merge_mailboxes(sources, tmp_path / "out")

    assert (report.messages, report.written, report.duplicates) == (3, 2, 1)
    written = list(iter_mbox((tmp_path / "out" / "ali" / "Inbox").open("rb")))
    assert unquote_from_lines(written[0].data) == original
    duplicates = (tmp_path / "out" / "_maildepot" / "duplicates.csv").read_text("utf-8")
    assert "2020/Inbox.mbox" in duplicates
    summary = json.loads((tmp_path / "out" / "_maildepot" / "summary.json").read_text())
    assert summary["written"] == 2
    assert not (tmp_path / "out" / ".maildepot.part").exists()


def test_merge_scope_folder_keeps_copies_in_other_folders(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "box" / "Inbox", [make_email("1")])
    write_mbox(tmp_path / "src" / "box" / "Saved", [make_email("1")])
    sources = find_sources([tmp_path / "src"])

    by_folder = merge_mailboxes(sources, tmp_path / "a")
    by_account = merge_mailboxes(sources, tmp_path / "b", MergeOptions(scope="account"))
    unfiltered = merge_mailboxes(
        sources, tmp_path / "c", MergeOptions(deduplicate=False)
    )

    assert by_folder.written == 2
    assert by_account.written == 1
    assert unfiltered.written == 2


def test_merge_renames_and_joins_well_known_folders(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "pc" / "Sent Items", [make_email("1")])
    write_mbox(tmp_path / "src" / "pc" / "sent", [make_email("2")])
    sources = find_sources([tmp_path / "src"])

    report = merge_mailboxes(sources, tmp_path / "out")

    assert report.files == ["ali@acme.com/Sent"]
    assert (
        len(list(iter_mbox((tmp_path / "out" / "ali@acme.com" / "Sent").open("rb"))))
        == 2
    )


def test_merge_splits_by_year_and_size(tmp_path: Path) -> None:
    messages = [
        make_email("1", date="Mon, 07 Jan 2019 09:00:00 +0000"),
        make_email("2", date="Tue, 07 Jan 2020 09:00:00 +0000"),
        make_email("3", date="Wed, 08 Jan 2020 09:00:00 +0000"),
        make_email("4", date="garbage"),
    ]
    write_mbox(tmp_path / "src" / "box" / "Inbox", messages)
    sources = find_sources([tmp_path / "src"])
    options = MergeOptions(split_by_year=True, max_file_size=len(messages[0]) + 100)

    report = merge_mailboxes(sources, tmp_path / "out", options)

    assert report.files == [
        "ayse@acme.com/Inbox.sbd/2019",
        "ayse@acme.com/Inbox.sbd/2020",
        "ayse@acme.com/Inbox.sbd/2020-002",
        "ayse@acme.com/Inbox.sbd/undated",
    ]
    for relative in report.files:
        assert (tmp_path / "out" / relative).is_file()


def test_merge_dry_run_writes_nothing(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "box" / "Inbox", [make_email("1")])
    sources = find_sources([tmp_path / "src"])

    report = merge_mailboxes(sources, tmp_path / "out", dry_run=True)

    assert report.written == 1
    assert report.files == ["ayse@acme.com/Inbox"]
    assert not (tmp_path / "out").exists()


def test_merge_refuses_a_destination_with_files(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "box" / "Inbox", [make_email("1")])
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "keep.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(FileExistsError):
        merge_mailboxes(find_sources([tmp_path / "src"]), tmp_path / "out")


def test_merge_skips_identical_source_files(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "a" / "Inbox", [make_email("1")])
    write_mbox(tmp_path / "src" / "b" / "Inbox", [make_email("1")])
    sources = mark_copies(find_sources([tmp_path / "src"]))

    report = merge_mailboxes(sources, tmp_path / "out")

    assert [result.status for result in report.results] == ["merged", "copy"]
    assert report.messages == 1


def test_merge_reads_mbox_members_of_archives(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    with zipfile.ZipFile(tmp_path / "src" / "old.zip", "w") as zip_file:
        zip_file.writestr("Inbox", b"From - x\n" + make_email("9") + b"\n")
    sources = find_sources([tmp_path / "src"])

    report = merge_mailboxes(sources, tmp_path / "out")

    assert report.written == 1
    assert (tmp_path / "out" / "ayse@acme.com" / "Inbox").is_file()


def test_merge_shows_progress_by_size(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "box" / "Inbox", [make_email("1"), make_email("2")])
    sources = find_sources([tmp_path / "src"])

    report = merge_mailboxes(sources, tmp_path / "out", show_progress=True)

    assert report.written == 2


def test_merge_reads_eml_and_maildir_messages(tmp_path: Path) -> None:
    source = tmp_path / "src"
    (source / "ali" / "Inbox").mkdir(parents=True)
    with_separator = b"From - Tue Mar 05 10:00:00 2019\n" + make_email("e1")
    (source / "ali" / "Inbox" / "one.eml").write_bytes(with_separator)
    write_maildir(
        source / "ali" / "Maildir",
        {
            # "!" is the Windows form of ":"; NTFS reads ":2,S" as a hidden stream.
            "cur/1700000000.M1P1.host!2,S": make_email("m1", body="From here on"),
            "new/1700000001.M2P1.host": make_email("e1"),
        },
    )
    sources = find_sources([source])

    report = merge_mailboxes(sources, tmp_path / "out")

    assert (report.written, report.duplicates) == (2, 1)
    messages = list(mailbox.mbox(str(tmp_path / "out" / "ayse@acme.com" / "Inbox")))
    assert messages[0]["Message-ID"] == "<e1>"
    assert "Status" not in messages[0]
    assert messages[1]["Status"] == "RO"
    # The mbox output is mboxrd, so the body line stays quoted. Python's mailbox
    # module keeps the blank line after the last message on Windows, where it
    # looks for CRLF, so that line is not compared.
    assert messages[1].get_payload().rstrip("\n") == ">From here on"


def test_dated_pst_backups_share_one_account(tmp_path: Path) -> None:
    header = b"!BDN\x00\x00\x00\x00SM" + b"\x00" * 100
    names = [
        "Outlook 09.03.2005.pst",
        "Outlook 17.12.2004.pst",
        "Outlook_2005-01-25.pst",
        "2019 ali@acme.com.pst",
        "20050309.pst",
    ]
    for name in names:
        (tmp_path / name).write_bytes(header + name.encode())

    accounts = {}
    for source in find_sources([tmp_path]):
        accounts[Path(source.path).name] = source.account

    assert accounts == {
        "Outlook 09.03.2005.pst": "Outlook",
        "Outlook 17.12.2004.pst": "Outlook",
        "Outlook_2005-01-25.pst": "Outlook",
        "2019 ali@acme.com.pst": "ali@acme.com",
        "20050309.pst": "20050309",
    }


def test_merge_names_accounts_by_address(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "laptop" / "Sent", [make_email("s1")])
    write_mbox(tmp_path / "src" / "laptop backup" / "Sent", [make_email("s1")])
    sources = find_sources([tmp_path / "src"])

    report = merge_mailboxes(sources, tmp_path / "out")

    assert report.files == ["ali@acme.com/Sent"]
    assert report.duplicates == 1
    assert report.addresses == {"ali@acme.com": "ali@acme.com"}
    assert report.address_bases == {"ali@acme.com": "sent"}
    summary = json.loads((tmp_path / "out" / "_maildepot" / "summary.json").read_text())
    assert summary["addresses"] == {"ali@acme.com": "ali@acme.com"}


def test_merge_can_keep_account_names(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "laptop" / "Sent", [make_email("s1")])
    sources = find_sources([tmp_path / "src"])

    report = merge_mailboxes(
        sources, tmp_path / "out", MergeOptions(name_by_address=False)
    )

    assert report.files == ["laptop/Sent"]
    assert report.addresses == {"laptop": "ali@acme.com"}


def test_merge_reports_received_address_without_sent_mail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "src" / "old" / "Inbox", [make_email("i1")])

    assert main(["merge", str(tmp_path / "src"), "--to", str(tmp_path / "out")]) == 0

    output = capsys.readouterr().out
    assert "[addr] ayse@acme.com: from received mail" in output
    assert (tmp_path / "out" / "ayse@acme.com" / "Inbox").is_file()


@pytest.mark.skipif(
    SAMPLE_PST_DIR is None, reason="set MAILDEPOT_TEST_PST_DIR to run on real files"
)
def test_merge_converts_real_outlook_files(tmp_path: Path) -> None:
    sources = find_sources([str(SAMPLE_PST_DIR)])

    report = merge_mailboxes(sources, tmp_path / "out")
    guesses = guess_addresses(sources)

    assert report.errors == 0
    assert report.written > 0
    for source in sources:
        guess = guesses.get(source.location)
        if guess is not None:
            assert report.addresses[guess.address] == guess.address
    for relative in report.files:
        for message in mailbox.mbox(str(tmp_path / "out" / relative)):
            assert message["X-Maildepot-Source"]


@pytest.mark.skipif(SAMPLE_PST_DIR is None, reason="set MAILDEPOT_TEST_PST_DIR")
def test_parallel_reading_gives_the_same_tree(tmp_path: Path) -> None:
    sources = find_sources([str(SAMPLE_PST_DIR)])
    serial = MergeOptions(include=frozenset(ITEM_KINDS))
    parallel = MergeOptions(include=frozenset(ITEM_KINDS), workers=2)

    merge_mailboxes(sources, tmp_path / "serial", serial)
    report = merge_mailboxes(sources, tmp_path / "parallel", parallel)

    assert report.errors == 0
    assert _tree_files(tmp_path / "parallel") == _tree_files(tmp_path / "serial")


def _tree_files(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and "_maildepot" not in path.parts:
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    return files


def _many_sources(tmp_path: Path) -> list:
    for box in ("a", "b"):
        messages = []
        for number in range(7):
            messages.append(make_email(f"{box}{number}", subject=f"{box} {number}"))
        messages.append(make_email("a1", subject="a 1"))
        write_mbox(tmp_path / "src" / box / "Inbox", messages)
    return mark_copies(find_sources([tmp_path / "src"]))


def test_interrupted_merge_resumes_to_the_same_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sources = _many_sources(tmp_path)
    options = MergeOptions(checkpoint_every=2)
    merge_mailboxes(sources, tmp_path / "full", options)
    original = _merge_module._MergeRun._merge_item
    calls = {"count": 0}

    def interrupting(self: object, record: object, item: object) -> None:
        calls["count"] += 1
        if calls["count"] == 10:
            raise KeyboardInterrupt
        original(self, record, item)  # type: ignore[arg-type]

    monkeypatch.setattr(_merge_module._MergeRun, "_merge_item", interrupting)
    with pytest.raises(KeyboardInterrupt):
        merge_mailboxes(sources, tmp_path / "part", options)
    monkeypatch.setattr(_merge_module._MergeRun, "_merge_item", original)

    report = merge_mailboxes(sources, tmp_path / "part", options)

    assert report.resumed
    assert _tree_files(tmp_path / "part") == _tree_files(tmp_path / "full")


def test_merge_adds_new_sources_and_skips_merged_ones(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "a" / "Inbox", [make_email("1"), make_email("2")])
    first = mark_copies(find_sources([tmp_path / "src"]))
    merge_mailboxes(first, tmp_path / "out")
    write_mbox(tmp_path / "src" / "b" / "Inbox", [make_email("2"), make_email("3")])
    second = mark_copies(find_sources([tmp_path / "src"]))

    report = merge_mailboxes(second, tmp_path / "out")

    statuses = [result.status for result in report.results]
    assert statuses == ["done", "merged"]
    assert report.results[1].written == 1
    assert report.results[1].duplicates == 1


def test_merge_refuses_other_options_for_an_existing_tree(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "a" / "Inbox", [make_email("1")])
    sources = mark_copies(find_sources([tmp_path / "src"]))
    merge_mailboxes(sources, tmp_path / "out")

    with pytest.raises(DestinationError, match="split_by_year"):
        merge_mailboxes(sources, tmp_path / "out", MergeOptions(split_by_year=True))


def test_merge_writes_reports(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "a" / "Inbox", [make_email("1"), make_email("1")])
    sources = mark_copies(find_sources([tmp_path / "src"]))

    merge_mailboxes(sources, tmp_path / "out")

    reports = tmp_path / "out" / "_maildepot"
    summary = json.loads((reports / "summary.json").read_text("utf-8"))
    assert summary["written"] == 1
    assert summary["duplicates"] == 1
    page = (reports / "report.html").read_text("utf-8")
    assert "<html" in page
    assert "ayse@acme.com" in page
    assert (reports / "duplicates.csv").read_bytes().startswith(b"\xef\xbb\xbf")


def test_merge_collapses_subfolders(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "box" / "Inbox", [make_email("1")])
    write_mbox(tmp_path / "src" / "box" / "Inbox.sbd" / "A", [make_email("2")])
    write_mbox(
        tmp_path / "src" / "box" / "Inbox.sbd" / "B", [make_email("1"), make_email("4")]
    )
    write_mbox(tmp_path / "src" / "box" / "Projects.sbd" / "X", [make_email("3")])
    sources = mark_copies(find_sources([tmp_path / "src"]))
    options = MergeOptions(collapse=frozenset({"inbox"}), name_by_address=False)

    report = merge_mailboxes(sources, tmp_path / "out", options)

    assert sorted(report.files) == ["box/Inbox", "box/Projects.sbd/X"]
    assert report.written == 4
    assert report.duplicates == 1
    with pytest.raises(DestinationError, match="collapse"):
        merge_mailboxes(sources, tmp_path / "out", MergeOptions(name_by_address=False))


def test_merge_converts_an_outlook_file(tmp_path: Path, fake_pff: FakePff) -> None:
    root, store = outlook_tree()
    fake_pff.add(tmp_path / "src" / "ayse.pst", root, store=store)
    sources = find_sources([tmp_path / "src"])
    options = MergeOptions(include=frozenset(ITEM_KINDS))

    report = merge_mailboxes(sources, tmp_path / "out", options)

    # The store names the account by its sent mail, whatever the file is called.
    assert report.addresses == {"ayse@acme.com": "ayse@acme.com"}
    (result,) = report.results
    assert (result.written, result.errors, result.items) == (5, 1, 1)
    assert "ayse@acme.com/Sent.sbd/2019" in report.files
    assert report.items == {"calendar": 1}
    inbox = list(mailbox.mbox(str(tmp_path / "out" / "ayse@acme.com" / "Inbox")))
    assert [message["Subject"] for message in inbox] == ["Message 1", "Greetings"]
    assert inbox[0]["X-Maildepot-Folder"] == "Posteingang"
    calendar = tmp_path / "out" / "_items" / "ayse@acme.com" / "calendar"
    assert (calendar / "Kalender.ics").is_file()


def test_parallel_reading_of_an_outlook_file_keeps_the_order(
    tmp_path: Path, fake_pff: FakePff, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Worker processes would not see the fake library, so threads stand in.
    monkeypatch.setattr(_parallel, "ProcessPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(_parallel, "CHUNK_ITEMS", 2)
    root, store = outlook_tree()
    fake_pff.add(tmp_path / "src" / "ayse.pst", root, store=store)
    fake_pff.add(tmp_path / "src" / "copy" / "other.pst", outlook_tree()[0])
    sources = find_sources([tmp_path / "src"])
    serial = MergeOptions(include=frozenset(ITEM_KINDS))
    parallel = MergeOptions(include=frozenset(ITEM_KINDS), workers=2)

    merge_mailboxes(sources, tmp_path / "serial", serial)
    merge_mailboxes(sources, tmp_path / "parallel", parallel)

    assert _without_boundaries(tmp_path / "parallel") == _without_boundaries(
        tmp_path / "serial"
    )


def _without_boundaries(root: Path) -> dict[str, bytes]:
    """Return the tree's files with the random MIME boundaries made equal."""
    files: dict[str, bytes] = {}
    for name, data in _tree_files(root).items():
        files[name] = re.sub(rb"=+\d+==", b"BOUNDARY", data)
    return files


def test_merge_reads_an_outlook_file_inside_a_zip(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    root, store = outlook_tree()
    pst = fake_pff.add(tmp_path / "ayse.pst", root, store=store)
    (tmp_path / "src").mkdir()
    with zipfile.ZipFile(tmp_path / "src" / "backup.zip", "w") as zip_file:
        zip_file.write(pst, "Outlook/ayse.pst")
    sources = find_sources([tmp_path / "src"])

    report = merge_mailboxes(sources, tmp_path / "out")

    assert report.results[0].written == 5
    assert list((tmp_path / "out" / "_maildepot").glob("*.pst")) == []
