"""Mail is never lost, or left unread, without the report saying so.

Each test stands for one way in which maildepot 1.1.4 and earlier lost mail.
"""

from __future__ import annotations

import csv
import gzip
import os
import zipfile
from collections.abc import Callable
from collections.abc import Mapping
from pathlib import Path

import pytest

from helpers import PR_ATTACH_LONG_FILENAME
from helpers import PR_ATTACH_METHOD
from helpers import PR_MESSAGE_CLASS
from helpers import PR_SUBJECT
from helpers import PST_HEADER
from helpers import SUBMITTED_TICKS
from helpers import FakePff
from helpers import FakePffAttachment
from helpers import FakePffFolder
from helpers import FakePffMessage
from helpers import long_value
from helpers import make_email
from helpers import pst_mail
from helpers import text_value
from helpers import time_value
from helpers import write_maildir
from helpers import write_mbox
from maildepot._cli import main
from maildepot._exceptions import DestinationError
from maildepot._export.attachments import AttachmentStore
from maildepot._merge.options import MergeOptions
from maildepot._merge.results import MergeReport
from maildepot._merge.run import merge_mailboxes
from maildepot._merge.verify import verify_tree
from maildepot._scan.copies import mark_copies
from maildepot._scan.find import find_sources
from maildepot._search.filters import MessageFilter
from maildepot._search.find import find_messages

PR_START_DATE = 0x0060
PR_END_DATE = 0x0061
HOUR = 36_000_000_000


def _merge(source: Path, tree: Path, **options: object) -> MergeReport:
    chosen = MergeOptions(name_by_address=False, **options)  # type: ignore[arg-type]
    return merge_mailboxes(find_sources([source]), tree, chosen)


def _subjects(tree: Path) -> list[str]:
    found: list[str] = []
    for message in find_messages(find_sources([tree]), unique=False):
        found.append(message.subject)
    return sorted(found)


def _numbered(count: int) -> list[bytes]:
    messages: list[bytes] = []
    for number in range(1, count + 1):
        messages.append(make_email(str(number), subject=f"m{number}"))
    return messages


def _issues(tree: Path) -> list[Mapping[str, str]]:
    path = tree / "_maildepot" / "issues.csv"
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _appointment(
    subject: str, attachments: list[FakePffAttachment] | None = None
) -> FakePffMessage:
    return FakePffMessage(
        {
            PR_MESSAGE_CLASS: text_value("IPM.Appointment"),
            PR_SUBJECT: text_value(subject),
            PR_START_DATE: time_value(SUBMITTED_TICKS),
            PR_END_DATE: time_value(SUBMITTED_TICKS + HOUR),
        },
        attachments=attachments,
    )


# 1 and 2: the tree was changed between two merges.


def _add_as_thunderbird_does(path: Path, message: bytes) -> None:
    with path.open("ab") as handle:
        handle.write(b"From - Tue Mar 05 10:00:00 2019\n" + message + b"\n")


def test_mail_that_arrived_in_the_tree_is_not_cut_off(tmp_path: Path) -> None:
    write_mbox(tmp_path / "old" / "a" / "Inbox", _numbered(2))
    _merge(tmp_path / "old", tmp_path / "mail")
    inbox = tmp_path / "mail" / "a" / "Inbox"
    _add_as_thunderbird_does(inbox, make_email("new", subject="arrived"))
    before = inbox.read_bytes()
    write_mbox(tmp_path / "more" / "a" / "Sent", [make_email("9", subject="sent")])

    with pytest.raises(DestinationError, match=r"a/Inbox \(\d+ bytes longer\)"):
        _merge(tmp_path / "more", tmp_path / "mail")

    assert inbox.read_bytes() == before
    assert not (tmp_path / "mail" / "a" / "Sent").exists()


