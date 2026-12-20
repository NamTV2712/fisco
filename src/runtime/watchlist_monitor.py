"""M8 Watchlists, deduplicated 15-minute SEC filing monitor, and dual-event (8-K + 10-Q) reporting period tracking."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from src.ingestion.company_facts import normalize_cik
from src.ingestion.sec_client import EdgarNotFoundError, FilingMetadata, IssuerMatch, ReservedIssuerError
from src.ingestion.sec_corpus import FORMS, SourceCache, discover_filings
from src.ingestion.sec_html_live import parse_filing_html
from src.retrieval.canonical_json import canonical_json_bytes

DEFAULT_POLL_INTERVAL_SECONDS = 15 * 60  # 15 minutes


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    return now if now.tzinfo is not None else now.replace(tzinfo=UTC)


def _classify_event_role(filing: FilingMetadata) -> tuple[str, bool]:
    """Return (event_role, is_preliminary) for a SEC filing."""
    base_form = filing.form_type.removesuffix("/A")
    if base_form in {"10-K", "10-Q"}:
        return "authoritative_periodic_filing", False
    if base_form == "8-K":
        if "2.02" in set(filing.items):
            return "earnings_release_8k", True
        return "current_report_8k", False
    return "other_filing", False


def _link_dual_source_events(
    events: list[dict[str, Any]], *, require_disclosed_period: bool = False,
) -> list[dict[str, Any]]:
    """Link 8-K Item 2.02 earnings releases and subsequent 10-Q/10-K filings for the same reporting period.

    Preserves BOTH filings as distinct source events under the same `reporting_period_key`
    (e.g. Cisco Nov 12, 2026 8-K `0000858877-26-000170` + Nov 17, 2026 10-Q `0000858877-26-000185`
    for period ended `2026-10-24`).
    """
    by_cik: dict[str, list[dict[str, Any]]] = {}
    for ev in events:
        by_cik.setdefault(str(ev["cik"]), []).append(ev)

    period_groups: list[dict[str, Any]] = []
    for cik, cik_events in sorted(by_cik.items()):
        periodic = [e for e in cik_events if e["event_role"] == "authoritative_periodic_filing"]
        earnings_8ks = [e for e in cik_events if e["event_role"] == "earnings_release_8k"]

        # Map each periodic filing's report_date -> periodic event(s)
        groups_by_period: dict[str, list[dict[str, Any]]] = {}
        for pev in periodic:
            rdate = str(pev["report_date"])
            pev["reporting_period_end"] = rdate
            pev["reporting_period_key"] = f"{cik}:{rdate}"
            groups_by_period.setdefault(rdate, []).append(pev)

        # Link each 8-K Item 2.02 earnings release to the matching periodic filing whose
        # report_date precedes (or equals) the 8-K filing_date and whose filing_date is
        # within [-5, +30] days of the 8-K filing_date (typical 1-14 day 8-K -> 10-Q window).
        for e8 in earnings_8ks:
            e8_filed = date.fromisoformat(str(e8["filing_date"]))
            disclosed = e8.get("disclosed_period_end")
            e8.pop("linked_periodic_accession", None)
            e8.pop("superseded_by_accession", None)
            e8.pop("possible_periodic_accession", None)
            matched_rdate: str | None = None
            matched_periodic: dict[str, Any] | None = None
            best_gap = 999
            for pev in periodic:
                p_report = date.fromisoformat(str(pev["report_date"]))
                p_filed = date.fromisoformat(str(pev["filing_date"]))
                if disclosed and p_report.isoformat() != disclosed:
                    continue
                if p_report <= e8_filed and -5 <= (p_filed - e8_filed).days <= 30:
                    gap = abs((p_filed - e8_filed).days)
                    if gap < best_gap:
                        best_gap = gap
                        matched_rdate = str(pev["report_date"])
                        matched_periodic = pev
            if require_disclosed_period and not disclosed and matched_periodic is not None:
                e8["possible_periodic_accession"] = matched_periodic["accession"]
            if matched_rdate is not None and matched_periodic is not None and (disclosed or not require_disclosed_period):
                e8["reporting_period_end"] = matched_rdate
                e8["reporting_period_key"] = f"{cik}:{matched_rdate}"
                e8["linked_periodic_accession"] = matched_periodic["accession"]
                e8["superseded_by_accession"] = matched_periodic["accession"]
                groups_by_period.setdefault(matched_rdate, []).append(e8)
            else:
                rdate = str(disclosed or e8["report_date"] or e8["filing_date"])
                e8["reporting_period_end"] = rdate
                # A coincidental event date is insufficient to create a confirmed period group.
                key = f"{rdate}:pending:{e8['accession']}" if require_disclosed_period and not disclosed else rdate
                e8["reporting_period_key"] = f"{cik}:{key}"
                e8.setdefault("linked_periodic_accession", None)
                e8.setdefault("superseded_by_accession", None)
                groups_by_period.setdefault(key, []).append(e8)

        for rdate, grp_events in sorted(groups_by_period.items(), reverse=True):
            ordered = sorted(grp_events, key=lambda x: (str(x["filing_date"]), str(x["acceptance_time"]), str(x["accession"])))
            roles = [e["event_role"] for e in ordered]
            period_groups.append({
                "reporting_period_key": f"{cik}:{rdate}",
                "cik": cik,
                "ticker": ordered[0].get("ticker"),
                "company": ordered[0].get("company"),
                "reporting_period_end": ordered[0]["reporting_period_end"],
                "has_earnings_8k": "earnings_release_8k" in roles,
                "has_periodic_filing": "authoritative_periodic_filing" in roles,
                "dual_source_period": ("earnings_release_8k" in roles and "authoritative_periodic_filing" in roles),
                "source_event_count": len(ordered),
                "events": ordered,
            })
    return period_groups


_EARNINGS_PERIOD = re.compile(
    r"\b(?:quarter|fiscal year|(?:three|six|nine|twelve|3|6|9|12)\s+months)\s+(?:ended|ending)\s+"
    r"([A-Za-z]+\s+\d{1,2},\s+\d{4})\b", re.I,
)


def _earnings_period_evidence(
    service: Any, filing: FilingMetadata, document: bytes, official_url: str,
) -> dict[str, str] | None:
    """Read an explicit period from the registered filing's earnings exhibit."""
    soup = parse_filing_html(document)
    base = urlsplit(official_url)
    directory = base.path.rsplit("/", 1)[0]
    for anchor in soup.find_all("a", href=True):
        label = anchor.get_text(" ", strip=True)
        row = anchor.find_parent("tr")
        row_text = row.get_text(" ", strip=True) if row else label
        if not re.search(r"\b99\.1\b", row_text) or not re.search(r"press release|earnings", row_text, re.I):
            continue
        address = urlsplit(urljoin(official_url, str(anchor["href"])))
        if address.scheme != "https" or address.netloc != base.netloc:
            continue
        if address.path.rsplit("/", 1)[0] != directory:
            continue
        document_name = address.path.rsplit("/", 1)[-1]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.html?", document_name):
            continue
        try:
            exhibit, receipt, url = service._acquire_filing_document(filing, document_name=document_name)
        except (EdgarNotFoundError, FileNotFoundError):
            continue
        exhibit_soup = parse_filing_html(exhibit)
        # The filing's exhibit description or the exhibit's opening press-release text supplies scope.
        for raw in (row_text, exhibit_soup.get_text(" ", strip=True)[:24000]):
            text = " ".join(raw.split())
            dates = {}
            for match in _EARNINGS_PERIOD.finditer(text):
                try:
                    reported = datetime.strptime(match[1], "%B %d, %Y").date()
                except ValueError:
                    continue
                days = (date.fromisoformat(filing.filing_date) - reported).days
                if 0 <= days <= 125:
                    dates[reported.isoformat()] = match[0]
            if len(dates) == 1:
                period_end, quote = next(iter(dates.items()))
                return {
                    "period_end": period_end, "official_url": url, "content_sha256": receipt["sha256"],
                    "quoted_span": quote,
                }
        return None
    return None


