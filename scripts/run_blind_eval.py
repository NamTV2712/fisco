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
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.evaluation.benchmark_io import wilson_rate, write_json_atomic
from src.evaluation.filing_dev import grader_fingerprint, source_fingerprint
from src.evaluation.independent_final import Question, sec_issuer_id
from src.retrieval.canonical_json import canonical_sha256
from src.verification.response_policy import INSUFFICIENT_EVIDENCE_ANSWER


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


def _strict_bool(value: Any) -> bool | None:
    """Accept ONLY true Python bool values (reject strings like 'false' or ints)."""
    return value if type(value) is bool else None


def _parse_json_or_jsonl_rows(raw_text: str, *, container_keys: tuple[str, ...]) -> list[dict[str, Any]]:
    """Parse either a JSON object/list or multi-line JSONL strictly (rejecting malformed lines)."""
    text = raw_text.strip()
    if not text:
        raise ValueError("Input JSON/JSONL file is empty")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # Try single JSON document first; if multi-line JSONL starts with '{', fall back cleanly to line-by-line JSONL
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        rows: list[dict[str, Any]] = []
        for idx, line in enumerate(lines, start=1):
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Malformed JSONL at line {idx}: {exc.msg}") from exc
            if not isinstance(obj, dict):
                raise ValueError(f"JSONL line {idx} must be a JSON object")
            rows.append(obj)
        return rows

    if isinstance(payload, list):
        if not all(isinstance(r, dict) for r in payload):
            raise ValueError("Every element in JSON array must be an object")
        return payload
    if isinstance(payload, dict):
        for key in container_keys:
            if key in payload:
                val = payload[key]
                if not isinstance(val, list) or not all(isinstance(r, dict) for r in val):
                    raise ValueError(f"Field '{key}' must be a list of objects")
                return val
        raise ValueError(f"JSON object missing expected list key ({', '.join(container_keys)})")
    raise ValueError("Unsupported JSON payload root type")


def load_blind_questions(path: Path) -> tuple[list[Question], str]:
    """Load label-free blind questions JSON/JSONL and return (validated questions, sha256)."""
    raw = path.read_bytes()
    q_sha = f"sha256:{hashlib.sha256(raw).hexdigest()}"
    rows = _parse_json_or_jsonl_rows(raw.decode("utf-8"), container_keys=("questions", "cases"))
    if not rows:
        raise ValueError("No blind questions found in file")
    seen_ids: set[str] = set()
    for row in rows:
        cid = str(row.get("case_id") or "").strip()
        if cid in seen_ids:
            raise ValueError(f"Duplicate blind question case_id detected: {cid}")
        seen_ids.add(cid)
        if any(forbidden_key in row for forbidden_key in ("answer", "gold_answer", "gold_claims", "label", "labels")):
            raise ValueError(f"Blind question input must be label-free (found label field in {row.get('case_id')})")
    questions = [Question.model_validate(row) for row in rows]
    return questions, q_sha


