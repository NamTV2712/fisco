"""Select a quoted causal statement from one eligible Vietnamese filing (M4 dynamic term & scope reader)."""

from __future__ import annotations

from contextlib import closing
import re
import sqlite3
from typing import Sequence

from src.ingestion.vn_pdf_parser import strip_vietnamese_diacritics


_WHY = re.compile(
    r"\b(?:vi sao|tai sao|nguyen nhan|ly do|giai thich|dieu gi thuc day|do dau|yeu to nao|why|what drove|how did management explain)\b"
)
_CAUSE = re.compile(
    r"\b(?:nho|chu yeu do|la do|do anh huong|do tac dong|duoc thuc day boi|xuat phat tu|boi vi|driven by|due to|because)\b"
)
_REFERENCE = re.compile(r"^(?:(?:su |muc |da )?(?:tang truong|suy giam|gia tang|bien dong)|thanh cong|ket qua|dieu) (?:tren |nay)\b")

# Versioned financial metric alias registry (folded VI + EN) derived from VAS/Banking/Securities definitions.
VN_METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "revenue": ("doanh thu thuan", "doanh thu", "net revenue", "revenue", "sales"),
    "gross_profit": ("loi nhuan gop", "bien loi nhuan gop", "bien lai gop", "gross margin", "gross profit"),
    "net_income": ("loi nhuan sau thue", "lnst", "loi nhuan rong", "loi nhuan truoc thue", "loi nhuan", "net income", "net profit"),
    "net_interest_income": ("thu nhap lai thuan", "net interest income", "nii"),
    "operating_expenses": ("chi phi hoat dong", "ty le cir", "cir", "chi phi", "operating expense"),
    "inventory": ("hang ton kho", "ton kho", "inventory"),
    "cash_flow": ("dong tien", "luu chuyen tien", "cash flow"),
    "margin": ("bien lai", "bien loi nhuan", "margin"),
    "equity": ("von chu so huu", "equity"),
    "interest_rate": ("lai suat", "interest rate"),
    "attrition": ("nghi viec", "ty le nghi viec", "nhan su", "attrition"),
    "npl": ("no xau", "ty le no xau", "du phong rui ro tin dung"),
}

# Common domain/geography/segment phrases that can be matched dynamically from question OR filing headings.
_KNOWN_SEGMENT_OR_GEO_RE = re.compile(
    r"\b(?:thi truong my|chau a thai binh duong|nhat ban|chau au|trong nuoc|nuoc ngoai|"
    r"trung tam du lieu|cloud|made by fpt|vien thong|giao duc|bat dong san|bds|"
    r"ban le|tieu dung|wincommerce|masan consumer|khai khoang|khi kho|lpg|lng|phot pho|"
    r"dich vu tin dung|tin dung|huy dong von)\b"
)
_STOPWORDS = frozenset({
    "vi", "sao", "tai", "nguyen", "nhan", "ly", "do", "giai", "thich", "dieu", "gi", "thuc", "day",
    "cua", "trong", "nam", "va", "la", "bao", "nhieu", "nhu", "the", "nao", "tu", "sang", "den",
    "hop", "nhat", "rieng", "toan", "tap", "doan", "doanh", "nghiep", "cong", "ty", "bao", "cao",
    "thuong", "nien", "tai", "chinh", "thay", "doi", "tang", "giam", "bien", "dong", "co", "khong",
    "mang", "phan", "khuc", "thi", "truong", "theo", "nam", "quy", "why", "what", "drove", "how",
    "did", "management", "explain", "from", "to", "in", "of", "the", "and", "for", "consolidated",
    "change", "changed", "increase", "decreased", "much", "it",
})
_SCOPE_MARKERS = frozenset({"trong nuoc", "nuoc ngoai", "lai suat"})


def _fold(text: str) -> str:
    return strip_vietnamese_diacritics(text).casefold()


def asks_for_cause(question: str) -> bool:
    return bool(_WHY.search(_fold(question)))


def _extract_filing_heading_phrases(chunks: Sequence) -> set[str]:
    """Derive short section-heading phrases dynamically from the indexed filing chunks."""
    phrases: set[str] = set()
    for ch in chunks:
        for raw_line in (getattr(ch, "text_orig", "") or "").splitlines()[:4]:
            line = " ".join(raw_line.split())
            if 4 <= len(line) <= 64 and len(line.split()) <= 8:
                folded = _fold(line)
                if not re.search(r"\d{4,}", folded):
                    phrases.add(folded)
    return phrases


