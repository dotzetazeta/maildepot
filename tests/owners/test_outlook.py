"""Find the address of an Outlook file with as few emails as possible."""

from __future__ import annotations

from pathlib import Path

import pytest

from helpers import FakePff
from helpers import FakePffFolder
from helpers import pst_mail
from helpers import text_value
from maildepot._outlook.properties import PR_DISPLAY_NAME
from maildepot._outlook.pst import PstEntry
from maildepot._outlook.pst import PstFile
from maildepot._owners.guess import guess_addresses
from maildepot._scan.find import find_sources

EMMA = "emma@example.com"
OTHER = "emma@old.example.com"


@pytest.fixture
def read(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The numbers of the items that are read from Outlook files."""
    numbers: list[int] = []
    original = PstFile._read_entry

    def _count(*args: object, **options: object) -> PstEntry:
        entry: PstEntry = original(*args, **options)  # type: ignore[arg-type]
        numbers.append(entry.number)
        return entry

    monkeypatch.setattr(PstFile, "_read_entry", _count)
    return numbers


def _sent(*senders: str) -> FakePffFolder:
    mails = [pst_mail(n, sender=who, to="tom@x.org") for n, who in enumerate(senders)]
    return FakePffFolder("Sent Items", [*mails])


def _inbox(*receivers: str) -> FakePffFolder:
    mails = [pst_mail(number, to=to) for number, to in enumerate(receivers)]
    return FakePffFolder("Inbox", [*mails])


def _root(*folders: FakePffFolder) -> FakePffFolder:
    return FakePffFolder("Root", [], [*folders])


def _guess(root: Path, *, find_aliases: bool = False) -> tuple[str, tuple[str, ...]]:
    guesses = guess_addresses(find_sources([root]), find_aliases=find_aliases)
    (guess,) = guesses.values()
    return guess.address, guess.aliases


def test_a_few_emails_from_all_over_the_file_are_enough(
    tmp_path: Path, fake_pff: FakePff, read: list[int]
) -> None:
    root = _root(_inbox(*[EMMA] * 900), _sent(*[EMMA] * 300))
    fake_pff.add(tmp_path / "old.pst", root)

    assert _guess(tmp_path) == (EMMA, ())

    assert len(read) == 40
    assert min(read) < 100
    assert max(read) > 1100


def test_more_emails_are_read_when_they_do_not_agree(
    tmp_path: Path, fake_pff: FakePff, read: list[int]
) -> None:
    root = _root(_inbox(*[EMMA, EMMA, OTHER] * 200), _sent(*[EMMA, OTHER] * 100))
    fake_pff.add(tmp_path / "old.pst", root)

    assert _guess(tmp_path)[0] == EMMA

    assert len(read) == 240


def test_a_small_file_is_read_once(
    tmp_path: Path, fake_pff: FakePff, read: list[int]
) -> None:
    fake_pff.add(tmp_path / "old.pst", _root(_inbox(EMMA, OTHER, OTHER)))

    assert _guess(tmp_path)[0] == OTHER

    assert len(read) == 3


def test_the_name_of_the_file_counts_with_little_support(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    receivers = [EMMA] * 9 + [OTHER]
    store = {PR_DISPLAY_NAME: text_value(OTHER)}
    fake_pff.add(tmp_path / "old.pst", _root(_inbox(*receivers * 60)), store=store)

    assert _guess(tmp_path)[0] == OTHER
    assert _guess(tmp_path, find_aliases=True)[0] == OTHER


def test_a_name_that_no_email_supports_does_not_count(
    tmp_path: Path, fake_pff: FakePff, read: list[int]
) -> None:
    store = {PR_DISPLAY_NAME: text_value("tom@example.com")}
    fake_pff.add(tmp_path / "old.pst", _root(_inbox(*[EMMA] * 900)), store=store)

    assert _guess(tmp_path)[0] == EMMA

    assert len(read) == 120


def test_aliases_need_the_whole_sample(
    tmp_path: Path, fake_pff: FakePff, read: list[int]
) -> None:
    senders = [EMMA] * 180 + [OTHER] * 20
    fake_pff.add(tmp_path / "old.pst", _root(_sent(*senders)))

    assert _guess(tmp_path, find_aliases=True) == (EMMA, (OTHER,))

    assert len(read) == 200


def test_a_file_that_cannot_be_opened_does_not_stop_the_others(
    tmp_path: Path, fake_pff: FakePff, caplog: pytest.LogCaptureFixture
) -> None:
    fake_pff.add(tmp_path / "1.pst", _root(_inbox(*[EMMA] * 60)))
    fake_pff.add(tmp_path / "2.pst", _root(_inbox(OTHER)))
    del fake_pff.stores[b"fake-1"]

    assert _guess(tmp_path)[0] == EMMA
    assert "2.pst" in caplog.text