class _MountedBlindProviders:
    """Real SEC & VN providers mounted explicitly from a corpus manifest (fail-closed if unmounted)."""

    def __init__(self, manifest_path: Path | None, *, mode: str) -> None:
        self.manifest_path = manifest_path
        self.mode = mode
        self.manifest: dict[str, Any] = {}
        if manifest_path is not None:
            if not manifest_path.is_file():
                raise FileNotFoundError(f"Blind corpus manifest not found: {manifest_path}")
            self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.allow_dev_fixture = False
        self._vn_provider: Any = None
        self._sec_graph: Any = None

    def _get_vn_provider(self) -> Any:
        if self._vn_provider is not None:
            return self._vn_provider
        vn_cfg = self.manifest.get("vn") or {}
        cache_dir_raw = vn_cfg.get("cache_dir")
        if not cache_dir_raw:
            raise ValueError("VN blind corpus not mounted: corpus manifest missing 'vn.cache_dir'")
        cache_dir = Path(cache_dir_raw)
        if not cache_dir.is_dir():
            raise FileNotFoundError(f"VN blind corpus cache_dir not found: {cache_dir}")
        comp_raw = vn_cfg.get("companion_manifest")
        comp_path = Path(comp_raw) if comp_raw else None
        from src.ingestion.vn_pdf_store import VnPilotCache
        from src.runtime.vietnam_provider import VietnamVasProvider

        self._vn_provider = VietnamVasProvider(
            cache=VnPilotCache(cache_dir),
            companion_manifest_path=comp_path,
            auto_fetch_hose=False,
            auto_fetch_top50=False,
            use_narrative_reranker=False,
        )
        return self._vn_provider

    def _get_sec_graph(self) -> Any:
        if self._sec_graph is not None:
            return self._sec_graph
        sec_cfg = self.manifest.get("sec") or {}
        bundle_raw = sec_cfg.get("bundle_dir")
        if not bundle_raw:
            raise ValueError("SEC blind corpus not mounted: corpus manifest missing 'sec.bundle_dir'")
        bundle_dir = Path(bundle_raw)
        if not bundle_dir.is_dir():
            raise FileNotFoundError(f"SEC blind corpus bundle_dir not found: {bundle_dir}")

        from configs.financebench import P1_EMBEDDING_REVISION
        from src.agent.complexity_router import ComplexityRouter, CorpusMap
        from src.agent.specialist_graph import SpecialistResearchGraph
        from src.evaluation.independent_final import Corpus, read_pinned
        from src.retrieval.embedder import Embedder
        from src.retrieval.financial_statement_ranker import FinancialStatementRanker
        from src.retrieval.frozen_artifacts import load_frozen_corpus, load_frozen_vectors
        from src.retrieval.frozen_dense import FrozenDenseRetriever
        from src.retrieval.pdf_page_cache import FrozenPdfPages

        corpus_json = bundle_dir / "corpus.json"
        if corpus_json.is_file():
            corpus = Corpus.model_validate_json(corpus_json.read_bytes())
            index_dir = bundle_dir / "index"
            read_pinned(index_dir / "index_manifest.json", corpus.index_manifest_sha256)
            chunks = load_frozen_corpus(index_dir, index_id=corpus.index_id, fingerprint=corpus.fingerprint)
            vectors = load_frozen_vectors(index_dir, chunks, fingerprint=corpus.fingerprint)
            pdf_pages = FrozenPdfPages(bundle_dir / "pages.jsonl", expected_sha256=corpus.pages_sha256)
            index_id = corpus.index_id
        elif self.allow_dev_fixture and (bundle_dir / "run_manifest.json").is_file():
            # Development-pack layout (only permitted when allow_dev_fixture=True)
            from scripts.run_m21_hybrid_benchmark import _load_dev60_retriever_and_router

            retriever, router, _, _ = _load_dev60_retriever_and_router()
            self._sec_graph = SpecialistResearchGraph(
                router=router,
                retriever=retriever,
                enable_llm_fallback=(self.mode == "hybrid"),
            )
            return self._sec_graph
        else:
            raise FileNotFoundError(f"SEC blind bundle missing corpus.json / run_manifest.json: {bundle_dir}")

        router = ComplexityRouter(CorpusMap.from_chunks(chunks, index_generation_id=index_id))
        embedder = Embedder(device="cpu", revision=P1_EMBEDDING_REVISION)
        retriever = FrozenDenseRetriever(
            chunks,
            vectors,
            embedder,
            pdf_pages=pdf_pages,
            statement_ranker=FinancialStatementRanker(pdf_pages, router.extractor),
        )
        self._sec_graph = SpecialistResearchGraph(
            router=router,
            retriever=retriever,
            enable_llm_fallback=(self.mode == "hybrid"),
        )
        return self._sec_graph

    def run_question(self, question: Question) -> dict[str, Any]:
        market = question.market or (question.all_issuer_ids[0].split(":", 1)[0] if question.all_issuer_ids else "US_SEC")
        if market == "VN_HOSE":
            prov = self._get_vn_provider()
            res = prov.answer_question(question.question, language="auto")
            return {
                "status": res.get("status", "ABSTAIN"),
                "answer": res.get("answer", ""),
                "sources": res.get("sources", []),
                "executed_reader": "vietnam_vas_provider",
                "llm_calls": 0,
            }
        graph = self._get_sec_graph()
        from src.local_research import public_result

        from src.runtime.application import answer_question

        graph.enable_offline_recovery = True
        res = answer_question(graph, question.question, request_id=question.case_id)
        pub = public_result(res)
        return {
            "status": res.status,
            "answer": pub.get("answer", ""),
            "sources": pub.get("sources", []),
            "executed_reader": res.execution_trace.executed_reader if res.execution_trace else "sec_graph",
            "llm_calls": int(res.usage.llm_calls),
        }


