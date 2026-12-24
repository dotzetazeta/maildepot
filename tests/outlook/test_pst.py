from __future__ import annotations

import ntpath
import posixpath
import uuid
from pathlib import Path

import pytest

from helpers import PR_ATTACH_METHOD
from helpers import FakeEntry
from helpers import FakePff
from helpers import FakePffAttachment
from helpers import FakePffFile
from helpers import FakePffFolder
from helpers import _property_context_heap
from helpers import long_value
from helpers import named_map_record
from helpers import outlook_tree
from helpers import pst_mail
from maildepot._outlook.pst import PstFile
from maildepot._outlook.pst import native_path
from maildepot._outlook.pst import open_error


def test_open_error_explains_cut_off_and_damaged_files(tmp_path: Path) -> None:
    error = OSError(
        "pypff_file_open: unable to open file. libpff_index_node_read_footer_data:"
        " unsupported index node type: 0x00. libpff_item_tree_create_node_from"
        "_descriptor_index_node: unable to read index node at offset: 14806703104"
        " (0x3728c5c00). libpff_file_open_wide: unable to open file:"
    )
    short = tmp_path / "short.pst"
    short.write_bytes(b"!BDN" + b"\x00" * 996)

    cut_off = open_error(str(short), error)
    damaged = open_error(str(tmp_path / "missing.pst"), error)

    assert cut_off.startswith("unsupported index node type: 0x00. The file is cut off")
    assert "14,806,703,104" in cut_off
    assert "scanpst.exe" in damaged


def test_native_path_uses_backslashes_on_windows() -> None:
    windows = native_path("D:/temp/Outlook 27.12.2004.pst", ntpath)

    assert windows == "D:\\temp\\Outlook 27.12.2004.pst"
    assert native_path("/tmp/a/../b.pst", posixpath) == "/tmp/b.pst"


class _FakeItem:
    def __init__(self, codepage: int | None) -> None:
        self.codepage = codepage


def test_guess_ansi_codepage_counts_message_codepages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maildepot._outlook import pst as pst_module

    class Folder:
        def __init__(self, codepages: list[int], children: list[Folder]) -> None:
            self.codepages = codepages
            self.children = children
            self.number_of_sub_messages = len(codepages)
            self.number_of_sub_folders = len(children)

        def get_sub_message(self, index: int) -> _FakeItem:
            return _FakeItem(self.codepages[index])

        def get_sub_folder(self, index: int) -> Folder:
            return self.children[index]

    class File:
        def __init__(self, root: Folder) -> None:
            self.root = root

        def get_root_folder(self) -> Folder:
            return self.root

    class Bag:
        def __init__(self, value: int | None) -> None:
            self.value = value

        def message_codepage(self, *, default: int) -> int:
            return self.value or default

    monkeypatch.setattr(
        _FakeItem, "record_sets", property(lambda item: item.codepage), raising=False
    )
    monkeypatch.setattr(
        pst_module.PropertyBag,
        "from_record_sets",
        classmethod(lambda cls, record_sets, codepage: Bag(record_sets)),
    )
    folders = [Folder([28599, 1254, 0], []), Folder([65001, 1252], [])]
    turkish = File(Folder([], folders))
    assert pst_module.guess_ansi_codepage(turkish) == 1254
    monkeypatch.setattr(pst_module, "system_fallback_charset", lambda: "cp1251")
    assert pst_module.guess_ansi_codepage(File(Folder([0, 65001], []))) == 1251
    assert pst_module.windows_codepage(20866) == 1251
    assert pst_module.windows_codepage(65001) is None


def test_is_ansi_file(tmp_path: Path) -> None:
    from maildepot._outlook.pst import _is_ansi_file

    ansi = tmp_path / "old.pst"
    ansi.write_bytes(b"!BDN" + b"\0" * 6 + bytes([14, 0]) + b"\0" * 20)
    unicode_file = tmp_path / "new.pst"
    unicode_file.write_bytes(b"!BDN" + b"\0" * 6 + bytes([23, 0]) + b"\0" * 20)
    assert _is_ansi_file(str(ansi))
    assert not _is_ansi_file(str(unicode_file))


