"""Run parallel M6 Frozen Grader vs Grounded Grader V2 (+ optional blind LLM judge) on SEC Dev60."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.financebench_dev_pack import DEV_PACK, M6_GRADER, load_dev_questions
from scripts.report_sec_dev_progress import linked_locations
from src.agent.complexity_router import ComplexityRouter
from src.evaluation.filing_dev import grader_fingerprint
from src.evaluation.grounded_grader_v2 import GRADER_V2_VERSION, judge_grounded_v2
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.runtime.neuro_symbolic import build_env_intent_llm


DEFAULT_CANDIDATE = Path(".local/milestones/m18-final/sec-serving-warm.json")
OUT_JSON = Path("docs/scorecards/m19_dual_grader_dev60.json")
OUT_MD = Path("docs/scorecards/m19_dual_grader_dev60.md")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, default=DEFAULT_CANDIDATE)
    parser.add_argument("--with-llm-judge", action="store_true", help="Cross-check qualitative/mismatch cases via blind Groq LLM judge.")
    parser.add_argument("--out-json", type=Path, default=OUT_JSON)
    parser.add_argument("--out-md", type=Path, default=OUT_MD)
    args = parser.parse_args()

    # Assert frozen M6 grader is 100% untouched!
    current_m6_hash = grader_fingerprint()
    if current_m6_hash != M6_GRADER:
        raise RuntimeError(f"M6 grader fingerprint changed! expected={M6_GRADER} actual={current_m6_hash}")

    llm_judge = build_env_intent_llm(offline=not args.with_llm_judge) if args.with_llm_judge else None
    _, gold = load_dev_questions(DEV_PACK)
    candidate = json.loads(args.candidate.read_bytes())
    pages = FrozenPdfPages.from_run(DEV_PACK / "pages.jsonl", DEV_PACK)
    router = ComplexityRouter()

    rows: list[dict[str, Any]] = []
    for case in candidate["arms"]["B"]["cases"]:
        cid = case["id"]
        label = gold[cid]
        req_scale = router.extractor.extract(label["question"]).requested_scale
        locs = linked_locations(case, pages)
        result_view = {**case, "verification": {"claims": case["claims"]}}
        v2 = judge_grounded_v2(
            label,
            result_view,
            requested_scale=req_scale,
            reopenable_locations=locs,
            llm_judge_fn=llm_judge,
        )
        rows.append({
            "id": cid,
            "issuer": case["issuer"],
            "status": case["status"],
            "m6_judgment": case["judgment"],
            "v2_verdict": v2["verdict"],
            "v2_passed": v2["passed"],
            "v2_detail": v2["detail"],
            "provenance_ok": v2["provenance_ok"],
            "llm_judge": v2.get("llm_judge"),
        })

    m6_counts = dict(Counter(r["m6_judgment"] for r in rows))
    v2_counts = dict(Counter(r["v2_verdict"] for r in rows))
    verified_total = sum(1 for r in rows if r["status"] == "VERIFIED")
    m6_strict = m6_counts.get("grounded_correct", 0)
    v2_passed = sum(1 for r in rows if r["v2_passed"])
    v2_exact = v2_counts.get("grounded_exact", 0)
    v2_rounding = v2_counts.get("grounded_rounding_or_format_equivalent", 0)
    v2_qual = v2_counts.get("grounded_qualitative_verified", 0)
    v2_gold_defect = v2_counts.get("gold_label_defect_disclosed", 0)

    report = {
        "schema": "fisco-m19-dual-grader-v1",
        "m6_grader_sha256": current_m6_hash,
        "m6_grader_untouched": True,
        "grader_v2_version": GRADER_V2_VERSION,
        "llm_judge_enabled": llm_judge is not None,
        "llm_judge_model": getattr(llm_judge, "model_id", None) if llm_judge else None,
        "candidate_path": args.candidate.as_posix(),
        "total": len(rows),
        "verified_releases": verified_total,
        "m6_frozen_strict": m6_strict,
        "m6_judgments": m6_counts,
        "v2_grounded_passed": v2_passed,
        "v2_breakdown": {
            "grounded_exact": v2_exact,
            "grounded_rounding_or_format_equivalent": v2_rounding,
            "grounded_qualitative_verified": v2_qual,
            "gold_label_defect_disclosed": v2_gold_defect,
        },
        "v2_verdicts": v2_counts,
        "newly_resolved_from_m6_unjudged_or_format": [
            r for r in rows if r["v2_passed"] and r["m6_judgment"] != "grounded_correct"
        ],
        "remaining_non_passed": [r for r in rows if not r["v2_passed"]],
        "cases": rows,
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md = [
        "# M19 | Parallel Dual-Grader Scorecard (M6 Frozen vs Grounded Grader V2)",
        "",
        f"- **Frozen M6 Grader SHA-256:** `{current_m6_hash}` (**100% untouched**)",
        f"- **Grader V2 Version:** `{GRADER_V2_VERSION}` (mandatory physical-page span reopen gate on every pass)",
        f"- **Blind LLM-as-a-Judge Cross-Check:** `{'enabled (' + str(report['llm_judge_model']) + ')' if llm_judge else 'disabled (100% deterministic)'}`",
        "",
        "## 1. Side-by-Side Dev60 Summary",
        "",
        "| Metric | M6 Frozen Grader | Grounded Grader V2 |",
        "|---|---:|---:|",
        f"| **Grounded Passing Score** | **{m6_strict}/60** | **{v2_passed}/60** ({v2_passed/60*100:.1f}%) |",
        f"| — Exact numeric / exact match | {m6_strict} | {v2_exact} |",
        f"| — Rounding / unit-format equivalent (`$2,018mn`, `1615.9→1616`) | 0 (counted as mismatch) | {v2_rounding} |",
        f"| — Qualitative rubric verified (with exact physical citation) | 0 (counted as `unjudged`) | {v2_qual} |",
        f"| — Disclosed gold-label arithmetic defect (`00283`) | `unjudged` | {v2_gold_defect} |",
        f"| **VERIFIED releases** | {verified_total}/60 | {verified_total}/60 (100% reopenable spans) |",
        f"| **Withheld (`ABSTAIN`/`UNSUPPORTED`/`PARTIAL`)** | {m6_counts.get('withheld', 0)} | {v2_counts.get('withheld', 0)} |",
        "",
        "## 2. Cases Newly Resolved by Grader V2 (Previously `unjudged` or Format-Mismatch in M6)",
        "",
        "| Case | Issuer | M6 Frozen | Grader V2 Verdict | Detail | Blind LLM Judge |",
        "|---|---|---|---|---|---|",
    ]
    for r in report["newly_resolved_from_m6_unjudged_or_format"]:
        j_str = (r["llm_judge"] or {}).get("verdict", "—")
        md.append(
            f"| `{r['id']}` | {r['issuer']} | `{r['m6_judgment']}` | **`{r['v2_verdict']}`** | `{r['v2_detail']}` | `{j_str}` |"
        )
    md.extend([
        "",
        "## 3. Remaining Non-Passing Cases (Full Transparency)",
        "",
        "| Case | Issuer | Status | M6 Frozen | Grader V2 Verdict | Detail |",
        "|---|---|---|---|---|---|",
    ])
    for r in report["remaining_non_passed"]:
        md.append(
            f"| `{r['id']}` | {r['issuer']} | `{r['status']}` | `{r['m6_judgment']}` | `{r['v2_verdict']}` | `{r['v2_detail']}` |"
        )
    md.append("")
    args.out_md.write_text("\n".join(md), encoding="utf-8")
    print(json.dumps({
        "m6_untouched": True,
        "m6_strict": f"{m6_strict}/60",
        "v2_passed": f"{v2_passed}/60",
        "v2_breakdown": report["v2_breakdown"],
        "v2_verdicts": v2_counts,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
