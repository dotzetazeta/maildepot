from __future__ import annotations

import errno
import json
import zipfile
from pathlib import Path

import pytest
from crawler.tools import ProgressMeter

from helpers import make_email
from helpers import write_maildir
from helpers import write_mbox
from maildepot._exceptions import ConfigError
from maildepot._merge.run import merge_mailboxes
from maildepot._scan.copies import mark_copies
from maildepot._scan.files import file_size
from maildepot._scan.find import _is_broken_link
from maildepot._scan.find import find_sources
from maildepot._scan.kinds import detect_kind
from maildepot._scan.kinds import lost_bytes
from maildepot._scan.mailbox import AccountMap
from maildepot._scan.mailbox import MailboxKind


def test_detect_kind_reads_signatures() -> None:
    assert detect_kind(b"!BDN\x00\x00\x00\x00SM" + b"\x00" * 100) is MailboxKind.PST
    assert detect_kind(b"!BDN\x00\x00\x00\x00SO" + b"\x00" * 100) is MailboxKind.OST
    assert (
        detect_kind(b"From - Mon\nSubject: hi\n\nbody\n", "Inbox") is MailboxKind.MBOX
    )
    assert detect_kind(b"From - Mon\nSubject: hi\n", "a.txt") is MailboxKind.MBOX
    assert detect_kind(b"// <!-- <mdb:mork:z", "Inbox.msf") is None
    assert detect_kind(b"From here we go\nnot a header\n", "notes") is None
    assert detect_kind(b"%PDF-1.7", "report.pdf") is None


def test_find_sources_reads_a_thunderbird_profile(tmp_path: Path) -> None:
    profile = tmp_path / "Thunderbird" / "Profiles" / "x.default"
    local = profile / "Mail" / "Local Folders"
    write_mbox(local / "Inbox", [make_email("a@acme")])
    write_mbox(local / "Inbox.sbd" / "Projects", [make_email("b@acme")])
    (local / "Inbox.msf").write_text("// index", encoding="utf-8")
    write_mbox(profile / "ImapMail" / "imap.gmail.com" / "INBOX", [make_email("c")])

    sources = find_sources([tmp_path])

    found = {(source.account, source.folder_path) for source in sources}
    assert found == {
        ("Local Folders", ("Inbox",)),
        ("Local Folders", ("Inbox", "Projects")),
        ("imap.gmail.com", ("INBOX",)),
    }
    for source in sources:
        assert source.kind is MailboxKind.MBOX
        assert source.member is None


def test_find_sources_looks_inside_archives(tmp_path: Path) -> None:
    archive = tmp_path / "backup-2020.zip"
    with zipfile.ZipFile(archive, "w") as zip_file:
        zip_file.writestr("old/Sent.mbox", b"From - x\n" + make_email("d@acme"))
        zip_file.writestr("old/readme.txt", "notes")

    sources = find_sources([tmp_path])

    assert len(sources) == 1
    source = sources[0]
    assert source.member == "old/Sent.mbox"
    assert source.account == "old"
    assert source.folder_path == ("Sent",)
    assert source.location.endswith("backup-2020.zip!/old/Sent.mbox")
    assert find_sources([tmp_path], include_archives=False) == []


def test_account_map_overrides_guessed_accounts(tmp_path: Path) -> None:
    write_mbox(tmp_path / "laptop" / "Inbox.mbox", [make_email("e")])
    mapping = tmp_path / "accounts.json"
    mapping.write_text(json.dumps({"*/LAPTOP/*": "ali@acme.com"}), encoding="utf-8")

    sources = find_sources(
        [tmp_path / "laptop"], account_map=AccountMap.from_file(mapping)
    )

    assert sources[0].account == "ali@acme.com"


def test_find_sources_reads_sbd_subfolders_outside_profiles(tmp_path: Path) -> None:
    write_mbox(tmp_path / "Kişisel" / "Gönderilmiş Öğeler", [make_email("1")])
    write_mbox(
        tmp_path / "Kişisel" / "Gönderilmiş Öğeler.sbd" / "Iğd\u0131r",
        [make_email("2")],
    )

    found = set()
    for source in find_sources([tmp_path]):
        found.add((source.account, source.folder_path))

    assert found == {
        ("Kişisel", ("Gönderilmiş Öğeler",)),
        ("Kişisel", ("Gönderilmiş Öğeler", "Iğd\u0131r")),
    }


