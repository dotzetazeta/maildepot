from __future__ import annotations

from pathlib import Path

import pytest

from maildepot._cli.config import find_config
from maildepot._cli.config import load_config
from maildepot._exceptions import ConfigError


def test_load_config_turns_dashes_into_underscores(tmp_path: Path) -> None:
    path = tmp_path / "maildepot.toml"
    path.write_text(
        '[common]\nfallback-charset = "cp1254"\n\n'
        '[merge]\nsources = ["D:/Backups"]\nsplit-by-year = true\n',
        encoding="utf-8",
    )

    config = load_config(path)

    assert config == {
        "common": {"fallback_charset": "cp1254"},
        "merge": {"sources": ["D:/Backups"], "split_by_year": True},
    }


def test_load_config_rejects_bad_files(tmp_path: Path) -> None:
    path = tmp_path / "maildepot.toml"
    path.write_text("[merge\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)
    path.write_text('merge = "yes"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="must be a table"):
        load_config(path)


def test_find_config_prefers_the_given_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert find_config(None) is None
    (tmp_path / "maildepot.toml").write_text("", encoding="utf-8")
    assert find_config(None) == tmp_path / "maildepot.toml"
    other = tmp_path / "other.toml"
    other.write_text("", encoding="utf-8")
    assert find_config(other) == other
    with pytest.raises(ConfigError, match="not found"):
        find_config(tmp_path / "missing.toml")
