"""Verify or fetch the public PDFs pinned by the Vietnam companion catalog."""

from __future__ import annotations

import argparse
import json

import requests

from src.ingestion.vn_companion_disclosures import DEFAULT_COMPANION_MANIFEST, load_companion_disclosures
from src.ingestion.vn_pdf_store import MAX_PDF_BYTES, VnPilotCache, sha256_hex_file


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issuer", help="Limit processing to one ticker")
    parser.add_argument("--fetch", action="store_true", help="Fetch missing files from the published URLs")
    args = parser.parse_args()
    cache = VnPilotCache()
    rows = []
    with requests.Session() as session:
        for doc in load_companion_disclosures(DEFAULT_COMPANION_MANIFEST).values():
            if args.issuer and doc.ticker != args.issuer.upper():
                continue
            path = doc.local_path(cache.root)
            outcome = "missing"
            if path.is_file():
                outcome = "hash_verified" if sha256_hex_file(path) == doc.sha256 else "hash_mismatch"
            elif args.fetch:
                try:
                    with session.get(doc.official_url, stream=True, timeout=(5, 30), allow_redirects=False) as response:
                        if 300 <= response.status_code < 400:
                            raise ValueError("published URL has changed")
                        response.raise_for_status()
                        pdf = bytearray()
                        for chunk in response.iter_content(chunk_size=65536):
                            pdf.extend(chunk)
                            if len(pdf) > MAX_PDF_BYTES:
                                raise ValueError("report exceeds the PDF cache limit")
                        cache.store_verified_pdf_bytes(bytes(pdf), expected_sha256=doc.sha256)
                        outcome = "fetched_and_verified"
                except (ValueError, OSError, requests.RequestException) as error:
                    outcome = f"fetch_failed: {error}"
            rows.append({"source_id": doc.source_id, "ticker": doc.ticker, "sha256": doc.sha256, "outcome": outcome})
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return int(not rows or any(row["outcome"] not in {"hash_verified", "fetched_and_verified"} for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
