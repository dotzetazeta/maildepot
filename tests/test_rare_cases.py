"""What seldom happens: damaged parts, full limits and unusual mailboxes."""

from __future__ import annotations

import json
import os
import sqlite3
import tarfile
import zipfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from email.message import Message
from email.mime.multipart import MIMEMultipart
from io import BytesIO
from pathlib import Path

import pytest

from helpers import FakePff
from helpers import FakePffAttachment
from helpers import FakePffFolder
from helpers import FakePffMessage
from helpers import entry_id
from helpers import long_value
from helpers import mail_to
from helpers import make_email
from helpers import pst_mail
from helpers import text_value
from helpers import write_mbox
from maildepot import ConfigError
from maildepot import DestinationError
from maildepot import IncompleteError
from maildepot import Mailbox
from maildepot import MailData
from maildepot import MaildepotError
from maildepot import MailHome
from maildepot import MailLite
from maildepot import export
from maildepot import save_attachments
from maildepot._cli import main
from maildepot._export import emails as emails_module
from maildepot._merge import mail_files
from maildepot._messages.duplicates import summarize
from maildepot._messages.folder_names import load_folder_names
from maildepot._messages.text import decode_header_value
from maildepot._messages.text import message_bytes
from maildepot._outlook.email import build_email
from maildepot._outlook.pst import PstFile
from maildepot._reading import reader as reader_module
from maildepot._reading import unpacking as unpacking_module
from maildepot._reading import workers as workers_module
from maildepot._reading.checks import quick_fingerprint
from maildepot._reading.item import SourceItem
from maildepot._scan import find as find_module
from maildepot._scan.copies import mark_copies
from maildepot._scan.copies import with_originals
from maildepot._scan.find import find_sources
from maildepot._search import email as email_module
from maildepot._search import index as index_module

DAMAGED_PST = b"!BDN" + b"\0" * 600


class _DamagedFolder(FakePffFolder):
    """A folder whose table of the given kind cannot be read."""

    def __init__(
        self, name: str, lost: str, mails: list[FakePffMessage | None]
    ) -> None:
        super().__init__(name, mails)
        delattr(self, lost)
        self._lost = lost

    def __getattr__(self, name: str) -> int:
        if name == self.__dict__.get("_lost"):
            raise OSError("unable to read the table")
        raise AttributeError(name)


def _mbox_with(path: Path, *ids: str) -> None:
    write_mbox(path, [make_email(name, subject=name) for name in ids])


# Emails of an index, which are read again when their data is asked for.


@pytest.mark.parametrize("cache_bytes", [10, 500, 10_000_000])
def test_emails_of_an_index_can_be_read_in_any_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cache_bytes: int
) -> None:
    monkeypatch.setattr(email_module, "_MAX_CACHE_BYTES", cache_bytes)
    monkeypatch.setattr(email_module, "_MAX_OPEN_MAILBOXES", 2)
    monkeypatch.setattr(index_module, "_COMMIT_EVERY", 2)
    for box in ("a", "b", "c", "d"):
        _mbox_with(tmp_path / "in" / box / "Inbox", f"{box}1", f"{box}2", f"{box}3")
    index = MailLite(tmp_path / "mail.db")
    index.update(tmp_path / "in")
    emails = {email.subject: email for email in index.find()}

    # The first of a mailbox, then the last, then the ones that were passed.
    order = ["c1", "c3", "c2", "a3", "a1", "d2", "b1", "b3", "a2", "b2", "d3", "d1"]
    for name in order:
        assert f"Message-ID: <{name}>".encode() in emails[name].data


