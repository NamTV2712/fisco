"""Matched-writer M5 paired evaluation, 10,000-sample issuer-cluster bootstrap, and promotion gate analysis."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from src.evaluation.replay_comparison import (
    claim_linked_zero_based_pages,
    compare_versioned_runs,
    evaluate_final_result_and_format,
    load_validated_score,
)
from src.decision.requirement_extractor import EvidenceRequirementExtractor


def _load_jsonl(path: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    manifest: dict[str, Any] = {}
    rows: dict[str, dict[str, Any]] = {}
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            item = json.loads(line)
            if item.get("type") == "manifest":
                manifest = item
            elif item.get("type") in {"prediction", "timing"}:
                rows[item["case_id"]] = item
    return manifest, rows


def _issuer_cluster(label_row: dict[str, Any]) -> str:
    company = label_row.get("company")
    if isinstance(company, str) and company.strip():
        return company.strip()
    evs = label_row.get("evidence") or []
    if evs and isinstance(evs[0].get("doc_name"), str):
        return evs[0]["doc_name"].split("_")[0]
    return "UNKNOWN"


def _paired_cluster_bootstrap(
    base_hits: dict[str, int],
    chal_hits: dict[str, int],
    clusters: dict[str, str],
    *,
    n_boot: int = 10_000,
    seed: int = 20261124,
) -> dict[str, Any]:
    by_cluster: dict[str, list[str]] = defaultdict(list)
    for cid, cl in clusters.items():
        by_cluster[cl].append(cid)
    cluster_names = sorted(by_cluster)
    rng = random.Random(seed)
    k = len(cluster_names)
    diffs: list[int] = []
    for _ in range(n_boot):
        sample = [cluster_names[rng.randrange(k)] for _ in range(k)]
        delta = 0
        for cl in sample:
            for cid in by_cluster[cl]:
                delta += chal_hits[cid] - base_hits[cid]
        diffs.append(delta)
    arr = np.asarray(diffs, dtype=np.float64)
    return {
        "n_boot": n_boot,
        "seed": seed,
        "cluster_count": k,
        "observed_delta": sum(chal_hits[c] - base_hits[c] for c in base_hits),
        "ci95_low": round(float(np.percentile(arr, 2.5)), 4),
        "ci95_high": round(float(np.percentile(arr, 97.5)), 4),
    }


def _policy_metrics(
    *,
    policy: str,
    run_dir: Path,
    labels: dict[str, dict[str, Any]],
    extractor: EvidenceRequirementExtractor,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    score_path = run_dir / f"{policy}.score.json"
    pred_path = run_dir / f"{policy}.jsonl"
    timing_path = run_dir / f"{policy}.timing.jsonl"
    score_doc = load_validated_score(score_path)
    manifest, preds = _load_jsonl(pred_path)
    _, timings = _load_jsonl(timing_path)

    overall = score_doc["groups"]["overall"]
    verified_ids: list[str] = []
    verified_issuers: set[str] = set()
    citation_complete = 0
    claim_linked_complete = 0
    retrieved_union_complete = 0
    retriever_invoked_cases = 0
    typed_exact = 0
    typed_total = 0
    format_adherent = 0
    format_total = 0
    format_misses: list[dict[str, Any]] = []
    call_ms: list[float] = []
    fts_calls = 0
    minilm_pairs = 0
    escalation_triggers: dict[str, int] = defaultdict(int)
    escalation_outcomes: dict[str, int] = defaultdict(int)
    added_evidence_total = 0
    total_retrieve_calls = 0

    for cid, row in sorted(preds.items()):
        ans = row["answer"]
        gold_pages = {
            (ev["doc_name"], int(ev["evidence_page_num"]))
            for ev in labels[cid].get("evidence", [])
            if ev.get("doc_name") and ev.get("evidence_page_num") is not None
        }
        linked = claim_linked_zero_based_pages(ans)
        if gold_pages and gold_pages.issubset(linked):
            claim_linked_complete += 1

        t_row = timings.get(cid, {})
        ret_calls = [c for c in t_row.get("retriever_calls", []) if c.get("method") == "retrieve"]
        if ret_calls:
            retriever_invoked_cases += 1
            union_top10 = {
                (cand.get("document_id"), cand.get("page_number"))
                for c in ret_calls
                for cand in c.get("candidates", [])[:10]
            }
            if gold_pages and gold_pages.issubset(union_top10):
                retrieved_union_complete += 1
            for c in ret_calls:
                total_retrieve_calls += 1
                call_ms.append(float(c["total_ms"]))
                if int(c.get("sparse_hit_count", 0)) > 0 or (c.get("stages_ms") or {}).get("sparse_search_ms", 0) > 0:
                    fts_calls += 1
                minilm_pairs += int(c.get("rerank_pair_count", 0))
                if "escalation_trigger" in c:
                    escalation_triggers[str(c["escalation_trigger"])] += 1
                if "escalation_outcome" in c:
                    escalation_outcomes[str(c["escalation_outcome"])] += 1
                added_evidence_total += int(c.get("added_evidence_count", 0))

        if ans.get("status") == "VERIFIED":
            verified_ids.append(cid)
            verified_issuers.add(_issuer_cluster(labels[cid]))
            claims = (ans.get("verification") or {}).get("claims", [])
            if claims and all(c.get("status") == "SUPPORTED" and c.get("source_ids") for c in claims):
                citation_complete += 1
            req = extractor.extract(row["question"])
            ev = evaluate_final_result_and_format(
                question=row["question"],
                answer=ans.get("answer", ""),
                gold_answer=labels[cid].get("answer", ""),
                requested_scale=req.requested_scale,
            )
            if ev["typed_scored"]:
                typed_total += 1
                if ev["typed_final_result_exact"]:
                    typed_exact += 1
            if ev["requested_format_adherent"] is not None:
                format_total += 1
                if ev["requested_format_adherent"]:
                    format_adherent += 1
                else:
                    format_misses.append({
                        "case_id": cid,
                        "gold": labels[cid].get("answer"),
                        "answer": ans.get("answer", ""),
                    })

    p50 = round(float(np.percentile(call_ms, 50)), 2) if call_ms else 0.0
    p95 = round(float(np.percentile(call_ms, 95)), 2) if call_ms else 0.0
    summary = {
        "policy": policy,
        "answer_model_id": manifest.get("answer_model_id"),
        "provider_limits": manifest.get("provider_limits"),
        "prediction_sha256": score_doc["prediction_sha256"],
        "status_counts": overall["status_counts"],
        "verified_count": len(verified_ids),
        "verified_case_ids": verified_ids,
        "verified_issuers": sorted(verified_issuers),
        "verified_issuer_count": len(verified_issuers),
        "citation_complete_on_verified": {"numerator": citation_complete, "denominator": len(verified_ids)},
        "route_eligible_count": overall["route_eligible_count"],
        "retriever_invoked_cases": retriever_invoked_cases,
        "total_retrieve_calls": total_retrieve_calls,
        "retrieved_top10_union_complete": {"numerator": retrieved_union_complete, "denominator": retriever_invoked_cases},
        "returned_sources_all_gold_pages": overall["all_gold_evidence_pages_present"],
        "claim_linked_sources_all_gold_pages": claim_linked_complete,
        "typed_final_result_exact_on_verified": {"numerator": typed_exact, "denominator": typed_total},
        "requested_format_adherent_on_verified": {"numerator": format_adherent, "denominator": format_total},
        "format_misses": format_misses,
        "isolated_call_p50_ms": p50,
        "isolated_call_p95_ms": p95,
        "fts5_calls": fts_calls,
        "minilm_pairs": minilm_pairs,
        "escalation_triggers": dict(escalation_triggers),
        "escalation_outcomes": dict(escalation_outcomes),
        "added_evidence_total": added_evidence_total,
    }
    return summary, preds


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, required=True)
    parser.add_argument("--challenger-dir", type=Path, required=True)
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--policies",
        nargs="+",
        default=["statement", "dense", "hybrid_statement", "adaptive_v2_no_rerank", "adaptive_v2", "hybrid_statement_rerank"],
    )
    args = parser.parse_args()

    labels = json.loads(args.labels.read_text(encoding="utf-8"))
    extractor = EvidenceRequirementExtractor()

    # 1. Matched-writer old vs repaired answer-stack comparison (statement vs statement)
    stack_cmp = compare_versioned_runs(
        baseline_score_path=args.baseline_dir / "statement.score.json",
        baseline_pred_path=args.baseline_dir / "statement.jsonl",
        baseline_timing_path=args.baseline_dir / "statement.timing.jsonl",
        challenger_score_path=args.challenger_dir / "statement.score.json",
        challenger_pred_path=args.challenger_dir / "statement.jsonl",
        challenger_timing_path=args.challenger_dir / "statement.timing.jsonl",
        labels_path=args.labels,
    )
    _, old_preds = _load_jsonl(args.baseline_dir / "statement.jsonl")

    # 2. Frozen improved stack across all policies
    policy_summaries: dict[str, dict[str, Any]] = {}
    policy_preds: dict[str, dict[str, dict[str, Any]]] = {}
    for pol in args.policies:
        summary, preds = _policy_metrics(policy=pol, run_dir=args.challenger_dir, labels=labels, extractor=extractor)
        policy_summaries[pol] = summary
        policy_preds[pol] = preds

    # Diff old statement vs new statement (every changed case for blinded review)
    new_stmt_preds = policy_preds["statement"]
    changed_cases: list[dict[str, Any]] = []
    for cid in sorted(new_stmt_preds):
        old_ans = old_preds[cid]["answer"]
        new_ans = new_stmt_preds[cid]["answer"]
        if old_ans.get("status") != new_ans.get("status") or old_ans.get("answer") != new_ans.get("answer"):
            changed_cases.append({
                "case_id": cid,
                "issuer": _issuer_cluster(labels[cid]),
                "question": new_stmt_preds[cid]["question"],
                "gold_answer": labels[cid].get("answer"),
                "old_status": old_ans.get("status"),
                "new_status": new_ans.get("status"),
                "old_answer": old_ans.get("answer"),
                "new_answer": new_ans.get("answer"),
                "change_kind": (
                    "format_repair"
                    if old_ans.get("status") == "VERIFIED" and new_ans.get("status") == "VERIFIED"
                    else "newly_verified"
                    if old_ans.get("status") != "VERIFIED" and new_ans.get("status") == "VERIFIED"
                    else "status_change"
                ),
            })

    # 3. 10,000 paired issuer-cluster bootstrap vs statement + promotion gate
    clusters = {cid: _issuer_cluster(labels[cid]) for cid in new_stmt_preds}
    stmt_hits = {cid: int(row["answer"].get("status") == "VERIFIED") for cid, row in new_stmt_preds.items()}
    stmt_p95 = policy_summaries["statement"]["isolated_call_p95_ms"] or 1.0
    stmt_allev = policy_summaries["statement"]["retrieved_top10_union_complete"]["numerator"]

    gate_results: dict[str, dict[str, Any]] = {}
    for pol in args.policies:
        if pol == "statement":
            continue
        p_sum = policy_summaries[pol]
        chal_hits = {cid: int(row["answer"].get("status") == "VERIFIED") for cid, row in policy_preds[pol].items()}
        boot = _paired_cluster_bootstrap(stmt_hits, chal_hits, clusters, n_boot=10_000, seed=20261124)
        gained_cases = [cid for cid in stmt_hits if chal_hits[cid] == 1 and stmt_hits[cid] == 0]
        lost_cases = [cid for cid in stmt_hits if chal_hits[cid] == 0 and stmt_hits[cid] == 1]
        gained_issuers = sorted({clusters[cid] for cid in gained_cases})
        p95_ratio = round(p_sum["isolated_call_p95_ms"] / stmt_p95, 3)
        allev_delta = p_sum["retrieved_top10_union_complete"]["numerator"] - stmt_allev
        cit_ok = (
            p_sum["citation_complete_on_verified"]["numerator"]
            == p_sum["citation_complete_on_verified"]["denominator"]
        )
        answer_changed_cases = [
            cid for cid in sorted(new_stmt_preds)
            if policy_preds[pol][cid]["answer"].get("answer") != new_stmt_preds[cid]["answer"].get("answer")
        ]
        passes_gate = (
            boot["observed_delta"] >= 2
            and len(gained_issuers) >= 2
            and len(lost_cases) == 0
            and cit_ok
            and allev_delta >= 0
            and p95_ratio <= 1.25
        )
        gate_results[pol] = {
            "bootstrap": boot,
            "gained_cases": gained_cases,
            "lost_cases": lost_cases,
            "gained_issuers": gained_issuers,
            "answer_changed_cases": answer_changed_cases,
            "p95_vs_statement": p95_ratio,
            "allev_at_10_delta": allev_delta,
            "citation_complete_ok": cit_ok,
            "passes_promotion_gate": passes_gate,
        }

    report = {
        "schema": "filingscope-m5-paired-analysis-v1",
        "stack_comparison_matched_writer": stack_cmp,
        "changed_cases_old_vs_new_statement": changed_cases,
        "policies": policy_summaries,
        "promotion_gate_vs_statement": gate_results,
        "promote_any_challenger": any(g["passes_promotion_gate"] for g in gate_results.values()),
    }
    raw = json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    print(f"Wrote {args.output} (sha256:{sha})")
    print(f"writer_settings_matched={stack_cmp['writer_settings_matched']}")
    print(f"changed_cases={len(changed_cases)} newly_verified={sum(c['change_kind']=='newly_verified' for c in changed_cases)} format_repairs={sum(c['change_kind']=='format_repair' for c in changed_cases)}")
    for pol in args.policies:
        s = policy_summaries[pol]
        g = gate_results.get(pol)
        extra = f" | p95={g['p95_vs_statement']}x | delta={g['bootstrap']['observed_delta']} | gate={g['passes_promotion_gate']}" if g else " | DEFAULT"
        print(
            f"  {pol:24s} verified={s['verified_count']:2d} ({s['verified_issuer_count']} issuers) "
            f"AllEv@10={s['retrieved_top10_union_complete']['numerator']}/{s['retrieved_top10_union_complete']['denominator']} "
            f"retGold={s['returned_sources_all_gold_pages']:2d} claimGold={s['claim_linked_sources_all_gold_pages']:2d} "
            f"fmt={s['requested_format_adherent_on_verified']['numerator']}/{s['requested_format_adherent_on_verified']['denominator']} "
            f"p50/p95={s['isolated_call_p50_ms']:.1f}/{s['isolated_call_p95_ms']:.1f}ms "
            f"fts={s['fts5_calls']:2d} minilm={s['minilm_pairs']:3d}{extra}"
        )


if __name__ == "__main__":
    main()
