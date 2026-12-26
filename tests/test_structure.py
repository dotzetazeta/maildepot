"""The folders of the package: which may use which, and what each guide names."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import maildepot

PACKAGE = Path(maildepot.__file__).parent
# From the bottom up: a folder uses only folders that stand before it.
LAYERS = (
    "_common",
    "_messages",
    "_scan",
    "_collect",
    "_outlook",
    "_reading",
    "_owners",
    "_search",
    "_merge",
    "_server",
    "_upload",
    "_update",
    "_free_space",
    "_export",
    "_cli",
)
# What the root of the package holds besides the folders.
ROOT_MODULES = {
    "__init__",
    "__main__",
    "_config",
    "_exceptions",
    "_mail_lite",
    "_mail_home",
    "_mail_data",
    "_version",
    "accounts",
    "folders",
    "formats",
}
# The tasks do not know each other; only `_export` takes what `_search` found.
TASKS = {"_search", "_merge", "_upload"}
FOR_EVERYONE = {"_config", "_exceptions", "_version"}
MOST_FILES = 15


def _imported(path: Path) -> set[str]:
    """Return the first part below `maildepot` of everything a file imports."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.ImportFrom) or node.module is None:
            continue
        parts = node.module.split(".")
        if parts[0] != "maildepot":
            continue
        if len(parts) > 1:
            found.add(parts[1])
        else:
            for name in node.names:
                found.add(name.name)
    return found


def test_the_root_holds_only_the_way_in() -> None:
    modules = {path.stem for path in PACKAGE.glob("*.py")}
    folders = {path.parent.name for path in PACKAGE.glob("*/__init__.py")}

    assert modules == ROOT_MODULES, "a new module belongs in one of the folders"
    assert folders == set(LAYERS)


@pytest.mark.parametrize("folder", LAYERS[:-1])
def test_a_folder_uses_only_what_is_below_it(folder: str) -> None:
    allowed = {*LAYERS[: LAYERS.index(folder) + 1], *FOR_EVERYONE}
    if folder in TASKS:
        allowed -= TASKS - {folder}

    for path in sorted((PACKAGE / folder).glob("*.py")):
        too_high = _imported(path) - allowed
        assert not too_high, f"{folder}/{path.name} uses {sorted(too_high)}"


@pytest.mark.parametrize("folder", LAYERS)
def test_the_guide_of_a_folder_names_every_file(folder: str) -> None:
    modules = {path.stem for path in (PACKAGE / folder).glob("*.py")} - {"__init__"}
    guide = ast.get_docstring(
        ast.parse((PACKAGE / folder / "__init__.py").read_text(encoding="utf-8"))
    )

    assert guide is not None
    assert len(modules) <= MOST_FILES
    for module in modules:
        assert f"`{module}`" in guide, f"{folder}/__init__.py leaves out {module}"
