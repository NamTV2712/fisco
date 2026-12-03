"""Tier-3 Vietnam Semantic Chunking, Multilingual Dense Vectorize, Hybrid FTS5/Dense RRF & ALCE Verification.

Mirrors FiSco's SEC Hybrid Retrieval + ALCE Narrative QA stack (`chunker.py` + `embedder.py` +
`sparse_fts5.py` + `hybrid_retriever.py` + `narrative_qa.py`) specifically tuned for Vietnamese
Annual Reports (BCTN) and Financial Statement Footnotes (B09-DN):

1. **Structured Vietnamese Chunking (`chunk_vn_pdf_pages`)**:
   - Strips recurring sidebar/header chrome while keeping exact verbatim body text.
   - Splits along Vietnamese sentence boundaries (never splitting inside dot-thousands numbers
     like `54.687` or `62.848.794`) into overlapping semantic chunks (`~170 words`, 1-sentence overlap).
   - Preserves `(chunk_id, content_sha256, page_1based, chunk_index, page_width, page_height)`.
2. **Chunk-Level SQLite FTS5 Index (`ensure_vn_chunk_fts_index`)**:
   - Stores both accented Vietnamese and diacritic-folded text per chunk at `.local/vn-pilot/fts/`.
3. **Cached Multilingual Dense Vector Store (`VnMultilingualE5Embedder` + `ensure_vn_dense_index`)**:
   - Encodes chunks once with `intfloat/multilingual-e5-small` (`passage: ` / `query: ` prefixes,
     384-dim L2-normalized float32) and persists atomically at `.local/vn-pilot/vectors/<key>.npz`.
   - Falls back cleanly to chunk-level FTS5 if the embedding model is not present offline.
4. **Hybrid FTS5 + Dense RRF + ALCE Verbatim Gate (`search_and_verify_vn_narrative`)**:
   - Combines Sparse FTS5 BM25 and Dense Cosine similarity via Reciprocal Rank Fusion (`k = 60`).
   - Enforces hard-instrument presence checks (e.g. `trái phiếu` with 0 mentions -> `ABSTAIN`),
     strict pure-dense cosine threshold (`>= 0.82`), and exact ALCE verbatim substring verification.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, Sequence, runtime_checkable

import numpy as np

from src.ingestion.vn_pdf_parser import VnOcrPageResult, normalize_ws, strip_vietnamese_diacritics
from src.ingestion.vn_pdf_store import VnPilotCache

VN_CHUNKER_VERSION = "vn-chunker-v2"
VN_OCR_PAGE_SCHEMA = "fisco-vn-ocr-page-v1"
VN_PROGRESS_SCHEMA = "fisco-vn-narrative-progress-v1"
VN_EMBED_MODEL_ID = "intfloat/multilingual-e5-small"
VN_RERANKER_MODEL_ID = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
VN_RRF_K = 60
PURE_DENSE_MIN_COSINE = 0.82

_GARBLED_ACROBAT_RE = re.compile(
    r"[A-Za-z][~'$<>][A-Za-z]|c<;1|d\(>i|l,l'|U'O'|I\$p|t\$|q[A-Za-z]*;|[A-Za-z]\$|[A-Za-z]~[A-Za-z]"
)


def detect_garbled_native_text(raw_text: str) -> bool:
    """Detect broken embedded Acrobat OCR text layers (e.g. 'ThLI'O'ng m<;1i', 'Y ki~n', 'trung thl,l'c')."""
    if not raw_text or len(raw_text.strip()) < 25:
        return False
    hits = len(_GARBLED_ACROBAT_RE.findall(raw_text))
    words = max(1, len(raw_text.split()))
    return hits >= 3 and (hits / words) >= 0.03


def _ocr_pages_dir(cache: VnPilotCache, content_sha256: str) -> Path:
    d = cache.root / "ocr_pages" / content_sha256[:24]
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ocr_page_json_path(cache: VnPilotCache, content_sha256: str, page_1based: int) -> Path:
    return _ocr_pages_dir(cache, content_sha256) / f"page_{page_1based:04d}.json"


def _ocr_progress_path(cache: VnPilotCache, content_sha256: str) -> Path:
    return _ocr_pages_dir(cache, content_sha256) / "progress.json"


def save_vn_ocr_page_json(
    page_res: VnOcrPageResult,
    *,
    cache: VnPilotCache,
    content_sha256: str,
) -> Path:
    """Persist one `VnOcrPageResult` atomically to JSON with SHA-256, rotation, boxes, confidence, and model version."""
    out_path = _ocr_page_json_path(cache, content_sha256, page_res.page_1based)
    ordered_boxes = sorted(page_res.boxes, key=lambda b: (round(b.bbox_pdf[1] / 8.0), b.bbox_pdf[0]))
    raw_text = normalize_ws(" ".join(b.text.strip() for b in ordered_boxes if b.text.strip()))
    mean_conf = (
        round(sum(float(b.confidence) for b in ordered_boxes) / len(ordered_boxes), 4)
        if ordered_boxes
        else 0.0
    )
    payload = {
        "schema": VN_OCR_PAGE_SCHEMA,
        "content_sha256": content_sha256,
        "page_1based": page_res.page_1based,
        "rotation": int(page_res.rotation),
        "source_kind": "paddle_ocr",
        "raw_text": raw_text,
        "page_width_pt": round(float(page_res.page_width_pt), 2),
        "page_height_pt": round(float(page_res.page_height_pt), 2),
        "image_width": int(page_res.image_width),
        "image_height": int(page_res.image_height),
        "dpi": float(page_res.dpi),
        "engine_id": page_res.engine_id,
        "model_fingerprint": page_res.model_fingerprint,
        "mean_confidence": mean_conf,
        "boxes": [b.to_dict() for b in ordered_boxes],
    }
    tmp = out_path.with_name(f".{out_path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, out_path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return out_path


def load_vn_ocr_page_json(
    cache: VnPilotCache,
    content_sha256: str,
    page_1based: int,
    *,
    expected_model_fingerprint: str | None = None,
) -> dict[str, Any] | None:
    p = _ocr_page_json_path(cache, content_sha256, page_1based)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if data.get("content_sha256") != content_sha256:
        return None
    if expected_model_fingerprint and data.get("model_fingerprint") not in {expected_model_fingerprint, ""}:
        return None
    return data


def _load_all_persisted_ocr_pages(cache: VnPilotCache | None, content_sha256: str) -> dict[int, dict[str, Any]]:
    if cache is None:
        return {}
    d = cache.root / "ocr_pages" / content_sha256[:24]
    if not d.is_dir():
        return {}
    out: dict[int, dict[str, Any]] = {}
    for p in sorted(d.glob("page_*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if data.get("content_sha256") == content_sha256 and data.get("page_1based"):
                out[int(data["page_1based"])] = data
        except Exception:
            continue
    return out


def _ocr_inventory_fingerprint(ocr_pages: dict[int, dict[str, Any]]) -> str:
    if not ocr_pages:
        return "native"
    parts = [f"{pg}:{ocr_pages[pg].get('model_fingerprint', '')}" for pg in sorted(ocr_pages)]
    return "ocr_" + hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:12]


def get_vn_narrative_index_progress(
    pdf_path: Path,
    *,
    cache: VnPilotCache,
    content_sha256: str,
) -> dict[str, Any]:
    """Report per-page narrative indexing progress (`complete` vs `in_progress` with pending scanned/garbled pages)."""
    prog_path = _ocr_progress_path(cache, content_sha256)
    ocr_pages = _load_all_persisted_ocr_pages(cache, content_sha256)
    if prog_path.is_file():
        try:
            saved = json.loads(prog_path.read_text(encoding="utf-8"))
            if saved.get("content_sha256") == content_sha256:
                return saved
        except Exception:
            pass

    import pypdfium2 as pdfium

    native_clean: list[int] = []
    ocr_done: list[int] = []
    pending_ocr: list[int] = []
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        total = len(pdf)
        for idx0 in range(total):
            p1 = idx0 + 1
            if p1 in ocr_pages:
                ocr_done.append(p1)
                continue
            raw = pdf[idx0].get_textpage().get_text_bounded() or ""
            clean = _clean_page_chrome(raw)
            if len(clean) >= 30 and not detect_garbled_native_text(raw):
                native_clean.append(p1)
            else:
                pending_ocr.append(p1)
    finally:
        pdf.close()

    return {
        "schema": VN_PROGRESS_SCHEMA,
        "content_sha256": content_sha256,
        "total_pages": total,
        "native_clean_pages": native_clean,
        "ocr_completed_pages": sorted(ocr_done),
        "pending_ocr_pages": sorted(pending_ocr),
        "status": "complete" if not pending_ocr else "in_progress",
    }


def index_vn_pdf_narrative_with_ocr(
    pdf_path: Path,
    *,
    cache: VnPilotCache,
    content_sha256: str,
    ocr_engine: Any | None = None,
    pages_1based: Sequence[int] | None = None,
    max_ocr_pages: int | None = None,
    rebuild_index: bool = True,
    embedder: VnDenseEmbedder | None = None,
) -> dict[str, Any]:
    """Resumable per-page OCR ingestion into FTS5 + dense narrative index (reuses valid persisted OCR JSONs)."""
    import pypdfium2 as pdfium
    import time as _time

    t0 = _time.perf_counter()
    model_fp = str(getattr(ocr_engine, "model_fingerprint", "") or "")
    native_clean: list[int] = []
    ocr_completed: list[int] = []
    pending_all: list[int] = []
    newly_ocred: list[int] = []
    reused_ocr: list[int] = []
    target_set = {int(p) for p in pages_1based} if pages_1based is not None else None

    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        total = len(pdf)
        for idx0 in range(total):
            p1 = idx0 + 1
            existing = load_vn_ocr_page_json(
                cache, content_sha256, p1, expected_model_fingerprint=model_fp or None
            )
            if existing is not None:
                ocr_completed.append(p1)
                reused_ocr.append(p1)
                continue
            raw = pdf[idx0].get_textpage().get_text_bounded() or ""
            clean = _clean_page_chrome(raw)
            if len(clean) >= 30 and not detect_garbled_native_text(raw):
                native_clean.append(p1)
            else:
                pending_all.append(p1)
    finally:
        pdf.close()

    to_run = [p for p in pending_all if target_set is None or p in target_set]
    if max_ocr_pages is not None:
        to_run = to_run[: max(0, int(max_ocr_pages))]

    if ocr_engine is not None:
        for p1 in to_run:
            page_res: VnOcrPageResult = ocr_engine.read_page(pdf_path, page_1based=p1)
            save_vn_ocr_page_json(page_res, cache=cache, content_sha256=content_sha256)
            ocr_completed.append(p1)
            newly_ocred.append(p1)
            pending_all.remove(p1)
            # Persist progress after every page so interruption resumes cleanly!
            _write_progress_manifest(
                cache=cache,
                content_sha256=content_sha256,
                total_pages=total,
                native_clean=native_clean,
                ocr_completed=ocr_completed,
                pending_ocr=pending_all,
                model_fingerprint=model_fp,
            )

    progress = _write_progress_manifest(
        cache=cache,
        content_sha256=content_sha256,
        total_pages=total,
        native_clean=native_clean,
        ocr_completed=ocr_completed,
        pending_ocr=pending_all,
        model_fingerprint=model_fp,
    )

    chunk_count = 0
    if rebuild_index:
        _, chunks = ensure_vn_fts_index(pdf_path, cache=cache, content_sha256=content_sha256)
        chunk_count = len(chunks)
        active_emb = embedder if embedder is not None else get_default_vn_embedder(local_files_only=True)
        if active_emb is not None and chunks:
            ensure_vn_dense_index(chunks, cache=cache, content_sha256=content_sha256, embedder=active_emb)

    return {
        **progress,
        "newly_ocred_pages": newly_ocred,
        "reused_ocr_pages": reused_ocr,
        "chunk_count": chunk_count,
        "elapsed_ms": round((_time.perf_counter() - t0) * 1000.0, 2),
    }


def _write_progress_manifest(
    *,
    cache: VnPilotCache,
    content_sha256: str,
    total_pages: int,
    native_clean: list[int],
    ocr_completed: list[int],
    pending_ocr: list[int],
    model_fingerprint: str,
) -> dict[str, Any]:
    prog = {
        "schema": VN_PROGRESS_SCHEMA,
        "content_sha256": content_sha256,
        "total_pages": total_pages,
        "native_clean_pages": sorted(set(native_clean)),
        "ocr_completed_pages": sorted(set(ocr_completed)),
        "pending_ocr_pages": sorted(set(pending_ocr)),
        "model_fingerprint": model_fingerprint,
        "status": "complete" if not pending_ocr else "in_progress",
    }
    p = _ocr_progress_path(cache, content_sha256)
    tmp = p.with_name(f".{p.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(prog, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return prog


class VnCrossEncoderReranker:
    """Lazy multilingual Vietnamese Cross-Encoder reranker (`mmarco-mMiniLMv2-L12-H384-v1`)."""

    def __init__(self, model_id: str = VN_RERANKER_MODEL_ID, *, local_files_only: bool = True) -> None:
        self.model_id = model_id
        self.local_files_only = local_files_only
        self._model: Any | None = None

    def _ensure_loaded(self) -> Any:
        if self._model is None:
            from sentence_transformers import CrossEncoder

            self._model = CrossEncoder(
                self.model_id,
                device="cpu",
                local_files_only=self.local_files_only,
            )
        return self._model

    def score_pairs(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        model = self._ensure_loaded()
        pairs = [(query, str(p)[:1000]) for p in passages]
        raw = model.predict(pairs, show_progress_bar=False)
        return [float(x) for x in raw]


_DEFAULT_VN_RERANKER: VnCrossEncoderReranker | None = None
_RERANKER_LOAD_ATTEMPTED: bool = False


def get_default_vn_reranker(*, local_files_only: bool = True) -> VnCrossEncoderReranker | None:
    """Return cached local multilingual Cross-Encoder reranker if available, else None."""
    global _DEFAULT_VN_RERANKER, _RERANKER_LOAD_ATTEMPTED
    if _DEFAULT_VN_RERANKER is not None:
        return _DEFAULT_VN_RERANKER
    if _RERANKER_LOAD_ATTEMPTED and local_files_only:
        return None
    _RERANKER_LOAD_ATTEMPTED = True
    try:
        rr = VnCrossEncoderReranker(local_files_only=local_files_only)
        rr._ensure_loaded()
        _DEFAULT_VN_RERANKER = rr
        return rr
    except Exception:
        return None

_VN_STOPWORDS = {
    "là", "gì", "của", "trong", "tại", "về", "các", "những", "cho", "với", "như", "thế", "nào",
    "năm", "nay", "có", "không", "được", "bị", "theo", "và", "hay", "hoặc", "từ", "đến", "ra",
    "vào", "lên", "xuống", "này", "đó", "khi", "để", "một", "nhiều", "bao", "nhiêu", "nêu",
    "hãy", "biết", "công", "bố", "thuyết", "minh", "báo", "cáo", "tài", "chính", "hợp",
    "nhất", "thường", "niên", "tập", "đoàn", "ty", "ngân", "hàng",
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
    "ty gia",
    "ngoai te",
    "tin dung xanh",
    "nang luong tai tao",
    "phuc loi",
    "chuyen doi so",
    "tri tue nhan tao",
    "chien luoc phat trien",
    "quan tri rui ro",
    "bao cao bo phan",
    "thong tu 99",
    "co tuc",
)

# Domain synonym pairs for Vietnamese FTS5 recall alongside Dense embeddings
_VN_DOMAIN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "ngoai te": ("ty gia", "hoi doai", "usd", "jpy"),
    "ty gia": ("ngoai te", "hoi doai"),
    "du an xanh": ("tin dung xanh", "moi truong", "nang luong tai tao"),
    "tin dung xanh": ("moi truong", "nang luong tai tao", "ben vung"),
    "kiem toan": ("kim toan", "kim ton", "trung thc", "y kin"),
    "y kien": ("y kin", "theo y kin"),
}

# Hard financial instruments that MUST literally appear in the PDF to avoid false dense-similarity matches!
_HARD_PRESENCE_TERMS: tuple[str, ...] = (
    "trai phieu",
    "chung quyen",
    "co phieu uu dai",
    "thong tu 99",
)


@dataclass(frozen=True)
class VnNarrativeChunk:
    """One overlapping semantic chunk of a Vietnamese PDF page with immutable provenance."""

    chunk_id: str
    page_1based: int
    chunk_index: int
    text_orig: str
    text_folded: str
    page_width: float | None = None
    page_height: float | None = None
    text_source: str = "native_clean"  # "native_clean" | "paddle_ocr"
    rotation: int = 0
    ocr_bboxes: tuple[tuple[float, float, float, float], ...] = ()
    ocr_box_texts: tuple[str, ...] = ()
    ocr_confidence: float | None = None
    ocr_model_fingerprint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "page_1based": self.page_1based,
            "chunk_index": self.chunk_index,
            "text_orig": self.text_orig,
            "text_folded": self.text_folded,
            "page_width": self.page_width,
            "page_height": self.page_height,
            "text_source": self.text_source,
            "rotation": self.rotation,
            "ocr_bboxes": [list(b) for b in self.ocr_bboxes],
            "ocr_confidence": self.ocr_confidence,
            "ocr_model_fingerprint": self.ocr_model_fingerprint,
        }


@dataclass(frozen=True)
class VnNarrativeHit:
    page_1based: int
    quoted_span: str
    score: float
    matched_tokens: tuple[str, ...]
    verbatim_verified: bool
    page_width: float | None = None
    page_height: float | None = None
    chunk_id: str = ""
    retrieval_mode: str = "hybrid"
    fts_rank: int | None = None
    dense_rank: int | None = None
    dense_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None
    text_source: str = "native_clean"
    bbox: tuple[float, float, float, float] | None = None
    ocr_bboxes: tuple[tuple[float, float, float, float], ...] = ()
    ocr_confidence: float | None = None
    ocr_model_fingerprint: str | None = None
    rotation: int = 0
    reranker_invoked: bool = False


@runtime_checkable
class VnDenseEmbedder(Protocol):
    """Pluggable dense embedder interface for Vietnamese narrative chunks."""

    model_id: str

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        ...

    def embed_query(self, text: str) -> np.ndarray:
        ...


class VnMultilingualE5Embedder:
    """CPU-friendly multilingual dense embedder using `intfloat/multilingual-e5-small` (384-dim)."""

    _SHARED_MODEL_LOCK = threading.Lock()
    _SHARED_MODELS: dict[str, Any] = {}

    def __init__(self, model_id: str = VN_EMBED_MODEL_ID, *, local_files_only: bool = False) -> None:
        self.model_id = model_id
        self.local_files_only = local_files_only

    def _get_model(self) -> Any:
        cached = self._SHARED_MODELS.get(self.model_id)
        if cached is not None:
            return cached
        with self._SHARED_MODEL_LOCK:
            cached = self._SHARED_MODELS.get(self.model_id)
            if cached is not None:
                return cached
            os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
            from sentence_transformers import SentenceTransformer

            try:
                model = SentenceTransformer(self.model_id, device="cpu", local_files_only=True)
            except Exception:
                if self.local_files_only:
                    raise
                model = SentenceTransformer(self.model_id, device="cpu")
            self._SHARED_MODELS[self.model_id] = model
            return model

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 384), dtype=np.float32)
        model = self._get_model()
        prefixed = [f"passage: {t}" for t in texts]
        vecs = model.encode(prefixed, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
        return np.asarray(vecs, dtype=np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        model = self._get_model()
        vec = model.encode([f"query: {text}"], normalize_embeddings=True, show_progress_bar=False)[0]
        return np.asarray(vec, dtype=np.float32)


_DEFAULT_EMBEDDER: VnMultilingualE5Embedder | None = None


def get_default_vn_embedder(*, local_files_only: bool = True) -> VnMultilingualE5Embedder | None:
    """Return shared `multilingual-e5-small` embedder if cached locally (or downloadable when `local_files_only=False`)."""
    global _DEFAULT_EMBEDDER
    if _DEFAULT_EMBEDDER is not None:
        return _DEFAULT_EMBEDDER
    try:
        emb = VnMultilingualE5Embedder(VN_EMBED_MODEL_ID, local_files_only=local_files_only)
        emb._get_model()
        _DEFAULT_EMBEDDER = emb
        return emb
    except Exception:
        return None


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
        if re.fullmatch(r"\d{1,3}(?:\s+\d{1,3})?", s):
            continue
        kept.append(s)
    return normalize_ws(" ".join(kept))


def _split_vietnamese_sentences(text: str) -> list[str]:
    """Split Vietnamese text into sentences without breaking on dot-thousands numbers (e.g. 54.687)."""
    parts = re.split(
        r"(?<!\d)[.!?](?=\s+[A-ZÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ“\"•])",
        text,
    )
    out: list[str] = []
    for p in parts:
        s = p.strip()
        if len(s) >= 20:
            out.append(s)
    return out


def _match_span_ocr_bboxes(
    span: str,
    chunk: VnNarrativeChunk,
) -> tuple[tuple[float, float, float, float] | None, tuple[tuple[float, float, float, float], ...]]:
    """Link a verified verbatim span on an OCR chunk back to the matching OCR region bboxes on the original image."""
    if not chunk.ocr_bboxes:
        return None, ()
    span_f = strip_vietnamese_diacritics(normalize_ws(span[:-3] if span.endswith("...") else span)).casefold()
    matched: list[tuple[float, float, float, float]] = []
    for bt, bb in zip(chunk.ocr_box_texts, chunk.ocr_bboxes):
        bt_f = strip_vietnamese_diacritics(normalize_ws(bt)).casefold()
        if len(bt_f) >= 3 and (bt_f in span_f or any(w in span_f for w in bt_f.split() if len(w) >= 5)):
            matched.append(bb)
    chosen = tuple(matched) if matched else chunk.ocr_bboxes
    x0 = min(b[0] for b in chosen)
    y0 = min(b[1] for b in chosen)
    x1 = max(b[2] for b in chosen)
    y1 = max(b[3] for b in chosen)
    return (round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)), chosen


def chunk_vn_pdf_pages(
    pdf_path: Path,
    *,
    content_sha256: str,
    target_words: int = 160,
    max_words: int = 230,
    overlap_sentences: int = 1,
    ocr_pages: dict[int, dict[str, Any]] | None = None,
) -> list[VnNarrativeChunk]:
    """Split digital + persisted OCR pages of a Vietnam PDF into overlapping verbatim-safe semantic chunks."""
    import pypdfium2 as pdfium

    ocr_map = ocr_pages or {}
    chunks: list[VnNarrativeChunk] = []
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        for idx0 in range(len(pdf)):
            p1 = idx0 + 1
            page = pdf[idx0]
            w_pt, h_pt = page.get_size()
            ocr_rec = ocr_map.get(p1)
            if ocr_rec is not None:
                clean = _clean_page_chrome(str(ocr_rec.get("raw_text") or ""))
                text_source = "paddle_ocr"
                rotation = int(ocr_rec.get("rotation", 0))
                page_boxes = ocr_rec.get("boxes") or []
                ocr_conf = float(ocr_rec.get("mean_confidence", 0.0)) if ocr_rec.get("mean_confidence") is not None else None
                ocr_fp = str(ocr_rec.get("model_fingerprint") or "") or None
            else:
                raw = page.get_textpage().get_text_bounded() or ""
                # PR4: Never index broken Acrobat OCR text layers as clean native text; wait for PaddleOCR!
                if detect_garbled_native_text(raw):
                    continue
                clean = _clean_page_chrome(raw)
                text_source = "native_clean"
                rotation = 0
                page_boxes = []
                ocr_conf = None
                ocr_fp = None

            if len(clean) < 30 or clean.count("...") >= 3:
                continue

            sentences = _split_vietnamese_sentences(clean)
            if not sentences:
                sentences = [clean]

            # Pack sentences into overlapping chunks while preserving exact verbatim substrings
            page_chunks_text: list[str] = []
            cur_sents: list[str] = []
            cur_words = 0

            def _flush(sents: list[str]) -> None:
                if not sents:
                    return
                joined = normalize_ws(". ".join(s.rstrip(".") for s in sents))
                # If raw page already contains the exact slice from first..last sentence, use exact slice for ALCE!
                first_idx = clean.find(sents[0])
                last_idx = clean.rfind(sents[-1])
                if first_idx != -1 and last_idx != -1 and last_idx >= first_idx:
                    exact = clean[first_idx : last_idx + len(sents[-1])].strip()
                    if len(exact) <= len(joined) + 40:
                        joined = exact
                if len(joined) >= 25:
                    page_chunks_text.append(joined)

            for sent in sentences:
                w_cnt = len(sent.split())
                if cur_sents and (cur_words + w_cnt > max_words or (cur_words >= target_words and w_cnt >= 15)):
                    _flush(cur_sents)
                    cur_sents = cur_sents[-overlap_sentences:] if overlap_sentences > 0 else []
                    cur_words = sum(len(s.split()) for s in cur_sents)
                cur_sents.append(sent)
                cur_words += w_cnt
            _flush(cur_sents)

            for c_idx, c_text in enumerate(page_chunks_text):
                c_folded = strip_vietnamese_diacritics(c_text).casefold()
                c_bboxes: list[tuple[float, float, float, float]] = []
                c_btexts: list[str] = []
                if page_boxes:
                    for bx in page_boxes:
                        bt = str(bx.get("text") or "").strip()
                        bb = bx.get("bbox_pdf")
                        if not bt or not isinstance(bb, (list, tuple)) or len(bb) != 4:
                            continue
                        bt_f = strip_vietnamese_diacritics(normalize_ws(bt)).casefold()
                        if bt_f in c_folded:
                            c_bboxes.append((float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3])))
                            c_btexts.append(bt)
                chunks.append(
                    VnNarrativeChunk(
                        chunk_id=f"vn_chk:{content_sha256[:12]}:p{p1}:c{c_idx}",
                        page_1based=p1,
                        chunk_index=c_idx,
                        text_orig=c_text,
                        text_folded=c_folded,
                        page_width=round(float(w_pt), 2),
                        page_height=round(float(h_pt), 2),
                        text_source=text_source,
                        rotation=rotation,
                        ocr_bboxes=tuple(c_bboxes),
                        ocr_box_texts=tuple(c_btexts),
                        ocr_confidence=ocr_conf,
                        ocr_model_fingerprint=ocr_fp,
                    )
                )
    finally:
        pdf.close()
    return chunks


