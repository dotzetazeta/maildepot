from __future__ import annotations

import base64
import os
import sys
from collections.abc import Callable
from email.message import EmailMessage
from pathlib import Path
from types import ModuleType
from types import SimpleNamespace

import pytest

from helpers import write_mbox
from maildepot._exceptions import ExportError
from maildepot._export.emails import Exporter
from maildepot._export.render import BrowserRenderer
from maildepot._export.render import message_body
from maildepot._export.render import message_page
from maildepot._messages.text import iter_attachments
from maildepot._scan.find import find_sources
from maildepot._search.filters import MessageFilter
from maildepot._search.find import find_messages

# A 1x1 PNG.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGA"
    "hKmMIQAAAABJRU5ErkJggg=="
)
HTML = """<html><head><meta charset="windows-1254"><title>t</title>
<style>td{border:1px solid red}</style></head>
<body onload="steal()"><table><tr><td><img src="cid:logo@acme"></td></tr></table>
<p>Sayın Çağrı</p><a href="javascript:steal()">x</a>
<img src="https://tracker.example/p.gif"><script>steal()</script></body></html>"""


def html_email() -> bytes:
    message = EmailMessage()
    message["From"] = "Bank <info@bank.com>"
    message["To"] = "ali@acme.com"
    message["Subject"] = "Hesap özeti"
    message["Date"] = "Tue, 05 Mar 2019 10:00:00 +0300"
    message["Message-ID"] = "<1@bank.com>"
    message.set_content("Sayın Çağrı")
    message.add_alternative(HTML, subtype="html")
    _text_part, html_part = message.iter_parts()
    assert isinstance(html_part, EmailMessage)
    html_part.add_related(PNG, "image", "png", cid="<logo@acme>", filename="logo.png")
    message.add_attachment(
        b"%PDF-1.4", maintype="application", subtype="pdf", filename="ekstre.pdf"
    )
    return message.as_bytes()


def text_email() -> bytes:
    message = EmailMessage()
    message["From"] = "a@b.c"
    message["Subject"] = "Foto"
    message["Date"] = "Wed, 06 Mar 2019 10:00:00 +0000"
    message["Message-ID"] = "<2@b.c>"
    message.set_content("Look: https://example.com/a?b=1 <now>")
    message.add_attachment(
        PNG, maintype="image", subtype="png", filename="foto.png", disposition="inline"
    )
    return message.as_bytes()


def _found(tmp_path: Path) -> list:
    write_mbox(tmp_path / "mail" / "Inbox", [html_email(), text_email()])
    sources = find_sources([tmp_path / "mail"])
    return sorted(
        find_messages(sources, MessageFilter()), key=lambda found: found.subject
    )


def test_message_body_embeds_linked_images_and_marks_them_shown() -> None:
    from email import message_from_bytes
    from email import policy

    message = message_from_bytes(html_email(), policy=policy.compat32)
    body = message_body(message)
    attachments = list(iter_attachments(message))

    assert body.markup is not None and "cid:logo@acme" in body.markup
    assert "logo@acme" in body.images
    shown = [
        attachment.filename for attachment in attachments if body.is_shown(attachment)
    ]
    assert shown == ["logo.png"]


def test_message_page_is_clean_and_standalone() -> None:
    from email import message_from_bytes
    from email import policy

    message = message_from_bytes(html_email(), policy=policy.compat32)
    body = message_body(message)
    page = message_page(body, [("From", "Bank <info@bank.com>")], "Hesap özeti", [])

    assert page.startswith("<!DOCTYPE html>")
    assert "data:image/png;base64," in page
    assert "cid:" not in page
    assert "<script" not in page and "onload" not in page
    assert "javascript:" not in page
    assert "windows-1254" not in page and '<meta charset="utf-8">' in page
    assert "img-src data:;" in page  # remote images blocked
    assert page.index('id="maildepot-header"') > page.index("<body")
    assert "&lt;info@bank.com&gt;" in page
    remote = message_page(body, [], "s", [], remote_content=True)
    assert "img-src data: https: http:" in remote


