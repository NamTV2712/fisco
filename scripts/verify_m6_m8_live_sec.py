"""Live SEC EDGAR acceptance smoke for M6 (Cisco+PepsiCo Q2 FY2025 4-cell comparison), M7 (PepsiCo Q2 FY2024 standalone OCF + XLSX), and M8 (Cisco Nov 12 8-K + Nov 17 10-Q dual-event monitor)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from configs.settings import settings
from src.ingestion.sec_client import SECEdgarClient
from src.runtime.live_sec import LiveSecService


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-sec-dir", type=Path, default=Path(".local/filingscope/live-sec-smoke-20261124"))
    parser.add_argument("--knowledge-as-of", default="2026-11-24")
    parser.add_argument("--export-xlsx", type=Path, default=Path("docs/examples/pepsico_q2_fy2024_ocf_grid.xlsx"))
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()

    client = None
    if not args.offline:
        ua = settings.sec_user_agent.strip()
        if "@" not in ua:
            ua = "FilingScope Research evaluation@filingscope.local"
        client = SECEdgarClient(ua)

    svc = LiveSecService(root=args.live_sec_dir, client=client)

    print("=== 1. REAL SEC: COMPARE CISCO & PEPSICO Q2 FY2025 REVENUE + OPERATING MARGIN ===")
    cmp_res = svc.answer_live_question(
        "Compare Cisco and PepsiCo revenue and operating margin for Q2 FY2025",
        knowledge_as_of=args.knowledge_as_of,
    )
    print(
        f"status={cmp_res['status']} cells={len(cmp_res['cells'])} "
        f"flags={cmp_res['comparability_flags']} ranking_suppressed={cmp_res['ranking_suppressed']}"
    )
    for c in cmp_res["cells"]:
        print(
            f"  {c['ticker']} {c['metric_id']} {c['fiscal_period']} "
            f"({c['period_start']}..{c['period_end']}, {c['duration_days']}d) "
            f"status={c['status']} val={c['display_value']} reason={c['reason']} acc={c['operand_accessions']}"
        )
    print(f"evidence_fingerprint={cmp_res['evidence_fingerprint']}")
    assert cmp_res["status"] == "VERIFIED", f"M6 comparison failed: {cmp_res}"
    assert len(cmp_res["cells"]) == 4, f"Expected 4 cells, got {len(cmp_res['cells'])}"
    assert all(c["status"] == "verified" for c in cmp_res["cells"]), "Not all 4 M6 cells verified"

    print("\n=== 2. REAL SEC: PEPSICO FY2024 Q2 STANDALONE OPERATING CASH FLOW ===")
    pep_grid = svc.build_peer_grid(
        ["PEP"],
        kpis=["operating_cash_flow"],
        display_quarters=12,
        history_quarters=16,
        knowledge_as_of=args.knowledge_as_of,
        revision_policy="as_originally_reported",
    )
    q2_2024 = [c for c in pep_grid["cells"] if c["fiscal_period"] == "Q2 FY2024"]
    print(json.dumps(q2_2024, indent=2))
    assert q2_2024 and q2_2024[0]["status"] == "verified", "PepsiCo Q2 FY2024 OCF cell failed verification"
    assert q2_2024[0]["value"] == "2356000000", f"Unexpected Q2 FY2024 OCF: {q2_2024[0]['value']}"
    assert q2_2024[0]["derived"] is True
    assert set(q2_2024[0]["operand_accessions"]) == {"0000077476-24-000042", "0000077476-24-000017"}

    xlsx_bytes = svc.export_peer_grid_xlsx(pep_grid, output_path=args.export_xlsx)
    from src.runtime.xlsx_recalc import verify_workbook_against_grid

    recalc = verify_workbook_against_grid(xlsx_bytes, pep_grid)
    assert recalc["passed"] is True and recalc["mismatch_count"] == 0, f"XLSX recalc failed: {recalc}"
    print(f"Wrote & verified XLSX: {args.export_xlsx} ({args.export_xlsx.stat().st_size} bytes, {recalc['formulas_evaluated']} formulas, 0 mismatches)")

    print("\n=== 3. REAL SEC: CISCO NOV 12 8-K + NOV 17 10-Q DUAL-EVENT MONITOR ===")
    mon = svc.watchlist_monitor()
    mon.save_watchlist("Cisco & PepsiCo Live Smoke", ["CSCO", "PEP"])
    poll = mon.poll_watchlists(knowledge_as_of=args.knowledge_as_of, force=True, max_filings_per_issuer=6)
    csco_grps = [g for g in poll["period_groups"] if g["cik"] == "0000858877"]
    for g in csco_grps[:3]:
        ev_summary = [(e["form"], e["accession"], e["event_role"], e["filing_date"]) for e in g["events"]]
        print(f"  period={g['reporting_period_end']} dual={g['dual_source_period']} events={ev_summary}")
    q1_27 = next((g for g in csco_grps if g["reporting_period_end"] == "2026-10-24"), None)
    assert q1_27 is not None and q1_27["dual_source_period"] is True, f"Cisco dual-event period missing: {csco_grps}"
    accs = [e["accession"] for e in q1_27["events"]]
    assert "0000858877-26-000170" in accs and "0000858877-26-000185" in accs, f"Missing dual accessions: {accs}"

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
