from __future__ import annotations

import datetime
from pathlib import Path

from helpers import make_email
from helpers import write_mbox
from maildepot._find import MessageFilter
from maildepot._find import find_messages
from maildepot._find import fold_text
from maildepot._sources import find_sources
from maildepot._sources import mark_copies

UTC = datetime.timezone.utc


def _attachment_email(message_id: str, filename: str) -> bytes:
    return (
        "From: Bank <info@bank.com>\n"
        "To: Ali <ali@acme.com>\n"
        "Subject: Ekstre\n"
        "Date: Mon, 03 Jun 2019 09:00:00 +0300\n"
        f"Message-ID: <{message_id}>\n"
        "MIME-Version: 1.0\n"
        'Content-Type: multipart/mixed; boundary="b"\n'
        "\n"
        "--b\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "\n"
        "Hesap özetiniz ektedir.\n"
        "--b\n"
        f'Content-Type: application/pdf; name="{filename}"\n'
        f'Content-Disposition: attachment; filename="{filename}"\n'
        "Content-Transfer-Encoding: base64\n"
        "\n"
        "JVBERi0=\n"
        "--b--\n"
    ).encode()


def _sources(tmp_path: Path) -> list:
    write_mbox(
        tmp_path / "src" / "a" / "Inbox",
        [
            make_email("1", subject="Çağrı notları", body="Toplantı yarın"),
            make_email("2", subject="Invoice 2018", date="Mon, 01 Jan 2018 10:00:00"),
            _attachment_email("3", "ekstre.pdf"),
        ],
    )
    write_mbox(
        tmp_path / "src" / "b" / "Sent",
        [make_email("1", subject="Çağrı notları", body="Toplantı yarın")],
    )
    return mark_copies(find_sources([tmp_path / "src"]))


def _subjects(tmp_path: Path, message_filter: MessageFilter, **options: object) -> list:
    found = find_messages(_sources(tmp_path), message_filter, **options)  # type: ignore[arg-type]
    return sorted(message.subject for message in found)


def test_find_ignores_case_and_accents(tmp_path: Path) -> None:
    assert _subjects(tmp_path, MessageFilter(subjects=("cagri",))) == ["Çağrı notları"]
    assert _subjects(tmp_path, MessageFilter(bodies=("TOPLANTI",))) == ["Çağrı notları"]


def test_find_lists_a_message_once_unless_all(tmp_path: Path) -> None:
    message_filter = MessageFilter(subjects=("notları",))
    assert len(_subjects(tmp_path, message_filter)) == 1
    assert len(_subjects(tmp_path, message_filter, unique=False)) == 2


def test_find_combines_fields_and_dates(tmp_path: Path) -> None:
    after = datetime.datetime(2019, 1, 1, tzinfo=UTC)
    message_filter = MessageFilter(senders=("bank",), after=after)
    assert _subjects(tmp_path, message_filter) == ["Ekstre"]
    before = datetime.datetime(2019, 1, 1, tzinfo=UTC)
    assert _subjects(tmp_path, MessageFilter(before=before)) == ["Invoice 2018"]


def test_find_matches_attachments(tmp_path: Path) -> None:
    by_name = MessageFilter(attachment_names=("*.PDF",))
    assert _subjects(tmp_path, by_name) == ["Ekstre"]
    without = MessageFilter(has_attachments=False, folders=("inbox",))
    assert _subjects(tmp_path, without) == ["Invoice 2018", "Çağrı notları"]


def test_find_with_regex_and_text(tmp_path: Path) -> None:
    pattern = MessageFilter(subjects=(r"^invoice \d{4}$",), regex=True)
    assert _subjects(tmp_path, pattern) == ["Invoice 2018"]
    anywhere = MessageFilter(texts=("ekstre.pdf",))
    assert _subjects(tmp_path, anywhere) == ["Ekstre"]


def test_find_reports_folder_and_account(tmp_path: Path) -> None:
    found = list(
        find_messages(
            _sources(tmp_path), MessageFilter(folders=("Sent",)), unique=False
        )
    )

    assert [message.folder for message in found] == [("Sent",)]
    assert found[0].data.startswith(b"From: Ali Veli")


def test_fold_text_handles_turkish_letters() -> None:
    assert fold_text("İSTANBUL ılık") == fold_text("istanbul ilik")