def test_emails_of_an_outlook_file_are_read_from_their_folder_on(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    folders: list[FakePffFolder | None] = [
        FakePffFolder("Inbox", [pst_mail(1), pst_mail(2)]),
        FakePffFolder("Work", [None, pst_mail(3), pst_mail(4)]),
    ]
    fake_pff.add(tmp_path / "in" / "x.pst", FakePffFolder(None, children=folders))
    index = MailLite(tmp_path / "mail.db")
    index.update(tmp_path / "in")

    found = {email.subject: email for email in index.find()}

    assert "Body of message 4" in found["Message 4"].body
    assert "Body of message 3" in found["Message 3"].body


def test_emails_of_an_index_are_exported_in_the_order_of_their_mailbox(
    tmp_path: Path,
) -> None:
    write_mbox(
        tmp_path / "in" / "Inbox",
        [
            make_email("1", date="Wed, 01 Jan 1975 10:00:00 +0000"),
            make_email("2"),
        ],
    )
    index = MailLite(tmp_path / "mail.db")
    index.update(tmp_path / "in")

    export(index.find(), tmp_path / "out.zip")

    with zipfile.ZipFile(tmp_path / "out.zip") as archive:
        years = sorted(info.date_time[0] for info in archive.infolist())
    # A zip file knows no date before 1980.
    assert years[0] == 1980
    assert 2019 in years


def test_an_index_reports_emails_that_are_gone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _mbox_with(tmp_path / "in" / "Inbox", "1", "2")
    index = tmp_path / "mail.db"
    MailLite(index).update(tmp_path / "in")
    _mbox_with(tmp_path / "in" / "Inbox", "1")

    target = str(tmp_path / "out")
    status = main(["find", "--index", str(index), "--export", target, "--no-progress"])

    assert status == 1
    assert "update the index" in capsys.readouterr().err


# Limits on files that are open at once.


def test_merge_and_export_reopen_files_beyond_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mail_files, "_MAX_OPEN_FILES", 1)
    monkeypatch.setattr(emails_module, "_MAX_OPEN_FILES", 1)
    years = [2017, 2018, 2017, 2018, 2019, 2017]
    mails: list[bytes] = []
    for number, year in enumerate(years):
        mails.append(make_email(str(number), date=f"5 Mar {year} 10:00:00 +0000"))
    write_mbox(tmp_path / "in" / "Inbox", mails)

    report = MailData(tmp_path / "in").merge(tmp_path / "out", split_by_year=True)
    tree = MailHome(tmp_path / "out")
    export(tree.find(), tmp_path / "saved", format="mbox")

    assert report.written == 6
    assert tree.verify(deep=True).is_ok
    assert len(list(MailData(tmp_path / "saved").find())) == 6


def test_an_archive_with_many_mailboxes_is_unpacked_in_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(unpacking_module, "_MAX_OPEN_FILES", 1)
    (tmp_path / "in").mkdir()
    with tarfile.open(tmp_path / "in" / "mail.tar.gz", "w:gz") as archive:
        for name in ("a/1.eml", "b/1.eml", "a/2.eml", "b/2.eml"):
            data = make_email(name)
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, BytesIO(data))

    assert len(list(MailData(tmp_path / "in").find())) == 4


def test_a_deep_check_reads_small_batches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workers_module, "ProcessPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(reader_module, "_BATCH_ITEMS", 1)
    monkeypatch.setattr(reader_module, "MIN_SHARED_BYTES", 0)
    names = [str(number) for number in range(9)]
    _mbox_with(tmp_path / "in" / "Inbox", *names)
    MailData(tmp_path / "in").merge(tmp_path / "out")

    report = MailHome(tmp_path / "out", workers=2).verify(deep=True)

    assert (report.source_messages, report.problems) == (9, [])


def test_workers_must_be_a_number_above_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(ConfigError, match="workers"):
        list(MailData(tmp_path, workers=0).find())
    for wrong in ("0", "many"):
        with pytest.raises(SystemExit):
            main(["merge", str(tmp_path), "--to", "x", "--workers", wrong])
        assert "not a whole number above 0" in capsys.readouterr().err


# Comparing backups.


