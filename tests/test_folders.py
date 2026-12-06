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