def test_account_map_rejects_empty_names(tmp_path: Path) -> None:
    mapping = tmp_path / "accounts.json"
    mapping.write_text(json.dumps({"*": " "}), encoding="utf-8")
    with pytest.raises(ValueError):
        AccountMap.from_file(mapping)


def test_account_map_reports_a_missing_or_broken_file(tmp_path: Path) -> None:
    mapping = tmp_path / "accounts.json"
    with pytest.raises(ConfigError, match="account map not found"):
        AccountMap.from_file(mapping)
    mapping.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid JSON"):
        AccountMap.from_file(mapping)


def test_mark_copies_flags_identical_files(tmp_path: Path) -> None:
    write_mbox(tmp_path / "a" / "Inbox", [make_email("f")])
    write_mbox(tmp_path / "b" / "Inbox", [make_email("f")])
    write_mbox(tmp_path / "c" / "Inbox", [make_email("g")])

    sources = mark_copies(find_sources([tmp_path]))

    copies = [source.copy_of for source in sources]
    assert copies == [None, sources[0].location, None]


def test_mark_copies_reads_files_in_full_only_when_their_ends_match(
    tmp_path: Path,
) -> None:
    body = "x" * 300_000
    for name, text in [
        ("a", body + "A"),
        ("b", body + "B"),  # same size, other end
        ("c", body + "A"),  # same as a
        ("d", body[:150_000] + "y" + body[150_001:] + "A"),  # other middle only
    ]:
        write_mbox(tmp_path / name / "Inbox", [make_email("1", body=text)])
    sources = find_sources([tmp_path])
    meter = ProgressMeter("test", unit="MB", enabled=False)

    marked = mark_copies(sources, progress=meter)

    copies = {}
    for source in marked:
        copies[Path(source.path).parent.name] = source.copy_of
    assert copies == {
        "a": None,
        "b": None,
        "c": (tmp_path / "a" / "Inbox").as_posix(),
        "d": None,
    }


def test_find_sources_groups_eml_files_by_directory(tmp_path: Path) -> None:
    inbox = tmp_path / "ali" / "Inbox"
    inbox.mkdir(parents=True)
    (inbox / "first.eml").write_bytes(make_email("e1"))
    (inbox / "second.EML").write_bytes(make_email("e2"))

    sources = find_sources([tmp_path])

    assert len(sources) == 1
    source = sources[0]
    assert source.kind is MailboxKind.EML
    assert source.is_directory
    assert (source.account, source.folder_path) == ("ali", ("Inbox",))
    assert source.size == len(make_email("e1")) + len(make_email("e2"))


def test_find_sources_reads_maildir_folders(tmp_path: Path) -> None:
    root = tmp_path / "ali" / "Maildir"
    write_maildir(root, {"cur/1700000000.M1P1.host:2,S": make_email("m1")})
    write_maildir(root / ".Sent", {"new/1700000001.M2P1.host": make_email("m2")})
    write_maildir(
        root / ".Archive.2019", {"cur/1700000002.M3P1.host:2,": make_email("m3")}
    )

    sources = find_sources([tmp_path])

    found = {(source.kind, source.account, source.folder_path) for source in sources}
    assert found == {
        (MailboxKind.MAILDIR, "ali", ("Inbox",)),
        (MailboxKind.MAILDIR, "ali", ("Sent",)),
        (MailboxKind.MAILDIR, "ali", ("Archive", "2019")),
    }


def test_find_sources_reads_eml_and_maildir_in_archives(tmp_path: Path) -> None:
    with zipfile.ZipFile(tmp_path / "server.zip", "w") as zip_file:
        zip_file.writestr("bob/Maildir/cur/1700000000.M1.host:2,S", make_email("z1"))
        zip_file.writestr("bob/Maildir/.Sent/cur/1700000001.M1.host", make_email("z2"))
        zip_file.writestr("export/Inbox/a.eml", make_email("z3"))

    sources = find_sources([tmp_path])

    found = {(source.member, source.account, source.folder_path) for source in sources}
    assert found == {
        ("bob/Maildir/", "bob", ("Inbox",)),
        ("bob/Maildir/.Sent/", "bob", ("Sent",)),
        ("export/Inbox/", "export", ("Inbox",)),
    }
    report = merge_mailboxes(sources, tmp_path / "out")
    assert report.written == 3
    assert report.errors == 0


