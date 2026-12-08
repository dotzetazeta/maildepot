from __future__ import annotations

from pathlib import Path

import pytest

from maildepot import COLLAPSE_ALL
from maildepot import WELL_KNOWN_FOLDER_NAMES
from maildepot import ConfigError
from maildepot import canonical_folder
from maildepot import collapse_folder
from maildepot import parse_collapse
from maildepot._folders import folder_file_path


def test_canonical_folder_merges_well_known_names() -> None:
    assert canonical_folder(["Sent Items"]) == ("Sent",)
    assert canonical_folder(["Gönderilmiş Öğeler", "2019"]) == ("Sent", "2019")
    assert canonical_folder(["Входящие"]) == ("Inbox",)
    assert canonical_folder(["Удаленные"]) == ("Trash",)
    assert canonical_folder(["[Gmail]", "Sent Mail"]) == ("Sent",)
    assert canonical_folder(["Projects", "Sent Items"]) == ("Projects", "Sent Items")
    assert canonical_folder(["Elementos enviados"], role="Sent") == ("Sent",)
    assert canonical_folder(["Sent Items"], keep_names=True) == ("Sent Items",)


def test_every_well_known_name_is_lowercase() -> None:
    for name in WELL_KNOWN_FOLDER_NAMES:
        assert name == name.lower()


def test_folder_file_path_uses_thunderbird_layout(tmp_path: Path) -> None:
    path = folder_file_path(tmp_path, "ali@acme.com", ("Inbox", "Clients: A/B"))
    assert path == tmp_path / "ali@acme.com" / "Inbox.sbd" / "Clients_ A_B"


def test_parse_collapse_and_collapse_folder() -> None:
    collapse = parse_collapse("Inbox, Sent")

    assert collapse == {"inbox", "sent"}
    assert collapse_folder(("Inbox", "A", "B"), collapse) == ("Inbox",)
    assert collapse_folder(("Projects", "A"), collapse) == ("Projects", "A")
    assert collapse_folder(("Inbox", "A"), parse_collapse("all")) == ("Inbox",)
    assert parse_collapse("ALL") == {COLLAPSE_ALL}
    with pytest.raises(ConfigError):
        parse_collapse(" , ")


def test_gmail_labels_in_encoded_words_and_other_languages() -> None:
    from email.message import Message

    from maildepot._find import message_folder
    from maildepot._source_item import SourceItem

    headers = Message()
    headers["X-Gmail-Labels"] = (
        "=?UTF-8?Q?A=C3=A7=C4=B1ld=C4=B1?=,"
        " =?UTF-8?Q?Ar=C5=9Fivlenenler?=, =?UTF-8?Q?G=C3=B6nderilenler?="
    )
    item = SourceItem(("Takeout",), None, 1)
    assert message_folder(item, headers) == ("Sent",)

    own = Message()
    own["X-Gmail-Labels"] = "=?UTF-8?Q?Gelen_Kutusu?=,=?UTF-8?Q?=C3=87a=C4=9Fr=C4=B1?="
    assert message_folder(item, own) == ("Inbox",)
    labelled = Message()
    labelled["X-Gmail-Labels"] = "=?UTF-8?Q?=C3=87a=C4=9Fr=C4=B1/2019?=,Kategori Sosyal"
    assert message_folder(item, labelled) == ("Çağrı", "2019")
