"""Replay the eight already-exposed Vietnam variance cases through serving transports."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.run_vn_validation_30 import DEFAULT_VAL_SUITE, _assert_split_hygiene, _transport_arms
from src.ingestion.vn_companion_disclosures import DEFAULT_COMPANION_MANIFEST, load_companion_disclosures
from src.ingestion.vn_pdf_store import VnPilotCache, sha256_hex_file
from src.runtime.variance_explainer import verify_management_explanation_passage
from src.runtime.vietnam_provider import VietnamVasProvider


def run() -> dict[str, Any]:
    locked = json.loads(DEFAULT_VAL_SUITE.read_bytes())["cases"]
    _assert_split_hygiene(locked)
    cases = [case for case in locked if case.get("eval_mode") == "variance_explain"]
    cache = VnPilotCache()
    provider = VietnamVasProvider(cache=cache)
    arms, parity = _transport_arms(cases, cache, provider=provider, verify_companion_pdf=True)
    output = {}
    for lang, arm in arms.items():
        rows = []
        for case, receipt in zip(cases, arm["cases"], strict=True):
            result = receipt["result"]
            explanations = result.get("management_explanations") or []
            checks = [
                verify_management_explanation_passage(
                    item["quoted_span"], metric_id=case["variance_metric_id"],
                    direction=result["change"]["direction"], current_period=case["current_period"],
                    target_scope=case["expected_scope"],
                )[0]
                for item in explanations
            ]
            linked = receipt["companion_links"]
            valid = bool(result["status"] == "VERIFIED" and checks and all(checks)
                         and (not linked or all(link["opened_and_matched"] for link in linked)))
            rows.append({
                "id": case["id"], "issuer": case["issuer"], "status": result["status"],
                "source_available": any(row["available"] for row in result.get("explanation_search", ())),
                "passages_retrieved": sum(row["passages_retrieved"] for row in result.get("explanation_search", ())),
                "explanation_supported": valid, "companion_links": linked, "explanations": explanations,
            })
        output[lang] = {"cases": rows, "complete": sum(row["explanation_supported"] for row in rows),
                        "issuer_count": len({row["issuer"] for row in rows if row["explanation_supported"]})}
    acquisition = []
    for doc in load_companion_disclosures(DEFAULT_COMPANION_MANIFEST).values():
        path = doc.local_path(cache.root)
        status = ("hash_verified" if sha256_hex_file(path) == doc.sha256 else "hash_mismatch") if path.is_file() else "missing"
        acquisition.append({"id": doc.source_id, "ticker": doc.ticker, "sha256": doc.sha256,
                            "url": doc.official_url, "published": doc.published.isoformat(),
                            "scope": doc.scope, "outcome": status})
    return {
        "schema": "fisco-vn-companion-qualification-v1", "denominator": len(cases),
        "results": output, "parity": {"passed": sum(c["equal"] for c in parity), "total": len(parity), "cases": parity},
        "acquisition": acquisition, "acquisition_counts": dict(Counter(d["outcome"] for d in acquisition)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run()
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print({lang: arm["complete"] for lang, arm in result["results"].items()}, result["parity"]["passed"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
