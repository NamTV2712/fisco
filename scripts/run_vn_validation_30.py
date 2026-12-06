"""Vietnam `validation_reserved` 30-Case Evaluation, Baseline Freezer & Independent Variance Adjudicator.

Evaluates FiSco on the 6 HOSE issuers strictly disjoint from `dev_regression` (9 issuers)
and `sealed_test_reserved` (6 issuers), per `docs/VN_EVAL_SPLIT_MANIFEST.json`:
- Corporate: MSN, GAS, DGC
- Banking: MBB, BID
- Securities: HCM

Disclosure: These 6 `validation_reserved` issuers were used for diagnosis and bugfixing;
`sealed_test_reserved` (SAB, REE, FRT, CTG, VPB, VND) remains 100% untouched.

Supports:
1. `--freeze-baseline <path>`: record raw runtime outputs, PDF SHA-256 hashes, git commit,
   retrieval config, and adjudicator version BEFORE modifying runtime code.
2. `--score-frozen <path>`: re-score frozen raw outputs with the independent adjudicator.
3. Default live run: evaluate both `use_reranker=False` and `use_reranker=True` across
   `chat_end_to_end` (natural Vietnamese user questions) and `direct_variance` channels.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from http.client import HTTPConnection
from threading import Thread
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.evaluation.independent_adjudicator import (
    ADJUDICATOR_VERSION,
    VnCaseAdjudication,
    adjudicate_vn_case,
    adjudicate_vn_variance_case,
)
from src.evaluation.primary_metrics import ScoredCase, score_primary_metrics
from src.evaluation.filing_dev import source_fingerprint
from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, VnPilotCache
from src.runtime.variance_explainer import explain_metric_change
from src.runtime.vietnam_provider import VietnamVasProvider

DEFAULT_VAL_SUITE = REPO_ROOT / "tests" / "fixtures" / "vn_validation_30_suite.json"
SPLIT_MANIFEST_PATH = REPO_ROOT / "docs" / "VN_EVAL_SPLIT_MANIFEST.json"


def _git_head_short() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(REPO_ROOT),
            text=True,
            stderr=subprocess.DEVNULL,
        )
        return out.strip()
    except Exception:
        return "unknown"


def _assert_split_hygiene(cases: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    manifest = json.loads(SPLIT_MANIFEST_PATH.read_text(encoding="utf-8"))
    val_issuers = {tk for grp in manifest["splits"]["validation_reserved"]["issuers"].values() for tk in grp}
    sealed_issuers = {tk for grp in manifest["splits"]["sealed_test_reserved"]["issuers"].values() for tk in grp}
    for c in cases:
        for tk in str(c.get("issuer") or "").split(","):
            t = tk.strip().upper()
            assert t not in sealed_issuers, f"Sealed test issuer {t} must NEVER appear in validation suite!"
            assert t in val_issuers, f"Unexpected non-validation issuer {t}"
    return val_issuers, sealed_issuers


def _collect_raw_arm(
    cases: list[dict[str, Any]],
    *,
    cache: VnPilotCache,
    use_reranker: bool,
    channel: str,  # "direct_variance" | "chat_end_to_end"
    language: str = "vi",
) -> dict[str, Any]:
    prov = VietnamVasProvider(
        cache=cache,
        auto_fetch_top50=False,
        auto_fetch_hose=False,
        use_narrative_reranker=use_reranker,
        companion_manifest_path=None,
    )
    raw_cases: list[dict[str, Any]] = []
    for case in cases:
        cid = case["id"]
        t0 = time.perf_counter()
        if case.get("eval_mode") == "variance_explain" and channel == "direct_variance":
            res = explain_metric_change(
                ticker=case["variance_ticker"],
                metric_id=case["variance_metric_id"],
                prior_period=case.get("prior_period", "FY2023"),
                current_period=case.get("current_period", "FY2024"),
                market="VN_HOSE",
                vn_provider=prov,
                knowledge_as_of=case["cutoff"],
                language=language,
                use_reranker=use_reranker,
            )
        else:
            q = case["question_en"] if language == "en" else case["question"]
            res = prov.answer_question(q, knowledge_as_of=case["cutoff"], language=language)
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        raw_cases.append({"id": cid, "elapsed_ms": dt_ms, "result": res})
    return {
        "channel": channel,
        "language": language,
        "use_reranker": use_reranker,
        "cases": raw_cases,
    }


def _transport_arms(cases, cache, *, provider=None, verify_companion_pdf=False):
    from scripts.run_local_research import LocalResearchServer
    from src.agent.specialist_graph import SpecialistResearchGraph
    from src.mcp.sec_server import FilingScopeSecMcpServer
    from src.runtime.live_sec import LiveSecService

    provider = provider or VietnamVasProvider(cache=cache, companion_manifest_path=None)
    service = LiveSecService(vn_provider=provider)
    mcp = FilingScopeSecMcpServer(service, vn_provider=provider)
    arms, parity = {}, []
    opened: dict[str, tuple[str, int]] = {}
    with LocalResearchServer(0, SpecialistResearchGraph(), vn_provider=provider, live_sec_service=service) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def post(path, payload):
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=180)
            try:
                conn.request("POST", path, json.dumps(payload).encode(), {"Content-Type": "application/json", "Origin": server.url})
                res = conn.getresponse()
                raw = res.read()
                if res.status != 200:
                    raise RuntimeError(f"{path} returned {res.status}")
                if path == "/api/research":
                    return next(e["result"] for line in raw.splitlines() if (e := json.loads(line))["type"] == "result")
                return json.loads(raw)
            finally:
                conn.close()

        def verify_pdf(source):
            from urllib.parse import urldefrag
            from pypdf import PdfReader

            path, _ = urldefrag(source["local_pdf_url"])
            if path not in opened:
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=60)
                try:
                    conn.request("GET", path)
                    response = conn.getresponse()
                    content = response.read()
                    if response.status != 200:
                        return False
                    opened[path] = (hashlib.sha256(content).hexdigest(), len(PdfReader(io.BytesIO(content)).pages))
                finally:
                    conn.close()
            digest, pages = opened[path]
            return source["content_sha256"] == f"sha256:{digest}" and 1 <= source["page"] <= pages
        try:
            for lang in ("vi", "en"):
                results = []
                for case in cases:
                    question = case["question_en"] if lang == "en" else case["question"]
                    started = time.perf_counter()
                    chat = post("/api/research", dict(question=question, source_mode="vn_filings",
                                language=lang, knowledge_as_of=case["cutoff"]))
                    row = dict(id=case["id"], result=chat, elapsed_ms=(time.perf_counter()-started)*1000)
                    if verify_companion_pdf:
                        row["companion_links"] = [
                            {"source_id": source["source_id"], "page": source["page"], "opened_and_matched": verify_pdf(source)}
                            for source in chat.get("sources", []) if source.get("role") == "management_explanation"
                            and source.get("local_pdf_url") and provider.companion_pdf(source["source_id"])
                        ]
                    results.append(row)
                    if case.get("eval_mode") != "variance_explain":
                        continue
                    args = dict(ticker=case["variance_ticker"], metric_id=case["variance_metric_id"],
                                prior_period=case["prior_period"], current_period=case["current_period"],
                                market="VN_HOSE", language=lang, knowledge_as_of=case["cutoff"])
                    http = post("/api/variance/explain", args)
                    buf = io.StringIO()
                    message = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="explain_metric_change", arguments=args))
                    mcp.serve_stdio(stdin=io.StringIO(json.dumps(message)+"\n"), stdout=buf)
                    rpc = json.loads(buf.getvalue())["result"]["structuredContent"]
                    direct = explain_metric_change(**args, vn_provider=provider)
                    keys = ("status", "prior_value", "current_value", "change", "parts", "sources")
                    complete = (all(chat.get(k) for k in keys) and
                                all(chat[k].get("citations") for k in ("prior_value", "current_value")) and
                                all(k in chat["parts"] for k in ("operands", "calculation", "explanation")))
                    parity.append(dict(id=case["id"], language=lang, equal=bool(complete) and
                                       all(chat[k] == http.get(k) == rpc.get(k) == direct.get(k) for k in keys)))
                arms[lang] = dict(channel="http_chat", language=lang, use_reranker=False, cases=results)
        finally:
            server.shutdown()
            thread.join()
    return arms, parity


def score_raw_arm(
    cases: list[dict[str, Any]],
    raw_arm: dict[str, Any],
    *,
    cache: VnPilotCache | None = None,
    verify_pdf_io: bool = True,
) -> dict[str, Any]:
    """Score one collected arm using independent adjudication and the 4-question scorecard."""
    raw_by_id = {row["id"]: row for row in raw_arm["cases"]}
    scored_cases: list[ScoredCase] = []
    by_category: dict[str, dict[str, int]] = {}
    by_issuer: dict[str, dict[str, int]] = {}
    latencies_ms: list[float] = []

    reopenable_released = 0
    total_released = 0
    num_ok_count = 0
    num_den_count = 0
    num_unjudged = 0
    complete_ok_count = 0
    complete_den_count = 0
    complete_unjudged = 0
    src_supporting = 0
    src_total = 0
    partial_numeric_ok_incomplete = 0
    details: list[dict[str, Any]] = []

    for case in cases:
        cid = case["id"]
        cat = str(case.get("category") or "numeric")
        iss = str(case.get("issuer") or "")
        row = raw_by_id.get(cid) or {"elapsed_ms": 0.0, "result": {"status": "ABSTAIN"}}
        res = row["result"]
        dt_ms = float(row.get("elapsed_ms", 0.0))
        latencies_ms.append(dt_ms)
        chat = raw_arm.get("channel") in {"http_chat", "chat_end_to_end"}

        if case.get("eval_mode") == "variance_explain":
            adj: VnCaseAdjudication = adjudicate_vn_variance_case(
                case, res, cache=cache, verify_pdf_io=verify_pdf_io, check_visible=chat
            )
        else:
            adj = adjudicate_vn_case(case, res, cache=cache, verify_pdf_io=verify_pdf_io, check_visible=chat)

        sc = adj.scored_case
        scored_cases.append(sc)
        got_status = str(res.get("status") or "ABSTAIN")

        if sc.released:
            total_released += 1
            if adj.reopenable:
                reopenable_released += 1

        # 4-question scorecard accounting
        if sc.answerable:
            if adj.unjudged:
                complete_unjudged += 1
                if sc.numeric_applicable or case.get("eval_mode") == "variance_explain":
                    num_unjudged += 1
            else:
                complete_den_count += 1
                q_comp = (
                    adj.question_complete
                    if adj.question_complete is not None
                    else bool(adj.passed and got_status == "VERIFIED")
                )
                if q_comp:
                    complete_ok_count += 1

                if sc.numeric_applicable:
                    num_den_count += 1
                    n_ok = (
                        adj.numeric_correct
                        if adj.numeric_correct is not None
                        else bool(sc.numeric_checks is not None and sc.numeric_checks.exact)
                    )
                    if n_ok:
                        num_ok_count += 1
                    if got_status == "PARTIAL" and n_ok and not q_comp:
                        partial_numeric_ok_incomplete += 1

        if sc.claims:
            for cl in sc.claims:
                for cit in cl.citations:
                    src_total += 1
                    if cit.supports_claim:
                        src_supporting += 1

        for bucket, key in ((by_category, cat), (by_issuer, iss)):
            st = bucket.setdefault(key, {"passed": 0, "total": 0})
            st["total"] += 1
            if adj.passed:
                st["passed"] += 1

        details.append(
            {
                "id": cid,
                "category": cat,
                "issuer": iss,
                "got_status": got_status,
                "passed": adj.passed,
                "unjudged": adj.unjudged,
                "numeric_correct": adj.numeric_correct,
                "question_complete": adj.question_complete,
                "reopenable": adj.reopenable,
                "reason": adj.reason,
                "elapsed_ms": dt_ms,
            }
        )

    pm = score_primary_metrics(scored_cases)
    risk = pm["primary"]["incorrect_or_unsupported_release_risk"]
    rk, rn = int(risk["numerator"]), int(risk["denominator"])
    upper95 = round(1.0 - (0.05 ** (1.0 / rn)), 4) if (rn > 0 and rk == 0) else None
    ls = sorted(latencies_ms)
    return {
        "channel": raw_arm.get("channel"),
        "visible_answer_checked": raw_arm.get("channel") in {"http_chat", "chat_end_to_end"},
        "language": raw_arm.get("language", "vi"),
        "use_reranker": bool(raw_arm.get("use_reranker")),
        "adjudicator_version": ADJUDICATOR_VERSION,
        "total_cases": len(cases),
        "passed_total": sum(1 for d in details if d["passed"]),
        "scorecard_four_questions": {
            "1_numeric_correct": {
                "numerator": num_ok_count,
                "denominator": num_den_count,
                "unjudged": num_unjudged,
                "rate": round(num_ok_count / num_den_count, 4) if num_den_count else None,
            },
            "2_question_complete": {
                "numerator": complete_ok_count,
                "denominator": complete_den_count,
                "unjudged": complete_unjudged,
                "rate": round(complete_ok_count / complete_den_count, 4) if complete_den_count else None,
                "partial_numeric_ok_missing_explanation": partial_numeric_ok_incomplete,
            },
            "3_sources_reopenable": {
                "numerator": reopenable_released,
                "denominator": total_released,
                "rate": round(reopenable_released / total_released, 4) if total_released else None,
            },
            "4_sources_supporting_claim": {
                "numerator": src_supporting,
                "denominator": src_total,
                "rate": round(src_supporting / src_total, 4) if src_total else None,
            },
            "release_risk_on_released": {
                "numerator": rk,
                "denominator": rn,
                "rate": round(rk / rn, 4) if rn else None,
                "one_sided_95_upper_bound": upper95,
            },
        },
        "primary": pm["primary"],
        "diagnostics": pm["diagnostics"],
        "release_risk_one_sided_95_upper_bound": upper95,
        "reopenable_verified": reopenable_released,
        "total_verified": total_released,
        "reopenable_rate": round(reopenable_released / max(1, total_released), 4),
        "p50_latency_ms": round(ls[len(ls) // 2], 2) if ls else 0.0,
        "p95_latency_ms": round(ls[int(0.95 * (len(ls) - 1))], 2) if ls else 0.0,
        "by_category": by_category,
        "by_issuer": by_issuer,
        "failed_cases": [d for d in details if not d["passed"]],
    }


def freeze_validation_baseline(
    *,
    suite_path: Path = DEFAULT_VAL_SUITE,
    cache_root: Path = DEFAULT_VN_CACHE_ROOT,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Capture raw outputs, PDF hashes, retrieval config, and adjudicator version for before/after comparison."""
    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    cases = list(suite["cases"])
    val_issuers, _ = _assert_split_hygiene(cases)
    cache = VnPilotCache(root=cache_root)

    pdf_hashes = {
        v.source_id: v.content_sha256
        for v in cache._versions.values()
        if v.issuer in val_issuers
    }
    snapshot = {
        "schema": "fisco-vn-validation-30-frozen-raw-v1",
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": _git_head_short(),
        "suite_schema": suite.get("schema"),
        "adjudicator_version": ADJUDICATOR_VERSION,
        "split": "validation_reserved",
        "sealed_test_touched": False,
        "validation_usage_disclosure": "The 6 validation_reserved issuers (BID, DGC, GAS, HCM, MBB, MSN) were used for diagnosis and bugfixing.",
        "retrieval_config": {
            "narrative_embedder": "intfloat/multilingual-e5-small",
            "narrative_reranker": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1",
            "default_use_reranker": False,
        },
        "pdf_sha256_by_source_id": pdf_hashes,
        "arms": {
            "direct_variance_no_rerank": _collect_raw_arm(cases, cache=cache, use_reranker=False, channel="direct_variance"),
            "direct_variance_with_reranker": _collect_raw_arm(cases, cache=cache, use_reranker=True, channel="direct_variance"),
            "chat_end_to_end_vi_no_rerank": _collect_raw_arm(cases, cache=cache, use_reranker=False, channel="chat_end_to_end", language="vi"),
            "chat_end_to_end_en_no_rerank": _collect_raw_arm(cases, cache=cache, use_reranker=False, channel="chat_end_to_end", language="en"),
        },
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return snapshot


def score_frozen_snapshot(
    snapshot_path: Path,
    *,
    suite_path: Path = DEFAULT_VAL_SUITE,
    cache_root: Path = DEFAULT_VN_CACHE_ROOT,
    verify_pdf_io: bool = True,
) -> dict[str, Any]:
    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    cases = list(suite["cases"])
    val_issuers, _ = _assert_split_hygiene(cases)
    snap = json.loads(snapshot_path.read_text(encoding="utf-8"))
    cache = VnPilotCache(root=cache_root) if verify_pdf_io else None
    scored_arms = {
        name: score_raw_arm(cases, arm, cache=cache, verify_pdf_io=verify_pdf_io)
        for name, arm in snap["arms"].items()
    }
    return {
        "schema": "fisco-vn-validation-30-scored-snapshot-v1",
        "source_commit": snap.get("git_commit"),
        "adjudicator_version": ADJUDICATOR_VERSION,
        "split": "validation_reserved",
        "sealed_test_touched": False,
        "distinct_issuers": len(val_issuers),
        "validation_issuers": sorted(val_issuers),
        "validation_usage_disclosure": snap.get("validation_usage_disclosure"),
        "pdf_sha256_by_source_id": snap.get("pdf_sha256_by_source_id"),
        "scored_arms": scored_arms,
    }


def run_vn_validation_30(
    *,
    suite_path: Path = DEFAULT_VAL_SUITE,
    cache_root: Path = DEFAULT_VN_CACHE_ROOT,
) -> dict[str, Any]:
    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    cases = list(suite["cases"])
    val_issuers, _ = _assert_split_hygiene(cases)
    cache = VnPilotCache(root=cache_root)

    raw_no_rr = _collect_raw_arm(cases, cache=cache, use_reranker=False, channel="direct_variance")
    raw_rr = _collect_raw_arm(cases, cache=cache, use_reranker=True, channel="direct_variance")
    chat, parity = _transport_arms(cases, cache)
    raw_chat_vi, raw_chat_en = chat["vi"], chat["en"]

    return {
        "schema": "fisco-vn-validation-30-report-v3",
        "source_sha256": source_fingerprint(),
        "suite_sha256": hashlib.sha256(suite_path.read_bytes()).hexdigest(),
        "transport_parity": {"passed": sum(r["equal"] for r in parity), "total": len(parity), "cases": parity},
        "http_chat_cases": {lang: arm["cases"] for lang, arm in chat.items()},
        "git_commit": _git_head_short(),
        "adjudicator_version": ADJUDICATOR_VERSION,
        "split": "validation_reserved",
        "sealed_test_touched": False,
        "distinct_issuers": len(val_issuers),
        "validation_issuers": sorted(val_issuers),
        "validation_usage_disclosure": "The 6 validation_reserved issuers (BID, DGC, GAS, HCM, MBB, MSN) were used for diagnosis and bugfixing.",
        "arm_hybrid_no_rerank": score_raw_arm(cases, raw_no_rr, cache=cache, verify_pdf_io=True),
        "arm_hybrid_with_reranker": score_raw_arm(cases, raw_rr, cache=cache, verify_pdf_io=True),
        "arm_chat_vi_no_rerank": score_raw_arm(cases, raw_chat_vi, cache=cache, verify_pdf_io=True),
        "arm_chat_en_no_rerank": score_raw_arm(cases, raw_chat_en, cache=cache, verify_pdf_io=True),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--freeze-baseline", type=Path, default=None)
    ap.add_argument("--score-frozen", type=Path, default=None)
    args = ap.parse_args()

    if args.freeze_baseline is not None:
        snap = freeze_validation_baseline(out_path=args.freeze_baseline)
        scored = score_frozen_snapshot(args.freeze_baseline)
        score_out = args.freeze_baseline.with_name(args.freeze_baseline.stem + "_scored.json")
        score_out.write_text(json.dumps(scored, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(scored, ensure_ascii=False, indent=2))
    elif args.score_frozen is not None:
        scored = score_frozen_snapshot(args.score_frozen)
        print(json.dumps(scored, ensure_ascii=False, indent=2))
    else:
        report = run_vn_validation_30()
        out_path = DEFAULT_VN_CACHE_ROOT / "vn_validation_30_scorecard.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