def test_pst_file_reads_folders_roles_and_items(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    root, store = outlook_tree()
    path = fake_pff.add(tmp_path / "ayse.pst", root, store=store)

    with PstFile(path) as pst_file:
        counts = pst_file.folder_counts()
        entries = list(pst_file.iter_entries())

    assert pst_file.display_name == "Ayşe"
    assert counts[0] == (("Posteingang",), 3)
    assert (("Gesendete Elemente", "2019"), 1) in counts
    # The store points at the top folder, so Search Root is left out.
    assert ("Search Root",) not in [folder for folder, _count in counts]
    folders = [entry.folder for entry in entries]
    assert folders[-1] == ("[Gmail]", "Alle Nachrichten")
    roles = {entry.folder: entry.role for entry in entries}
    assert roles[("Gesendete Elemente",)] == "Sent"
    assert roles[("Gesendete Elemente", "2019")] == "Sent"
    damaged = entries[1]
    assert damaged.message is None
    assert damaged.error == "unable to retrieve item"
    first = entries[0].message
    assert first is not None
    assert [attachment.data for attachment in first.attachments] == [
        b"numbers",
        None,
        None,
    ]
    assert first.rtf_body is None
    assert [entry.number for entry in entries] == list(range(1, len(entries) + 1))


def test_pst_file_selects_folders_and_ranges(tmp_path: Path, fake_pff: FakePff) -> None:
    root, store = outlook_tree()
    path = fake_pff.add(tmp_path / "ayse.pst", root, store=store)

    with PstFile(path) as pst_file:
        sent = list(pst_file.iter_entries(only_folders={"Sent"}))
        no_inbox = pst_file.count_entries(skip_folders={"Inbox"})
        first_each = pst_file.count_entries(per_folder=1)
        some = list(pst_file.iter_entries(start=1, stop=3, per_folder=2))
        headers = list(pst_file.iter_entries(headers_only=True, stop=1))

    assert [entry.number for entry in sent] == [4, 5]
    assert no_inbox == pst_file_total(root) - 3
    assert first_each == 5
    # Item 3 is the third of Inbox, which per_folder=2 leaves out.
    assert [entry.number for entry in some] == [2]
    assert headers[0].message is not None
    assert headers[0].message.attachments == []


def pst_file_total(root: FakePffFolder) -> int:
    """Count the items below the top folder, without Search Root."""
    top = root.children[1]
    assert top is not None
    total = 0
    pending = list(top.children)
    while pending:
        folder = pending.pop()
        if folder is None:
            continue
        total += folder.number_of_sub_messages
        pending.extend(folder.children)
    return total


def test_pst_file_finds_the_top_folder_by_name(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    inbox = FakePffFolder("Inbox", [pst_mail(1)])
    public = FakePffFolder("Root - Public", [], [FakePffFolder("Inbox")])
    top = FakePffFolder("Top of Personal Folders", [], [inbox])
    path = fake_pff.add(
        tmp_path / "old.pst", FakePffFolder("", [], [public, None, top])
    )

    with PstFile(path) as pst_file:
        assert pst_file.folder_counts() == [(("Inbox",), 1)]
        assert pst_file.display_name is None
        assert len(pst_file.named_properties) == 0


def test_pst_file_without_a_named_top_reads_from_the_root(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    unnamed = FakePffFolder(None, [pst_mail(1)])
    path = fake_pff.add(tmp_path / "flat.pst", FakePffFolder("Root", [], [unnamed]))

    with PstFile(path) as pst_file:
        assert pst_file.folder_counts() == [(("Folder 1",), 1)]


def test_pst_file_reads_the_named_property_map(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    guid = uuid.UUID("00062008-0000-0000-c000-000000000046")
    record = named_map_record({(guid, 0x8580): 0x8001})
    good = fake_pff.add(tmp_path / "a.pst", FakePffFolder(""), name_map=record)
    bad = fake_pff.add(tmp_path / "b.pst", FakePffFolder(""), name_map_error=True)

    with PstFile(good) as pst_file:
        assert pst_file.named_properties.get(guid, 0x8580) == 0x8001
    with PstFile(bad) as pst_file:
        assert len(pst_file.named_properties) == 0


def test_pst_file_reads_an_ansi_file_in_its_code_page(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    turkish = pst_mail(1)
    turkish.record_sets[0].entries = [
        *turkish.record_sets[0].entries,
        FakeEntry(0x3FFD, 0x0003, b"\xe6\x04\0\0"),
    ]
    root = FakePffFolder("", [], [FakePffFolder("Inbox", [turkish])])
    path = fake_pff.add(tmp_path / "old.pst", root, ansi=True)

    with PstFile(path) as pst_file:
        assert pst_file.codepage == 1254


def test_pst_file_explains_a_file_it_cannot_open(
    tmp_path: Path, fake_pff: FakePff
) -> None:
    path = tmp_path / "cut.pst"
    path.write_bytes(b"!BDN" + b"\0" * 100)

    with pytest.raises(OSError, match="scanpst"):
        PstFile(path)


def test_pst_file_keeps_an_attached_item(tmp_path: Path, fake_pff: FakePff) -> None:
    heap = _property_context_heap([(0x0037, 0x001F, "Inner".encode("utf-16-le"))])
    attached = FakePffAttachment({PR_ATTACH_METHOD: long_value(5)}, heap)
    broken = FakePffAttachment({PR_ATTACH_METHOD: long_value(5)}, b"not a heap")
    empty = FakePffAttachment({PR_ATTACH_METHOD: long_value(1)}, b"")
    mail = pst_mail(1, attachments=[attached, broken, empty])
    mail.rtf_body = b"{\\rtf1}"
    root = FakePffFolder("", [], [FakePffFolder("Inbox", [mail])])
    path = fake_pff.add(tmp_path / "a.pst", root)

    with PstFile(path) as pst_file:
        (entry,) = pst_file.iter_entries()

    assert entry.message is not None
    inner, kept, nothing = entry.message.attachments
    assert inner.embedded is not None
    assert inner.embedded.properties.subject() == "Inner"
    assert kept.embedded is None
    assert kept.data == b"not a heap"
    assert nothing.data == b""
    assert entry.message.rtf_body == b"{\\rtf1}"


def test_pst_file_copes_with_unreadable_details(
    tmp_path: Path, fake_pff: FakePff, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object) -> None:
        raise OSError("not available")

    monkeypatch.setattr(FakePffFile, "set_ascii_codepage", refuse)
    monkeypatch.setattr(FakePffFile, "get_ascii_codepage", refuse)
    inbox = FakePffFolder("Inbox", [None, pst_mail(1)], [None])
    root = FakePffFolder("", [], [inbox, FakePffFolder("Free/Busy")])
    free_busy = root.children[1]
    assert free_busy is not None
    del free_busy.number_of_sub_messages
    path = fake_pff.add(tmp_path / "old.pst", root, ansi=True)

    with PstFile(path) as pst_file:
        assert pst_file.codepage == 1252
        assert pst_file.folder_counts() == [(("Inbox",), 2), (("Free/Busy",), 0)]


def test_file_codepage_reads_the_library_name() -> None:
    from maildepot._outlook.pst import _file_codepage

    class Named:
        def __init__(self, name: object) -> None:
            self.name = name

        def get_ascii_codepage(self) -> object:
            return self.name

    assert _file_codepage(Named(b"windows-1254")) == 1254
    assert _file_codepage(Named("ascii")) == 1252


def test_system_codepage_without_digits(monkeypatch: pytest.MonkeyPatch) -> None:
    from maildepot._outlook import pst as pst_module

    monkeypatch.setattr(pst_module, "system_fallback_charset", lambda: "utf-8")
    assert pst_module._system_codepage() == 1252
    monkeypatch.setattr(pst_module, "system_fallback_charset", lambda: "latin")
    assert pst_module._system_codepage() == 1252
    assert not pst_module._is_ansi_file("/no/such/file.pst")


def test_open_error_keeps_other_reasons(tmp_path: Path) -> None:
    missing = str(tmp_path / "missing.pst")

    plain = open_error(missing, OSError("permission denied"))
    other = open_error(missing, OSError("libpff_file_open: file is locked."))

    assert plain == "permission denied"
    assert other == "file is locked"


def test_items_outside_any_folder_are_wanted_only_without_a_filter() -> None:
    from maildepot._outlook.pst import _is_wanted

    assert _is_wanted((), None, None, None)
    assert not _is_wanted((), None, {"Inbox"}, None)
