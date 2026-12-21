"""Focused answer-assembly handlers extracted from `VietnamVasProvider.answer_question`."""

from __future__ import annotations

import time
from datetime import date
from typing import TYPE_CHECKING, Any, Callable

from src.runtime.calc_tree import DivideNode, SubtractNode, evaluate_calc_tree
from src.runtime.chart_spec import build_declarative_chart_spec
from src.runtime.market_provider import (
    NormalizedFact,
    NormalizedIssuer,
    compatible_period_operands,
    reporting_scope_key,
)
from src.runtime.vn_provider_parsing import (
    VN_DERIVED_RATIO_SPECS,
    _clean_vn_lead_metric_label,
    _format_vnd_display,
    _period_matches_request,
)

if TYPE_CHECKING:
    from src.ingestion.vn_pdf_store import VnDocumentVersion
    from src.runtime.vietnam_provider import VietnamVasProvider


def answer_vn_advisory_brief(
    self: VietnamVasProvider,
    *,
    issuer: NormalizedIssuer,
    req_period: str | None,
    req_scope: str | None,
    cutoff_iso: str,
    pinned_ver: VnDocumentVersion | None,
    out_lang: str,
    started: float,
) -> dict[str, Any]:
    brief_facts = self.retrieve_financial_facts(
        issuer.ticker,
        metrics=["revenue", "gross_profit", "operating_income", "pretax_income", "net_income", "net_interest_income", "total_operating_income", "total_liabilities", "total_equity"],
        knowledge_as_of=cutoff_iso,
        requested_scope=req_scope,
        periods=[req_period] if req_period else None,
        selected_source_id=pinned_ver.source_id if pinned_ver else None,
    )
    brief_facts.sort(key=lambda f: (f.period_end or "", f.metric_id), reverse=True)
    top_facts = brief_facts[:4]
    brief_sources = [self._fact_to_source(f, issuer, citation=i) for i, f in enumerate(top_facts, 1)]
    brief_cells = [
        {
            "cell_id": f"vn_brief_{issuer.ticker}_{f.metric_id}_{f.fiscal_period}",
            "ticker": issuer.ticker,
            "company": issuer.name,
            "metric_id": f.metric_id,
            "fiscal_period": f.fiscal_period,
            "value": str(f.value),
            "display_value": _format_vnd_display(f.value, scale=f.scale, unit=f.currency, out_lang=out_lang),
            "unit": f.currency,
            "status": "verified",
        }
        for f in top_facts
    ]
    bullet_lines = [
        f"- {(f.locator.row_label if f.locator else None) or f.metric_id} ({f.fiscal_period}): **{_format_vnd_display(f.value, scale=f.scale, unit=f.currency, out_lang=out_lang)}** [Source {i}]"
        for i, f in enumerate(top_facts, 1)
    ]
    brief_block = ("\n\nSố liệu đã xác minh từ hồ sơ gốc để bạn tự tham khảo:\n" + "\n".join(bullet_lines)) if bullet_lines else ""
    ans = (
        f"FiSco không đưa ra khuyến nghị mua/bán hay tư vấn đầu tư cho cổ phiếu {issuer.name} ({issuer.ticker}).{brief_block}"
        if out_lang == "vi"
        else f"FiSco does not provide buy/sell recommendations or investment advice for {issuer.name} ({issuer.ticker}).{brief_block}"
    )
    payload = {
        "status": "UNSUPPORTED",
        "market": self.market,
        "provider": self.provider_id,
        "tier": "advisory_decision_support",
        "knowledge_as_of": cutoff_iso,
        "answer": ans,
        "cells": brief_cells,
        "sources": brief_sources,
        "verification": {"disposition": "UNSUPPORTED", "reason_codes": ["investment_advice_unsupported"]},
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }
    if brief_cells:
        payload["chart_spec"] = build_declarative_chart_spec(payload, language=out_lang)
    return payload



