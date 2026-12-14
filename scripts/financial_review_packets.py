"""Build isolated filing-only reviewer inputs and reconcile blinded assessments."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from scripts.financebench_105 import VALIDATION, roster
from scripts.financebench_dev_pack import DEV_PACK
from src.evaluation.filing_adjudication import (
    AdjudicationJudgment,
    export_review_package,
    reconcile_adjudications,
    select_dispute_cases,
)
from src.evaluation.qualification_receipts import write_rows, write_once


def _lines(path):
    with path.open(encoding="utf8") as f:
        for line in f:
            yield json.loads(line)


def _documents(output):
    authorized = defaultdict(dict)
    for pack in (DEV_PACK, VALIDATION):
        hashes = json.loads((pack / "run_manifest.json").read_bytes())["pdf_sha256"]
        for c in _lines(pack / "embedded_chunks.jsonl"):
            doc = c["document_id"]
            authorized[c["company"]][doc] = {"document": doc, "pdf_sha256": hashes[doc]}
        pages = defaultdict(dict)
        for page in _lines(pack / "pages.jsonl"):
            pages[page["doc_name"]][page["page_number"] + 1] = page["text"]
        from src.retrieval.pdf_page_cache import FrozenPdfPages

        empty_covers = frozenset(
            d for d, text in pages.items() if not text.get(1, "").strip()
        )
        if empty_covers:
            frozen = FrozenPdfPages.from_run(
                pack / "pages.jsonl", pack, documents=empty_covers
            )
            for doc in empty_covers:
                recovered = frozen.cover_recovery(doc, 0)
                if recovered and recovered.pdf_sha256 == hashes[doc]:
                    pages[doc][1] = recovered.text
        for doc, text in pages.items():
            if Path(doc).name != doc or doc not in hashes:
                raise ValueError("Unexpected filing")
            write_once(
                output / "filings" / (doc + ".json"),
                json.dumps(text, ensure_ascii=False).encode(),
            )
    return {k: list(ds.values()) for k, ds in authorized.items()}


def _read_reviews(folder, items, role, expected):
    assigned = {i.review_id: i for i in items if i.review_id in expected}
    reviews = []
    for path in sorted((folder / role).glob("verdicts-*.jsonl")):
        for raw in _lines(path):
            j = AdjudicationJudgment.model_validate(raw)
            item = assigned[j.review_id]
            allowed = {
                d["document"]: d["pdf_sha256"] for d in item.authorized_documents
            }
            if (
                j.reviewer_kind != "ai_independent_" + role
                or not j.reviewer_id.startswith(role + "-")
            ):
                raise ValueError("Wrong reviewer role")
            for citation in j.filing_citations:
                if (
                    citation.document not in allowed
                    or allowed[citation.document] != citation.pdf_sha256
                ):
                    raise ValueError("Unauthorized citation")
                pages = json.loads(
                    (folder / "filings" / (citation.document + ".json")).read_bytes()
                )
                if str(citation.page_1based) not in pages:
                    raise ValueError("Citation outside filing")
            reviews.append(j)
    if len(reviews) != len(expected) or {j.review_id for j in reviews} != expected:
        raise ValueError(
            f"Expected {len(expected)} {role} reviews, received {len(reviews)}"
        )
    return reviews


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["primary", "secondary", "reconcile"])
    parser.add_argument("prediction_dir", type=Path)
    parser.add_argument("packet_dir", type=Path)
    args = parser.parse_args()
    work = args.packet_dir
    out = args.prediction_dir
    if not all(
        p.resolve().is_relative_to(Path(".local").resolve()) for p in (work, out)
    ):
        raise ValueError("Keep review materials local")
    docs = _documents(work)
    items, keys = export_review_package(
        out / "predictions.jsonl", roster(), authorized_docs_by_issuer=docs
    )
    if any(not item.authorized_documents for item in items):
        raise ValueError("Missing filing set")
    if args.stage == "primary":
        write_rows(work / "primary/items.jsonl", [i.model_dump() for i in items])
        return
    primary = _read_reviews(work, items, "primary", {i.review_id for i in items})
    disputes = set(select_dispute_cases(primary))
    if args.stage == "secondary":
        write_rows(
            work / "secondary/items.jsonl",
            [i.model_dump() for i in items if i.review_id in disputes],
        )
        print(len(disputes))
        return
    secondary = _read_reviews(work, items, "secondary", disputes)
    result = reconcile_adjudications(
        items, keys, primary, secondary_judgments=secondary
    )
    write_rows(out / "independent-review.jsonl", [j.model_dump() for j in primary])
    write_rows(out / "dispute-review.jsonl", [j.model_dump() for j in secondary])
    write_once(
        out / "reconciliation.json",
        json.dumps(result, ensure_ascii=False, indent=2).encode(),
    )
    print(json.dumps(result["combined"]))


if __name__ == "__main__":
    main()
