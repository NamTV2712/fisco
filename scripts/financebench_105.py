"""Isolated replay of the two exposed FinanceBench cohorts. Never select held-out inputs."""
import json
import re
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from scripts import financebench_dev_pack as pack
from src.evaluation.qualification_receipts import (
    QualificationQuestion, load_frozen_predictions, sha256_bytes, write_once, write_rows,
)

OPENED = Path(".local/milestones/upgrade/fd8bd19/validation45")
VALIDATION = OPENED / "corpus"
DEV = "financebench_dev60"
VAL = "financebench_validation45"


def roster():
    from scripts.run_m39_offline_abc_replay import _financebench_order

    dev = [QualificationQuestion(id=r["case_id"], suite=DEV, question=r["question"], issuer=r["company"])
           for r in _financebench_order()]
    payload = (OPENED / "prediction/questions.jsonl").read_bytes()
    if sha256_bytes(payload) != "ca8fe0e347bbad6dffc43f108d433eb65d0dfc522da3678848188ba0a6e7c356":
        raise ValueError("Validation input differs from the first authorized exposure")
    val = [QualificationQuestion.model_validate_json(line).model_copy(update={"document": None})
           for line in payload.splitlines()]
    if (len(dev) != 60 or len(val) != 45 or len({q.id for q in dev + val}) != 105
            or any(q.suite != VAL or q.pinned_document for q in val)
            or {q.issuer for q in dev} & {q.issuer for q in val}):
        raise ValueError("Unexpected FinanceBench cohort")
    return tuple(dev + val)


def labels_for(items):
    ids = {q.id for q in items}
    source = pack.FINANCEBENCH_SOURCE_PATH
    expected = json.loads((OPENED / "manifest.json").read_bytes())["source_hash"]
    if "sha256:" + sha256_bytes(source.read_bytes()) != expected:
        raise ValueError("FinanceBench reference file changed")
    labels = {}
    with source.open("rb") as f:
        for line in f:
            match = re.search(rb'"financebench_id"\s*:\s*"([A-Za-z0-9_-]+)"', line)
            if match and match[1].decode() in ids:
                key = match[1].decode()
                if key in labels:
                    raise ValueError("Duplicate reference")
                labels[key] = json.loads(line)
    if set(labels) != ids or any(labels[q.id]["question"] != q.question or
                                 labels[q.id]["company"] != q.issuer for q in items):
        raise ValueError("FinanceBench reference mismatch")
    return labels


