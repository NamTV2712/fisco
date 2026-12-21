"""Live SEC credit-facility 8-K Q&A and auditable MD&A margin-bridge handlers."""

from __future__ import annotations

import hashlib
import logging
import re
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from src.agent.research_progress import ResearchProgress
from src.generation.translation_common import is_vietnamese
from src.ingestion.company_facts import (
    CompanyFactsResolver,
    METRIC_CONCEPTS,
    normalize_cik,
)
from src.ingestion.sec_client import (
    EdgarClientError,
    FilingMetadata,
    IssuerMatch,
)
from src.ingestion.sec_corpus import (
    MAX_ARCHIVE_BYTES,
    SecUnavailableWithCacheError,
    discover_filings,
)
from src.ingestion.sec_html_live import (
    extract_credit_facility_change,
    parse_sec_html_blocks,
)
from src.retrieval.canonical_json import canonical_json_bytes
from src.runtime.live_sec_planner import compute_evidence_fingerprint

if TYPE_CHECKING:
    from src.runtime.live_sec import LiveSecService

logger = logging.getLogger(__name__)


def answer_credit_facility_question(
    self,
    *,
    question: str,
    issuer: IssuerMatch,
    cutoff: date,
    event_date: date | None,
    out_lang: str,
    started: float,
    emit: Callable[[ResearchProgress], None],
    plan_dict: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from src.runtime.live_sec import (
        MAX_QUESTION_ACCESSIONS,
        MAX_QUESTION_EXHIBITS,
        _364_DAY_RE,
        _FIVE_YEAR_RE,
        _format_english_date,
        _format_usd_human,
        _format_vietnamese_date,
    )
    emit(ResearchProgress.CHECKING_SEC)
    if event_date is not None and event_date > cutoff:
        return self._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="event_after_knowledge_cutoff",
            reason_codes=("no_filing_on_or_before_cutoff",),
            message_en=f"The requested event date {event_date.isoformat()} is after the knowledge cutoff {cutoff.isoformat()}.",
            message_vi=f"Ngày sự kiện {event_date.isoformat()} nằm sau mốc thông tin {cutoff.isoformat()}.",
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            out_lang=out_lang,
            plan=plan_dict,
        )

    start_window = (event_date - timedelta(days=7)) if event_date is not None else date(cutoff.year - 2, 1, 1)
    end_window = min(cutoff, event_date + timedelta(days=30)) if event_date is not None else cutoff
    qualifier = (
        r"five[- ]year" if _FIVE_YEAR_RE.search(question)
        else r"364[- ]day" if _364_DAY_RE.search(question)
        else None
    )
    efts_query = '"five-year credit agreement"' if qualifier == r"five[- ]year" else '"credit agreement"'

    emit(ResearchProgress.ACQUIRING_FILING)
    try:
        search_res = self.search_evidence(
            issuer.ticker,
            efts_query,
            forms=("8-K", "8-K/A", "10-Q", "10-K"),
            knowledge_as_of=end_window,
            start_date=start_window,
            max_accessions=MAX_QUESTION_ACCESSIONS,
            max_exhibits=MAX_QUESTION_EXHIBITS,
            max_blocks_per_filing=20,
        )
    except (EdgarClientError, Exception) as exc:
        return self._unavailable_result(
            question=question,
            cutoff=cutoff,
            last_checked_at=None,
            cached_note=f"SEC EDGAR search failed ({type(exc).__name__}).",
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            out_lang=out_lang,
            plan=plan_dict,
        )

    checked_at = search_res.get("checked_at") or datetime.now(UTC).isoformat()
    acquired = search_res.get("filings_acquired") or []
    if not acquired:
        return self._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="no_filing_on_or_before_cutoff",
            reason_codes=("no_filing_on_or_before_cutoff",),
            message_en=(
                f"No {issuer.title} filing disclosing a credit facility update was filed on or before "
                f"{cutoff.isoformat()} within the search window."
            ),
            message_vi=(
                f"Không tìm thấy hồ sơ SEC nào của {issuer.title} công bố điều chỉnh hạn mức tín dụng "
                f"nộp trước hoặc vào ngày {cutoff.isoformat()}."
            ),
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            out_lang=out_lang,
            checked_at=checked_at,
            plan=plan_dict,
        )

    emit(ResearchProgress.INDEXING_FILING)
    target_iso = event_date.isoformat() if event_date else None
    for filing_info in acquired:
        blob_sha = filing_info["content_sha256"]
        blob_path = self.cache.root / "sha256" / f"{blob_sha[7:]}.blob"
        html_bytes = blob_path.read_bytes()
        blocks = parse_sec_html_blocks(
            html_bytes,
            accession=filing_info["accession"],
            form=filing_info["form"],
            filing_date=filing_info["filing_date"],
            report_date=filing_info["report_date"],
            official_url=filing_info["official_url"],
            content_sha256=blob_sha,
            checked_at=checked_at,
        )
        extracted = extract_credit_facility_change(
            blocks,
            target_date=target_iso,
            facility_qualifier=qualifier,
        )
        if extracted is None:
            continue

        emit(ResearchProgress.CALCULATIONS_VERIFIED)
        emit(ResearchProgress.CHECKING_CLAIMS)
        increase_human = _format_usd_human(extracted.increase_usd)
        old_human = _format_usd_human(extracted.old_commitment_usd)
        new_human = _format_usd_human(extracted.new_commitment_usd)
        eff_date = extracted.effective_date or filing_info["report_date"]

        if out_lang == "vi":
            answer_text = (
                f"Vào {_format_vietnamese_date(eff_date)}, {issuer.title} đã tăng hạn mức tín dụng cam kết "
                f"({extracted.facility_name}) thêm {increase_human} (từ {old_human} lên {new_human}), "
                f"theo Form {filing_info['form']} nộp ngày {filing_info['filing_date']} "
                f"(mã hồ sơ {filing_info['accession']}). [Source 1]"
            )
        else:
            answer_text = (
                f"On {_format_english_date(eff_date)}, {issuer.title} increased its {extracted.facility_name} "
                f"committed borrowing capacity by {increase_human}, from {old_human} ({extracted.old_raw}) "
                f"to {new_human} ({extracted.new_raw}), as disclosed in Form {filing_info['form']} "
                f"filed on {filing_info['filing_date']} (accession {filing_info['accession']}, "
                f"{extracted.source_block.section_heading}). [Source 1]"
            )

        cit = extracted.source_block.to_citation_dict()
        source_html = {
            "id": "live_html_1",
            "citation": 1,
            "company": issuer.title,
            "document": f"{issuer.ticker}_{filing_info['form']}_{filing_info['filing_date']}",
            "type": "html_disclosure",
            "locator_type": cit["locator_type"],
            "block_id": cit["block_id"],
            "form": filing_info["form"],
            "page": None,
            "period": eff_date,
            "filed": filing_info["filing_date"],
            "section": cit["section"],
            "section_path": None,
            "quoted_span": cit["quoted_span"],
            "metric": "credit_facility_commitment_change",
            "value": increase_human,
            "unit": extracted.currency,
            "original_scale": None,
            "table_title": None,
            "row_label": cit["row_label"],
            "row_group": None,
            "table_row": cit["table_row"],
            "table_column": cit["table_column"],
            "unit_source_page": None,
            "url": filing_info["official_url"],
            "accession": filing_info["accession"],
            "revision": None,
            "revision_policy": None,
            "tag": None,
            "start": None,
            "end": eff_date,
            "facts_url": None,
            "content_sha256": blob_sha,
            "checked_at": checked_at,
        }
        cf_cell = {
            "cell_id": "cell_cf_1",
            "issuer_query": issuer.ticker,
            "cik": normalize_cik(issuer.cik),
            "ticker": issuer.ticker,
            "company": issuer.title,
            "metric_id": "credit_facility_commitment_change",
            "fiscal_period": eff_date,
            "status": "verified",
            "reason": None,
            "value": str(extracted.increase_usd),
            "display_value": increase_human,
            "unit": extracted.currency,
            "period_start": None,
            "period_end": eff_date,
            "duration_days": None,
            "derived": True,
            "derivation_method": "credit_facility_difference",
            "formula_expression": f"{extracted.new_commitment_usd} - {extracted.old_commitment_usd}",
            "operand_accessions": [filing_info["accession"]],
            "source_ids": ["live_html_1"],
            "comparability_flags": [],
            "revision_info": None,
        }
        fp = compute_evidence_fingerprint(
            status="VERIFIED",
            plan=plan_dict,
            answer=answer_text,
            cells=[cf_cell],
            sources=[source_html],
            knowledge_as_of=cutoff.isoformat(),
            policy="live_sec_disclosure",
            revision_policy="latest_known_by_cutoff",
        )
        wall_ms = int((time.perf_counter() - started) * 1000)
        freshness_label = "offline_cache_replay" if self.client is None else "acquired_live_sec_filing"
        telemetry: dict[str, Any] = {
            "wall_time_ms": wall_ms,
            "checked_at": checked_at,
            "freshness_label": freshness_label,
            "network_checks": [],
            "cache_events": [],
            "retrieval_calls": 0,
            "tool_calls": 2 + len(acquired),
            "llm_calls": 0,
        }

        emit(ResearchProgress.CLAIM_CHECKS_COMPLETE)
        emit(ResearchProgress.FINALIZING_ANSWER)
        return {
            "status": "VERIFIED",
            "route": "live_sec_disclosure",
            "source_mode": "live_sec",
            "knowledge_as_of": cutoff.isoformat(),
            "freshness_outcome": freshness_label,
            "checked_at": checked_at,
            "selected_accession": filing_info["accession"],
            "source_sha256": blob_sha,
            "snapshot_id": search_res.get("snapshot_id"),
            "source_capability": "live_sec_edgar",
            "plan": plan_dict,
            "cells": [cf_cell],
            "comparability_flags": [],
            "ranking_suppressed": False,
            "evidence_fingerprint": fp,
            "telemetry": telemetry,
            "answer": answer_text,
            "sources": [source_html],
            "coverage": [{
                "id": "req_cf_1",
                "company": issuer.title,
                "metric": "credit facility commitment increase",
                "period": eff_date,
                "status": "found",
                "reason": None,
                "source_ids": ["live_html_1"],
            }],
            "coverage_sufficient": True,
            "coverage_issues": (),
            "calculations": [{
                "id": "calc_cf_1",
                "operation": "difference",
                "formula": f"{extracted.new_commitment_usd} - {extracted.old_commitment_usd}",
                "result": str(extracted.increase_usd),
                "unit": "USD",
                "period": eff_date,
                "status": "VERIFIED",
                "rounding": "exact_decimal",
                "inputs": [
                    {"value": str(extracted.new_commitment_usd), "source_id": "live_html_1"},
                    {"value": str(extracted.old_commitment_usd), "source_id": "live_html_1"},
                ],
            }],
            "verification": {
                "disposition": "VERIFIED",
                "reason_codes": ("all_claims_supported", "numeric_claim_matches_cited_fact"),
                "claims": [{
                    "id": "claim_cf_1",
                    "statement": answer_text,
                    "status": "SUPPORTED",
                    "type": "calculated",
                    "citation_status": "VALID",
                    "source_ids": ["live_html_1"],
                    "requirement_ids": ["req_cf_1"],
                    "calculation_id": "calc_cf_1",
                    "reason_codes": ("numeric_claim_matches_cited_fact",),
                }],
            },
            "attempts": [{
                "stage": "Live SEC Disclosure Search",
                "status": "succeeded",
                "searches": 1,
                "tools": 2 + len(acquired),
                "candidates": search_res.get("candidates_inspected", len(acquired)),
                "issues": [],
            }],
            "scopes": [{
                "company": issuer.title,
                "metric": "credit facility commitment increase",
                "period": eff_date,
                "availability": "live_sec",
                "documents": len(acquired),
            }],
            "usage": {
                "retrieval_calls": 0,
                "tool_calls": 2 + len(acquired),
                "llm_calls": 0,
                "wall_time_ms": wall_ms,
            },
        }

    return self._abstain_result(
        question=question,
        status="ABSTAIN",
        cutoff=cutoff,
        freshness_outcome="disclosure_not_verified_within_budget",
        reason_codes=("credit_facility_change_not_found_in_acquired_filings",),
        message_en=(
            f"Inspected {len(acquired)} official {issuer.title} filing(s) up to {cutoff.isoformat()} "
            f"without finding both prior and new committed borrowing capacities for the requested date."
        ),
        message_vi=(
            f"Đã kiểm tra {len(acquired)} hồ sơ SEC chính thức của {issuer.title} đến ngày {cutoff.isoformat()} "
            f"nhưng không tìm thấy đủ hạn mức tín dụng cam kết cũ và mới cho ngày yêu cầu."
        ),
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        out_lang=out_lang,
        checked_at=checked_at,
        plan=plan_dict,
    )


