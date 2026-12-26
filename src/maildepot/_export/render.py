"""Lay out an email as a web page, and print that page as PDF or PNG.

`message_page` builds one standalone HTML page from an email: a header block
(subject, sender, recipients, date, folder and attachments) above the body
as the sender wrote it. Images the HTML body shows from inside the email
(`cid:` links) are embedded as `data:` URLs, so the page needs nothing else.
Scripts are removed and a content security policy blocks them and, unless
asked for, every image or style from the internet, as a mail program does.

Two renderers turn such a page into PDF and PNG files:

- `BrowserRenderer` opens it in Microsoft Edge, Google Chrome or Chromium
  through Playwright (the `browser` extra) and prints it as PDF or takes a
  picture of the whole page, so the files look as the email did on screen.
- `XhtmlRenderer` lays it out with xhtml2pdf, without a browser (the
  `xhtml2pdf` extra). It keeps the text, tables, colors and images, but
  understands only part of CSS, so designed newsletters come out simpler.

`pdf_to_png` turns the pages of a PDF into one tall PNG picture with
pypdfium2, for the renderers that make a PDF first.
"""

from __future__ import annotations

import base64
import html
import logging
import os
import re
import sys
import urllib.parse
from collections.abc import Iterator
from collections.abc import Sequence
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from typing import Any

from maildepot._common.values import full_path
from maildepot._exceptions import ExportError
from maildepot._messages.text import AttachmentInfo
from maildepot._messages.text import part_text

__all__ = [
    "RENDERERS",
    "BrowserRenderer",
    "MessageBody",
    "XhtmlRenderer",
    "message_body",
    "message_page",
    "pdf_to_png",
]

# How PDF and PNG files are made: the text layout of fpdf2, a browser, or
# xhtml2pdf.
RENDERERS = ("text", "browser", "xhtml2pdf")

logger = logging.getLogger(__name__)

