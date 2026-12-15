"""Coordinate-aware PDFium layout and financial table recovery (WP5).

Reconstructs visually separated page regions (two-column layouts, side-by-side
tables, vertically adjacent note tables) directly from verified PDFs using
PDFium character/word coordinates while preserving bounding boxes and original
PDF SHA-256 verification.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

_NUM_TOKEN_RE = re.compile(
    r"^(?:[$€£])?\s*(?:\(\s*[$€£]?\s*\d[\d,]*(?:\.\d+)?\s*\)|[−-]?\d[\d,]*(?:\.\d+)?|[–—-])\s*%?$"
)


@dataclass(frozen=True)
class PdfWord:
    """Single word with PDF coordinate bounding box (origin bottom-left, in points)."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def y_mid(self) -> float:
        return (self.y0 + self.y1) / 2.0


@dataclass(frozen=True)
class VisualLine:
    """One horizontally clustered line within a single page region."""

    text: str
    words: tuple[PdfWord, ...]
    x0: float
    y0: float
    x1: float
    y1: float
    region_index: int = 0

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (round(self.x0, 2), round(self.y0, 2), round(self.x1, 2), round(self.y1, 2))


@dataclass(frozen=True)
class LayoutRegion:
    """Visually coherent vertical/column region on a physical PDF page."""

    region_index: int
    x0: float
    x1: float
    lines: tuple[VisualLine, ...]

    @property
    def text(self) -> str:
        return "\n".join(ln.text for ln in self.lines)


@dataclass(frozen=True)
class ReconstructedTableRow:
    """Structured row recovered from a coordinate-aware financial table."""

    row_index: int
    label: str
    values: tuple[str, ...]
    raw_line: str
    bbox: tuple[float, float, float, float]


@dataclass(frozen=True)
class ReconstructedTable:
    """Self-contained financial table isolated from adjacent page content."""

    table_index: int
    region_index: int
    title: str
    header_lines: tuple[str, ...]
    rows: tuple[ReconstructedTableRow, ...]
    raw_text: str


def verify_pdf_sha256(pdf_path: Path, expected_sha256: str | None) -> bool:
    if not pdf_path.is_file():
        return False
    if not expected_sha256:
        return True
    with pdf_path.open("rb") as stream:
        actual = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
    norm_exp = expected_sha256 if expected_sha256.startswith("sha256:") else f"sha256:{expected_sha256}"
    return actual.casefold() == norm_exp.casefold()


def extract_page_words(
    pdf_path: Path,
    page_0based: int,
    *,
    expected_sha256: str | None = None,
) -> tuple[list[PdfWord], float, float]:
    """Extract all visible words and bounding boxes from one PDF page via PDFium."""
    if not verify_pdf_sha256(pdf_path, expected_sha256):
        return [], 0.0, 0.0
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return [], 0.0, 0.0

    try:
        with pdfium.PdfDocument(str(pdf_path)) as pdf:
            if page_0based < 0 or page_0based >= len(pdf):
                return [], 0.0, 0.0
            page = pdf[page_0based]
            width, height = float(page.get_width()), float(page.get_height())
            textpage = page.get_textpage()
            n_chars = textpage.count_chars()
            if n_chars <= 0:
                return [], width, height
            full_text = textpage.get_text_range(0, n_chars) or ""
            words: list[PdfWord] = []
            buf: list[str] = []
            wx0 = wy0 = 1e9
            wx1 = wy1 = -1e9
            prev_x1: float | None = None
            prev_y: float | None = None

            def _flush() -> None:
                nonlocal buf, wx0, wy0, wx1, wy1
                if buf and wx1 > wx0:
                    tok = "".join(buf).strip()
                    if tok:
                        words.append(PdfWord(tok, wx0, wy0, wx1, wy1))
                buf = []
                wx0 = wy0 = 1e9
                wx1 = wy1 = -1e9

            limit = min(n_chars, len(full_text))
            for i in range(limit):
                ch = full_text[i]
                if ch.isspace() or ord(ch) < 32:
                    _flush()
                    prev_x1 = None
                    prev_y = None
                    continue
                try:
                    left, bottom, right, top = textpage.get_charbox(i)
                except Exception:
                    continue
                if right <= left and top <= bottom:
                    continue
                y_mid = (bottom + top) / 2.0
                # Start new word if jumped vertically or wide horizontal gap (> 2.2pt)
                if prev_y is not None and (abs(y_mid - prev_y) > 4.0 or (prev_x1 is not None and left - prev_x1 > 2.2)):
                    _flush()
                buf.append(ch)
                wx0 = min(wx0, float(left))
                wy0 = min(wy0, float(bottom))
                wx1 = max(wx1, float(right))
                wy1 = max(wy1, float(top))
                prev_x1 = float(right)
                prev_y = y_mid
            _flush()
            return words, width, height
    except (OSError, RuntimeError, ValueError):
        return [], 0.0, 0.0


