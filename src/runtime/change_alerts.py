"""M8.2 Idempotent change alerts: new earnings filings, KPI threshold crossings, and published-value revisions."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.ingestion.sec_corpus import SourceCache
from src.retrieval.canonical_json import canonical_json_bytes


_THRESHOLD_OPS = {
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}


def _alert_id(
    *,
    trigger_type: str,
    cik: str,
    metric_id: str | None,
    period: str | None,
    source_accession: str,
    current_value: str | None,
) -> str:
    """Deterministic logical-event idempotency key so replaying an event creates exactly one visible alert."""
    raw = canonical_json_bytes({
        "trigger_type": trigger_type,
        "cik": cik,
        "metric_id": metric_id,
        "period": period,
        "source_accession": source_accession,
        "current_value": current_value,
    })
    return f"alert-{hashlib.sha256(raw).hexdigest()[:16]}"


class ChangeAlertStore:
    """Atomic, idempotent alert store with revision linking across duplicate deliveries."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / "alerts.json"
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"schema": "filingscope-alerts-v1", "alerts": {}}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"schema": "filingscope-alerts-v1", "alerts": {}}

    def _save(self, store: dict[str, Any]) -> None:
        SourceCache._atomic_write(self.path, canonical_json_bytes(store))

    def list_alerts(self, *, cik: str | None = None, visible_only: bool = True) -> list[dict[str, Any]]:
        store = self._load()
        rows = list(store.get("alerts", {}).values())
        if cik is not None:
            rows = [r for r in rows if r.get("cik") == cik]
        if visible_only:
            rows = [r for r in rows if r.get("visible", True)]
        return sorted(rows, key=lambda r: (str(r.get("created_at", "")), str(r.get("alert_id", ""))), reverse=True)

    def record_alert(
        self,
        *,
        trigger_type: str,
        cik: str,
        ticker: str | None,
        company: str | None,
        metric_id: str | None,
        period: str | None,
        previous_value: str | None,
        current_value: str | None,
        source_accession: str,
        official_url: str | None,
        content_sha256: str | None,
        reason: str,
        linked_revision_of: str | None = None,
        now: datetime | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Record a logical alert idempotently. Returns (alert_record, is_new).

        Replaying the exact same logical event increments `delivery_count` without creating
        a second visible alert. A correction to an earlier alert links `linked_revision_of`.
        """
        ts = (now or datetime.now(UTC)).isoformat()
        aid = _alert_id(
            trigger_type=trigger_type,
            cik=cik,
            metric_id=metric_id,
            period=period,
            source_accession=source_accession,
            current_value=current_value,
        )
        with self._lock:
            store = self._load()
            alerts: dict[str, dict[str, Any]] = store.setdefault("alerts", {})

            if aid in alerts:
                existing = alerts[aid]
                existing["delivery_count"] = int(existing.get("delivery_count", 1)) + 1
                existing["last_seen_at"] = ts
                self._save(store)
                return existing, False

            # Auto-link prior revision if an alert for the same (trigger_type, cik, metric_id, period)
            # already existed with a different value or accession!
            auto_linked = linked_revision_of
            if auto_linked is None and trigger_type in {"published_value_changed", "kpi_threshold_crossed"}:
                priors = [
                    a for a in alerts.values()
                    if a.get("trigger_type") == trigger_type
                    and a.get("cik") == cik
                    and a.get("metric_id") == metric_id
                    and a.get("period") == period
                    and a.get("alert_id") != aid
                ]
                if priors:
                    priors.sort(key=lambda a: str(a.get("created_at", "")))
                    auto_linked = str(priors[-1]["alert_id"])

            rec = {
                "alert_id": aid,
                "trigger_type": trigger_type,
                "cik": cik,
                "ticker": ticker,
                "company": company,
                "metric_id": metric_id,
                "period": period,
                "previous_value": previous_value,
                "current_value": current_value,
                "source_accession": source_accession,
                "official_url": official_url,
                "content_sha256": content_sha256,
                "reason": reason,
                "linked_revision_of": auto_linked,
                "visible": True,
                "delivery_count": 1,
                "created_at": ts,
                "last_seen_at": ts,
            }
            alerts[aid] = rec
            self._save(store)
            return rec, True

    def evaluate_filing_events(
        self,
        events: list[dict[str, Any]],
        *,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Trigger `new_earnings_filing` alerts for 8-K Item 2.02 and 10-Q/10-K filings (idempotently)."""
        emitted: list[dict[str, Any]] = []
        for ev in events:
            if ev.get("event_role") not in {"earnings_release_8k", "authoritative_periodic_filing"}:
                continue
            prev_acc = None
            if ev.get("event_role") == "authoritative_periodic_filing" and ev.get("linked_8k_accession"):
                prev_acc = str(ev["linked_8k_accession"])
            rec, _ = self.record_alert(
                trigger_type="new_earnings_filing",
                cik=str(ev["cik"]),
                ticker=ev.get("ticker"),
                company=ev.get("company"),
                metric_id=None,
                period=str(ev.get("reporting_period_end") or ev.get("report_date") or ""),
                previous_value=prev_acc,
                current_value=f"{ev.get('form')} ({ev.get('accession')})",
                source_accession=str(ev["accession"]),
                official_url=ev.get("official_url"),
                content_sha256=ev.get("content_sha256"),
                reason=f"New {ev.get('event_role')} filed on {ev.get('filing_date')}",
                now=now,
            )
            emitted.append(rec)
        return emitted

    def evaluate_kpi_thresholds(
        self,
        grid: dict[str, Any],
        rules: list[dict[str, Any]],
        *,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Trigger `kpi_threshold_crossed` alerts when a verified cell crosses an analyst rule.

        Rule format: {"cik": "0000858877" (optional), "metric_id": "operating_margin",
                      "operator": "<", "threshold": "0.20", "label": "Op margin below 20%"}
        """
        emitted: list[dict[str, Any]] = []
        src_by_id = {s["id"]: s for s in (grid.get("sources") or [])}
        for cell in grid.get("cells") or []:
            if cell.get("status") != "verified" or cell.get("value") is None:
                continue
            val = Decimal(str(cell["value"]))
            for rule in rules:
                if rule.get("cik") and rule["cik"] != cell.get("cik"):
                    continue
                if rule.get("metric_id") != cell.get("metric_id"):
                    continue
                op_fn = _THRESHOLD_OPS.get(str(rule.get("operator", "")))
                if op_fn is None:
                    continue
                thresh = Decimal(str(rule["threshold"]))
                if not op_fn(val, thresh):
                    continue
                sids = cell.get("source_ids") or []
                src = src_by_id.get(sids[0], {}) if sids else {}
                acc = (cell.get("operand_accessions") or [src.get("accession") or "unknown"])[0]
                rec, _ = self.record_alert(
                    trigger_type="kpi_threshold_crossed",
                    cik=str(cell.get("cik") or ""),
                    ticker=cell.get("ticker"),
                    company=cell.get("company"),
                    metric_id=str(cell.get("metric_id")),
                    period=str(cell.get("fiscal_period") or ""),
                    previous_value=f"threshold {rule['operator']} {rule['threshold']}",
                    current_value=str(cell.get("display_value") or cell.get("value")),
                    source_accession=str(acc),
                    official_url=src.get("url"),
                    content_sha256=src.get("content_sha256"),
                    reason=str(rule.get("label") or f"{cell.get('metric_id')} crossed {rule['operator']} {rule['threshold']}"),
                    now=now,
                )
                emitted.append(rec)
        return emitted

    def evaluate_published_value_changes(
        self,
        previous_grid: dict[str, Any],
        current_grid: dict[str, Any],
        *,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Trigger `published_value_changed` alerts when a previously published (cik, metric, period) value changes."""
        emitted: list[dict[str, Any]] = []
        prev_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
        for c in previous_grid.get("cells") or []:
            if c.get("status") == "verified" and c.get("cik") and c.get("metric_id") and c.get("fiscal_period"):
                prev_by_key[(str(c["cik"]), str(c["metric_id"]), str(c["fiscal_period"]))] = c

        src_by_id = {s["id"]: s for s in (current_grid.get("sources") or [])}
        for c in current_grid.get("cells") or []:
            if c.get("status") != "verified" or not (c.get("cik") and c.get("metric_id") and c.get("fiscal_period")):
                continue
            key = (str(c["cik"]), str(c["metric_id"]), str(c["fiscal_period"]))
            prev = prev_by_key.get(key)
            if prev is None:
                continue
            if str(prev.get("value")) == str(c.get("value")):
                continue
            sids = c.get("source_ids") or []
            src = src_by_id.get(sids[0], {}) if sids else {}
            acc = (c.get("operand_accessions") or [src.get("accession") or "unknown"])[0]
            rev_reason = (c.get("revision_info") or {}).get("reason") or "Previously published value changed"
            rec, _ = self.record_alert(
                trigger_type="published_value_changed",
                cik=str(c["cik"]),
                ticker=c.get("ticker"),
                company=c.get("company"),
                metric_id=str(c["metric_id"]),
                period=str(c["fiscal_period"]),
                previous_value=str(prev.get("display_value") or prev.get("value")),
                current_value=str(c.get("display_value") or c.get("value")),
                source_accession=str(acc),
                official_url=src.get("url"),
                content_sha256=src.get("content_sha256"),
                reason=str(rev_reason),
                now=now,
            )
            emitted.append(rec)
        return emitted
