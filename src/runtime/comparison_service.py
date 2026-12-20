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
    requested_kpis: Sequence[str],
    requested_period: str | None = None,
) -> dict[str, Any]:
    issuer_cells = [
        c for c in (grid.get("cells") or [])
        if str(c.get("cik") or "").zfill(10) == cik.zfill(10)
    ]
    if requested_period is not None:
        issuer_cells = [
            c for c in issuer_cells
            if str(c.get("fiscal_period") or "") == str(requested_period)
        ]
    verified = [c for c in issuer_cells if c.get("status") == "verified" and c.get("value") is not None]
    expected_total = len(issuer_cells) if issuer_cells else len(requested_kpis)
    missing_cells = [c for c in issuer_cells if c.get("status") != "verified" or c.get("value") is None]
    missing_reasons = list(
        dict.fromkeys(str(c.get("reason") or c.get("status") or "missing") for c in missing_cells)
    )
    missing_kpis = list(dict.fromkeys(str(c.get("metric_id") or "") for c in missing_cells if c.get("metric_id")))

    if expected_total > 0 and len(verified) == expected_total and not missing_cells:
        return {
            "status": "verified",
            "cik": cik.zfill(10),
            "ticker": ticker,
            "company": company,
            "verified_cells": len(verified),
            "requested_cells": expected_total,
            "total_cells": expected_total,
            "missing_kpis": [],
            "missing_reasons": [],
            "next_action": None,
        }

    if verified:
        return {
            "status": "partial",
            "cik": cik.zfill(10),
            "ticker": ticker,
            "company": company,
            "verified_cells": len(verified),
            "requested_cells": expected_total,
            "total_cells": expected_total,
            "missing_kpis": missing_kpis,
            "missing_reasons": missing_reasons,
            "reason": missing_reasons[0] if missing_reasons else "some_requested_cells_unavailable",
            "next_action": "inspect_missing_kpis_or_choose_available_period",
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
            "requested_cells": expected_total,
            "total_cells": expected_total,
            "missing_kpis": list(requested_kpis),
            "missing_reasons": ["no_supported_10k_or_10q_filings_by_cutoff"],
            "reason": "no_supported_10k_or_10q_filings_by_cutoff",
            "next_action": "check_supported_sec_periodic_filings_or_adjust_cutoff",
        }
    if requested_period is not None and "requested_period_unavailable" in missing_reasons:
        return {
            "status": "period_unavailable",
            "cik": cik.zfill(10),
            "ticker": ticker,
            "company": company,
            "verified_cells": 0,
            "requested_cells": expected_total,
            "total_cells": expected_total,
            "missing_kpis": list(requested_kpis),
            "missing_reasons": ["requested_period_unavailable"],
            "reason": "requested_period_unavailable",
            "next_action": "choose_available_period",
        }
    return {
        "status": "metric_unavailable",
        "cik": cik.zfill(10),
        "ticker": ticker,
        "company": company,
        "verified_cells": 0,
        "requested_cells": expected_total,
        "total_cells": expected_total,
        "missing_kpis": missing_kpis or list(requested_kpis),
        "missing_reasons": missing_reasons or ["requested_metrics_not_reported_in_eligible_filings"],
        "reason": missing_reasons[0] if missing_reasons else "requested_metrics_not_reported_in_eligible_filings",
        "next_action": "choose_available_period_or_metrics",
    }


def selected_comparison_issuers(statuses: list[dict[str, Any]], query: str, selected_cik: str) -> list[str]:
    """Resolve only an offered choice for the original ambiguous query."""
    query = query.strip().casefold()
    cik = selected_cik.strip().zfill(10)
    issuers = [row["query"] for row in statuses]
    for index, row in enumerate(statuses):
        if row["query"].strip().casefold() != query or row["status"] != "ambiguous_issuer":
            continue
        if any(c["cik"] == cik for c in row.get("candidates", [])):
            issuers[index] = cik
            return issuers
    raise ValueError("Select one of the proposed issuers for the unresolved company.")


