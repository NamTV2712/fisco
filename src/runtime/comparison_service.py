"""Milestone 3: On-demand multi-company comparison orchestration, disambiguation, and revisioning.

Handles up to 10 SEC issuers per comparison, including companies missing from local data,
ambiguous issuer names (continuing with resolved peers to return a usable partial result),
distinct failure statuses (identity_unresolved, filing_type_unsupported, metric_unavailable,
sec_unavailable, sec_unavailable_cached), and revision-addressable snapshots preserving the
original knowledge_as_of cutoff across issuer disambiguation selections.
"""

from __future__ import annotations

import copy
import threading
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from src.ingestion.sec_client import EdgarClientError
from src.runtime.chart_spec import build_declarative_chart_spec
from src.runtime.sec_fact_engine import PEER_GRID_KPIS

MAX_PILOT_COMPARISON_ISSUERS = 10


def _classify_resolved_issuer_outcome(
    *,
    cik: str,
    ticker: str,
    company: str,
    grid: dict[str, Any],
) -> dict[str, Any]:
    issuer_cells = [
        c for c in (grid.get("cells") or [])
        if str(c.get("cik") or "").zfill(10) == cik.zfill(10)
    ]
    verified = [c for c in issuer_cells if c.get("status") == "verified"]
    if verified:
        return {
            "status": "verified",
            "cik": cik.zfill(10),
            "ticker": ticker,
            "company": company,
            "verified_cells": len(verified),
            "total_cells": len(issuer_cells),
            "next_action": None,
        }

    issuer_meta = next(
        (m for m in (grid.get("issuers") or []) if str(m.get("cik") or "").zfill(10) == cik.zfill(10)),
        None,
    )
    quarters_discovered = int((issuer_meta or {}).get("history_quarters_discovered") or 0)
    if quarters_discovered == 0:
        return {
            "status": "filing_type_unsupported",
            "cik": cik.zfill(10),
            "ticker": ticker,
            "company": company,
            "verified_cells": 0,
            "total_cells": len(issuer_cells),
            "reason": "no_supported_10k_or_10q_filings_by_cutoff",
            "next_action": "check_supported_sec_periodic_filings_or_adjust_cutoff",
        }
    return {
        "status": "metric_unavailable",
        "cik": cik.zfill(10),
        "ticker": ticker,
        "company": company,
        "verified_cells": 0,
        "total_cells": len(issuer_cells),
        "reason": "requested_metrics_not_reported_in_eligible_filings",
        "next_action": "choose_available_period_or_metrics",
    }


