from __future__ import annotations

from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot._exceptions import DestinationError
from maildepot._merge.run import merge_mailboxes
from maildepot._merge.verify import verify_tree
from maildepot._scan.copies import mark_copies
from maildepot._scan.find import find_sources


def _merged(tmp_path: Path) -> Path:
    write_mbox(tmp_path / "src" / "a" / "Inbox", [make_email("1"), make_email("2")])
    write_mbox(tmp_path / "src" / "b" / "Inbox", [make_email("2"), make_email("3")])
    sources = mark_copies(find_sources([tmp_path / "src"]))
    merge_mailboxes(sources, tmp_path / "out")
    return tmp_path / "out"


def test_verify_passes_on_an_untouched_tree(tmp_path: Path) -> None:
    tree = _merged(tmp_path)

    report = verify_tree(tree, deep=True)

    assert report.is_ok
    assert report.messages == 3
    assert report.sources == 2
    assert report.source_messages == 4


def test_verify_finds_changed_and_missing_files(tmp_path: Path) -> None:
    tree = _merged(tmp_path)
    inbox = tree / "ayse@acme.com" / "Inbox"
    with inbox.open("ab") as handle:
        handle.write(b"x")
    (tree / "_maildepot" / "duplicates.csv").unlink()

    report = verify_tree(tree)

    kinds = sorted(problem.kind for problem in report.problems)
    assert kinds == ["missing", "size"]


def test_verify_deep_finds_emails_missing_from_the_tree(tmp_path: Path) -> None:
    tree = _merged(tmp_path)
    write_mbox(
        tmp_path / "src" / "a" / "Inbox",
        [make_email("1"), make_email("2"), make_email("9")],
    )

    report = verify_tree(tree, deep=True)

    problems = [problem for problem in report.problems if problem.kind == "not-merged"]
    assert len(problems) == 1
    assert "items 3" in problems[0].detail


def test_verify_counts_messages_in_each_file(tmp_path: Path) -> None:
    tree = _merged(tmp_path)
    inbox = tree / "ayse@acme.com" / "Inbox"
    data = inbox.read_bytes()
    inbox.write_bytes(data.replace(b"\nFrom - ", b"\nFrom:  ", 1))

    report = verify_tree(tree)

    assert [problem.kind for problem in report.problems] == ["count"]


def test_verify_refuses_a_directory_without_a_tree(tmp_path: Path) -> None:
    with pytest.raises(DestinationError):
        verify_tree(tmp_path)
