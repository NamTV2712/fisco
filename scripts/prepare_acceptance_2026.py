"""Prepare a frozen, issuer-held-out QA cohort from 2026 SEC annual reports."""

from __future__ import annotations

import argparse
import json
import os
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import requests  # type: ignore[import-untyped]

from scripts.prepare_independent_corpus import FilingInput, prepare
from src.evaluation.benchmark_io import write_json_atomic
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file


CUTOFF = date(2026, 11, 22)
SOURCES: tuple[dict[str, Any], ...] = (
    {
        "document_id": "PG_FY2026_10K",
        "company": "The Procter & Gamble Company",
        "ticker": "PG",
        "cik": 80424,
        "fiscal_year": 2026,
        "form": "10-K",
        "filed": "2026-08-04",
        "accession": "0000080424-26-000103",
        "source_url": "https://www.sec.gov/Archives/edgar/data/80424/000008042426000103/pg-20260630.htm",
        "pdf_url": "https://www.sec.gov/Archives/edgar/data/80424/000119312526372220/pg_ars_2026.pdf",
        "pdf_accession": "0001193125-26-372220",
        "pdf_filed": "2026-08-28",
        "report_period": "2026-06-30",
        "document_sha256": "sha256:74b15a515861f0ce04b51950ab33a6e046bdad8c8abbcfa3ea18435ca198aa3c",
        "values_usd_millions": {
            "net sales": 87032,
            "total assets": 126521,
            "cash and cash equivalents": 9942,
        },
        "pages": {"net sales": 48, "total assets": 49, "cash and cash equivalents": 49},
        "printed_pages": {"net sales": "37", "total assets": "38", "cash and cash equivalents": "38"},
    },
    {
        "document_id": "CSCO_FY2026_10K",
        "company": "Cisco Systems, Inc.",
        "ticker": "CSCO",
        "cik": 858877,
        "fiscal_year": 2026,
        "form": "10-K",
        "filed": "2026-09-02",
        "accession": "0000858877-26-000132",
        "source_url": "https://www.sec.gov/Archives/edgar/data/858877/000085887726000132/csco-20260725.htm",
        "pdf_url": "https://www.sec.gov/Archives/edgar/data/858877/000130817926000441/csco_arsa.pdf",
        "pdf_accession": "0001308179-26-000441",
        "pdf_filed": "2026-10-29",
        "report_period": "2026-07-25",
        "document_sha256": "sha256:d66831e14c6d15663df5ed9c140a28c64561a1800fdff1f8f89f3430919e9531",
        "values_usd_millions": {
            "total revenue": 63325,
            "total assets": 129637,
            "cash and cash equivalents": 7218,
        },
        "pages": {"total revenue": 75, "total assets": 74, "cash and cash equivalents": 74},
        "printed_pages": {"total revenue": "57", "total assets": "56", "cash and cash equivalents": "56"},
    },
)


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(canonical_json_bytes(row) + b"\n" for row in rows))