def test_accepted_changes_keep_the_mail_that_arrived(tmp_path: Path) -> None:
    write_mbox(tmp_path / "old" / "a" / "Inbox", _numbered(2))
    _merge(tmp_path / "old", tmp_path / "mail")
    arrived = make_email("new", subject="arrived")
    _add_as_thunderbird_does(tmp_path / "mail" / "a" / "Inbox", arrived)
    write_mbox(
        tmp_path / "more" / "a" / "Inbox", [arrived, make_email("9", subject="more")]
    )

    report = merge_mailboxes(
        find_sources([tmp_path / "more"]),
        tmp_path / "mail",
        MergeOptions(name_by_address=False),
        accept_changes=True,
    )

    assert (report.written, report.duplicates) == (1, 1)
    assert _subjects(tmp_path / "mail" / "a") == ["arrived", "m1", "m2", "more"]
    assert verify_tree(tmp_path / "mail", deep=True).is_ok


def test_mail_of_a_file_moved_away_is_no_duplicate(tmp_path: Path) -> None:
    write_mbox(tmp_path / "old" / "a" / "Inbox", _numbered(2))
    _merge(tmp_path / "old", tmp_path / "mail")
    (tmp_path / "mail" / "a" / "Inbox").unlink()
    write_mbox(tmp_path / "more" / "a" / "Inbox", _numbered(3))
    sources = find_sources([tmp_path / "more"])
    options = MergeOptions(name_by_address=False)

    with pytest.raises(DestinationError, match=r"a/Inbox \(gone\)"):
        merge_mailboxes(sources, tmp_path / "mail", options)
    report = merge_mailboxes(sources, tmp_path / "mail", options, accept_changes=True)

    assert (report.written, report.duplicates) == (3, 0)
    assert _subjects(tmp_path / "mail" / "a") == ["m1", "m2", "m3"]


def test_deleted_mail_comes_back_from_its_own_source(tmp_path: Path) -> None:
    write_mbox(tmp_path / "old" / "a" / "Inbox", _numbered(3))
    write_mbox(tmp_path / "old" / "a" / "Sent", [make_email("s", subject="sent")])
    _merge(tmp_path / "old", tmp_path / "mail")
    write_mbox(tmp_path / "mail" / "a" / "Inbox", _numbered(1))

    report = merge_mailboxes(
        find_sources([tmp_path / "old"]),
        tmp_path / "mail",
        MergeOptions(name_by_address=False),
        accept_changes=True,
    )

    # One of the three is the mail of Sent, merged before.
    assert (report.written, report.duplicates) == (3, 1)
    assert _subjects(tmp_path / "mail" / "a") == ["m1", "m2", "m3", "sent"]
    assert verify_tree(tmp_path / "mail", deep=True).is_ok


# 3: a cut-off copy is read before the full one.


def test_a_fuller_copy_is_kept_beside_a_cut_off_one(tmp_path: Path) -> None:
    full = make_email("1", subject="offer", body="The whole text of it. " * 20)
    write_mbox(tmp_path / "1" / "a" / "Inbox", [make_email("1", body="")])
    write_mbox(tmp_path / "2" / "a" / "Inbox", [full, full])

    _merge(tmp_path / "1", tmp_path / "mail")
    report = _merge(tmp_path / "2", tmp_path / "mail")

    assert (report.written, report.duplicates, report.issues) == (1, 1, 1)
    assert b"The whole text" in (tmp_path / "mail" / "a" / "Inbox").read_bytes()
    (issue,) = _issues(tmp_path / "mail")
    assert "more text; both are kept" in issue["issue"]


# 4: emails without a Message-ID that differ only where nobody looked.


def _html_email(text: str) -> bytes:
    return (
        "From: a@x.org\nSubject: s\nDate: Tue, 05 Mar 2019 10:00:00 +0000\n"
        "Content-Type: multipart/alternative; boundary=B\n\n--B\n"
        "Content-Type: text/plain\n\n\n--B\nContent-Type: text/html\n\n"
        f"<p>{text}</p>\n--B--\n"
    ).encode()


