"""The package as a script uses it: mailboxes in, emails and files out."""

from __future__ import annotations

import datetime
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import maildepot
from helpers import FakePff
from helpers import make_email
from helpers import outlook_tree
from helpers import write_mbox
from maildepot import ConfigError
from maildepot import DestinationError
from maildepot import Email
from maildepot import ExportError
from maildepot import IncompleteError
from maildepot import MailData
from maildepot import MaildepotError
from maildepot import MailHome
from maildepot import MailLite
from maildepot import export
from maildepot import save_attachments
from maildepot.accounts import AccountMap


def _with_file(
    message_id: str, name: str, data: str = "%PDF-1", *, date: str = "2019", **more: str
) -> bytes:
    sender = more.get("sender", "Bank <Info@Bank.com>")
    lines = [
        f"From: {sender}",
        "To: Ali Veli <ali@acme.com>",
        f"Subject: {more.get('subject', 'Invoice ' + message_id)}",
        f"Date: Tue, 05 Mar {date} 10:00:00 +0300",
        f"Message-ID: <{message_id}>",
        "MIME-Version: 1.0",
        'Content-Type: multipart/mixed; boundary="b"',
        "",
        "--b",
        "Content-Type: text/plain",
        "",
        "See the file.",
        "--b",
        "Content-Type: application/octet-stream",
        f'Content-Disposition: attachment; filename="{name}"',
        "",
        data,
        "--b--",
        "",
    ]
    return "\n".join(lines).encode()


@pytest.fixture
def backups(tmp_path: Path) -> Path:
    folder = tmp_path / "backups"
    write_mbox(
        folder / "ali@acme.com" / "Inbox",
        [
            _with_file("1", "invoice.pdf"),
            _with_file("2", "photo.jpg", "JPG", date="2020"),
            make_email("3", subject="Lunch"),
        ],
    )
    write_mbox(
        folder / "ali@acme.com" / "Old",
        [make_email("3", subject="Lunch"), _with_file("4", "invoice.pdf", "%PDF-4")],
    )
    return folder


def test_root_names_are_all_importable() -> None:
    for name in maildepot.__all__:
        assert getattr(maildepot, name) is not None
    assert len(maildepot.__all__) <= 24


def test_mailboxes_lists_what_is_there(backups: Path) -> None:
    mail = MailData(backups)

    assert len(mail) == 2
    assert [(box.account, box.folder) for box in mail] == [
        ("ali@acme.com", "Inbox"),
        ("ali@acme.com", "Old"),
    ]
    assert repr(mail) == f"MailData({backups.as_posix()!r})"


def test_mailboxes_refuses_what_is_not_a_path(tmp_path: Path) -> None:
    wrong: Any = [tmp_path]
    with pytest.raises(ConfigError, match="at least one"):
        MailData()
    with pytest.raises(ConfigError, match=r"MailData\(a, b\)"):
        MailData(wrong)
    with pytest.raises(FileNotFoundError, match="nowhere"):
        MailData(tmp_path / "nowhere")


def test_find_gives_each_email_once_with_its_parts(backups: Path) -> None:
    mail = MailData(backups)

    lunch = list(mail.find(subject="lunch"))
    invoice = next(mail.find(attachment="*.pdf"))

    assert len(lunch) == 1
    assert len(list(mail.find(subject="lunch", unique=False))) == 2
    assert invoice.sender == "Bank <Info@Bank.com>"
    assert invoice.address == "info@bank.com"
    assert invoice.recipients == "Ali Veli <ali@acme.com>"
    assert invoice.body.strip() == "See the file."
    assert invoice.message_id == "<1>"
    assert (invoice.account, invoice.folder) == ("ali@acme.com", "Inbox")
    assert invoice.mailbox.path.endswith("Inbox")
    assert invoice.size == len(invoice.data)
    assert repr(invoice) == "<Email 2019-03-05 'Bank <Info@Bank.com>' 'Invoice 1'>"
    file = invoice.attachments[0]
    assert (file.name, file.content_type) == (
        "invoice.pdf",
        "application/octet-stream",
    )
    assert file.data.strip() == b"%PDF-1"
    assert repr(file) == f"Attachment('invoice.pdf', {file.size} bytes)"


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"person": "bank"}, ["1", "2", "4"]),
        ({"person": "ayse@"}, ["3"]),
        ({"person": ["ayse", "bank.com"], "after": "2020"}, ["2"]),
        ({"after": "2020"}, ["2"]),
        ({"before": datetime.date(2020, 1, 1), "sender": "BANK"}, ["1", "4"]),
        ({"to": "ali veli"}, ["1", "2", "4"]),
        ({"text": "photo"}, ["2"]),
        ({"body": "numbers"}, ["3"]),
        ({"folder": "Old"}, ["3", "4"]),
        ({"account": "veli@*"}, []),
        ({"has_attachments": False}, ["3"]),
        ({"subject": "invoice [14]", "regex": True}, ["1", "4"]),
        ({"min_size": "1 GB"}, []),
        ({"max_size": 10_000, "unread": True}, []),
    ],
)
def test_find_filters(
    backups: Path, filters: dict[str, Any], expected: list[str]
) -> None:
    found = MailData(backups).find
    ids = sorted(email.message_id.strip("<>") for email in found(**filters))
    assert ids == expected


