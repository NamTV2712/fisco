"""Compare isolated SEC development replays using the archived M6 judgments."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.financebench_dev_pack import DEV_PACK, M6_GRADER, verify_dev_pack
from src.retrieval.pdf_page_cache import FrozenPdfPages


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_bytes())


def _fold(text: str) -> str:
    return " ".join(text.split())


def linked_locations(case: dict[str, Any], pages: FrozenPdfPages) -> list[dict[str, Any]]:
    source_ids = {
        sid for claim in case["claims"] if claim["status"] == "SUPPORTED" for sid in claim["source_ids"]
    }
    locations = []
    for source in case["sources"]:
        if source["id"] not in source_ids:
            continue
        doc, page = source["document"], source["page"]
        physical = pages.get(doc, page - 1) if doc and isinstance(page, int) and page >= 1 else None
        if doc and isinstance(page, int) and source.get("pdf_extraction"):
            recovery = pages.cover_recovery(doc, page - 1)
            if recovery and recovery.method == source.get("pdf_extraction") and recovery.pdf_sha256 == source.get("pdf_sha256"):
                physical = recovery.text
        raw_value = _fold(source.get("value") or "")
        body = _fold(physical or "")
        start = body.find(raw_value) if raw_value else -1
        span = list(source.get("page_text_span") or ())
        located = start >= 0
        if len(span) == 2:
            captured = body[span[0]:span[1]]
            located = raw_value in captured if source.get("table_cell_id") else captured == raw_value
        locations.append({
            "source_id": source["id"], "document": doc, "pdf_sha256": pages.pdf_sha256.get(doc), "page_1based": page,
            "cell": [source.get("table_row"), source.get("table_column")],
            "quote_offsets_in_whitespace_normalized_page": span or ([start, start + len(raw_value)] if located else None),
            "physical_page_available": physical is not None,
            "printed_value_or_span_found": located,
            "pdf_bbox": source.get("pdf_bbox"), "pdf_extraction": source.get("pdf_extraction"),
        })
    return locations


def compare(candidate_path: Path, root: Path = DEV_PACK, baseline_path: Path | None = None) -> dict[str, Any]:
    manifest = verify_dev_pack(root)
    baseline = _read(baseline_path or root / "m6-archived-replay.json")
    candidate = _read(candidate_path)
    if candidate["grader_sha256"] != M6_GRADER or candidate["data_sha256"] != manifest["question_sha256"]:
        raise ValueError("Candidate differs from the frozen scoring inputs")
    before = baseline["arms"]["B"]
    after = candidate["arms"]["B"]
    old_by_id = {c["id"]: c for c in before["cases"]}
    new_ids = sorted(c["id"] for c in after["cases"])
    if sorted(old_by_id) != manifest["case_ids"] or new_ids != manifest["case_ids"]:
        raise ValueError("Scorecard requires all 60 paired cases")
    pages = FrozenPdfPages.from_run(root / "pages.jsonl", root)
    rows, gains, losses = [], [], []
    issuer_totals: dict[str, Counter[str]] = {}
    for case in after["cases"]:
        old = old_by_id[case["id"]]
        strict = case["judgment"] == "grounded_correct"
        old_strict = old["judgment"] == "grounded_correct"
        if strict and not old_strict:
            gains.append(case["id"])
        elif old_strict and not strict:
            losses.append(case["id"])
        issuer_totals.setdefault(case["issuer"], Counter()).update({
            "cases": 1, "baseline_strict": int(old_strict), "candidate_strict": int(strict),
            "baseline_verified": int(old["status"] == "VERIFIED"), "candidate_verified": int(case["status"] == "VERIFIED"),
        })
        rows.append({
            "id": case["id"], "issuer": case["issuer"],
            "diagnostic": case.get("diagnostic", {}),
            "baseline": {"status": old["status"], "judgment": old["judgment"], "sources": linked_locations(old, pages)},
            "candidate": {"status": case["status"], "judgment": case["judgment"], "sources": linked_locations(case, pages)},
            "gold_document_hit": case["gold_document_hit"],
            "ranked_pages": case["ranked_pages"],
            "baseline_ranked_pages": old["ranked_pages"],
            "baseline_gold_pages_in_first_five": old["gold_pages_in_first_five"],
            "baseline_gold_pages_total": old["gold_pages_total"],
            "gold_pages_in_first_five": case["gold_pages_in_first_five"],
            "gold_pages_total": case["gold_pages_total"],
        })
    return {
        "schema": "fisco-sec-dev-paired-v1", "grader_sha256": M6_GRADER, "question_sha256": manifest["question_sha256"],
        "candidate_source_sha256": candidate["source_sha256"],
        "baseline": before["summary"], "candidate": after["summary"],
        "strict_gains": gains, "strict_losses": losses, "issuers": issuer_totals, "cases": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.candidate, baseline_path=args.baseline)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print({k: v for k, v in result.items() if k not in {"cases", "issuers"}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