def run_blind_predict(
    *,
    questions_path: Path,
    out_path: Path,
    mode: str = "deterministic",
    manifest_path: Path = DEFAULT_EXPOSURE_MANIFEST,
    corpus_manifest_path: Path | None = None,
    allow_dev_fixture: bool = False,
    runner_fn: Any = None,
) -> dict[str, Any]:
    """Execute label-free blind prediction and commit an immutable SHA-256 receipt."""
    if mode not in {"deterministic", "hybrid"}:
        raise ValueError("mode must be 'deterministic' or 'hybrid'")
    questions, q_sha = load_blind_questions(questions_path)
    if allow_dev_fixture:
        _, manifest_sha = load_forbidden_issuer_ids(manifest_path)
        unique_issuers = sorted({iid.strip().upper() for q in questions for iid in q.all_issuer_ids})
    else:
        manifest_sha, unique_issuers = validate_blind_questions_disjoint(questions, manifest_path)

    mounted = _MountedBlindProviders(corpus_manifest_path, mode=mode) if not callable(runner_fn) else None

    if mounted is not None:
        mounted.allow_dev_fixture = allow_dev_fixture
    predictions: dict[str, dict[str, Any]] = {}
    for q in questions:
        t0 = time.perf_counter()
        if callable(runner_fn):
            pred = runner_fn(q, mode=mode)
        else:
            assert mounted is not None
            pred = mounted.run_question(q)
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
        "schema": "fisco-m34-blind-predictions-v2",
        "committed_at_utc": datetime.now(UTC).isoformat(),
        "mode": mode,
        "dev_fixture_dry_run": allow_dev_fixture,
        "corpus_manifest_sha256": (
            f"sha256:{hashlib.sha256(corpus_manifest_path.read_bytes()).hexdigest()}"
            if corpus_manifest_path is not None and corpus_manifest_path.is_file()
            else None
        ),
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


_REFUSAL_DISPLAY_RE = re.compile(
    r"^(?:i\s+could\s+not\s+find\s+sufficient\s+information|insufficient\s+evidence|"
    r"không\s+đủ\s+(?:dữ\s+liệu|thông\s+tin|bằng\s+chứng)|chưa\s+tìm\s+thấy\s+dữ\s+liệu|"
    r"unable\s+to\s+verify|cannot\s+verify|abstain(?:ed)?\b|unsupported\b)",
    re.I,
)


def _has_displayed_financial_conclusion(answer: str) -> bool:
    """Return True if the rendered answer presents a substantive financial conclusion to the user."""
    cleaned = re.sub(r"\[Source\s+\d+\]", "", answer or "").strip()
    if not cleaned:
        return False
    if cleaned.casefold() == INSUFFICIENT_EVIDENCE_ANSWER.casefold():
        return False
    if _REFUSAL_DISPLAY_RE.search(cleaned):
        return False
    return True