def test_export_html_shows_images_and_links_attachments(tmp_path: Path) -> None:
    exporter = Exporter(tmp_path / "out", "html", flat=True, save_attachments=True)
    for found in _found(tmp_path):
        exporter.add(found)
    exporter.close()

    plain, rich = exporter.files
    page = rich.read_text("utf-8")
    folder = rich.with_name(rich.stem + " - attachments")
    assert sorted(path.name for path in folder.iterdir()) == ["ekstre.pdf"]
    assert '%20-%20attachments/ekstre.pdf">ekstre.pdf</a>' in page
    assert "logo.png" not in page
    text_page = plain.read_text("utf-8")
    assert '<a href="https://example.com/a?b=1">' in text_page
    assert "&lt;now&gt;" in text_page
    assert 'class="maildepot-images"><img src="data:image/png' in text_page
    assert not plain.with_name(plain.stem + " - attachments").exists()


def test_export_eml_attachments_leave_out_inline_images(tmp_path: Path) -> None:
    exporter = Exporter(tmp_path / "out", "eml", flat=True, save_attachments=True)
    for found in _found(tmp_path):
        exporter.add(found)

    saved = sorted(
        path.name for path in (tmp_path / "out").rglob("*") if path.is_file()
    )
    assert [name for name in saved if not name.endswith(".eml")] == ["ekstre.pdf"]


def test_export_text_pdf_draws_the_images(tmp_path: Path) -> None:
    pytest.importorskip("fpdf")
    exporter = Exporter(tmp_path / "out", "pdf", flat=True)
    for found in _found(tmp_path):
        exporter.add(found)

    for path in exporter.files:
        data = path.read_bytes()
        assert data.startswith(b"%PDF")
        assert b"/Subtype /Image" in data


def test_export_png_without_a_browser(tmp_path: Path) -> None:
    pytest.importorskip("fpdf")
    pytest.importorskip("pypdfium2")
    for renderer in ("text", "xhtml2pdf"):
        if renderer == "xhtml2pdf":
            pytest.importorskip("xhtml2pdf")
        exporter = Exporter(tmp_path / renderer, "png", flat=True, renderer=renderer)
        for found in _found(tmp_path / renderer):
            exporter.add(found)
        for path in exporter.files:
            assert path.read_bytes().startswith(b"\x89PNG")


def test_export_xhtml2pdf_pdf(tmp_path: Path) -> None:
    pytest.importorskip("xhtml2pdf")
    exporter = Exporter(tmp_path / "out", "pdf", flat=True, renderer="xhtml2pdf")
    for found in _found(tmp_path):
        exporter.add(found)

    assert exporter.files[0].read_bytes().startswith(b"%PDF")


@pytest.mark.skipif(
    not os.environ.get("MAILDEPOT_TEST_BROWSER"),
    reason="set MAILDEPOT_TEST_BROWSER to a browser program or channel",
)
def test_export_with_a_browser(tmp_path: Path) -> None:
    browser = os.environ["MAILDEPOT_TEST_BROWSER"]
    for export_format in ("pdf", "png"):
        exporter = Exporter(
            tmp_path / export_format,
            export_format,
            flat=True,
            renderer="browser",
            browser=browser,
        )
        for found in _found(tmp_path / export_format):
            exporter.add(found)
        exporter.close()
        heads = {path.read_bytes()[:4] for path in exporter.files}
        assert heads == ({b"%PDF"} if export_format == "pdf" else {b"\x89PNG"})


def test_exporter_rejects_an_unknown_renderer(tmp_path: Path) -> None:
    with pytest.raises(ExportError, match="renderer"):
        Exporter(tmp_path, "pdf", renderer="word")


class _FakeRoute:
    def __init__(self, url: str) -> None:
        self.request = SimpleNamespace(url=url)
        self.outcome = ""

    def continue_(self) -> None:
        self.outcome = "continued"

    def abort(self) -> None:
        self.outcome = "aborted"


class _FakePage:
    """A browser page that writes stand-in files; Playwright is not needed."""

    def __init__(self, width: int) -> None:
        self.width = width
        self.router: Callable[[_FakeRoute], None] | None = None
        self.calls: list[str] = []

    def route(self, _pattern: str, handler: Callable[[_FakeRoute], None]) -> None:
        self.router = handler

    def emulate_media(self, *, media: str) -> None:
        self.calls.append(f"media {media}")

    def set_content(self, page_html: str, *, wait_until: str) -> None:
        self.calls.append(wait_until)

    def wait_for_load_state(self, _state: str, *, timeout: int) -> None:
        raise TimeoutError(f"slow image after {timeout} ms")

    def evaluate(self, _script: str) -> int:
        return self.width

    def pdf(self, *, path: str, scale: float, **_options: object) -> None:
        self.calls.append(f"scale {scale:.2f}")
        Path(path).write_bytes(b"%PDF-1.7")

    def set_viewport_size(self, size: dict[str, int]) -> None:
        self.calls.append(f"width {size['width']}")

    def screenshot(self, *, path: str, **_options: object) -> None:
        Path(path).write_bytes(PNG)


