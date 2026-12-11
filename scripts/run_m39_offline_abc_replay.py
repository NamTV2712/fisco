"""Prepare label-free development inputs and audit historical FinRank receipts."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from scripts.financebench_dev_pack import DEV_PACK, M6_GRADER, load_dev_questions
from scripts.run_finrank_external import _cases as finrank_cases, _gold_pages, _normalize
from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.evaluation.filing_dev import DEV_QUESTIONS_DIGEST, grader_fingerprint, judge_dev_answer
from src.evaluation.financial_conclusion_scorer import extract_financial_quantities, score_final_conclusion_numeric
from src.evaluation.qualification_receipts import QualificationQuestion, judge_predictions, question_inputs, sha256_bytes, write_rows
from src.evaluation.replay_comparison import claim_linked_zero_based_pages
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.runtime.evidence_gated_llm_reader import locate_verbatim_span
from src.runtime.filing_models import Corpus, FilingInventoryEntry

CASE_COUNTS = {"financebench_dev60": 60, "sec_dev24": 24, "finrank_130": 130}
FINRANK_BUNDLE = Path("data/independent-final/finrank-2025")
FINRANK_DATASET = Path("data/independent-final/public-sources/FinRank.jsonl")
SEC_DEV24 = Path("docs/scorecards/m13_dev24_sec.json")
FORENSICS = Path("docs/scorecards/m35_finrank_forensics.json")
ARCHIVE = Path(".local/milestones/m30-hybrid/finrank_130_checkpoint.json")
REFERENCE = Path(".local/milestones/m39-offline-hardening/frozen_reference_bundle.json")
LOCATOR = re.compile(r"(?P<document>[A-Za-z0-9_.-]+)#p(?P<page>[0-9]+)")
MARKER = re.compile(r"\s*\[Source [0-9]+\]", re.I)
DISPOSITIONS_WITH_ANSWER = {"VERIFIED", "PARTIAL"}
RUBRIC_VERSION = "fisco-qualification-2026-12-v1"


def load_finrank_inputs() -> tuple[list[dict[str, Any]], dict[str, FilingInventoryEntry]]:
    inventory = [FilingInventoryEntry.model_validate(r) for r in json.loads(
        (FINRANK_BUNDLE / "filing-inventory.json").read_bytes(),
    )]
    filings = {f.ticker: f for f in inventory if f.ticker}
    items = sorted(finrank_cases(FINRANK_DATASET, filings, 2025), key=lambda r: r["id"])
    if len({r["id"] for r in items}) != len(items) or len(items) != CASE_COUNTS["finrank_130"]:
        raise ValueError("FinRank development slice has unexpected IDs")
    return items, filings


def _financebench_order() -> list[dict[str, Any]]:
    rows = [r for line in (DEV_PACK / "question-order.jsonl").read_bytes().splitlines()
            if (r := json.loads(line)).get("type") == "prediction"]
    pairs = sorted((r["case_id"], r["question"]) for r in rows)
    encoded = json.dumps(pairs, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(rows) != CASE_COUNTS["financebench_dev60"] or sha256_bytes(encoded) != DEV_QUESTIONS_DIGEST:
        raise ValueError("FinanceBench development roster differs")
    return rows


def prepare_questions(destination: Path) -> str:
    """Project the developer inputs into the schema consumed by the predictor."""
    rows = [
        QualificationQuestion(id=r["case_id"], suite="financebench_dev60", question=r["question"],
                              issuer=r["company"], document=r["doc_name"])
        for r in _financebench_order()
    ]
    rows.extend(
        QualificationQuestion(id=r["id"], suite="sec_dev24", question=r["question"], issuer=r["issuer"])
        for r in json.loads(SEC_DEV24.read_bytes())["cases"]
    )
    items, filings = load_finrank_inputs()
    rows.extend(
        QualificationQuestion(
            id=r["id"], suite="finrank_130",
            question=r["question"] + f"\n\nFiling context: {filings[r['ticker']].company}, Form 10-K for FY"
            f"{filings[r['ticker']].fiscal_year}.",
            issuer=r["ticker"], document=filings[r["ticker"]].document_id,
            pinned_document=filings[r["ticker"]].document_id,
        )
        for r in items
    )
    if Counter(r.suite for r in rows) != CASE_COUNTS:
        raise ValueError("development qualification roster is incomplete")
    return write_rows(destination, (r.model_dump(mode="json") for r in rows))


def _finrank_pages() -> tuple[FrozenPdfPages, dict[str, dict[int, str]]]:
    corpus = Corpus.model_validate_json((FINRANK_BUNDLE / "corpus.json").read_bytes())
    hashes = {f.document_id: f.document_sha256 for f in corpus.filings}
    pages = FrozenPdfPages(
        FINRANK_BUNDLE / "pages.jsonl", expected_sha256=corpus.pages_sha256,
        documents=frozenset(hashes), pdf_sha256=hashes,
    )
    normalized = {doc: {p: _normalize(pages.get(doc, p) or "") for p in pages.page_numbers(doc)} for doc in hashes}
    return pages, normalized


def decode_locator(locator: object, expected_document: str) -> tuple[str, int] | None:
    if type(locator) is int and locator >= 0:
        return expected_document, locator
    match = LOCATOR.fullmatch(locator) if isinstance(locator, str) else None
    return (match["document"], int(match["page"])) if match else None


def reconcile_archived_row(row: dict[str, Any], document: str, pages: FrozenPdfPages) -> dict[str, Any]:
    references: list[dict[str, Any]] = []
    source_pages: dict[int, str] = {}
    for value in row.get("cited_pages", ()):
        locator = decode_locator(value, document)
        entry = {"original": value, "document": None, "page_0based": None, "state": "invalid_locator"}
        if locator is not None:
            doc, index = locator
            entry.update(document=doc, page_0based=index)
            if doc != document:
                entry["state"] = "wrong_document"
            elif (text := pages.get(doc, index)) is None:
                entry["state"] = "page_unavailable"
            else:
                entry["state"] = "opened"
                source_pages[index] = text
        references.append(entry)
    answer = row.get("answer")
    status = row.get("status")
    clauses = [c.strip() for c in re.split(r"(?<=[.!?])\s+|\n+", MARKER.sub("", answer or "")) if c.strip()]
    bindings = []
    for clause in clauses:
        for page, text in source_pages.items():
            located = locate_verbatim_span(text, clause)
            if located:
                (start, end), quote = located
                if text[start:end] == quote:
                    bindings.append({"document": document, "page_0based": page, "span": [start, end], "quote": quote})
                    break
    if status not in DISPOSITIONS_WITH_ANSWER:
        binding = "withheld_in_archive"
    elif (not answer or row.get("answer_truncated") or answer.endswith(("...", "\u2026"))
          or len(bindings) != len(clauses) or any(r["state"] != "opened" for r in references)):
        binding = "insufficient_receipt"
    else:
        binding = "verbatim_receipt"
    return {
        "id": row["id"], "issuer": row["ticker"], "execution_class": "historical_scorer_replay",
        "status": status, "receipt_state": binding, "references": references, "verbatim_bindings": bindings,
    }


def audit_archived_finrank(out: Path) -> dict[str, Any]:
    pages, _ = _finrank_pages()
    archived = json.loads(ARCHIVE.read_bytes())["hybrid"]
    items, filings = load_finrank_inputs()
    receipts = [
        reconcile_archived_row(archived[r["id"]], filings[r["ticker"]].document_id, pages)
        for r in items
    ]
    references = Counter(ref["state"] for receipt in receipts for ref in receipt["references"])
    seen = sum(bool(r["references"]) for r in receipts)
    if seen != 108 or sum(references.values()) != 375:
        raise ValueError("M30 archive does not reconcile to 375 references in 108 cases")
    path = out / "m30-locators.jsonl"
    digest = write_rows(path, receipts)
    return {"source": str(ARCHIVE), "cohort": len(receipts), "records_with_locators": seen,
            "locators": dict(references), "receipt_states": dict(Counter(r["receipt_state"] for r in receipts)),
            "artifact_sha256": digest}


def load_labels() -> dict[tuple[str, str], dict[str, Any]]:
    _, financebench = load_dev_questions(DEV_PACK)
    labels = {("financebench_dev60", cid): row for cid, row in financebench.items()}
    labels.update({("sec_dev24", row["id"]): row for row in json.loads(SEC_DEV24.read_bytes())["cases"]})
    items, filings = load_finrank_inputs()
    _, normalized = _finrank_pages()
    disputed = (
        {r["id"] for r in json.loads(REFERENCE.read_bytes())["disputed_gold_cases"]} if REFERENCE.is_file()
        else {r["id"] for r in json.loads(FORENSICS.read_bytes())["cases"]
              if r["first_saving_oracle_step"] == "gold_defect_or_definition_ambiguity"}
    )
    for row in items:
        doc = filings[row["ticker"]].document_id
        labels["finrank_130", row["id"]] = {
            "reference": row["answer"], "reasoning_type": row["reasoning_type"], "issuer": row["ticker"],
            "gold_disputed": row["id"] in disputed,
            "gold_locators": _gold_pages(row["passages"], normalized[doc], doc),
        }
    return labels


def _requested_conclusion(row: dict[str, Any]) -> str:
    answer = row.get("answer", "")
    claims = (row.get("verification") or {}).get("claims", ())
    supported = [str(c["statement"]).strip() for c in claims if c["type"] == "calculation"
                 and c["status"] == "SUPPORTED" and c.get("calculation_id")
                 and c.get("source_ids") and c.get("statement")]
    if supported:
        return "\n".join(supported)
    return MARKER.sub("", next((line.strip() for line in answer.splitlines() if line.strip()), ""))


def _conclusion_rubric(row: dict[str, Any], label: dict[str, Any]) -> dict[str, Any]:
    reference = label["reference"]
    conclusion = _requested_conclusion(row)
    visible = MARKER.sub("", row.get("answer", ""))
    cited = {f"{doc}#p{page}" for doc, page in claim_linked_zero_based_pages(row)}
    locators = label["gold_locators"]
    grounded = bool(locators and set(locators) <= cited)
    result = {"numeric_conclusion_match": None, "all_gold_claim_linked": grounded, "correct": None}
    if label["gold_disputed"]:
        return {**result, "verdict": "DISPUTED_GOLD"}
    if row.get("measurement") == "UNMEASURED":
        return {**result, "verdict": "UNMEASURED"}
    if row["status"] not in DISPOSITIONS_WITH_ANSWER:
        return {**result, "correct": False, "verdict": "withheld"}
    claims = (row.get("verification") or {}).get("claims", ())
    if not any(c["status"] == "SUPPORTED" and c.get("source_ids") for c in claims):
        return {**result, "correct": False, "verdict": "unlinked_release"}
    if label["reasoning_type"] == "Quantitative":
        match = score_final_conclusion_numeric(conclusion, reference, question=row["question"])
        result["numeric_conclusion_match"] = match.get("conclusion_match")
        # A repeated number in a different period, or an unmatched value in the
        # same conclusion, is not evidence of requested-answer equivalence.
        if match["scored"] and not match["conclusion_match"]:
            return {**result, "correct": False, "verdict": str(match["failure_bucket"])}
        if len(extract_financial_quantities(conclusion)) < len(match.get("gold_quantities", ())):
            return {**result, "correct": False, "verdict": "incomplete_quantities"}
    # Numeric similarity alone does not adjudicate periods, definitions, or
    # scope. Count only complete reference agreement under this offline rubric.
    def clean(text: str) -> str:
        return " ".join(text.casefold().split()).rstrip(".")

    if grounded and clean(visible) == clean(reference):
        return {**result, "correct": True, "verdict": "reference_and_sources_match"}
    return {**result, "verdict": "UNMEASURED", "reason": "semantic_or_alternate_evidence_review"}


def score_candidate(out: Path, *, source_chunks: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    if grader_fingerprint() != M6_GRADER:
        raise ValueError("frozen M6 grader fingerprint changed")
    extractor = EvidenceRequirementExtractor()

    def decide(row: dict[str, Any], label: dict[str, Any]) -> dict[str, Any]:
        if row["suite"] == "finrank_130":
            verdict = _conclusion_rubric(row, label)
            return {"issuer": label["issuer"], "reasoning_type": label["reasoning_type"], **verdict}
        if row.get("measurement") == "UNMEASURED":
            return {"verdict": "UNMEASURED", "correct": None, "frozen_m6": None}
        if row["suite"] == "financebench_dev60":
            verdict = judge_dev_answer(
                label, row, requested_scale=extractor.extract(row["question"]).requested_scale,
                source_chunks=source_chunks,
            )
            return {"verdict": verdict, "frozen_m6": verdict,
                    "correct": True if verdict == "grounded_correct" else False if verdict in
                    {"content_mismatch", "unsupported_source", "withheld"} else None}
        if label["answerable"] is False:
            released = row["status"] in DISPOSITIONS_WITH_ANSWER
            return {"verdict": "negative_false_release" if released else "negative_withheld", "correct": not released}
        return {"verdict": "UNMEASURED", "reason": "needs_independent_financial_judgment", "correct": None}

    def judge(row: dict[str, Any], label: dict[str, Any]) -> dict[str, Any]:
        label_digest = sha256_bytes(json.dumps(label, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        return {"status": row["status"], "rubric": RUBRIC_VERSION, "label_sha256": label_digest, **decide(row, label)}

    return judge_predictions(
        out / "predictions.jsonl", question_inputs(out / "questions.jsonl"), label_loader=load_labels,
        judge=judge, destination=out / "judgments.jsonl",
    )


def paired_changes(
    baseline: list[dict[str, Any]], candidate: list[dict[str, Any]],
) -> dict[str, list[str]]:
    """Compare only judged pairs under the same rubric and label fingerprint."""
    prior = {(r["suite"], r["id"]): r for r in baseline}
    changes: dict[str, list[str]] = {
        "wrong_to_right": [], "right_to_wrong": [], "wrong_verified_to_withheld": [], "unmeasured": [],
    }
    for cur in candidate:
        old = prior.get((cur["suite"], cur["id"]))
        if (old is None or cur.get("correct") is None or old.get("correct") is None
                or (cur.get("rubric"), cur.get("label_sha256")) !=
                (old.get("rubric"), old.get("label_sha256")) or not cur.get("label_sha256")):
            changes["unmeasured"].append(cur["id"])
        elif old["correct"] and not cur["correct"]:
            changes["right_to_wrong"].append(cur["id"])
        elif cur["correct"] and not old["correct"]:
            if old["status"] == "VERIFIED" and cur["status"] not in DISPOSITIONS_WITH_ANSWER:
                changes["wrong_verified_to_withheld"].append(cur["id"])
            else:
                changes["wrong_to_right"].append(cur["id"])
    return changes


def summarize_judgments(predictions: list[dict[str, Any]], judgments: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
    for row, judgment in zip(predictions, judgments, strict=True):
        suite = row["suite"]
        groups[suite].append((row, judgment))
        if suite == "finrank_130":
            groups[f"{suite}/{judgment['reasoning_type']}"].append((row, judgment))
            groups[f"{suite}/{judgment['issuer']}"].append((row, judgment))
    return {
        group: {
            "denominator": len(rows),
            "correct": sum(j["correct"] is True for _, j in rows),
            "judged": sum(j["correct"] is not None for _, j in rows),
            "unmeasured": sum(j["correct"] is None for _, j in rows),
            "released": sum(r["status"] in DISPOSITIONS_WITH_ANSWER for r, _ in rows),
            "verified": sum(r["status"] == "VERIFIED" for r, _ in rows),
            "wrong_verified": sum(r["status"] == "VERIFIED" and j["correct"] is False for r, j in rows),
            "verdicts": dict(Counter(j["verdict"] for _, j in rows)),
        }
        for group, rows in groups.items()
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("prepare", "archive", "score"))
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.operation == "prepare":
        print(prepare_questions(args.out / "questions.jsonl"))
    elif args.operation == "archive":
        print(json.dumps(audit_archived_finrank(args.out), indent=2))
    else:
        print(Counter(r["verdict"] for r in score_candidate(args.out)))


if __name__ == "__main__":
    main()
