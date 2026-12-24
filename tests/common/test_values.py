from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from maildepot._cli import main
from maildepot._cli.entry import build_parser
from maildepot._common.values import parse_date
from maildepot._common.values import parse_size
from maildepot._common.values import to_texts
from maildepot._exceptions import ConfigError
from maildepot._merge.options import MergeOptions
from maildepot._search.filters import MessageFilter

UTC = datetime.timezone.utc


@pytest.mark.parametrize(
    ("value", "size"),
    [(5, 5), ("5", 5), ("2G", 2 * 1024**3), ("1.5 kb", 1536), ("10 MiB", 10 * 1024**2)],
)
def test_parse_size(value: int | str, size: int) -> None:
    assert parse_size(value) == size


@pytest.mark.parametrize("value", [-1, "big", "", True, "5X"])
def test_parse_size_refuses_what_is_no_size(value: int | str) -> None:
    with pytest.raises(ConfigError, match="size"):
        parse_size(value)


def test_parse_date() -> None:
    zone = datetime.timezone(datetime.timedelta(hours=3))
    aware = datetime.datetime(2019, 3, 5, tzinfo=zone)

    assert parse_date("2019-03") == datetime.datetime(2019, 3, 1, tzinfo=UTC)
    assert parse_date(datetime.date(2019, 3, 5)).tzinfo is UTC
    assert parse_date(datetime.datetime(2019, 3, 5)).tzinfo is UTC
    assert parse_date(aware) is aware
    with pytest.raises(ConfigError, match="not a date"):
        parse_date("March")


def test_one_text_is_one_value() -> None:
    assert to_texts("ali", "senders") == ("ali",)
    assert to_texts(["ali", Path("b")], "senders") == ("ali", "b")
    assert to_texts(None, "senders") == ()
    for wrong in (5, [1]):
        with pytest.raises(ConfigError, match="senders must be text"):
            to_texts(wrong, "senders")  # type: ignore[arg-type]


def test_a_filter_takes_plain_values() -> None:
    chosen = MessageFilter(
        senders="ali",  # type: ignore[arg-type]
        min_size="5M",  # type: ignore[arg-type]
        after="2019",  # type: ignore[arg-type]
    )

    assert chosen.senders == ("ali",)
    assert chosen.min_size == 5 * 1024**2
    assert chosen.after == datetime.datetime(2019, 1, 1, tzinfo=UTC)
    with pytest.raises(ConfigError, match="not a regular expression"):
        MessageFilter(subjects=("(",), regex=True)


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"scope": "acount"}, "unknown scope 'acount'; use folder, account, all"),
        ({"include": {"contact"}}, "unknown item kind 'contact'"),
        ({"max_file_size": "big"}, "not a size"),
        ({"csv_encoding": "foo"}, "unknown encoding 'foo'"),
        ({"fallback_charset": "foo"}, "unknown encoding 'foo'"),
        ({"workers": 0}, "workers must be 1 or more"),
    ],
)
def test_merge_options_refuse_wrong_values(
    options: dict[str, object], message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        MergeOptions(**options)  # type: ignore[arg-type]


def test_merge_options_take_plain_values() -> None:
    options = MergeOptions(
        include="contacts",  # type: ignore[arg-type]
        collapse="Inbox",  # type: ignore[arg-type]
        max_file_size="2G",  # type: ignore[arg-type]
    )

    assert options.include == {"contacts"}
    assert options.collapse == {"inbox"}
    assert options.max_file_size == 2 * 1024**3


@pytest.mark.parametrize(
    ("command", "key", "value", "message"),
    [
        ("merge", "scope", "acount", "scope must be one of folder, account, all"),
        ("merge", "dry_run", "false", "dry-run must be true or false"),
        ("merge", "workers", 0, "workers: not a whole number above 0"),
        ("merge", "max_size", "big", "max-size: not a size"),
        ("merge", "to", True, "to must be text"),
        ("find", "subject", [["a"]], "subject must be text"),
    ],
)
def test_the_configuration_file_is_checked_as_the_command_line_is(
    command: str, key: str, value: object, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        build_parser({command: {key: value}})


def test_values_of_the_configuration_file() -> None:
    parser = build_parser(
        {
            "merge": {
                "include": ["contacts", "tasks"],
                "workers": 4,
                "no_dedup": False,
            },
            "find": {"no_attachments": True, "after": datetime.date(2019, 3, 5)},
        }
    )

    merge = parser.parse_args(["merge", "a"])
    find = parser.parse_args(["find", "a"])

    assert (merge.include, merge.workers) == ({"contacts", "tasks"}, 4)
    assert merge.no_dedup is False
    assert find.has_attachments is False
    assert find.after == datetime.datetime(2019, 3, 5, tzinfo=UTC)


def test_a_wrong_encoding_or_expression_is_named_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["find", str(tmp_path), "--csv-encoding", "foo"]) == 2
    assert main(["find", str(tmp_path), "--regex", "--subject", "("]) == 2
    errors = capsys.readouterr().err
    assert "unknown encoding 'foo'" in errors
    assert "not a regular expression" in errors