def _detect_vertical_gutter(words: Sequence[PdfWord], page_width: float) -> float | None:
    """Detect a clear two-column vertical gutter near the page center (38%..62% width)."""
    if len(words) < 30 or page_width < 300.0:
        return None
    # Count how many words cross each 2-pt vertical slice in [0.38*W, 0.62*W]
    lo = int(page_width * 0.38)
    hi = int(page_width * 0.62)
    best_x: float | None = None
    best_cross = 10**9
    for x in range(lo, hi, 2):
        cross = sum(1 for w in words if w.x0 < x < w.x1)
        if cross < best_cross:
            best_cross = cross
            best_x = float(x)
    if best_x is None:
        return None
    # Validate genuine two-column balance AND very few crossing spans
    left_words = [w for w in words if w.x1 <= best_x + 2.0]
    right_words = [w for w in words if w.x0 >= best_x - 2.0]
    if len(left_words) < 15 or len(right_words) < 15:
        return None
    # Check how many distinct visual lines have words on BOTH sides with a wide central gap
    # vs crossing the gutter directly.
    if best_cross > max(2, int(len(words) * 0.015)):
        return None
    # Distinguish a real two-column page from a single wide financial statement table!
    # In a single wide financial statement, the left side is mostly prose labels and the right side
    # is almost exclusively numbers/years (e.g. >75% numeric tokens). In a two-column note page,
    # BOTH columns contain substantial non-numeric prose words!
    right_non_num = sum(1 for w in right_words if not _NUM_TOKEN_RE.match(w.text) and w.text not in {"$", "€", "£", "%"})
    left_non_num = sum(1 for w in left_words if not _NUM_TOKEN_RE.match(w.text) and w.text not in {"$", "€", "£", "%"})
    if right_non_num < 12 or left_non_num < 12:
        return None
    if right_non_num / max(1, len(right_words)) < 0.25:
        return None
    return best_x


def cluster_words_to_lines(
    words: Sequence[PdfWord],
    *,
    region_index: int = 0,
    y_tolerance: float = 3.2,
) -> tuple[VisualLine, ...]:
    """Cluster words into top-to-bottom visual lines preserving horizontal gaps."""
    if not words:
        return ()
    # PDF y-axis grows upward, so top of page has largest y_mid
    ordered = sorted(words, key=lambda w: (-w.y_mid, w.x0))
    groups: list[list[PdfWord]] = []
    for w in ordered:
        placed = False
        for grp in groups:
            ref_y = sum(item.y_mid for item in grp) / len(grp)
            if abs(w.y_mid - ref_y) <= y_tolerance:
                grp.append(w)
                placed = True
                break
        if not placed:
            groups.append([w])
    # Sort groups strictly top-to-bottom by average y_mid
    groups.sort(key=lambda g: -(sum(w.y_mid for w in g) / len(g)))
    lines: list[VisualLine] = []
    for grp in groups:
        grp.sort(key=lambda w: w.x0)
        parts: list[str] = []
        for idx, w in enumerate(grp):
            if idx > 0:
                gap = w.x0 - grp[idx - 1].x1
                if gap >= 12.0:
                    parts.append("   ")
                else:
                    parts.append(" ")
            parts.append(w.text)
        text = "".join(parts).strip()
        # Clean common PDFium split artifacts around currency symbols and thousands commas
        text = re.sub(r"([$€£])\s+(?=\d|\()", r"\1", text)
        text = re.sub(r"(\d)\s+,\s*(\d{3}\b)", r"\1,\2", text)
        text = re.sub(r"\s+,", ",", text)
        if not text:
            continue
        lines.append(
            VisualLine(
                text=text,
                words=tuple(grp),
                x0=min(w.x0 for w in grp),
                y0=min(w.y0 for w in grp),
                x1=max(w.x1 for w in grp),
                y1=max(w.y1 for w in grp),
                region_index=region_index,
            )
        )
    return tuple(lines)


def reconstruct_page_layout_blocks(
    pdf_path: Path,
    page_0based: int,
    *,
    expected_sha256: str | None = None,
) -> tuple[LayoutRegion, ...]:
    """Reconstruct visually separated layout regions (single-column or two-column) from a PDF page."""
    words, width, _height = extract_page_words(pdf_path, page_0based, expected_sha256=expected_sha256)
    if not words:
        return ()
    gutter = _detect_vertical_gutter(words, width)
    if gutter is None:
        lines = cluster_words_to_lines(words, region_index=0)
        if not lines:
            return ()
        return (
            LayoutRegion(
                region_index=0,
                x0=min(ln.x0 for ln in lines),
                x1=max(ln.x1 for ln in lines),
                lines=lines,
            ),
        )
    left_words = [w for w in words if (w.x0 + w.x1) / 2.0 < gutter]
    right_words = [w for w in words if (w.x0 + w.x1) / 2.0 >= gutter]
    regions: list[LayoutRegion] = []
    for r_idx, bucket in enumerate((left_words, right_words)):
        lines = cluster_words_to_lines(bucket, region_index=r_idx)
        if lines:
            regions.append(
                LayoutRegion(
                    region_index=r_idx,
                    x0=min(ln.x0 for ln in lines),
                    x1=max(ln.x1 for ln in lines),
                    lines=lines,
                )
            )
    return tuple(regions)