def extract_dynamic_vn_terms(question: str, chunks: Sequence = ()) -> tuple[list[str], list[str], bool]:
    """Derive required metric aliases, entity/segment terms, and segment-scope flag dynamically.

    Returns `(search_terms, strict_subject_terms, asks_segment_or_market)`.
    Replaces the legacy fixed `_TOPICS` allowlist with request- and filing-derived terms.
    """
    query = _fold(question)
    metric_hits: list[str] = []
    for aliases in VN_METRIC_ALIASES.values():
        # Pick the longest matching alias for each requested metric family
        for alias in sorted(aliases, key=len, reverse=True):
            if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", query):
                if alias not in metric_hits:
                    metric_hits.append(alias)
                break

    geo_or_seg = list(dict.fromkeys(_KNOWN_SEGMENT_OR_GEO_RE.findall(query)))

    # Match dynamic multi-word phrases from filing headings ONLY when no metric/segment term matched yet
    heading_hits: list[str] = []
    if chunks and not metric_hits and not geo_or_seg:
        headings = _extract_filing_heading_phrases(chunks)
        for h in sorted(headings, key=len, reverse=True):
            content_words = [w for w in h.split() if w not in _STOPWORDS and len(w) >= 3]
            if len(content_words) >= 2 and h in query and h not in heading_hits:
                heading_hits.append(h)
                if len(heading_hits) >= 2:
                    break

    # Extract uppercase financial acronyms from original question ONLY when no metric or segment term matched yet
    acronyms: list[str] = []
    if not metric_hits and not geo_or_seg:
        acronyms = [
            tok.casefold()
            for tok in re.findall(r"\b[A-Z]{2,6}\b", question)
            if tok.upper() not in {"FY", "VND", "USD", "VN", "FPT", "VCB", "MWG", "MSN", "GAS", "DGC", "BID", "MBB", "HCM", "SSI", "HPG", "VNM", "PNJ", "TCB", "VCI"}
        ]

    # Combine while deduplicating subsumed substrings (e.g., keep "doanh thu" if "doanh thu thuan" absent)
    combined = list(dict.fromkeys([*geo_or_seg, *metric_hits, *heading_hits, *acronyms]))
    asks_segment = bool(re.search(r"\b(?:mang|phan khuc|thi truong)\b", query))

    # If the user asks about a named segment/market without naming a known or heading-derived segment,
    # look for a substantive phrase immediately following "mang/phan khuc/thi truong" and require it strictly.
    if asks_segment and not geo_or_seg and not heading_hits:
        m_seg = re.search(r"\b(?:mang|phan khuc|thi truong)\s+([a-z0-9 ]{3,35}?)(?:\s+(?:cua|tang|giam|nam|trong|vi|tai|dat|co)\b|[?,.;]|$)", query)
        if m_seg:
            seg_phrase = " ".join(w for w in m_seg.group(1).split() if w not in _STOPWORDS)
            if len(seg_phrase) >= 3:
                combined.append(seg_phrase)
            else:
                return [], [], asks_segment
        else:
            return [], [], asks_segment

    # Strict subject terms must appear in the effect clause (excluding scope modifiers)
    strict_subjects = [t for t in combined if t not in _SCOPE_MARKERS]
    return combined, strict_subjects, asks_segment


def _metric_family_synonyms(term: str) -> tuple[str, ...]:
    for aliases in VN_METRIC_ALIASES.values():
        if term in aliases:
            return aliases
    return (term,)


def _term_matches(term: str, folded_text: str) -> bool:
    return any(alias in folded_text for alias in _metric_family_synonyms(term))


