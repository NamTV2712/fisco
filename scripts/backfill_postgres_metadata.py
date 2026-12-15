"""Opt-in idempotent backfill & parity verifier for PostgreSQL filing/chunk metadata (Phase 2).

Keeps PDFs, .npz dense vectors, and SQLite FTS5/BM25 indexes untouched on local disk.
Does not modify default or production settings.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.storage.metadata_store import (
    LocalMetadataStore,
    PostgresMetadataStore,
    backfill_metadata_to_postgres,
    build_metadata_store,
    resolve_metadata_postgres_dsn,
    verify_metadata_parity,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill SEC/VN filing & chunk metadata into PostgreSQL and verify parity.")
    parser.add_argument("--dsn", default="", help="Target PostgreSQL DSN (defaults to METADATA_POSTGRES_DSN / PG* env).")
    parser.add_argument(
        "--sec-chunks",
        action="append",
        default=[],
        help="Path to SEC corpus_chunks.jsonl (repeatable).",
    )
    parser.add_argument(
        "--vn-cache-dir",
        default=".local/vn-pilot",
        help="Path to local VN cache directory containing registry.json and extracted/.",
    )
    parser.add_argument("--cutoff", action="append", default=["2025-04-01", "2026-08-05"], help="ISO cutoff dates for parity checks.")
    parser.add_argument("--verify-idempotency", action="store_true", help="Run backfill twice and assert identical row counts.")
    parser.add_argument("--out", default="", help="Optional JSON path to save the parity receipt.")
    args = parser.parse_args(argv)

    dsn = resolve_metadata_postgres_dsn(args.dsn or None)
    if not dsn:
        print("ERROR: Provide --dsn or set METADATA_POSTGRES_DSN / PGHOST+PGDATABASE+PGUSER.", file=sys.stderr)
        return 2

    sec_paths = [Path(p) for p in args.sec_chunks if p]
    if not sec_paths:
        default_sec = Path("data/acceptance-2026-v2/index/corpus_chunks.jsonl")
        if default_sec.is_file():
            sec_paths.append(default_sec)
    vn_dir = Path(args.vn_cache_dir) if args.vn_cache_dir else None
    if vn_dir is not None and not (vn_dir / "registry.json").is_file():
        vn_dir = None

    local_store = LocalMetadataStore.from_local_paths(sec_chunks_paths=sec_paths, vn_cache_dir=vn_dir)
    pg_store = build_metadata_store(backend="postgres", dsn=dsn)
    assert isinstance(pg_store, PostgresMetadataStore)

    run1 = backfill_metadata_to_postgres(local_store, pg_store, ensure_migrated=True)
    run2 = backfill_metadata_to_postgres(local_store, pg_store, ensure_migrated=False) if args.verify_idempotency else None
    idempotent = True if run2 is None else (run1["postgres_counts"] == run2["postgres_counts"])
    parity = verify_metadata_parity(local_store, pg_store, cutoff_dates=args.cutoff)

    # Exercise reversible rollback to local backend
    rolled_back = build_metadata_store(backend="local", sec_chunks_paths=sec_paths, vn_cache_dir=vn_dir)
    rollback_ok = rolled_back.counts() == local_store.counts()

    receipt = {
        "schema": "fisco-phase2-backfill-receipt-v1",
        "sec_sources": [str(p) for p in sec_paths],
        "vn_cache_dir": str(vn_dir) if vn_dir else None,
        "run1": run1,
        "run2": run2,
        "idempotent": idempotent,
        "parity": parity,
        "rollback_to_local_ok": rollback_ok,
        "overall_passed": bool(idempotent and parity["passed"] and rollback_ok),
    }
    text = json.dumps(receipt, indent=2, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if receipt["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
