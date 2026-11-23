"""Prepare label-free SEC release cohorts from frozen official PDF inputs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from datetime import date
from pathlib import Path

import requests  # type: ignore[import-untyped]

from configs.settings import settings
from src.evaluation.benchmark_io import write_json_atomic
from src.retrieval.canonical_json import sha256_file
from scripts.prepare_independent_corpus import FilingInput, prepare


ROOT = Path(__file__).resolve().parents[1]
CUTOFF = date(2026, 11, 22)
SOURCE_MANIFEST = ROOT / "configs/release_acceptance_2026_sources.json"
EXPOSURE_SNAPSHOT = ROOT / "configs/release_acceptance_2026_exposure.json"
EXPOSURE_SHA256 = "sha256:9a9fb4a7b2fc56d5ed9f02a6b7e349386fed3a70813975128866052e60d5e547"
SHARED_PDF_DIR = ROOT / "data/acceptance-2026-v2/filings"
COHORT_DOCUMENT = {"development": "AZO_FY2026_10K", "final": "PFGC_FY2026_10K"}
QA_FILENAMES = frozenset({
    "questions.jsonl", "labels.jsonl", "judgments.jsonl", "gold.jsonl",
    "scoring", "review", "private",
})


def _read_exposed_ciks() -> set[int]:
    snapshot = json.loads(EXPOSURE_SNAPSHOT.read_text(encoding="utf-8"))
    ciks = {int(cik) for cik in snapshot.get("issuer_ciks", [])}
    if (
        snapshot.get("schema") != "filingscope-exposure-cik-snapshot-v1"
        or snapshot.get("status") != "draft, not reviewer-verified"
        or snapshot.get("source_sha256") != EXPOSURE_SHA256
        or snapshot.get("issuer_count") != 70
        or snapshot.get("document_count") != 91
        or len(ciks) != 70
    ):
        raise ValueError("The reviewer-pinned exposure draft is missing, changed, or incomplete")
    return ciks


def _sources() -> dict[str, dict]:
    manifest = json.loads(SOURCE_MANIFEST.read_text(encoding="utf-8"))
    if manifest.get("schema") != "filingscope-release-acceptance-source-candidates-v1":
        raise ValueError("Unexpected release-candidate manifest schema")
    if manifest.get("cutoff") != CUTOFF.isoformat():
        raise ValueError("Release source cutoff differs from the frozen cutoff")
    if manifest.get("exposure_check", {}).get("source_sha256") != EXPOSURE_SHA256:
        raise ValueError("Release source manifest uses a different exposure draft")
    by_id = {row["document_id"]: row for row in manifest.get("candidates", [])}
    if set(by_id) != set(COHORT_DOCUMENT.values()):
        raise ValueError("Release source candidates differ from the declared development/final pair")
    if manifest.get("roles") != {
        "development": COHORT_DOCUMENT["development"], "final_candidate": COHORT_DOCUMENT["final"],
    }:
        raise ValueError("Development and final-candidate roles must be explicit")
    exposed = _read_exposed_ciks()
    if any(int(row["cik"]) in exposed for row in by_id.values()):
        raise ValueError("A release candidate overlaps the checked exposure draft")
    if len({int(row["cik"]) for row in by_id.values()}) != len(by_id):
        raise ValueError("Development and final candidates must use distinct issuers")
    for row in by_id.values():
        if date.fromisoformat(row["filed"]) > CUTOFF or date.fromisoformat(row["pdf_filed"]) > CUTOFF:
            raise ValueError(f"Filing exceeds the frozen cutoff: {row['document_id']}")
        if row["form"] != "10-K" or int(row["fiscal_year"]) != 2026:
            raise ValueError(f"Candidate is not an FY2026 10-K: {row['document_id']}")
        for url_key in ("source_url", "pdf_url"):
            if not row[url_key].startswith("https://www.sec.gov/Archives/"):
                raise ValueError(f"Candidate source is not an official SEC archive URL: {row['document_id']}")
    return by_id


def _shared_sources() -> list[dict]:
    manifest = json.loads(SOURCE_MANIFEST.read_text(encoding="utf-8"))
    rows = [row for row in manifest["distractors"] if row["document_id"] in {"PG_FY2026_10K", "CSCO_FY2026_10K"}]
    if {row["document_id"] for row in rows} != {"PG_FY2026_10K", "CSCO_FY2026_10K"}:
        raise ValueError("The frozen PG/Cisco distractor sources are incomplete")
    for row in rows:
        if not row.get("pdf_url") or not row.get("pdf_accession"):
            raise ValueError(f"Missing linked-PDF provenance for {row['document_id']}")
    return rows


def _verify_and_copy_pdf(source: Path, target: Path, expected_sha256: str) -> None:
    if not source.is_file() or sha256_file(source) != expected_sha256:
        raise ValueError(f"Input PDF is missing or differs from its pinned hash: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    if sha256_file(target) != expected_sha256:
        raise ValueError(f"Copied PDF hash mismatch: {target}")


def _source_inventory(cohort: str, candidates: dict[str, dict]) -> list[FilingInput]:
    candidate = candidates[COHORT_DOCUMENT[cohort]]
    shared = _shared_sources()
    rows = [candidate, *shared]
    if len({int(row["cik"]) for row in rows}) != len(rows):
        raise ValueError("Target and PG/Cisco distractor issuers must be distinct")
    inventory = []
    for row in rows:
        inventory.append(FilingInput.model_validate({
            key: row[key]
            for key in (
                "document_id", "company", "ticker", "cik", "fiscal_year", "form", "filed", "accession",
                "source_url", "document_sha256", "pdf_accession", "pdf_url",
            )
        }))
    return inventory


def _prepare_company_facts(
    bundle: Path, inventory: list[FilingInput], all_issuers: dict[str, int], cache: Path, *, acquire: bool,
) -> dict:
    issuers = {row.ticker: int(row.cik) for row in inventory if row.ticker}
    if not settings.sec_user_agent or "@" not in settings.sec_user_agent:
        raise ValueError("SEC_USER_AGENT must include the project name and a real contact email")
    from src.evaluation.company_facts_replay import acquire_company_facts

    if not acquire and not (cache / "manifest.json").is_file():
        raise ValueError("Pass --acquire to download the dated SEC Company Facts snapshots")
    master = acquire_company_facts(
        cache, all_issuers, latest_filed=CUTOFF.isoformat(), user_agent=settings.sec_user_agent,
    )
    target = bundle / "sec"
    target.mkdir(parents=True, exist_ok=False)
    subset = {ticker: master["issuers"][ticker] for ticker in sorted(issuers)}
    for record in subset.values():
        source = cache / record["file"]
        if sha256_file(source).removeprefix("sha256:") != record["sha256"]:
            raise ValueError(f"Company Facts snapshot hash mismatch: {record['file']}")
        shutil.copyfile(source, target / record["file"])
    result = {"latest_filed": CUTOFF.isoformat(), "issuers": subset}
    write_json_atomic(target / "manifest.json", result)
    return result


def _ensure_label_free(bundle: Path) -> None:
    present = [name for name in QA_FILENAMES if (bundle / name).exists()]
    if present:
        raise ValueError(f"Runtime workspace must not contain QA labels or questions: {', '.join(sorted(present))}")


def prepare_release_cohort(
    cohort: str, bundle: Path, *, sec_cache: Path, acquire: bool, index: bool, threads: int = 6,
) -> dict:
    if cohort not in COHORT_DOCUMENT:
        raise ValueError("cohort must be development or final")
    if bundle.exists() and any(bundle.iterdir()):
        raise ValueError("Use a fresh bundle directory; existing receipts are immutable")
    bundle.mkdir(parents=True, exist_ok=True)
    candidates = _sources()
    candidate = candidates[COHORT_DOCUMENT[cohort]]
    inventory = _source_inventory(cohort, candidates)
    all_source_rows = [*candidates.values(), *_shared_sources()]
    all_issuers = {row["ticker"]: int(row["cik"]) for row in all_source_rows if row.get("ticker")}
    for row in inventory:
        if row.document_id == candidate["document_id"]:
            version = "v5" if cohort == "final" else "v4"
            source = ROOT / f"data/acceptance-2026-{version}/filings" / candidate["pdf_filename"]
        else:
            source = SHARED_PDF_DIR / f"{row.document_id}.pdf"
        target = bundle / "filings" / f"{row.document_id}.pdf"
        if acquire and not source.exists():
            if not row.pdf_url or "@" not in settings.sec_user_agent:
                raise ValueError("Downloading a filing requires a linked PDF and SEC_USER_AGENT contact")
            response = requests.get(row.pdf_url, headers={"User-Agent": settings.sec_user_agent}, timeout=(15, 120))
            response.raise_for_status()
            if "sha256:" + hashlib.sha256(response.content).hexdigest() != row.document_sha256:
                raise ValueError(f"Downloaded PDF hash mismatch for {row.document_id}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(response.content)
        else:
            _verify_and_copy_pdf(source, target, row.document_sha256)
    write_json_atomic(bundle / "filing-inventory.json", [row.model_dump(mode="json") for row in inventory])
    _prepare_company_facts(bundle, inventory, all_issuers, sec_cache, acquire=acquire)
    source_manifest_hash = sha256_file(SOURCE_MANIFEST)
    exposure_hash = EXPOSURE_SHA256
    if index:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        import torch

        from configs.financebench import P1_EMBEDDING_REVISION
        from configs.offline_guard import offline_socket_guard
        from src.retrieval.embedder import Embedder

        with offline_socket_guard():
            torch.set_num_threads(threads)
            corpus = prepare(
                bundle, inventory, CUTOFF,
                Embedder(device="cpu", revision=P1_EMBEDDING_REVISION),
            )
    else:
        corpus = None
    runtime_receipt = {
        "schema": "filingscope-release-runtime-inputs-v1",
        "cohort": cohort,
        "target_document_id": candidate["document_id"],
        "cutoff": CUTOFF.isoformat(),
        "source_manifest_sha256": source_manifest_hash,
        "exposure_draft_sha256": exposure_hash,
        "exposure_review_status": "draft; independent reviewer verification remains required",
        "qa_questions_included": False,
        "qa_labels_included": False,
        "company_facts_manifest_sha256": sha256_file(bundle / "sec/manifest.json"),
        "filings": [
            {
                "document_id": row.document_id,
                "cik": row.cik,
                "accession": row.accession,
                "source_url": row.source_url,
                "pdf_accession": row.pdf_accession,
                "pdf_url": row.pdf_url,
                "document_sha256": row.document_sha256,
                "filing_date": row.filed.isoformat(),
            }
            for row in inventory
        ],
    }
    if corpus is not None:
        runtime_receipt["corpus_sha256"] = sha256_file(bundle / "corpus.json")
        runtime_receipt["index_manifest_sha256"] = sha256_file(bundle / "index/index_manifest.json")
    write_json_atomic(bundle / "runtime-inputs.json", runtime_receipt)
    _ensure_label_free(bundle)
    return runtime_receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", choices=tuple(COHORT_DOCUMENT), required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--sec-cache", type=Path, default=Path(".local/release-20261220/sec-facts-v5"))
    parser.add_argument("--acquire", action="store_true", help="Download missing pinned PDFs and dated Company Facts")
    parser.add_argument("--index", action="store_true", help="Build the pinned local retrieval index offline")
    parser.add_argument("--threads", type=int, default=6, choices=range(1, 17))
    args = parser.parse_args()
    receipt = prepare_release_cohort(
        args.cohort, args.bundle.resolve(), sec_cache=args.sec_cache.resolve(),
        acquire=args.acquire, index=args.index, threads=args.threads,
    )
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