def test_missing_names_what_it_could_not_compare(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    for side, number in (("old", 1), ("new", 2)):
        root = FakePffFolder("Root", [pst_mail(number), None])
        fake_pff.add(tmp_path / side / "part.pst", root)
        (tmp_path / side / "bad.pst").write_bytes(DAMAGED_PST)

    with pytest.raises(IncompleteError) as caught:
        MailData(tmp_path / "old").missing_from(tmp_path / "new")

    assert [email.subject for email in caught.value.done] == ["Message 1"]
    failed = {Path(name).as_posix() for name in caught.value.failed}
    assert (tmp_path / "old" / "part.pst").as_posix() in failed
    assert (tmp_path / "old" / "bad.pst").as_posix() in failed
    assert (tmp_path / "new" / "bad.pst").as_posix() in failed


def test_copies_of_a_file_that_was_left_out_share_one_original(tmp_path: Path) -> None:
    for name in ("a", "b", "c"):
        _mbox_with(tmp_path / name / "Inbox", "1")
    sources = mark_copies(find_sources([tmp_path]))

    kept = with_originals(sources[1:])

    assert [source.copy_of for source in kept] == [None, kept[0].location]


# Outlook files.


def test_folders_beside_the_top_are_read_without_settings_and_searches(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    shared = FakePffFolder("Shared", [pst_mail(2)], identifier=0x142)
    children: list[FakePffFolder | None] = [
        FakePffFolder("Top", children=[FakePffFolder("Inbox", [pst_mail(1)])]),
        FakePffFolder("Root - Public", [], [shared], identifier=0x122),
        FakePffFolder("Unread", [pst_mail(3)], identifier=0x143),
        None,
    ]
    top = children[0]
    assert top is not None
    top.identifier = 0x102
    root = FakePffFolder(None, children=children, identifier=0x82)
    path = tmp_path / "in" / "x.pst"
    fake_pff.add(path, root, store={0x35E0: entry_id(0x102)})

    report = MailData(path).merge(tmp_path / "out")
    folders = {
        email.subject: email.folder for email in MailHome(tmp_path / "out").find()
    }

    assert report.errors == 1
    assert folders == {"Message 1": "Inbox", "Message 2": "Public Folders/Shared"}


@pytest.mark.parametrize(
    ("lost", "reason"),
    [
        ("number_of_sub_messages", "its items cannot be read"),
        ("number_of_sub_folders", "its subfolders cannot be read"),
    ],
)
def test_a_folder_table_that_cannot_be_read_is_an_issue(
    tmp_path: Path, fake_pff: FakePff, lost: str, reason: str
) -> None:
    damaged = _DamagedFolder("Work", lost, [pst_mail(2)])
    children: list[FakePffFolder | None] = [
        FakePffFolder("Inbox", [pst_mail(1)]),
        damaged,
    ]
    path = fake_pff.add(tmp_path / "x.pst", FakePffFolder(None, children=children))

    report = MailData(path).merge(tmp_path / "out")

    assert report.errors == 1
    issues = (tmp_path / "out" / "_maildepot" / "issues.csv").read_text("utf-8-sig")
    assert reason in issues


def test_quick_fingerprint_of_unusual_attachments(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    unreadable = FakePffAttachment(
        {0x3705: long_value(1), 0x3707: text_value("lost.pdf")}
    )
    unnamed = FakePffAttachment(
        {0x3705: long_value(1), 0x370E: text_value("text/plain")}, b"note"
    )
    signature = FakePffAttachment(
        {
            0x3705: long_value(1),
            0x3707: text_value("smime.p7s"),
            0x370E: text_value("application/pkcs7-signature"),
        },
        b"signature",
    )
    mail = pst_mail(1, attachments=[unreadable, unnamed, signature])
    path = fake_pff.add(tmp_path / "a.pst", FakePffFolder("Root", [mail]))
    with PstFile(path) as pst_file:
        message = next(iter(pst_file.iter_entries())).message

    assert message is not None
    assert quick_fingerprint(message) == summarize(build_email(message)).fingerprint


def test_a_deep_check_reads_an_attached_email_and_other_items(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    signed = pst_mail(1, message_class="IPM.Note.SMIME")
    task = pst_mail(2, message_class="IPM.Task")
    broken = pst_mail(3)
    folder = FakePffFolder("Inbox", [signed, task, broken])
    path = fake_pff.add(tmp_path / "x.pst", FakePffFolder(None, children=[folder]))
    MailData(path).merge(tmp_path / "out")

    report = MailHome(tmp_path / "out").verify(deep=True)

    assert (report.source_messages, report.problems) == (2, [])


# Merging.


def test_mail_of_gmail_views_is_kept_once(tmp_path: Path) -> None:
    takeout = tmp_path / "in" / "[Gmail].sbd"
    _mbox_with(tmp_path / "in" / "INBOX", "1", "2")
    _mbox_with(takeout / "All Mail", "1", "2", "3")

    report = MailData(tmp_path / "in").merge(tmp_path / "out")
    kept = MailData(tmp_path / "in", keep_folder_names=True)
    as_named = kept.merge(tmp_path / "named")

    folders = {
        email.subject: email.folder for email in MailHome(tmp_path / "out").find()
    }
    assert (report.written, report.duplicates) == (3, 2)
    assert folders == {"1": "Inbox", "2": "Inbox", "3": "Archives"}
    assert as_named.written == 5


@pytest.mark.parametrize(("labels", "folder"), [(True, "Work"), (False, "Archives")])
def test_gmail_labels_name_the_folder_of_a_view(
    tmp_path: Path, labels: bool, folder: str
) -> None:
    mail = make_email("1", extra="X-Gmail-Labels: Work")
    write_mbox(tmp_path / "in" / "[Gmail].sbd" / "All Mail", [mail])

    MailData(tmp_path / "in", gmail_labels=labels).merge(tmp_path / "out")

    assert {box.folder for box in MailHome(tmp_path / "out")} == {folder}


def test_merge_refuses_a_file_as_its_target(tmp_path: Path) -> None:
    _mbox_with(tmp_path / "in" / "Inbox", "1")
    (tmp_path / "out").write_text("notes", encoding="utf-8")

    with pytest.raises(DestinationError, match="destination is a file"):
        MailData(tmp_path / "in").merge(tmp_path / "out")


def test_merge_joins_the_addresses_of_one_owner(tmp_path: Path) -> None:
    for box, address in (("a", "ali@acme.com"), ("b", "ali@old.org")):
        sent = [mail_to(n, sender=address) for n in range(1, 6)]
        other = "ali@old.org" if box == "a" else "ali@acme.com"
        sent.extend(mail_to(n, sender=other) for n in range(6, 10))
        write_mbox(tmp_path / "in" / box / "Sent", sent)

    report = MailData(tmp_path / "in").merge(tmp_path / "out", merge_aliases=True)

    assert len(report.addresses) == 1
    assert list(report.address_aliases.values()) == [["ali@old.org"]]


@pytest.mark.parametrize("dry_run", [True, False])
def test_a_merge_that_is_stopped_can_go_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dry_run: bool
) -> None:
    _mbox_with(tmp_path / "in" / "Inbox", "1", "2", "3")
    original = reader_module.SourceReader.iter_items

    def stop_after_two(
        reader: reader_module.SourceReader, source: Mailbox, *, start: int = 0
    ) -> Iterator[SourceItem]:
        for item in original(reader, source, start=start):
            if item.number == 3:
                raise KeyboardInterrupt
            yield item

    monkeypatch.setattr(reader_module.SourceReader, "iter_items", stop_after_two)
    with pytest.raises(KeyboardInterrupt):
        MailData(tmp_path / "in").merge(tmp_path / "out", dry_run=dry_run)
    monkeypatch.undo()

    assert (tmp_path / "out" / "Inbox").exists() is False
    MailData(tmp_path / "in").merge(tmp_path / "out")
    assert len(list(MailHome(tmp_path / "out").find())) == 3


def test_a_tree_of_version_1_gets_the_new_column(tmp_path: Path) -> None:
    _mbox_with(tmp_path / "in" / "Inbox", "1")
    MailData(tmp_path / "in").merge(tmp_path / "out")
    state = tmp_path / "out" / "_maildepot" / "state.sqlite"
    with closing(sqlite3.connect(state)) as connection:
        connection.execute("ALTER TABLE fingerprints RENAME text_length TO unused")
        connection.commit()
    longer = make_email("1", subject="1", body="Much more text. " * 40)
    write_mbox(tmp_path / "in" / "Inbox", [longer, make_email("2")])

    report = MailData(tmp_path / "in").merge(tmp_path / "out")

    # How much text the kept copy has is not known, so it counts as enough.
    assert (report.added, report.duplicates) == (1, 1)


def test_a_deep_check_names_a_backup_that_is_gone(tmp_path: Path) -> None:
    _mbox_with(tmp_path / "in" / "a" / "Inbox", "1")
    _mbox_with(tmp_path / "in" / "b" / "Inbox", "1")
    MailData(tmp_path / "in").merge(tmp_path / "out")
    (tmp_path / "in" / "a" / "Inbox").unlink()

    report = MailHome(tmp_path / "out").verify(deep=True)

    assert [problem.kind for problem in report.problems] == ["unread"]


# Finding mailboxes.


def test_what_an_archive_holds_besides_mail(tmp_path: Path) -> None:
    (tmp_path / "in").mkdir()
    with zipfile.ZipFile(tmp_path / "in" / "all.zip", "w") as archive:
        archive.writestr("inner.zip", b"PK\x03\x04")
        archive.writestr("odd.mbox", b"not mail at all")
        archive.writestr("mail/1.eml", make_email("1"))
    not_opened: list[str] = []

    sources = find_sources(str(tmp_path / "in"), not_opened=not_opened)

    assert [Path(name).name for name in not_opened] == ["inner.zip"]
    errors = [source.error for source in sources if source.error is not None]
    assert errors == ['not an mbox file: it does not start with a "From " line']


def test_a_folder_that_cannot_be_listed_is_a_failed_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "in" / "closed").mkdir(parents=True)
    _mbox_with(tmp_path / "in" / "Inbox", "1")
    original = find_module._listing_error

    def refuse(directory: str) -> str | None:
        if directory.endswith("closed"):
            return "Permission denied"
        return original(directory)

    monkeypatch.setattr(find_module, "_listing_error", refuse)

    with pytest.raises(IncompleteError, match="cannot be listed: Permission denied"):
        list(MailData(tmp_path / "in").find())


def test_the_reason_a_folder_cannot_be_listed(tmp_path: Path) -> None:
    file = tmp_path / "file"
    file.write_bytes(b"")

    assert find_module._listing_error(str(tmp_path)) is None
    assert find_module._listing_error(str(file))


def test_a_file_that_goes_away_is_named_when_it_may_be_mail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("gone.mbox", "gone.jpg"):
        (tmp_path / name).write_bytes(b"x")
    original = Path.stat

    def fail(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path.name.startswith("gone"):
            raise PermissionError(13, "Permission denied")
        return original(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", fail)
    sources = find_sources([tmp_path])
    monkeypatch.undo()

    assert [Path(source.path).name for source in sources] == ["gone.mbox"]
    assert sources[0].error == "cannot be read: Permission denied"


def test_an_eml_file_with_several_emails_and_a_folder_named_like_one(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "in" / "letters"
    folder.mkdir(parents=True)
    (folder / "one.eml").write_bytes(make_email("1"))
    _mbox_with(folder / "two.eml", "2", "3")
    (folder / "notes.txt").write_bytes(b"no mail")
    (folder / "sub.eml").mkdir()

    found = [email.message_id for email in MailData(tmp_path / "in").find()]
    assert sorted(found) == ["<1>", "<2>", "<3>"]


# Text that breaks the rules.


def test_message_bytes_writes_what_the_generator_refuses() -> None:
    text = Message()
    text["Subject"] = "Teklif"
    text.set_payload("Çok güzel")
    outer = MIMEMultipart(boundary="b")
    outer.attach(text)
    forwarded = Message()
    forwarded["Content-Type"] = "message/rfc822"
    forwarded.set_payload([text])

    with pytest.raises(UnicodeError):
        outer.as_bytes()
    whole = message_bytes(outer)

    assert "Subject: Teklif\n\nÇok güzel".encode() in whole
    assert whole.count(b"--b") == 2
    assert whole.endswith(b"--b--\n")
    assert message_bytes(forwarded).endswith("\n\nÇok güzel".encode())


def test_a_broken_encoded_word_is_kept_as_it_is() -> None:
    assert decode_header_value("=?utf-8?b?a?=") == "=?utf-8?b?a?="


# Options and files the person writes.


def test_folder_names_file_that_is_missing_or_broken(tmp_path: Path) -> None:
    broken = tmp_path / "names.json"
    broken.write_text("{", encoding="utf-8")

    with pytest.raises(ConfigError, match="not found"):
        load_folder_names(tmp_path / "none.json")
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_folder_names(broken)


def test_a_subfolder_with_an_open_brace_is_refused(tmp_path: Path) -> None:
    _mbox_with(tmp_path / "in" / "Inbox", "1")

    with pytest.raises(ConfigError, match="not a subfolder"):
        save_attachments(
            MailData(tmp_path / "in").find(), tmp_path / "out", subfolder="{year"
        )


def test_cli_find_refuses_a_limit_of_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _mbox_with(tmp_path / "Inbox", "1")

    assert main(["find", str(tmp_path), "--limit", "0"]) == 2
    assert "--limit must be 1 or more" in capsys.readouterr().err


def test_cli_typed_sources_override_the_index_of_the_config_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _mbox_with(tmp_path / "in" / "Inbox", "typed")
    config = tmp_path / "maildepot.toml"
    config.write_text('[find]\nindex = "none.db"\n', encoding="utf-8")

    status = main(["find", str(tmp_path / "in"), "--config", str(config)])

    assert status == 0
    assert "typed" in capsys.readouterr().out


def test_cli_scan_names_copies_and_what_it_cannot_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "in" / "a" / "Sent", [make_email("1")])
    write_mbox(tmp_path / "in" / "b" / "Sent", [make_email("1")])
    write_mbox(tmp_path / "in" / "c" / "Notes", [b"Subject: nobody\n\nx\n"])
    (tmp_path / "in" / "odd.mbox").write_bytes(b"not mail")

    status = main(["scan", str(tmp_path / "in"), "--guess-addresses"])
    shown = capsys.readouterr()
    json_status = main(["scan", str(tmp_path / "in"), "--guess-addresses", "--json"])
    rows = json.loads(capsys.readouterr().out)

    assert (status, json_status) == (1, 1)
    assert "(copy of " in shown.out
    assert "no address found" in shown.out
    assert "1 of them copies; 1 files or directories cannot be read" in shown.err
    addresses = {row["address"] for row in rows}
    assert addresses == {"ali@acme.com", None}


def test_an_index_that_does_not_exist_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(MaildepotError):
        list(MailLite(tmp_path / "none.db").find())
