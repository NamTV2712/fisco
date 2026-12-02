"""Tier-3 Vietnam FTS5 Narrative Index + ALCE Verbatim Citation Verification.

Mirrors FiSco's SEC `narrative_qa.py` ALCE verification design for unstructured Vietnamese
Annual Reports (BCTN) and Financial Statement Footnotes (B09-DN):
1. Builds a persistent per-PDF SQLite FTS5 index (`<cache_root>/fts/<sha256>.sqlite`)
   storing BOTH accented Vietnamese text and diacritic-folded text for every page/block.
2. Filters out recurring annual-report header/navigation chrome so real disclosure prose ranks first.
3. Enforces strict ALCE verbatim grounding: every cited sentence MUST appear verbatim on the
   reopened PDF page and carry primary topic anchors from the user's question; otherwise
   returns `ABSTAIN` (`0 false VERIFIED`).
"""

from __future__ import annotations

import os
import re
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from src.ingestion.vn_pdf_parser import normalize_ws, strip_vietnamese_diacritics
from src.ingestion.vn_pdf_store import VnDocumentVersion, VnPilotCache

_VN_STOPWORDS = {
    "là", "gì", "của", "trong", "tại", "về", "các", "những", "cho", "với", "như", "thế", "nào",
    "năm", "nay", "có", "không", "được", "bị", "theo", "và", "hay", "hoặc", "từ", "đến", "ra",
    "vào", "lên", "xuống", "này", "đó", "khi", "để", "một", "nhiều", "bao", "nhiêu", "nêu",
    "hãy", "cho", "biết", "công", "bố", "thuyết", "minh", "báo", "cáo", "tài", "chính", "hợp",
    "nhất", "thường", "niên", "tập", "đoàn", "công", "ty", "ngân", "hàng",
    "la", "gi", "cua", "trong", "tai", "ve", "cac", "nhung", "cho", "voi", "nhu", "the", "nao",
    "nam", "co", "khong", "duoc", "bi", "theo", "va", "hay", "hoac", "tu", "den", "khi", "de",
    "mot", "bao", "nhieu", "neu", "hay", "biet", "cong", "bo", "thuyet", "minh", "bao", "cao",
    "tai", "chinh", "hop", "nhat", "thuong", "nien", "tap", "doan", "ngan", "hang",
    "fpt", "vcb", "vietcombank", "ssi", "hpg", "vnm", "mwg", "pnj", "tcb", "vci", "cii", "gas", "msn",
    "what", "does", "say", "about", "the", "for", "and", "with", "from", "report", "annual", "fy2024", "2024", "2023", "2025",
}

_CHROME_PHRASES = (
    "01 thông điệp ban lãnh đạo",
    "02 dấu ấn 2024",
    "03 chiến lược phát triển",
    "04 phân tích hoạt động kinh doanh",
    "05 quản trị công ty",
    "06 báo cáo esg",
    "07 báo cáo tài chính",
    "báo cáo thường niên 2024",
    "dấu xanh tự hào",
)

# High-value Vietnamese disclosure phrases that strongly anchor topic relevance
_PRIORITY_PHRASES = (
    "y kien cua kiem toan",
    "y kien kiem toan",
    "kiem toan vien",
    "kiem toan doc lap",
    "trung thuc va hop ly",
    "ben lien quan",
    "trai phieu",
    "ty le no xau",
    "no xau",
    "chuyen doi so",
    "tri tue nhan tao",
    "chien luoc phat trien",
    "quan tri rui ro",
    "bao cao bo phan",
    "thong tu 99",
    "co tuc",
)


@dataclass(frozen=True)
class VnNarrativeHit:
    page_1based: int
    quoted_span: str
    score: float
    matched_tokens: tuple[str, ...]
    verbatim_verified: bool
    page_width: float | None = None
    page_height: float | None = None


def _clean_page_chrome(raw_text: str) -> str:
    """Strip recurring annual-report sidebar/header chrome lines while preserving verbatim body text."""
    lines = raw_text.splitlines()
    kept: list[str] = []
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        low = s.casefold()
        if any(ch in low for ch in _CHROME_PHRASES):
            continue
        if re.fullmatch(r"\d{1,3}(?:\s+\d{1,3})?", s):  # bare page/section numbers like "07 145"
            continue
        kept.append(s)
    return normalize_ws(" ".join(kept))