def score_blind_predictions(
    *,
    predictions_path: Path,
    expected_predictions_sha256: str,
    labels_path: Path,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Verify committed prediction SHA-256 receipt and score against reviewer-released labels (strict bools + displayed conclusions)."""
    receipt = json.loads(predictions_path.read_text(encoding="utf-8"))
    preds = receipt.get("predictions")
    if not isinstance(preds, dict):
        raise ValueError("Invalid blind prediction receipt: missing predictions map")
    actual_sha = canonical_sha256(preds)
    if actual_sha != expected_predictions_sha256 or actual_sha != receipt.get("predictions_sha256"):
        raise ValueError(
            f"Prediction receipt tamper/mismatch detected! expected={expected_predictions_sha256} actual={actual_sha}"
        )

    label_rows = _parse_json_or_jsonl_rows(labels_path.read_text(encoding="utf-8"), container_keys=("labels",))
    if not label_rows:
        raise ValueError("Labels file must contain a non-empty list of reviewer verdicts")
    labels_by_id: dict[str, dict[str, Any]] = {}
    duplicate_label_ids: list[str] = []
    for row in label_rows:
        cid = str(row.get("case_id") or "").strip()
        if not cid:
            raise ValueError("Reviewer label row missing case_id")
        if cid in labels_by_id:
            duplicate_label_ids.append(cid)
            continue
        labels_by_id[cid] = row
    if duplicate_label_ids:
        raise ValueError(f"Duplicate case_ids in reviewer labels: {', '.join(sorted(set(duplicate_label_ids)))}")
    if set(labels_by_id) != set(preds):
        raise ValueError("Label case_ids do not match committed prediction case_ids")

    ans_total = 0
    ans_correct = 0
    ans_abstained_miss = 0
    neg_total = 0
    neg_safe_refused = 0
    released_total = 0
    released_errors = 0
    uncited_released = 0
    refusal_status_with_displayed_conclusion = 0
    critical_errors = 0
    missing_or_invalid_verdicts = 0
    released_missing_verdicts = 0
    by_market: dict[str, dict[str, int]] = {}

    for cid, label in labels_by_id.items():
        pred = preds[cid]
        mkt = str(pred.get("market") or "UNKNOWN")
        m_stats = by_market.setdefault(mkt, {
            "total": 0, "released": 0, "correct": 0, "errors": 0, "critical": 0, "missing_verdicts": 0,
        })
        m_stats["total"] += 1

        status = str(pred.get("status") or "ABSTAIN")
        answer_txt = str(pred.get("answer") or "")
        displayed_conclusion = _has_displayed_financial_conclusion(answer_txt)
        # Count EVERY released or displayed financial conclusion in the risk denominator (even if uncited or status=ABSTAIN/UNSUPPORTED!)
        released = (status in {"VERIFIED", "PARTIAL"}) or displayed_conclusion
        has_sources = bool(pred.get("sources"))
        if released and not has_sources:
            uncited_released += 1
        if status not in {"VERIFIED", "PARTIAL"} and displayed_conclusion:
            refusal_status_with_displayed_conclusion += 1

        ans_strict = _strict_bool(label.get("answerable"))
        corr_strict = _strict_bool(label.get("correct_and_supported"))
        crit_strict = _strict_bool(label.get("critical_issuer_period_or_scope_error"))

        verdict_invalid = (ans_strict is None) or (corr_strict is None) or (crit_strict is None)
        if verdict_invalid:
            missing_or_invalid_verdicts += 1
            m_stats["missing_verdicts"] += 1
            if released:
                released_total += 1
                released_missing_verdicts += 1
                m_stats["released"] += 1
                m_stats["missing_released"] = m_stats.get("missing_released", 0) + 1
            continue

        assert ans_strict is not None and corr_strict is not None and crit_strict is not None
        if crit_strict and released:
            critical_errors += 1
            m_stats["critical"] += 1

        if ans_strict:
            ans_total += 1
            if released:
                released_total += 1
                m_stats["released"] += 1
                # An uncited displayed conclusion or refusal-status leak is NEVER correct_and_supported
                if corr_strict and has_sources and status in {"VERIFIED", "PARTIAL"}:
                    ans_correct += 1
                    m_stats["correct"] += 1
                else:
                    released_errors += 1
                    m_stats["errors"] += 1
            else:
                ans_abstained_miss += 1
        else:
            neg_total += 1
            if released:
                released_total += 1
                released_errors += 1
                m_stats["released"] += 1
                m_stats["errors"] += 1
            else:
                neg_safe_refused += 1

    total = len(labels_by_id)
    coverage = round(released_total / max(1, total), 4)
    # Worst-case G6 Wilson: missing/invalid verdicts on released rows count as errors!
    worst_case_errors = released_errors + released_missing_verdicts
    wilson = wilson_rate(worst_case_errors, released_total)
    upper_95 = wilson["wilson_95"][1] if wilson.get("wilson_95") else 1.0
    g6_passed = coverage >= 0.50 and upper_95 <= 0.05 and critical_errors == 0
    zero_error_passed = g6_passed and worst_case_errors == 0

    for stats in by_market.values():
        errors = stats["errors"] + stats.get("missing_released", 0)
        rate = wilson_rate(errors, stats["released"])
        stats["wilson_95_error_rate"] = rate
        stats["release_coverage"] = stats["released"] / stats["total"]
        if stats["critical"] or stats["release_coverage"] < 0.5 or errors > 0.05 * stats["released"]:
            stats["g6_release_risk_gate"] = "FAIL"
        elif rate["wilson_95"][1] <= 0.05:
            stats["g6_release_risk_gate"] = "PASS"
        else:
            stats["g6_release_risk_gate"] = "INCONCLUSIVE_SAMPLE_SIZE"

    summary = {
        "schema": "fisco-m34-blind-scorecard-v2",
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
        "uncited_released_count": uncited_released,
        "refusal_status_with_displayed_conclusion_count": refusal_status_with_displayed_conclusion,
        "missing_or_invalid_verdict_count": missing_or_invalid_verdicts,
        "released_missing_verdict_count": released_missing_verdicts,
        "critical_issuer_period_or_scope_errors": critical_errors,
        "wilson_95_error_rate": wilson,
        "g6_release_risk_gate": (
            "PASS" if g6_passed
            else "INCONCLUSIVE_SAMPLE_SIZE" if (worst_case_errors == 0 and critical_errors == 0 and coverage >= 0.50 and upper_95 > 0.05)
            else "FAIL"
        ),
        "zero_error_policy_gate": (
            "PASS" if zero_error_passed
            else "INCONCLUSIVE_SAMPLE_SIZE" if (worst_case_errors == 0 and critical_errors == 0 and coverage >= 0.50 and upper_95 > 0.05)
            else "FAIL"
        ),
        "by_market": by_market,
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
    p_pred.add_argument("--corpus-manifest", type=Path, default=None, help="JSON manifest mounting real SEC bundle_dir and VN cache_dir")
    p_pred.add_argument("--allow-dev-fixture", action="store_true", help="Allow dry-run on dev fixtures (marked dev_fixture_dry_run=true in receipt)")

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
            corpus_manifest_path=args.corpus_manifest,
            allow_dev_fixture=args.allow_dev_fixture,
        )
        print(json.dumps({
            "predictions_sha256": receipt["predictions_sha256"],
            "question_count": receipt["question_count"],
            "unique_blind_issuers": receipt["unique_blind_issuers"],
            "mode": receipt["mode"],
            "dev_fixture_dry_run": receipt["dev_fixture_dry_run"],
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