def answer_vn_note_topic(
    self: VietnamVasProvider,
    *,
    issuer: NormalizedIssuer,
    matched_note_topic: str,
    question: str,
    req_period: str | None,
    req_scope: str | None,
    cutoff_iso: str,
    pinned_ver: VnDocumentVersion | None,
    out_lang: str,
    started: float,
) -> dict[str, Any]:
    note_hits = [
        n
        for n in self._notes
        if n["issuer"] == issuer.ticker
        and (pinned_ver is None or n["filing_id"] == pinned_ver.version_id)
        and n["topic"] == matched_note_topic
        and (not n["published_on_vn"] or n["published_on_vn"] <= cutoff_iso)
        and (req_period is None or n["period_label"] == req_period)
        and (
            req_scope is None
            or (req_scope == "parent" and n["scope"] in {"parent", "separate"})
            or (req_scope == "consolidated" and n["scope"] in {"consolidated", "group"})
        )
    ]
    if not note_hits:
        # Tier-3 fallback: search real cached PDF via FTS5 + ALCE verbatim verification!
        tier3_res = self._try_tier3_fts_narrative_qa(
            requested_scope=req_scope, requested_period=req_period,
            issuer=issuer,
            question=question,
            cutoff_iso=cutoff_iso,
            pinned_ver=pinned_ver,
            out_lang=out_lang,
            started=started,
        )
        if tier3_res is not None:
            return tier3_res
        return {
            "status": "ABSTAIN",
            "market": self.market,
            "provider": self.provider_id,
            "knowledge_as_of": cutoff_iso,
            "answer": (
                f"Không tìm thấy đoạn thuyết minh xác minh được cho chủ đề '{matched_note_topic}' của {issuer.ticker} đúng phạm vi và ngày chốt {cutoff_iso}."
                if out_lang == "vi"
                else f"No verified disclosure passage found for topic '{matched_note_topic}' of {issuer.ticker} matching the requested scope and cutoff {cutoff_iso}."
            ),
            "cells": [],
            "sources": [],
            "verification": {"disposition": "ABSTAIN", "reason_codes": ["vn_note_evidence_not_found"]},
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
    hit = note_hits[-1]
    src = {
        "id": "vn_src_1",
        "citation": 1,
        "company": issuer.name,
        "ticker": issuer.ticker,
        "filing_id": hit["filing_id"],
        "page": hit["page_1based"],
        "page_index0": hit["page_index0"],
        "section": hit["section"],
        "quoted_span": hit["quoted_span"],
        "scope": hit["scope"],
        "filed": hit["published_on_vn"],
        "url": f"{hit['official_url']}#page={hit['page_1based']}" if hit.get("official_url") else None,
        "content_sha256": hit["content_sha256"],
        "bbox": list(hit["bbox"]) if hit.get("bbox") else None,
    }
    ans = (
        f"Thuyết minh từ hồ sơ {issuer.name} ({issuer.ticker}, kỳ {hit['period_label']}, phạm vi {hit['scope']}, trang {hit['page_1based']}) [Source 1]:\n“{hit['quoted_span']}”"
        if out_lang == "vi"
        else f"Verified disclosure from {issuer.name} ({issuer.ticker}, {hit['period_label']}, scope={hit['scope']}, page {hit['page_1based']}) [Source 1]:\n“{hit['quoted_span']}”"
    )
    return {
        "status": "VERIFIED",
        "market": self.market,
        "provider": self.provider_id,
        "knowledge_as_of": cutoff_iso,
        "answer": ans,
        "cells": [],
        "sources": [src],
        "verification": {"disposition": "VERIFIED", "reason_codes": ["vn_verbatim_note_verified"]},
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }



def answer_vn_unrecognized_metric_fallback(
    self: VietnamVasProvider,
    *,
    issuers: list[NormalizedIssuer],
    issuer: NormalizedIssuer,
    question: str,
    req_period: str | None,
    req_scope: str | None,
    cutoff_iso: str,
    pinned_ver: VnDocumentVersion | None,
    selected_source_id: str | None,
    out_lang: str,
    started: float,
    _allow_llm_nlu: bool,
    decline: Callable[[str, str, str], dict[str, Any]],
) -> dict[str, Any]:
    # Tier-4 Neuro-Symbolic NLU Compiler fallback (Groq) FIRST for free-form paraphrased questions!
    if _allow_llm_nlu and self.intent_fallback_llm is not None:
        from src.runtime.neuro_symbolic import propose_vn_intent_fallback

        compiled = propose_vn_intent_fallback(
            question,
            llm_fn=self.intent_fallback_llm,
            known_tickers=list(self._all_issuers().keys()),
        )
        if compiled.get("status") == "compiled":
            itype = compiled.get("intent_type")
            c_metric = compiled.get("metric_id")
            c_period = req_period or compiled.get("period") or ""
            c_scope = req_scope or compiled.get("scope") or ""
            c_issuers = [item.ticker for item in issuers]
            if (set(c_issuers) != set(compiled["issuers"])
                    or (req_scope and compiled["scope"] and req_scope != compiled["scope"])
                    or (req_period and compiled["period"] and req_period != compiled["period"])
                    or (itype == "direct_metric" and len(c_issuers) != 1)
                    or (c_metric == "net_income_parent" and c_scope == "parent")):
                return decline("vn_intent_conflict", "Vui lòng xác nhận lại doanh nghiệp, kỳ và phạm vi báo cáo.",
                               "Please confirm the issuers, fiscal period and reporting scope.")
            if itype == "peer_compare" and c_metric and len(c_issuers) >= 2 and not pinned_ver:
                resolved_peers = [self.resolve_issuer(t) for t in c_issuers if t in self._all_issuers()]
                peer_res = self._try_peer_comparison(
                    issuers=resolved_peers,
                    metric_id=c_metric,
                    req_period=c_period or None,
                    req_scope=c_scope or None,
                    cutoff_iso=cutoff_iso,
                    out_lang=out_lang,
                    started=started,
                )
                if peer_res is not None:
                    peer_res["nlu_compiler"] = {"used_llm_fallback": True, "compiled_plan": compiled}
                    return peer_res
            elif itype == "direct_metric" and c_metric:
                canon_q = f"{c_metric} {c_period} {c_issuers[0]}".strip()
                re_res = self.answer_question(
                    canon_q,
                    knowledge_as_of=cutoff_iso,
                    language=out_lang,
                    selected_source_id=selected_source_id,
                    requested_scope=c_scope or None,
                    _allow_llm_nlu=False,
                )
                re_res["nlu_compiler"] = {"used_llm_fallback": True, "compiled_plan": compiled}
                return re_res
            elif itype == "note_table" and compiled.get("note_query"):
                t2 = self._try_tier2_note_table_lookup(
                    requested_scope=req_scope, requested_period=req_period,
                    issuer=issuer,
                    question=compiled["note_query"],
                    cutoff_iso=cutoff_iso,
                    pinned_ver=pinned_ver,
                    out_lang=out_lang,
                    started=started,
                )
                if t2 is not None:
                    t2["nlu_compiler"] = {"used_llm_fallback": True, "compiled_plan": compiled}
                    return t2

    # Tier-2 non-code note table lookup fallback
    tier2_res = self._try_tier2_note_table_lookup(
        requested_scope=req_scope, requested_period=req_period,
        issuer=issuer,
        question=question,
        cutoff_iso=cutoff_iso,
        pinned_ver=pinned_ver,
        out_lang=out_lang,
        started=started,
    )
    if tier2_res is not None:
        return tier2_res

    # Tier-3 FTS5 + ALCE open narrative QA fallback on real cached PDFs!
    tier3_res = self._try_tier3_fts_narrative_qa(
        requested_scope=req_scope, requested_period=req_period,
        issuer=issuer,
        question=question,
        cutoff_iso=cutoff_iso,
        pinned_ver=pinned_ver,
        out_lang=out_lang,
        started=started,
    )
    if tier3_res is not None:
        return tier3_res

    return {
        "status": "UNSUPPORTED",
        "market": self.market,
        "provider": self.provider_id,
        "knowledge_as_of": cutoff_iso,
        "answer": (
            f"Chưa tìm được chỉ tiêu hoặc đoạn thuyết minh phù hợp trong tài liệu của {issuer.ticker}. "
            "Hãy chọn hoặc tải lên báo cáo có phần thuyết minh cần tra cứu."
            if out_lang == "vi"
            else f"No supported metric or matching disclosure was found for {issuer.ticker}. "
            "Select or upload a report that contains the requested disclosure."
        ),
        "cells": [],
        "sources": [],
        "verification": {"disposition": "UNSUPPORTED", "reason_codes": ["vn_metric_not_recognized"]},
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }



def answer_vn_version_diff(
    self: VietnamVasProvider,
    *,
    issuer: NormalizedIssuer,
    matched_metric: str,
    req_period: str | None,
    req_scope: str | None,
    cmp_cutoffs: tuple[str, str],
    cutoff_iso: str,
    out_lang: str,
    started: float,
    decline: Callable[[str, str, str], dict[str, Any]],
) -> dict[str, Any]:
    if cmp_cutoffs[1] > cutoff_iso:
        return decline("filing_not_yet_published", "Ngày so sánh vượt quá ngày chốt.",
                       "The comparison exceeds the publication cutoff.")
    early_c, late_c = cmp_cutoffs
    cmp_metric = matched_metric
    if req_period is not None:
        cmp_period = req_period
        diff_res = self.compare_versions(
            issuer.ticker,
            period=cmp_period,
            cutoff_early=early_c,
            cutoff_late=late_c,
            metrics=[cmp_metric],
            scope=req_scope or "consolidated",
        )
        if diff_res["diffs"]:
            d0 = diff_res["diffs"][0]
            early_facts = self.retrieve_financial_facts(
                issuer.ticker,
                metrics=[cmp_metric],
                periods=[cmp_period],
                knowledge_as_of=early_c,
                requested_scope=req_scope or "consolidated",
            )
            late_facts = self.retrieve_financial_facts(
                issuer.ticker,
                metrics=[cmp_metric],
                periods=[cmp_period],
                knowledge_as_of=late_c,
                requested_scope=req_scope or "consolidated",
            )
            sources = []
            if early_facts:
                sources.append(self._fact_to_source(early_facts[-1], issuer, citation=1))
            if late_facts:
                sources.append(self._fact_to_source(late_facts[-1], issuer, citation=2))
            metric_lbl = _clean_vn_lead_metric_label(None, cmp_metric, out_lang)
            if out_lang == "vi":
                status_note = "không đổi" if not d0["value_changed"] else "có điều chỉnh"
                formula_line = (
                    f"\nCông thức: {d0['late_display']} [Source 2] − {d0['early_display']} [Source 1]"
                    if len(sources) == 2
                    else ""
                )
                ans = (
                    f"Chênh lệch {metric_lbl} của {issuer.name} ({issuer.ticker}) kỳ {d0['fiscal_period']} "
                    f"(phạm vi {d0['scope']}, giữa ngày chốt {early_c} [{d0['early_filing_id']}] và {late_c} [{d0['late_filing_id']}]) "
                    f"là **{d0['delta_display']}** ({status_note}).{formula_line}"
                )
            else:
                formula_line = (
                    f"\nDefinition: {d0['late_display']} [Source 2] - {d0['early_display']} [Source 1]"
                    if len(sources) == 2
                    else ""
                )
                ans = (
                    f"Revision difference in {metric_lbl} for {issuer.name} ({issuer.ticker}) for {d0['fiscal_period']} "
                    f"(scope={d0['scope']}, between {early_c} [{d0['early_filing_id']}] and {late_c} [{d0['late_filing_id']}]) "
                    f"is **{d0['delta_display']}**.{formula_line}"
                )
            return {
                "status": "VERIFIED",
                "market": self.market,
                "provider": self.provider_id,
                "knowledge_as_of": late_c,
                "answer": ans,
                "cells": [
                    {
                        "cell_id": f"vn_diff_{issuer.ticker}_{cmp_metric}_{d0['fiscal_period']}",
                        "ticker": issuer.ticker,
                        "company": issuer.name,
                        "issuer_id": issuer.issuer_id,
                        "market": self.market,
                        "metric_id": cmp_metric,
                        "fiscal_period": d0["fiscal_period"],
                        "reporting_scope": d0["scope"],
                        "value": d0["delta_value"],
                        "display_value": d0["delta_display"],
                        "unit": d0["currency"],
                        "status": "verified",
                        "calc_tree": d0["calc_tree"],
                        "version_diff": d0,
                    }
                ],
                "sources": sources,
                "version_comparison": diff_res,
                "verification": {"disposition": "VERIFIED", "reason_codes": ["vn_version_diff_verified"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

    return decline("vn_missing_version_evidence", "Không đủ dữ liệu để đối chiếu hai phiên bản.",
                   "Insufficient evidence for both filing versions.")



def answer_vn_derived_ratio(
    self: VietnamVasProvider,
    *,
    issuer: NormalizedIssuer,
    matched_metric: str,
    req_period: str | None,
    req_scope: str | None,
    cutoff_iso: str,
    pinned_ver: VnDocumentVersion | None,
    out_lang: str,
    started: float,
) -> dict[str, Any]:
    spec = VN_DERIVED_RATIO_SPECS[matched_metric]
    num_id = spec["numerator"]
    den_id = spec["denominator"]
    periods_arg = [req_period] if req_period else None
    wanted_ratio_metrics = [num_id, den_id]
    if matched_metric == "gross_margin":
        wanted_ratio_metrics.append("cost_of_revenue")
    facts = self.retrieve_financial_facts(
        issuer.ticker,
        metrics=wanted_ratio_metrics,
        periods=periods_arg,
        knowledge_as_of=cutoff_iso,
        requested_scope=req_scope,
        selected_source_id=pinned_ver.source_id if pinned_ver else None,
    )
    by_period: dict[tuple[str, str], dict[str, NormalizedFact]] = {}
    for f in facts:
        by_period.setdefault((f.period_end, f.fiscal_period), {})[f.metric_id] = f

    # Pick the latest compatible period first, then prefer the Excel gross-margin formula.
    for (_, chosen_p), operands in sorted(by_period.items(), reverse=True):
        use_rev_minus_cogs = (
            matched_metric == "gross_margin"
            and "revenue" in operands and "cost_of_revenue" in operands
            and compatible_period_operands(operands["revenue"], operands["cost_of_revenue"])
        )
        if use_rev_minus_cogs or (
            num_id in operands and den_id in operands
            and compatible_period_operands(operands[num_id], operands[den_id])
        ):
            break
    else:
        return {
            "status": "ABSTAIN",
            "market": self.market,
            "provider": self.provider_id,
            "knowledge_as_of": cutoff_iso,
            "answer": (
                f"Chưa đủ hai toán hạng đã xác minh ({num_id} và {den_id}) để tính {spec['label_vi']} cho {issuer.ticker} đúng kỳ và phạm vi yêu cầu."
                if out_lang == "vi"
                else f"Missing verified operands ({num_id}, {den_id}) to compute {spec['label_en']} for {issuer.ticker}."
            ),
            "cells": [],
            "sources": [],
            "verification": {"disposition": "ABSTAIN", "reason_codes": ["vn_missing_ratio_operands"]},
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
    if use_rev_minus_cogs:
        f_rev = operands["revenue"]
        f_cogs = operands["cost_of_revenue"]
        if f_rev.value == 0:
            return {
                "status": "ABSTAIN",
                "market": self.market,
                "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso,
                "answer": f"Mẫu số (doanh thu thuần) bằng 0, không thể tính {spec['label_vi']}.",
                "cells": [],
                "sources": [],
                "verification": {"disposition": "ABSTAIN", "reason_codes": ["zero_denominator"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }
        leaf_rev = self._leaf_from_fact(f_rev, issuer)
        leaf_cogs = self._leaf_from_fact(f_cogs, issuer)
        ratio_node: Any = DivideNode(
            numerator=SubtractNode(left=leaf_rev, right=leaf_cogs, unit=f_rev.currency),
            denominator=leaf_rev,
            unit="percent",
        )
        ratio_val = evaluate_calc_tree(ratio_node)
        disp = _format_vnd_display(ratio_val, unit="ratio", out_lang=out_lang)
        sources = [
            self._fact_to_source(f_rev, issuer, citation=1),
            self._fact_to_source(f_cogs, issuer, citation=2),
        ]
        cell = {
            "cell_id": f"vn_cell_{issuer.ticker}_{matched_metric}_{chosen_p}",
            "ticker": issuer.ticker,
            "company": issuer.name,
            "issuer_id": issuer.issuer_id,
            "market": self.market,
            "metric_id": matched_metric,
            "fiscal_period": chosen_p,
            "period_end": f_rev.period_end,
            "reporting_scope": f_rev.reporting_scope,
            "accounting_basis": f_rev.accounting_basis,
            "value": str(ratio_val),
            "display_value": disp,
            "unit": "ratio",
            "status": "verified",
            "definition": "(Doanh thu thuần [Mã 10] − Giá vốn hàng bán [Mã 11]) / Doanh thu thuần [Mã 10]" if out_lang == "vi" else "(Net Revenue [Line 10] - Cost of Goods Sold [Line 11]) / Net Revenue [Line 10]",
            "calc_tree": ratio_node.to_dict(),
            "operands": [
                {"metric_id": "revenue", "value": str(f_rev.value), "display_value": _format_vnd_display(f_rev.value, scale=f_rev.scale, unit=f_rev.currency, out_lang=out_lang), "locator": f_rev.locator.to_dict() if f_rev.locator else None},
                {"metric_id": "cost_of_revenue", "value": str(f_cogs.value), "display_value": _format_vnd_display(f_cogs.value, scale=f_cogs.scale, unit=f_cogs.currency, out_lang=out_lang), "locator": f_cogs.locator.to_dict() if f_cogs.locator else None},
            ],
        }
        ans = (
            f"{spec['label_vi']} của {issuer.name} ({issuer.ticker}) kỳ {chosen_p} (phạm vi {f_rev.reporting_scope}, chế độ {f_rev.accounting_basis}) là **{disp}**.\n"
            f"Công thức dùng chung Chat & Excel: (Dòng 10 − Dòng 11) / Dòng 10 = ({_format_vnd_display(f_rev.value, scale=f_rev.scale, unit=f_rev.currency, out_lang='vi')} [Source 1] − {_format_vnd_display(f_cogs.value, scale=f_cogs.scale, unit=f_cogs.currency, out_lang='vi')} [Source 2]) / {_format_vnd_display(f_rev.value, scale=f_rev.scale, unit=f_rev.currency, out_lang='vi')} [Source 1]."
            if out_lang == "vi"
            else f"{spec['label_en']} of {issuer.name} ({issuer.ticker}) for {chosen_p} (scope={f_rev.reporting_scope}, regime={f_rev.accounting_basis}) is **{disp}**.\n"
            f"Shared formula: (Line 10 - Line 11) / Line 10 = ({_format_vnd_display(f_rev.value, scale=f_rev.scale, unit=f_rev.currency, out_lang='en')} [Source 1] - {_format_vnd_display(f_cogs.value, scale=f_cogs.scale, unit=f_cogs.currency, out_lang='en')} [Source 2]) / {_format_vnd_display(f_rev.value, scale=f_rev.scale, unit=f_rev.currency, out_lang='en')} [Source 1]."
        )
        payload = {
            "status": "VERIFIED",
            "market": self.market,
            "provider": self.provider_id,
            "knowledge_as_of": cutoff_iso,
            "answer": ans,
            "cells": [cell],
            "sources": sources,
            "verification": {"disposition": "VERIFIED", "reason_codes": ["vn_ratio_verified"]},
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
        payload["chart_spec"] = build_declarative_chart_spec(payload, language=out_lang)
        return payload

    f_num = operands[num_id]
    f_den = operands[den_id]
    if f_den.value == 0:
        return {
            "status": "ABSTAIN",
            "market": self.market,
            "provider": self.provider_id,
            "knowledge_as_of": cutoff_iso,
            "answer": f"Mẫu số ({den_id}) bằng 0, không thể tính {spec['label_vi']}.",
            "cells": [],
            "sources": [],
            "verification": {"disposition": "ABSTAIN", "reason_codes": ["zero_denominator"]},
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
    leaf_num = self._leaf_from_fact(f_num, issuer)
    leaf_den = self._leaf_from_fact(f_den, issuer)
    ratio_node = DivideNode(numerator=leaf_num, denominator=leaf_den)
    ratio_val = evaluate_calc_tree(ratio_node)
    disp = _format_vnd_display(ratio_val, unit="ratio", out_lang=out_lang)
    sources = [
        self._fact_to_source(f_num, issuer, citation=1),
        self._fact_to_source(f_den, issuer, citation=2),
    ]
    cell = {
        "cell_id": f"vn_cell_{issuer.ticker}_{matched_metric}_{chosen_p}",
        "ticker": issuer.ticker,
        "company": issuer.name,
        "issuer_id": issuer.issuer_id,
        "market": self.market,
        "metric_id": matched_metric,
        "fiscal_period": chosen_p,
        "period_end": f_num.period_end,
        "reporting_scope": f_num.reporting_scope,
        "accounting_basis": f_num.accounting_basis,
        "value": str(ratio_val),
        "display_value": disp,
        "unit": "ratio",
        "status": "verified",
        "definition": spec["definition_vi"] if out_lang == "vi" else spec["definition_en"],
        "calc_tree": ratio_node.to_dict(),
        "operands": [
            {"metric_id": num_id, "value": str(f_num.value), "display_value": _format_vnd_display(f_num.value, scale=f_num.scale, unit=f_num.currency, out_lang=out_lang), "locator": f_num.locator.to_dict() if f_num.locator else None},
            {"metric_id": den_id, "value": str(f_den.value), "display_value": _format_vnd_display(f_den.value, scale=f_den.scale, unit=f_den.currency, out_lang=out_lang), "locator": f_den.locator.to_dict() if f_den.locator else None},
        ],
    }
    ans = (
        f"{spec['label_vi']} của {issuer.name} ({issuer.ticker}) kỳ {chosen_p} (phạm vi {f_num.reporting_scope}, chế độ {f_num.accounting_basis}) là **{disp}**.\n"
        f"Định nghĩa: {spec['definition_vi']} = {_format_vnd_display(f_num.value, scale=f_num.scale, unit=f_num.currency, out_lang='vi')} [Source 1] / {_format_vnd_display(f_den.value, scale=f_den.scale, unit=f_den.currency, out_lang='vi')} [Source 2]."
        if out_lang == "vi"
        else f"{spec['label_en']} of {issuer.name} ({issuer.ticker}) for {chosen_p} (scope={f_num.reporting_scope}, regime={f_num.accounting_basis}) is **{disp}**.\n"
        f"Definition: {spec['definition_en']} = {_format_vnd_display(f_num.value, scale=f_num.scale, unit=f_num.currency, out_lang='en')} [Source 1] / {_format_vnd_display(f_den.value, scale=f_den.scale, unit=f_den.currency, out_lang='en')} [Source 2]."
    )
    payload = {
        "status": "VERIFIED",
        "market": self.market,
        "provider": self.provider_id,
        "knowledge_as_of": cutoff_iso,
        "answer": ans,
        "cells": [cell],
        "sources": sources,
        "verification": {"disposition": "VERIFIED", "reason_codes": ["vn_ratio_verified"]},
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }
    payload["chart_spec"] = build_declarative_chart_spec(payload, language=out_lang)
    return payload



def answer_vn_direct_fact(
    self: VietnamVasProvider,
    *,
    issuer: NormalizedIssuer,
    matched_metric: str,
    req_period: str | None,
    req_scope: str | None,
    cutoff: date,
    cutoff_iso: str,
    pinned_ver: VnDocumentVersion | None,
    out_lang: str,
    started: float,
    decline: Callable[[str, str, str], dict[str, Any]],
) -> dict[str, Any]:
    periods_arg = [req_period] if req_period else None
    facts = self.retrieve_financial_facts(
        issuer.ticker,
        metrics=[matched_metric],
        periods=periods_arg,
        knowledge_as_of=cutoff_iso,
        requested_scope=req_scope,
        selected_source_id=pinned_ver.source_id if pinned_ver else None,
    )
    if not facts and matched_metric in {"headcount", "avg_monthly_income"}:
        pdf_fact = self._try_live_pdf_hr_lookup(
            issuer=issuer,
            metric_id=matched_metric,
            cutoff=cutoff,
            pinned_ver=pinned_ver,
            requested_scope=req_scope,
            requested_period=req_period,
        )
        if pdf_fact is not None and (req_period is None or pdf_fact.fiscal_period == req_period):
            facts = [pdf_fact]

    if not facts:
        # Check whether an extracted cell existed but failed verification (occluded / disagreement / equation fail)
        abstained_review: list[dict[str, Any]] = []
        for ver in ([pinned_ver] if pinned_ver else self.cache.versions):
            if ver.issuer != issuer.ticker:
                continue
            event = self.cache.get_event(ver.event_id)
            if not event or (event.published_on_vn and event.published_on_vn > cutoff_iso):
                continue
            if not pinned_ver and not event.published_on_vn:
                continue
            _, abst_list = self._extracted_cache.get((ver.version_id, ver.content_sha256), ([], []))
            for item in abst_list:
                if item["metric_id"] != matched_metric:
                    continue
                if req_period and not _period_matches_request(
                    item.get("period_label") or "", item.get("period_end") or "", {req_period}
                ):
                    continue
                scope = item.get("reporting_scope") or event.scope
                if req_scope and reporting_scope_key(scope) != reporting_scope_key(req_scope):
                    continue
                abstained_review.append({**item, "source_id": ver.source_id})
        if pinned_ver and self.cache.cached_pdf_path(pinned_ver) is None:
            return decline(
                "vn_selected_pdf_unavailable",
                "PDF đã chọn chưa có trên máy chủ. Chọn Tự chọn báo cáo để tìm hồ sơ khác cùng kỳ hoặc tải PDF lên.",
                "The selected PDF is unavailable. Choose automatic filing selection for another filing for this period or upload the PDF.",
            )
        metric_label = _clean_vn_lead_metric_label(None, matched_metric, out_lang)
        reason = (
            "vn_cell_verification_failed"
            if abstained_review
            else ("vn_scope_mismatch_or_unavailable" if req_scope else "vn_fact_unavailable_by_cutoff")
        )
        return {
            "status": "ABSTAIN",
            "market": self.market,
            "provider": self.provider_id,
            "knowledge_as_of": cutoff_iso,
            "answer": (
                f"Không thể xác minh ô dữ liệu cho chỉ tiêu '{metric_label}' của {issuer.ticker}"
                + (f" kỳ {req_period}" if req_period else "")
                + (f" phạm vi {req_scope}" if req_scope else "")
                + (
                    f" (cần kiểm tra lại vùng trang {abstained_review[0]['page_1based']}, lý do: {', '.join(abstained_review[0]['checks'])})."
                    if abstained_review
                    else f" tính đến ngày chốt {cutoff_iso}."
                )
                if out_lang == "vi"
                else f"No verified data found for '{metric_label}' of {issuer.ticker} matching the requested period/scope through {cutoff_iso}."
            ),
            "cells": [],
            "sources": [],
            "review_candidates": abstained_review,
            "verification": {"disposition": "ABSTAIN", "reason_codes": [reason]},
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    # Pick the latest matching period if user didn't specify one
    facts.sort(key=lambda f: (f.period_end or "", f.filing_date, f.filing_id))
    chosen = facts[-1]
    cell, src, ans = self._render_fact(chosen, issuer, out_lang, 1)
    payload = {
        "status": "VERIFIED",
        "market": self.market,
        "provider": self.provider_id,
        "knowledge_as_of": cutoff_iso,
        "answer": ans,
        "cells": [cell],
        "sources": [src],
        "verification": {"disposition": "VERIFIED", "reason_codes": ["vn_fact_verified"]},
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }
    payload["chart_spec"] = build_declarative_chart_spec(payload, language=out_lang)
    return payload
