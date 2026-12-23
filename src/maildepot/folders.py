"""The names of well-known mail folders, such as `Sent` for `Gesendete Elemente`."""

from __future__ import annotations

from maildepot._folders import WELL_KNOWN_FOLDER_NAMES
from maildepot._folders import canonical_folder
from maildepot._folders import load_folder_names
from maildepot._folders import register_folder_names

__all__ = [
    "WELL_KNOWN_FOLDER_NAMES",
    "canonical_folder",
    "load_folder_names",
    "register_folder_names",
]
