from __future__ import annotations

import ntpath
from pathlib import Path

import pytest

from maildepot._pst import native_path
from maildepot._pst import open_error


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
    assert native_path("/tmp/a/../b.pst") == "/tmp/b.pst"


class _FakeItem:
    def __init__(self, codepage: int | None) -> None:
        self.codepage = codepage


def test_guess_ansi_codepage_counts_message_codepages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from maildepot import _pst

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
        _pst.PropertyBag,
        "from_record_sets",
        classmethod(lambda cls, record_sets, codepage: Bag(record_sets)),
    )
    folders = [Folder([28599, 1254, 0], []), Folder([65001, 1252], [])]
    turkish = File(Folder([], folders))
    assert _pst.guess_ansi_codepage(turkish) == 1254
    monkeypatch.setattr(_pst, "system_fallback_charset", lambda: "cp1251")
    assert _pst.guess_ansi_codepage(File(Folder([0, 65001], []))) == 1251
    assert _pst.windows_codepage(20866) == 1251
    assert _pst.windows_codepage(65001) is None


def test_is_ansi_file(tmp_path: Path) -> None:
    from maildepot._pst import _is_ansi_file

    ansi = tmp_path / "old.pst"
    ansi.write_bytes(b"!BDN" + b"\0" * 6 + bytes([14, 0]) + b"\0" * 20)
    unicode_file = tmp_path / "new.pst"
    unicode_file.write_bytes(b"!BDN" + b"\0" * 6 + bytes([23, 0]) + b"\0" * 20)
    assert _is_ansi_file(str(ansi))
    assert not _is_ansi_file(str(unicode_file))