def _forwarding_email(text: str) -> bytes:
    return (
        "From: a@x.org\nSubject: s\nDate: Tue, 05 Mar 2019 10:00:00 +0000\n"
        "Content-Type: multipart/mixed; boundary=B\n\n--B\n"
        "Content-Type: text/plain\n\nsee attached\n--B\n"
        f"Content-Type: message/rfc822\n\nSubject: {text}\n\n{text}\n--B--\n"
    ).encode()


@pytest.mark.parametrize("build", [_html_email, _forwarding_email])
def test_different_emails_without_an_id_are_no_duplicates(
    tmp_path: Path, build: Callable[[str], bytes]
) -> None:
    messages = [build("one"), build("two"), build("two")]
    write_mbox(tmp_path / "src" / "a" / "Inbox", messages)

    report = _merge(tmp_path / "src", tmp_path / "mail")

    assert (report.written, report.duplicates) == (2, 1)


# 5: a file or an archive that cannot be opened.


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("bad.zip", b"PK\x03\x04broken"),
        ("bad.tar.gz", b"\x1f\x8bbroken"),
        ("empty.pst", b""),
        ("damaged.pst", b"\0" * 600),
    ],
)
def test_what_cannot_be_opened_is_reported(
    tmp_path: Path, name: str, content: bytes, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "src" / "a" / "Inbox", _numbered(1))
    (tmp_path / "src" / name).write_bytes(content)

    status = main(["merge", str(tmp_path / "src"), "--to", str(tmp_path / "mail")])

    assert status == 1
    errors = capsys.readouterr().err
    assert "[FAIL]" in errors
    assert name in errors
    assert not verify_tree(tmp_path / "mail").is_ok


def test_a_file_without_permission_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_mbox(tmp_path / "src" / "a" / "Inbox", _numbered(1))
    write_mbox(tmp_path / "src" / "a" / "Sent", _numbered(1))
    original = Path.open

    def refuse(path: Path, *args: object, **options: object) -> object:
        if path.parts[-3:] == ("src", "a", "Sent"):
            raise PermissionError(13, "Permission denied", str(path))
        return original(path, *args, **options)  # type: ignore[call-overload]

    monkeypatch.setattr(Path, "open", refuse)
    report = _merge(tmp_path / "src", tmp_path / "mail")

    assert (report.written, report.errors) == (1, 1)
    failed = [result for result in report.results if result.status == "failed"]
    assert failed[0].source.path.endswith("/a/Sent")


def test_a_repaired_archive_is_read_and_no_longer_a_problem(tmp_path: Path) -> None:
    archive = tmp_path / "src" / "a.zip"
    archive.parent.mkdir()
    archive.write_bytes(b"PK\x03\x04broken")
    _merge(tmp_path / "src", tmp_path / "mail")
    write_mbox(tmp_path / "box", _numbered(2))
    with zipfile.ZipFile(archive, "w") as zip_file:
        zip_file.write(tmp_path / "box", "Inbox")

    report = _merge(tmp_path / "src", tmp_path / "mail")

    assert (report.written, report.errors) == (2, 0)
    assert verify_tree(tmp_path / "mail", deep=True).is_ok


# 6: folders of an Outlook file.