def execute_on_demand_comparison(
    service: Any,
    issuers: Sequence[str],
    *,
    kpis: Sequence[str] = PEER_GRID_KPIS,
    knowledge_as_of: str | None = None,
    display_quarters: int = 8,
    revision_policy: str = "latest_known_by_cutoff",
    requested_currency: str | None = "USD",
    requested_period: str | None = None,
    language: str = "en",
) -> dict[str, Any]:
    """Execute one on-demand SEC comparison across up to 10 issuers.

    A comparison with e.g. 2 resolved companies and 1 ambiguous name produces a usable
    2/3 comparison payload while keeping the ambiguous entry visible with candidate
    legal names, tickers, and CIKs for follow-up disambiguation.
    """
    cleaned = [str(q).strip() for q in issuers if str(q).strip()]
    if not cleaned:
        raise ValueError("Provide at least 1 company to compare.")
    if len(cleaned) > MAX_PILOT_COMPARISON_ISSUERS:
        raise ValueError(f"Pilot comparisons support at most {MAX_PILOT_COMPARISON_ISSUERS} companies.")

    from src.runtime.live_sec import parse_cutoff_date

    cutoff = parse_cutoff_date(knowledge_as_of).isoformat()

    resolved_entries: list[dict[str, Any]] = []
    issuer_statuses: list[dict[str, Any]] = []
    seen_ciks: set[str] = set()

    for query in cleaned:
        try:
            res = service.resolve_issuer(query, force_revalidate=False)
        except EdgarClientError as exc:
            issuer_statuses.append(
                {
                    "query": query,
                    "status": "sec_unavailable",
                    "reason": str(exc),
                    "retry_after_seconds": getattr(exc, "retry_after", None),
                    "next_action": "retry_when_sec_available",
                }
            )
            continue

        if res.status == "resolved" and res.match is not None:
            cik = str(res.match.cik).zfill(10)
            if cik not in seen_ciks:
                seen_ciks.add(cik)
                resolved_entries.append(
                    {
                        "query": query,
                        "cik": cik,
                        "ticker": res.match.ticker,
                        "company": res.match.title,
                    }
                )
            issuer_statuses.append(
                {
                    "query": query,
                    "status": "resolved_pending_facts",
                    "cik": cik,
                    "ticker": res.match.ticker,
                    "company": res.match.title,
                }
            )
        elif res.status == "ambiguous":
            candidates = [
                {
                    "cik": str(m.cik).zfill(10),
                    "ticker": m.ticker,
                    "company": m.title,
                }
                for m in (res.matches or ())
            ]
            issuer_statuses.append(
                {
                    "query": query,
                    "status": "ambiguous_issuer",
                    "reason": res.reason_code or "multiple_sec_issuers_matched",
                    "candidates": candidates,
                    "next_action": "select_candidate",
                }
            )
        elif res.status == "reserved":
            issuer_statuses.append(
                {
                    "query": query,
                    "status": "reserved_issuer_excluded",
                    "reason": res.reason_code or "pfgc_reserved_for_independent_acceptance",
                    "next_action": "choose_different_issuer",
                }
            )
        else:
            issuer_statuses.append(
                {
                    "query": query,
                    "status": "identity_unresolved",
                    "reason": res.reason_code or "sec_issuer_not_found",
                    "next_action": "enter_cik_or_exact_ticker",
                }
            )

    grid: dict[str, Any] | None = None
    sec_error: str | None = None
    if resolved_entries:
        try:
            grid = service.build_peer_grid(
                [e["cik"] for e in resolved_entries],
                kpis=tuple(kpis),
                display_quarters=display_quarters,
                knowledge_as_of=cutoff,
                revision_policy=revision_policy,
                requested_currency=requested_currency,
            )
        except EdgarClientError as exc:
            sec_error = str(exc)
            grid = None

    if grid is not None:
        chart_spec = build_declarative_chart_spec(
            grid,
            requested_period=requested_period,
            language=language,
        )
        grid["chart_spec"] = chart_spec
        for st in issuer_statuses:
            if st["status"] == "resolved_pending_facts":
                outcome = _classify_resolved_issuer_outcome(
                    cik=st["cik"],
                    ticker=st["ticker"],
                    company=st["company"],
                    grid=grid,
                )
                st.update(outcome)
    else:
        chart_spec = None
        if sec_error:
            for st in issuer_statuses:
                if st["status"] == "resolved_pending_facts":
                    st["status"] = "sec_unavailable"
                    st["reason"] = sec_error
                    st["next_action"] = "retry_when_sec_available"

    verified_issuers = sum(1 for s in issuer_statuses if s["status"] == "verified")
    total_requested = len(cleaned)
    unresolved_or_ambiguous = [
        s for s in issuer_statuses if s["status"] != "verified"
    ]

    if verified_issuers == total_requested and total_requested > 0:
        overall_status = "VERIFIED"
    elif verified_issuers > 0:
        overall_status = "PARTIAL"
    elif sec_error:
        overall_status = "UNAVAILABLE"
    else:
        overall_status = "ABSTAIN"

    return {
        "schema": "filingscope-comparison-v1",
        "status": overall_status,
        "knowledge_as_of": cutoff,
        "revision_policy": revision_policy,
        "requested_currency": requested_currency,
        "requested_issuers": cleaned,
        "kpis": list(kpis),
        "display_quarters": display_quarters,
        "resolved_count": verified_issuers,
        "total_requested": total_requested,
        "usable_fraction": f"{verified_issuers}/{total_requested}",
        "issuer_statuses": issuer_statuses,
        "pending_disambiguations": [
            s for s in issuer_statuses if s["status"] == "ambiguous_issuer"
        ],
        "has_unresolved_issuers": bool(unresolved_or_ambiguous),
        "grid": grid,
        "chart_spec": chart_spec,
        "evidence_fingerprint": (grid or {}).get("evidence_fingerprint") or "",
        "formula_registry_version": (grid or {}).get("formula_registry_version"),
        "snapshot_revision": (grid or {}).get("snapshot_revision"),
        "created_at": datetime.now(UTC).isoformat(),
    }