def run(args, sha):
    import os
    from scripts.qualify_product import _budget, _launch_worker, _profiles, _git
    from scripts.score_dev60_v2 import ComplexityRouter, FrozenPdfPages, GRADER_V2_VERSION, judge_grounded_v2, linked_locations
    from src.runtime.evidence_gated_llm_reader import _SYSTEM_PROMPT

    if args.mode == "full":
        from decimal import Decimal

        model = _profiles(args.approved_rates)["generator"]
        if model.input_usd_per_million < Decimal("0.33") or model.output_usd_per_million < Decimal("0.71"):
            raise ValueError("Refresh generator prices before approving this workload")
    out = args.out
    items = roster()
    digest = write_rows(out / "questions.jsonl", [q.model_dump() for q in items])
    packs = {DEV: pack.DEV_PACK, VAL: VALIDATION}
    from src.evaluation.filing_adjudication import (
        ADJUDICATION_PROTOCOL_VERSION,
        FROZEN_V2_GRADER_SHA256,
        verify_frozen_scorers,
    )
    if pack.grader_fingerprint() != pack.M6_GRADER:
        raise ValueError("Frozen M6 changed")
    verify_frozen_scorers()
    manifest = dict(git_sha=sha, mode=args.mode, questions_sha256=digest,
                    model_profiles={k: asdict(v) for k, v in _profiles(args.approved_rates).items()},
                    approved_cap=str(args.approved_cap_usd or 0), frozen_m6=pack.M6_GRADER,
                    v2_grader_sha256=FROZEN_V2_GRADER_SHA256,
                    adjudication_protocol=ADJUDICATION_PROTOCOL_VERSION,
                    issuer_context_protocol="authorized_workspace_issuer_v1",
                    operation_engine_version="comparative_financial_v2",
                    clean_candidate=not bool(_git("status","--porcelain","--untracked-files=all")),
                    launch_authorization=getattr(args,"authorization_hash",None),
                    grader=GRADER_V2_VERSION, prompt=sha256_bytes(_SYSTEM_PROMPT.encode()),
                    retrieval_policy="statement + scoped page hybrid/" + os.getenv("FISCO_READER_POLICY", "R0"),
                    corpus={k: sha256_bytes((v / "run_manifest.json").read_bytes()) for k, v in packs.items()})
    if manifest["corpus"][VAL] != "4ad7a67a59668dad96a437c2656ffb08bc5028cb05876466f111323196d8276b":
        raise ValueError("Validation corpus changed")
    write_once(out / "candidate-manifest.json", json.dumps(manifest, default=str, indent=2).encode())
    if not (out / "predictions.sha256").exists():
        _launch_worker(args, digest)
    lock, rows = load_frozen_predictions(out / "predictions.jsonl", items)
    labels = labels_for(items)
    extractor = ComplexityRouter().extractor
    judgments = []
    summary = dict(git_sha=sha, prediction_sha256=lock, provider=_budget(args).report(), mode=args.mode)
    for suite, root in packs.items():
        pages = FrozenPdfPages.from_run(root / "pages.jsonl", root)
        chunks, _ = pack.development_vectors({q.issuer for q in items if q.suite == suite}, run=root)
        sources = {c["chunk_id"]: c for c in chunks}
        for row in rows:
            if row["suite"] != suite:
                continue
            label = labels[row["id"]]
            claims = (row.get("verification") or {}).get("claims", [])
            case = {**row, "claims": claims, "verification": {"claims": claims}}
            scale = extractor.extract(row["question"]).requested_scale
            result = judge_grounded_v2(label, case, requested_scale=scale,
                                       reopenable_locations=linked_locations(case, pages))
            strict = (pack.judge_dev_answer(label, row, requested_scale=scale, source_chunks=sources)
                      if row["measurement"] == "EXECUTED" else "UNMEASURED")
            judgments.append(dict(id=row["id"], suite=suite, prediction_sha256=lock,
                                  measurement=row["measurement"], status=row["status"], strict=strict, **result))
        cohort = [j for j in judgments if j["suite"] == suite]
        summary[suite] = dict(total=len(cohort), v2_pass=sum(j["passed"] for j in cohort),
                              **{key: dict(Counter(j[key] for j in cohort))
                                 for key in ("measurement", "verdict", "status", "strict")})
    write_rows(out / "judgments.jsonl", judgments)
    write_once(out / "summary.json", json.dumps(summary, indent=2).encode())
    return summary

def audit_reader_context(directory):
    """Post-score audit of the exposed roster. No access from the prediction worker."""
    from collections import defaultdict
    from math import ceil

    from src.evaluation.qualification_receipts import load_frozen_predictions

    items = roster()
    digest, rows = load_frozen_predictions(directory / "predictions.jsonl", items)
    summary = json.loads((directory / "summary.json").read_bytes())
    if digest != summary["prediction_sha256"]:
        raise ValueError("Summary mismatch")
    labels = labels_for(items)
    results = []
    timings = defaultdict(list)
    for row in rows:
        timings[row["suite"]].append(row["elapsed_ms"])
        if not row["prepared_context"]:
            continue
        trace = row["retrieval_trace"]
        reference = {(e["doc_name"], e["evidence_page_num"]) for e in labels[row["id"]]["evidence"]}
        if not reference:
            raise ValueError("Missing reference pages")
        stages = {key: list(dict.fromkeys(map(tuple, trace.get(key, ())))) for key in ("bm25", "dense")}
        stages["first"] = [(e["document_id"], e["page_1based"] - 1)
                           for e in row["prepared_context"][0]["excerpts"]]
        stages["combined"] = list(dict.fromkeys((e["document_id"], e["page_1based"] - 1)
                                                for c in row["prepared_context"] for e in c["excerpts"]))
        metrics = {}
        for stage, pages in stages.items():
            for depth in (5, 10, 16):
                overlap = reference.intersection(pages[:depth])
                metrics[f"{stage}_any@{depth}"] = bool(overlap)
                metrics[f"{stage}_all@{depth}"] = overlap == reference
                metrics[f"{stage}_recall@{depth}"] = len(overlap) / len(reference)
        results.append(dict(id=row["id"], metrics=metrics, reranked=trace.get("reranked", False),
                            structured=bool(trace.get("structured")), pool=trace.get("pool_count")))
    return dict(prediction_sha256=digest, rows=results, reader_count=len(results),
                p95={k: sorted(t)[ceil(.95 * len(t))-1] for k, t in timings.items()},
                totals={m: sum(r["metrics"][m] for r in results) for m in results[0]["metrics"]} if results else {})
