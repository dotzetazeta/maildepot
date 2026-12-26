from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot._cli.config import SEVERAL_MEANINGS
from maildepot._cli.config import find_config
from maildepot._cli.config import load_config
from maildepot._cli.entry import COMMANDS
from maildepot._cli.entry import _option_actions
from maildepot._cli.entry import build_parser
from maildepot._cli.entry import main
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


def _option_helps(command: str) -> dict[str, str]:
    """Return the help of each option of a command, by its key in the file."""
    for action in build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            options = _option_actions(action.choices[command])
            return {key: str(option.help) for key, option in options.items()}
    raise AssertionError("no commands")


def _values(command: str, toml: str) -> dict[str, object]:
    """Return what a configuration sets for a command."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "maildepot.toml"
        path.write_text(toml, encoding="utf-8")
        args = build_parser(load_config(path)).parse_args([command])
    values: dict[str, object] = args.config_values
    return values


def test_every_key_of_a_command_wins_over_common() -> None:
    """Also `false` over `true`, and one output form over the other."""
    common = '[common]\nsources = ["a"]\nkind = ["pst"]\ndry-run = true\njson = true\n'

    find = _values("find", common + "[find]\ncsv = true\ndry-run = false\n")
    scan = _values("scan", common + '[scan]\nsources = ["b"]\njson = false\n')
    merge = _values("merge", common + '[merge]\nkind = ["ost", "mbox"]\n')

    assert find["csv"] is True
    assert not find.get("json")
    assert find["dry_run"] is False
    assert scan["sources"] == ["b"]
    assert scan["json"] is False
    assert scan["dry_run"] is True
    assert merge["kind"] == ["ost", "mbox"]


def test_false_leaves_the_opposite_flag_alone() -> None:
    common = "[common]\nhas-attachments = true\n"

    assert _values("find", common)["has_attachments"] is True
    kept = _values("find", common + "[find]\nno-attachments = false\n")
    assert kept["has_attachments"] is True
    any_email = _values("find", common + "[find]\nhas-attachments = false\n")
    assert any_email["has_attachments"] is None


def test_csv_and_json_in_one_table_is_an_error() -> None:
    with pytest.raises(ConfigError, match="has both csv and json"):
        _values("find", "[find]\ncsv = true\njson = true\n")


@pytest.mark.parametrize("command", ["find", "summary", "missing"])
def test_a_typed_form_wins_over_the_file(
    command: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    write_mbox(tmp_path / "old" / "Inbox", [make_email("1")])
    (tmp_path / "home").mkdir()
    write_mbox(tmp_path / "home" / "Inbox", [make_email("2")])
    for form, typed, start in (("json", "--csv", ","), ("csv", "--json", "[")):
        text = f'[common]\n{form} = true\nsources = ["old"]\n[missing]\nfrom = "home"\n'
        (tmp_path / "maildepot.toml").write_text(text, encoding="utf-8")
        main([command, typed])
        first = capsys.readouterr().out.splitlines()[0]
        assert start in first
        assert ("[" in first) == (typed == "--json")


# Their help differs from command to command, but not what they mean.
SAME_MEANING = {
    "accept_changes",
    "csv_encoding",
    "dry_run",
    "flat",
    "index",
    "json",
    "keep_folder_names",
    "no_gmail_labels",
    "sources",
    "workers",
}


def test_a_key_of_several_commands_has_one_meaning_or_is_refused() -> None:
    """A new option with a name that is taken has to be put into one of the lists."""
    helps: dict[str, set[str]] = {}
    for command in COMMANDS:
        for key, text in _option_helps(command).items():
            helps.setdefault(key, set()).add(text)
    different = {key for key, texts in helps.items() if len(texts) > 1}

    assert different == SAME_MEANING | SEVERAL_MEANINGS


@pytest.mark.parametrize("key", sorted(SEVERAL_MEANINGS))
def test_common_refuses_a_key_with_several_meanings(key: str) -> None:
    name = key.replace("_", "-")

    with pytest.raises(ConfigError, match=f"cannot have '{name}'") as caught:
        _values("scan", f'[common]\n{name} = "1"\n')

    assert "table of a command: [" in str(caught.value)


def test_a_key_of_no_command_is_an_error() -> None:
    with pytest.raises(ConfigError, match="'sorces', which is an option of no command"):
        _values("scan", '[common]\nsorces = ["a"]\n')


def test_an_index_of_a_command_wins_over_the_sources_of_common() -> None:
    common = '[common]\nsources = ["old"]\n'

    indexed = _values("find", common + '[find]\nindex = "mail.sqlite"\n')
    built = _values("index", common + '[index]\nindex = "mail.sqlite"\n')

    assert indexed["index"] == "mail.sqlite"
    assert "sources" not in indexed
    assert built["sources"] == ["old"]
