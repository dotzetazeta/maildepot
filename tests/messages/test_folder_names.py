from __future__ import annotations

from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot._cli import main
from maildepot._exceptions import ConfigError
from maildepot._messages import folder_names as folder_names_module
from maildepot._messages.folder_names import COLLAPSE_ALL
from maildepot._messages.folder_names import WELL_KNOWN_FOLDER_NAMES
from maildepot._messages.folder_names import canonical_folder
from maildepot._messages.folder_names import collapse_folder
from maildepot._messages.folder_names import folder_file_path
from maildepot._messages.folder_names import gmail_label_folder
from maildepot._messages.folder_names import load_folder_names
from maildepot._messages.folder_names import parse_collapse
from maildepot._messages.folder_names import register_folder_names
from maildepot._messages.folder_names import strip_subfolder_suffix
from maildepot._messages.folder_translations import LABEL_CATEGORY
from maildepot._messages.folder_translations import LANGUAGES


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

    from maildepot._messages.headers import message_folder
    from maildepot._reading.item import SourceItem

    headers = Message()
    headers["X-Gmail-Labels"] = (
        "=?UTF-8?Q?A=C3=A7=C4=B1ld=C4=B1?=,"
        " =?UTF-8?Q?Ar=C5=9Fivlenenler?=, =?UTF-8?Q?G=C3=B6nderilenler?="
    )
    item = SourceItem(("Takeout",), None, 1)
    assert message_folder(item.folder, item.role, headers) == ("Sent",)

    own = Message()
    own["X-Gmail-Labels"] = "=?UTF-8?Q?Gelen_Kutusu?=,=?UTF-8?Q?=C3=87a=C4=9Fr=C4=B1?="
    assert message_folder(item.folder, item.role, own) == ("Inbox",)
    labelled = Message()
    labelled["X-Gmail-Labels"] = "=?UTF-8?Q?=C3=87a=C4=9Fr=C4=B1/2019?=,Kategori Sosyal"
    assert message_folder(item.folder, item.role, labelled) == ("Çağrı", "2019")


def test_folder_names_from_a_file_join_the_well_known_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        folder_names_module, "WELL_KNOWN_FOLDER_NAMES", dict(WELL_KNOWN_FOLDER_NAMES)
    )
    names = tmp_path / "names.json"
    names.write_text('{"Envoyés": "Sent", "Boîte": "Inbox"}', encoding="utf-8-sig")

    register_folder_names(load_folder_names(names))

    assert canonical_folder(("ENVOYÉS",)) == ("Sent",)
    with pytest.raises(ConfigError, match="empty folder name"):
        register_folder_names({" ": "Sent"})


@pytest.mark.parametrize(
    ("content", "message"),
    [("[1]", "expected a JSON object"), ('{"Envoyés": 1}', "is not a string")],
)
def test_folder_names_file_must_map_names_to_names(
    tmp_path: Path, content: str, message: str
) -> None:
    names = tmp_path / "names.json"
    names.write_text(content, encoding="utf-8")

    with pytest.raises(ConfigError, match=message):
        load_folder_names(names)


def test_cli_reads_a_folder_names_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        folder_names_module, "WELL_KNOWN_FOLDER_NAMES", dict(WELL_KNOWN_FOLDER_NAMES)
    )
    names = tmp_path / "names.json"
    names.write_text('{"Envoyés": "Sent"}', encoding="utf-8")
    write_mbox(tmp_path / "src" / "box" / "Envoyés", [make_email("1")])
    out = tmp_path / "out"

    args = ["merge", str(tmp_path / "src"), "--to", str(out), "--no-progress"]
    assert main([*args, "--folder-names", str(names)]) == 0

    assert (out / "ali@acme.com" / "Sent").is_file()


def test_gmail_labels_fall_back_to_archives_and_subfolders() -> None:
    assert gmail_label_folder(["Opened", " / "]) == ("Archives",)
    assert gmail_label_folder(["Work/ 2019 /"]) == ("Work", "2019")
    assert strip_subfolder_suffix("Inbox.sbd") == "Inbox"
    assert strip_subfolder_suffix("Inbox") == "Inbox"


@pytest.mark.parametrize("language", sorted(LANGUAGES))
def test_each_language_has_every_folder_and_label(language: str) -> None:
    names = LANGUAGES[language]

    assert names.keys() == LANGUAGES["english"].keys()
    for meaning, spellings in names.items():
        assert spellings, meaning
        for name in spellings:
            assert name == folder_names_module._key(name) or meaning == LABEL_CATEGORY
            if meaning in WELL_KNOWN_FOLDER_NAMES.values():
                assert canonical_folder([name.upper()]) == (meaning,), name
                assert canonical_folder(["[Gmail]", name]) == (meaning,), name


def test_a_name_means_the_same_in_every_language() -> None:
    meanings: dict[str, str] = {}
    for names in LANGUAGES.values():
        for meaning, spellings in names.items():
            for name in spellings:
                assert meanings.setdefault(name, meaning) == meaning, name


@pytest.mark.parametrize(
    ("labels", "folder"),
    [
        ("Recibidos,Importantes,Abiertos", "Inbox"),
        ("Archivés,Envoyé", "Sent"),
        ("Messages envoyés,Ouvert", "Sent"),
        ("Caixa de entrada,Categoria: promoções,Não lidas", "Inbox"),
        ("Arquivada,Categoria: atualizações,Aberto", "Archives"),
        ("Posta in arrivo,Speciali", "Inbox"),
        ("Prullenbak,Belangrijk", "Trash"),
        ("Wersje robocze", "Drafts"),
        ("受信トレイ,重要,未読", "Inbox"),
        ("Входящие,Категория: Соцсети", "Inbox"),
        ("Archiviert,Kategorie: Werbung,Reisen", "Reisen"),
        ("Catégorie\u00a0: Réseaux sociaux,Voyages", "Voyages"),
    ],
)
def test_gmail_labels_of_a_takeout_in_other_languages(labels: str, folder: str) -> None:
    assert gmail_label_folder(labels.split(",")) == (folder,)


def test_names_are_found_however_their_letters_are_written() -> None:
    assert canonical_folder(["İstenmeyen E-posta"]) == ("Junk",)
    assert canonical_folder(["E\u0301le\u0301ments envoye\u0301s"]) == ("Sent",)
    assert canonical_folder(["Boîte d\u2019envoi"]) == ("Outbox",)
    assert canonical_folder(["[Gmail]", "Todos"]) == ("All Mail",)
    assert canonical_folder(["Todos"]) == ("Todos",), "only Gmail has this view"
