"""M22: Expanded 16-case multi-issuer VN companion audit (preserving original 8-case M11/M16 slice separately)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from scripts.run_vn_validation_30 import DEFAULT_VAL_SUITE, _assert_split_hygiene
from src.evaluation.benchmark_io import write_json_atomic
from src.ingestion.vn_companion_disclosures import (
    DEFAULT_COMPANION_MANIFEST,
    load_companion_disclosures,
    load_unavailable_companions,
    verify_companion_integrity_and_invalidation,
)
from src.ingestion.vn_pdf_store import VnPilotCache
from src.runtime.variance_explainer import (
    VarianceRequest,
    execute_variance_analysis,
    verify_management_explanation_passage,
)
from src.runtime.vietnam_provider import VietnamVasProvider


SEALED_VN_ISSUERS = frozenset({"CTG", "FRT", "REE", "SAB", "VND", "VPB"})
OUT_JSON = Path("docs/scorecards/m22_vn_expanded_audit.json")
OUT_MD = Path("docs/scorecards/m22_vn_expanded_audit.md")

M22_NEW_CASES: tuple[dict[str, Any], ...] = (
    {"id": "m22_vn_fpt_rev", "issuer": "FPT", "variance_metric_id": "revenue", "prior_period": "FY2023", "current_period": "FY2024", "expected_scope": "consolidated", "knowledge_as_of": "2025-05-15", "cohort": "m22_expanded_8"},
    {"id": "m22_vn_fpt_ni", "issuer": "FPT", "variance_metric_id": "net_income", "prior_period": "FY2023", "current_period": "FY2024", "expected_scope": "consolidated", "knowledge_as_of": "2025-05-15", "cohort": "m22_expanded_8"},
    {"id": "m22_vn_hpg_rev", "issuer": "HPG", "variance_metric_id": "revenue", "prior_period": "FY2023", "current_period": "FY2024", "expected_scope": "consolidated", "knowledge_as_of": "2025-05-15", "cohort": "m22_expanded_8"},
    {"id": "m22_vn_vnm_rev", "issuer": "VNM", "variance_metric_id": "revenue", "prior_period": "FY2023", "current_period": "FY2024", "expected_scope": "consolidated", "knowledge_as_of": "2025-05-15", "cohort": "m22_expanded_8"},
    {"id": "m22_vn_vnm_ni", "issuer": "VNM", "variance_metric_id": "net_income", "prior_period": "FY2023", "current_period": "FY2024", "expected_scope": "consolidated", "knowledge_as_of": "2025-05-15", "cohort": "m22_expanded_8"},
    {"id": "m22_vn_pnj_rev", "issuer": "PNJ", "variance_metric_id": "revenue", "prior_period": "FY2023", "current_period": "FY2024", "expected_scope": "consolidated", "knowledge_as_of": "2025-05-15", "cohort": "m22_expanded_8"},
    {"id": "m22_vn_pnj_ni", "issuer": "PNJ", "variance_metric_id": "net_income", "prior_period": "FY2023", "current_period": "FY2024", "expected_scope": "consolidated", "knowledge_as_of": "2025-05-15", "cohort": "m22_expanded_8"},
    {"id": "m22_vn_tcb_ni", "issuer": "TCB", "variance_metric_id": "net_income", "prior_period": "FY2023", "current_period": "FY2024", "expected_scope": "consolidated", "knowledge_as_of": "2025-05-15", "cohort": "m22_expanded_8"},
)


def _eval_cases(
    cases: list[dict[str, Any]],
    *,
    use_companions: bool,
    language: str,
) -> list[dict[str, Any]]:
    cache = VnPilotCache()
    provider = VietnamVasProvider(
        cache=cache,
        companion_manifest_path=DEFAULT_COMPANION_MANIFEST if use_companions else None,
        auto_fetch_hose=False,
        auto_fetch_top50=False,
        use_narrative_reranker=False,
    )
    rows: list[dict[str, Any]] = []
    for case in cases:
        req = VarianceRequest(
            market="VN",
            ticker=case["issuer"],
            metric_id=case["variance_metric_id"],
            prior_period=case["prior_period"],
            current_period=case["current_period"],
            scope=case.get("expected_scope", "consolidated"),
            knowledge_as_of=case.get("knowledge_as_of") or case.get("cutoff"),
            require_explanation=True,
            language=language,
        )
        res = execute_variance_analysis(req, vn_provider=provider)
        explanations = res.get("management_explanations") or []
        change = res.get("change") or {}
        direction = change.get("direction", "flat")
        checks = [
            verify_management_explanation_passage(
                item["quoted_span"],
                metric_id=case["variance_metric_id"],
                direction=direction,
                current_period=case["current_period"],
                target_scope=case.get("expected_scope", "consolidated"),
            )[0]
            for item in explanations
        ]
        source_available = any(item.get("available") for item in res.get("explanation_search", ()))
        passages_found = sum(int(item.get("passages_retrieved", 0)) for item in res.get("explanation_search", ()))
        supported = bool(res["status"] == "VERIFIED" and checks and all(checks))
        scope_or_causality_violations = sum(1 for ok in checks if not ok) if res["status"] == "VERIFIED" else 0
        rows.append({
            "id": case["id"],
            "cohort": case.get("cohort", "original_m11_8"),
            "issuer": case["issuer"],
            "metric": case["variance_metric_id"],
            "status": res["status"],
            "eligible_source_available": source_available,
            "required_passage_found": passages_found > 0,
            "passages_retrieved": passages_found,
            "explanations_count": len(explanations),
            "consolidated_explanation_supported": supported,
            "scope_or_causality_violations": scope_or_causality_violations,
            "explanation_sources": sorted({str(item.get("source_id") or item.get("document_id") or "") for item in explanations}),
        })
    return rows


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "total": len(rows),
        "complete": sum(1 for r in rows if r["consolidated_explanation_supported"]),
        "issuers_tested": sorted({r["issuer"] for r in rows}),
        "issuers_with_complete": sorted({r["issuer"] for r in rows if r["consolidated_explanation_supported"]}),
        "scope_or_causality_violations": sum(r["scope_or_causality_violations"] for r in rows),
        "funnel": {
            "eligible_source_available": sum(1 for r in rows if r["eligible_source_available"]),
            "required_passage_found": sum(1 for r in rows if r["required_passage_found"]),
            "consolidated_explanation_supported": sum(1 for r in rows if r["consolidated_explanation_supported"]),
        },
    }


def _render_md(report: dict[str, Any]) -> str:
    orig = report["cohorts"]["original_m11_8"]
    new8 = report["cohorts"]["m22_expanded_8"]
    comb = report["cohorts"]["combined_16"]
    base = report["baseline_without_companions_16"]
    par = report["vi_en_parity"]

    lines = [
        "# M22 Expanded Multi-Issuer VN Companion Audit",
        "",
        f"- **Official Verified Companion PDFs:** `{report['provenance_summary']['acquired_verified_count']}` across `{len(report['provenance_summary']['acquired_issuers'])}` dev-exposed VN issuers ({', '.join(report['provenance_summary']['acquired_issuers'])})",
        f"- **Sealed VN Issuers Touched:** `0` (`CTG, FRT, REE, SAB, VND, VPB` remain 100% closed)",
        f"- **Unavailable Sources Disclosed Transparently:** `{report['provenance_summary']['unavailable_count']}` (`GAS` link notice & HTTP 403)",
        "",
        "## 1. Cohort Summary (Strict Scope + Causality Verification)",
        "",
        "| Cohort | Complete Consolidated Explanations | Issuers With Complete | Scope / Causality Violations | Funnel (Source -> Passage -> Supported) |",
        "|---|---:|---|---:|---|",
        f"| Baseline (No Companions, 16 cases) | {base['complete']}/{base['total']} | {', '.join(base['issuers_with_complete']) or 'None'} | {base['scope_or_causality_violations']} | {base['funnel']['eligible_source_available']} -> {base['funnel']['required_passage_found']} -> {base['funnel']['consolidated_explanation_supported']} |",
        f"| Original M11/M16 Slice (Preserved Separately) | {orig['complete']}/{orig['total']} | {', '.join(orig['issuers_with_complete'])} | {orig['scope_or_causality_violations']} | {orig['funnel']['eligible_source_available']} -> {orig['funnel']['required_passage_found']} -> {orig['funnel']['consolidated_explanation_supported']} |",
        f"| **New M22 Multi-Issuer Slice (5 New Issuers)** | **{new8['complete']}/{new8['total']}** | **{', '.join(new8['issuers_with_complete'])}** | **{new8['scope_or_causality_violations']}** | {new8['funnel']['eligible_source_available']} -> {new8['funnel']['required_passage_found']} -> {new8['funnel']['consolidated_explanation_supported']} |",
        f"| **Combined 16-Case Multi-Issuer Audit** | **{comb['complete']}/{comb['total']}** | **{', '.join(comb['issuers_with_complete'])} ({len(comb['issuers_with_complete'])} issuers)** | **{comb['scope_or_causality_violations']}** | {comb['funnel']['eligible_source_available']} -> {comb['funnel']['required_passage_found']} -> {comb['funnel']['consolidated_explanation_supported']} |",
        "",
        f"## 2. VI / EN Parity: **{par['matched']}/{par['total']}** (`vi_complete={par['vi_complete']}`, `en_complete={par['en_complete']}`)",
        "",
        "## 3. Per-Case Outcomes (16 Cases)",
        "",
        "| Case ID | Cohort | Issuer | Metric | Status | Supported | Sources |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in report["cases_vi"]:
        lines.append(
            f"| `{r['id']}` | `{r['cohort']}` | `{r['issuer']}` | `{r['metric']}` | `{r['status']}` | `{r['consolidated_explanation_supported']}` | {', '.join(r['explanation_sources']) or '—'} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    locked = json.loads(DEFAULT_VAL_SUITE.read_bytes())["cases"]
    _assert_split_hygiene(locked)
    orig_8 = [{**c, "cohort": "original_m11_8"} for c in locked if c.get("eval_mode") == "variance_explain"]
    all_16 = orig_8 + list(M22_NEW_CASES)

    # Enforce strict split hygiene across all 16 cases and companion catalog
    for c in all_16:
        if c["issuer"].upper() in SEALED_VN_ISSUERS:
            raise RuntimeError(f"Sealed VN issuer forbidden: {c['issuer']}")

    cache = VnPilotCache()
    companions = load_companion_disclosures(DEFAULT_COMPANION_MANIFEST)
    unavailable = load_unavailable_companions(DEFAULT_COMPANION_MANIFEST)
    integrity_rows: list[dict[str, Any]] = []
    for doc in companions.values():
        if doc.ticker.upper() in SEALED_VN_ISSUERS:
            raise RuntimeError(f"Sealed VN issuer in companion manifest: {doc.ticker}")
        ok, code = verify_companion_integrity_and_invalidation(doc, doc.local_path(cache.root), cached_derived_sha256=doc.sha256)
        integrity_rows.append({
            "source_id": doc.source_id,
            "ticker": doc.ticker,
            "scope": doc.scope,
            "published_date": doc.published.isoformat(),
            "source_role": doc.source_role,
            "sha256": doc.sha256,
            "integrity_ok": ok,
            "integrity_code": code,
        })

    if not all(r["integrity_ok"] for r in integrity_rows):
        bad = [r["source_id"] for r in integrity_rows if not r["integrity_ok"]]
        raise RuntimeError(f"Companion SHA-256 verification failed for: {bad}")

    base_16 = _eval_cases(all_16, use_companions=False, language="vi")
    vi_16 = _eval_cases(all_16, use_companions=True, language="vi")
    en_16 = _eval_cases(all_16, use_companions=True, language="en")

    parity_matched = sum(
        1
        for a, b in zip(vi_16, en_16, strict=True)
        if a["status"] == b["status"] and a["consolidated_explanation_supported"] == b["consolidated_explanation_supported"]
    )

    report = {
        "schema": "fisco-m22-vn-expanded-audit-v1",
        "sealed_issuers_untouched": sorted(SEALED_VN_ISSUERS),
        "provenance_summary": {
            "acquired_verified_count": len(integrity_rows),
            "acquired_issuers": sorted({r["ticker"] for r in integrity_rows}),
            "unavailable_count": len(unavailable),
            "all_sha256_verified": all(r["integrity_ok"] for r in integrity_rows),
        },
        "baseline_without_companions_16": _summarize(base_16),
        "cohorts": {
            "original_m11_8": _summarize([r for r in vi_16 if r["cohort"] == "original_m11_8"]),
            "m22_expanded_8": _summarize([r for r in vi_16 if r["cohort"] == "m22_expanded_8"]),
            "combined_16": _summarize(vi_16),
        },
        "vi_en_parity": {
            "matched": parity_matched,
            "total": len(vi_16),
            "vi_complete": sum(1 for r in vi_16 if r["consolidated_explanation_supported"]),
            "en_complete": sum(1 for r in en_16 if r["consolidated_explanation_supported"]),
        },
        "cases_vi": vi_16,
        "cases_en": en_16,
        "acquired_companions": integrity_rows,
    }
    write_json_atomic(OUT_JSON, report)
    OUT_MD.write_text(_render_md(report), encoding="utf-8")
    print(json.dumps({
        "acquired_companions": report["provenance_summary"],
        "cohorts": report["cohorts"],
        "vi_en_parity": report["vi_en_parity"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
