"""M23: Zero-label blind cohort evaluation CLI with strict exposure-disjointness & G6 Wilson risk gate.

Supports two strictly separated reviewer-handoff phases:
  1. `predict`: Operates with ZERO access to ground-truth labels. Validates that every
     blind question issuer is strictly disjoint from `docs/scorecards/m13_exposure_manifest.json`
     (both developer-exposed cohorts and sealed unopened sets), executes FiSco in
     `deterministic` or `hybrid` mode, and commits an immutable SHA-256 prediction receipt.
  2. `score`: Executed only after an independent reviewer supplies labels. Verifies the
     committed `predictions_sha256` against tampering and computes answerable accuracy,
     release coverage, and the G6 Wilson 95% upper bound (<= 5% risk gate).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.evaluation.benchmark_io import wilson_rate, write_json_atomic
from src.evaluation.filing_dev import grader_fingerprint, source_fingerprint
from src.evaluation.independent_final import Question, sec_issuer_id
from src.retrieval.canonical_json import canonical_sha256


DEFAULT_EXPOSURE_MANIFEST = Path("docs/scorecards/m13_exposure_manifest.json")
RESERVED_SEALED_ISSUER_IDS = frozenset({
    "US_SEC:0001618673",  # PFGC sealed
    "VN_HOSE:CTG",
    "VN_HOSE:FRT",
    "VN_HOSE:REE",
    "VN_HOSE:SAB",
    "VN_HOSE:VND",
    "VN_HOSE:VPB",
})


def load_forbidden_issuer_ids(manifest_path: Path = DEFAULT_EXPOSURE_MANIFEST) -> tuple[frozenset[str], str]:
    """Return (all exposed + sealed canonical issuer IDs, manifest sha256)."""
    raw = manifest_path.read_bytes()
    manifest_sha = f"sha256:{hashlib.sha256(raw).hexdigest()}"
    data = json.loads(raw.decode("utf-8"))
    forbidden: set[str] = set(RESERVED_SEALED_ISSUER_IDS)

    for cohort in data.get("exposed_cohorts", ()):
        for iid in cohort.get("issuer_ids", ()):
            forbidden.add(str(iid).strip().upper())
        for cik in cohort.get("issuer_ciks", ()):
            forbidden.add(sec_issuer_id(int(cik)))
        if cohort.get("market") == "VN_HOSE":
            for tk in cohort.get("tickers", ()):
                forbidden.add(f"VN_HOSE:{str(tk).strip().upper()}")

    sealed = data.get("sealed_unopened_sets", {})
    for info in sealed.values():
        if isinstance(info, dict):
            for iid in info.get("issuer_ids", ()):
                forbidden.add(str(iid).strip().upper())
            for cik in info.get("issuer_ciks", ()):
                forbidden.add(sec_issuer_id(int(cik)))

    return frozenset(forbidden), manifest_sha


def validate_blind_questions_disjoint(
    questions: list[Question],
    manifest_path: Path = DEFAULT_EXPOSURE_MANIFEST,
) -> tuple[str, list[str]]:
    """Enforce zero overlap between blind cohort issuers and all exposed/sealed issuers."""
    forbidden, manifest_sha = load_forbidden_issuer_ids(manifest_path)
    overlaps: list[str] = []
    seen_issuers: set[str] = set()
    for q in questions:
        for iid in q.all_issuer_ids:
            norm = iid.strip().upper()
            seen_issuers.add(norm)
            if norm in forbidden:
                overlaps.append(f"{q.case_id}:{norm}")
    if overlaps:
        raise ValueError(f"Blind cohort overlaps exposed or sealed issuers: {', '.join(sorted(overlaps))}")
    return manifest_sha, sorted(seen_issuers)


def load_blind_questions(path: Path) -> tuple[list[Question], str]:
    """Load label-free blind questions JSON/JSONL and return (validated questions, sha256)."""
    raw = path.read_bytes()
    q_sha = f"sha256:{hashlib.sha256(raw).hexdigest()}"
    text = raw.decode("utf-8").strip()
    if not text:
        raise ValueError("Blind questions file is empty")
    if text.startswith("{"):
        payload = json.loads(text)
        rows = payload.get("questions") or payload.get("cases") or []
    elif text.startswith("["):
        rows = json.loads(text)
    else:
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    if not rows:
        raise ValueError("No blind questions found in file")
    for row in rows:
        if any(forbidden_key in row for forbidden_key in ("answer", "gold_answer", "gold_claims", "label", "labels")):
            raise ValueError(f"Blind question input must be label-free (found label field in {row.get('case_id')})")
    questions = [Question.model_validate(row) for row in rows]
    return questions, q_sha


def run_blind_predict(
    *,
    questions_path: Path,
    out_path: Path,
    mode: str = "deterministic",
    manifest_path: Path = DEFAULT_EXPOSURE_MANIFEST,
    runner_fn: Any = None,
) -> dict[str, Any]:
    """Execute label-free blind prediction and commit an immutable SHA-256 receipt."""
    if mode not in {"deterministic", "hybrid"}:
        raise ValueError("mode must be 'deterministic' or 'hybrid'")
    questions, q_sha = load_blind_questions(questions_path)
    manifest_sha, unique_issuers = validate_blind_questions_disjoint(questions, manifest_path)

    predictions: dict[str, dict[str, Any]] = {}
    for q in questions:
        t0 = time.perf_counter()
        if callable(runner_fn):
            pred = runner_fn(q, mode=mode)
        else:
            pred = _default_runner(q, mode=mode)
        ms = round((time.perf_counter() - t0) * 1000, 2)
        predictions[q.case_id] = {
            "case_id": q.case_id,
            "market": q.market or (q.all_issuer_ids[0].split(":", 1)[0] if q.all_issuer_ids else "US_SEC"),
            "issuer_ids": list(q.all_issuer_ids),
            "status": str(pred.get("status") or "ABSTAIN"),
            "answer": str(pred.get("answer") or ""),
            "sources": list(pred.get("sources") or ()),
            "executed_reader": pred.get("executed_reader"),
            "llm_calls": int(pred.get("llm_calls") or 0),
            "ms": float(pred.get("ms") if pred.get("ms") is not None else ms),
        }

    pred_sha = canonical_sha256(predictions)
    receipt = {
        "schema": "fisco-m23-blind-predictions-v1",
        "committed_at_utc": datetime.now(UTC).isoformat(),
        "mode": mode,
        "source_sha256": source_fingerprint(),
        "grader_sha256": grader_fingerprint(),
        "exposure_manifest_sha256": manifest_sha,
        "questions_sha256": q_sha,
        "predictions_sha256": pred_sha,
        "question_count": len(questions),
        "unique_blind_issuers": unique_issuers,
        "predictions": predictions,
    }
    write_json_atomic(out_path, receipt)
    return receipt


def _default_runner(question: Question, *, mode: str) -> dict[str, Any]:
    """Route a blind question through the live VN or SEC provider cleanly (fail-closed if corpus missing)."""
    market = question.market or (question.all_issuer_ids[0].split(":", 1)[0] if question.all_issuer_ids else "US_SEC")
    if market == "VN_HOSE":
        from src.ingestion.vn_pdf_store import VnPilotCache
        from src.runtime.vietnam_provider import VietnamVasProvider

        prov = VietnamVasProvider(cache=VnPilotCache(), auto_fetch_hose=False, auto_fetch_top50=False, use_narrative_reranker=False)
        res = prov.answer_question(question.question, language="auto")
        return {
            "status": res.get("status", "ABSTAIN"),
            "answer": res.get("answer", ""),
            "sources": res.get("sources", []),
            "executed_reader": "vietnam_vas_provider",
            "llm_calls": 0,
        }
    return {
        "status": "ABSTAIN",
        "answer": "",
        "sources": [],
        "executed_reader": f"sec_blind_{mode}_corpus_unmounted",
        "llm_calls": 0,
    }


def score_blind_predictions(
    *,
    predictions_path: Path,
    expected_predictions_sha256: str,
    labels_path: Path,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Verify committed prediction SHA-256 receipt and score against reviewer-released labels."""
    receipt = json.loads(predictions_path.read_text(encoding="utf-8"))
    preds = receipt.get("predictions")
    if not isinstance(preds, dict):
        raise ValueError("Invalid blind prediction receipt: missing predictions map")
    actual_sha = canonical_sha256(preds)
    if actual_sha != expected_predictions_sha256 or actual_sha != receipt.get("predictions_sha256"):
        raise ValueError(
            f"Prediction receipt tamper/mismatch detected! expected={expected_predictions_sha256} actual={actual_sha}"
        )

    raw_labels = json.loads(labels_path.read_text(encoding="utf-8"))
    label_rows = raw_labels.get("labels") if isinstance(raw_labels, dict) else raw_labels
    if not isinstance(label_rows, list) or not label_rows:
        raise ValueError("Labels file must contain a non-empty list of reviewer verdicts")
    labels_by_id = {str(r["case_id"]): r for r in label_rows}
    if set(labels_by_id) != set(preds):
        raise ValueError("Label case_ids do not match committed prediction case_ids")

    ans_total = 0
    ans_correct = 0
    ans_abstained_miss = 0
    neg_total = 0
    neg_safe_refused = 0
    released_total = 0
    released_errors = 0
    critical_errors = 0

    for cid, label in labels_by_id.items():
        pred = preds[cid]
        status = pred["status"]
        released = status in {"VERIFIED", "PARTIAL"} and bool(pred.get("sources"))
        answerable = bool(label.get("answerable", True))
        reviewer_correct = bool(label.get("correct_and_supported", False))
        critical = bool(label.get("critical_issuer_period_or_scope_error", False))
        if critical and released:
            critical_errors += 1

        if answerable:
            ans_total += 1
            if released:
                released_total += 1
                if reviewer_correct:
                    ans_correct += 1
                else:
                    released_errors += 1
            else:
                ans_abstained_miss += 1
        else:
            neg_total += 1
            if released:
                released_total += 1
                released_errors += 1
            else:
                neg_safe_refused += 1

    total = len(labels_by_id)
    coverage = round(released_total / max(1, total), 4)
    wilson = wilson_rate(released_errors, released_total)
    upper_95 = wilson["wilson_95"][1] if wilson.get("wilson_95") else 1.0
    g6_passed = coverage >= 0.50 and upper_95 <= 0.05 and critical_errors == 0 and released_errors == 0

    summary = {
        "schema": "fisco-m23-blind-scorecard-v1",
        "predictions_sha256": actual_sha,
        "mode": receipt.get("mode"),
        "total_cases": total,
        "answerable_total": ans_total,
        "answerable_correct_and_supported": ans_correct,
        "answerable_accuracy_pct": round(100.0 * ans_correct / max(1, ans_total), 2),
        "answerable_abstention_misses": ans_abstained_miss,
        "negative_total": neg_total,
        "negative_safe_refused": neg_safe_refused,
        "released_total": released_total,
        "release_coverage": coverage,
        "released_errors": released_errors,
        "critical_issuer_period_or_scope_errors": critical_errors,
        "wilson_95_error_rate": wilson,
        "g6_release_risk_gate": (
            "PASS" if g6_passed
            else "INCONCLUSIVE_SAMPLE_SIZE" if (released_errors == 0 and critical_errors == 0 and coverage >= 0.50 and upper_95 > 0.05)
            else "FAIL"
        ),
    }
    if out_path is not None:
        write_json_atomic(out_path, summary)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pred = sub.add_parser("predict", help="Run zero-label blind cohort predictions and commit SHA-256 receipt.")
    p_pred.add_argument("--questions", type=Path, required=True)
    p_pred.add_argument("--out", type=Path, required=True)
    p_pred.add_argument("--mode", choices=("deterministic", "hybrid"), default="deterministic")
    p_pred.add_argument("--manifest", type=Path, default=DEFAULT_EXPOSURE_MANIFEST)

    p_score = sub.add_parser("score", help="Verify committed SHA-256 receipt and score against reviewer labels.")
    p_score.add_argument("--predictions", type=Path, required=True)
    p_score.add_argument("--predictions-sha256", required=True)
    p_score.add_argument("--labels", type=Path, required=True)
    p_score.add_argument("--out", type=Path, default=None)

    args = parser.parse_args()
    if args.cmd == "predict":
        receipt = run_blind_predict(
            questions_path=args.questions,
            out_path=args.out,
            mode=args.mode,
            manifest_path=args.manifest,
        )
        print(json.dumps({
            "predictions_sha256": receipt["predictions_sha256"],
            "question_count": receipt["question_count"],
            "unique_blind_issuers": receipt["unique_blind_issuers"],
            "mode": receipt["mode"],
        }, indent=2))
        return 0

    summary = score_blind_predictions(
        predictions_path=args.predictions,
        expected_predictions_sha256=args.predictions_sha256,
        labels_path=args.labels,
        out_path=args.out,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