def reconstruct_clean_page_text(
    pdf_path: Path,
    page_0based: int,
    *,
    expected_sha256: str | None = None,
) -> str | None:
    """Return layout-reconstructed page text where side-by-side columns are never interleaved."""
    regions = reconstruct_page_layout_blocks(pdf_path, page_0based, expected_sha256=expected_sha256)
    if not regions:
        return None
    joined = "\n\n".join(r.text for r in regions if r.text.strip())
    return joined if joined.strip() else None


_ROW_VAL_RE = re.compile(
    r"(?:[$€£]\s*)?(?:\(\s*[$€£]?\s*\d[\d,]*(?:\.\d+)?\s*\)|[−-]?\d[\d,]*(?:\.\d+)?(?:\s*%)?|[–—-](?=\s|$))"
)


def extract_layout_tables(
    pdf_path: Path,
    page_0based: int,
    *,
    expected_sha256: str | None = None,
) -> tuple[ReconstructedTable, ...]:
    """Isolate independent financial tables from each visual region on a physical PDF page."""
    regions = reconstruct_page_layout_blocks(pdf_path, page_0based, expected_sha256=expected_sha256)
    tables: list[ReconstructedTable] = []
    t_idx = 0
    for region in regions:
        cur_headers: list[str] = []
        cur_rows: list[ReconstructedTableRow] = []
        cur_title = ""
        prev_prose: list[str] = []

        def _flush_table() -> None:
            nonlocal t_idx, cur_headers, cur_rows, cur_title
            if len(cur_rows) >= 2:
                raw_lines = [*cur_headers, *(r.raw_line for r in cur_rows)]
                tables.append(
                    ReconstructedTable(
                        table_index=t_idx,
                        region_index=region.region_index,
                        title=cur_title or (cur_headers[0] if cur_headers else "Financial Table"),
                        header_lines=tuple(cur_headers),
                        rows=tuple(cur_rows),
                        raw_text="\n".join(raw_lines),
                    )
                )
                t_idx += 1
            cur_headers = []
            cur_rows = []
            cur_title = ""

        for ln in region.lines:
            txt = ln.text.strip()
            # Split row label vs trailing numeric columns
            tokens = re.split(r"\s{2,}", txt)
            # Check if the line has at least one clear numeric value column on the right
            val_matches = list(_ROW_VAL_RE.finditer(txt))
            is_year_header = bool(
                re.search(r"\b(?:19|20)\d{2}\b", txt)
                and not re.search(r"[$€£]\s*\d|,\d{3}", txt)
                and len(txt) < 110
            )
            is_unit_or_header = bool(
                re.search(r"\b(?:dollars?\s+in\s+(?:thousands|millions|billions)|in\s+(?:thousands|millions|billions)|at\s+december|years?\s+ended|as\s+of)\b", txt, re.I)
                and len(txt) < 110
            )
            has_numeric_cells = bool(
                val_matches
                and not is_year_header
                and len(txt) < 160
                and (
                    len(tokens) >= 2
                    or re.search(r"^[A-Za-z][A-Za-z0-9 &/,()'’.-]{1,80}\s+(?:[$€£]\s*)?(?:\(\s*\d|\d[\d,]*(?:\.\d+)?)", txt)
                )
            )
            # Reject narrative sentences (long prose ending in a period with >12 alpha words)
            alpha_words = re.findall(r"\b[A-Za-z]{2,}\b", txt)
            if len(alpha_words) > 13 and txt.endswith("."):
                has_numeric_cells = False

            if has_numeric_cells:
                if not cur_rows and not cur_headers and prev_prose:
                    cur_headers = prev_prose[-3:]
                    cur_title = cur_headers[0]
                # Extract label before first numeric column token
                m_split = re.search(
                    r"\s+(?:[$€£]\s*)?(?:\(\s*[$€£]?\s*\d[\d,]*(?:\.\d+)?\s*\)|[−-]?\d[\d,]*(?:\.\d+)?(?:\s*%)?)(?:\s+|$)",
                    txt,
                )
                if m_split:
                    lbl = txt[: m_split.start()].strip(" .:")
                    val_part = txt[m_split.start() :].strip()
                    vals = tuple(
                        v.group(0).strip()
                        for v in _ROW_VAL_RE.finditer(val_part)
                        if v.group(0).strip() not in {"-", "–", "—"} or len(val_part) < 40
                    )
                    if lbl and vals:
                        cur_rows.append(
                            ReconstructedTableRow(
                                row_index=len(cur_rows),
                                label=lbl,
                                values=vals,
                                raw_line=txt,
                                bbox=ln.bbox,
                            )
                        )
                        continue
            if is_year_header or is_unit_or_header:
                if cur_rows:
                    _flush_table()
                cur_headers.append(txt)
                if not cur_title:
                    cur_title = prev_prose[-1] if prev_prose else txt
                prev_prose.append(txt)
            else:
                if cur_rows and len(alpha_words) > 10:
                    _flush_table()
                prev_prose.append(txt)
                if len(prev_prose) > 6:
                    prev_prose = prev_prose[-6:]
        _flush_table()
    return tuple(tables)
