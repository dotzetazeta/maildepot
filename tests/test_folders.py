from __future__ import annotations

from pathlib import Path

from maildepot import WELL_KNOWN_FOLDER_NAMES
from maildepot import canonical_folder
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