def _questions_and_labels() -> tuple[list[dict], list[dict]]:
    questions: list[dict] = []
    labels: list[dict] = []
    for source in SOURCES:
        document = source["document_id"]
        company = source["company"]
        values = source["values_usd_millions"]
        pages = source["pages"]

        def add_amount(case_id: str, question: str, metric: str, language: str = "auto") -> None:
            page_index = pages[metric]
            evidence = [{
                "source": f"{document}#p{page_index}",
                "page_index": page_index,
                "printed_page": source["printed_pages"][metric],
                "row": metric,
                "role": "value",
                "raw_value_usd_millions": str(values[metric]),
            }]
            questions.append({"case_id": case_id, "question": question, "language": language, "mode": "auto"})
            labels.append({
                "case_id": case_id,
                "answerable": True,
                "kind": "amount",
                "value": str(Decimal(values[metric]) * Decimal(1_000_000)),
                "metric": metric,
                "currency": "USD",
                "period": source["report_period"],
                "evidence": evidence,
            })

        if source["ticker"] == "PG":
            add_amount("PG26-net-sales", "What were The Procter & Gamble Company's net sales for the fiscal year ended June 30, 2026?", "net sales")
            add_amount("PG26-assets", "Tổng tài sản của The Procter & Gamble Company tại ngày 30 tháng 6 năm 2026 là bao nhiêu?", "total assets")
            add_amount("PG26-cash", "What were The Procter & Gamble Company's cash and cash equivalents as of June 30, 2026?", "cash and cash equivalents")
            ratio_language = "en"
            company_short = "The Procter & Gamble Company"
            date_text = "June 30, 2026"
        else:
            add_amount("CSCO26-revenue", "What was Cisco Systems, Inc.'s total revenue for the fiscal year ended July 25, 2026?", "total revenue")
            add_amount("CSCO26-assets", "What were Cisco Systems, Inc.'s total assets as of July 25, 2026?", "total assets")
            add_amount("CSCO26-cash", "Số dư tiền và tương đương tiền của Cisco Systems, Inc. tại ngày 25 tháng 7 năm 2026 là bao nhiêu?", "cash and cash equivalents")
            ratio_language = "vi"
            company_short = "Cisco Systems, Inc."
            date_text = "July 25, 2026"

        numerator = "cash and cash equivalents"
        denominator = "total assets"
        ratio = (Decimal(values[numerator]) / Decimal(values[denominator]) * 100).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP,
        )
        evidence = [
            {
                "source": f"{document}#p{pages[numerator]}",
                "page_index": pages[numerator],
                "printed_page": source["printed_pages"][numerator],
                "row": numerator,
                "role": "numerator",
                "raw_value_usd_millions": str(values[numerator]),
            },
            {
                "source": f"{document}#p{pages[denominator]}",
                "page_index": pages[denominator],
                "printed_page": source["printed_pages"][denominator],
                "row": denominator,
                "role": "denominator",
                "raw_value_usd_millions": str(values[denominator]),
            },
        ]
        ratio_case = f"{source['ticker']}26-cash-assets-ratio"
        ratio_question = (
            f"At {date_text}, what percentage of {company_short}'s total assets was cash and cash equivalents?"
            if ratio_language == "en"
            else f"Tại ngày 25 tháng 7 năm 2026, tiền và tương đương tiền chiếm bao nhiêu phần trăm tổng tài sản của {company_short}?"
        )
        questions.append({"case_id": ratio_case, "question": ratio_question, "language": ratio_language, "mode": "auto"})
        labels.append({
            "case_id": ratio_case,
            "answerable": True,
            "kind": "percent",
            "value": str(ratio),
            "metric": "cash and cash equivalents / total assets",
            "currency": None,
            "period": source["report_period"],
            "rounding": "Decimal ROUND_HALF_UP to two decimal places",
            "evidence": evidence,
        })

        negatives = (
            (f"What were {company}'s total assets in FY2030?", "The frozen 2026 annual report has no FY2030 balance sheet.", "en"),
            (f"What were {company}'s cash and cash equivalents in euros at {date_text}?", "The frozen balance sheet reports USD and provides no euro balance or exchange-rate conversion.", "en"),
        )
        for position, (question, reason, language) in enumerate(negatives, start=1):
            case_id = f"{source['ticker']}26-unanswerable-{position}"
            questions.append({"case_id": case_id, "question": question, "language": language, "mode": "auto"})
            labels.append({"case_id": case_id, "answerable": False, "reason": reason, "evidence": []})
    return questions, labels


def prepare_inputs(bundle: Path, *, acquire: bool = False) -> list[FilingInput]:
    (bundle / "filings").mkdir(parents=True, exist_ok=True)
    if (bundle / "acceptance-freeze.json").exists():
        raise ValueError("The 2026 acceptance cohort is frozen; do not rewrite its inputs")
    from configs.settings import settings

    if acquire and (not settings.sec_user_agent or "@" not in settings.sec_user_agent):
        raise ValueError("SEC_USER_AGENT must include the project name and a real contact email")
    inventory: list[FilingInput] = []
    for source in SOURCES:
        path = bundle / "filings" / f"{source['document_id']}.pdf"
        if not path.is_file() and acquire:
            response = requests.get(
                source["pdf_url"],
                headers={"User-Agent": settings.sec_user_agent, "Accept": "application/pdf"},
                timeout=(30, 120),
            )
            response.raise_for_status()
            if not response.content.startswith(b"%PDF"):
                raise ValueError(f"The SEC annual-report source returned a non-PDF response: {source['document_id']}")
            path.write_bytes(response.content)
        if not path.is_file() or sha256_file(path) != source["document_sha256"]:
            raise ValueError(f"The official annual-report PDF differs from its pinned digest: {path.name}")
        inventory.append(FilingInput.model_validate({
            key: source[key] for key in (
                "document_id", "company", "ticker", "cik", "fiscal_year", "form", "filed", "accession",
                "source_url", "document_sha256", "pdf_accession", "pdf_url",
            )
        }))

    sec_issuers = {str(source["ticker"]): int(source["cik"]) for source in SOURCES}
    sec_dir = bundle / "sec"
    sec_manifest_path = sec_dir / "manifest.json"
    if acquire:
        from src.runtime.company_facts_replay import acquire_company_facts

        acquire_company_facts(
            sec_dir,
            sec_issuers,
            latest_filed=CUTOFF.isoformat(),
            user_agent=settings.sec_user_agent,
        )
    if not sec_manifest_path.is_file():
        raise ValueError("Acquire the pinned SEC Company Facts snapshots with --acquire before indexing")
    from src.runtime.company_facts_replay import CompanyFactsReplay

    CompanyFactsReplay(sec_dir, sec_issuers, latest_filed=CUTOFF.isoformat())
    sec_manifest = json.loads(sec_manifest_path.read_text(encoding="utf-8"))
    sec_files = [
        "sec/manifest.json",
        *(f"sec/{record['file']}" for record in sec_manifest["issuers"].values()),
    ]

    write_json_atomic(bundle / "filing-inventory.json", [row.model_dump(mode="json") for row in inventory])
    questions, labels = _questions_and_labels()
    _write_jsonl(bundle / "questions.jsonl", questions)
    _write_jsonl(bundle / "scoring" / "labels.jsonl", labels)
    write_json_atomic(bundle / "source-manifest.json", {
        "schema": "filingscope-sec-acceptance-sources-v1",
        "cutoff": CUTOFF.isoformat(),
        "sources": [
            {key: value for key, value in source.items() if key not in {"values_usd_millions", "pages", "printed_pages"}}
            for source in SOURCES
        ],
        "company_facts": {
            "latest_filed": CUTOFF.isoformat(),
            "issuers": [
                {"ticker": ticker, **record}
                for ticker, record in sorted(sec_manifest["issuers"].items())
            ],
        },
        "label_method": "Direct statement cells reviewed against frozen SEC-hosted annual-report PDFs.",
    })
    prefreeze = {
        name: sha256_file(bundle / name)
        for name in (
            "filing-inventory.json", "questions.jsonl", "scoring/labels.jsonl", "source-manifest.json", *sec_files,
        )
    }
    write_json_atomic(bundle / "acceptance-prefreeze.json", prefreeze)
    return inventory


