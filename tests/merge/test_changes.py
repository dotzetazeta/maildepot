"""What a merge does when somebody changed its tree."""

from __future__ import annotations

from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot._cli import main
from maildepot._exceptions import DestinationError
from maildepot._merge import run as merge_run
from maildepot._merge.changes import year_name
from maildepot._merge.options import MergeOptions
from maildepot._merge.results import MergeReport
from maildepot._merge.run import merge_mailboxes
from maildepot._merge.state import MergeState
from maildepot._merge.verify import verify_tree
from maildepot._scan.find import find_sources


def _merge(source: Path, tree: Path, *, accept: bool, **options: object) -> MergeReport:
    chosen = MergeOptions(name_by_address=False, **options)  # type: ignore[arg-type]
    return merge_mailboxes(find_sources([source]), tree, chosen, accept_changes=accept)


def _append(path: Path, message: bytes, *, end: bytes = b"\n") -> None:
    with path.open("ab") as handle:
        handle.write(b"From - Tue Mar 05 10:00:00 2019\n" + message + end)


@pytest.mark.parametrize("scope", ["folder", "account", "all"])
@pytest.mark.parametrize("deduplicate", [True, False])
def test_a_changed_tree_split_by_year_is_accepted(
    tmp_path: Path, scope: str, deduplicate: bool
) -> None:
    old = make_email("1", date="Mon, 05 Mar 2018 10:00:00 +0000")
    write_mbox(tmp_path / "src" / "a" / "Inbox", [old, make_email("2")])
    write_mbox(tmp_path / "src" / "a" / "Sent", [make_email("3")])
    options = {"scope": scope, "split_by_year": True, "deduplicate": deduplicate}
    _merge(tmp_path / "src", tmp_path / "mail", accept=False, **options)
    inbox = tmp_path / "mail" / "a" / "Inbox.sbd"
    (inbox / "2018").unlink()
    _append(inbox / "2019", make_email("4").rstrip(), end=b"")

    report = _merge(tmp_path / "src", tmp_path / "mail", accept=True, **options)

    assert "a/Inbox.sbd/2018" in report.files
    check = verify_tree(tmp_path / "mail", deep=True)
    assert check.problems == []
    assert check.messages == 4


def test_a_dry_run_stops_too_and_writes_nothing(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "a" / "Inbox", [make_email("1")])
    _merge(tmp_path / "src", tmp_path / "mail", accept=False)
    inbox = tmp_path / "mail" / "a" / "Inbox"
    _append(inbox, make_email("2"), end=b"")
    before = inbox.read_bytes()
    sources = find_sources([tmp_path / "src"])

    with pytest.raises(DestinationError, match="accept_changes=True"):
        merge_mailboxes(sources, tmp_path / "mail", dry_run=True)
    merge_mailboxes(sources, tmp_path / "mail", dry_run=True, accept_changes=True)

    assert inbox.read_bytes() == before
    assert not verify_tree(tmp_path / "mail").is_ok


def test_many_changed_files_are_counted(tmp_path: Path) -> None:
    for number in range(7):
        write_mbox(tmp_path / "src" / "a" / f"F{number}", [make_email(str(number))])
    _merge(tmp_path / "src", tmp_path / "mail", accept=False)
    for number in range(7):
        path = tmp_path / "mail" / "a" / f"F{number}"
        path.write_bytes(path.read_bytes()[:-9])

    with pytest.raises(DestinationError, match=r"\(9 bytes shorter\).* and 2 more"):
        _merge(tmp_path / "src", tmp_path / "mail", accept=False)


def test_the_command_line_names_the_option(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "src" / "a" / "Inbox", [make_email("1")])
    command = ["merge", str(tmp_path / "src"), "--to", str(tmp_path / "mail")]
    assert main(command) == 0
    for path in (tmp_path / "mail").glob("*/Inbox"):
        _append(path, make_email("2"))

    assert main(command) == 1
    assert "--accept-changes" in capsys.readouterr().err
    assert main([*command, "--accept-changes"]) == 0
    assert main(["verify", str(tmp_path / "mail"), "--deep"]) == 0


def test_an_interrupted_run_is_cut_back_and_not_taken_for_a_change(
    tmp_path: Path,
) -> None:
    write_mbox(tmp_path / "src" / "a" / "Inbox", [make_email("1")])
    _merge(tmp_path / "src", tmp_path / "mail", accept=False)
    inbox = tmp_path / "mail" / "a" / "Inbox"
    before = inbox.read_bytes()
    with MergeState(tmp_path / "mail" / "_maildepot" / "state.sqlite") as state:
        state.start_run("2026-01-01T00:00:00", dry_run=False)
    inbox.write_bytes(before + b"From - half an ema")

    _merge(tmp_path / "src", tmp_path / "mail", accept=False)

    assert inbox.read_bytes() == before


def test_year_name() -> None:
    assert year_name(None) == "undated"
    assert year_name(0) == "1970"
    assert year_name(1e30) == "undated"


def test_a_stopped_run_leaves_nothing_to_cut_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    messages = [make_email(str(number)) for number in range(5)]
    write_mbox(tmp_path / "src" / "a" / "Inbox", messages)
    sources = find_sources([tmp_path / "src"])
    options = MergeOptions(name_by_address=False, checkpoint_every=2)
    original = merge_run.summarize
    seen: list[bytes] = []

    def stop_at_the_fourth(data: bytes, **settings: object) -> object:
        seen.append(data)
        if len(seen) == 4:
            raise KeyboardInterrupt
        return original(data, **settings)  # type: ignore[arg-type]

    monkeypatch.setattr(merge_run, "summarize", stop_at_the_fourth)
    with pytest.raises(KeyboardInterrupt):
        merge_mailboxes(sources, tmp_path / "mail", options)
    monkeypatch.undo()
    inbox = tmp_path / "mail" / "a" / "Inbox"
    assert inbox.read_bytes().count(b"\nMessage-ID:") == 2

    # Mail that arrives before the merge goes on is seen, not cut off.
    _append(inbox, make_email("new"))
    with pytest.raises(DestinationError, match="longer"):
        merge_mailboxes(sources, tmp_path / "mail", options)
    merge_mailboxes(sources, tmp_path / "mail", options, accept_changes=True)

    assert inbox.read_bytes().count(b"\nMessage-ID:") == 6
    assert verify_tree(tmp_path / "mail", deep=True).is_ok


def test_a_file_a_mail_program_made_is_kept(tmp_path: Path) -> None:
    write_mbox(tmp_path / "1" / "a" / "Inbox", [make_email("1")])
    _merge(tmp_path / "1", tmp_path / "mail", accept=False)
    sent = tmp_path / "mail" / "a" / "Sent"
    write_mbox(sent, [make_email("mine")])
    sent.write_bytes(sent.read_bytes().rstrip())
    write_mbox(tmp_path / "2" / "a" / "Sent", [make_email("2")])

    _merge(tmp_path / "2", tmp_path / "mail", accept=False)

    data = sent.read_bytes()
    assert data.count(b"\nMessage-ID:") == 2
    assert b"<mine>" in data
    assert verify_tree(tmp_path / "mail").is_ok
    _merge(tmp_path / "2", tmp_path / "mail", accept=False)
