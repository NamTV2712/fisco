"""Compare independent development replays using release contents and physical source locations."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path


def signature(case):
    fields = ("document", "chunk_id", "page", "period", "table_row", "table_column", "value", "row_label",
              "content_sha256", "column_header", "cell_text", "bbox", "quoted_span", "ocr_bboxes", "ocr_box_ids",
              "pdf_sha256", "page_text_span", "pdf_bbox", "pdf_extraction", "table_cell_id", "table_column_header")
    cited_ids = {sid for claim in case.get("claims", []) for sid in claim.get("source_ids", [])}
    published = [s for s in case.get("sources", []) if s.get("citation") or s.get("id") in cited_ids
                 or s.get("table_column") is not None or "claims" not in case]
    locators = sorted(json.dumps({k:s[k] for k in fields if k in s}, sort_keys=True, ensure_ascii=False)
                      for s in published)
    values = [(c.get("metric_id"), c.get("value"), c.get("unit"), c.get("fiscal_period")) for c in case.get("cells", [])]
    calculations = [(c["operation"], c["result"], c.get("unit")) for c in case.get("calculations", [])]
    return (case["status"], case["judgment"], case["answer"], locators, values, calculations)


def compare(directory):
    report = {}
    for market in ("sec", "vn"):
        runs = [json.loads((directory / f"{market}-{mode}.json").read_bytes()) for mode in ("cold","warm","ties")]
        if len({r["source_sha256"] for r in runs}) != 1 or len({r["data_sha256"] for r in runs}) != 1:
            raise ValueError(f"{market} runtime or dataset changed between replays")
        if market == "vn":
            from scripts.run_filing_evidence_replay import DEV24, DEV24_HASH, grade_vn, summarize
            if any(r["data_sha256"] != DEV24_HASH for r in runs) or hashlib.sha256(DEV24.read_bytes()).hexdigest() != DEV24_HASH:
                raise ValueError("Vietnam reference labels changed")
            labels = {c["id"]: c for c in json.loads(DEV24.read_bytes())["cases"]}
            for run in runs:
                for arm in run["arms"].values():
                    if {c["id"] for c in arm["cases"]} != labels.keys() or len(arm["cases"]) != len(labels):
                        raise ValueError("Incomplete Vietnam replay")
                    for case in arm["cases"]:
                        case["judgment"] = grade_vn(labels[case["id"]], case)
                    arm["summary"] = summarize(arm["cases"])
        arms = {}
        for arm, cold in runs[0]["arms"].items():
            base = {r["id"]:r for r in runs[0]["arms"]["B"]["cases"]}
            trajectories = [{r["id"]:r for r in run["arms"][arm]["cases"]} for run in runs]
            if any(t.keys()!=base.keys() for t in trajectories):
                raise ValueError("Unpaired case IDs")
            unstable = [cid for cid in base if any(signature(t[cid]) != signature(trajectories[0][cid]) for t in trajectories[1:])]
            wins, losses = [], []
            for case in cold["cases"]:
                was = base[case["id"]]["judgment"]=="grounded_correct"
                now = case["judgment"]=="grounded_correct"
                if was != now:
                    (wins if now else losses).append([case["id"], case["issuer"]])
            risk = cold["summary"]
            retrieval = {}
            if market=="sec":
                retrieved = [c for c in cold["cases"] if c["ranked_pages"]]
                retrieval = dict(document_hit=[sum(c["gold_document_hit"] for c in retrieved), len(retrieved)],
                    page_recall_at_5=[sum(c["gold_pages_in_first_five"] for c in retrieved),sum(c["gold_pages_total"] for c in retrieved)],
                    fiscal_cell_claims=sum(bool(c.get("linked_fiscal_cells")) for c in cold["cases"]))
            else:
                table = [c for c in cold["cases"] if c["kind"]=="table"]
                retrieval = dict(exact_table_with_row_year_unit=[sum(c["judgment"]=="grounded_correct" for c in table),len(table)])
            arms[arm] = dict(counts=risk, wins_vs_scoped_baseline=wins, losses_vs_scoped_baseline=losses,
                unstable_ids=unstable, retrieval=retrieval,
                replay_timings=[dict(mode=r["mode"], index_ms=r["arms"][arm]["index_setup_ms"],
                    p50_ms=r["arms"][arm]["summary"]["p50_ms"],p95_ms=r["arms"][arm]["summary"]["p95_ms"]) for r in runs],
                meets_promotion_gate=(len(wins)-len(losses)>=2 and len({p[1] for p in wins})>=2 and not unstable
                    and risk["wrong_verified"]==0 and risk["reviewed_verified"]==risk["verified"]))
        unresolved = {c["id"] for c in runs[0]["arms"]["D"]["cases"] if c["judgment"] not in {"grounded_correct", "correct_refusal"}}
        oracles = [c for c in runs[0].get("oracles", []) if c["id"] in unresolved]
        failure_stages = Counter("document" if c["document"]=="grounded_correct" else (
            "row_or_span" if c["exact_span"]=="grounded_correct" else (
            "oracle_input_missing" if not c.get("exact_chunks",c.get("available",0)) else "reader_or_routing")) for c in oracles)
        report[market] = dict(source_sha256=runs[0]["source_sha256"], suite_sha256=runs[0]["data_sha256"],
                              arms=arms, failure_stages=dict(failure_stages))
        if market == "vn":
            report[market]["grading_script_sha256"] = hashlib.sha256(
                Path(__file__).with_name("run_filing_evidence_replay.py").read_bytes()).hexdigest()
    (directory/"summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf8")
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    summary=compare(parser.parse_args().directory)
    for market, result in summary.items():
        print(market, {k:(a["counts"]["judgments"],a["unstable_ids"]) for k,a in result["arms"].items()})
