"""Select a quoted causal statement from one eligible Vietnamese filing."""

from contextlib import closing
import re
import sqlite3

from src.ingestion.vn_pdf_parser import strip_vietnamese_diacritics


_WHY = re.compile(r"\b(?:vi sao|tai sao|nguyen nhan|ly do|giai thich|dieu gi thuc day|why|what drove)\b")
_CAUSE = re.compile(r"\b(?:nho|chu yeu do|la do|do anh huong|duoc thuc day boi|xuat phat tu|driven by|because)\b")
_REFERENCE = re.compile(r"^(?:(?:su |muc |da )?(?:tang truong|suy giam|gia tang)|thanh cong|ket qua|dieu) (?:tren |nay)\b")
_TOPICS = re.compile(r"\b(?:thi truong my|chau a thai binh duong|nhat ban|chau au|trong nuoc|nuoc ngoai|"
                     r"trung tam du lieu|cloud|made by fpt|nghi viec|lai suat|doanh thu|loi nhuan|chi phi|"
                     r"hang ton kho|dong tien|bien lai|von chu so huu|bds|bat dong san|vien thong|giao duc)\b")


def _fold(text):
    return strip_vietnamese_diacritics(text).casefold()


def asks_for_cause(question):
    return bool(_WHY.search(_fold(question)))


def find_causal_passage(pdf, *, cache, content_sha256, question, candidate_chunk_ids=None):
    from src.ingestion.vn_narrative_index import (
        VnNarrativeHit, _match_span_ocr_bboxes, _split_vietnamese_sentences, ensure_vn_fts_index,
    )

    query = _fold(question)
    topics = tuple(dict.fromkeys(_TOPICS.findall(query)))
    if not topics:
        return []
    numbers = re.findall(r"\d+(?:[,.]\d+)?%", query)
    directions = re.findall(r"\b(tang|giam)\b", query)
    if re.search(r"\b(?:mang|phan khuc|thi truong)\b", query) and not any(
        topic in topics for topic in ("trong nuoc","nuoc ngoai","trung tam du lieu","thi truong my",
                                      "chau a thai binh duong","nhat ban","chau au","cloud","giao duc","vien thong","bat dong san")):
        return []
    db, chunks = ensure_vn_fts_index(pdf, cache=cache, content_sha256=content_sha256)
    terms = list(topics) + [n.rstrip("%") for n in numbers]
    if candidate_chunk_ids is None:
        with closing(sqlite3.connect(db)) as conn:
            candidates = conn.execute(
                "SELECT chunk_id FROM vn_chunks_fts WHERE vn_chunks_fts MATCH ? ORDER BY bm25(vn_chunks_fts), chunk_id LIMIT 48",
                (" OR ".join(f'"{t}"' for t in terms),)).fetchall()
    else:
        candidates = [(cid,) for cid in sorted(candidate_chunk_ids)]
    by_id = {c.chunk_id:c for c in chunks}
    matches = []
    for rank, (cid,) in enumerate(candidates, 1):
        chunk = by_id[cid]
        sentences = _split_vietnamese_sentences(chunk.text_orig)
        for i, sentence in enumerate(sentences):
            causal = _CAUSE.search(_fold(sentence))
            if not causal:
                continue
            span = sentence
            anaphora = bool(_REFERENCE.match(_fold(sentence)))
            if anaphora and i:
                start = chunk.text_orig.find(sentences[i-1])
                end = chunk.text_orig.find(sentence, start + len(sentences[i-1])) + len(sentence)
                span = chunk.text_orig[start:end]
            context_scope = ""
            if i+1 < len(sentences) and re.match(r"^(?:dieu nay|ket qua nay)\b", _fold(sentences[i+1])):
                following = _fold(sentences[i+1])
                adds_scope = any(t in following and t not in _fold(span) for t in topics)
                if adds_scope:
                    start = chunk.text_orig.find(span)
                    end = chunk.text_orig.find(sentences[i+1], start+len(span)) + len(sentences[i+1])
                    span = chunk.text_orig[start:end]
                    context_scope = following
            low = _fold(span)
            if re.search(r"\b(?:du bao|du kien|ky vong|forecast|expects?)\b", low):
                continue
            # Bind the question to the effect. A market mentioned only as an
            # example in the cause does not identify the subject of the change.
            effect = low if causal.start() < 6 or re.match(r"^[^,.]+?\s+nho\b", low) and causal.start() < 90 else low[:low.rfind(causal.group())]
            if causal.start() < 6 and "," in low:
                effect = low.split(",", 1)[-1]
            if (not all(t in low for t in topics) or not all(n in low for n in numbers)
                    or not all(d in low for d in directions) or ("toan tap doan" in query and "tap doan" not in low)):
                continue
            subject = [t for t in topics if t not in {"trong nuoc", "nuoc ngoai", "lai suat"}]
            if not all(t in effect for t in subject) or any(
                    t not in effect and t not in context_scope for t in topics if t in {"trong nuoc", "nuoc ngoai"}):
                continue
            bbox, boxes = _match_span_ocr_bboxes(span, chunk)
            if chunk.text_source != "native_clean" and not boxes:
                continue
            hit = VnNarrativeHit(chunk.page_1based, span, 1/rank, topics, True, chunk.page_width, chunk.page_height,
                chunk_id=cid, retrieval_mode="fts5_causal_sentence", fts_rank=rank, text_source=chunk.text_source,
                bbox=bbox, ocr_bboxes=boxes, rotation=chunk.rotation)
            matches.append((not anaphora if numbers else anaphora, rank, i, cid, hit))
    return [min(matches, key=lambda row: row[:4])[-1]] if matches else []
