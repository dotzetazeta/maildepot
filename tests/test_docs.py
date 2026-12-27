"""The README and the pages in docs/: examples run, links lead somewhere, and every
public name and option is in its reference page."""

from __future__ import annotations

import argparse
import ast
import dataclasses
import importlib.util
import inspect
import os
import re
import shlex
import shutil
import sys
import types
from collections.abc import Callable
from collections.abc import Iterator
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
from typing import Any

import pytest

import maildepot
from helpers import FakePff
from helpers import FakePffFolder
from helpers import make_email
from helpers import pst_mail
from helpers import write_mbox
from maildepot import FreeSpaceReport
from maildepot import Mailbox
from maildepot import MailData
from maildepot import MailHome
from maildepot import MailLite
from maildepot import UploadReport
from maildepot import _mail_home
from maildepot import accounts
from maildepot import folders
from maildepot import formats
from maildepot._cli import main
from maildepot._cli.entry import build_parser
from maildepot._merge.places import make_home
from maildepot._messages.folder_names import WELL_KNOWN_FOLDER_NAMES

ROOT = Path(__file__).parent.parent
TABS = {
    "Overview": ROOT / "README.md",
    "Library": ROOT / "docs" / "library.md",
    "Command line": ROOT / "docs" / "command-line.md",
    "Mail": ROOT / "docs" / "mail.md",
    "Online": ROOT / "docs" / "online.md",
    "Upload": ROOT / "docs" / "upload.md",
    "Installation": ROOT / "docs" / "installation.md",
    "API reference": ROOT / "docs" / "api-reference.md",
}
PAGES = [*TABS.values(), ROOT / "CONTRIBUTING.md"]
SCENARIOS = [
    ROOT / "examples" / "README.md",
    ROOT / "examples" / "old-disks-windows.md",
    ROOT / "examples" / "one-client-macos.md",
    ROOT / "examples" / "mail-server-linux.md",
]
FOLDERS = ("backups", "phone")


@dataclass
class Section:
    """A heading and its code blocks, as (language, code)."""

    page: Path
    title: str
    blocks: list[tuple[str, str]] = field(default_factory=list)


def _read(page: Path) -> str:
    return page.read_text(encoding="utf-8")


def _sections(page: Path) -> list[Section]:
    found = [Section(page, "top")]
    language: str | None = None
    code: list[str] = []
    indent = 0
    for line in _read(page).splitlines():
        fence = line.strip()
        if language is None and fence.startswith("```"):
            language, code = fence[3:], []
            indent = len(line) - len(line.lstrip())
        elif language is not None and fence == "```":
            found[-1].blocks.append((language, "\n".join(code)))
            language = None
        elif language is not None:
            code.append(line[indent:])
        elif line.startswith("#"):
            found.append(Section(page, line.lstrip("# ")))
    assert language is None, f"{page.name}: a code block does not end"
    return found


def _is_command(line: str) -> bool:
    return line.startswith("maildepot ")


def _arguments(line: str) -> list[str]:
    """Return the arguments of a command, without redirections and what follows."""
    command = re.split(r" (?:2?>|\|\|?) ", line)[0]
    return shlex.split(command, comments=True)[1:]


def _runs(section: Section) -> bool:
    for language, code in section.blocks:
        if language == "python":
            return True
        if language == "bash" and "\nmaildepot " in f"\n{code}":
            return True
    return False


def _examples() -> list[Any]:
    found = []
    for page in PAGES:
        for section in _sections(page):
            if _runs(section):
                found.append(pytest.param(section, id=f"{page.stem}: {section.title}"))
    return found


# The examples run


def _invoice(number: int, sender: str, date: str) -> bytes:
    lines = [
        f"From: {sender}",
        "To: Emma Clark <emma@example.com>",
        f"Subject: Invoice {number}",
        f"Date: {date}",
        f"Message-ID: <invoice-{number}@example.com>",
        "MIME-Version: 1.0",
        'Content-Type: multipart/mixed; boundary="b"',
        "",
        "--b",
        "Content-Type: text/plain; charset=utf-8",
        "",
        "Your invoice.",
        "--b",
        "Content-Type: application/pdf",
        f'Content-Disposition: attachment; filename="invoice {number}.pdf"',
        "",
        f"%PDF {number}",
        "--b--",
        "",
    ]
    return "\n".join(lines).encode()


