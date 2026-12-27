from __future__ import annotations

import csv
import shutil
import sys
from pathlib import Path

import pytest

from conftest import FakeKeyring
from fake_mail_server import MailServer
from helpers import make_email
from helpers import write_mbox
from maildepot import ConfigError
from maildepot import DestinationError
from maildepot import MailData
from maildepot import MailHome
from maildepot._cli import main
from maildepot._free_space import plan
from maildepot._free_space import trash

USER = "emma@example.com"


def _email(number: int, *, date: str = "05 Mar 2019", body: str = "") -> bytes:
    return make_email(
        f"{number}@example.com",
        subject=f"Email {number}",
        date=f"{date} 10:00:00 +0000",
        body=body or f"The text of email {number}.",
    )


@pytest.fixture
def home(tmp_path: Path, mail_server: MailServer) -> MailHome:
    """Return a mail home with the five emails that are online."""
    write_mbox(tmp_path / "old" / "Inbox", [_email(1)])
    MailData(tmp_path / "old", accounts={"*": USER}).merge(tmp_path / "home")
    home = MailHome(tmp_path / "home")
    for number in range(1, 5):
        mail_server.inbox.add(_email(number), flags=("\\Seen",))
    mail_server.folders["Sent"].add(_email(5, date="05 Mar 2024"))
    home.add_login(
        USER, "app password", host="127.0.0.1", port=mail_server.port, security="none"
    )
    home.update()
    return home