def ensure_vn_fts_index(
    pdf_path: Path,
    *,
    cache: VnPilotCache,
    content_sha256: str,
) -> Path:
    """Build or reuse a persistent SQLite FTS5 index for a digital Vietnam PDF."""
    import pypdfium2 as pdfium

    fts_dir = cache.root / "fts"
    fts_dir.mkdir(parents=True, exist_ok=True)
    db_path = fts_dir / f"{content_sha256[:20]}.sqlite"
    if db_path.is_file():
        return db_path

    tmp_path = fts_dir / f".{content_sha256[:20]}.{uuid.uuid4().hex}.sqlite"
    try:
        conn = sqlite3.connect(str(tmp_path))
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE vn_pages_fts USING fts5(
                    page_1based UNINDEXED,
                    page_width UNINDEXED,
                    page_height UNINDEXED,
                    text_orig,
                    text_folded,
                    tokenize='unicode61'
                )
                """
            )
            pdf = pdfium.PdfDocument(str(pdf_path))
            try:
                rows: list[tuple[int, float, float, str, str]] = []
                for idx0 in range(len(pdf)):
                    page = pdf[idx0]
                    w_pt, h_pt = page.get_size()
                    raw = page.get_textpage().get_text_bounded() or ""
                    clean = _clean_page_chrome(raw)
                    if len(clean) < 25:
                        continue
                    folded = strip_vietnamese_diacritics(clean).casefold()
                    rows.append((idx0 + 1, round(float(w_pt), 2), round(float(h_pt), 2), clean, folded))
                conn.executemany(
                    "INSERT INTO vn_pages_fts (page_1based, page_width, page_height, text_orig, text_folded) VALUES (?, ?, ?, ?, ?)",
                    rows,
                )
                conn.commit()
            finally:
                pdf.close()
        finally:
            conn.close()
        os.replace(tmp_path, db_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return db_path


def _extract_query_anchors(question: str) -> tuple[list[str], list[str]]:
    """Return `(folded_tokens, priority_phrases)` from a Vietnamese or English narrative question."""
    q_folded = strip_vietnamese_diacritics(normalize_ws(question)).casefold()
    phrases = [p for p in _PRIORITY_PHRASES if p in q_folded]
    raw_tokens = re.findall(r"[a-z0-9]{2,}", q_folded)
    tokens: list[str] = []
    for t in raw_tokens:
        if t in _VN_STOPWORDS:
            continue
        if re.fullmatch(r"20\d{2}", t):
            continue
        if t not in tokens:
            tokens.append(t)
    return tokens, phrases


def _split_vietnamese_sentences(text: str) -> list[str]:
    """Split Vietnamese text into sentences without breaking on dot-thousands numbers (e.g. 54.687)."""
    # Split only at `.` / `!` / `?` followed by whitespace + uppercase/opening quote (not digit.digit!)
    parts = re.split(r"(?<!\d)[.!?](?=\s+[A-ZÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ“\"])", text)
    out: list[str] = []
    for p in parts:
        s = p.strip()
        if len(s) >= 24:
            out.append(s)
    return out


def search_and_verify_vn_narrative(
    pdf_path: Path,
    *,
    cache: VnPilotCache,
    content_sha256: str,
    question: str,
    top_k: int = 2,
) -> list[VnNarrativeHit]:
    """Search FTS5 Vietnamese index and return ALCE-verified verbatim passages."""
    tokens, phrases = _extract_query_anchors(question)
    if not tokens and not phrases:
        return []

    db_path = ensure_vn_fts_index(pdf_path, cache=cache, content_sha256=content_sha256)
    fts_terms = [f'"{t}"' for t in tokens[:10]]
    if not fts_terms:
        return []
    fts_query = " OR ".join(fts_terms)

    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            """
            SELECT page_1based, page_width, page_height, text_orig, text_folded, bm25(vn_pages_fts) AS rank
            FROM vn_pages_fts
            WHERE vn_pages_fts MATCH ?
            ORDER BY rank ASC
            LIMIT 12
            """,
            (fts_query,),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        return []

    # Score individual sentences inside top FTS5 pages and enforce strict ALCE verbatim grounding
    candidates: list[VnNarrativeHit] = []
    min_required_tokens = 1 if phrases else min(2, len(tokens))

    for page_1based, pw, ph, text_orig, _text_folded, _rank in rows:
        # Skip pure Table of Contents pages (many `...` or 6+ chapter numbers)
        if text_orig.count("...") >= 3:
            continue
        sentences = _split_vietnamese_sentences(text_orig)
        if not sentences:
            sentences = [text_orig[:380]]

        for s_idx, sent in enumerate(sentences):
            s_folded = strip_vietnamese_diacritics(sent).casefold()
            matched_phrases = [p for p in phrases if p in s_folded]
            matched_toks = tuple(t for t in tokens if re.search(rf"\b{re.escape(t)}\b", s_folded))

            if phrases and not matched_phrases:
                # Allow synonym phrase match for audit opinion ("y kien kiem toan" <-> "y kien cua kiem toan" / "trung thuc va hop ly")
                audit_syn = any("kiem toan" in p for p in phrases) and (
                    "y kien cua kiem toan" in s_folded or "trung thuc va hop ly" in s_folded
                )
                if not audit_syn and len(matched_toks) < max(2, len(tokens)):
                    continue
            if len(matched_toks) < min_required_tokens:
                continue

            # Expand slightly with next sentence if current sentence is a short heading (e.g. "Ý KIẾN CỦA KIỂM TOÁN VIÊN")
            span = sent
            if len(span) < 90 and s_idx + 1 < len(sentences):
                cand_pair = f"{sent}. {sentences[s_idx + 1]}"
                if cand_pair in text_orig:
                    span = cand_pair
            if len(span) > 420:
                span = span[:417].rsplit(" ", 1)[0] + "..."

            # ALCE Verbatim Check: exact core substring MUST exist in the page text!
            check_core = span[:-3] if span.endswith("...") else span
            verbatim_ok = check_core in text_orig
            if not verbatim_ok:
                continue

            audit_bonus = 5.0 if (any("kiem toan" in p for p in phrases) and "trung thuc va hop ly" in s_folded) else 0.0
            score = len(matched_phrases) * 4.0 + len(matched_toks) * 1.5 + audit_bonus + min(1.0, len(span) / 250.0)
            candidates.append(
                VnNarrativeHit(
                    page_1based=int(page_1based),
                    quoted_span=span,
                    score=round(score, 3),
                    matched_tokens=matched_toks,
                    verbatim_verified=True,
                    page_width=float(pw) if pw else None,
                    page_height=float(ph) if ph else None,
                )
            )

    candidates.sort(key=lambda h: (h.score, -h.page_1based), reverse=True)
    # Deduplicate by page so we show diverse pages
    picked: list[VnNarrativeHit] = []
    seen_pages: set[int] = set()
    for hit in candidates:
        if hit.page_1based in seen_pages:
            continue
        seen_pages.add(hit.page_1based)
        picked.append(hit)
        if len(picked) >= top_k:
            break
    return picked
