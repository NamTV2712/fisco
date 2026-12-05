"""Unified milestone replay runner verifying input/grader/model hashes and emitting compact scorecards."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from configs.financebench import (
    P1_CORPUS_FINGERPRINT,
    P1_EMBEDDING_REVISION,
    P1_INDEX_ID,
)
from scripts.financebench_dev_pack import DEV_PACK, load_dev_questions, verify_dev_pack
from scripts.report_filing_evidence_replay import signature
from scripts.run_filing_evidence_replay import DEV24, DEV24_HASH, grade_vn, summarize
from src.evaluation.filing_dev import (
    DEV_QUESTIONS_DIGEST,
    grader_fingerprint,
    source_fingerprint,
)
from src.ingestion.vn_pdf_store import VN_OCR_MODEL_FINGERPRINT, VnPilotCache
from src.retrieval.canonical_json import canonical_sha256


VALID_MARKETS = ("sec", "vn", "all")
DEFAULT_MODES = ("cold", "warm", "ties")
VN_SPLIT_MANIFEST_PATH = Path("docs/VN_EVAL_SPLIT_MANIFEST.json")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_head() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def _subprocess_env(market: str) -> dict[str, str]:
    env = dict(os.environ)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    env["PYTHONUTF8"] = "1"
    hf_cache = Path(".local/hf-cache")
    if market == "sec" and hf_cache.is_dir() and "HF_HOME" not in env:
        env["HF_HOME"] = str(hf_cache.resolve())
    return env


def verify_replay_inputs(
    market: str,
    *,
    sec_source_path: Path = DEV_PACK / "questions.jsonl",
    p1_run: Path = DEV_PACK,
    p1_page_cache: Path = DEV_PACK / "pages.jsonl",
    vn_fixture_path: Path = DEV24,
    vn_cache: VnPilotCache | None = None,
    check_models: bool = True,
) -> tuple[dict[str, Any], list[str]]:
    """Verify required question, PDF, index, model, and grader inputs and return (manifest, missing_or_errors)."""
    errors: list[str] = []
    manifest: dict[str, Any] = {
        "grader_sha256": grader_fingerprint(),
        "source_sha256": source_fingerprint(),
    }

    markets = ("sec", "vn") if market == "all" else (market,)

    if "sec" in markets:
        sec_info: dict[str, Any] = {
            "question_source": str(sec_source_path),
            "expected_questions_sha256": DEV_QUESTIONS_DIGEST,
            "p1_index_id": P1_INDEX_ID,
            "p1_corpus_fingerprint": P1_CORPUS_FINGERPRINT,
            "p1_embedding_revision": P1_EMBEDDING_REVISION,
            "p1_page_cache": str(p1_page_cache),
        }
        if not sec_source_path.is_file():
            errors.append(f"MISSING sec_question_source ({sec_source_path}) — build the FinanceBench dev package")
        else:
            try:
                if sec_source_path != p1_run / "questions.jsonl":
                    raise ValueError("SEC questions must be inside the isolated dev package")
                sec_info["dev_pack"] = verify_dev_pack(p1_run)
                rows, labels = load_dev_questions(p1_run)
                sec_info["question_count"] = len(rows)
                sec_info["question_source_sha256"] = _sha256_file(sec_source_path)
                sec_info["dev_questions_sha256"] = DEV_QUESTIONS_DIGEST
                sec_info["gold_issuers"] = sorted({v["company"] for v in labels.values()})
            except Exception as exc:
                errors.append(f"INVALID sec_question_source ({sec_source_path}): {exc}")

        if not p1_page_cache.is_file():
            errors.append(
                f"MISSING sec_pdf_page_cache ({p1_page_cache}) — run: python -m scripts.run_financebench_retrieval"
            )
        else:
            sec_info["p1_page_cache_sha256"] = _sha256_file(p1_page_cache)

        em_path = p1_run / "embedding_manifest.json"
        im_path = p1_run / "index_manifest.json"
        ec_path = p1_run / "embedded_chunks.jsonl"
        for label_name, path in (
            ("sec_embedding_manifest", em_path),
            ("sec_index_manifest", im_path),
            ("sec_embedded_chunks", ec_path),
        ):
            if not path.is_file():
                errors.append(f"MISSING {label_name} ({path}) — run: python -m scripts.run_financebench_retrieval")

        if em_path.is_file() and im_path.is_file() and ec_path.is_file():
            em = json.loads(em_path.read_bytes())
            im = json.loads(im_path.read_bytes())
            if im.get("index_id") != P1_INDEX_ID:
                errors.append(f"HASH_MISMATCH sec_index_id: expected {P1_INDEX_ID}, got {im.get('index_id')}")
            if im.get("embedding_manifest_sha256") != canonical_sha256(em):
                errors.append("HASH_MISMATCH sec_embedding_manifest_sha256")
            if em.get("corpus_fingerprint") != P1_CORPUS_FINGERPRINT:
                errors.append(
                    f"HASH_MISMATCH sec_corpus_fingerprint: expected {P1_CORPUS_FINGERPRINT}, got {em.get('corpus_fingerprint')}"
                )
            if em.get("embedding_model_revision") != P1_EMBEDDING_REVISION:
                errors.append(
                    f"HASH_MISMATCH sec_embedding_model_revision: expected {P1_EMBEDDING_REVISION}, got {em.get('embedding_model_revision')}"
                )
            actual_ec_sha = "sha256:" + _sha256_file(ec_path)
            if actual_ec_sha != em.get("embedded_file_sha256"):
                errors.append(
                    f"HASH_MISMATCH sec_embedded_chunks ({ec_path}): expected {em.get('embedded_file_sha256')}, got {actual_ec_sha}"
                )
            sec_info["embedded_file_sha256"] = actual_ec_sha
            sec_info["embedding_manifest_sha256"] = canonical_sha256(em)

        if check_models:
            candidates = [
                Path(os.environ["HF_HOME"]) if "HF_HOME" in os.environ else None,
                Path(".local/hf-cache"),
                Path.home() / ".cache" / "huggingface",
            ]
            nomic_snap = None
            for base in candidates:
                if base is None:
                    continue
                cand = base / "hub" / "models--nomic-ai--nomic-embed-text-v1.5" / "snapshots" / P1_EMBEDDING_REVISION
                if cand.is_dir():
                    nomic_snap = cand
                    break
            if nomic_snap is None:
                errors.append(
                    f"MISSING sec_embedding_model_snapshot (nomic-ai/nomic-embed-text-v1.5@{P1_EMBEDDING_REVISION}) — pre-cache in .local/hf-cache or HF_HOME"
                )
            else:
                sec_info["embedding_model_snapshot"] = str(nomic_snap)

        manifest["sec"] = sec_info

    if "vn" in markets:
        vn_info: dict[str, Any] = {
            "question_fixture": str(vn_fixture_path),
            "expected_fixture_sha256": DEV24_HASH,
            "ocr_model_fingerprint": VN_OCR_MODEL_FINGERPRINT,
        }
        if not vn_fixture_path.is_file():
            errors.append(f"MISSING vn_question_fixture ({vn_fixture_path})")
        else:
            actual_vn_hash = _sha256_file(vn_fixture_path)
            vn_info["fixture_sha256"] = actual_vn_hash
            if actual_vn_hash != DEV24_HASH:
                errors.append(
                    f"HASH_MISMATCH vn_question_fixture ({vn_fixture_path}): expected {DEV24_HASH}, got {actual_vn_hash}"
                )
            else:
                cases = json.loads(vn_fixture_path.read_bytes())["cases"]
                vn_info["case_count"] = len(cases)
                cache = vn_cache or VnPilotCache()
                checked_pdfs: dict[str, str] = {}
                for case in cases:
                    sid = case["source_id"]
                    if sid in checked_pdfs:
                        continue
                    ver = cache.get_version_by_source_id(sid)
                    pdf = cache.cached_pdf_path(ver) if ver else None
                    if not pdf or not pdf.is_file():
                        errors.append(f"MISSING vn_pdf ({sid}) in cache ({cache.root})")
                        continue
                    pdf_sha = _sha256_file(pdf)
                    if pdf_sha != case["sha256"]:
                        errors.append(
                            f"HASH_MISMATCH vn_pdf ({sid}): expected {case['sha256']}, got {pdf_sha}"
                        )
                    else:
                        checked_pdfs[sid] = pdf_sha
                vn_info["verified_pdfs"] = checked_pdfs

        if check_models:
            try:
                from src.ingestion.vn_narrative_index import get_default_vn_embedder

                embedder = get_default_vn_embedder(local_files_only=True)
                if embedder is None:
                    errors.append(
                        "MISSING vn_multilingual_embedder — pre-cache intfloat/multilingual-e5-small in HF cache"
                    )
                else:
                    vn_info["multilingual_embedder_ready"] = True
            except Exception as exc:
                errors.append(f"INVALID vn_multilingual_embedder: {exc}")

        if VN_SPLIT_MANIFEST_PATH.is_file():
            split_doc = json.loads(VN_SPLIT_MANIFEST_PATH.read_bytes())
            vn_info["split_manifest_sha256"] = _sha256_file(VN_SPLIT_MANIFEST_PATH)
            val_split = split_doc.get("splits", {}).get("validation_reserved", {})
            vn_info["previously_opened_validation_status"] = val_split.get("status")
            vn_info["previously_opened_validation_issuers"] = [
                ticker for group in val_split.get("issuers", {}).values() for ticker in group
            ]
        else:
            errors.append(f"MISSING vn_split_manifest ({VN_SPLIT_MANIFEST_PATH})")

        manifest["vn"] = vn_info

    return manifest, errors


def _run_vn_unpinned_check(run_dir: Path) -> dict[str, Any]:
    """Verify all 16 positive VN dev24 questions succeed when no document pin is supplied."""
    from src.ingestion import vn_narrative_index
    from src.runtime.vietnam_provider import VietnamVasProvider

    cases = json.loads(DEV24.read_bytes())["cases"]
    positives = [c for c in cases if c["kind"] != "trap"]
    cache = VnPilotCache()
    cache.root = run_dir / "vn-index"
    provider = VietnamVasProvider(
        cache=cache,
        auto_fetch_hose=False,
        auto_fetch_top50=False,
        use_narrative_reranker=False,
    )
    # Ensure indexes exist (warm from the serving replay)
    embedder = vn_narrative_index.get_default_vn_embedder(local_files_only=True)
    if embedder is None:
        raise RuntimeError("VN unpinned check requires cached multilingual embedding model")

    passed = 0
    failed: list[dict[str, Any]] = []
    for case in positives:
        out = provider.answer_question(
            case["question"],
            selected_source_id=None,
            knowledge_as_of=case["cutoff"],
            language="vi",
        )
        verdict = grade_vn(case, out)
        if verdict == "grounded_correct":
            passed += 1
        else:
            failed.append({"id": case["id"], "issuer": case["issuer"], "status": out.get("status"), "judgment": verdict})
    return {
        "positive_total": len(positives),
        "supported": passed,
        "failed": failed,
    }


def _summarize_sec_runs(runs: list[dict[str, Any]], gold: dict[str, Any]) -> dict[str, Any]:
    arm_key = "B"
    trajectories = [{c["id"]: c for c in run["arms"][arm_key]["cases"]} for run in runs]
    base_cases = runs[0]["arms"][arm_key]["cases"]
    unstable = [
        cid
        for cid in trajectories[0]
        if any(signature(t[cid]) != signature(trajectories[0][cid]) for t in trajectories[1:])
    ]
    warm_run = next((r for r in runs if r["mode"] == "warm"), runs[0])
    warm_cases = warm_run["arms"][arm_key]["cases"]
    summary = warm_run["arms"][arm_key]["summary"]
    retrieved = [c for c in warm_cases if c.get("ranked_pages")]

    rounding_or_mismatches: list[dict[str, Any]] = []
    for c in warm_cases:
        if c["judgment"] == "content_mismatch":
            label = gold.get(c["id"], {})
            linked_cells = c.get("linked_fiscal_cells") or []
            rounding_or_mismatches.append(
                {
                    "id": c["id"],
                    "issuer": c["issuer"],
                    "status": c["status"],
                    "strict_verdict": c["judgment"],
                    "reference_answer": label.get("answer"),
                    "rendered_answer": c["answer"],
                    "linked_fiscal_cells": linked_cells,
                }
            )

    per_case_compact = [
        {
            "id": c["id"],
            "issuer": c["issuer"],
            "status": c["status"],
            "judgment": c["judgment"],
            "gold_document_hit": bool(c.get("gold_document_hit")),
            "gold_pages_in_first_five": int(c.get("gold_pages_in_first_five", 0)),
            "gold_pages_total": int(c.get("gold_pages_total", 0)),
            "linked_fiscal_cells_count": len(c.get("linked_fiscal_cells") or []),
        }
        for c in warm_cases
    ]

    return {
        "policy": "B (scoped filing filter)",
        "total": summary["total"],
        "grounded_correct": summary["judgments"].get("grounded_correct", 0),
        "verified": summary["verified"],
        "wrong_verified": summary["wrong_verified"],
        "judgments": summary["judgments"],
        "upper95_if_zero": summary["upper95_if_zero"],
        "retrieval": {
            "queries_invoking_retrieval": len(retrieved),
            "gold_document_hit": sum(1 for c in retrieved if c.get("gold_document_hit")),
            "gold_pages_in_first_five": sum(int(c.get("gold_pages_in_first_five", 0)) for c in retrieved),
            "gold_pages_total": sum(int(c.get("gold_pages_total", 0)) for c in retrieved),
            "questions_with_linked_fiscal_cell": sum(1 for c in warm_cases if c.get("linked_fiscal_cells")),
        },
        "content_mismatches": rounding_or_mismatches,
        "unstable_ids": unstable,
        "timings": {
            r["mode"]: {
                "index_setup_ms": r["arms"][arm_key]["index_setup_ms"],
                "p50_ms": r["arms"][arm_key]["summary"]["p50_ms"],
                "p95_ms": r["arms"][arm_key]["summary"]["p95_ms"],
            }
            for r in runs
        },
        "case_count_verified": len(base_cases),
        "per_case_compact": per_case_compact,
    }


def _summarize_vn_runs(runs: list[dict[str, Any]], unpinned: dict[str, Any] | None) -> dict[str, Any]:
    arm_key = "D"
    trajectories = [{c["id"]: c for c in run["arms"][arm_key]["cases"]} for run in runs]
    unstable = [
        cid
        for cid in trajectories[0]
        if any(signature(t[cid]) != signature(trajectories[0][cid]) for t in trajectories[1:])
    ]
    warm_run = next((r for r in runs if r["mode"] == "warm"), runs[0])
    warm_cases = warm_run["arms"][arm_key]["cases"]
    summary = summarize(warm_cases)
    positives = [c for c in warm_cases if c["kind"] != "trap"]
    traps = [c for c in warm_cases if c["kind"] == "trap"]

    per_case_compact = [
        {
            "id": c["id"],
            "issuer": c["issuer"],
            "kind": c["kind"],
            "status": c["status"],
            "judgment": c["judgment"],
        }
        for c in warm_cases
    ]

    result: dict[str, Any] = {
        "policy": "D (scoped selection + section-aware chunking)",
        "total": len(warm_cases),
        "supported_answers": sum(1 for c in positives if c["judgment"] == "grounded_correct"),
        "supported_answers_total": len(positives),
        "correct_refusals": sum(1 for c in traps if c["judgment"] == "correct_refusal"),
        "correct_refusals_total": len(traps),
        "verified_or_partial": sum(1 for c in warm_cases if c["status"] in {"VERIFIED", "PARTIAL"}),
        "wrong_verified": summary["wrong_verified"],
        "judgments": summary["judgments"],
        "upper95_if_zero": summary["upper95_if_zero"],
        "unstable_ids": unstable,
        "timings": {
            r["mode"]: {
                "index_setup_ms": r["arms"][arm_key]["index_setup_ms"],
                "p50_ms": r["arms"][arm_key]["summary"]["p50_ms"],
                "p95_ms": r["arms"][arm_key]["summary"]["p95_ms"],
            }
            for r in runs
        },
        "per_case_compact": per_case_compact,
    }
    if unpinned is not None:
        result["unpinned_positive_check"] = unpinned
    return result


def run_milestone_replay(
    *,
    milestone: str,
    market: str,
    out_dir: Path,
    modes: tuple[str, ...] = DEFAULT_MODES,
    check_inputs_only: bool = False,
    write_scorecard: Path | None = None,
    run_unpinned_vn: bool = True,
    overwrite: bool = False,
) -> dict[str, Any]:
    if market not in VALID_MARKETS:
        raise ValueError(f"Unsupported market {market!r}; expected one of {VALID_MARKETS}")

    manifest, errors = verify_replay_inputs(market)
    if errors:
        detail = "\n".join(f"  - {e}" for e in errors)
        raise FileNotFoundError(f"Input verification failed for milestone={milestone} market={market}:\n{detail}")

    if check_inputs_only:
        return {"milestone": milestone, "market": market, "inputs_verified": True, "manifest": manifest}

    scorecard_path = out_dir / "scorecard.json"
    if scorecard_path.exists() and not overwrite:
        raise FileExistsError(
            f"Run directory already contains {scorecard_path}. "
            "Use a new --out directory to preserve each run separately, or pass --overwrite."
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    markets = ("sec", "vn") if market == "all" else (market,)
    scorecard: dict[str, Any] = {
        "schema": "fisco-milestone-scorecard-v1",
        "milestone": milestone,
        "market": market,
        "modes": list(modes),
        "git_head": _git_head(),
        "source_sha256": manifest["source_sha256"],
        "grader_sha256": manifest["grader_sha256"],
        "inputs": manifest,
        "reproduce_command": (
            f"python -m scripts.run_milestone_replay --milestone {milestone} "
            f"--market {market} --out {out_dir.as_posix()}"
        ),
    }

    for mkt in markets:
        env = _subprocess_env(mkt)
        runs: list[dict[str, Any]] = []
        for mode in modes:
            cmd = [sys.executable, "-m"]
            if mkt == "sec":
                cmd.extend(["scripts.financebench_dev_pack", "replay"])
            else:
                cmd.extend(["scripts.run_filing_evidence_replay", "--market", mkt, "--serving-only"])
            cmd.extend(["--mode", mode, "--out", str(out_dir)])
            subprocess.run(cmd, env=env, check=True)
            receipt_path = out_dir / f"{mkt}-serving-{mode}.json"
            runs.append(json.loads(receipt_path.read_bytes()))

        if len({r["source_sha256"] for r in runs}) != 1 or len({r["data_sha256"] for r in runs}) != 1:
            raise ValueError(f"{mkt}: source or dataset hash changed across modes {modes}")

        if mkt == "sec":
            _, gold = load_dev_questions(DEV_PACK)
            scorecard["sec"] = _summarize_sec_runs(runs, gold)
        else:
            unpinned = _run_vn_unpinned_check(out_dir) if run_unpinned_vn else None
            scorecard["vn"] = _summarize_vn_runs(runs, unpinned)

    scorecard_path.write_text(json.dumps(scorecard, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    if write_scorecard is not None:
        write_scorecard.parent.mkdir(parents=True, exist_ok=True)
        write_scorecard.write_text(json.dumps(scorecard, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    return scorecard


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--milestone", required=True, help="Milestone label, e.g. M0, M1, ..., M6.")
    parser.add_argument("--market", choices=VALID_MARKETS, default="all")
    parser.add_argument("--out", type=Path, required=True, help="Dedicated output directory for this run.")
    parser.add_argument(
        "--modes",
        default="cold,warm,ties",
        help="Comma-separated replay modes (default: cold,warm,ties).",
    )
    parser.add_argument("--check-inputs-only", action="store_true", help="Verify hashes and missing inputs without running.")
    parser.add_argument("--write-scorecard", type=Path, default=None, help="Optional tracked path to copy compact scorecard.")
    parser.add_argument("--skip-unpinned-vn", action="store_true", help="Skip the unpinned VN positive check.")
    parser.add_argument("--overwrite", action="store_true", help="Allow reusing an output directory that has a scorecard.")
    args = parser.parse_args()

    modes = tuple(m.strip() for m in args.modes.split(",") if m.strip())
    for mode in modes:
        if mode not in DEFAULT_MODES:
            parser.error(f"Invalid mode {mode!r}; expected subset of {DEFAULT_MODES}")

    try:
        result = run_milestone_replay(
            milestone=args.milestone,
            market=args.market,
            out_dir=args.out,
            modes=modes,
            check_inputs_only=args.check_inputs_only,
            write_scorecard=args.write_scorecard,
            run_unpinned_vn=not args.skip_unpinned_vn,
            overwrite=args.overwrite,
        )
    except (FileNotFoundError, FileExistsError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.check_inputs_only:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    summary: dict[str, Any] = {"milestone": result["milestone"], "out": str(args.out)}
    if "sec" in result:
        sec = result["sec"]
        summary["sec"] = {
            "grounded_correct": f"{sec['grounded_correct']}/{sec['total']}",
            "verified": f"{sec['verified']}/{sec['total']}",
            "wrong_verified": sec["wrong_verified"],
            "doc_hit": f"{sec['retrieval']['gold_document_hit']}/{sec['retrieval']['queries_invoking_retrieval']}",
            "page_recall_at_5": f"{sec['retrieval']['gold_pages_in_first_five']}/{sec['retrieval']['gold_pages_total']}",
            "unstable": sec["unstable_ids"],
        }
    if "vn" in result:
        vn = result["vn"]
        summary["vn"] = {
            "supported": f"{vn['supported_answers']}/{vn['supported_answers_total']}",
            "refusals": f"{vn['correct_refusals']}/{vn['correct_refusals_total']}",
            "wrong_verified": vn["wrong_verified"],
            "unpinned": (
                f"{vn['unpinned_positive_check']['supported']}/{vn['unpinned_positive_check']['positive_total']}"
                if "unpinned_positive_check" in vn
                else "skipped"
            ),
            "unstable": vn["unstable_ids"],
        }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
