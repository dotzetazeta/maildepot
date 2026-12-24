"""Check and convert the values a caller gives: text, sizes, dates and choices.

A value that is wrong, such as a misspelled choice, raises `ConfigError` with
the valid ones, so that it is never quietly taken for something else. Where
several values are possible, one text stands for one value.
"""

from __future__ import annotations

import codecs
import datetime
import os
import re
from collections.abc import Collection
from collections.abc import Iterable

from maildepot._exceptions import ConfigError

__all__ = [
    "PathLike",
    "check_choice",
    "check_encoding",
    "compile_pattern",
    "parse_date",
    "parse_size",
    "to_texts",
]

# A path as a caller gives it.
PathLike = str | os.PathLike[str]

_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?)i?b?\s*$", re.IGNORECASE)
_SIZE_FACTORS = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}
_DATE_FORMATS = ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m", "%Y")


def parse_size(value: int | str) -> int:
    """Return a size in bytes; text may have a unit, such as `500M` or `1.5 GB`."""
    if isinstance(value, int) and not isinstance(value, bool):
        if value < 0:
            raise ConfigError(f"a size cannot be negative: {value}")
        return value
    match = _SIZE.match(str(value))
    if match is None:
        raise ConfigError(f"not a size: {value!r} (try 500M or 2G)")
    return int(float(match.group(1)) * _SIZE_FACTORS[match.group(2).lower()])


def parse_date(value: datetime.date | str) -> datetime.datetime:
    """Return a date, such as `2019-03-05`, `2019-03` or `2019`, as a time.

    A value without a time zone is taken as UTC.
    """
    if isinstance(value, datetime.datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=datetime.timezone.utc)
        return value
    if isinstance(value, datetime.date):
        return datetime.datetime(
            value.year, value.month, value.day, tzinfo=datetime.timezone.utc
        )
    text = str(value).strip()
    for pattern in _DATE_FORMATS:
        try:
            moment = datetime.datetime.strptime(text, pattern)
        except ValueError:
            continue
        return moment.replace(tzinfo=datetime.timezone.utc)
    raise ConfigError(f"not a date: {value!r} (try 2019-03-05, 2019-03 or 2019)")


def to_texts(
    value: str | Iterable[str | os.PathLike[str]] | None, what: str
) -> tuple[str, ...]:
    """Return one or more texts as a tuple; `what` names them in an error."""
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    texts: list[str] = []
    try:
        for item in value:
            if not isinstance(item, (str, os.PathLike)):
                raise TypeError
            texts.append(os.fspath(item))
    except TypeError:
        raise ConfigError(
            f"{what} must be text or a list of texts: {value!r}"
        ) from None
    return tuple(texts)


def check_choice(value: str, choices: Collection[str], what: str) -> None:
    """Raise `ConfigError` unless `value` is one of `choices`."""
    if value not in choices:
        raise ConfigError(f"unknown {what} {value!r}; use {', '.join(choices)}")


def check_encoding(name: str) -> None:
    """Raise `ConfigError` unless `name` is a text encoding Python knows."""
    try:
        codecs.lookup(name)
    except (LookupError, ValueError):
        raise ConfigError(
            f"unknown encoding {name!r}; use utf-8-sig, utf-8 or cp1254"
        ) from None


def compile_pattern(text: str) -> re.Pattern[str]:
    """Return a regular expression that ignores case."""
    try:
        return re.compile(text, re.IGNORECASE)
    except re.error as exc:
        raise ConfigError(f"not a regular expression: {text!r}: {exc}") from None
