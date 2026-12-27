"""Write an email as a PDF of its text, without a browser."""

from __future__ import annotations

import io
import logging
import os
from collections.abc import Iterable
from collections.abc import Sequence
from email.message import Message
from pathlib import Path
from typing import TYPE_CHECKING

from maildepot._exceptions import ExportError
from maildepot._export.render import MessageBody
from maildepot._messages.text import AttachmentInfo
from maildepot._messages.text import html_to_text
from maildepot._search.message import FoundMessage

if TYPE_CHECKING:
    from fpdf import FPDF

from maildepot._export.documents import attachment_line
from maildepot._export.documents import header_lines

__all__ = [
    "find_pdf_font",
    "join_pdfs",
    "require_fpdf",
    "require_pdfium",
    "require_pypdf",
    "text_pdf",
]

logger = logging.getLogger(__name__)

_MM_PER_PIXEL = 25.4 / 96
# Fonts with Turkish, Cyrillic and Greek letters, looked for in this order.
_PDF_FONT_CANDIDATES = (
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/calibri.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
)


def find_pdf_font() -> str | None:
    """Return a TrueType font that has Turkish and Cyrillic letters, if found."""
    windows = os.environ.get("WINDIR")
    candidates: list[str] = []
    if windows:
        candidates.append(str(Path(windows) / "Fonts" / "arial.ttf"))
    candidates.extend(_PDF_FONT_CANDIDATES)
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


def text_pdf(
    found: FoundMessage,
    body: MessageBody,
    attachments: Sequence[AttachmentInfo],
    font: str,
) -> bytes:
    """Return a PDF of the headers and the body as text, its images below."""
    from fpdf import FPDF  # The optional `pdf` extra.

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_font("body", "", font)
    pdf.add_page()
    pdf.set_font("body", size=14)
    _pdf_paragraph(pdf, 7, found.subject.strip() or "(no subject)")
    pdf.ln(2)
    pdf.set_font("body", size=9)
    for name, value in header_lines(found):
        _pdf_paragraph(pdf, 5, f"{name}: {value}")
    if attachments:
        _pdf_paragraph(pdf, 5, "Attachments:")
        for attachment in attachments:
            _pdf_paragraph(pdf, 5, f"  - {attachment_line(attachment)}")
    pdf.ln(3)
    pdf.set_font("body", size=10)
    text = body.text
    if body.markup is not None:
        text = html_to_text(body.markup)
    _pdf_paragraph(pdf, 5, text)
    for part in body.shown:
        _pdf_image(pdf, part)
    return bytes(pdf.output())


def _pdf_image(pdf: FPDF, part: Message) -> None:
    """Draw an image of the body at its size, at most the width of the page."""
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes) or not payload:
        return
    try:
        from PIL import Image  # Installed with fpdf2.

        with Image.open(io.BytesIO(payload)) as picture:
            width = picture.width * _MM_PER_PIXEL
            pdf.ln(3)
            pdf.image(picture, w=min(pdf.epw, width))
    except Exception as exc:  # Pillow and fpdf2 raise many kinds of errors.
        logger.debug("image not drawn: %s", exc)


def _pdf_paragraph(pdf: FPDF, line_height: float, text: str) -> None:
    """Write wrapped text over the full width and move below it."""
    from fpdf.enums import XPos
    from fpdf.enums import YPos

    pdf.multi_cell(
        0, line_height, _printable(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT
    )


def _printable(text: str) -> str:
    """Return text without characters a PDF font cannot draw, such as emoji."""
    kept: list[str] = []
    for character in text.replace("\t", "    "):
        if character == "\n" or (ord(character) >= 32 and ord(character) < 0x10000):
            kept.append(character)
    return "".join(kept)


def require_fpdf() -> None:
    try:
        import fpdf  # noqa: F401
    except ImportError as exc:
        raise ExportError(
            "PDF export needs the fpdf2 package: pip install maildepot[pdf]"
        ) from exc


def require_pdfium() -> None:
    try:
        import pypdfium2  # noqa: F401
    except ImportError as exc:
        raise ExportError(
            "PNG pictures without a browser need pypdfium2: pip install"
            " maildepot[xhtml2pdf], or use --renderer browser"
        ) from exc


def require_pypdf() -> None:
    """Raise `ExportError` unless PDF files can be joined."""
    try:
        import pypdf  # noqa: F401
    except ImportError as exc:
        raise ExportError(
            "one PDF of all emails needs the pypdf package: pip install"
            " maildepot[pdf]"
        ) from exc


def join_pdfs(parts: Iterable[tuple[str, Path]], target: Path) -> None:
    """Write PDF files into one, each with its title as a bookmark."""
    from pypdf import PdfWriter  # In the extras that make PDF files.

    with PdfWriter() as writer:
        for title, path in parts:
            writer.append(path, outline_item=title, import_outline=False)
        # Every email brings the same fonts.
        writer.compress_identical_objects(remove_unreferenced=False)
        writer.write(target)