def find_causal_passage(
    pdf,
    *,
    cache,
    content_sha256: str,
    question: str,
    candidate_chunk_ids=None,
    legacy_fixed_topics: bool = False,
):
    from src.ingestion.vn_narrative_index import (
        VnNarrativeHit,
        _match_span_ocr_bboxes,
        _split_vietnamese_sentences,
        ensure_vn_fts_index,
    )

    query = _fold(question)
    db, chunks = ensure_vn_fts_index(pdf, cache=cache, content_sha256=content_sha256)

    if legacy_fixed_topics:
        fixed_re = re.compile(
            r"\b(?:thi truong my|chau a thai binh duong|nhat ban|chau au|trong nuoc|nuoc ngoai|"
            r"trung tam du lieu|cloud|made by fpt|nghi viec|lai suat|doanh thu|loi nhuan|chi phi|"
            r"hang ton kho|dong tien|bien lai|von chu so huu|bds|bat dong san|vien thong|giao duc)\b"
        )
        topics = list(dict.fromkeys(fixed_re.findall(query)))
        if not topics:
            return []
        if re.search(r"\b(?:mang|phan khuc|thi truong)\b", query) and not any(
            t in topics
            for t in (
                "trong nuoc", "nuoc ngoai", "trung tam du lieu", "thi truong my",
                "chau a thai binh duong", "nhat ban", "chau au", "cloud", "giao duc", "vien thong", "bat dong san",
            )
        ):
            return []
        strict_subjects = [t for t in topics if t not in _SCOPE_MARKERS]
    else:
        topics, strict_subjects, _ = extract_dynamic_vn_terms(question, chunks)
        if not topics:
            return []

    numbers = re.findall(r"\d+(?:[,.]\d+)?%", query)
    directions = re.findall(r"\b(tang|giam)\b", query)
    requested_years = re.findall(r"\b(20\d{2})\b", query)
    asks_consolidated = "hop nhat" in query or "toan tap doan" in query

    fts_terms: list[str] = list(dict.fromkeys([*topics, *(n.rstrip("%") for n in numbers)]))

    if candidate_chunk_ids is None:
        with closing(sqlite3.connect(db)) as conn:
            fts_q = " ".join(f'"{t}"' for t in fts_terms if t.strip())
            candidates = conn.execute(
                "SELECT chunk_id FROM vn_chunks_fts WHERE vn_chunks_fts MATCH ? ORDER BY bm25(vn_chunks_fts), chunk_id LIMIT 64",
                (fts_q,),
            ).fetchall()
    else:
        candidates = [(cid,) for cid in sorted(candidate_chunk_ids)]

    by_id = {c.chunk_id: c for c in chunks}
    matches = []
    for rank, (cid,) in enumerate(candidates, 1):
        chunk = by_id.get(cid)
        if chunk is None:
            continue
        sentences = _split_vietnamese_sentences(chunk.text_orig)
        for i, sentence in enumerate(sentences):
            causal = _CAUSE.search(_fold(sentence))
            if not causal:
                continue
            span = sentence
            anaphora = bool(_REFERENCE.match(_fold(sentence)))
            if anaphora and i:
                start = chunk.text_orig.find(sentences[i - 1])
                end = chunk.text_orig.find(sentence, start + len(sentences[i - 1])) + len(sentence)
                span = chunk.text_orig[start:end]
            context_scope = ""
            if i + 1 < len(sentences) and re.match(r"^(?:dieu nay|ket qua nay)\b", _fold(sentences[i + 1])):
                following = _fold(sentences[i + 1])
                adds_scope = any(_term_matches(t, following) and not _term_matches(t, _fold(span)) for t in topics)
                if adds_scope:
                    start = chunk.text_orig.find(span)
                    end = chunk.text_orig.find(sentences[i + 1], start + len(span)) + len(sentences[i + 1])
                    span = chunk.text_orig[start:end]
                    context_scope = following
            low = _fold(span)
            # Exclude forward-looking guidance/forecasts
            if re.search(r"\b(?:du bao|du kien|ky vong|ke hoach nam 202[5-9]|forecast|expects?)\b", low):
                continue
            # Reject explicit parent-only (cong ty me) explanation when user asks for consolidated/group scope
            if asks_consolidated and ("cong ty me" in low or "rieng le" in low) and "hop nhat" not in low and "tap doan" not in low:
                continue
            # Reject clauses explicitly dated ONLY to a different non-comparative year
            span_years = re.findall(r"\b(20\d{2})\b", low)
            if len(requested_years) == 1 and span_years and requested_years[0] not in span_years and "so voi" not in low:
                continue
            # Bind the question to the effect clause
            effect = (
                low
                if causal.start() < 6 or (re.match(r"^[^,.]+?\s+nho\b", low) and causal.start() < 90)
                else low[: low.rfind(causal.group())]
            )
            if causal.start() < 6 and "," in low:
                effect = low.split(",", 1)[-1]
            if (
                not all(_term_matches(t, low) for t in topics)
                or not all(n in low for n in numbers)
                or not all(d in low for d in directions)
                or ("toan tap doan" in query and "tap doan" not in low)
            ):
                continue
            if not all(_term_matches(t, effect) for t in strict_subjects) or any(
                not _term_matches(t, effect) and not _term_matches(t, context_scope)
                for t in topics
                if t in {"trong nuoc", "nuoc ngoai"}
            ):
                continue
            bbox, boxes = _match_span_ocr_bboxes(span, chunk)
            if chunk.text_source != "native_clean" and not boxes:
                continue
            hit = VnNarrativeHit(
                chunk.page_1based,
                span,
                1 / rank,
                tuple(topics),
                True,
                chunk.page_width,
                chunk.page_height,
                chunk_id=cid,
                retrieval_mode="fts5_dynamic_causal_sentence" if not legacy_fixed_topics else "fts5_causal_sentence",
                fts_rank=rank,
                text_source=chunk.text_source,
                bbox=bbox,
                ocr_bboxes=boxes,
                rotation=chunk.rotation,
            )
            matches.append((not anaphora if numbers else anaphora, rank, i, cid, hit))
    return [min(matches, key=lambda row: row[:4])[-1]] if matches else []
