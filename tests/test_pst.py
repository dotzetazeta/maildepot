from __future__ import annotations

import ntpath
from pathlib import Path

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