def test_an_outlook_folder_that_cannot_be_read_is_reported(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    inbox = FakePffFolder("Inbox", [pst_mail(1)])
    root = FakePffFolder(None, children=[inbox, None])
    fake_pff.add(tmp_path / "src" / "x.pst", root)

    report = _merge(tmp_path / "src", tmp_path / "mail")

    assert (report.written, report.errors) == (1, 1)
    assert "cannot be read" in _issues(tmp_path / "mail")[0]["issue"]
    assert not verify_tree(tmp_path / "mail", deep=True).is_ok


def test_outlook_mail_outside_the_usual_folders_is_read(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    top = FakePffFolder(
        "Top of Personal Folders",
        [pst_mail(3)],
        [FakePffFolder("Inbox", [pst_mail(1)])],
        identifier=9,
    )
    recovered = FakePffFolder("Recovered", [pst_mail(2)], identifier=10)
    root = FakePffFolder(None, children=[top, recovered])
    fake_pff.add(tmp_path / "src" / "x.pst", root)

    report = _merge(tmp_path / "src", tmp_path / "mail")

    assert report.written == 3


# 7: a file repaired after a failed merge.


def test_a_repaired_outlook_file_of_the_same_size_is_read_from_its_start(
    tmp_path: Path, fake_pff: FakePff, monkeypatch: pytest.MonkeyPatch
) -> None:
    inbox = FakePffFolder("Inbox", [pst_mail(number) for number in range(1, 6)])
    path = tmp_path / "src" / "x.pst"
    fake_pff.add(path, FakePffFolder(None, children=[inbox]))
    read = inbox.get_sub_message

    def break_at_the_fourth(index: int) -> FakePffMessage:
        if index == 3:
            raise RuntimeError("libpff stopped")
        return read(index)

    monkeypatch.setattr(inbox, "get_sub_message", break_at_the_fourth)
    assert _merge(tmp_path / "src", tmp_path / "mail").written == 3

    monkeypatch.setattr(inbox, "get_sub_message", read)
    inbox.messages[:0] = [pst_mail(91), pst_mail(92)]
    inbox.number_of_sub_messages = 7
    os.utime(path, (2_000_000_000, 2_000_000_000))
    report = _merge(tmp_path / "src", tmp_path / "mail")

    assert (report.written, report.duplicates) == (4, 3)


def test_a_replaced_gz_file_is_read_from_its_start(tmp_path: Path) -> None:
    messages: list[bytes] = []
    for number in range(400):
        messages.append(make_email(f"a{number}", body=os.urandom(3000).hex()))
    write_mbox(tmp_path / "first", messages)
    write_mbox(tmp_path / "second", _numbered(400))
    compressed = gzip.compress((tmp_path / "first").read_bytes())
    path = tmp_path / "src" / "Inbox.gz"
    path.parent.mkdir()
    path.write_bytes(compressed[: len(compressed) // 2])
    assert _merge(tmp_path / "src", tmp_path / "mail").errors == 1

    path.write_bytes(gzip.compress((tmp_path / "second").read_bytes()))
    os.utime(path, (2_000_000_000, 2_000_000_000))

    assert _merge(tmp_path / "src", tmp_path / "mail").written == 400


# 8 and 9: mailboxes that were not recognized.


def test_maildir_files_with_the_names_of_other_programs_are_read(
    tmp_path: Path,
) -> None:
    write_maildir(
        tmp_path / "src" / "INBOX",
        {
            "cur/1262304000_0.1234.host,U=1,FMD5=ab:2,S".replace(":", ";"): make_email(
                "1"
            ),
            "cur/1262304001.M1P2.host": make_email("2"),
            "cur/msg.abc": make_email("3"),
        },
    )

    assert _merge(tmp_path / "src", tmp_path / "mail").written == 3


@pytest.mark.parametrize("name", ["node.js", "old.dat", "notes.txt", "report.html"])
def test_a_mail_folder_may_have_the_name_of_another_file(
    tmp_path: Path, name: str
) -> None:
    write_mbox(tmp_path / "src" / "a" / name, _numbered(1))

    _merge(tmp_path / "src", tmp_path / "mail")

    assert (tmp_path / "mail" / "a" / name).is_file()
    assert _subjects(tmp_path / "mail") == ["m1"]


@pytest.mark.parametrize("start", [b"\n", b"\r\n\r\n", b"\xef\xbb\xbf"])
def test_an_mbox_file_may_start_with_a_blank_line_or_a_mark(
    tmp_path: Path, start: bytes
) -> None:
    path = tmp_path / "src" / "a" / "Inbox"
    write_mbox(path, _numbered(2))
    path.write_bytes(start + path.read_bytes())

    assert _merge(tmp_path / "src", tmp_path / "mail").written == 2


def test_an_mbox_file_without_blank_lines_holds_several_emails(tmp_path: Path) -> None:
    path = tmp_path / "src" / "a" / "Inbox"
    path.parent.mkdir(parents=True)
    data = b""
    for message in _numbered(3):
        data += b"From ali@acme.com Tue Mar 05 10:00:00 2019\n" + message.rstrip()
        data += b"\n"
    path.write_bytes(data)

    assert _merge(tmp_path / "src", tmp_path / "mail").written == 3


# 11: calendars.


def test_an_edited_calendar_file_is_continued(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    kinds = frozenset({"calendar"})
    folder = FakePffFolder("Calendar", [_appointment("One")])
    fake_pff.add(tmp_path / "1" / "x.pst", FakePffFolder(None, children=[folder]))
    _merge(tmp_path / "1", tmp_path / "mail", include=kinds)
    path = tmp_path / "mail" / "_items" / "x" / "calendar" / "Calendar.ics"
    path.write_bytes(path.read_bytes().rstrip().replace(b"\r\n", b"\n"))
    folder = FakePffFolder("Calendar", [_appointment("One"), _appointment("Two")])
    fake_pff.add(tmp_path / "2" / "x.pst", FakePffFolder(None, children=[folder]))

    _merge(tmp_path / "2", tmp_path / "mail", include=kinds)

    data = path.read_bytes()
    assert data.count(b"BEGIN:VEVENT") == 2
    assert data.count(b"END:VCALENDAR") == 1
    assert data.endswith(b"END:VCALENDAR\r\n")


def test_a_calendar_without_a_last_line_end_is_continued(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    kinds = frozenset({"calendar", "tasks"})
    path = tmp_path / "mail" / "_items" / "x" / "tasks" / "Tasks.ics"
    task = FakePffMessage(
        {PR_MESSAGE_CLASS: text_value("IPM.Task"), PR_SUBJECT: text_value("Pay")}
    )
    folder = FakePffFolder("Tasks", [task])
    fake_pff.add(tmp_path / "1" / "x.pst", FakePffFolder(None, children=[folder]))
    _merge(tmp_path / "1", tmp_path / "mail", include=kinds)
    path.write_bytes(path.read_bytes().replace(b"\r\nEND:VCALENDAR\r\n", b""))
    other = FakePffMessage(
        {PR_MESSAGE_CLASS: text_value("IPM.Task"), PR_SUBJECT: text_value("Call")}
    )
    folder = FakePffFolder("Tasks", [task, other])
    fake_pff.add(tmp_path / "2" / "x.pst", FakePffFolder(None, children=[folder]))

    _merge(tmp_path / "2", tmp_path / "mail", include=kinds)

    files = sorted(path.parent.iterdir())
    text = b"".join(file.read_bytes() for file in files)
    assert text.count(b"SUMMARY:Pay") == 1
    assert text.count(b"SUMMARY:Call") == 1


# 12: copies whose original was not chosen.


def test_a_copy_is_read_when_its_original_was_not_chosen(tmp_path: Path) -> None:
    for year in ("2019", "2020"):
        write_mbox(tmp_path / year / "a" / "Inbox", _numbered(1))
    every = mark_copies(find_sources([tmp_path / "2019", tmp_path / "2020"]))
    chosen = [source for source in every if "2020" in source.path]
    assert chosen[0].copy_of is not None

    report = merge_mailboxes(chosen, tmp_path / "mail")

    assert report.written == 1
    assert len(list(find_messages(chosen))) == 1


# 13: attachments.


def _email_with(name: str, content: str) -> bytes:
    return (
        f"From: a@x.org\nMessage-ID: <{content}>\nSubject: s\n"
        f"Content-Type: multipart/mixed; boundary=B\n\n--B\n"
        f'Content-Type: text/csv; name="{name}"\n\n{content}\n--B--\n'
    ).encode()


def _save_attachments(source: Path, target: Path) -> None:
    store = AttachmentStore(target)
    for found in find_messages(find_sources([source])):
        store.add_all(found)
    store.close()


def _manifest(path: Path) -> list[str]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [row["file"] for row in csv.DictReader(handle)]


def test_the_manifest_does_not_replace_an_attachment(tmp_path: Path) -> None:
    messages = [_email_with("manifest.csv", "one"), _email_with("b.csv", "two")]
    write_mbox(tmp_path / "src" / "Inbox", messages)

    _save_attachments(tmp_path / "src", tmp_path / "out")

    assert (tmp_path / "out" / "manifest-01.csv").read_bytes().strip() == b"one"
    assert _manifest(tmp_path / "out" / "manifest.csv") == ["manifest-01.csv", "b.csv"]


def test_the_manifest_of_an_earlier_run_is_continued(tmp_path: Path) -> None:
    write_mbox(tmp_path / "1" / "Inbox", [_email_with("a.csv", "one")])
    write_mbox(
        tmp_path / "2" / "Inbox",
        [_email_with("a.csv", "one"), _email_with("a.csv", "two")],
    )

    _save_attachments(tmp_path / "1", tmp_path / "out")
    _save_attachments(tmp_path / "1", tmp_path / "out")
    _save_attachments(tmp_path / "2", tmp_path / "out")

    names = sorted(path.name for path in (tmp_path / "out").iterdir())
    assert names == ["a-01.csv", "a.csv", "manifest.csv"]
    rows = _manifest(tmp_path / "out" / "manifest.csv")
    assert rows == ["a.csv", "a.csv", "a-01.csv"]


def test_a_manifest_of_another_program_is_left_alone(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "Inbox", [_email_with("a.csv", "one")])
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "manifest.csv").write_bytes(b"mine")

    _save_attachments(tmp_path / "src", tmp_path / "out")

    assert (tmp_path / "out" / "manifest.csv").read_bytes() == b"mine"
    assert _manifest(tmp_path / "out" / "manifest-01.csv") == ["a.csv"]


# Failures that stopped too much, or were not named.


def test_one_odd_email_does_not_stop_its_mailbox(tmp_path: Path) -> None:
    odd = [
        b"Subject: =?foo-bar?B?//8=?=\nFrom: x\nDate: 32 Foo 99999\n\nx\n",
        b'Content-Type: text/plain; charset="\0"\nSubject: n\n\n\xff\n',
        b"Content-Type: text/plain; charset=hex\nSubject: n2\n\nzz\n",
        b"Content-Type: text/plain; charset=idna\nSubject: n3\n\n\xff\n",
    ]
    write_mbox(tmp_path / "src" / "a" / "Inbox", [*odd, make_email("last")])

    report = _merge(tmp_path / "src", tmp_path / "mail")

    assert (report.written, report.errors) == (5, 0)
    everything = MessageFilter(texts=("numbers",))
    assert len(list(find_messages(find_sources([tmp_path]), everything))) == 1


def test_one_eml_file_that_cannot_be_read_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "src").mkdir()
    for number in range(3):
        path = tmp_path / "src" / f"{number}.eml"
        path.write_bytes(make_email(str(number)))
    original = Path.read_bytes

    def refuse(path: Path) -> bytes:
        if path.name == "1.eml":
            raise PermissionError(13, "Permission denied", str(path))
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", refuse)
    report = _merge(tmp_path / "src", tmp_path / "mail")

    assert (report.written, report.errors) == (2, 1)
    assert "1.eml cannot be read" in _issues(tmp_path / "mail")[0]["issue"]


def test_an_item_that_cannot_be_converted_does_not_stop_the_file(
    tmp_path: Path, fake_pff: FakePff, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object) -> None:
        raise ValueError("bad date")

    contact = pst_mail(7, message_class="IPM.Contact")
    children: list[FakePffFolder | None] = [
        FakePffFolder("Contacts", [contact]),
        FakePffFolder("Inbox", [pst_mail(1)]),
    ]
    fake_pff.add(tmp_path / "src" / "x.pst", FakePffFolder(None, children=children))
    monkeypatch.setattr("maildepot._merge.items.contact_card", fail)

    report = _merge(
        tmp_path / "src", tmp_path / "mail", include=frozenset({"contacts"})
    )

    assert (report.written, report.errors) == (1, 1)


def test_an_attachment_of_an_appointment_is_named_in_the_issues(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    agenda = FakePffAttachment(
        {
            PR_ATTACH_METHOD: long_value(1),
            PR_ATTACH_LONG_FILENAME: text_value("agenda.pdf"),
        },
        b"PDF",
    )
    folder = FakePffFolder("Calendar", [_appointment("Meeting", [agenda])])
    fake_pff.add(tmp_path / "src" / "x.pst", FakePffFolder(None, children=[folder]))

    report = _merge(
        tmp_path / "src", tmp_path / "mail", include=frozenset({"calendar"})
    )

    assert report.issues == 1
    assert "agenda.pdf" in _issues(tmp_path / "mail")[0]["issue"]


def test_folders_named_like_gmail_views_are_folders(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "a" / "Inbox", _numbered(1))
    write_mbox(tmp_path / "src" / "a" / "Important", _numbered(2))

    _merge(tmp_path / "src", tmp_path / "mail")

    assert _subjects(tmp_path / "mail" / "a" / "Important") == ["m1", "m2"]


def test_a_grown_mailbox_adds_only_what_is_new_without_dedup(tmp_path: Path) -> None:
    path = tmp_path / "src" / "a" / "Inbox"
    write_mbox(path, [*_numbered(2), *_numbered(1)])
    assert _merge(tmp_path / "src", tmp_path / "mail", deduplicate=False).written == 3
    write_mbox(path, _numbered(4))

    report = _merge(tmp_path / "src", tmp_path / "mail", deduplicate=False)

    assert report.written == 2


def test_a_failed_mailbox_shows_in_verify_and_find(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_mbox(tmp_path / "src" / "a" / "Inbox", _numbered(1))
    (tmp_path / "src" / "x.pst").write_bytes(PST_HEADER)
    _merge(tmp_path / "src", tmp_path / "mail")

    (problem,) = verify_tree(tmp_path / "mail", deep=True).problems
    status = main(["find", str(tmp_path / "src"), "--from", "ali"])

    assert (problem.kind, problem.path.endswith("x.pst")) == ("unfinished", True)
    assert status == 1
    output = capsys.readouterr()
    assert "m1" in output.out
    assert "x.pst" in output.err


def test_verify_unpacks_an_outlook_file_of_an_archive(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    folder = FakePffFolder("Inbox", [pst_mail(1)])
    path = tmp_path / "x.pst"
    fake_pff.add(path, FakePffFolder(None, children=[folder]))
    (tmp_path / "src").mkdir()
    with zipfile.ZipFile(tmp_path / "src" / "z.zip", "w") as zip_file:
        zip_file.write(path, "x.pst")
    _merge(tmp_path / "src", tmp_path / "mail")

    report = verify_tree(tmp_path / "mail", deep=True)

    assert report.is_ok
    assert report.source_messages == 1


def test_an_email_that_is_itself_a_file_has_an_attachment(tmp_path: Path) -> None:
    message = (
        b"From: scanner@x\nMessage-ID: <1>\nSubject: Scan\n"
        b'Content-Type: application/pdf; name="scan.pdf"\n'
        b"Content-Transfer-Encoding: base64\n\nJVBERg==\n"
    )
    write_mbox(tmp_path / "src" / "Inbox", [message])

    wanted = MessageFilter(has_attachments=True)
    (found,) = find_messages(find_sources([tmp_path / "src"]), wanted)

    assert found.attachments == ["scan.pdf"]


def test_a_changed_mailbox_keeps_its_account(tmp_path: Path) -> None:
    path = tmp_path / "src" / "box" / "Inbox"
    write_mbox(path, _numbered(2))
    first = merge_mailboxes(find_sources([tmp_path / "src"]), tmp_path / "mail")
    others = [make_email(f"o{n}").replace(b"ayse@", b"other@") for n in range(9)]
    write_mbox(path, [*_numbered(2), *others])

    second = merge_mailboxes(find_sources([tmp_path / "src"]), tmp_path / "mail")

    assert (second.written, second.duplicates) == (9, 2)
    assert second.files == first.files