@pytest.fixture
def inputs(tmp_path: Path, fake_pff: FakePff, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return a folder with everything that the examples name."""
    bank = "Bank <info@bank.com>"
    write_mbox(
        tmp_path / "backups" / "thunderbird" / "Inbox",
        [
            _invoice(1, bank, "Tue, 05 Mar 2019 10:00:00 +0000"),
            _invoice(2, bank, "Wed, 01 Jul 2020 10:00:00 +0000"),
            _invoice(3, "Grace <grace@example.org>", "Thu, 02 Jan 2020 10:00:00 +0000"),
            make_email("lunch", subject="Lunch"),
        ],
    )
    sent = FakePffFolder("Gesendete Elemente", [pst_mail(2, sender="emma@example.com")])
    inbox = FakePffFolder("Posteingang", [pst_mail(1, subject="Greetings")])
    root = FakePffFolder("Oberste Ebene der Outlook-Datendatei", [], [inbox, sent])
    fake_pff.add(tmp_path / "backups" / "outlook.pst", root)
    write_mbox(tmp_path / "phone" / "Inbox", [make_email("new", subject="New")])

    def upload_nothing(
        tree: str | Path, *args: object, **options: object
    ) -> UploadReport:
        assert Path(tree).is_dir()
        account = str(options["account"])
        return UploadReport(
            account, bool(options["dry_run"]), folders={"Inbox": "INBOX"}
        )

    monkeypatch.setattr(_mail_home, "upload_tree", upload_nothing)
    monkeypatch.setattr("maildepot._cli.upload.upload_tree", upload_nothing)

    def log_in(home: Path, *_arguments: object) -> bool:
        make_home(home)
        return True

    def find_nothing(*_arguments: object) -> FreeSpaceReport:
        return FreeSpaceReport()

    monkeypatch.setattr(_mail_home, "add_login", log_in)
    monkeypatch.setattr(_mail_home, "add_microsoft_login", log_in)
    monkeypatch.setattr(_mail_home, "plan_free_space", find_nothing)
    for name in list(WELL_KNOWN_FOLDER_NAMES):
        monkeypatch.setitem(
            WELL_KNOWN_FOLDER_NAMES, name, WELL_KNOWN_FOLDER_NAMES[name]
        )
    return tmp_path


def _same(value: object, expected: object, where: str) -> None:
    assert value == expected, f"{where}: {value!r}, but the page says {expected!r}"


class _CheckResults(ast.NodeTransformer):
    """Turns `value  # expected` into `_same(value, expected, line)`."""

    def __init__(self, code: str) -> None:
        self.lines = code.splitlines()

    def visit_Expr(self, node: ast.Expr) -> ast.Expr:
        comment = self.lines[(node.end_lineno or 1) - 1].rpartition("# ")[2]
        try:
            expected = ast.parse(comment, mode="eval").body
            ast.literal_eval(expected)
        except (SyntaxError, ValueError):
            return node
        name = ast.Name("_same", ast.Load())
        line = ast.Constant(ast.unparse(node.value))
        node.value = ast.Call(name, [node.value, expected, line], [])
        return ast.fix_missing_locations(node)


def _run_python(code: str) -> None:
    if sys.version_info < (3, 11):
        code = code.replace("import tomllib", "import tomli as tomllib")
    tree = _CheckResults(code).visit(ast.parse(code))
    exec(compile(tree, "example", "exec"), {"_same": _same, "__name__": "example"})


def _write_what_the_example_expects(section: Section, code: str) -> None:
    """Merge or index first, for an example that starts with the result of it."""
    makes_home = re.search(r"merge\(\s*\"mail-home|--to mail-home", code)
    if "mail-home" in code and makes_home is None:
        MailData("backups").merge("mail-home")
    if 'MailData("mail-home", "online-home")' in code:
        MailData("phone").merge("online-home")
    makes_index = ".update(" in code or "maildepot index" in code
    if "mail-index.sqlite" in code and not makes_index:
        MailLite("mail-index.sqlite").update(MailData("backups"))
    if 'Path("maildepot.toml")' in code:
        text = dict(section.blocks)["toml"]
        Path("maildepot.toml").write_text(text, encoding="utf-8")
    if "delete_list=" in code:
        MailHome("mail-home").write_list(FreeSpaceReport(), "old.csv")
    if "profile/Mail" in code:
        Path("profile/Mail/Local Folders").mkdir(parents=True)


@pytest.mark.parametrize("section", _examples())
def test_the_examples_of_a_section_run(
    section: Section,
    inputs: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for number, (language, code) in enumerate(section.blocks):
        folder = inputs / f"run-{number}"
        folder.mkdir()
        for name in FOLDERS:
            shutil.copytree(inputs / name, folder / name)
        monkeypatch.chdir(folder)
        _write_what_the_example_expects(section, code)
        if language == "python":
            _run_python(code)
        elif language == "bash":
            for line in filter(_is_command, code.splitlines()):
                status = main(_arguments(line))
                assert status == 0, f"{line}: {capsys.readouterr().err}"


@pytest.mark.parametrize(
    "page", [*PAGES, *SCENARIOS], ids=lambda page: page.parent.name + page.stem
)
def test_commands_that_need_other_paths_are_valid(page: Path) -> None:
    for section in _sections(page):
        for language, code in section.blocks:
            if language not in ("bash", "powershell"):
                continue
            for line in filter(_is_command, code.splitlines()):
                build_parser().parse_args(_arguments(line))


def test_the_scenarios_in_python_name_real_things() -> None:
    """They need a browser and a server, so their names and arguments are checked."""
    count = 0
    for page in SCENARIOS:
        for section in _sections(page):
            for language, code in section.blocks:
                if language == "python":
                    count += _check_calls(ast.parse(code))
    assert count > 8


def test_the_table_and_configuration_of_a_scenario_are_valid(
    inputs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commands without paths take them from the file of the same page."""
    page = ROOT / "examples" / "old-disks-windows.md"
    section = next(s for s in _sections(page) if s.title == "With a configuration file")
    monkeypatch.chdir(inputs)
    monkeypatch.setattr("getpass.getpass", lambda _prompt: "secret")
    text = dict(section.blocks)["toml"]
    home = (inputs / "mail-home").as_posix()
    index = (inputs / "mail-index.sqlite").as_posix()
    text = text.replace('"D:/"', '"backups"').replace("E:/MailHome", home)
    text = text.replace("E:/mail-index.sqlite", index).replace('"pdf"', '"eml"')
    Path("maildepot.toml").write_text(text, encoding="utf-8")

    commands = re.findall(r"`(maildepot [^`]+)`", _read(page).partition("| Step |")[2])
    assert len(commands) > 8
    for command in commands:
        arguments = _arguments(command)
        for number, argument in enumerate(arguments):
            if argument.startswith("E:/"):
                arguments[number] = argument.replace("E:/", "out/")
        assert main(arguments) == 0, command


def test_the_documents_use_one_word_for_one_thing() -> None:
    """A mail file holds many emails; `mailbox` could mean either of the two."""
    for page in [TABS["Overview"], TABS["Command line"], TABS["Library"]]:
        for line in _prose(page).splitlines():
            plain = re.sub(r"`[^`]*`|\([^)]*\)", "", line)
            assert "mailboxes" not in plain.lower(), f"{page.name}: {line}"


def _check_calls(tree: ast.Module) -> int:
    objects = {"data": MailData, "home": MailHome, "index": MailLite}
    count = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function: Any = None
        if isinstance(node.func, ast.Name):
            function = getattr(maildepot, node.func.id, None)
        elif isinstance(node.func, ast.Attribute):
            owner = node.func.value
            if isinstance(owner, ast.Name) and owner.id in objects:
                function = getattr(objects[owner.id], node.func.attr)
        if function is None:
            continue
        values = list(node.args)
        if inspect.isfunction(function) and not isinstance(node.func, ast.Name):
            values.insert(0, ast.Constant("self"))
        keywords: dict[str, object] = {}
        for keyword in node.keywords:
            keywords[str(keyword.arg)] = None
        inspect.signature(function).bind(*values, **keywords)
        count += 1
    return count


def test_the_configuration_file_of_the_examples_is_valid(
    inputs: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every option is in it, and none that does not exist."""
    text = _read(ROOT / "examples" / "maildepot.toml")
    monkeypatch.chdir(inputs)
    changed = text.replace('"D:/Backups"', '"backups"')
    changed = changed.replace('"E:/MailHome"', '"mail-home"')
    Path("maildepot.toml").write_text(changed, encoding="utf-8")

    for command in (
        "scan",
        "merge",
        "verify",
        "missing",
        "summary",
        "index",
        "find",
        "update",
    ):
        assert main([command]) == 0, f"{command}: {capsys.readouterr().err}"
    for name, command_parser in _commands(build_parser()).items():
        table = text.partition(f"\n[{name}]\n")[2].partition("\n[")[0]
        shared = text.partition("\n[common]\n")[2].partition("\n[")[0]
        if name in ("summary", "free-space"):
            shared += text.partition("\n[find]\n")[2].partition("\n[")[0]
        listed = set(re.findall(r"^(?:# )?([a-z][a-z0-9-]*) = ", table + shared, re.M))
        listed |= set(re.findall(r"or ([a-z-]+) = true", table + shared))
        listed |= set(re.findall(r"`([a-z-]+) = [^`]+`", table))
        for option in command_parser._option_string_actions:
            if option.startswith("--") and option not in ("--help", "--config"):
                assert option[2:] in listed, f"[{name}] lacks {option}"


def test_the_examples_of_the_help_are_valid(
    capsys: pytest.CaptureFixture[str],
) -> None:
    count = 0
    for name in _commands(build_parser()):
        with pytest.raises(SystemExit):
            main([name, "-h"])
        examples = capsys.readouterr().out.partition("examples:\n")[2]
        joined = re.sub(r" \\\n\s+", " ", examples)
        for line in joined.splitlines():
            command = line.strip().partition(" > ")[0]
            if _is_command(command):
                build_parser().parse_args(shlex.split(command, comments=True)[1:])
                count += 1
    assert count > 40


# The links lead somewhere


def _prose(page: Path) -> str:
    """Return the page without its code blocks."""
    return re.sub(r"^ *```.*?^ *```$", "", _read(page), flags=re.DOTALL | re.MULTILINE)


def _anchors(page: Path) -> set[str]:
    """Return the anchors GitHub gives the headings of a page."""
    found = set()
    for line in _prose(page).splitlines():
        if line.startswith("#"):
            words = re.sub(r"[^\w\- ]", "", line.lstrip("#").strip().lower())
            found.add(words.replace(" ", "-"))
    return found


@pytest.mark.parametrize(
    "page", [*PAGES, *SCENARIOS], ids=lambda page: page.parent.name + page.stem
)
def test_links_lead_to_a_file_and_a_heading(page: Path) -> None:
    for link in re.findall(r"\]\(([^)]+)\)", _prose(page)):
        if link.startswith("https://"):
            continue
        name, _, anchor = link.partition("#")
        target = (page.parent / name).resolve() if name else page
        assert target.is_file(), f"{page.name}: no file for {link}"
        if anchor:
            assert anchor in _anchors(target), f"{page.name}: no heading for {link}"


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.stem)
def test_every_page_has_the_tabs(page: Path) -> None:
    cells = []
    for title, target in TABS.items():
        if target == page:
            cells.append(f"**{title}**")
            continue
        path = Path(os.path.relpath(target, page.parent)).as_posix()
        cells.append(f"[{title}]({path})")
    assert f"| {' | '.join(cells)} |\n" in _read(page)


def test_the_overview_is_read_in_five_minutes() -> None:
    assert len(_read(TABS["Overview"]).split()) <= 1000


# Every name is in its reference page


def _code_spans(page: Path) -> set[str]:
    return set(re.findall(r"`([^`\n]+)`", _prose(page)))


def _reference_words() -> set[str]:
    """Return the names in the code of the reference, without their arguments."""
    found = set()
    for span in _code_spans(TABS["API reference"]):
        found.update(re.findall(r"\w+", span.partition("(")[0]))
        found.update(re.findall(r"\.(\w+)\(", span))
    return found


def _signature(name: str, function: Callable[..., object]) -> str:
    """Return `name(path, names=None, *, grouped=False)`, without the types."""
    plain = []
    for parameter in inspect.signature(function).parameters.values():
        if parameter.name != "self":
            plain.append(parameter.replace(annotation=inspect.Parameter.empty))
    text = re.sub(r"<built-in function (\w+)>", r"\1", str(inspect.Signature(plain)))
    return f"{name}{text}"


def _public_members(kind: type) -> Iterator[str]:
    for name in vars(kind):
        if not name.startswith("_"):
            yield name
    if dataclasses.is_dataclass(kind):
        for item in dataclasses.fields(kind):
            yield item.name


@pytest.mark.parametrize("module", [maildepot, accounts, folders, formats])
def test_every_public_name_is_in_the_reference(module: types.ModuleType) -> None:
    assert set(module.__all__) <= _reference_words() | {"MergeReport"}


@pytest.mark.parametrize(
    ("name", "function"),
    [
        ("export", maildepot.export),
        ("save_attachments", maildepot.save_attachments),
        ("MailHome", MailHome),
        ("verify", MailHome.verify),
        ("upload", MailHome.upload),
        ("update", MailHome.update),
        ("add_login", MailHome.add_login),
        ("move_to_trash", MailHome.move_to_trash),
        ("MicrosoftLogin", maildepot.MicrosoftLogin),
        ("MailLite", MailLite),
        ("update", MailLite.update),
        ("missing_from", MailData.missing_from),
    ],
)
def test_the_signatures_are_in_the_reference(
    name: str, function: Callable[..., object]
) -> None:
    assert _signature(name, function) in _code_spans(TABS["API reference"])


@pytest.mark.parametrize(
    ("title", "method"),
    [
        ("## MailData", MailData.__init__),
        ("### Merge", MailData.merge),
        ("## Find", MailData.find),
    ],
)
def test_the_option_tables_have_the_defaults(
    title: str, method: Callable[..., object]
) -> None:
    text = _prose(TABS["API reference"])
    body = re.split(r"\n##+ ", text.partition(f"\n{title}\n")[2])[0]
    rows = re.findall(r"^\| `(\w+)` \| `([^`]+)` \|", body, re.MULTILINE)
    listed = {}
    for name, default in rows:
        if name != "limits":
            listed[name] = ast.literal_eval(default)
    defaults = {}
    for name, parameter in inspect.signature(method).parameters.items():
        if parameter.default is not inspect.Parameter.empty and name != "limits":
            defaults[name] = parameter.default

    assert defaults == listed


@pytest.mark.parametrize(
    "kind",
    [
        Mailbox,
        MailData,
        MailHome,
        MailLite,
        maildepot.Attachment,
        maildepot.Email,
        maildepot.IndexReport,
        maildepot.MergeReport,
        maildepot.UploadReport,
        maildepot.UpdateReport,
        maildepot.FreeSpaceReport,
        maildepot.VerifyReport,
    ],
)
def test_every_field_is_in_the_reference(kind: type) -> None:
    assert set(_public_members(kind)) <= _reference_words()


def _commands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def test_every_command_and_option_is_in_the_command_line_page() -> None:
    text = _read(TABS["Command line"])
    offered: set[str] = set()
    for name, command in _commands(build_parser()).items():
        assert f"\n## {name}\n" in text, name
        offered.update(command._option_string_actions)
    named = set(re.findall(r"(?<![\w-])--?[a-z][\w-]*", text))
    assert named <= offered, "the page names options that do not exist"
    assert offered - named <= {"--help"}


def test_the_table_on_the_overview_names_real_things() -> None:
    commands = set(_commands(build_parser()))
    for line in _read(TABS["Overview"]).splitlines():
        for owner, name in re.findall(r"`(\w+)\.(\w+)\(\)`", line):
            assert hasattr(getattr(maildepot, owner), name)
        for name in re.findall(r"`maildepot ([a-z-]+)", line):
            assert name in commands


def test_the_examples_import_only_public_names() -> None:
    for page in [*PAGES, *SCENARIOS, ROOT / "CHANGELOG.md"]:
        for line in _read(page).splitlines():
            match = re.match(r"\s*from (maildepot[.\w]*) import (\w+)", line)
            if match is None:
                continue
            assert importlib.util.find_spec(match[1]) is not None
            assert match[2] in importlib.import_module(match[1]).__all__, line


def test_the_changelog_begins_with_this_version() -> None:
    newest = re.search(r"^## \[([^\]]+)\]", _read(ROOT / "CHANGELOG.md"), re.MULTILINE)
    assert newest is not None
    assert newest[1] == maildepot.__version__
