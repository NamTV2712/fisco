"""M4 VN 2x2 Corpus-by-Reader Disclosure Evaluation (original vs expanded corpus x legacy vs dynamic reader).

Evaluates all 8 PARTIAL two-period variance cases in `tests/fixtures/vn_validation_30_suite.json`
across the 4 development-exposed VN validation issuers (MSN, GAS, DGC, BID), keeping all 8 in the
denominator and recording missing or scope-mismatched disclosures explicitly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, VnPilotCache
from src.runtime.variance_explainer import explain_metric_change
from src.runtime.vietnam_provider import VietnamVasProvider

DEFAULT_VAL_SUITE = REPO_ROOT / "tests" / "fixtures" / "vn_validation_30_suite.json"
DEFAULT_MANIFEST = REPO_ROOT / "docs" / "scorecards" / "m4_vn_expanded_manifest.json"
DEFAULT_OUT = REPO_ROOT / "docs" / "scorecards" / "m4_vn_2x2_ablation.json"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def run_2x2_vn_disclosure_eval(
    *,
    suite_path: Path = DEFAULT_VAL_SUITE,
    manifest_path: Path = DEFAULT_MANIFEST,
    cache_root: Path = DEFAULT_VN_CACHE_ROOT,
) -> dict[str, Any]:
    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    variance_cases = [c for c in suite["cases"] if c.get("eval_mode") == "variance_explain"]

    # Verify manifest file hashes for all locally cached expanded disclosures
    expanded_docs: list[dict[str, Any]] = []
    for doc in manifest["documents"]:
        lp = REPO_ROOT / doc["local_path"]
        exists = lp.is_file()
        actual_sha = f"sha256:{_sha256_file(lp)}" if exists else None
        expanded_docs.append({
            **doc, "local_path": str(lp), "exists": exists, "verified_sha256": actual_sha,
            "hash_matches": bool(actual_sha and actual_sha == doc.get("content_sha256")),
        })

    cache = VnPilotCache(root=cache_root)
    prov = VietnamVasProvider(cache=cache, auto_fetch_top50=False, auto_fetch_hose=False,
                             use_narrative_reranker=False, companion_manifest_path=None)

    arms_spec = [
        ("arm0_legacy_original", True, None),
        ("arm1_dynamic_original", False, None),
        ("arm2_legacy_expanded", True, expanded_docs),
        ("arm3_dynamic_expanded", False, expanded_docs),
    ]

    arms_out: dict[str, Any] = {}
    for arm_name, legacy_flag, companions in arms_spec:
        case_rows: list[dict[str, Any]] = []
        complete_count = 0
        partial_count = 0
        complete_issuers: set[str] = set()
        for case in variance_cases:
            res = explain_metric_change(
                ticker=case["variance_ticker"],
                metric_id=case["variance_metric_id"],
                prior_period=case["prior_period"],
                current_period=case["current_period"],
                market="VN_HOSE",
                scope=case["expected_scope"],
                require_explanation=True,
                vn_provider=prov,
                knowledge_as_of=case["cutoff"],
                language="vi",
                use_reranker=False,
                companion_disclosures=companions,
                use_legacy_fixed_topics=legacy_flag,
            )
            st = res.get("status")
            expl_st = str(res.get("explanation_status") or "")
            is_complete = st == "VERIFIED" and expl_st.casefold() == "verified"
            if is_complete:
                complete_count += 1
                complete_issuers.add(case["issuer"])
            elif st == "PARTIAL":
                partial_count += 1
            explanations = res.get("management_explanations") or []
            top_expl = explanations[0] if explanations else None
            case_rows.append(
                {
                    "id": case["id"],
                    "issuer": case["issuer"],
                    "metric_id": case["variance_metric_id"],
                    "status": st,
                    "explanation_status": expl_st,
                    "complete": is_complete,
                    "explanation_source_id": top_expl.get("source_id") if top_expl else None,
                    "explanation_page": top_expl.get("page") if top_expl else None,
                    "explanation_quote": (top_expl.get("quoted_span") or "")[:360] if top_expl else None,
                    "rejected_count": len(res.get("rejected_explanation_candidates") or []),
                }
            )
        arms_out[arm_name] = {
            "legacy_fixed_topics": legacy_flag,
            "corpus": "expanded" if companions is not None else "original",
            "denominator": len(variance_cases),
            "complete": complete_count,
            "partial": partial_count,
            "complete_issuers": sorted(complete_issuers),
            "cases": case_rows,
        }

    # Verify explicit document pin STILL restricts to original BCTC even when expanded corpus is available!
    pin_check_case = variance_cases[0]  # VAL_VAR_MSN_REV
    pinned_res = explain_metric_change(
        ticker=pin_check_case["variance_ticker"],
        metric_id=pin_check_case["variance_metric_id"],
        prior_period=pin_check_case["prior_period"],
        current_period=pin_check_case["current_period"],
        market="VN_HOSE",
        scope=pin_check_case["expected_scope"],
        selected_source_id=pin_check_case["expected_source_id"],
        require_explanation=True,
        vn_provider=prov,
        knowledge_as_of=pin_check_case["cutoff"],
        language="vi",
        companion_disclosures=expanded_docs,
        use_legacy_fixed_topics=False,
    )

    return {
        "schema": "fisco-m4-vn-2x2-ablation-v1",
        "milestone": "M4",
        "denominator": len(variance_cases),
        "issuers": sorted({c["issuer"] for c in variance_cases}),
        "arms": arms_out,
        "explicit_document_pin_check": {
            "case_id": pin_check_case["id"],
            "pinned_source_id": pin_check_case["expected_source_id"],
            "status": pinned_res.get("status"),
            "explanation_status": pinned_res.get("explanation_status"),
            "stayed_partial_as_required": pinned_res.get("status") == "PARTIAL",
        },
        "disclosure_availability_summary": {
            "MSN": "qualifying_official_disclosures_present (3/3: AR 2024 p.51/69/70 + Mgmt Explanation p.3)",
            "DGC": "no_qualifying_consolidated_revenue_explanation (Mgmt Explanation is parent-only separate PAT; AR has product table without causal sentence)",
            "BID": "no_qualifying_consolidated_explanation (AR p.33 CIR is standalone commercial bank with opposite direction 33.6%->33.5%; NII lacks causal prose)",
            "GAS": "official_ar_unavailable_waf_403 (HOSE filing is 2-page link notice to pvgas.com.vn which returns HTTP 403 WAF)",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run M4 VN 2x2 corpus-by-reader disclosure evaluation")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    report = run_2x2_vn_disclosure_eval()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {
        arm: f"{data['complete']}/{data['denominator']} complete ({data['complete_issuers']})"
        for arm, data in report["arms"].items()
    }
    print(json.dumps({"summary": summary, "pin_check": report["explicit_document_pin_check"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