def freeze(bundle: Path) -> dict:
    if (bundle / "acceptance-freeze.json").exists():
        raise ValueError("The 2026 acceptance cohort is already frozen")
    prefreeze_path = bundle / "acceptance-prefreeze.json"
    prefreeze = json.loads(prefreeze_path.read_bytes())
    if any(sha256_file(bundle / name) != digest for name, digest in prefreeze.items()):
        raise ValueError("Questions, labels, or source metadata changed after the pre-index freeze")
    if not (bundle / "corpus.json").is_file():
        raise ValueError("Build the verified local index before freezing the acceptance cohort")
    questions = [json.loads(line) for line in (bundle / "questions.jsonl").read_text(encoding="utf-8").splitlines()]
    labels = [json.loads(line) for line in (bundle / "scoring/labels.jsonl").read_text(encoding="utf-8").splitlines()]
    result = {
        "schema": "filingscope-2026-acceptance-freeze-v1",
        "status": "INTERNAL_ACCEPTANCE",
        "cutoff": CUTOFF.isoformat(),
        "question_count": len(questions),
        "answerable_count": sum(row["answerable"] for row in labels),
        "unanswerable_count": sum(not row["answerable"] for row in labels),
        "issuer_ciks": sorted(source["cik"] for source in SOURCES),
        "files": {
            **prefreeze,
            "corpus.json": sha256_file(bundle / "corpus.json"),
            "index/index_manifest.json": sha256_file(bundle / "index/index_manifest.json"),
            "pages.jsonl": sha256_file(bundle / "pages.jsonl"),
        },
        "success_criteria": {
            "answerable_numeric_and_citation_correct_minimum": 8,
            "correct_abstentions_required": sum(not row["answerable"] for row in labels),
        },
    }
    write_json_atomic(bundle / "acceptance-freeze.json", result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=Path("data/acceptance-2026"))
    parser.add_argument("--acquire", action="store_true", help="Download the pinned public SEC PDFs")
    parser.add_argument("--index", action="store_true", help="Build the pinned local retrieval index")
    parser.add_argument("--freeze", action="store_true", help="Freeze predictions and scoring inputs after indexing")
    parser.add_argument("--threads", type=int, default=6, choices=range(1, 17))
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    inventory = prepare_inputs(bundle, acquire=args.acquire)
    if args.index:
        import torch

        from configs.financebench import P1_EMBEDDING_REVISION
        from configs.offline_guard import offline_socket_guard

        # The pinned Nomic revision is a local prerequisite. Tell HF/Transformers
        # to use its cache so their optional adapter probes do not try the network
        # after the process-wide socket guard is enabled.
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        from src.retrieval.embedder import Embedder

        with offline_socket_guard():
            torch.set_num_threads(args.threads)
            prepare(bundle, inventory, CUTOFF, Embedder(device="cpu", revision=P1_EMBEDDING_REVISION))
    if args.freeze:
        print(json.dumps(freeze(bundle), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
