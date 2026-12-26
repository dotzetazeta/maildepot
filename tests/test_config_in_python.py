"""`config=` of `MailData`, `MailHome` and `MailLite`: options from a file."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from helpers import make_email
from helpers import write_mbox
from maildepot import ConfigError
from maildepot import MailData
from maildepot import MailHome
from maildepot import MailLite

CONFIG = """\
[common]
mailhome = "home"
sources = ["old"]
index = "mail.sqlite"

[merge]
split-by-year = true
no-dedup = true
exclude = ["*.bak"]

[find]
subject = "invoice"
"""


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A directory with old mail and a configuration file, which is the current one."""
    monkeypatch.chdir(tmp_path)
    emails = [
        make_email("1", subject="Invoice 1"),
        make_email("1", subject="Invoice 1"),
        make_email("2", subject="Holiday"),
    ]
    write_mbox(tmp_path / "old" / "Inbox", emails)
    write_mbox(tmp_path / "old" / "Inbox.bak", [make_email("3")])
    (tmp_path / "maildepot.toml").write_text(CONFIG, encoding="utf-8")
    return tmp_path


def _add(work: Path, text: str) -> None:
    path = work / "maildepot.toml"
    path.write_text(CONFIG + text, encoding="utf-8")


def test_the_file_says_where_and_how(work: Path) -> None:
    data = MailData(config="maildepot.toml")
    report = data.merge()
    home = MailHome(config="maildepot.toml")
    index = MailLite(config=work / "maildepot.toml")
    index.update(home)

    assert data.paths == [Path("old")]
    assert len(data) == 1
    assert report.written == 3
    assert home.path == (work / "home").resolve()
    assert list(home.path.rglob("Inbox.sbd"))
    assert home.verify().is_ok
    assert index.path == Path("mail.sqlite")
    for place in (data, home, index):
        assert {email.subject for email in place.find()} == {"Invoice 1"}


def test_what_is_given_wins(work: Path) -> None:
    data = MailData("old", config="maildepot.toml", exclude=())
    report = data.merge("second", dedup=True, split_by_year=False)

    assert len(data) == 2
    assert report.duplicates == 1
    assert not list((work / "second").rglob("*.sbd"))
    assert not (work / "home").exists()
    found = MailHome("second", config="maildepot.toml").find(subject="holiday")
    assert [email.subject for email in found] == ["Holiday"]


def test_no_file_is_read_unless_it_is_named(work: Path) -> None:
    assert len(MailData("old")) == 2
    assert len(list(MailData("old").find())) == 3
    with pytest.raises(ConfigError, match="at least one directory"):
        MailData()
    with pytest.raises(ConfigError, match="directory of the mail home to write"):
        MailData("old").merge()
    with pytest.raises(ConfigError, match="give the directory of the mail home"):
        MailHome()


def test_methods_use_their_tables(work: Path) -> None:
    MailData(config="maildepot.toml").merge()
    _add(work, "[update]\ndry-run = true\nlocal-only = true\n[verify]\ndeep = true\n")
    home = MailHome(config="maildepot.toml")

    assert home.update().dry_run
    assert not home.update(dry_run=False).dry_run
    assert home.verify().sources > 0
    assert home.verify(deep=False).sources == 0


def test_free_space_uses_its_filters(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    MailData(config="maildepot.toml").merge()
    _add(work, '[free-space]\nbefore = "2020"\nsecond-copy = "copy"\n')
    seen = []
    monkeypatch.setattr(
        "maildepot._mail_home.plan_free_space",
        lambda _path, options: seen.append(options),
    )

    MailHome(config="maildepot.toml").free_space()

    assert seen[0].message_filter.before is not None
    assert seen[0].second_copy == Path("copy")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[verify]\ndepp = true\n", "no option 'depp'"),
        ("[summary]\nlimit = 0\n", "limit"),
        ("[index]\nfallback-charset = 5\n", "5"),
    ],
)
def test_a_wrong_file_is_an_error(work: Path, text: str, message: str) -> None:
    _add(work, text)
    with pytest.raises((ConfigError, ValueError), match=message):
        MailLite(config="maildepot.toml")


def test_a_file_without_a_mail_home_is_named(work: Path) -> None:
    (work / "maildepot.toml").write_text("[find]\nmailhome = 'x'\n", encoding="utf-8")

    with pytest.raises(ConfigError, match=r"mailhome in \[common\] of maildepot.toml"):
        MailHome(config="maildepot.toml")
    with pytest.raises(ConfigError, match="not found"):
        MailHome(config="nowhere.toml")


def test_help_shows_the_real_arguments() -> None:
    assert "split_by_year" in inspect.signature(MailData.merge).parameters
    assert "config" in inspect.signature(MailHome).parameters
    assert MailHome.verify.__doc__
