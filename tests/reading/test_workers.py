"""Large mailboxes read by several processes, here with threads in their place."""

from __future__ import annotations

from concurrent.futures import BrokenExecutor
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from helpers import FakePff
from helpers import FakePffAttachment
from helpers import FakePffFolder
from helpers import FakePffMessage
from helpers import long_value
from helpers import make_email
from helpers import pst_mail
from helpers import text_value
from helpers import write_mbox
from maildepot import IncompleteError
from maildepot import MailData
from maildepot import MailHome
from maildepot import MailLite
from maildepot._outlook.email import build_email
from maildepot._outlook.pst import PstFile
from maildepot._reading import checks as checks_module
from maildepot._reading import reader as reader_module
from maildepot._reading import workers as workers_module


@pytest.fixture
def threads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Share small mailboxes too, among threads that see the fake PST files."""
    monkeypatch.setattr(workers_module, "ProcessPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(workers_module, "CHUNK_ITEMS", 2)
    monkeypatch.setattr(reader_module, "MIN_SHARED_ITEMS", 1)
    monkeypatch.setattr(reader_module, "MIN_SHARED_BYTES", 0)


def _attachment(name: str, kind: str = "application/pdf") -> FakePffAttachment:
    values = {
        0x3705: long_value(1),
        0x3707: text_value(name),
        0x370E: text_value(kind),
    }
    return FakePffAttachment(values, b"%PDF " + name.encode())


def _backups(folder: Path, fake_pff: FakePff) -> Path:
    mails: list[FakePffMessage | None] = []
    for number in range(1, 8):
        files = [_attachment(f"{number}.pdf")] if number % 2 else []
        mails.append(pst_mail(number, attachments=files))
    mails.append(None)
    fake_pff.add(folder / "ayse.pst", FakePffFolder("Root", mails))
    write_mbox(folder / "Archive", [make_email(f"m{number}") for number in range(5)])
    return folder


@pytest.mark.usefixtures("threads")
def test_several_workers_give_the_result_of_one(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    source = _backups(tmp_path / "in", fake_pff)

    one = MailData(source).merge(tmp_path / "one")
    three = MailData(source, workers=3).merge(tmp_path / "three")

    assert (one.written, one.errors) == (three.written, three.errors) == (12, 1)
    for path in (tmp_path / "one").rglob("*"):
        if path.is_file() and "_maildepot" not in path.parts:
            twin = tmp_path / "three" / path.relative_to(tmp_path / "one")
            assert twin.read_bytes() == path.read_bytes()
    found = [email.message_id for email in MailData(source).find()]
    assert [mail.message_id for mail in MailData(source, workers=3).find()] == found
    index = MailLite(tmp_path / "mail.db")
    assert index.update(MailData(source, workers=3)).messages == 12


@pytest.mark.usefixtures("threads")
@pytest.mark.parametrize("workers", [1, 3])
def test_deep_check_finds_what_the_tree_lacks(
    tmp_path: Path, fake_pff: FakePff, workers: int
) -> None:
    source = _backups(tmp_path / "in", fake_pff)
    MailData(source).merge(tmp_path / "out")
    tree = MailHome(tmp_path / "out", workers=workers)
    whole = tree.verify(deep=True)

    # The same files with other content, as if the merge had lost some.
    content = next(iter(fake_pff.stores.values()))
    content.root.messages[2] = pst_mail(33, attachments=[_attachment("x.pdf")])
    write_mbox(source / "Archive", [make_email("m0"), make_email("new")])
    changed = tree.verify(deep=True)

    assert [problem.kind for problem in whole.problems] == ["unread"]
    assert whole.source_messages == 12
    details = {problem.kind: problem.detail for problem in changed.problems}
    assert set(details) == {"unread", "not-merged"}
    missing = [item.detail for item in changed.problems if item.kind == "not-merged"]
    assert sorted(missing) == [
        "1 emails not in the mail home: items 2",
        "1 emails not in the mail home: items 3",
    ]


@pytest.mark.usefixtures("threads")
def test_a_worker_that_dies_costs_one_mailbox(
    tmp_path: Path, fake_pff: FakePff, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _backups(tmp_path / "in", fake_pff)

    def die(_task: object) -> None:
        raise BrokenExecutor("a process ended abruptly")

    monkeypatch.setattr(workers_module, "_read_range", die)
    with pytest.raises(IncompleteError, match="ended abruptly") as caught:
        MailData(source, workers=2).merge(tmp_path / "out")

    assert caught.value.done.written == 5
    assert list(caught.value.failed) == [(source / "ayse.pst").as_posix()]


def _messages(fake_pff: FakePff, path: Path, mails: list[FakePffMessage]) -> PstFile:
    root = FakePffFolder("Root", list(mails))
    return PstFile(fake_pff.add(path, root))


def test_quick_fingerprint_is_that_of_the_email(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    mails = [
        pst_mail(1),
        pst_mail(
            2, attachments=[_attachment("a.pdf"), _attachment("b.png", "image/png")]
        ),
        pst_mail(3, attachments=[_attachment("invite.ics", "text/calendar")]),
        pst_mail(4, attachments=[_attachment("noext", "strange")]),
    ]
    with _messages(fake_pff, tmp_path / "a.pst", mails) as pst_file:
        messages = [entry.message for entry in pst_file.iter_entries()]

    for message in messages:
        assert message is not None
        whole = checks_module.summarize(build_email(message))
        assert checks_module.quick_fingerprint(message) == whole.fingerprint


def test_quick_fingerprint_leaves_what_needs_the_email(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    signed = pst_mail(1, message_class="IPM.Note.SMIME.MultipartSigned")
    # Without the internet headers there is no Message-ID.
    plain = FakePffMessage(
        {0x001A: text_value("IPM.Note"), 0x0037: text_value("No id")}
    )
    with _messages(fake_pff, tmp_path / "a.pst", [signed, plain]) as pst_file:
        for entry in pst_file.iter_entries():
            assert entry.message is not None
            assert checks_module.quick_fingerprint(entry.message) is None