def test_find_refuses_an_empty_list(backups: Path) -> None:
    with pytest.raises(ConfigError, match="sender is an empty list"):
        MailData(backups).find(sender=[])


def test_find_names_what_it_could_not_read_at_the_end(backups: Path) -> None:
    (backups / "bad.pst").write_bytes(b"!BDN" + b"\0" * 600)
    mail = MailData(backups)
    found: list[Email] = []

    with pytest.raises(IncompleteError, match=r"bad\.pst") as caught:
        for email in mail.find():
            found.append(email)

    assert len(found) == 4
    assert caught.value.done == 4
    assert list(caught.value.failed) == [(backups / "bad.pst").as_posix()]
    assert len(list(mail.find(skip_unreadable=True))) == 4


def test_account_is_found_by_the_address_of_its_mail(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    root, store = outlook_tree()
    fake_pff.add(tmp_path / "outlook.pst", root, store=store)
    names = {email.account for email in MailData(tmp_path).find()}
    assert names == {"outlook"}

    by_address = list(MailData(tmp_path).find(account="*@*"))

    assert by_address
    assert "@" in by_address[0].account


def test_merge_reports_and_goes_on(backups: Path, tmp_path: Path) -> None:
    mail = MailData(backups, accounts={"*": "me"})

    planned = mail.merge(tmp_path / "out", dry_run=True)
    report = mail.merge(tmp_path / "out", scope="account", collapse="Old")
    tree = MailHome(tmp_path / "out")

    assert planned.written == 5
    assert (report.written, report.duplicates) == (4, 1)
    assert report.failures == {}
    assert tree.verify().is_ok
    assert repr(tree) == f"MailHome({(tmp_path / 'out').as_posix()!r})"
    write_mbox(backups / "ali@acme.com" / "New", [make_email("8")])
    later = MailData(backups, accounts={"*": "me"}).merge(
        tmp_path / "out", scope="account", collapse="Old"
    )
    assert (report.added, later.written, later.added) == (4, 5, 1)


def test_merge_finishes_and_then_names_the_unreadable(
    backups: Path, tmp_path: Path
) -> None:
    (backups / "bad.zip").write_bytes(b"PK\x03\x04 not a zip")

    with pytest.raises(IncompleteError, match="1 mail file could not") as caught:
        MailData(backups).merge(tmp_path / "out")

    assert caught.value.done.written == 5
    assert "archive cannot be read" in next(iter(caught.value.failed.values()))


def test_accounts_can_come_from_a_file(backups: Path, tmp_path: Path) -> None:
    names = tmp_path / "names.json"
    names.write_text('{"*Inbox": "work"}', encoding="utf-8")

    found = {box.folder: box.account for box in MailData(backups, accounts=names)}

    assert found == {"Inbox": "work", "Old": "ali@acme.com"}
    assert AccountMap({"*": "x"}) is not None


def test_mailboxes_name_archives_they_do_not_open(
    backups: Path, tmp_path: Path
) -> None:
    (backups / "older.rar").write_bytes(b"7z\xbc\xaf\x27\x1c")
    mail = MailData(backups)

    report = mail.merge(tmp_path / "out")

    assert mail.not_opened == [(backups / "older.rar").as_posix()]
    assert report.not_opened == mail.not_opened
    with pytest.raises(IncompleteError, match=r"older\.rar") as caught:
        mail.missing_from(tmp_path / "out")
    assert caught.value.done == []


def test_missing_from_tells_what_the_tree_lacks(backups: Path, tmp_path: Path) -> None:
    old = tmp_path / "old"
    write_mbox(old / "Inbox", [make_email("3", subject="Lunch"), make_email("9")])
    write_mbox(old / "Copy", [make_email("9"), make_email("3", body="More text " * 50)])
    MailData(backups).merge(tmp_path / "out")

    missing = MailData(old).missing_from(tmp_path / "out")

    assert sorted(email.message_id for email in missing) == ["<3>", "<9>"]
    assert not missing[0].is_loaded
    assert b"Message-ID" in missing[0].data
    assert missing[0].is_loaded
    assert MailData(backups).missing_from(MailHome(tmp_path / "out")) == []
    assert len(MailData(old).missing_from(MailData(old))) == 0
    (tmp_path / "empty").mkdir()
    with pytest.raises(MaildepotError, match="nothing was compared"):
        MailData(tmp_path / "empty").missing_from(old)


def test_split_folders_of_a_tree_are_one_folder(backups: Path, tmp_path: Path) -> None:
    MailData(backups).merge(tmp_path / "out", max_size=500)
    tree = MailHome(tmp_path / "out")
    files = [path.name for path in (tmp_path / "out" / "ali@acme.com").iterdir()]

    assert "Inbox-002" in files
    assert len(list(tree.find(folder="Inbox"))) == 3
    assert {box.folder for box in tree} == {"Inbox", "Old"}
    assert {box.folder for box in MailData(tmp_path / "out")} == {"Inbox", "Old"}


def test_deleted_thunderbird_mail_goes_to_trash(tmp_path: Path) -> None:
    deleted = b"X-Mozilla-Status: 0009\n" + make_email("1")
    write_mbox(
        tmp_path / "in" / "Inbox",
        [deleted, b"X-Mozilla-Status: 0001\n" + make_email("2")],
    )

    MailData(tmp_path / "in", accounts={"*": "me"}).merge(tmp_path / "out")
    emails = list(MailHome(tmp_path / "out").find())

    assert sorted((email.folder, email.message_id) for email in emails) == [
        ("Inbox", "<2>"),
        ("Trash", "<1>"),
    ]
    trash = (tmp_path / "out" / "me" / "Trash").read_bytes()
    assert b"X-Mozilla-Status: 0001" in trash
    assert MailHome(tmp_path / "out").verify(deep=True).is_ok


def test_index_finds_and_reads_on_request(backups: Path, tmp_path: Path) -> None:
    index = MailLite(tmp_path / "mail.db")
    with pytest.raises(MaildepotError):
        list(index.find("lunch"))

    report = index.update(MailData(backups))
    emails = list(index.find(person="bank"))

    assert (report.indexed, report.messages, report.failures) == (2, 5, {})
    assert len(emails) == 3
    assert not emails[0].is_loaded
    assert emails[0].body.strip() == "See the file."
    # In the wrong order, and one of them twice.
    names = [emails[index].attachments[0].name for index in (2, 0, 1, 0)]
    assert sorted(names) == ["invoice.pdf"] * 3 + ["photo.jpg"]
    assert "mail.db" in repr(index)


def test_email_of_an_index_that_moved_says_so(backups: Path, tmp_path: Path) -> None:
    index = MailLite(tmp_path / "mail.db")
    index.update(MailData(backups))
    first = next(index.find(subject="Invoice 1"))
    second = next(index.find(subject="Invoice 4"))
    write_mbox(backups / "ali@acme.com" / "Inbox", [make_email("77")])
    (backups / "ali@acme.com" / "Old").unlink()

    with pytest.raises(MaildepotError, match="update the index"):
        _ = first.data
    with pytest.raises(MaildepotError, match="Old"):
        _ = second.data


def test_calls_say_what_they_take(backups: Path, tmp_path: Path) -> None:
    index = MailLite(tmp_path / "mail.db")
    wrong: Any = [backups]

    assert index.update(backups).messages == 5
    with pytest.raises(ConfigError, match=r"give MailData\(a, b\)"):
        index.update(wrong)
    with pytest.raises(ConfigError, match=r"give MailData\(a, b\)"):
        MailData(backups).missing_from(wrong)


def test_index_names_a_mailbox_it_cannot_read(backups: Path, tmp_path: Path) -> None:
    (backups / "bad.pst").write_bytes(b"!BDN" + b"\0" * 600)
    index = MailLite(tmp_path / "mail.db")

    with pytest.raises(IncompleteError) as caught:
        index.update(MailData(backups))

    assert "bad.pst" in next(iter(caught.value.failed))
    assert len(list(index.find())) == 4


def test_export_writes_files_or_one_zip(backups: Path, tmp_path: Path) -> None:
    mail = MailData(backups)
    target = tmp_path / "new" / "found.zip"

    files = export(mail.find(sender="bank"), tmp_path / "out")
    planned = export(mail.find(sender="bank"), target, "txt", dry_run=True)
    zipped = export(mail.find(sender="bank"), target, "txt", attachments=True)

    assert len(files) == 3
    assert all(path.is_file() for path in files)
    assert [path.name for path in tmp_path.iterdir()].count("new") == 1
    assert set(planned) <= set(zipped)
    with zipfile.ZipFile(target) as archive:
        inside = archive.infolist()
        assert archive.testzip() is None
    assert {target / entry.filename for entry in inside} >= set(zipped)
    assert (2019, 3, 5) in {entry.date_time[:3] for entry in inside}
    assert [path.name for path in target.parent.iterdir()] == ["found.zip"]
    with pytest.raises(ExportError, match="exists"):
        export(mail.find(), target)
    assert export(mail.find(sender="nobody"), tmp_path / "none.zip") == []
    assert save_attachments(mail.find(), tmp_path / "none.zip", names="*.doc") == []
    assert not (tmp_path / "none.zip").exists()


def test_export_takes_one_email_and_refuses_others(
    backups: Path, tmp_path: Path
) -> None:
    email = next(MailData(backups).find(subject="lunch"))
    wrong: Any = ["lunch"]
    wrong_format: Any = "docx"

    assert len(export(email, tmp_path / "one", flat=True)) == 1
    with pytest.raises(ConfigError, match=r"what find\(\) returned"):
        export(wrong, tmp_path / "two")
    with pytest.raises(MaildepotError, match="docx"):
        export(email, tmp_path / "two", wrong_format)


def test_export_finishes_before_it_names_the_unreadable(
    backups: Path, tmp_path: Path
) -> None:
    (backups / "bad.pst").write_bytes(b"!BDN" + b"\0" * 600)
    mail = MailData(backups)

    with pytest.raises(IncompleteError) as exported:
        export(mail.find(), tmp_path / "found.zip")
    with pytest.raises(IncompleteError) as saved:
        save_attachments(mail.find(), tmp_path / "files")

    assert len(exported.value.done) == 4
    assert (tmp_path / "found.zip").is_file()
    assert len(saved.value.done) == 3


def test_export_leaves_no_zip_after_an_error(backups: Path, tmp_path: Path) -> None:
    def broken() -> Iterator[Email]:
        yield next(MailData(backups).find())
        raise RuntimeError("stop")

    with pytest.raises(RuntimeError, match="stop"):
        export(broken(), tmp_path / "a.zip")

    assert [path.name for path in tmp_path.iterdir()] == ["backups"]


def test_save_attachments_sorts_and_chooses(backups: Path, tmp_path: Path) -> None:
    mail = MailData(backups)
    out = tmp_path / "files"

    pdfs = save_attachments(
        mail.find(), out, names="*.PDF", subfolder="{year}/{sender}"
    )
    by_month = save_attachments(
        mail.find(), tmp_path / "m.zip", subfolder="{account}/{month}"
    )
    again = save_attachments(mail.find(), out, names="*.pdf", subfolder="{year}")

    names = sorted(path.relative_to(out).as_posix() for path in pdfs)
    assert names == [
        "2019/info@bank.com/invoice-01.pdf",
        "2019/info@bank.com/invoice.pdf",
    ]
    assert (tmp_path / "m.zip/ali@acme.com/2020-03/photo.jpg") in by_month
    assert len(again) == 2
    assert (out / "manifest.csv").is_file()
    with pytest.raises(ConfigError, match="unknown part"):
        save_attachments(mail.find(), out, subfolder="{day}")


def test_tree_refuses_a_folder_without_a_merge(tmp_path: Path) -> None:
    nowhere = MailHome(tmp_path / "nowhere")
    with pytest.raises(FileNotFoundError, match="no mail home"):
        list(nowhere.find())
    with pytest.raises(FileNotFoundError, match="no mail home"):
        print(nowhere.accounts)
    with pytest.raises(DestinationError, match="no mail home"):
        nowhere.update()
    assert not nowhere.path.exists()
    (tmp_path / "file").write_bytes(b"")
    with pytest.raises(FileNotFoundError, match="but a file"):
        MailHome(tmp_path / "file")
    with pytest.raises(DestinationError):
        MailHome(tmp_path).verify()


def test_incomplete_error_shows_a_few_reasons() -> None:
    failed = {f"box{number}": "damaged" for number in range(9)}

    text = str(IncompleteError("report", failed))

    assert "box0" in text
    assert "box8" not in text


def test_tree_below_the_backups_is_not_merged_into_itself(
    backups: Path, tmp_path: Path
) -> None:
    write_mbox(tmp_path / "backups" / "Single", [make_email("5")])
    out = backups / "merged"
    first = MailData(backups).merge(out, dedup=False)
    second = MailData(backups).merge(out, dedup=False)
    # The tree now holds the only other copy of this file.
    third = MailData(backups / "Single", out).merge(tmp_path / "other")

    assert (first.written, second.written) == (6, 6)
    assert (third.written, third.duplicates) == (6, 0)
    assert MailHome(out).verify(deep=True).is_ok


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Mailboxes", MailData),
        ("MailTree", MailHome),
        ("MailIndex", MailLite),
    ],
)
def test_the_names_of_2_0_work_with_a_warning(old: str, new: type) -> None:
    with pytest.warns(DeprecationWarning, match=f"is now maildepot.{new.__name__}"):
        assert getattr(maildepot, old) is new
    assert old not in maildepot.__all__


def test_other_names_are_no_attributes() -> None:
    with pytest.raises(AttributeError, match="'Mailbags'"):
        _ = maildepot.Mailbags