PAGE_WIDTH = 900
_PDF_CONTENT_WIDTH = 703  # A4 less 12 mm margins, in CSS pixels.
_LOAD_TIMEOUT_MS = 15_000
# The font families emails name most, all drawn with one font by xhtml2pdf.
_FONT_FAMILIES = (
    "maildepot",
    "Arial",
    "Helvetica",
    "Helvetica Neue",
    "Segoe UI",
    "Calibri",
    "Cambria",
    "Verdana",
    "Tahoma",
    "Trebuchet MS",
    "Georgia",
    "Times",
    "Times New Roman",
    "Courier",
    "Courier New",
    "Consolas",
    "Aptos",
    "Roboto",
    "Open Sans",
    "sans-serif",
    "serif",
    "monospace",
)
_URL = re.compile(r"(https?://[^\s<>\"']+[^\s<>\"'.,;:!?)\]])")
_CID = re.compile(r"cid:([^\"'\s)>]+)", re.IGNORECASE)
_SCRIPT = re.compile(r"<script\b.*?</script\s*>", re.IGNORECASE | re.DOTALL)
_OPEN_SCRIPT = re.compile(r"<script\b[^>]*>", re.IGNORECASE)
_EVENT_ATTRIBUTE = re.compile(
    r"""\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.IGNORECASE
)
_JAVASCRIPT_URL = re.compile(r"""(href|src)\s*=\s*(["']?)\s*javascript:""", re.I)
_META_TAG = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
_META_DROPPED = re.compile(
    r"charset|http-equiv\s*=\s*[\"']?\s*(content-type|refresh|"
    r"content-security-policy)",
    re.IGNORECASE,
)
_BASE_TAG = re.compile(r"<base\b[^>]*>", re.IGNORECASE)
_HEAD_OPEN = re.compile(r"<head\b[^>]*>", re.IGNORECASE)
_HTML_OPEN = re.compile(r"<html\b[^>]*>", re.IGNORECASE)
_BODY_OPEN = re.compile(r"<body\b[^>]*>", re.IGNORECASE)
_HEAD_CLOSE = re.compile(r"</head\s*>", re.IGNORECASE)
_DOCTYPE = re.compile(r"^\s*<!doctype[^>]*>", re.IGNORECASE)

_HEADER_STYLE = """
#maildepot-header{all:initial;display:block;box-sizing:border-box;
 margin:0 0 16px 0;padding:14px 18px;border-bottom:1px solid #c9ccd1;
 background:#f4f5f7;color:#1d1f23;
 font:13px/1.45 "Segoe UI",Arial,"Helvetica Neue",Helvetica,sans-serif;
 -webkit-print-color-adjust:exact;print-color-adjust:exact}
#maildepot-header *{font:inherit;color:inherit;margin:0;padding:0}
#maildepot-header .md-subject{display:block;font-size:18px;font-weight:600;
 margin-bottom:8px;overflow-wrap:anywhere}
#maildepot-header table{border-collapse:collapse}
#maildepot-header th{text-align:left;vertical-align:top;font-weight:600;
 padding:1px 12px 1px 0!important;white-space:nowrap;color:#555a63;
 border:0!important;background:none!important}
#maildepot-header td{vertical-align:top;padding:1px 0!important;
 overflow-wrap:anywhere;border:0!important;background:none!important}
#maildepot-header a{color:#0b57d0;text-decoration:underline}
#maildepot-header ul{list-style:none}
.maildepot-text{white-space:pre-wrap;overflow-wrap:anywhere;margin:0 18px;
 font:14px/1.5 "Segoe UI",Arial,"Helvetica Neue",Helvetica,sans-serif;
 color:#1d1f23}
.maildepot-images img{display:block;max-width:100%;margin:12px 18px}
"""


@dataclass
class MessageBody:
    """The body of an email, ready for a page.

    `markup` is the HTML body, or `None` when the email has only text, which
    is then in `text`. `images` maps each `Content-ID` (lower case, without
    angle brackets) to the image as a `data:` URL. `shown` holds the parts
    the page shows inside the body, so that they are not listed again as
    attachments: the images the HTML body links to, or, for a text body, the
    images sent inline after it, which `trailing` lists as `data:` URLs.
    """

    markup: str | None
    text: str
    images: dict[str, str]
    shown: list[Message]
    trailing: list[str]

    def is_shown(self, attachment: AttachmentInfo) -> bool:
        """Return whether the page shows `attachment` inside the body."""
        for part in self.shown:
            if part is attachment.part:
                return True
        return False


def message_body(message: Message, fallback: str | None = None) -> MessageBody:
    """Return the body of `message` and the images it shows."""
    markup: str | None = None
    text: str | None = None
    images = _Images()
    for part in _own_parts(message):
        content_type = part.get_content_type()
        disposition = _disposition(part)
        is_body_text = disposition != "a" and part.get_filename() is None
        if content_type == "text/html" and markup is None and disposition != "a":
            markup = part_text(part, fallback)
        elif content_type == "text/plain" and text is None and is_body_text:
            text = part_text(part, fallback)
        elif part.get_content_maintype() == "image":
            images.add(part, is_inline=disposition == "i")
    if markup is not None:
        return MessageBody(markup, text or "", images.urls, images.linked(markup), [])
    trailing: list[str] = []
    for part in images.inline:
        trailing.append(_data_url(part))
    return MessageBody(None, text or "", images.urls, images.inline, trailing)


class _Images:
    """The images of an email, by the names its HTML text can use for them."""

    def __init__(self) -> None:
        self.urls: dict[str, str] = {}
        self.inline: list[Message] = []
        self._parts: dict[str, Message] = {}

    def add(self, part: Message, *, is_inline: bool) -> None:
        location = str(part.get("Content-Location", "")).strip()
        for name in (_content_id(part), location.lower()):
            if name:
                self.urls[name] = _data_url(part)
                self._parts[name] = part
        if is_inline:
            self.inline.append(part)

    def linked(self, markup: str) -> list[Message]:
        """Return the images that `markup` shows."""
        shown: list[Message] = []
        for reference in _CID.findall(markup):
            part = self._parts.get(_cid_key(reference))
            if part is not None and part not in shown:
                shown.append(part)
        return shown


def message_page(
    body: MessageBody,
    headers: Sequence[tuple[str, str]],
    subject: str,
    attachments: Sequence[AttachmentInfo],
    *,
    attachment_links: Sequence[str | None] = (),
    remote_content: bool = False,
    extra_head: str = "",
) -> str:
    """Return a standalone HTML page for an email.

    `headers` are the `(name, value)` rows of the header block, and
    `attachment_links` the relative link to each attachment saved next to the
    page, or `None`. With `remote_content`, images and styles from the
    internet load; otherwise the page blocks them. `extra_head` goes at the
    end of the page's head, such as a renderer's fonts.
    """
    header = _header_block(subject, headers, attachments, attachment_links)
    head = _head_markup(subject, remote_content=remote_content) + extra_head
    if body.markup is None:
        content = _text_markup(body.text) + _trailing_images(body.trailing)
        return (
            f'<!DOCTYPE html>\n<html><head>{head}</head><body style="margin:0">'
            f"{header}{content}</body></html>\n"
        )
    markup = _clean_markup(body.markup)
    markup = _CID.sub(lambda match: _cid_url(match, body.images), markup)
    return _merge_page(markup, head, header)


class BrowserRenderer:
    """Print HTML pages as PDF or PNG files with a Chromium browser.

    `browser` is a browser program file, or a Playwright channel such as
    `msedge`, `chrome` or `chromium`; by default Microsoft Edge, then Google
    Chrome, then the Chromium that `playwright install chromium` downloads
    are tried. With `remote_content`, images and styles from the internet are
    loaded; otherwise every request leaving the page is refused. Use it as a
    context manager, or call `close`.
    """

    def __init__(
        self, browser: str | None = None, *, remote_content: bool = False
    ) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise ExportError(
                "PDF and PNG pages need Playwright: pip install maildepot[browser]"
            ) from exc
        self.remote_content = remote_content
        self._playwright = sync_playwright().start()
        try:
            self._browser = _launch(self._playwright, browser)
            self._page = self._browser.new_page(
                viewport={"width": PAGE_WIDTH, "height": 800},
                java_script_enabled=False,
            )
            self._page.route("**/*", self._route)
        except BaseException:
            self._playwright.stop()
            raise

    def __enter__(self) -> BrowserRenderer:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the browser."""
        try:
            self._browser.close()
        finally:
            self._playwright.stop()

    def pdf(self, page_html: str, target: Path) -> None:
        """Write `page_html` to `target` as an A4 PDF, scaled down to fit."""
        self._load(page_html)
        width = self._content_width()
        scale = 1.0
        if width > _PDF_CONTENT_WIDTH:
            scale = max(0.3, _PDF_CONTENT_WIDTH / width)
        self._page.pdf(
            path=str(target),
            format="A4",
            print_background=True,
            scale=scale,
            margin={"top": "12mm", "bottom": "12mm", "left": "12mm", "right": "12mm"},
        )

    def png(self, page_html: str, target: Path) -> None:
        """Write a picture of the whole of `page_html` to `target`."""
        self._load(page_html)
        width = max(PAGE_WIDTH, self._content_width())
        # A short window, so that the picture ends where the email does.
        self._page.set_viewport_size({"width": width, "height": 200})
        try:
            self._page.screenshot(path=str(target), type="png", full_page=True)
        finally:
            self._page.set_viewport_size({"width": PAGE_WIDTH, "height": 800})

    def _load(self, page_html: str) -> None:
        self._page.emulate_media(media="screen")
        self._page.set_content(page_html, wait_until="domcontentloaded")
        try:
            self._page.wait_for_load_state("load", timeout=_LOAD_TIMEOUT_MS)
        except Exception as exc:  # A slow image must not stop the export.
            logger.debug("page not fully loaded: %s", exc)

    def _content_width(self) -> int:
        width = self._page.evaluate("document.documentElement.scrollWidth")
        return int(width or PAGE_WIDTH)

    def _route(self, route: Any) -> None:
        url = str(route.request.url)
        allowed = url.startswith(("data:", "about:"))
        if self.remote_content and url.startswith(("http:", "https:")):
            allowed = True
        if allowed:
            route.continue_()
        else:
            route.abort()


class XhtmlRenderer:
    """Print HTML pages as PDF with xhtml2pdf, without a browser.

    `font` is a TrueType font with Turkish, Cyrillic and Greek letters
    (default: `find_pdf_font()`), used for all text, since the built-in PDF
    fonts have none of them. With `remote_content`, images from the internet
    are fetched; otherwise only images inside the email are drawn.
    """

    def __init__(self, font: str, *, remote_content: bool = False) -> None:
        try:
            import xhtml2pdf  # noqa: F401
        except ImportError as exc:
            raise ExportError(
                "--renderer xhtml2pdf needs xhtml2pdf: pip install"
                " maildepot[xhtml2pdf]"
            ) from exc
        self.font = font
        self.remote_content = remote_content

    @property
    def extra_head(self) -> str:
        """Style that makes every text use the font."""
        return _font_style(self.font)

    def pdf_bytes(self, page_html: str) -> bytes:
        """Return `page_html` laid out on A4 pages as PDF."""
        import io

        from xhtml2pdf import pisa  # The optional `xhtml2pdf` extra.

        output = io.BytesIO()
        options: dict[str, Any] = {}
        policy = self._policy()
        if policy is not None:
            options["resource_policy"] = policy
        status = pisa.CreatePDF(
            page_html,
            dest=output,
            encoding="utf-8",
            link_callback=self._link,
            **options,
        )
        if status.err:
            raise ExportError(f"xhtml2pdf could not lay out the page ({status.err})")
        return output.getvalue()

    def pdf(self, page_html: str, target: Path) -> None:
        """Write `page_html` to `target` as PDF."""
        target.write_bytes(self.pdf_bytes(page_html))

    def _policy(self) -> Any:
        """Return what pages may read: the fonts, and the internet if allowed."""
        try:
            from xhtml2pdf.config.resources import ResourceAccessPolicy
        except ImportError:  # Before 0.2.17 there was no policy to pass.
            return None
        roots = [str(Path(self.font).parent)]
        return ResourceAccessPolicy(
            allow_remote=self.remote_content, base_dir=None, extra_roots=roots
        )

    def _link(self, uri: str, _relative: str) -> str:
        if uri.startswith("data:") or uri == self.font:
            return uri
        if self.remote_content and uri.startswith(("http:", "https:")):
            return uri
        return ""


def pdf_to_png(data: bytes, target: Path, *, scale: float = 1.5) -> None:
    """Write the pages of a PDF, one below the other, as one PNG picture."""
    try:
        import pypdfium2
        from PIL import Image
    except ImportError as exc:
        raise ExportError(
            "PNG without a browser needs pypdfium2: pip install maildepot[xhtml2pdf]"
        ) from exc
    document = pypdfium2.PdfDocument(data)
    try:
        pages = []
        for page in document:
            pages.append(page.render(scale=scale).to_pil().convert("RGB"))
    finally:
        document.close()
    if pages:
        pages[-1] = _without_blank_end(pages[-1], margin=int(40 * scale))
    width = 1
    height = 0
    for picture in pages:
        width = max(width, picture.width)
        height += picture.height
    sheet = Image.new("RGB", (width, max(1, height)), "white")
    top = 0
    for picture in pages:
        sheet.paste(picture, (0, top))
        top += picture.height
    sheet.save(target, "PNG", optimize=True)


def _without_blank_end(picture: Any, *, margin: int) -> Any:
    """Return a page picture cut below its last content, keeping a margin."""
    from PIL import ImageChops

    blank = picture.copy()
    blank.paste((255, 255, 255), (0, 0, picture.width, picture.height))
    box = ImageChops.difference(picture, blank).getbbox()
    if box is None:
        return picture
    bottom = min(picture.height, box[3] + margin)
    return picture.crop((0, 0, picture.width, bottom))


def _font_style(font: str) -> str:
    """Return style that draws every font family an email names with `font`.

    xhtml2pdf knows only the PDF base fonts, which lack Turkish and Cyrillic
    letters, so the families emails use are all mapped to `font`.
    """
    bold = _bold_font(font)
    faces: list[str] = []
    for family in _FONT_FAMILIES:
        faces.append(f'@font-face{{font-family:"{family}";src:url("{font}")}}')
        if bold is not None:
            faces.append(
                f'@font-face{{font-family:"{family}";font-weight:bold;'
                f'src:url("{bold}")}}'
            )
    return (
        f"<style>{''.join(faces)}"
        'body{font-family:"maildepot"}'
        "#maildepot-header th{width:22%}"
        "@page{size:a4;margin:12mm}</style>"
    )


def _bold_font(font: str) -> str | None:
    """Return the bold file of a font family, such as arialbd.ttf, if found."""
    path = Path(font)
    candidates = (
        path.with_name(path.stem + "bd" + path.suffix),
        path.with_name(path.stem + "b" + path.suffix),
        path.with_name(path.stem + "-Bold" + path.suffix),
        path.with_name(path.stem.replace("-Regular", "-Bold") + path.suffix),
        path.with_name(path.stem + " Bold" + path.suffix),
    )
    for candidate in candidates:
        if candidate != path and candidate.is_file():
            return str(candidate)
    return None


def _launch(playwright: Any, browser: str | None) -> Any:
    chromium = playwright.chromium
    if browser:
        if full_path(browser).is_file():
            return chromium.launch(executable_path=str(full_path(browser)))
        return chromium.launch(channel=browser)
    errors: list[str] = []
    for channel in _default_channels():
        try:
            return chromium.launch(channel=channel)
        except Exception as exc:  # Playwright raises its own Error type.
            errors.append(f"{channel}: {str(exc).splitlines()[0]}")
    try:
        return chromium.launch()
    except Exception as exc:
        errors.append(f"chromium: {str(exc).splitlines()[0]}")
    raise ExportError(
        "no browser found for PDF and PNG pages; install Microsoft Edge or Google"
        " Chrome, run `playwright install chromium`, or name one with --browser"
        f" ({'; '.join(errors)})"
    )


def _default_channels() -> list[str]:
    if sys.platform == "win32":
        return ["msedge", "chrome"]
    return ["chrome", "msedge"]


def _own_parts(message: Message) -> Iterator[Message]:
    """Yield the leaf parts of `message`, without those of attached emails."""
    pending: list[Message] = [message]
    while pending:
        part = pending.pop(0)
        if part.get_content_type() == "message/rfc822" and part is not message:
            continue
        if part.is_multipart():
            children = part.get_payload()
            if isinstance(children, list):
                pending[0:0] = [
                    child for child in children if isinstance(child, Message)
                ]
            continue
        yield part


def _disposition(part: Message) -> str:
    """Return `a` for an attachment, `i` for inline, or an empty string."""
    value = str(part.get("Content-Disposition", "")).split(";")[0].strip().lower()
    if value == "attachment":
        return "a"
    if value == "inline":
        return "i"
    return ""


def _content_id(part: Message) -> str:
    value = str(part.get("Content-ID", "")).strip()
    return value.strip("<>").strip().lower()


def _cid_key(reference: str) -> str:
    return urllib.parse.unquote(reference).strip("<>").strip().lower()


def _cid_url(match: re.Match[str], images: dict[str, str]) -> str:
    url = images.get(_cid_key(match.group(1)))
    if url is None:
        return match.group(0)
    return url


def _data_url(part: Message) -> str:
    payload = part.get_payload(decode=True)
    data = payload if isinstance(payload, bytes) else b""
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{part.get_content_type()};base64,{encoded}"


def _clean_markup(markup: str) -> str:
    """Return HTML without scripts, event handlers, charset and refresh tags."""
    cleaned = _SCRIPT.sub("", markup)
    cleaned = _OPEN_SCRIPT.sub("", cleaned)
    cleaned = _EVENT_ATTRIBUTE.sub("", cleaned)
    cleaned = _JAVASCRIPT_URL.sub(r"\1=\2#", cleaned)
    cleaned = _BASE_TAG.sub("", cleaned)
    return _META_TAG.sub(_kept_meta, cleaned)


def _kept_meta(match: re.Match[str]) -> str:
    if _META_DROPPED.search(match.group(0)):
        return ""
    return match.group(0)


def _merge_page(markup: str, head: str, header: str) -> str:
    """Put our head and header block into the email's own HTML document."""
    page = _DOCTYPE.sub("", markup, count=1)
    head_match = _HEAD_OPEN.search(page)
    if head_match is not None:
        page = page[: head_match.end()] + head + page[head_match.end() :]
    else:
        html_match = _HTML_OPEN.search(page)
        if html_match is not None:
            position = html_match.end()
            page = page[:position] + f"<head>{head}</head>" + page[position:]
        else:
            page = f"<head>{head}</head>" + page
    body_match = _BODY_OPEN.search(page)
    if body_match is not None:
        position = body_match.end()
    else:
        close_match = _HEAD_CLOSE.search(page)
        position = close_match.end() if close_match is not None else 0
    page = page[:position] + header + page[position:]
    return "<!DOCTYPE html>\n" + page + "\n"


def _head_markup(subject: str, *, remote_content: bool) -> str:
    remote = " https: http:" if remote_content else ""
    policy = (
        f"default-src 'none'; img-src data:{remote}; style-src 'unsafe-inline'"
        f"{remote}; font-src data:{remote}"
    )
    return (
        '<meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{html.escape(subject or '(no subject)')}</title>"
        f"<style>{_HEADER_STYLE}</style>"
    )


def _header_block(
    subject: str,
    headers: Sequence[tuple[str, str]],
    attachments: Sequence[AttachmentInfo],
    attachment_links: Sequence[str | None],
) -> str:
    rows: list[str] = []
    for name, value in headers:
        if not value:
            continue
        rows.append(
            f"<tr><th>{html.escape(name)}</th><td>{html.escape(value)}</td></tr>"
        )
    if attachments:
        items: list[str] = []
        for index, attachment in enumerate(attachments):
            link = None
            if index < len(attachment_links):
                link = attachment_links[index]
            items.append(f"<li>{_attachment_item(attachment, link)}</li>")
        rows.append(f"<tr><th>Attachments</th><td><ul>{''.join(items)}</ul></td></tr>")
    title = html.escape(subject.strip() or "(no subject)")
    return (
        f'<div id="maildepot-header"><span class="md-subject">{title}</span>'
        f"<table>{''.join(rows)}</table></div>"
    )


def _attachment_item(attachment: AttachmentInfo, link: str | None) -> str:
    name = html.escape(attachment.filename or "(unnamed)")
    size = _size(len(attachment.data))
    if link is None:
        return f"{name} ({size})"
    href = html.escape(urllib.parse.quote(link.replace(os.sep, "/")), quote=True)
    return f'<a href="{href}">{name}</a> ({size})'


def _text_markup(text: str) -> str:
    escaped = html.escape(text.rstrip("\n"))
    linked = _URL.sub(r'<a href="\1">\1</a>', escaped)
    return f'<div class="maildepot-text">{linked}</div>'


def _trailing_images(urls: Sequence[str]) -> str:
    if not urls:
        return ""
    images = "".join(f'<img src="{url}" alt="">' for url in urls)
    return f'<div class="maildepot-images">{images}</div>'


def _size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size} B"
