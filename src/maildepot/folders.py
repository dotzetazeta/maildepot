"""The names of well-known email folders, such as `Sent` for `Gesendete Elemente`."""

from __future__ import annotations

from maildepot._messages.folder_names import WELL_KNOWN_FOLDER_NAMES
from maildepot._messages.folder_names import canonical_folder
from maildepot._messages.folder_names import load_folder_names
from maildepot._messages.folder_names import register_folder_names

__all__ = [
    "WELL_KNOWN_FOLDER_NAMES",
    "canonical_folder",
    "load_folder_names",
    "register_folder_names",
]
