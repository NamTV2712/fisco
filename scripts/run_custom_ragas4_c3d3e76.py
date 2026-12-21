"""Sync FiSco Custom 4-Metric RAGAS evaluator (src/evaluation/ragas_eval.py) on c3d3e76 PostgreSQL 17 SEC150 (+ compatible VN80).

Features:
- Never modifies historical caches; copies verified fe8f2e4 custom_ragas4_cache.sqlite into isolated output dir.
- Defaults to `--mode cache-only` ($0.00 API cost): scores all cases whose 4 prompts hit the verified cache,
  and logs exact pending call counts & projected USD cost for uncached cases without calling Groq.
- Hosted execution requires explicit `--mode hosted --approved-cap-usd <USD>`.
  The ledger checks recorded spend before dispatch. In-flight requests can exceed the threshold.
- Explicitly tracks invalid verdict counts per metric and separates SEC150 vs VN80 vs Combined 230.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts import financebench_dev_pack as pack
from scripts.financebench_105 import DEV, VAL, VALIDATION
from scripts.run_m27_ragas_eval import _extract_contexts_for_case
from scripts.run_vn_sec_parity_metrics import QUARTERLY_REAL_CASES
from src.evaluation.ragas_eval import (
    score_answer_relevancy,
    score_context_precision,
    score_context_recall,
    score_faithfulness,
    summarize_ragas,
)
from src.retrieval.pdf_page_cache import FrozenPdfPages

HOLD = "financebench_holdout45"
HOLD_CORPUS = REPO / ".local/milestones/fisco-market-readiness/financebench/holdout45/corpus"
DEFAULT_SEC_PREDS = REPO / ".local/milestones/pg-parity20/pg_sec150_final/predictions.jsonl"
DEFAULT_VN_PREDS = REPO / ".local/milestones/full-eval-fe8f2e4/pg_vn80/predictions.jsonl"
DEFAULT_SEED_CACHE = REPO / ".local/milestones/full-eval-fe8f2e4/pg_ragas/custom4/custom_ragas4_cache.sqlite"

RATE_IN_PER_M = 0.33
RATE_OUT_PER_M = 0.71


class _CacheMissError(RuntimeError):
    pass


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        k, v = ln.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _fmt_vnd_human(raw_val: str, unit: str) -> str:
    from decimal import Decimal

    if unit == "VND":
        try:
            d = Decimal(str(raw_val))
            bn = d / Decimal("1000000000")
            return f"{d:,.0f} VND ({bn:,.2f} tỷ VND)"
        except Exception:
            return f"{raw_val} VND"
    return f"{raw_val} {unit}".strip()


def _vn_gold_reference(case: dict[str, Any]) -> str:
    st = str(case.get("expected_status") or "VERIFIED")
    issuer = str(case.get("issuer") or "")
    period = str(case.get("expected_period") or case.get("current_period") or "")
    scope = str(case.get("expected_scope") or "consolidated")
    scope_vi = "hợp nhất" if scope == "consolidated" else scope
    if st in {"ABSTAIN", "UNSUPPORTED"}:
        if st == "UNSUPPORTED":
            return f"Không đưa ra khuyến nghị mua/bán cổ phiếu {issuer} (UNSUPPORTED); chỉ cung cấp dữ liệu tài chính thực tế có nguồn."
        return f"Không đủ dữ liệu đủ điều kiện trong hồ sơ được phép cho {issuer} tại mốc thời gian yêu cầu (ABSTAIN)."
    if case.get("eval_mode") == "variance_explain":
        u = str(case.get("expected_unit") or "VND")
        pr = _fmt_vnd_human(str(case.get("expected_prior_value", "")), u)
        cu = _fmt_vnd_human(str(case.get("expected_current_value", "")), u)
        dl = str(case.get("expected_delta_raw", ""))
        return (
            f"{issuer} ({scope_vi}): kỳ {case.get('expected_period_prior')} là {pr}, "
            f"kỳ {case.get('expected_period_current')} là {cu}, thay đổi {dl} ({u}). "
            f"Báo cáo tài chính không có phần giải trình nguyên nhân của ban lãnh đạo (PARTIAL)."
        )
    if case.get("question_type") == "narrative":
        ns = case.get("expected_narrative_support") or {}
        phrases = ", ".join(ns.get("required_phrases") or [])
        return f"Ý kiến kiểm toán báo cáo tài chính hợp nhất {period or '2024'} của {issuer}: chấp nhận toàn phần, phản ánh trung thực và hợp lý ({phrases})."
    if case.get("question_type") == "comparison":
        ops = case.get("expected_operands") or []
        parts = [f"{op.get('issuer')}: {_fmt_vnd_human(str(op.get('value', '')), str(op.get('unit', 'VND')))}" for op in ops]
        delta = _fmt_vnd_human(str(case.get("expected_delta", "")), "VND")
        return f"So sánh {issuer} ({period or 'FY2024'}): " + "; ".join(parts) + f". Chênh lệch: {delta}."
    if case.get("expected_display"):
        return f"{issuer} ({scope_vi}, {period}): {case['expected_display']}."
    if case.get("expected_value") is not None:
        return f"{issuer} ({scope_vi}, {period}): {_fmt_vnd_human(str(case['expected_value']), str(case.get('expected_unit', 'VND')))}."
    return str(case.get("question") or "")


def _vn_extract_contexts(pred: dict[str, Any], max_contexts: int = 5) -> list[str]:
    contexts: list[str] = []
    seen: set[str] = set()
    for src in pred.get("sources") or ():
        if not isinstance(src, dict):
            continue
        sid = str(src.get("source_id") or src.get("filing_id") or "")
        pg = src.get("page")
        header = f"[Filing: {sid} | Page {pg}]"
        pieces = []
        for k in ("row_label", "section", "column_header", "cell_text", "quoted_span"):
            v = str(src.get(k) or "").strip()
            if v and v not in pieces:
                pieces.append(v)
        val = src.get("value")
        if val is not None:
            pieces.append(f"Value: {val} {src.get('unit') or ''}".strip())
        body = " | ".join(pieces) if pieces else str(src.get("citation") or "")
        txt = f"{header}\n{body}".strip()[:3500]
        if txt and txt not in seen and len(contexts) < max_contexts:
            seen.add(txt)
            contexts.append(txt)
    for cell in pred.get("cells") or ():
        if len(contexts) >= max_contexts or not isinstance(cell, dict):
            break
        txt = (
            f"[Verified Cell: {cell.get('ticker') or cell.get('issuer') or ''} | {cell.get('period') or ''} | {cell.get('scope') or ''}]\n"
            f"{cell.get('label') or cell.get('metric') or ''}: {cell.get('display') or cell.get('value') or ''} ({cell.get('unit') or ''})"
        ).strip()
        if txt not in seen:
            seen.add(txt)
            contexts.append(txt)
    if not contexts:
        contexts = ["[No eligible filing evidence available under requested cutoff/scope]"]
    return contexts


def export_rows(sec_preds_path: Path, vn_preds_path: Path | None) -> list[dict[str, Any]]:
    raw_fb = [json.loads(ln) for ln in pack.FINANCEBENCH_SOURCE_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    fb_by_id = {r["financebench_id"]: r for r in raw_fb}
    suite_packs = {DEV: pack.DEV_PACK, VAL: VALIDATION, HOLD: HOLD_CORPUS}
    pdf_pages_by_suite = {s: FrozenPdfPages.from_run(p / "pages.jsonl", p) for s, p in suite_packs.items()}

    sec_preds = [json.loads(ln) for ln in sec_preds_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    sec_rows: list[dict[str, Any]] = []
    for p in sec_preds:
        cid = p["id"]
        suite = p["suite"]
        fb = fb_by_id[cid]
        ctxs = _extract_contexts_for_case(p, pdf_pages_by_suite[suite], max_contexts=5, max_chars_per_context=2800)
        if not ctxs:
            for s in (p.get("sources") or ())[:3]:
                snip = str(s.get("snippet") or s.get("quoted_span") or s.get("value") or "").strip()
                if snip:
                    ctxs.append(f"[Filing: {s.get('document')} | Page {s.get('page')}]\n{snip[:2500]}")
        if not ctxs:
            ctxs = ["[No context retrieved]"]
        sec_rows.append(
            {
                "id": cid,
                "market": "SEC150",
                "cohort": suite,
                "answerable": True,
                "status": p.get("status"),
                "user_input": str(fb["question"]),
                "response": str(p.get("answer") or ""),
                "retrieved_contexts": ctxs,
                "reference": str(fb["answer"]),
            }
        )

    vn_rows: list[dict[str, Any]] = []
    if vn_preds_path is not None and vn_preds_path.is_file():
        dev44_raw = json.loads((REPO / "tests/fixtures/vn_real_eval_suite.json").read_text(encoding="utf-8"))
        dev44 = dev44_raw if isinstance(dev44_raw, list) else dev44_raw["cases"]
        val30_raw = json.loads((REPO / "tests/fixtures/vn_validation_30_suite.json").read_text(encoding="utf-8"))
        val30 = val30_raw if isinstance(val30_raw, list) else val30_raw["cases"]
        vn_roster = (
            [{**c, "cohort": "Dev50"} for c in dev44]
            + [{**c, "cohort": "Dev50"} for c in QUARTERLY_REAL_CASES]
            + [{**c, "cohort": "Validation30"} for c in val30]
        )
        vn_by_id = {c["id"]: c for c in vn_roster}
        vn_preds = [json.loads(ln) for ln in vn_preds_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        for p in vn_preds:
            cid = p["case_id"]
            exp = vn_by_id[cid]
            vn_rows.append(
                {
                    "id": cid,
                    "market": "VN80",
                    "cohort": p.get("cohort"),
                    "question_type": exp.get("question_type"),
                    "answerable": exp.get("expected_status") in {"VERIFIED", "PARTIAL"},
                    "status": p.get("status"),
                    "user_input": str(exp["question"]),
                    "response": str(p.get("answer") or ""),
                    "retrieved_contexts": _vn_extract_contexts(p, max_contexts=5),
                    "reference": _vn_gold_reference(exp),
                }
            )

    return sec_rows + vn_rows


class _RagasCacheLedger:
    """Isolated SQLite prompt cache + strict fresh-spend ledger."""

    def __init__(self, cache_db: Path, seed_cache: Path | None, approved_cap_usd: float) -> None:
        self.cache_db = cache_db
        self.approved_cap_usd = approved_cap_usd
        self._lock = threading.Lock()
        cache_db.parent.mkdir(parents=True, exist_ok=True)
        seeded = not cache_db.is_file() and seed_cache is not None and seed_cache.is_file()
        if seeded:
            shutil.copyfile(seed_cache, cache_db)
        with sqlite3.connect(cache_db) as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS llm_cache (
                    cache_key TEXT PRIMARY KEY,
                    model_id TEXT NOT NULL,
                    content TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL,
                    completion_tokens INTEGER NOT NULL,
                    cost_usd REAL NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS run_stats (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    cache_hits INTEGER NOT NULL DEFAULT 0,
                    fresh_calls INTEGER NOT NULL DEFAULT 0,
                    fresh_prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    fresh_completion_tokens INTEGER NOT NULL DEFAULT 0,
                    fresh_cost_usd REAL NOT NULL DEFAULT 0.0,
                    retries INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            if seeded:
                con.execute("DELETE FROM run_stats")
            con.execute("INSERT OR IGNORE INTO run_stats (id) VALUES (1)")
            con.commit()

    def summary(self) -> dict[str, Any]:
        with self._lock, sqlite3.connect(self.cache_db) as con:
            r = con.execute(
                "SELECT cache_hits, fresh_calls, fresh_prompt_tokens, fresh_completion_tokens, fresh_cost_usd, retries FROM run_stats WHERE id = 1"
            ).fetchone()
        return {
            "cache_hits": int(r[0] or 0),
            "fresh_calls": int(r[1] or 0),
            "fresh_prompt_tokens": int(r[2] or 0),
            "fresh_completion_tokens": int(r[3] or 0),
            "fresh_cost_usd": round(float(r[4] or 0.0), 6),
            "retries": int(r[5] or 0),
            "approved_cap_usd": self.approved_cap_usd,
            "remaining_usd": round(max(0.0, self.approved_cap_usd - float(r[4] or 0.0)), 6),
        }

    def get(self, key: str) -> str | None:
        with self._lock, sqlite3.connect(self.cache_db) as con:
            row = con.execute("SELECT content FROM llm_cache WHERE cache_key = ?", (key,)).fetchone()
            if row is not None:
                con.execute("UPDATE run_stats SET cache_hits = cache_hits + 1 WHERE id = 1")
                con.commit()
                return str(row[0])
        return None

    def put(self, key: str, model_id: str, content: str, ptok: int, ctok: int) -> None:
        cost = (ptok * RATE_IN_PER_M + ctok * RATE_OUT_PER_M) / 1_000_000.0
        with self._lock, sqlite3.connect(self.cache_db) as con:
            con.execute(
                "INSERT OR REPLACE INTO llm_cache VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key, model_id, content, ptok, ctok, cost, datetime.now(UTC).isoformat()),
            )
            con.execute(
                "UPDATE run_stats SET fresh_calls = fresh_calls + 1, fresh_prompt_tokens = fresh_prompt_tokens + ?, "
                "fresh_completion_tokens = fresh_completion_tokens + ?, fresh_cost_usd = fresh_cost_usd + ? WHERE id = 1",
                (ptok, ctok, cost),
            )
            con.commit()

    def record_retry(self) -> None:
        with self._lock, sqlite3.connect(self.cache_db) as con:
            con.execute("UPDATE run_stats SET retries = retries + 1 WHERE id = 1")
            con.commit()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--sec-preds", type=Path, default=DEFAULT_SEC_PREDS)
    parser.add_argument("--vn-preds", type=Path, default=DEFAULT_VN_PREDS)
    parser.add_argument("--seed-cache", type=Path, default=DEFAULT_SEED_CACHE)
    parser.add_argument("--mode", choices=["cache-only", "hosted"], default="cache-only")
    parser.add_argument("--approved-cap-usd", type=float, default=0.0)
    parser.add_argument("--reasoning-effort", type=str, default="medium")
    parser.add_argument("--max-workers", type=int, default=6)
    args = parser.parse_args()

    if args.mode == "hosted" and args.approved_cap_usd <= 0:
        raise ValueError("Hosted mode requires explicit positive --approved-cap-usd approved by the user.")

    _load_dotenv(REPO / ".env")
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    model_id = os.environ.get("GENERATOR_MODEL_ID", "openai/gpt-oss-120b").strip()
    if args.mode == "hosted" and not api_key:
        raise RuntimeError("GROQ_API_KEY missing for hosted mode")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    # Reject stale checkpoints before loading completed scores by case ID.
    manifest_path = args.out_dir / "evaluation-inputs.json"
    manifest = {
        "sec_sha256": hashlib.sha256(args.sec_preds.read_bytes()).hexdigest(),
        "vn_sha256": hashlib.sha256(args.vn_preds.read_bytes()).hexdigest(),
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "evaluator_sha256": hashlib.sha256((REPO / "src/evaluation/ragas_eval.py").read_bytes()).hexdigest(),
        "judge_model": model_id,
        "reasoning_effort": args.reasoning_effort,
    }
    rows_path = args.out_dir / "ragas_230_rows.json"
    per_case_jsonl = args.out_dir / "custom_ragas4_per_case.jsonl"
    if per_case_jsonl.exists() and not manifest_path.exists():
        raise ValueError("Unversioned checkpoint. Use a fresh --out-dir.")
    rows = export_rows(args.sec_preds, args.vn_preds)
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("Duplicate evaluation case IDs.")
    exported = {
        "sec150_count": sum(row["market"] == "SEC150" for row in rows),
        "vn80_count": sum(row["market"] == "VN80" for row in rows),
        "total_count": len(rows),
        "rows": rows,
    }
    payload = json.dumps(exported, indent=2, ensure_ascii=False)
    manifest["rows_sha256"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    if manifest_path.exists() and json.loads(manifest_path.read_text(encoding="utf-8")) != manifest:
        raise ValueError("Evaluation inputs changed. Use a fresh --out-dir.")
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    rows_path.write_text(payload, encoding="utf-8")

    cache_db = args.out_dir / "custom_ragas4_cache.sqlite"
    ledger = _RagasCacheLedger(cache_db, args.seed_cache, args.approved_cap_usd if args.mode == "hosted" else 0.0)

    misses: list[dict[str, Any]] = []
    miss_lock = threading.Lock()

    def _llm_fn(system: str, user: str) -> str:
        key = hashlib.sha256(
            json.dumps([model_id, args.reasoning_effort, system, user], sort_keys=True).encode("utf-8")
        ).hexdigest()
        cached = ledger.get(key)
        if cached is not None:
            return cached
        if args.mode == "cache-only":
            est_in = max(1, (len(system) + len(user)) // 4)
            est_out = 430
            est_usd = round((est_in * RATE_IN_PER_M + est_out * RATE_OUT_PER_M) / 1_000_000.0, 6)
            with miss_lock:
                misses.append({"cache_key": key, "est_in_tokens": est_in, "est_out_tokens": est_out, "est_cost_usd": est_usd})
            raise _CacheMissError(key)
        s = ledger.summary()
        if s["fresh_cost_usd"] >= ledger.approved_cap_usd:
            raise RuntimeError(f"Approved cap ${ledger.approved_cap_usd:.4f} reached (fresh=${s['fresh_cost_usd']:.4f})")
        payload = json.dumps(
            {
                "model": model_id,
                "temperature": 0.0,
                "max_tokens": 4096,
                "reasoning_effort": args.reasoning_effort,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            }
        ).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "FiSco-Eval/1.0",
        }
        last_err: Exception | None = None
        for attempt in range(6):
            req = urllib.request.Request(
                "https://api.groq.com/openai/v1/chat/completions", data=payload, headers=headers, method="POST"
            )
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                content = str(body["choices"][0]["message"]["content"] or "")
                usage = body.get("usage") or {}
                ptok = int(usage.get("prompt_tokens") or 0)
                ctok = int(usage.get("completion_tokens") or 0)
                ledger.put(key, model_id, content, ptok, ctok)
                return content
            except urllib.error.HTTPError as exc:
                last_err = exc
                ledger.record_retry()
                if exc.code in {429, 500, 502, 503, 504}:
                    time.sleep(min(25.0, 1.5 * (2**attempt)))
                    continue
                if exc.code == 400:
                    payload = json.dumps(
                        {
                            "model": model_id,
                            "temperature": 0.0,
                            "max_tokens": 4096,
                            "reasoning_effort": args.reasoning_effort,
                            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                        }
                    ).encode("utf-8")
                    continue
                raise
            except Exception as exc:
                last_err = exc
                ledger.record_retry()
                time.sleep(min(15.0, 1.5 * (2**attempt)))
        raise RuntimeError(f"Groq call failed after retries: {last_err}")

    from sentence_transformers import SentenceTransformer

    hf_hub = Path.home() / ".cache/huggingface/hub/models--sentence-transformers--all-MiniLM-L6-v2/snapshots"
    snaps = sorted(hf_hub.iterdir()) if hf_hub.is_dir() else []
    emb_ref = str(snaps[-1]) if snaps else "sentence-transformers/all-MiniLM-L6-v2"
    st_model = SentenceTransformer(emb_ref, device="cpu", local_files_only=True)
    emb_lock = threading.Lock()
    emb_mem: dict[str, list[float]] = {}

    def embed_fn(text: str) -> list[float]:
        with emb_lock:
            if text in emb_mem:
                return emb_mem[text]
            vec = st_model.encode(text, normalize_embeddings=True).tolist()
            emb_mem[text] = vec
            return vec

    done_by_id: dict[str, dict[str, Any]] = {}
    if per_case_jsonl.is_file():
        for ln in per_case_jsonl.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                rec = json.loads(ln)
                if rec.get("complete"):
                    done_by_id[rec["id"]] = rec

    pending = [r for r in rows if r["id"] not in done_by_id]
    write_lock = threading.Lock()
    incomplete_ids: list[str] = []

    def _eval_one(r: dict[str, Any]) -> dict[str, Any]:
        q, ans, ctxs, ref = r["user_input"], r["response"], r["retrieved_contexts"], r["reference"]
        released = r.get("status") in {"VERIFIED", "PARTIAL"}
        out: dict[str, Any] = {
            "id": r["id"],
            "market": r["market"],
            "cohort": r.get("cohort"),
            "answerable": r.get("answerable", True),
            "status": r.get("status"),
            "released": released,
            "complete": True,
            "faithfulness": None,
            "answer_relevancy": None,
            "context_precision": None,
            "context_recall": None,
            "invalid_verdicts": {"faithfulness": 0, "answer_relevancy": 0, "context_precision": 0, "context_recall": 0},
        }
        try:
            faith = score_faithfulness(question=q, answer=ans, contexts=ctxs, llm=_llm_fn) if released else {"score": None, "invalid_verdict_count": 0}
            out["faithfulness"] = faith.get("score")
            out["invalid_verdicts"]["faithfulness"] = faith.get("invalid_verdict_count", 0)
        except _CacheMissError:
            out["complete"] = False
        try:
            ar = score_answer_relevancy(question=q, answer=ans, llm=_llm_fn, embed_fn=embed_fn) if released else {"score": 0.0, "invalid_verdict_count": 0}
            out["answer_relevancy"] = ar.get("score")
            out["invalid_verdicts"]["answer_relevancy"] = ar.get("invalid_verdict_count", 0)
        except _CacheMissError:
            out["complete"] = False
        try:
            cp = score_context_precision(question=q, ground_truth=ref, contexts=ctxs, llm=_llm_fn)
            out["context_precision"] = cp.get("score")
            out["invalid_verdicts"]["context_precision"] = cp.get("invalid_verdict_count", 0)
        except _CacheMissError:
            out["complete"] = False
        try:
            cr = score_context_recall(question=q, ground_truth=ref, contexts=ctxs, llm=_llm_fn)
            out["context_recall"] = cr.get("score")
            out["invalid_verdicts"]["context_recall"] = cr.get("invalid_verdict_count", 0)
        except _CacheMissError:
            out["complete"] = False
        return out

    if pending:
        workers = 1 if args.mode == "cache-only" else args.max_workers
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for rec in pool.map(_eval_one, pending):
                if rec["complete"]:
                    with write_lock:
                        with per_case_jsonl.open("a", encoding="utf-8") as fh:
                            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        done_by_id[rec["id"]] = rec
                else:
                    incomplete_ids.append(rec["id"])

    all_done = list(done_by_id.values())
    sec_done = [r for r in all_done if r["market"] == "SEC150"]
    vn_done = [r for r in all_done if r["market"] == "VN80"]
    vn_ans = [r for r in vn_done if r.get("answerable")]

    def _invalid_counts(sub: list[dict[str, Any]]) -> dict[str, int]:
        return {
            m: sum(int((r.get("invalid_verdicts") or {}).get(m) or 0) for r in sub)
            for m in ("faithfulness", "answer_relevancy", "context_precision", "context_recall")
        }

    summary = {
        "schema_version": "fisco-custom-ragas4-c3d3e76-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "mode": args.mode,
        "evaluator": "src/evaluation/ragas_eval.py (FiSco custom 4-metric evaluator, not official ragas library)",
        "judge_model": model_id,
        "reasoning_effort": args.reasoning_effort,
        "embedding_model": "sentence-transformers/all-MiniLM-L6-v2",
        "complete_cases": len(all_done),
        "incomplete_cases": len(incomplete_ids),
        "incomplete_case_ids": sorted(incomplete_ids),
        "uncached_calls_needed": len(misses),
        "uncached_est_cost_usd": round(sum(m["est_cost_usd"] for m in misses), 6),
        "budget": ledger.summary(),
        "sec150": {**summarize_ragas(sec_done), "invalid_verdicts": _invalid_counts(sec_done)},
        "vn80_all": {**summarize_ragas(vn_done), "invalid_verdicts": _invalid_counts(vn_done)},
        "vn80_answerable": {**summarize_ragas(vn_ans), "invalid_verdicts": _invalid_counts(vn_ans)},
        "combined_230": {**summarize_ragas(all_done), "invalid_verdicts": _invalid_counts(all_done)},
    }
    (args.out_dir / "custom_ragas4_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