@pytest.fixture
def typed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answer the question of the command with these texts; keep the questions."""
    answers: list[str] = []

    def answer(question: str) -> str:
        print(question)
        return answers.pop(0)

    monkeypatch.setattr("builtins.input", answer)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    return answers


def _online(server: MailServer) -> list[str]:
    """Return the subjects that are online outside the trash."""
    found: list[str] = []
    for name, folder in server.folders.items():
        if "Trash" in name:
            continue
        for email in folder.emails.values():
            found.append(email.data.decode().split("Subject: ")[1].split("\r\n")[0])
    return sorted(found)


def _reasons(report_kept: list[plan.KeptEmail]) -> dict[str, str]:
    return {item.email.subject: item.reason for item in report_kept}


def test_a_report_changes_nothing(home: MailHome, mail_server: MailServer) -> None:
    mail_server.commands.clear()

    report = home.free_space()

    assert len(report.emails) == 5
    assert report.size == sum(email.size for email in report.emails) > 0
    assert report.kept == []
    assert mail_server.asked("SELECT") == []
    assert len(_online(mail_server)) == 5


def test_the_filters_of_find(home: MailHome, mail_server: MailServer) -> None:
    mail_server.inbox.emails[2].flags.clear()

    assert len(home.free_space(before="2020").emails) == 4
    assert len(home.free_space(after="2020").emails) == 1
    assert len(home.free_space(folder="Sent").emails) == 1
    assert len(home.free_space("email 3").emails) == 1
    assert len(home.free_space(unread=True, folder="Inbox").emails) == 1
    assert len(home.free_space(account="tom@*").emails) == 0
    assert len(home.free_space(min_size="1 MB").emails) == 0


def test_moving_to_the_trash(home: MailHome, mail_server: MailServer) -> None:
    report = home.free_space(before="2020")

    assert home.move_to_trash(report) == 4

    assert _online(mail_server) == ["Email 5"]
    assert len(mail_server.folders["Trash"].emails) == 4
    with (home.path / "_maildepot" / trash.LOG_NAME).open(encoding="utf-8-sig") as log:
        rows = list(csv.DictReader(log))
    assert [row["subject"] for row in rows] == [f"Email {n}" for n in range(1, 5)]
    assert len(home.free_space().emails) == 1
    assert home.update().added == 0
    assert len(list(home.find())) == 5


def test_a_server_without_move(home: MailHome, mail_server: MailServer) -> None:
    mail_server.capabilities = "IMAP4rev1 UIDPLUS"
    # What another program marked as deleted must not go with it.
    mail_server.inbox.emails[4].flags.add("\\Deleted")

    assert home.move_to_trash(home.free_space(subject="Email 1")) == 1
    assert _online(mail_server) == ["Email 2", "Email 3", "Email 4", "Email 5"]


def test_a_server_that_can_do_neither(home: MailHome, mail_server: MailServer) -> None:
    mail_server.capabilities = "IMAP4rev1"
    report = home.free_space()

    assert home.move_to_trash(report) == 0
    assert "cannot move" in report.failures[USER]
    assert len(_online(mail_server)) == 5


def test_starred_emails_and_drafts_stay(
    home: MailHome, mail_server: MailServer
) -> None:
    mail_server.inbox.emails[1].flags.add("\\Flagged")
    mail_server.inbox.emails[2].flags.add("\\Draft")

    report = home.free_space()
    assert len(report.emails) == 3
    assert _reasons(report.kept) == {"Email 1": plan.STARRED, "Email 2": plan.DRAFT}

    report = home.free_space(include_starred=True)
    assert home.move_to_trash(report) == 4
    assert _online(mail_server) == ["Email 2"]


def test_new_emails_have_to_be_downloaded_first(
    home: MailHome, mail_server: MailServer
) -> None:
    mail_server.inbox.add(_email(6))

    report = home.free_space()
    assert (len(report.emails), report.not_downloaded) == (5, 1)

    mail_server.inbox.validity = 9
    assert home.free_space().not_downloaded == 5


def test_an_email_gone_from_the_mail_home_stays_online(
    home: MailHome, mail_server: MailServer
) -> None:
    """A mail program deleted it here, and compacted the file."""
    file = home.path / USER / "Inbox"
    file.write_bytes(file.read_bytes().replace(b"Email 3", b"Email ?"))
    text = file.read_bytes()
    start = text.index(b"From ", text.index(b"Email 2"))
    file.write_bytes(text[:start])

    report = home.free_space()

    assert [email.subject for email in report.emails] == ["Email 5"]
    assert "changed since the last merge" in report.failures[file.as_posix()]


@pytest.mark.parametrize("damage", ["cut", "zeros", "gone"])
def test_a_damaged_mail_home_deletes_nothing_from_that_file(
    home: MailHome, mail_server: MailServer, damage: str
) -> None:
    file = home.path / USER / "Inbox"
    size = file.stat().st_size
    if damage == "cut":
        file.write_bytes(file.read_bytes()[: size // 2])
    elif damage == "zeros":
        file.write_bytes(file.read_bytes()[: size // 2] + bytes(size - size // 2))
    else:
        file.rename(home.path.parent / "Inbox")

    report = home.free_space()

    assert [email.subject for email in report.emails] == ["Email 5"]
    assert len(report.kept) == 4


def test_an_email_marked_as_deleted_in_thunderbird_stays_online(
    home: MailHome, mail_server: MailServer
) -> None:
    file = home.path / USER / "Inbox"
    data = file.read_bytes()
    start = data.index(b"X-Mozilla-Status: 000", data.index(b"Email 1"))
    changed = data[:start] + b"X-Mozilla-Status: 0009" + data[start + 22 :]
    file.write_bytes(changed)
    assert file.stat().st_size == len(data)

    report = home.free_space()

    assert len(report.emails) == 4


def test_a_mail_file_that_changes_before_the_deletion(
    home: MailHome, mail_server: MailServer
) -> None:
    report = home.free_space()
    with (home.path / USER / "Inbox").open("ab") as handle:
        handle.write(b"\n")

    assert home.move_to_trash(report) == 1
    assert set(_reasons(report.kept).values()) == {trash.CHANGED_HERE}
    assert len(_online(mail_server)) == 4


def test_emails_that_change_online_stay(
    home: MailHome, mail_server: MailServer
) -> None:
    report = home.free_space(before="2020")
    mail_server.inbox.emails[1].flags.add("\\Flagged")
    mail_server.inbox.emails[2].data += b"more"
    changed = mail_server.inbox.emails[3]
    changed.data = changed.data.replace(b"<3@example.com>", b"<9@example.com>")

    assert home.move_to_trash(report) == 1
    assert _online(mail_server) == ["Email 1", "Email 2", "Email 3", "Email 5"]


def test_a_folder_made_anew_before_the_deletion(
    home: MailHome, mail_server: MailServer
) -> None:
    report = home.free_space(before="2020")
    mail_server.inbox.validity = 5

    assert home.move_to_trash(report) == 0
    assert "was made anew" in report.failures[USER]


@pytest.mark.parametrize("is_done", [True, False])
def test_a_connection_lost_in_the_middle_of_a_deletion(
    home: MailHome,
    mail_server: MailServer,
    monkeypatch: pytest.MonkeyPatch,
    is_done: bool,
) -> None:
    monkeypatch.setattr(trash, "_AT_ONCE", 2)
    report = home.free_space(before="2020")
    drops = mail_server.drop_after if is_done else mail_server.drop_at
    drops.append("UID MOVE 3:4")

    moved = home.move_to_trash(report)

    assert moved == (4 if is_done else 2)
    assert len(report.moved) == moved
    assert "did not confirm" in report.failures[USER]
    assert len(_online(mail_server)) == 5 - moved
    again = home.free_space(before="2020")
    assert home.move_to_trash(again) == 4 - moved
    log = (home.path / "_maildepot" / trash.LOG_NAME).read_text(encoding="utf-8-sig")
    assert len(log.splitlines()) == 5


def test_a_deletion_that_was_killed_is_settled_by_the_next_run(
    home: MailHome, mail_server: MailServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = home.free_space(before="2020")

    def stop(*_arguments: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(trash._Mover, "_write_log", stop)
        with pytest.raises(KeyboardInterrupt):
            home.move_to_trash(report)

    assert _online(mail_server) == ["Email 5"]
    assert len(home.free_space().emails) == 1


def test_a_second_copy_must_hold_the_emails_too(
    home: MailHome, mail_server: MailServer, tmp_path: Path
) -> None:
    shutil.copytree(home.path, tmp_path / "copy")
    mail_server.inbox.add(_email(6))
    home.update()

    report = home.free_space(second_copy=tmp_path / "copy")

    assert len(report.emails) == 5
    assert _reasons(report.kept) == {"Email 6": plan.NOT_IN_SECOND}
    with (tmp_path / "copy" / USER / "Inbox").open("ab") as handle:
        handle.write(b"\n")
    assert home.move_to_trash(report) == 1

    with pytest.raises(ConfigError, match="the mail home itself"):
        home.free_space(second_copy=home.path)
    with pytest.raises(DestinationError):
        home.free_space(second_copy=tmp_path / "old")


def test_a_mail_home_without_online_accounts(tmp_path: Path) -> None:
    write_mbox(tmp_path / "old" / "Inbox", [_email(1)])
    MailData(tmp_path / "old").merge(tmp_path / "home")

    with pytest.raises(ConfigError, match="--add-login"):
        MailHome(tmp_path / "home").free_space()


def test_an_account_that_cannot_be_reached(
    home: MailHome, keyring_store: FakeKeyring
) -> None:
    keyring_store.saved.clear()

    report = home.free_space()

    assert report.emails == []
    assert USER in report.failures


def test_the_command_reports(
    home: MailHome, mail_server: MailServer, capsys: pytest.CaptureFixture[str]
) -> None:
    mail_server.inbox.emails[1].flags.add("\\Flagged")
    mail_server.inbox.add(_email(6))

    assert main(["free-space", str(home.path)]) == 0

    output = capsys.readouterr().out
    assert f"{USER}: 4 emails" in output
    assert "1 stay online: it is starred" in output
    assert "1 emails are not downloaded yet" in output
    kept = home.path / "_maildepot" / "kept-online.csv"
    assert "Email 1" in kept.read_text(encoding="utf-8-sig")


def test_the_command_deletes_after_the_number_was_typed(
    home: MailHome,
    mail_server: MailServer,
    typed: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    command = ["free-space", str(home.path), "--before", "2020", "--delete"]
    typed.extend(["", "yes", "5", "4"])

    for _attempt in range(3):
        assert main(command) == 1
    assert len(_online(mail_server)) == 5
    output = capsys.readouterr().out
    assert "Type 4 to move them" in output
    assert "the mail home is the only copy" in output

    assert main(command) == 0
    assert _online(mail_server) == ["Email 5"]
    lists = sorted((home.path / "_maildepot").glob("free-space-*.csv"))
    assert len(lists) == 4


def test_gmail_is_told_about_labels(
    home: MailHome,
    mail_server: MailServer,
    typed: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from maildepot._cli import free_space

    monkeypatch.setattr(free_space, "GOOGLE_HOST", "127.0.0.1")
    typed.append("")

    main(["free-space", str(home.path), "--before", "2020", "--delete"])

    assert "gone from all its labels" in capsys.readouterr().out


@pytest.mark.parametrize("dialect", ["comma", "semicolon", "windows"])
def test_an_edited_list(
    home: MailHome,
    mail_server: MailServer,
    typed: list[str],
    tmp_path: Path,
    dialect: str,
) -> None:
    path = tmp_path / "list.csv"
    assert main(["free-space", str(home.path), "--write-list", str(path)]) == 0
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert {row["action"] for row in rows} == {"delete"}
    rows[0]["action"] = "Keep "
    del rows[1]
    delimiter = "," if dialect == "comma" else ";"
    encoding = "cp1254" if dialect == "windows" else "utf-8-sig"
    rows[1]["subject"] = "Gönderilmiş"
    with path.open("w", encoding=encoding, newline="") as handle:
        writer = csv.DictWriter(handle, list(rows[0]), delimiter=delimiter)
        writer.writeheader()
        writer.writerows(rows)
    typed.append("3")

    assert main(["free-space", str(home.path), "--delete-list", str(path)]) == 0

    assert _online(mail_server) == ["Email 1", "Email 2"]


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("delete,", "remove,", "delete or keep"),
        ("id-1-", "id-2-", "not an ID"),
        ("id-1-2-", "id-1-3-", "not an ID"),
        ("id-1-", "", "not an ID"),
        ("action", "what", "has no columns"),
    ],
)
def test_a_list_that_does_not_fit_deletes_nothing(
    home: MailHome,
    mail_server: MailServer,
    typed: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    old: str,
    new: str,
    reason: str,
) -> None:
    path = tmp_path / "list.csv"
    main(["free-space", str(home.path), "--write-list", str(path)])
    text = path.read_text(encoding="utf-8-sig")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")

    assert main(["free-space", str(home.path), "--delete-list", str(path)]) == 2
    assert reason in capsys.readouterr().err
    assert len(_online(mail_server)) == 5


def test_a_row_that_is_there_twice(
    home: MailHome, typed: list[str], tmp_path: Path
) -> None:
    path = tmp_path / "list.csv"
    main(["free-space", str(home.path), "--write-list", str(path)])
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join([*lines, lines[-1]]), encoding="utf-8")

    assert main(["free-space", str(home.path), "--delete-list", str(path)]) == 2


def test_a_list_is_never_overwritten(home: MailHome, tmp_path: Path) -> None:
    path = tmp_path / "list.csv"
    path.write_text("mine")

    assert main(["free-space", str(home.path), "--write-list", str(path)]) == 2
    assert path.read_text() == "mine"


@pytest.mark.parametrize(
    "options",
    [
        ["--delete"],
        ["--delete", "--regex"],
        ["--delete-list", "x.csv", "--before", "2020"],
        ["--delete-list", "x.csv", "--read"],
        ["--delete-list", "x.csv", "--delete"],
        ["--delete-list", "nowhere.csv"],
    ],
)
def test_options_that_do_not_go_together(
    home: MailHome, typed: list[str], options: list[str]
) -> None:
    assert main(["free-space", str(home.path), *options]) == 2


def test_a_scheduled_run_cannot_delete(
    home: MailHome,
    mail_server: MailServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    command = ["free-space", str(home.path), "--before", "2020", "--delete"]

    assert main(command) == 2
    assert "scheduled run cannot delete" in capsys.readouterr().err
    assert len(_online(mail_server)) == 5


def test_the_configuration_file_cannot_delete(
    home: MailHome, typed: list[str], tmp_path: Path
) -> None:
    config = tmp_path / "maildepot.toml"
    config.write_text("[free-space]\ndelete = true\nbefore = 2020\n")

    status = main(["free-space", str(home.path), "--config", str(config)])

    assert status == 2


def test_texts_that_a_spreadsheet_would_run() -> None:
    from maildepot._free_space.lists import csv_text

    assert csv_text("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert csv_text("Hello") == "Hello"


def test_the_list_names_attachments_and_emails_without_a_message_id(
    home: MailHome, mail_server: MailServer, tmp_path: Path
) -> None:
    lines = [
        "From: Grace <grace@example.org>",
        "Subject: Photos",
        "Date: Tue, 05 Mar 2019 10:00:00 +0000",
        "MIME-Version: 1.0",
        'Content-Type: multipart/mixed; boundary="b"',
        "",
        "--b",
        "Content-Type: text/plain",
        "",
        "Here they are.",
        "--b",
        "Content-Type: image/jpeg",
        'Content-Disposition: attachment; filename="beach.jpg"',
        "",
        "JPEG",
        "--b--",
        "",
    ]
    mail_server.inbox.add("\n".join(lines).encode())
    home.update()
    path = tmp_path / "list.csv"

    status = main(
        [
            "free-space",
            str(home.path),
            "--from",
            "grace",
            "--write-list",
            str(path),
        ]
    )

    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert status == 0
    assert [row["attachments"] for row in rows] == ["beach.jpg"]


def test_a_shorter_copy_in_the_mail_home_is_not_enough(
    home: MailHome, mail_server: MailServer
) -> None:
    """An old file had only the start of the email, with the same Message-ID."""
    from maildepot._update.online_state import OnlineState

    with OnlineState(home.path) as state:
        state.connection.execute("UPDATE emails SET text_length = 9000 WHERE uid = 2")
        state.commit()

    report = home.free_space(before="2020")

    assert _reasons(report.kept) == {"Email 2": plan.LESS_TEXT}


def _keep_first_row(path: Path) -> None:
    text = path.read_bytes().decode("utf-8-sig")
    path.write_bytes(text.replace("\ndelete,", "\nkeep,", 1).encode())


def test_a_list_in_python(
    home: MailHome, mail_server: MailServer, tmp_path: Path
) -> None:
    path = tmp_path / "lists" / "old.csv"
    home.write_list(home.free_space(before="2020"), path)
    _keep_first_row(path)

    report = home.free_space(delete_list=path)

    assert len(_online(mail_server)) == 5
    subjects = sorted(email.subject for email in report.emails)
    assert subjects == ["Email 2", "Email 3", "Email 4"]
    assert home.move_to_trash(report) == 3
    assert _online(mail_server) == ["Email 1", "Email 5"]
    assert home.free_space(delete_list=path).emails == []


def test_a_list_goes_from_python_to_the_command_and_back(
    home: MailHome, mail_server: MailServer, typed: list[str], tmp_path: Path
) -> None:
    path = tmp_path / "python.csv"
    home.write_list(home.free_space(before="2020"), path)
    _keep_first_row(path)
    typed.append("3")
    assert main(["free-space", str(home.path), "--delete-list", str(path)]) == 0
    assert _online(mail_server) == ["Email 1", "Email 5"]

    path = tmp_path / "command.csv"
    assert main(["free-space", str(home.path), "--write-list", str(path)]) == 0
    assert len(home.free_space(delete_list=path).emails) == 2


def test_a_listed_email_that_got_a_star_stays(
    home: MailHome, mail_server: MailServer, tmp_path: Path
) -> None:
    path = tmp_path / "old.csv"
    home.write_list(home.free_space(before="2020"), path)
    mail_server.inbox.emails[1].flags.add("\\Flagged")

    report = home.free_space(delete_list=path)

    assert len(report.emails) == 3
    assert _reasons(report.kept) == {"Email 1": plan.STARRED}
    assert len(home.free_space(delete_list=path, include_starred=True).emails) == 4


def test_a_plan_without_emails_makes_a_list_without_rows(
    home: MailHome, tmp_path: Path
) -> None:
    path = tmp_path / "none.csv"
    home.write_list(home.free_space(before="1999"), path)

    assert len(path.read_text(encoding="utf-8-sig").splitlines()) == 1
    assert home.free_space(delete_list=path).emails == []


def test_lists_that_python_refuses(home: MailHome, tmp_path: Path) -> None:
    report = home.free_space()
    path = tmp_path / "old.csv"
    path.write_text("mine")
    with pytest.raises(ConfigError, match="exists"):
        home.write_list(report, path)
    assert path.read_text() == "mine"
    with pytest.raises(ConfigError, match="has no columns"):
        home.free_space(delete_list=path)
    with pytest.raises(ConfigError, match="leave out the filters"):
        home.free_space(delete_list=path, before="2020")
    with pytest.raises(ConfigError, match="cannot read"):
        home.free_space(delete_list=tmp_path / "missing.csv")
    with pytest.raises(DestinationError):
        MailHome(tmp_path / "nothing").free_space(delete_list=path)
    assert not (tmp_path / "nothing").exists()

    shutil.copytree(home.path, tmp_path / "other")
    with pytest.raises(ConfigError, match="not made by the mail home"):
        MailHome(tmp_path / "other").write_list(report, tmp_path / "new.csv")
    assert not (tmp_path / "new.csv").exists()