def _source_error(exc: EdgarClientError | FileNotFoundError) -> str:
    if isinstance(exc, FileNotFoundError):
        return "Required SEC data is absent from the offline cache."
    return str(exc) or "SEC source temporarily unavailable."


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
        except (EdgarClientError, FileNotFoundError) as exc:
            issuer_statuses.append(
                {
                    "query": query,
                    "status": "sec_unavailable",
                    "reason": _source_error(exc),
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
            grid_kwargs: dict[str, Any] = {
                "kpis": tuple(kpis),
                "display_quarters": display_quarters,
                "knowledge_as_of": cutoff,
                "revision_policy": revision_policy,
                "requested_currency": requested_currency,
            }
            if requested_period:
                grid_kwargs["fiscal_periods"] = (requested_period,)
            grid = service.build_peer_grid(
                [e["cik"] for e in resolved_entries],
                **grid_kwargs,
            )
        except (EdgarClientError, FileNotFoundError) as exc:
            sec_error = _source_error(exc)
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
                    requested_kpis=tuple(kpis),
                    requested_period=requested_period,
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
    partial_issuers = sum(1 for s in issuer_statuses if s["status"] == "partial")
    usable_issuers = verified_issuers + partial_issuers
    total_requested = len(cleaned)
    unresolved_or_incomplete = [
        s for s in issuer_statuses if s["status"] != "verified"
    ]

    # Separate cell-level counts from issuer-level counts so partial KPI coverage
    # (e.g. Home Depot + PepsiCo with 2/4 cells verified) NEVER reports VERIFIED!
    expected_per_unresolved = len(kpis) if requested_period else (len(kpis) * max(1, display_quarters))
    verified_cells_total = 0
    requested_cells_total = 0
    for s in issuer_statuses:
        if "requested_cells" in s:
            requested_cells_total += int(s["requested_cells"])
            verified_cells_total += int(s.get("verified_cells") or 0)
        else:
            requested_cells_total += expected_per_unresolved

    if (
        verified_issuers == total_requested
        and total_requested > 0
        and requested_cells_total > 0
        and verified_cells_total == requested_cells_total
    ):
        overall_status = "VERIFIED"
    elif verified_cells_total > 0:
        overall_status = "PARTIAL"
    elif sec_error or any(item["status"] == "sec_unavailable" for item in issuer_statuses):
        overall_status = "UNAVAILABLE"
    else:
        overall_status = "ABSTAIN"

    cell_fraction = f"{verified_cells_total}/{requested_cells_total}"
    status_label = f"{overall_status} · {cell_fraction} cells"

    return {
        "schema": "filingscope-comparison-v1",
        "status": overall_status,
        "status_label": status_label,
        "knowledge_as_of": cutoff,
        "revision_policy": revision_policy,
        "requested_currency": requested_currency,
        "requested_period": requested_period,
        "language": "vi" if str(language).lower().startswith("vi") else "en",
        "requested_issuers": cleaned,
        "kpis": list(kpis),
        "display_quarters": display_quarters,
        "resolved_count": usable_issuers,
        "verified_issuers": verified_issuers,
        "partial_issuers": partial_issuers,
        "total_requested": total_requested,
        "usable_fraction": f"{usable_issuers}/{total_requested}",
        "verified_cells": verified_cells_total,
        "requested_cells": requested_cells_total,
        "cell_fraction": cell_fraction,
        "issuer_statuses": issuer_statuses,
        "pending_disambiguations": [
            s for s in issuer_statuses if s["status"] == "ambiguous_issuer"
        ],
        "has_unresolved_issuers": bool(unresolved_or_incomplete),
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
            rev_no = comp["latest_revision"] if revision_number is None else revision_number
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
            updated_issuers = selected_comparison_issuers(latest_rev["payload"]["issuer_statuses"], query, selected_cik)
            original_cutoff = comp["knowledge_as_of"]
            kpis = list(comp["kpis"])
            display_quarters = comp["display_quarters"]
            revision_policy = comp["revision_policy"]
            requested_currency = comp["requested_currency"]
            requested_period = comp["requested_period"]
            language = comp["language"]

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
            if comp["latest_revision"] != latest_rev["revision_number"]:
                raise ValueError("The comparison changed. Reopen the latest revision before selecting an issuer.")
            new_rev_no = comp["latest_revision"] + 1
            rev_record = {
                "comparison_id": comparison_id,
                "workspace_id": comp["workspace_id"],
                "revision_number": new_rev_no,
                "knowledge_as_of": original_cutoff,
                "created_by": actor,
                "created_at": new_payload["created_at"],
                "selected_disambiguation": {"query": query, "selected_cik": selected_cik.strip().zfill(10)},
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