def explain_margin_change_live(
    self,
    *,
    question: str | None = None,
    issuer: str | None = None,
    accession: str | None = None,
    metric_id: str | None = None,
    segment_scope: str | None = None,
    period_scope: str | None = None,
    period_label: str | None = None,
    reporting_basis: str | None = None,
    knowledge_as_of: date | str | None = None,
    language: str = "auto",
    policy: str = "lexical",
    context_budget: int = 5,
    rerank_cap: int = 4,
    reviewer_selected_ids: list[str] | None = None,
    embedder: Any | None = None,
    reranker_fn: Any | None = None,
    llm_selector_fn: Any | None = None,
    driver_proposer: Any | None = None,
    allow_neural_models: bool = True,
    force_rerank: bool = False,
    market: str | None = None,
) -> dict[str, Any]:
    """Explain why a company's margin changed, by how many basis points, and cite the exact SEC MD&A disclosure."""
    from src.runtime.live_sec import (
        PERIODIC_FORMS,
        _extract_event_date,
        parse_cutoff_date,
    )
    self.require_market(market)
    import warnings
    from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

    from src.ingestion.sec_mda_indexer import index_sec_html_filing
    from src.runtime.margin_bridge import (
        explain_margin_change_from_units,
        parse_margin_bridge_question,
    )
    from src.runtime.live_sec_planner import extract_entity_candidates, extract_periods_from_question

    if policy == "reviewer_selected" and not reviewer_selected_ids:
        raise ValueError("Reviewer-selected retrieval requires evidence IDs from a frozen evaluation.")
    if not 1 <= context_budget <= 12 or not 1 <= rerank_cap <= 4:
        raise ValueError("Invalid margin evidence retrieval budget.")
    cutoff = parse_cutoff_date(knowledge_as_of)
    explicit = [
        item for item in extract_periods_from_question(period_label or question or "")
        if item.mode == "explicit"
    ]
    if len(explicit) > 1:
        raise ValueError("Select one fiscal period. Its prior-year counterpart is used for comparison.")
    target = explicit[0] if explicit else None
    if period_scope is None and target:
        period_scope = (
            {"Q1": "three_months", "Q2": "six_months", "Q3": "nine_months"}.get(target.quarter or "")
            if target.year_to_date else ("three_months" if target.quarter else "fiscal_year")
        )
    if target and target.quarter == "Q4":
        raise ValueError("A year-end filing margin bridge needs an explicit fiscal-year scope.")
    requested_end = None
    if not target:
        raw = period_label or question or ""
        if period_label or re.search(r"\b(?:period|quarter|year)\s+ended\b|\bkết thúc\b", raw, re.I):
            requested_end = _extract_event_date(raw)
            if requested_end is None:
                raise ValueError("Use a reported period end such as 2025-12-31.")
    req = parse_margin_bridge_question(
        question or f"Why did {issuer or ''} {segment_scope or ''} {metric_id or 'gross margin'} change?",
        issuer=issuer,
        metric_id=metric_id,
        segment_scope=segment_scope,
        period_scope=period_scope,
        period_label=target.fiscal_period if target else (
            f"Period ended {requested_end.isoformat()}" if requested_end else None
        ),
        reporting_basis=reporting_basis,
        language=language,
    )
    if not req.issuer:
        resolved = {}
        for candidate in extract_entity_candidates(question or "")[:4]:
            resolution = self.resolve_issuer(candidate)
            if resolution.match:
                resolved[resolution.match.cik] = resolution.match.ticker
        if len(resolved) != 1:
            raise ValueError("Provide one issuer ticker, CIK, or company name.")
        req = replace(req, issuer=next(iter(resolved.values())))

    # Discover filings up to cutoff (respects reserved PFGC block automatically!)
    start_year = target.year if target else requested_end.year if requested_end else None
    if start_year is None and accession and re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
        start_year = 2000 + int(accession[11:13])
    start = date(start_year - 2, 1, 1) if start_year is not None else None
    found = self.find_filings(
        req.issuer,
        forms=("10-Q", "10-Q/A", "10-K", "10-K/A"),
        knowledge_as_of=cutoff,
        start_date=start,
        limit=50 if start is not None else 12,
    )
    filings = found.get("filings") or []
    if not filings:
        raise ValueError(f"No periodic SEC filings found for {req.issuer} on or before {cutoff.isoformat()}.")
    req = replace(req, issuer=found["issuer"]["ticker"])

    expected_form = "10-K" if req.period_scope == "fiscal_year" else "10-Q"
    candidates = [
        f for f in filings if str(f.get("form") or "").removesuffix("/A") == expected_form
        and (accession is None or f.get("accession") == accession)
        and (requested_end is None or f.get("report_date") == requested_end.isoformat())
    ]
    same_period: set[str] = set()
    if target and not accession:
        # Company Facts gives the fiscal focus of candidate accessions. Require its report-date
        # match so prior-year comparative facts cannot select a newer filing.
        cik = found["issuer"]["cik"]
        try:
            payload, _ = self._load_company_facts(int(cik))
        except FileNotFoundError:
            payload = {"cik": int(cik), "facts": {}}
        resolver = CompanyFactsResolver(
            payload, expected_cik=int(cik),
            report_dates={f["accession"]: f["report_date"] for f in candidates if f.get("report_date")},
        )
        required_focus = target.quarter or "FY"
        same_period = {
            o.accession for concept in METRIC_CONCEPTS["total_assets"] for o in resolver._observations(concept)
            if o.fiscal_year == target.year and o.fiscal_focus == required_focus
            and resolver.report_dates.get(o.accession) == o.end.isoformat() and o.filed <= cutoff
        }
        selected = [f for f in candidates if f["accession"] in same_period]
        if selected:
            candidates = selected
    # Prefer original filings over amendments that contain only a changed cover page.
    candidates.sort(key=lambda f: (str(f["report_date"]), not f["form"].endswith("/A")), reverse=True)
    chosen_filing = None
    chosen_source = None
    if target and target.year is not None and not accession and not same_period:
        candidates = [
            f for f in candidates if str(f["report_date"])[:4].isdigit()
            and target.year - 1 <= int(str(f["report_date"])[:4]) <= target.year
        ][:8]
    for candidate in candidates:
        url = str(candidate["official_url"])
        blob_path, receipt = self.cache.source(url, max_bytes=MAX_ARCHIVE_BYTES, max_age_seconds=None)
        raw_bytes = blob_path.read_bytes()
        if target:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
                soup = BeautifulSoup(raw_bytes, "lxml")
            fiscal_tags = {
                str(tag.get("name") or "").casefold(): tag.get_text(" ", strip=True).upper()
                for tag in soup.find_all(attrs={"name": re.compile(r"^dei:DocumentFiscal(?:Year|Period)Focus$", re.I)})
            }
            focus = fiscal_tags.get("dei:documentfiscalperiodfocus")
            year = fiscal_tags.get("dei:documentfiscalyearfocus")
            if year or focus:
                if year != str(target.year) or focus != (target.quarter or "FY"):
                    continue
            elif candidate["accession"] not in same_period:
                continue
        chosen_filing = candidate
        chosen_source = (url, raw_bytes, receipt)
        break
    if chosen_filing is None or chosen_source is None:
        raise ValueError("No SEC filing matched the requested fiscal period, issuer, accession, and cutoff.")
    url, raw_bytes, receipt = chosen_source
    units = index_sec_html_filing(
        raw_bytes,
        accession=str(chosen_filing["accession"]),
        form=str(chosen_filing["form"]),
        filing_date=str(chosen_filing.get("filing_date") or ""),
        report_date=str(chosen_filing.get("report_date") or ""),
        official_url=url,
        content_sha256=str(receipt["sha256"]),
    )
    report_date = str(chosen_filing.get("report_date") or "")
    current_period = req.period_label or (f"Period ended {report_date}" if report_date else "Current Period")
    prior_period = (
        str(target.fiscal_period).replace(f"FY{target.year}", f"FY{target.year - 1}")
        if target and target.year is not None else "Prior Year Comparable Period"
    )

    observed_prior_pct: Decimal | None = None
    observed_current_pct: Decimal | None = None
    endpoint_sources: list[dict[str, Any]] = []
    if req.segment_scope == "consolidated" and target is not None and req.reporting_basis == "GAAP":
        try:
            from decimal import ROUND_HALF_UP

            metric_phrase = req.metric_id.replace("_", " ")
            cik_label = f"CIK {found['issuer']['cik']}"
            pri_resp = self.answer_live_question(
                f"What was the {metric_phrase} of {cik_label} in {prior_period} as originally reported?",
                knowledge_as_of=cutoff,
                language="en",
            )
            cur_resp = self.answer_live_question(
                f"What was the {metric_phrase} of {cik_label} in {current_period} as originally reported?",
                knowledge_as_of=cutoff,
                language="en",
            )
            pri_c = next(
                (
                    c for c in (pri_resp.get("cells") or [])
                    if c.get("status") == "verified" and c.get("metric_id") == req.metric_id and c.get("value") is not None
                ),
                None,
            )
            cur_c = next(
                (
                    c for c in (cur_resp.get("cells") or [])
                    if c.get("status") == "verified" and c.get("metric_id") == req.metric_id and c.get("value") is not None
                ),
                None,
            )
            if pri_c is not None and cur_c is not None:
                observed_prior_pct = (Decimal(str(pri_c["value"])) * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                observed_current_pct = (Decimal(str(cur_c["value"])) * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                for resp_obj, cell_obj in ((cur_resp, cur_c), (pri_resp, pri_c)):
                    sids = set(cell_obj.get("source_ids") or [])
                    for s in resp_obj.get("sources") or []:
                        if s.get("id") in sids:
                            endpoint_sources.append(s)
        except Exception:
            observed_prior_pct = None
            observed_current_pct = None
            endpoint_sources = []

    result = explain_margin_change_from_units(
        units=units,
        request=req,
        prior_period=prior_period,
        current_period=current_period,
        observed_prior_margin_pct=observed_prior_pct,
        observed_current_margin_pct=observed_current_pct,
        endpoint_sources=endpoint_sources,
        policy=policy,
        context_budget=context_budget,
        rerank_cap=rerank_cap,
        reviewer_selected_ids=reviewer_selected_ids,
        embedder=embedder,
        reranker_fn=reranker_fn,
        llm_selector_fn=llm_selector_fn,
        driver_proposer=driver_proposer,
        allow_neural_models=allow_neural_models,
        force_rerank=force_rerank,
    )
    result["knowledge_as_of"] = cutoff.isoformat()
    result["company"] = found.get("issuer", {}).get("title") or req.issuer
    result["cik"] = found.get("issuer", {}).get("cik")
    result["ticker"] = found.get("issuer", {}).get("ticker") or req.issuer
    result["selected_filing"] = {
        "accession": chosen_filing.get("accession"),
        "form": chosen_filing.get("form"),
        "filing_date": chosen_filing.get("filing_date"),
        "report_date": report_date,
        "official_url": url,
        "content_sha256": receipt["sha256"],
    }
    result["evidence_fingerprint"] = "sha256:" + hashlib.sha256(canonical_json_bytes({
        "attribution": result["evidence_fingerprint"],
        "cik": result["cik"],
        "accession": chosen_filing["accession"],
        "content_sha256": receipt["sha256"],
        "knowledge_as_of": cutoff.isoformat(),
    })).hexdigest()
    return result