class InMemoryComparisonStore:
    """Thread-safe revisioned comparison store for local research UI & offline tests.

    Mirrors the exact revision-addressable contract backed by PostgreSQL in pilot mode
    (`004_comparison_revisions.sql`), guaranteeing that selecting an ambiguous issuer
    creates a new revision while preserving the original `knowledge_as_of` cutoff and
    leaving earlier revisions immutable for audit & export reopening.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._comparisons: dict[str, dict[str, Any]] = {}

    def create_comparison(
        self,
        service: Any,
        *,
        workspace_id: str = "local",
        issuers: Sequence[str],
        kpis: Sequence[str] = PEER_GRID_KPIS,
        knowledge_as_of: str | None = None,
        display_quarters: int = 8,
        revision_policy: str = "latest_known_by_cutoff",
        requested_currency: str | None = "USD",
        requested_period: str | None = None,
        language: str = "en",
        actor: str = "local_user",
    ) -> dict[str, Any]:
        payload = execute_on_demand_comparison(
            service,
            issuers,
            kpis=kpis,
            knowledge_as_of=knowledge_as_of,
            display_quarters=display_quarters,
            revision_policy=revision_policy,
            requested_currency=requested_currency,
            requested_period=requested_period,
            language=language,
        )
        comparison_id = "cmp-" + uuid.uuid4().hex[:16]
        rev_record = {
            "comparison_id": comparison_id,
            "workspace_id": workspace_id,
            "revision_number": 1,
            "knowledge_as_of": payload["knowledge_as_of"],
            "created_by": actor,
            "created_at": payload["created_at"],
            "payload": copy.deepcopy(payload),
        }
        with self._lock:
            self._comparisons[comparison_id] = {
                "comparison_id": comparison_id,
                "workspace_id": workspace_id,
                "knowledge_as_of": payload["knowledge_as_of"],
                "kpis": list(kpis),
                "display_quarters": display_quarters,
                "revision_policy": revision_policy,
                "requested_currency": requested_currency,
                "requested_period": requested_period,
                "language": language,
                "latest_revision": 1,
                "revisions": {1: rev_record},
            }
        return self._format_revision(rev_record, latest_revision=1)

    def get_comparison(
        self,
        comparison_id: str,
        *,
        revision_number: int | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            comp = self._comparisons.get(comparison_id)
            if comp is None:
                return None
            if workspace_id is not None and comp["workspace_id"] != workspace_id:
                return None
            rev_no = revision_number or comp["latest_revision"]
            rev = comp["revisions"].get(int(rev_no))
            if rev is None:
                return None
            return self._format_revision(rev, latest_revision=comp["latest_revision"])

    def select_issuer(
        self,
        service: Any,
        comparison_id: str,
        *,
        query: str,
        selected_cik: str,
        actor: str = "local_user",
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            comp = self._comparisons.get(comparison_id)
            if comp is None:
                raise KeyError(comparison_id)
            if workspace_id is not None and comp["workspace_id"] != workspace_id:
                raise KeyError(comparison_id)
            latest_rev = comp["revisions"][comp["latest_revision"]]
            current_issuers = list(latest_rev["payload"]["requested_issuers"])
            original_cutoff = comp["knowledge_as_of"]
            kpis = list(comp["kpis"])
            display_quarters = comp["display_quarters"]
            revision_policy = comp["revision_policy"]
            requested_currency = comp["requested_currency"]
            requested_period = comp["requested_period"]
            language = comp["language"]

        target_norm = query.strip().casefold()
        clean_cik = str(selected_cik).strip().zfill(10)
        replaced = False
        updated_issuers: list[str] = []
        for item in current_issuers:
            if not replaced and item.strip().casefold() == target_norm:
                updated_issuers.append(clean_cik)
                replaced = True
            else:
                updated_issuers.append(item)
        if not replaced:
            updated_issuers.append(clean_cik)

        # Preserve the EXACT original knowledge_as_of cutoff!
        new_payload = execute_on_demand_comparison(
            service,
            updated_issuers,
            kpis=kpis,
            knowledge_as_of=original_cutoff,
            display_quarters=display_quarters,
            revision_policy=revision_policy,
            requested_currency=requested_currency,
            requested_period=requested_period,
            language=language,
        )
        with self._lock:
            comp = self._comparisons[comparison_id]
            new_rev_no = comp["latest_revision"] + 1
            rev_record = {
                "comparison_id": comparison_id,
                "workspace_id": comp["workspace_id"],
                "revision_number": new_rev_no,
                "knowledge_as_of": original_cutoff,
                "created_by": actor,
                "created_at": new_payload["created_at"],
                "selected_disambiguation": {"query": query, "selected_cik": clean_cik},
                "payload": copy.deepcopy(new_payload),
            }
            comp["revisions"][new_rev_no] = rev_record
            comp["latest_revision"] = new_rev_no
            return self._format_revision(rev_record, latest_revision=new_rev_no)

    @staticmethod
    def _format_revision(rev_record: dict[str, Any], *, latest_revision: int) -> dict[str, Any]:
        return {
            "comparison_id": rev_record["comparison_id"],
            "workspace_id": rev_record["workspace_id"],
            "revision_number": rev_record["revision_number"],
            "latest_revision": latest_revision,
            "knowledge_as_of": rev_record["knowledge_as_of"],
            "created_by": rev_record["created_by"],
            "created_at": rev_record["created_at"],
            "selected_disambiguation": rev_record.get("selected_disambiguation"),
            **copy.deepcopy(rev_record["payload"]),
        }