def test_find_sources_skips_zip_members_it_cannot_unpack(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    archive = tmp_path / "backup.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as handle:
        handle.writestr("old/Outlook.mbox", b"From - x\n" + make_email("a"))
        handle.writestr("new/Inbox.mbox", b"From - x\n" + make_email("b"))
    # Mark the first member as PPMd, which Python's zipfile cannot unpack.
    data = bytearray(archive.read_bytes())
    for signature, offset, name_at in ((b"PK\x03\x04", 8, 30), (b"PK\x01\x02", 10, 46)):
        found = data.find(signature)
        while found != -1:
            if data[found + name_at :].startswith(b"old/"):
                data[found + offset : found + offset + 2] = (98).to_bytes(2, "little")
            found = data.find(signature, found + 4)
    archive.write_bytes(bytes(data))

    with caplog.at_level("WARNING"):
        sources = find_sources([tmp_path])

    assert [source.member for source in sources] == [None, "new/Inbox.mbox"]
    assert sources[0].error is not None
    assert "PPMd" in sources[0].error
    assert "PPMd" in caplog.text


def test_mark_copies_goes_on_without_a_file_that_is_gone(tmp_path: Path) -> None:
    for name in ("a", "b", "c"):
        write_mbox(tmp_path / name / "Inbox", [make_email("f")])
    sources = find_sources([tmp_path])
    (tmp_path / "a" / "Inbox").unlink()

    copies = [source.copy_of for source in mark_copies(sources)]

    assert copies == [None, None, sources[1].location]
    assert file_size(str(tmp_path / "a" / "Inbox")) == 0


def test_a_missing_folder_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="not found"):
        find_sources([tmp_path / "missing"])


def test_account_map_must_be_an_object(tmp_path: Path) -> None:
    path = tmp_path / "accounts.json"
    path.write_text('["ali"]', encoding="utf-8")

    with pytest.raises(ConfigError, match="expected a JSON object"):
        AccountMap.from_file(path)


def test_detect_kind_knows_an_ost_file() -> None:
    assert detect_kind(b"!BDN\x00\x00\x00\x00SO", "mail.pst") is MailboxKind.OST


def test_a_first_line_alone_is_no_mbox() -> None:
    assert detect_kind(b"From the start", "notes.txt") is None


def test_an_apple_mail_export_is_named_by_its_directory(tmp_path: Path) -> None:
    write_mbox(tmp_path / "emma" / "Holiday.mbox" / "mbox", [make_email("1")])

    source = find_sources(tmp_path)[0]

    assert (source.account, source.folder_path) == ("emma", ("Holiday",))


@pytest.mark.parametrize(("version", "offset", "width"), [(23, 184, 8), (14, 168, 4)])
def test_an_outlook_file_that_is_cut_off_has_a_warning(
    tmp_path: Path, version: int, offset: int, width: int
) -> None:
    head = bytearray(b"!BDN" + b"\0" * 4 + b"SM" + bytes([version, 0]) + b"\0" * 500)
    head[offset : offset + width] = (1512).to_bytes(width, "little")
    (tmp_path / "half.pst").write_bytes(head)
    (tmp_path / "whole.pst").write_bytes(head + b"\0" * 1000)

    half, whole = find_sources(tmp_path)

    assert half.error is None
    assert half.warning is not None
    assert "1,000 bytes are missing" in half.warning
    assert whole.warning is None


def test_lost_bytes_needs_a_version_it_knows() -> None:
    assert (
        lost_bytes(b"!BDN" + b"\0" * 4 + b"SM" + bytes([5, 0]) + b"\xff" * 500, 9) == 0
    )
    assert lost_bytes(b"!BDN", 4) == 0


def test_a_link_to_something_gone_is_left_out(tmp_path: Path) -> None:
    write_mbox(tmp_path / "Inbox", [make_email("1")])
    try:
        (tmp_path / "Old mail").symlink_to(tmp_path / "gone")
        (tmp_path / "loop").symlink_to(tmp_path / "loop")
    except OSError:
        pytest.skip("this system makes no links")

    assert [source.folder for source in find_sources(tmp_path)] == ["Inbox"]


def test_a_link_to_itself_on_windows_is_a_broken_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = tmp_path / "loop"
    try:
        link.symlink_to(link)
    except OSError:
        pytest.skip("this system makes no links")
    error = OSError(errno.EINVAL, "The name of the file cannot be resolved")
    assert not _is_broken_link(str(link), error)

    # Windows says it with a number of its own.
    monkeypatch.setattr(error, "winerror", 1921, raising=False)

    assert _is_broken_link(str(link), error)
    assert not _is_broken_link(str(tmp_path), error)
