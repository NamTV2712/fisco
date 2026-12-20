"""Resume OCR and PostgreSQL indexing for previously downloaded public VN reports."""

import argparse
import hashlib
import logging
from pathlib import Path

from src.ingestion.vn_ocr_paddle import PaddleVnOcrEngine
from src.ingestion.vn_pdf_store import VnPilotCache
from src.ingestion.vn_table_extractor import (
    compute_extraction_cache_key,
    extract_and_verify_pdf_tables,
    needs_ocr_refresh,
)
from src.runtime.vietnam_provider import reporting_scope_key
from src.storage.metadata_store import (
    PostgresMetadataStore,
    resolve_metadata_postgres_dsn,
    sync_vn_cache,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repair",
        action="store_true",
        help="Re-read unresolved tables and check saved OCR notes",
    )
    parser.add_argument(
        "--source-id", action="append", help="Limit to a public filing (repeatable)"
    )
    parser.add_argument(
        "--notes-pages",
        type=int,
        default=0,
        help="OCR at most this many pending pages per selected filing before repair",
    )
    args = parser.parse_args()
    if args.notes_pages < 0 or (
        args.notes_pages and not (args.repair and args.source_id)
    ):
        parser.error(
            "--notes-pages needs --repair, --source-id and a positive page budget"
        )
    cache = VnPilotCache.public_view(Path(".local/vn-pilot"))
    store = PostgresMetadataStore(resolve_metadata_postgres_dsn())
    store.migrate()
    engine = PaddleVnOcrEngine(models_root=cache.models_dir, cpu_threads=1)
    engine.verified_models()
    sources = {ver.source_id for ver in cache.versions}
    if args.source_id:
        if set(args.source_id) - sources:
            parser.error("Unknown source ID")
        sources = set(args.source_id)
    print(
        "Initial sync", sync_vn_cache(store, cache.root, source_ids=sources), flush=True
    )
    failures = []

    def priority(ver):
        doc = cache.load_extracted_cache(
            compute_extraction_cache_key(ver.content_sha256)
        )
        event = cache.get_event(ver.event_id)
        # Revisit failed discovery before proceeding to entirely new scans.
        return (
            bool(doc and needs_ocr_refresh(doc)),
            event.period_end if event else "",
        )

    versions = sorted(
        (v for v in cache.versions if v.source_id in sources),
        key=priority,
        reverse=True,
    )
    for n, ver in enumerate(versions, 1):
        pdf = cache.cached_pdf_path(ver)
        try:
            if pdf is None:
                raise FileNotFoundError(f"Missing PDF for {ver.source_id}")
            event = cache.get_event(ver.event_id)
            if event is None:
                raise ValueError("Missing disclosure event")
            if hashlib.sha256(pdf.read_bytes()).hexdigest() != ver.content_sha256:
                raise ValueError("PDF content hash mismatch")
            key = compute_extraction_cache_key(ver.content_sha256)
            before = cache.load_extracted_cache(key)
            if args.notes_pages:
                from src.ingestion.vn_narrative_index import (
                    index_vn_pdf_narrative_with_ocr,
                )

                index_vn_pdf_narrative_with_ocr(
                    pdf,
                    cache=cache,
                    content_sha256=ver.content_sha256,
                    ocr_engine=engine,
                    max_ocr_pages=args.notes_pages,
                )
                if before is None:
                    extract_and_verify_pdf_tables(
                        pdf,
                        cache=cache,
                        content_sha256=ver.content_sha256,
                        ocr_engine=engine,
                        official_scope=reporting_scope_key(event.scope),
                        save_debug_overlays=False,
                    )
                    before = cache.load_extracted_cache(key)
                    sync_vn_cache(store, cache.root, source_ids={ver.source_id})
            if args.repair and before:
                from src.ingestion.vn_recovery import recover_tables

                if before["content_sha256"] != ver.content_sha256:
                    raise ValueError("Inconsistent filing metadata")
                after = recover_tables(
                    pdf,
                    before,
                    cache=cache,
                    engine=engine,
                    scope=reporting_scope_key(event.scope),
                    period_end=event.period_end,
                )
                if after != before:
                    if cache.load_extracted_cache(key) != before:
                        raise RuntimeError("Extraction changed during recovery")
                    cache.save_extracted_cache(key, after)
                    sync_vn_cache(store, cache.root, source_ids={ver.source_id})
                counts = [
                    sum(r["verification_status"] == "VERIFIED" for r in d["cells"])
                    for d in (before, after)
                ]
                print(
                    f"{n}/{len(versions)} {ver.source_id} verified={counts}", flush=True
                )
                continue
            if (
                before
                and before.get("cells")
                and before.get("discovery", {}).get("version") == 3
                and not needs_ocr_refresh(before)
            ):
                continue
            doc = extract_and_verify_pdf_tables(
                pdf,
                cache=cache,
                content_sha256=ver.content_sha256,
                ocr_engine=engine,
                official_scope=reporting_scope_key(event.scope),
                save_debug_overlays=False,
            )
            sync_vn_cache(store, cache.root, source_ids={ver.source_id})
            verified = sum(row.verification_status == "VERIFIED" for row in doc.cells)
            print(
                f"{n}/{len(versions)} {ver.source_id} verified={verified}/{len(doc.cells)}",
                flush=True,
            )
        except Exception:
            logging.exception("Unable to index %s", ver.source_id)
            failures.append(ver.source_id)
    print("Failed filings", failures, flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