def ensure_vn_fts_index(
    pdf_path: Path,
    *,
    cache: VnPilotCache,
    content_sha256: str,
) -> tuple[Path, list[VnNarrativeChunk]]:
    """Build or reuse a persistent chunk-level SQLite FTS5 index merging digital + persisted OCR pages."""
    fts_dir = cache.root / "fts"
    fts_dir.mkdir(parents=True, exist_ok=True)
    ocr_pages = _load_all_persisted_ocr_pages(cache, content_sha256)
    ocr_fp = _ocr_inventory_fingerprint(ocr_pages)
    suffix = f"{VN_CHUNKER_VERSION}" if ocr_fp == "native" else f"{VN_CHUNKER_VERSION}_{ocr_fp}"
    db_path = fts_dir / f"{content_sha256[:20]}_{suffix}.sqlite"
    meta_path = fts_dir / f"{content_sha256[:20]}_{suffix}_meta.json"
    if db_path.is_file():
        conn = sqlite3.connect(str(db_path))
        try:
            rows = conn.execute(
                "SELECT chunk_id, page_1based, chunk_index, page_width, page_height, text_orig, text_folded FROM vn_chunks_fts"
            ).fetchall()
        finally:
            conn.close()
        meta_map: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                meta_map = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta_map = {}
        chunks = []
        for r in rows:
            cid = str(r[0])
            cm = meta_map.get(cid) or {}
            chunks.append(
                VnNarrativeChunk(
                    chunk_id=cid,
                    page_1based=int(r[1]),
                    chunk_index=int(r[2]),
                    page_width=float(r[3]) if r[3] is not None else None,
                    page_height=float(r[4]) if r[4] is not None else None,
                    text_orig=str(r[5]),
                    text_folded=str(r[6]),
                    text_source=str(cm.get("text_source") or "native_clean"),
                    rotation=int(cm.get("rotation", 0)),
                    ocr_bboxes=tuple(tuple(float(x) for x in b) for b in (cm.get("ocr_bboxes") or ())),
                    ocr_box_texts=tuple(str(t) for t in (cm.get("ocr_box_texts") or ())),
                    ocr_confidence=float(cm["ocr_confidence"]) if cm.get("ocr_confidence") is not None else None,
                    ocr_model_fingerprint=cm.get("ocr_model_fingerprint"),
                )
            )
        return db_path, chunks

    chunks = chunk_vn_pdf_pages(pdf_path, content_sha256=content_sha256, ocr_pages=ocr_pages)
    tmp_path = fts_dir / f".{content_sha256[:20]}.{uuid.uuid4().hex}.sqlite"
    try:
        conn = sqlite3.connect(str(tmp_path))
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE vn_chunks_fts USING fts5(
                    chunk_id UNINDEXED,
                    page_1based UNINDEXED,
                    chunk_index UNINDEXED,
                    page_width UNINDEXED,
                    page_height UNINDEXED,
                    text_orig,
                    text_folded,
                    tokenize='unicode61'
                )
                """
            )
            conn.executemany(
                "INSERT INTO vn_chunks_fts (chunk_id, page_1based, chunk_index, page_width, page_height, text_orig, text_folded) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (c.chunk_id, c.page_1based, c.chunk_index, c.page_width, c.page_height, c.text_orig, c.text_folded)
                    for c in chunks
                ],
            )
            conn.commit()
        finally:
            conn.close()
        os.replace(tmp_path, db_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    # Persist OCR chunk metadata separately (non-breaking companion JSON)
    if any(c.text_source != "native_clean" for c in chunks):
        meta_payload = {
            c.chunk_id: {
                "text_source": c.text_source,
                "rotation": c.rotation,
                "ocr_bboxes": [list(b) for b in c.ocr_bboxes],
                "ocr_box_texts": list(c.ocr_box_texts),
                "ocr_confidence": c.ocr_confidence,
                "ocr_model_fingerprint": c.ocr_model_fingerprint,
            }
            for c in chunks
            if c.text_source != "native_clean"
        }
        tmp_m = meta_path.with_name(f".{meta_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp_m.write_text(json.dumps(meta_payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp_m, meta_path)
        finally:
            if tmp_m.exists():
                tmp_m.unlink(missing_ok=True)
    return db_path, chunks


def ensure_vn_dense_index(
    chunks: Sequence[VnNarrativeChunk],
    *,
    cache: VnPilotCache,
    content_sha256: str,
    embedder: VnDenseEmbedder,
) -> tuple[np.ndarray, list[str]]:
    """Build or load cached L2-normalized dense chunk vectors keyed by `(pdf_sha256, chunker, ocr_fp, model_id)`."""
    vec_dir = cache.root / "vectors"
    vec_dir.mkdir(parents=True, exist_ok=True)
    ocr_fp = _ocr_inventory_fingerprint(_load_all_persisted_ocr_pages(cache, content_sha256))
    key_str = (
        f"{content_sha256}|{VN_CHUNKER_VERSION}|{embedder.model_id}"
        if ocr_fp == "native"
        else f"{content_sha256}|{VN_CHUNKER_VERSION}|{ocr_fp}|{embedder.model_id}"
    )
    vec_key = hashlib.sha256(key_str.encode("utf-8")).hexdigest()[:24]
    npz_path = vec_dir / f"{vec_key}.npz"
    if npz_path.is_file():
        with np.load(str(npz_path), allow_pickle=False) as data:
            vectors = np.asarray(data["vectors"], dtype=np.float32)
            chunk_ids = json.loads(str(data["chunk_ids_json"]))
        if len(chunk_ids) == len(chunks) and vectors.shape[0] == len(chunks):
            return vectors, chunk_ids

    chunk_ids = [c.chunk_id for c in chunks]
    vectors = embedder.embed_passages([c.text_orig for c in chunks])
    tmp_path = vec_dir / f".{vec_key}.{uuid.uuid4().hex}.npz"
    try:
        with tmp_path.open("wb") as fh:
            np.savez(fh, vectors=vectors, chunk_ids_json=json.dumps(chunk_ids))
        os.replace(tmp_path, npz_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return vectors, chunk_ids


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


def _select_best_verbatim_span(
    chunk: VnNarrativeChunk,
    *,
    tokens: Sequence[str],
    phrases: Sequence[str],
    query_vec: np.ndarray | None = None,
    embedder: VnDenseEmbedder | None = None,
) -> tuple[str, tuple[str, ...], list[str]]:
    """Pick the tightest ALCE-verified verbatim sentence span inside `chunk.text_orig`."""
    sentences = _split_vietnamese_sentences(chunk.text_orig)
    if not sentences:
        span = chunk.text_orig[:420]
        s_f = chunk.text_folded
        return (
            span,
            tuple(t for t in tokens if re.search(rf"\b{re.escape(t)}\b", s_f)),
            [p for p in phrases if p in s_f],
        )

    sent_vecs: np.ndarray | None = None
    if query_vec is not None and embedder is not None and len(sentences) > 1:
        try:
            sent_vecs = embedder.embed_passages(sentences)
        except Exception:
            sent_vecs = None

    best_idx = 0
    best_score = -1.0
    best_toks: tuple[str, ...] = ()
    best_phrases: list[str] = []

    for i, sent in enumerate(sentences):
        s_folded = strip_vietnamese_diacritics(sent).casefold()
        mp = [p for p in phrases if p in s_folded]
        mt = tuple(t for t in tokens if re.search(rf"\b{re.escape(t)}\b", s_folded))
        lex_s = len(mp) * 4.0 + len(mt) * 1.5
        if any("kiem toan" in p for p in phrases) and "trung thuc va hop ly" in s_folded:
            lex_s += 5.0
        sem_s = float(sent_vecs[i] @ query_vec) * 4.0 if sent_vecs is not None else 0.0
        sc = lex_s + sem_s
        if sc > best_score:
            best_score = sc
            best_idx = i
            best_toks = mt
            best_phrases = mp

    span = sentences[best_idx]
    if len(span) < 100 and best_idx + 1 < len(sentences):
        cand_pair = f"{span}. {sentences[best_idx + 1]}"
        if cand_pair in chunk.text_orig:
            span = cand_pair
        else:
            p1 = chunk.text_orig.find(span)
            p2 = chunk.text_orig.find(sentences[best_idx + 1], max(0, p1))
            if p1 != -1 and p2 != -1 and p2 - p1 <= 360:
                span = chunk.text_orig[p1 : p2 + len(sentences[best_idx + 1])].strip()
    if len(span) > 420:
        span = span[:417].rsplit(" ", 1)[0] + "..."
    return span, best_toks, best_phrases


def search_and_verify_vn_narrative(
    pdf_path: Path,
    *,
    cache: VnPilotCache,
    content_sha256: str,
    question: str,
    top_k: int = 2,
    mode: str = "hybrid",  # "hybrid" | "fts5" | "dense"
    embedder: VnDenseEmbedder | None = None,
    use_reranker: bool = False,
    reranker: VnCrossEncoderReranker | None = None,
) -> list[VnNarrativeHit]:
    """Run Chunk-Level Hybrid (FTS5 BM25 + Multilingual-E5 Dense Cosine -> RRF) + ALCE Verbatim Verification."""
    tokens, phrases = _extract_query_anchors(question)
    if not tokens and not phrases:
        return []

    db_path, chunks = ensure_vn_fts_index(pdf_path, cache=cache, content_sha256=content_sha256)
    if not chunks:
        return []
    chunk_by_id = {c.chunk_id: c for c in chunks}

    # Hard financial-instrument presence gate (prevents dense similarity hallucinating absent items like "trái phiếu"!)
    q_folded = strip_vietnamese_diacritics(normalize_ws(question)).casefold()
    required_hard_terms = [ht for ht in _HARD_PRESENCE_TERMS if ht in q_folded]
    for hard_term in required_hard_terms:
        if not any(hard_term in c.text_folded for c in chunks):
            return []

    # 1. Sparse FTS5 BM25 retrieval over overlapping chunks (with targeted Vietnamese domain synonyms)
    fts_ranks: dict[str, int] = {}
    if mode in {"hybrid", "fts5"} and tokens:
        expanded_terms = list(tokens[:12])
        for src_phrase, syns in _VN_DOMAIN_SYNONYMS.items():
            if src_phrase in q_folded:
                for syn in syns:
                    for st in syn.split():
                        if st not in expanded_terms:
                            expanded_terms.append(st)
        fts_query = " OR ".join(f'"{t}"' for t in expanded_terms[:16])
        conn = sqlite3.connect(str(db_path))
        try:
            rows = conn.execute(
                """
                SELECT chunk_id, bm25(vn_chunks_fts) AS rank
                FROM vn_chunks_fts
                WHERE vn_chunks_fts MATCH ?
                ORDER BY rank ASC
                LIMIT 25
                """,
                (fts_query,),
            ).fetchall()
        finally:
            conn.close()
        for rank_idx, (cid, _bm25) in enumerate(rows, 1):
            fts_ranks[str(cid)] = rank_idx

    # 2. Dense Vietnamese Vector retrieval (`intfloat/multilingual-e5-small`)
    dense_ranks: dict[str, int] = {}
    dense_scores: dict[str, float] = {}
    active_embedder: VnDenseEmbedder | None = None
    q_vec: np.ndarray | None = None
    if mode in {"hybrid", "dense"}:
        active_embedder = embedder if embedder is not None else get_default_vn_embedder(local_files_only=True)
        if active_embedder is not None:
            try:
                vectors, cid_order = ensure_vn_dense_index(
                    chunks,
                    cache=cache,
                    content_sha256=content_sha256,
                    embedder=active_embedder,
                )
                if vectors.shape[0] > 0:
                    q_vec = active_embedder.embed_query(question)
                    sims = vectors @ q_vec
                    top_n = min(25, len(cid_order))
                    top_indices = np.argsort(-sims)[:top_n]
                    for rank_idx, arr_idx in enumerate(top_indices, 1):
                        cid = cid_order[int(arr_idx)]
                        dense_ranks[cid] = rank_idx
                        dense_scores[cid] = float(sims[int(arr_idx)])
            except Exception:
                active_embedder = None
                q_vec = None

    effective_mode = (
        "hybrid_fts5_dense_rrf"
        if (mode == "hybrid" and dense_ranks)
        else ("dense_only" if (mode == "dense" and dense_ranks) else "fts5_only")
    )

    candidate_ids = set(fts_ranks.keys()) | set(dense_ranks.keys())
    if not candidate_ids:
        return []

    # 3. RRF Fusion + ALCE Verbatim & Precision Gate
    scored_hits: list[VnNarrativeHit] = []
    audit_opinion_hits: list[VnNarrativeHit] = []
    asks_audit_opinion = any("y kien" in p and "kiem toan" in p for p in phrases)
    min_lex_tokens = 1 if phrases else min(2, len(tokens))

    for cid in candidate_ids:
        chunk = chunk_by_id.get(cid)
        if chunk is None:
            continue
        r_fts = fts_ranks.get(cid)
        r_den = dense_ranks.get(cid)
        d_sim = dense_scores.get(cid)
        rrf = (1.0 / (VN_RRF_K + r_fts) if r_fts is not None else 0.0) + (
            1.0 / (VN_RRF_K + r_den) if r_den is not None else 0.0
        )

        # Lexical anchor check on chunk
        c_folded = chunk.text_folded
        if any(ht not in c_folded for ht in required_hard_terms):
            continue
        matched_phrases = [p for p in phrases if p in c_folded]
        matched_toks = tuple(t for t in tokens if re.search(rf"\b{re.escape(t)}\b", c_folded))
        audit_syn = any("kiem toan" in p for p in phrases) and (
            "y kien cua kiem toan" in c_folded
            or "theo y kien cua chung toi" in c_folded
            or "theo y kin" in c_folded
            or "y kin ca kim toan" in c_folded
            or "kin ca kim toan" in c_folded
        )
        has_audit_word = any("kiem toan" in p for p in matched_phrases) or ("kim toan" in c_folded) or ("kim ton" in c_folded)

        lex_ok = bool(matched_phrases or audit_syn or len(matched_toks) >= min_lex_tokens)
        # Allow pure semantic (synonym) match ONLY when dense cosine is strictly above high-confidence floor!
        sem_ok = bool(d_sim is not None and d_sim >= PURE_DENSE_MIN_COSINE)
        if not lex_ok and not sem_ok:
            continue
        # If query explicitly asks for audit opinion, require audit-opinion evidence (not generic BCTC title!)
        if any("kiem toan" in p for p in phrases):
            if not (has_audit_word or audit_syn):
                continue

        span, span_toks, span_phrases = _select_best_verbatim_span(
            chunk,
            tokens=tokens,
            phrases=phrases,
            query_vec=q_vec,
            embedder=active_embedder,
        )
        check_core = span[:-3] if span.endswith("...") else span
        if check_core not in chunk.text_orig:
            continue
        span_folded = strip_vietnamese_diacritics(normalize_ws(span)).casefold()
        if any(ht not in span_folded for ht in required_hard_terms):
            continue

        # Combine RRF with explicit phrase/audit precision boost so exact legal disclosures always rank #1
        bonus = 0.0
        if span_phrases or matched_phrases:
            bonus += 0.025 * max(len(span_phrases), len(matched_phrases))
        if audit_syn:
            bonus += 0.04
        if d_sim is not None and d_sim >= 0.84:
            bonus += 0.015 * (d_sim - 0.80)

        final_score = round(rrf + bonus, 5)
        span_bbox, span_ocr_bboxes = _match_span_ocr_bboxes(span, chunk)
        hit_obj = VnNarrativeHit(
            page_1based=chunk.page_1based,
            quoted_span=span,
            score=final_score,
            matched_tokens=span_toks or matched_toks,
            verbatim_verified=True,
            page_width=chunk.page_width,
            page_height=chunk.page_height,
            chunk_id=chunk.chunk_id,
            retrieval_mode=effective_mode,
            fts_rank=r_fts,
            dense_rank=r_den,
            dense_score=round(d_sim, 4) if d_sim is not None else None,
            rrf_score=round(rrf, 5),
            text_source=chunk.text_source,
            bbox=span_bbox,
            ocr_bboxes=span_ocr_bboxes,
            ocr_confidence=chunk.ocr_confidence,
            ocr_model_fingerprint=chunk.ocr_model_fingerprint,
            rotation=chunk.rotation,
            reranker_invoked=False,
        )
        scored_hits.append(hit_obj)
        if audit_syn:
            audit_opinion_hits.append(hit_obj)

    if asks_audit_opinion and audit_opinion_hits:
        scored_hits = audit_opinion_hits

    # Optional Multilingual Cross-Encoder reranking (`mmarco-mMiniLMv2-L12-H384-v1`) on verified candidates
    active_reranker = reranker if reranker is not None else (get_default_vn_reranker(local_files_only=True) if use_reranker else None)
    if active_reranker is not None and len(scored_hits) > 1:
        scored_hits.sort(key=lambda h: (h.score, -h.page_1based), reverse=True)
        pool = scored_hits[:24]
        try:
            rr_scores = active_reranker.score_pairs(question, [h.quoted_span for h in pool])
            reranked: list[VnNarrativeHit] = []
            for h, rs in zip(pool, rr_scores):
                # Keep reranked logit normalized into positive precision-friendly score alongside RRF
                sig = 1.0 / (1.0 + float(np.exp(-max(-10.0, min(10.0, rs)))))
                blended = round(0.55 * sig + 0.45 * min(1.0, h.score * 10.0), 5)
                reranked.append(
                    VnNarrativeHit(
                        page_1based=h.page_1based,
                        quoted_span=h.quoted_span,
                        score=blended,
                        matched_tokens=h.matched_tokens,
                        verbatim_verified=h.verbatim_verified,
                        page_width=h.page_width,
                        page_height=h.page_height,
                        chunk_id=h.chunk_id,
                        retrieval_mode=f"{h.retrieval_mode}_rerank",
                        fts_rank=h.fts_rank,
                        dense_rank=h.dense_rank,
                        dense_score=h.dense_score,
                        rrf_score=h.rrf_score,
                        rerank_score=round(float(rs), 4),
                        text_source=h.text_source,
                        bbox=h.bbox,
                        ocr_bboxes=h.ocr_bboxes,
                        ocr_confidence=h.ocr_confidence,
                        ocr_model_fingerprint=h.ocr_model_fingerprint,
                        rotation=h.rotation,
                        reranker_invoked=True,
                    )
                )
            scored_hits = reranked
        except Exception:
            pass

    scored_hits.sort(key=lambda h: (h.score, -h.page_1based), reverse=True)
    top_score = scored_hits[0].score if scored_hits else 0.0
    picked: list[VnNarrativeHit] = []
    seen_pages: set[int] = set()
    for hit in scored_hits:
        if hit.page_1based in seen_pages:
            continue
        # Relative precision cutoff: do not attach weak secondary pages far below the top verified hit
        if picked and top_score > 0 and hit.score < top_score * 0.65:
            continue
        seen_pages.add(hit.page_1based)
        picked.append(hit)
        if len(picked) >= top_k:
            break
    return picked