class WatchlistMonitor:
    """Atomic peer-group watchlists and deduplicated 15-minute SEC filing monitor."""

    def __init__(
        self,
        service: Any,
        *,
        poll_interval_seconds: int = DEFAULT_POLL_INTERVAL_SECONDS,
        require_disclosed_period: bool = False,
    ):
        self.service = service
        self.poll_interval_seconds = poll_interval_seconds
        self.require_disclosed_period = require_disclosed_period
        self.root: Path = Path(service.root)
        self.watchlists_path = self.root / "watchlists.json"
        self.events_path = self.root / "filing_events.json"

    def _load_json(self, path: Path, default: dict[str, Any]) -> dict[str, Any]:
        if not path.is_file():
            return dict(default)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return dict(default)

    def _save_json(self, path: Path, payload: dict[str, Any]) -> None:
        SourceCache._atomic_write(path, canonical_json_bytes(payload))

    def save_watchlist(
        self,
        name: str,
        issuers: list[str] | tuple[str, ...],
        *,
        watchlist_id: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Save a peer-group watchlist normalized by 10-digit CIK (enforcing PFGC reservation guard)."""
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValueError("Watchlist name must be non-empty")
        if not issuers:
            raise ValueError("Watchlist must contain at least one issuer ticker or CIK")

        resolved: dict[str, dict[str, Any]] = {}
        for query in issuers:
            res = self.service.resolve_issuer(str(query), force_revalidate=False)
            if res.status == "reserved":
                raise ReservedIssuerError(
                    f"Reserved issuer '{query}' cannot be added to a watchlist",
                    reason_code=res.reason_code or "pfgc_reserved_for_independent_acceptance",
                )
            if res.status != "resolved" or res.match is None:
                raise ValueError(f"Could not uniquely resolve watchlist issuer '{query}' ({res.status})")
            m: IssuerMatch = res.match
            norm_cik = normalize_cik(m.cik)
            resolved[norm_cik] = {
                "cik": norm_cik,
                "ticker": m.ticker,
                "company": m.title,
            }

        ciks = sorted(resolved.keys())
        wid = watchlist_id or f"wl-{hashlib.sha256(cleaned_name.casefold().encode('utf-8')).hexdigest()[:10]}"
        ts = _utc_now(now).isoformat()

        store = self._load_json(self.watchlists_path, {"schema": "filingscope-watchlists-v1", "watchlists": {}})
        existing = store["watchlists"].get(wid)
        record = {
            "watchlist_id": wid,
            "name": cleaned_name,
            "ciks": ciks,
            "issuers": [resolved[c] for c in ciks],
            "poll_interval_seconds": self.poll_interval_seconds,
            "created_at": existing["created_at"] if existing else ts,
            "updated_at": ts,
        }
        store["watchlists"][wid] = record
        self._save_json(self.watchlists_path, store)
        return record

    def list_watchlists(self) -> list[dict[str, Any]]:
        store = self._load_json(self.watchlists_path, {"schema": "filingscope-watchlists-v1", "watchlists": {}})
        return sorted(store.get("watchlists", {}).values(), key=lambda w: str(w.get("name", "")))

    def get_watchlist(self, watchlist_id: str) -> dict[str, Any] | None:
        store = self._load_json(self.watchlists_path, {"schema": "filingscope-watchlists-v1", "watchlists": {}})
        return store.get("watchlists", {}).get(watchlist_id)

    def delete_watchlist(self, watchlist_id: str) -> bool:
        store = self._load_json(self.watchlists_path, {"schema": "filingscope-watchlists-v1", "watchlists": {}})
        if watchlist_id not in store.get("watchlists", {}):
            return False
        del store["watchlists"][watchlist_id]
        self._save_json(self.watchlists_path, store)
        return True

    def poll_watchlists(
        self,
        *,
        knowledge_as_of: date | str | None = None,
        now: datetime | None = None,
        force: bool = False,
        max_filings_per_issuer: int = 8,
    ) -> dict[str, Any]:
        """Poll all watched issuers on a deduplicated 15-minute cadence and track 4-timestamp filing lifecycles."""
        from src.runtime.live_sec import parse_cutoff_date

        poll_dt = _utc_now(now)
        cutoff = parse_cutoff_date(knowledge_as_of)
        watchlists = self.list_watchlists()

        # Deduplicate overlapping watchlists by normalized 10-digit CIK!
        issuer_by_cik: dict[str, dict[str, Any]] = {}
        watchlists_by_cik: dict[str, list[str]] = {}
        for wl in watchlists:
            wid = str(wl["watchlist_id"])
            for iss in wl.get("issuers") or []:
                cik = normalize_cik(iss["cik"])
                issuer_by_cik.setdefault(cik, iss)
                watchlists_by_cik.setdefault(cik, []).append(wid)

        state = self._load_json(
            self.events_path,
            {"schema": "filingscope-filing-events-v1", "last_polled_by_cik": {}, "events": {}},
        )
        last_polled: dict[str, str] = state.setdefault("last_polled_by_cik", {})
        events_store: dict[str, dict[str, Any]] = state.setdefault("events", {})

        checked_ciks: list[str] = []
        skipped_ciks: list[str] = []
        newly_observed_accessions: list[str] = []

        for cik in sorted(issuer_by_cik.keys()):
            prev_ts_str = last_polled.get(cik)
            if not force and prev_ts_str:
                try:
                    prev_dt = datetime.fromisoformat(prev_ts_str)
                    if prev_dt.tzinfo is None:
                        prev_dt = prev_dt.replace(tzinfo=UTC)
                    if (poll_dt - prev_dt) < timedelta(seconds=self.poll_interval_seconds):
                        skipped_ciks.append(cik)
                        continue
                except ValueError:
                    pass

            iss_info = issuer_by_cik[cik]
            cik_int = int(cik)
            ticker = str(iss_info["ticker"])
            company = str(iss_info["company"])

            sub_payload, sub_rec, hist_tables, _ = self.service._load_submissions(
                cik_int,
                force_revalidate=(self.service.client is not None),
                knowledge_as_of=cutoff,
            )
            discovered = discover_filings(
                sub_payload,
                cik=cik_int,
                ticker=ticker,
                cutoff=cutoff,
                forms=FORMS,
                historical_tables=hist_tables,
            )[:max_filings_per_issuer]

            checked_ciks.append(cik)
            last_polled[cik] = poll_dt.isoformat()

            issuer_match = IssuerMatch(cik=cik_int, ticker=ticker, title=company)
            acquired_for_snapshot: list[dict[str, Any]] = []
            touched_events: list[dict[str, Any]] = []

            for f in discovered:
                acc = f.accession_number
                role, is_prelim = _classify_event_role(f)
                existing_ev = events_store.get(acc)
                first_obs = existing_ev["first_observed_at"] if existing_ev else poll_dt.isoformat()
                if existing_ev is None:
                    newly_observed_accessions.append(acc)

                # Acquire official filing bytes & verify SHA-256 (content-addressed cache dedupes repeat reads)
                document, doc_rec, official_url = self.service._acquire_filing_document(f)
                period_evidence = existing_ev.get("period_evidence") if existing_ev else None
                if self.require_disclosed_period and role == "earnings_release_8k" and not period_evidence:
                    period_evidence = _earnings_period_evidence(self.service, f, document, official_url)
                ingested_at = (
                    existing_ev["ingestion_completed_at"]
                    if existing_ev and existing_ev.get("content_sha256") == doc_rec["sha256"]
                    else _utc_now(now).isoformat()
                )
                acquired_for_snapshot.append({
                    "accession": acc,
                    "form": f.form_type,
                    "filing_date": f.filing_date,
                    "report_date": f.report_date,
                    "document": f.primary_document,
                    "official_url": official_url,
                    "content_sha256": doc_rec["sha256"],
                })
                ev = {
                    "accession": acc,
                    "cik": cik,
                    "ticker": ticker,
                    "company": company,
                    "form": f.form_type,
                    "items": list(f.items),
                    "filing_date": f.filing_date,
                    "report_date": f.report_date,
                    "official_url": official_url,
                    "content_sha256": doc_rec["sha256"],
                    "event_role": role,
                    "is_preliminary": is_prelim,
                    "watchlist_ids": sorted(watchlists_by_cik[cik]),
                    # Four required M8 lifecycle timestamps:
                    "acceptance_time": f.acceptance_datetime,
                    "disclosed_period_end": period_evidence["period_end"] if period_evidence else None,
                    "period_evidence": period_evidence,
                    "first_observed_at": first_obs,
                    "ingestion_completed_at": ingested_at,
                    "published_at": existing_ev["published_at"] if existing_ev else None,
                }
                events_store[acc] = ev
                touched_events.append(ev)

            if acquired_for_snapshot:
                snap = self.service.publish_snapshot(
                    issuer=issuer_match,
                    knowledge_as_of=cutoff,
                    checked_at=sub_rec.get("checked_at") or poll_dt.isoformat(),
                    filings=acquired_for_snapshot,
                    submissions_record={k: v for k, v in sub_rec.items() if k not in {"cache_event", "network_fetched"}},
                )
                pub_ts = _utc_now(now).isoformat()
                for ev in touched_events:
                    if not ev.get("published_at"):
                        ev["published_at"] = pub_ts
                    ev["snapshot_id"] = snap["snapshot_id"]

        # Link 8-K earnings releases and subsequent 10-Q/10-K filings for the same reporting period.
        all_events = list(events_store.values())
        period_groups = _link_dual_source_events(all_events, require_disclosed_period=self.require_disclosed_period)
        self._save_json(self.events_path, state)

        return {
            "schema": "filingscope-watchlist-poll-v1",
            "polled_at": poll_dt.isoformat(),
            "knowledge_as_of": cutoff.isoformat(),
            "poll_interval_seconds": self.poll_interval_seconds,
            "watchlist_count": len(watchlists),
            "unique_ciks_total": len(issuer_by_cik),
            "checked_ciks": checked_ciks,
            "skipped_due_to_interval_ciks": skipped_ciks,
            "newly_observed_accessions": sorted(newly_observed_accessions),
            "period_groups": period_groups,
        }

    def build_evidence_brief(self, watchlist_id: str) -> dict[str, Any]:
        """Produce an evidence-backed filing-change brief for one saved watchlist."""
        wl = self.get_watchlist(watchlist_id)
        if wl is None:
            raise KeyError(f"Unknown watchlist_id: {watchlist_id}")
        target_ciks = set(wl.get("ciks") or [])
        state = self._load_json(self.events_path, {"events": {}})
        matching_events = [
            ev for ev in state.get("events", {}).values() if ev.get("cik") in target_ciks
        ]
        period_groups = _link_dual_source_events(
            matching_events, require_disclosed_period=self.require_disclosed_period,
        )
        brief_lines: list[str] = [f"# Watchlist Brief: {wl['name']} ({len(target_ciks)} issuer(s))"]
        for grp in period_groups:
            dual_tag = " [8-K Earnings + 10-Q Linked]" if grp["dual_source_period"] else ""
            brief_lines.append(
                f"## {grp['company']} ({grp['ticker']}) — Period ending {grp['reporting_period_end']}{dual_tag}"
            )
            for ev in grp["events"]:
                brief_lines.append(
                    f"- {ev['form']} ({ev['event_role']}) filed {ev['filing_date']} | "
                    f"accession `{ev['accession']}` | accepted `{ev['acceptance_time']}` | "
                    f"sha256 `{ev['content_sha256'][:23]}...` | {ev['official_url']}"
                )
        return {
            "schema": "filingscope-watchlist-brief-v1",
            "watchlist_id": watchlist_id,
            "watchlist_name": wl["name"],
            "ciks": sorted(target_ciks),
            "period_groups": period_groups,
            "brief_markdown": "\n".join(brief_lines),
        }
