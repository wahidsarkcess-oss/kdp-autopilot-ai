"""Pictures and text of the finished PDF pages, read with PDFium (the PDF engine in the Chrome browser).

What the owner looks at before approving must be the file that is uploaded, not the app's own preview drawing, so
the pages are drawn from the PDF itself. PDFium is not safe to use from two threads at once and Streamlit runs each
browser tab in its own thread, so every call holds one lock and closes the file before letting go.
"""

from __future__ import annotations

import io
import threading
from collections.abc import Iterable
from pathlib import Path

from PIL import Image

_LOCK = threading.Lock()
MAX_WIDTH_PX = 1600


class PageImageError(ValueError):
    """The PDF could not be opened or drawn (shown to the owner as is)."""


def _open(path: Path):
    import pypdfium2 as pdfium  # imported here: only the page check and the page viewer need it

    try:
        return pdfium.PdfDocument(str(path))
    except (pdfium.PdfiumError, FileNotFoundError, OSError) as exc:
        raise PageImageError("The PDF could not be opened. Make the files again.") from exc


def page_texts(path: Path) -> list[str]:
    """The text of every page, line by line."""
    with _LOCK:
        doc = _open(path)
        try:
            out = []
            for index in range(len(doc)):
                page = doc[index]
                text = page.get_textpage()
                out.append(text.get_text_range().replace("\r\n", "\n"))
                text.close()
                page.close()
            return out
        finally:
            doc.close()


def page_pictures(path: Path, pages: Iterable[int], width_px: int = 420) -> dict[int, bytes]:
    """JPEG pictures of these pages (1 is the first), each ``width_px`` wide. Pages the PDF doesn't have are left
    out. Only the pages asked for are drawn, one at a time, so a long book needs little memory."""
    width_px = max(40, min(int(width_px), MAX_WIDTH_PX))
    out: dict[int, bytes] = {}
    with _LOCK:
        doc = _open(path)
        try:
            for number in pages:
                if not 1 <= number <= len(doc):
                    continue
                page = doc[number - 1]
                bitmap = page.render(scale=width_px / page.get_width())
                buffer = io.BytesIO()
                bitmap.to_pil().convert("RGB").save(buffer, "JPEG", quality=82)
                out[number] = buffer.getvalue()
                bitmap.close()
                page.close()
            return out
        finally:
            doc.close()


def picture_of(pdf: bytes, width_px: int, page: int = 1) -> Image.Image:
    """One page of a PDF held in memory as a picture of exactly this width (for covers and previews the app draws)."""
    import pypdfium2 as pdfium

    with _LOCK:
        doc = pdfium.PdfDocument(pdf)
        try:
            sheet = doc[page - 1]
            bitmap = sheet.render(scale=(width_px - 0.01) / sheet.get_width())
            image = bitmap.to_pil().convert("RGB")
            bitmap.close()
            sheet.close()
        finally:
            doc.close()
    return image
