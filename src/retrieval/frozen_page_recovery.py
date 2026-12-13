"""Bounded recovery of a filing cover from the original frozen PDF."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path


_START = "Securities registered pursuant to Section 12(b)"
_ENDS = ("Securities registered pursuant to Section 12(g)", "Indicate by check mark")


@dataclass(frozen=True)
class RecoveredCover:
    text: str
    bbox: tuple[float, float, float, float] | None
    method: str
    pdf_sha256: str


def _native_cover(path: Path, page_index: int, digest: str) -> RecoveredCover | None:
    import pypdfium2 as pdfium

    with pdfium.PdfDocument(str(path)) as pdf:
        page = pdf[page_index]
        textpage = page.get_textpage()
        begin = textpage.search(_START).get_next()
        if begin is None:
            return None
        ends = [stop for term in _ENDS if (stop := textpage.search(term, index=sum(begin)).get_next())]
        if not ends:
            return None
        end, length = min(ends)
        if not 0 < end - begin[0] <= 3200:
            return None
        rects = [textpage.get_rect(i) for i in range(textpage.count_rects(begin[0], end - begin[0]))]
        if not rects:
            return None
        height = page.get_height()
        bbox = (min(rect[0] for rect in rects), height - max(rect[3] for rect in rects),
                max(rect[2] for rect in rects), height - min(rect[1] for rect in rects))
        return RecoveredCover(textpage.get_text_range(begin[0], end + length - begin[0]), bbox, "pdfium_native", digest)


def _ocr_cover(path: Path, page_index: int, digest: str) -> RecoveredCover | None:
    from src.ingestion.vn_ocr_paddle import PaddleVnOcrEngine

    read = PaddleVnOcrEngine().read_page(path, page_1based=page_index + 1)
    start = next((box for box in read.boxes if _START.casefold() in box.text.casefold()), None)
    if start is None:
        return None
    stop = next((box for box in read.boxes if box.bbox_pdf[1] > start.bbox_pdf[3]
                 and any(value.casefold() in box.text.casefold() for value in _ENDS)), None)
    if stop is None:
        return None
    boxes = [box for box in read.boxes if start.bbox_pdf[1] <= box.bbox_pdf[1] < stop.bbox_pdf[1]]
    if len(boxes) < 3 or min(box.confidence for box in [*boxes, stop]) < 0.90:
        return None
    ordered = sorted(boxes, key=lambda box: (round(sum(box.bbox_pdf[1::2]) / 14), box.bbox_pdf[0]))
    bbox = (min(box.bbox_pdf[0] for box in boxes), min(box.bbox_pdf[1] for box in boxes),
            max(box.bbox_pdf[2] for box in boxes), max(box.bbox_pdf[3] for box in boxes))
    return RecoveredCover(" ".join(box.text for box in [*ordered, stop]), bbox, "paddle_cover_ocr", digest)


def _native_full_page(path: Path, page_index: int, digest: str) -> RecoveredCover | None:
    import pypdfium2 as pdfium

    with pdfium.PdfDocument(str(path)) as pdf:
        if page_index < 0 or page_index >= len(pdf):
            return None
        page = pdf[page_index]
        textpage = page.get_textpage()
        text = textpage.get_text_bounded() or ""
        if not text.strip():
            return None
        return RecoveredCover(text, None, "pdfium_native_page", digest)


def recover_full_page_text(path: Path, page_index: int, pdf_sha256: str) -> RecoveredCover | None:
    """Recover full native PDF text for a verified pinned PDF page before falling back to OCR."""
    if page_index < 0 or not path.is_file():
        return None
    try:
        with path.open("rb") as stream:
            actual = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != pdf_sha256:
            return None
        try:
            native = _native_full_page(path, page_index, actual)
            if native is not None:
                return native
        except ImportError:
            from pypdf import PdfReader

            with path.open("rb") as stream:
                reader = PdfReader(stream)
                if page_index >= len(reader.pages):
                    return None
                text = reader.pages[page_index].extract_text() or ""
            if text.strip():
                return RecoveredCover(text, None, "pypdf_plain", actual)
        if page_index == 0:
            return _ocr_cover(path, page_index, actual)
        return None
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


def recover_cover(path: Path, page_index: int, pdf_sha256: str) -> RecoveredCover | None:
    if page_index != 0 or not path.is_file():
        return None
    try:
        with path.open("rb") as stream:
            actual = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != pdf_sha256:
            return None
        try:
            native = _native_cover(path, page_index, actual)
        except ImportError:
            from pypdf import PdfReader

            with path.open("rb") as stream:
                text = PdfReader(stream).pages[page_index].extract_text()
            return RecoveredCover(text, None, "pypdf_plain", actual) if text else None
        return native or _ocr_cover(path, page_index, actual)
    except (ImportError, OSError, RuntimeError, ValueError):
        return None
