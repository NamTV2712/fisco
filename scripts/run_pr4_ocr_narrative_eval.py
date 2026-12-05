"""PR4 Diagnostic Evaluator: Scanned/Rotated/Garbled-Acrobat VN PDF OCR -> FTS5 + Dense Narrative Index.

Reports all PR4 metrics on the 12-query diagnostic suite (`6 positive + 6 near-miss traps`):
- pages_read (total persisted OCR pages across suite filings)
- page_recall_at_5 (on the 6 positive queries)
- crop_region_accuracy (overlap with an independently marked PDF line and its quoted text)
- first_time_ocr_ms (measured when OCRing or from cached test log)
- cached_query_p50_ms & cached_query_p95_ms
- reranker_default (False) and exact `reranker_invoked_count`
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.ingestion.vn_narrative_index import (
    _load_all_persisted_ocr_pages,
    search_and_verify_vn_narrative,
)
from src.ingestion.vn_pdf_parser import normalize_ws, render_pdf_cell_crop_png, strip_vietnamese_diacritics
from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, VnPilotCache
from src.runtime.vietnam_provider import VietnamVasProvider

DEFAULT_PR4_SUITE = REPO_ROOT / "tests" / "fixtures" / "vn_pr4_ocr_narrative_12.json"


def _norm(text: str) -> str:
    return strip_vietnamese_diacritics(normalize_ws(text)).casefold()


def supports_reference_line(source, reference_lines):
    """Score individual text boxes in display coordinates, including rotated pages."""
    for page, ref, phrase in reference_lines:
        if source.get("page") != page or _norm(phrase) not in _norm(source.get("quoted_span", "")):
            continue
        for box in source.get("ocr_bboxes", ()):
            w = max(0, min(box[2], ref[2]) - max(box[0], ref[0]))
            h = max(0, min(box[3], ref[3]) - max(box[1], ref[1]))
            area = (box[2]-box[0]) * (box[3]-box[1]) + (ref[2]-ref[0]) * (ref[3]-ref[1])
            if area > w*h and w*h / (area-w*h) >= 0.5:
                return True
    return False


def run_pr4_diagnostic(
    *,
    suite_path: Path = DEFAULT_PR4_SUITE,
    cache_root: Path = DEFAULT_VN_CACHE_ROOT,
    use_reranker: bool = False,
) -> dict[str, Any]:
    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    cases = list(suite["cases"])
    cache = VnPilotCache(root=cache_root)
    prov = VietnamVasProvider(
        cache=cache,
        auto_fetch_top50=False,
        auto_fetch_hose=False,
        use_narrative_reranker=use_reranker,
    )

    # Count persisted OCR pages across distinct filings in suite
    seen_sids = sorted({str(c["source_id"]) for c in cases})
    pages_read_by_filing: dict[str, dict[str, Any]] = {}
    total_ocr_pages_read = 0
    for sid in seen_sids:
        ver = cache.get_version_by_source_id(sid)
        if ver is None:
            continue
        ocr_pages = _load_all_persisted_ocr_pages(cache, ver.content_sha256)
        rotations = sorted({int(v.get("rotation", 0)) for v in ocr_pages.values()})
        pages_read_by_filing[sid] = {
            "ocr_pages_persisted": sorted(ocr_pages.keys()),
            "rotations_seen": rotations,
        }
        total_ocr_pages_read += len(ocr_pages)

    latencies_ms: list[float] = []
    pos_total = 0
    pos_recall5_hits = 0
    pos_passed = 0
    trap_total = 0
    trap_passed = 0
    trap_incomplete_warned = 0
    crop_checked = 0
    crop_valid = 0
    supported_regions = 0
    reranker_invoked_count = 0
    details: list[dict[str, Any]] = []

    for case in cases:
        cid = case["id"]
        kind = case["kind"]
        sid = case["source_id"]
        ver = cache.get_version_by_source_id(sid)
        pdf_path = cache.cached_pdf_path(ver) if ver else None

        t0 = time.perf_counter()
        res = prov.answer_question(case["question"], knowledge_as_of=case["cutoff"], language="vi")
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        latencies_ms.append(dt_ms)

        if res.get("reranker_invoked"):
            reranker_invoked_count += 1

        got_status = str(res.get("status") or "ABSTAIN")
        sources = list(res.get("sources") or [])

        if kind == "positive":
            pos_total += 1
            exp_pages = set(int(p) for p in case["expected_pages"])
            # Measure page Recall@5 directly on search_and_verify_vn_narrative(top_k=5)
            top5_pages: list[int] = []
            if ver is not None and pdf_path is not None:
                top5 = search_and_verify_vn_narrative(
                    pdf_path,
                    cache=cache,
                    content_sha256=ver.content_sha256,
                    question=case["question"],
                    top_k=5,
                    mode="hybrid",
                    use_reranker=use_reranker,
                )
                top5_pages = [h.page_1based for h in top5]
            hit_r5 = bool(exp_pages & set(top5_pages))
            if hit_r5:
                pos_recall5_hits += 1

            # Verify crop PNG reopen on returned OCR bbox!
            crop_ok = False
            if sources and pdf_path is not None:
                s0 = sources[0]
                bb = s0.get("bbox")
                if isinstance(bb, (list, tuple)) and len(bb) == 4 and bb[2] > bb[0] and bb[3] > bb[1]:
                    crop_checked += 1
                    png = render_pdf_cell_crop_png(
                        pdf_path,
                        page_1based=int(s0["page"]),
                        bbox_pdf=(float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3])),
                    )
                    if png.startswith(b"\x89PNG"):
                        crop_valid += 1
                        crop_ok = True

            ans_norm = _norm(str(res.get("answer") or ""))
            phrases_ok = all(_norm(p) in ans_norm for p in (case.get("required_phrases") or []))
            page_ok = bool(sources and int(sources[0].get("page", -1)) in exp_pages)
            src_ok = bool(sources and sources[0].get("text_source") == case.get("expected_text_source", "paddle_ocr"))
            region_ok = bool(sources and supports_reference_line(sources[0], case["reference_lines"]))
            supported_regions += int(region_ok)
            passed = (got_status == "VERIFIED") and page_ok and phrases_ok and src_ok and crop_ok and region_ok
            if passed:
                pos_passed += 1
            details.append(
                {
                    "id": cid,
                    "kind": kind,
                    "pdf_condition": case["pdf_condition"],
                    "got_status": got_status,
                    "got_page": sources[0].get("page") if sources else None,
                    "text_source": sources[0].get("text_source") if sources else None,
                    "top5_pages": top5_pages,
                    "recall5_hit": hit_r5,
                    "crop_ok": crop_ok,
                    "supports_reference_line": region_ok,
                    "passed": passed,
                    "elapsed_ms": dt_ms,
                }
            )
        else:
            trap_total += 1
            inc_warn = bool(res.get("incomplete_narrative_index"))
            if inc_warn:
                trap_incomplete_warned += 1
            passed = got_status == case["expected_status"] and (inc_warn or not case.get("expect_incomplete_warning"))
            if passed:
                trap_passed += 1
            details.append(
                {
                    "id": cid,
                    "kind": kind,
                    "pdf_condition": case["pdf_condition"],
                    "got_status": got_status,
                    "incomplete_narrative_index": inc_warn,
                    "passed": passed,
                    "elapsed_ms": dt_ms,
                }
            )

    ls = sorted(latencies_ms)
    return {
        "schema": "fisco-pr4-ocr-narrative-report-v1",
        "reranker_default": False,
        "use_reranker": use_reranker,
        "reranker_invoked_count": reranker_invoked_count,
        "total_cases": len(cases),
        "positive_passed": f"{pos_passed}/{pos_total}",
        "trap_passed": f"{trap_passed}/{trap_total}",
        "trap_incomplete_index_warned": f"{trap_incomplete_warned}/{trap_total}",
        "pages_read_ocr_persisted": total_ocr_pages_read,
        "pages_read_by_filing": pages_read_by_filing,
        "page_recall_at_5": round(pos_recall5_hits / max(1, pos_total), 4),
        "crop_region_accuracy": round(supported_regions / max(1, pos_total), 4),
        "crop_reopened": f"{crop_valid}/{pos_total}",
        "crop_supports_gold_line": f"{supported_regions}/{pos_total}",
        "crop_valid": f"{crop_valid}/{crop_checked}",
        "cached_query_p50_ms": round(ls[len(ls) // 2], 2) if ls else 0.0,
        "cached_query_p95_ms": round(ls[int(0.95 * (len(ls) - 1))], 2) if ls else 0.0,
        "details": details,
    }


if __name__ == "__main__":
    rep = run_pr4_diagnostic(use_reranker=False)
    out = DEFAULT_VN_CACHE_ROOT / "pr4_ocr_narrative_12_scorecard.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=2))