class _FakeChromium:
    def __init__(self, working: set[str]) -> None:
        self.working = working
        self.launched: list[str] = []
        self.page = _FakePage(2000)

    def launch(self, **options: str) -> SimpleNamespace:
        name = options.get("channel") or options.get("executable_path") or "chromium"
        if name not in self.working:
            raise RuntimeError(f"{name} not found\nmore details")
        self.launched.append(name)
        return SimpleNamespace(
            new_page=lambda **_options: self.page, close=lambda: None
        )


def _fake_playwright(
    monkeypatch: pytest.MonkeyPatch, working: set[str]
) -> SimpleNamespace:
    playwright = SimpleNamespace(chromium=_FakeChromium(working), stopped=False)

    def stop() -> None:
        playwright.stopped = True

    playwright.stop = stop
    starter = SimpleNamespace(start=lambda: playwright)
    sync_api = ModuleType("playwright.sync_api")
    sync_api.sync_playwright = lambda: starter  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_api)
    return playwright


def test_browser_renderer_prints_pdf_and_png(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    playwright = _fake_playwright(monkeypatch, {"chrome", "msedge"})
    monkeypatch.setattr(sys, "platform", "win32")

    with BrowserRenderer() as renderer:
        renderer.pdf("<p>x</p>", tmp_path / "a.pdf")
        renderer.png("<p>x</p>", tmp_path / "a.png")

    page = playwright.chromium.page
    assert playwright.chromium.launched == ["msedge"]
    assert "scale 0.35" in page.calls
    assert "width 2000" in page.calls
    assert (tmp_path / "a.pdf").read_bytes().startswith(b"%PDF")
    assert (tmp_path / "a.png").read_bytes() == PNG
    assert playwright.stopped


def test_browser_renderer_blocks_the_internet_unless_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_playwright(monkeypatch, {"chromium"})
    outcomes: list[str] = []
    for remote_content in (False, True):
        renderer = BrowserRenderer(remote_content=remote_content)
        for url in ("data:image/png;base64,x", "https://tracker.example/p.gif"):
            route = _FakeRoute(url)
            renderer._route(route)
            outcomes.append(route.outcome)
        renderer.close()

    assert outcomes == ["continued", "aborted", "continued", "continued"]


def test_browser_renderer_uses_the_browser_it_is_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program = tmp_path / "chrome.exe"
    program.write_bytes(b"")
    playwright = _fake_playwright(monkeypatch, {str(program), "msedge"})

    BrowserRenderer(str(program)).close()
    BrowserRenderer("msedge").close()

    assert playwright.chromium.launched == [str(program), "msedge"]


def test_browser_renderer_explains_a_missing_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    playwright = _fake_playwright(monkeypatch, set())
    monkeypatch.setattr(sys, "platform", "linux")

    with pytest.raises(ExportError, match="chrome: chrome not found; msedge"):
        BrowserRenderer()

    assert playwright.stopped


def test_browser_renderer_needs_playwright(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)

    with pytest.raises(ExportError, match="maildepot\\[browser\\]"):
        BrowserRenderer()


@pytest.mark.parametrize(("export_format", "head"), [("pdf", b"%PDF"), ("png", PNG)])
def test_exporter_prints_with_the_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, export_format: str, head: bytes
) -> None:
    playwright = _fake_playwright(monkeypatch, {"chrome"})
    exporter = Exporter(
        tmp_path / "out",
        export_format,
        flat=True,
        renderer="browser",
        browser="chrome",
    )
    for found in _found(tmp_path):
        exporter.add(found)
    exporter.close()

    assert exporter.files[0].read_bytes().startswith(head)
    assert playwright.stopped


def test_exporter_says_early_that_playwright_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "playwright", None)

    with pytest.raises(ExportError, match="needs Playwright"):
        Exporter(tmp_path, "pdf", renderer="browser")
