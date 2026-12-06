"""Publish paired dev-only qualification from the measured M12 receipts."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from scripts.financebench_dev_pack import DEV_PACK, load_dev_questions
from scripts.report_sec_dev_progress import compare
from scripts.run_milestone_replay import _summarize_sec_runs


def read(path: Path):
    return json.loads(path.read_bytes())


def _stage(case: dict) -> str:
    result = case["candidate"]
    if result["judgment"] == "grounded_correct":
        return "complete"
    if result["status"] == "UNSUPPORTED":
        return "capability routing"
    if result["status"] in {"PARTIAL", "ABSTAIN"}:
        reasons = case["diagnostic"].get("verification_reasons") or case["diagnostic"].get("coverage_issues") or []
        return str(reasons[0]) if reasons else "insufficient evidence"
    if result["judgment"] == "unsupported_source":
        return "claim evidence"
    return "frozen answer grading"


def build(directory: Path, output: Path) -> dict:
    replay = directory / "m12-final"
    baseline = directory / "m12-baseline/sec-serving-warm.json"
    sequential_warm = directory / "m12-warm-repeat/sec-serving-warm.json"
    paired = compare(sequential_warm, baseline_path=baseline)
    sec_modes = [read(replay / f"sec-serving-{mode}.json") for mode in ("cold", "warm", "ties")]
    if len({(run["source_sha256"], run["grader_sha256"], run["data_sha256"]) for run in sec_modes}) != 1:
        raise ValueError("SEC stability requires paired runs on one source revision")
    _, gold = load_dev_questions(DEV_PACK)
    sec_replay = _summarize_sec_runs([*sec_modes, read(sequential_warm)], gold)
    vn_replay = read(directory / "m12-vn-devfinal/scorecard.json")["vn"]
    pilot = read(directory / "m12-sec-pilot.json")["fisco"]["overall"]
    validation = read(directory / "m12-vn-validation.json")
    regression = read(directory / "m12-vn-parity.json")
    ocr = read(directory / "m12-vn-ocr.json")
    expanded = read(directory / "m11-expanded-final.json")
    pytest = ElementTree.parse(directory / "m12-pytest-final.xml").getroot().find("testsuite")
    if pytest is None:
        raise ValueError("Missing pytest suite receipt")
    test_failures = int(pytest.get("failures", "0")) + int(pytest.get("errors", "0"))
    test_skips = int(pytest.get("skipped", "0"))
    test_passes = int(pytest.get("tests", "0")) - test_failures - test_skips
    baseline_strict = paired["baseline"]["judgments"]["grounded_correct"]
    strict = paired["candidate"]["judgments"]["grounded_correct"]
    releases = [case for case in paired["cases"] if case["candidate"]["status"] == "VERIFIED"]
    newly_released = [case for case in releases if case["baseline"]["status"] != "VERIFIED"]
    unlocated = [case["id"] for case in releases if not case["candidate"]["sources"]
                 or not all(source["printed_value_or_span_found"] for source in case["candidate"]["sources"])]
    same_retrieval_queries = [case for case in paired["cases"] if case["ranked_pages"] and case["baseline_ranked_pages"]]
    retrieval = sec_replay["retrieval"]
    matched = {
        "queries": len(same_retrieval_queries),
        "baseline_page_recall_at_5": [
            sum(c["baseline_gold_pages_in_first_five"] for c in same_retrieval_queries),
            sum(c["baseline_gold_pages_total"] for c in same_retrieval_queries),
        ],
        "candidate_page_recall_at_5": [
            sum(c["gold_pages_in_first_five"] for c in same_retrieval_queries),
            sum(c["gold_pages_total"] for c in same_retrieval_queries),
        ],
    }
    vn_pass = regression["locked_case_count"] - len(regression["failed_cases"]) - regression["missing_input_cases"]
    vn_summary = {lang: {
        "original": validation[f"arm_chat_{lang}_no_rerank"]["passed_total"],
        "expanded_complete": expanded["results"][lang]["complete"],
        "expanded_issuers": expanded["results"][lang]["issuer_count"],
    } for lang in ("vi", "en")}
    cases = [{**case, "first_failure": _stage(case)} for case in paired["cases"]]
    summary = {
        "baseline_strict": baseline_strict, "strict": strict, "verified": len(releases),
        "gains": paired["strict_gains"], "losses": paired["strict_losses"],
        "first_failure_counts": dict(Counter(case["first_failure"] for case in cases)),
        "grader_judgments": paired["candidate"]["judgments"],
        "new_verified_count": len(newly_released), "unlocated_evidence_cases": unlocated,
        "windows_warm_ms": {
            "baseline_p50": paired["baseline"]["p50_ms"], "baseline_p95": paired["baseline"]["p95_ms"],
            "candidate_p50": paired["candidate"]["p50_ms"], "candidate_p95": paired["candidate"]["p95_ms"],
        },
        "unstable_cases": sec_replay["unstable_ids"], "retrieval": retrieval, "matched_retrieval": matched,
        "vn": vn_summary, "vn_original_transport": validation["transport_parity"]["passed"],
        "vn_expanded_transport": expanded["parity"],
        "vn_dev24": vn_replay["judgments"], "vn_dev24_unpinned": vn_replay["unpinned_positive_check"]["supported"],
        "vn_dev24_unstable": vn_replay["unstable_ids"],
        "sec_pilot": [pilot["fully_supported_correct_count"], pilot["count"]],
        "vn_regression": [vn_pass, regression["locked_case_count"]],
        "ocr": {"positive": ocr["positive_passed"], "traps": ocr["trap_passed"]},
        "pytest": {"passed": test_passes, "skipped": test_skips, "failed": test_failures,
                   "full_corpus_only_test_deselected": 1},
        "dev_sha256": paired["question_sha256"], "grader_sha256": paired["grader_sha256"],
        "candidate_source_sha256": paired["candidate_source_sha256"],
    }
    payload = {"schema": "fisco-m12-qualification-v1", "summary": summary, "issuers": paired["issuers"], "cases": cases}
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipts", type=Path, default=Path(".local/milestones"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.receipts, args.out), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
