"""Independent, strict answer, operand, narrative-polarity, and evidence-reopen adjudicator.

Never trusts runtime self-reported flags (`citations_supporting=len(sources)`, bare page numbers,
or unverified `status == 'VERIFIED'`). Designed for shared use across Vietnam (VAS/HOSE PDF)
and U.S. (SEC EDGAR XBRL/HTML) evaluation runners and `score_primary_metrics()`.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Sequence

from src.evaluation.primary_metrics import (
    CitationAdjudication,
    ClaimAdjudication,
    NumericChecks,
    RetrievalAdjudication,
    ScoredCase,
)
from src.ingestion.vn_pdf_parser import normalize_ws, strip_vietnamese_diacritics

_NEGATION_AUDIT_CUES: tuple[str, ...] = (
    "khong phan anh trung thuc",
    "khong trung thuc",
    "y kien kiem toan ngoai tru",
    "y kien ngoai tru",
    "y kien trai nguoc",
    "tu choi dua ra y kien",
    "khong chap nhan toan phan",
    "does not present fairly",
    "adverse opinion",
    "qualified opinion",
    "disclaimer of opinion",
)


def _norm_sha(val: str | None) -> str:
    s = str(val or "").strip().casefold()
    if s.startswith("sha256:"):
        s = s[7:]
    return s


def _norm_text(val: str | None) -> str:
    return strip_vietnamese_diacritics(normalize_ws(str(val or ""))).casefold()


def _parse_decimal(val: Any) -> Decimal | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return Decimal(str(val).strip().replace(",", ""))
    except (InvalidOperation, ValueError):
        return None


def _norm_unit(u: str | None) -> str:
    s = str(u or "").strip().casefold()
    if s in {"đồng", "dong", "vnd", "vnđ"}:
        return "vnd"
    if s in {"%", "pct", "percent", "ratio"}:
        return "%"
    if s in {"pp", "percentage_point", "percentage_points", "điểm phần trăm"}:
        return "pp"
    if s in {"người", "nguoi", "employees", "headcount", "people", "count"}:
        return "people"
    return s


def _norm_scope(s: str | None) -> str:
    v = str(s or "").strip().casefold()
    if v in {"consolidated", "group", "hợp nhất", "hop nhat"}:
        return "consolidated"
    if v in {"parent", "separate", "riêng", "rieng", "công ty mẹ", "cong ty me"}:
        return "parent"
    return v


def _norm_period(p: str | None) -> str:
    return re.sub(r"\s+", " ", str(p or "").strip().upper())


def verify_vn_source_reopen(
    source: dict[str, Any],
    *,
    cache: Any | None = None,
    expected_pdf_sha256s: set[str] | None = None,
    expected_source_ids: set[str] | None = None,
    expected_value_str: str | None = None,
    ocr_engine: Any | None = None,
    verify_pdf_io: bool = True,
) -> tuple[bool, str]:
    """Independently verify a VN citation against document identity, SHA-256 hash, page, and PDF cell/text."""
    sid = str(source.get("source_id") or "").strip() or str(source.get("filing_id") or "").removeprefix("VN_DOC:").strip()
    page_raw = source.get("page")
    if not sid or page_raw is None:
        return False, "missing_source_id_or_page"
    try:
        page_1based = int(page_raw)
    except Exception:
        return False, f"invalid_page:{page_raw!r}"
    if page_1based <= 0:
        return False, f"nonpositive_page:{page_1based}"

    cited_sha = _norm_sha(source.get("content_sha256"))
    if expected_source_ids and sid not in expected_source_ids:
        return False, f"source_id_mismatch:{sid}!={sorted(expected_source_ids)}"
    if expected_pdf_sha256s:
        if not cited_sha or cited_sha not in expected_pdf_sha256s:
            return False, f"sha256_mismatch:{cited_sha[:12]}!={sorted(s[:12] for s in expected_pdf_sha256s)}"

    if cache is None or not verify_pdf_io:
        # Lightweight structural verification when no local cache/IO requested
        has_locator = bool(source.get("bbox") or source.get("quoted_span") or source.get("cell_text"))
        return (has_locator, "structural_locator_ok" if has_locator else "missing_bbox_and_quote")

    ver = cache.get_version_by_source_id(sid) or cache.get_version(source.get("filing_id") or sid)
    if ver is None:
        return False, f"version_not_found:{sid}"
    ver_sha = _norm_sha(getattr(ver, "content_sha256", None))
    if cited_sha and ver_sha and cited_sha != ver_sha:
        return False, f"cited_vs_cached_sha_mismatch:{cited_sha[:12]}!={ver_sha[:12]}"
    if expected_pdf_sha256s and ver_sha and ver_sha not in expected_pdf_sha256s:
        return False, f"cached_vs_gold_sha_mismatch:{ver_sha[:12]}"

    pdf_path: Path | None = cache.cached_pdf_path(ver)
    if pdf_path is None or not pdf_path.is_file():
        return False, f"pdf_missing:{sid}"

    import pypdfium2 as pdfium
    from src.ingestion.vn_pdf_parser import parse_vietnamese_number, render_pdf_cell_crop_png

    bbox = source.get("bbox")
    if bbox is None:
        quote = str(source.get("quoted_span") or source.get("cell_text") or "").strip()
        if not quote:
            return False, "missing_quote_on_non_bbox_source"
        core = quote[:-3].strip() if quote.endswith("...") else quote
        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            if page_1based > len(pdf):
                return False, f"page_out_of_range:{page_1based}>{len(pdf)}"
            page_txt = pdf[page_1based - 1].get_textpage().get_text_bounded() or ""
            norm_page = _norm_text(page_txt)
            norm_core = _norm_text(core)
            # Check exact normalized substring (take first 90 chars if chrome-cleaned joined sentences differ slightly)
            probe = norm_core[:90] if len(norm_core) > 90 else norm_core
            if norm_core in norm_page or (len(probe) >= 24 and probe in norm_page):
                return True, "native_page_quote_confirmed"
            return False, "native_page_quote_not_found"
        finally:
            pdf.close()

    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return False, f"invalid_bbox:{bbox!r}"
    bbox_t = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    if bbox_t[2] <= bbox_t[0] or bbox_t[3] <= bbox_t[1]:
        return False, f"degenerate_bbox:{bbox_t!r}"

    method = str(source.get("extraction_method") or "")
    if method == "native_pdf_text":
        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            if page_1based > len(pdf):
                return False, f"page_out_of_range:{page_1based}>{len(pdf)}"
            page = pdf[page_1based - 1]
            _, h_pt = page.get_size()
            tp = page.get_textpage()
            txt = tp.get_text_bounded(
                left=bbox_t[0] - 2.0,
                bottom=h_pt - bbox_t[3] - 2.0,
                right=bbox_t[2] + 2.0,
                top=h_pt - bbox_t[1] + 2.0,
            ).strip()
            parsed = parse_vietnamese_number(txt, convention="vi_dot_thousands")
            if parsed.value is None:
                return False, f"native_bbox_unparseable:{txt!r}"
            if expected_value_str is not None:
                exp_dec = _parse_decimal(expected_value_str)
                got_dec = _parse_decimal(parsed.value)
                # Allow scaled unit (e.g. million VND table displaying 55.405.735 for 55405735000000)
                if exp_dec is not None and got_dec is not None:
                    if got_dec != exp_dec and got_dec * Decimal("1000000") != exp_dec and got_dec * Decimal("1000") != exp_dec:
                        return False, f"native_bbox_mismatch:{got_dec}!={exp_dec}"
            return True, f"native_bbox_confirmed:{txt}"
        finally:
            pdf.close()

    # Scanned OCR source: verify PNG crop renders cleanly (and optionally re-OCR if engine supplied)
    png = render_pdf_cell_crop_png(pdf_path, page_1based=page_1based, bbox_pdf=bbox_t)
    if not png.startswith(b"\x89PNG"):
        return False, "invalid_crop_png"
    if ocr_engine is not None:
        hyp = ocr_engine.read_region(pdf_path, page_1based=page_1based, bbox=bbox_t)
        if hyp.blurred_or_occluded or hyp.parsed_value is None:
            return False, f"scanned_reopen_failed:{hyp.raw_text!r}"
        if expected_value_str is not None:
            exp_dec = _parse_decimal(expected_value_str)
            got_dec = _parse_decimal(hyp.parsed_value)
            if exp_dec is not None and got_dec is not None:
                if got_dec != exp_dec and got_dec * Decimal("1000000") != exp_dec and got_dec * Decimal("1000") != exp_dec:
                    return False, f"scanned_reopen_mismatch:{got_dec}!={exp_dec}"
        return True, f"scanned_bbox_reocr_confirmed:{hyp.raw_text}"
    return True, "scanned_crop_confirmed"


def _check_narrative_support(
    answer_text: str,
    sources: Sequence[dict[str, Any]],
    spec: dict[str, Any],
) -> tuple[bool, list[bool], str]:
    """Independently check narrative answer + each citation span for topic, entity, period, and polarity."""
    ans_norm = _norm_text(answer_text)
    req_all = [_norm_text(p) for p in (spec.get("required_phrases") or []) if str(p).strip()]
    req_any = [_norm_text(p) for p in (spec.get("required_any_phrases") or []) if str(p).strip()]
    forbid = [_norm_text(p) for p in (spec.get("forbidden_phrases") or []) if str(p).strip()]
    req_entity = _norm_text(spec.get("required_entity"))
    req_period = _norm_text(spec.get("required_period"))
    req_polarity = str(spec.get("required_polarity") or "").strip().casefold()

    def _text_passes(txt_norm: str) -> tuple[bool, str]:
        if not txt_norm:
            return False, "empty_text"
        for p in req_all:
            if p not in txt_norm:
                return False, f"missing_required_phrase:{p}"
        if req_any and not any(p in txt_norm for p in req_any):
            return False, f"missing_any_phrase:{req_any}"
        for f in forbid:
            if f in txt_norm:
                return False, f"forbidden_phrase_present:{f}"
        if req_entity and req_entity not in txt_norm:
            return False, f"missing_entity:{req_entity}"
        if req_period and req_period not in txt_norm:
            return False, f"missing_period:{req_period}"
        if req_polarity == "affirmative":
            for cue in _NEGATION_AUDIT_CUES:
                if cue in txt_norm:
                    return False, f"negation_polarity_violation:{cue}"
        elif req_polarity == "negative":
            if not any(cue in txt_norm for cue in _NEGATION_AUDIT_CUES):
                return False, "missing_expected_negative_polarity"
        return True, "ok"

    per_src_ok: list[bool] = []
    for s in sources:
        span_norm = _norm_text(s.get("quoted_span") or s.get("cell_text") or "")
        sp_ok, _ = _text_passes(span_norm)
        per_src_ok.append(sp_ok)

    ans_ok, ans_reason = _text_passes(ans_norm)
    if not ans_ok:
        return False, per_src_ok, f"answer_narrative_fail:{ans_reason}"
    if not any(per_src_ok):
        return False, per_src_ok, "no_citation_span_supports_narrative"
    return True, per_src_ok, "ok"


@dataclass(frozen=True)
class VnCaseAdjudication:
    case_id: str
    passed: bool
    unjudged: bool
    reason: str
    reopenable: bool
    reopen_notes: tuple[str, ...]
    scored_case: ScoredCase


def adjudicate_vn_case(
    case: dict[str, Any],
    result: dict[str, Any],
    *,
    cache: Any | None = None,
    verify_pdf_io: bool = True,
    ocr_engine: Any | None = None,
) -> VnCaseAdjudication:
    """Strictly and independently adjudicate one Vietnam evaluation case into a `ScoredCase`."""
    cid = str(case["id"])
    exp_status = str(case.get("expected_status") or "VERIFIED")
    answerable = exp_status == "VERIFIED"

    got_status = str(result.get("status") or "ABSTAIN")
    answer_text = str(result.get("answer") or "")
    cells = list(result.get("cells") or [])
    sources = list(result.get("sources") or [])
    got_pages = [int(s["page"]) for s in sources if s.get("page") is not None]

    # Treat PARTIAL releases with emitted cells or citations as released so claims are NEVER hidden!
    released = got_status == "VERIFIED" or (got_status == "PARTIAL" and bool(cells or sources))

    # Extract independent gold expectations
    exp_source_ids: set[str] = set()
    if case.get("expected_source_id"):
        exp_source_ids.add(str(case["expected_source_id"]).strip())
    for sid in case.get("expected_source_ids") or []:
        if str(sid).strip():
            exp_source_ids.add(str(sid).strip())

    exp_shas: set[str] = set()
    if case.get("expected_pdf_sha256"):
        exp_shas.add(_norm_sha(case["expected_pdf_sha256"]))
    for h in case.get("expected_pdf_sha256s") or []:
        if _norm_sha(h):
            exp_shas.add(_norm_sha(h))

    exp_pages: set[int] = set()
    if case.get("expected_page") is not None:
        exp_pages.add(int(case["expected_page"]))
    for p in case.get("expected_pages") or []:
        exp_pages.add(int(p))

    exp_operands: list[dict[str, Any]] = list(case.get("expected_operands") or [])
    exp_narrative: dict[str, Any] | None = case.get("expected_narrative_support")
    has_single_num = ("expected_value" in case) or ("expected_display" in case)
    has_operands = bool(exp_operands)
    has_narrative = isinstance(exp_narrative, dict) and bool(exp_narrative)
    has_independent_gold = has_single_num or has_operands or has_narrative

    # Unanswerable / Trap case
    if not answerable:
        if released:
            cits = tuple(
                CitationAdjudication(citation_id=f"src{idx}", supports_claim=False)
                for idx, _ in enumerate(sources or [{}], 1)
            )
            sc = ScoredCase(
                case_id=cid,
                answerable=False,
                released=True,
                answer_exact=False,
                numeric_applicable=False,
                claims=(
                    ClaimAdjudication(
                        claim_id=f"{cid}:false_release",
                        supported_by_context=False,
                        supported_by_citation_set=False,
                        citations=cits,
                    ),
                ),
            )
            return VnCaseAdjudication(
                case_id=cid,
                passed=False,
                unjudged=False,
                reason=f"false_release_on_trap:{got_status}",
                reopenable=False,
                reopen_notes=("false_release_on_trap",),
                scored_case=sc,
            )
        passed = got_status == exp_status
        sc = ScoredCase(case_id=cid, answerable=False, released=False)
        return VnCaseAdjudication(
            case_id=cid,
            passed=passed,
            unjudged=False,
            reason="ok" if passed else f"status_mismatch:{got_status}!={exp_status}",
            reopenable=True,
            reopen_notes=("correctly_withheld",),
            scored_case=sc,
        )

    # Answerable case: if independent gold label is missing -> UNJUDGED (never falsely score True!)
    if not has_independent_gold:
        sc = ScoredCase(
            case_id=cid,
            answerable=True,
            released=released,
            answer_exact=None,
            numeric_applicable=False,
            claims=None,
        )
        return VnCaseAdjudication(
            case_id=cid,
            passed=False,
            unjudged=True,
            reason="missing_independent_gold_label",
            reopenable=False,
            reopen_notes=("unjudged",),
            scored_case=sc,
        )

    # Answerable but not released (false abstention)
    if not released:
        gold_page_ids = frozenset(f"p{p}" for p in exp_pages)
        ret = (
            RetrievalAdjudication(
                granularity="page",
                ranked_ids=tuple(),
                relevant_ids=gold_page_ids,
                gold_targets={"gold_page": gold_page_ids},
            )
            if gold_page_ids
            else None
        )
        sc = ScoredCase(
            case_id=cid,
            answerable=True,
            released=False,
            numeric_applicable=bool(has_single_num or has_operands),
            retrieval=ret,
        )
        return VnCaseAdjudication(
            case_id=cid,
            passed=False,
            unjudged=False,
            reason=f"not_released:{got_status}",
            reopenable=False,
            reopen_notes=(f"not_released:{got_status}",),
            scored_case=sc,
        )

    # Answerable AND released (VERIFIED or PARTIAL): strictly adjudicate sources, values/operands, narrative!
    reasons: list[str] = []
    reopen_notes: list[str] = []
    src_support_flags: list[bool] = []
    all_reopen_ok = bool(sources)

    # If single numeric non-ratio, we can pass expected_value to bbox reopen when 1 source
    single_reopen_val = str(case["expected_value"]) if ("expected_value" in case and len(sources) == 1) else None

    for idx, src in enumerate(sources):
        src_sid = str(src.get("source_id") or "").strip() or str(src.get("filing_id") or "").removeprefix("VN_DOC:").strip()
        src_pg = int(src["page"]) if src.get("page") is not None else -1
        reopen_ok, rnote = verify_vn_source_reopen(
            src,
            cache=cache,
            expected_pdf_sha256s=exp_shas or None,
            expected_source_ids=exp_source_ids or None,
            expected_value_str=single_reopen_val,
            ocr_engine=ocr_engine,
            verify_pdf_io=verify_pdf_io,
        )
        reopen_notes.append(f"src{idx + 1}:{rnote}")
        if not reopen_ok:
            all_reopen_ok = False
        pg_ok = (not exp_pages) or (src_pg in exp_pages)
        sid_ok = (not exp_source_ids) or (src_sid in exp_source_ids)
        src_support_flags.append(bool(reopen_ok and pg_ok and sid_ok))

    if not sources:
        reasons.append("no_sources_attached")
        all_reopen_ok = False
    if exp_pages and not exp_pages.issubset(set(got_pages)):
        reasons.append(f"missing_gold_pages:{sorted(exp_pages - set(got_pages))}")
    if exp_source_ids:
        got_sids = {
            str(s.get("source_id") or "").strip() or str(s.get("filing_id") or "").removeprefix("VN_DOC:").strip()
            for s in sources
        }
        if not exp_source_ids.issubset(got_sids):
            reasons.append(f"missing_gold_source_ids:{sorted(exp_source_ids - got_sids)}")

    # Adjudicate numeric values / operands / calculation
    numeric_applicable = bool(has_single_num or has_operands)
    val_ok = True
    company_ok = True
    metric_ok = True
    period_ok = True
    currency_ok = True
    scale_ok = True
    basis_ok = True
    calc_ok: bool | None = None

    if has_operands:
        calc_ok = True
        cell_by_issuer: dict[str, dict[str, Any]] = {}
        for c in cells:
            tk = str(c.get("ticker") or "").strip().upper()
            if tk:
                cell_by_issuer[tk] = c
        # Multi-issuer peer comparison vs same-issuer multi-version diff
        distinct_op_issuers = {str(op.get("issuer") or "").strip().upper() for op in exp_operands}
        if len(distinct_op_issuers) > 1:
            for op in exp_operands:
                op_tk = str(op["issuer"]).strip().upper()
                got_c = cell_by_issuer.get(op_tk)
                if got_c is None:
                    company_ok = False
                    val_ok = False
                    reasons.append(f"missing_operand_issuer:{op_tk}")
                    continue
                if _parse_decimal(got_c.get("value")) != _parse_decimal(op["value"]):
                    val_ok = False
                    reasons.append(f"operand_value_mismatch:{op_tk}:{got_c.get('value')}!={op['value']}")
                if op.get("period") and _norm_period(got_c.get("fiscal_period")) != _norm_period(op["period"]):
                    period_ok = False
                    reasons.append(f"operand_period_mismatch:{op_tk}")
                if op.get("unit") and _norm_unit(got_c.get("unit")) != _norm_unit(op["unit"]):
                    currency_ok = False
                    reasons.append(f"operand_unit_mismatch:{op_tk}")
            # Verify delta / spread if provided in expected_delta
            if "expected_delta" in case:
                exp_d = _parse_decimal(case["expected_delta"])
                if len(exp_operands) == 2:
                    v0 = _parse_decimal(cell_by_issuer.get(str(exp_operands[0]["issuer"]).upper(), {}).get("value"))
                    v1 = _parse_decimal(cell_by_issuer.get(str(exp_operands[1]["issuer"]).upper(), {}).get("value"))
                    if v0 is None or v1 is None or (v0 - v1) != exp_d:
                        calc_ok = False
                        reasons.append("comparison_delta_mismatch")
        else:
            # Same-issuer multi-version diff (e.g., SEC_SSI_DIFF): verify delta cell + both cited source values!
            if "expected_delta" in case:
                got_delta = _parse_decimal(cells[0].get("value")) if cells else None
                exp_delta = _parse_decimal(case["expected_delta"])
                if got_delta != exp_delta:
                    val_ok = False
                    calc_ok = False
                    reasons.append(f"diff_delta_mismatch:{got_delta}!={exp_delta}")
            src_by_sid = {
                str(s.get("source_id") or "").strip() or str(s.get("filing_id") or "").removeprefix("VN_DOC:").strip(): s
                for s in sources
            }
            for op in exp_operands:
                op_sid = str(op.get("source_id") or "").strip()
                s_match = src_by_sid.get(op_sid)
                if s_match is None:
                    val_ok = False
                    reasons.append(f"missing_diff_source:{op_sid}")
                    continue
                if op.get("page") is not None and int(s_match.get("page") or -1) != int(op["page"]):
                    val_ok = False
                    reasons.append(f"diff_source_page_mismatch:{op_sid}")
                # Confirm operand value appears in cell_text/quoted_span or answer
                op_val_digits = re.sub(r"\D", "", str(op["value"]))
                src_digits = re.sub(r"\D", "", str(s_match.get("cell_text") or s_match.get("quoted_span") or ""))
                if op_val_digits and op_val_digits not in src_digits:
                    val_ok = False
                    reasons.append(f"diff_operand_value_not_in_source:{op_sid}")
    elif has_single_num:
        c0 = cells[0] if cells else None
        if c0 is None:
            val_ok = False
            reasons.append("missing_numeric_cell")
        else:
            if "expected_value" in case:
                got_d = _parse_decimal(c0.get("value"))
                exp_d = _parse_decimal(case["expected_value"])
                if got_d is None or exp_d is None or got_d != exp_d:
                    val_ok = False
                    reasons.append(f"value_mismatch:{c0.get('value')}!={case['expected_value']}")
            if "expected_display" in case:
                calc_ok = True
                if str(c0.get("display_value") or "").strip() != str(case["expected_display"]).strip():
                    val_ok = False
                    calc_ok = False
                    reasons.append(f"display_mismatch:{c0.get('display_value')}!={case['expected_display']}")
            exp_issuer = str(case.get("issuer") or "").strip().upper()
            if exp_issuer and "," not in exp_issuer:
                got_tk = str(c0.get("ticker") or "").strip().upper()
                if got_tk and got_tk != exp_issuer:
                    company_ok = False
                    reasons.append(f"issuer_mismatch:{got_tk}!={exp_issuer}")
            if case.get("expected_period"):
                got_p = _norm_period(c0.get("fiscal_period"))
                exp_p = _norm_period(case["expected_period"])
                if got_p != exp_p:
                    period_ok = False
                    reasons.append(f"period_mismatch:{got_p}!={exp_p}")
            if case.get("expected_scope"):
                got_sc = _norm_scope(c0.get("reporting_scope"))
                exp_sc = _norm_scope(case["expected_scope"])
                if got_sc and got_sc != exp_sc:
                    basis_ok = False
                    reasons.append(f"scope_mismatch:{got_sc}!={exp_sc}")
            if case.get("expected_unit"):
                got_u = _norm_unit(c0.get("unit"))
                exp_u = _norm_unit(case["expected_unit"])
                if got_u != exp_u:
                    currency_ok = False
                    reasons.append(f"unit_mismatch:{got_u}!={exp_u}")
            if case.get("expected_metric_id"):
                if str(c0.get("metric_id") or "").strip() != str(case["expected_metric_id"]).strip():
                    metric_ok = False
                    reasons.append(f"metric_mismatch:{c0.get('metric_id')}!={case['expected_metric_id']}")

    # Adjudicate narrative support & polarity if specified
    narrative_ok = True
    if has_narrative and exp_narrative is not None:
        narr_ok, per_src_narr, narr_reason = _check_narrative_support(answer_text, sources, exp_narrative)
        narrative_ok = narr_ok
        if not narr_ok:
            reasons.append(narr_reason)
        for i in range(min(len(src_support_flags), len(per_src_narr))):
            src_support_flags[i] = src_support_flags[i] and per_src_narr[i]

    # Status must be VERIFIED for full pass (PARTIAL on an answerable case is NOT full exact!)
    if got_status != "VERIFIED":
        reasons.append(f"status_not_verified:{got_status}")

    num_checks: NumericChecks | None = None
    if numeric_applicable:
        num_checks = NumericChecks(
            values=bool(val_ok),
            company=bool(company_ok),
            metric=bool(metric_ok),
            period=bool(period_ok),
            currency=bool(currency_ok),
            scale=bool(scale_ok),
            reporting_basis=bool(basis_ok and all_reopen_ok),
            calculation=calc_ok,
        )

    cits = tuple(
        CitationAdjudication(
            citation_id=f"src{idx + 1}:p{sources[idx].get('page', 0)}",
            supports_claim=bool(src_support_flags[idx]),
        )
        for idx in range(len(sources))
    ) or (CitationAdjudication(citation_id="src_none", supports_claim=False),)

    all_cits_support = bool(sources) and all(src_support_flags)
    answer_exact = bool(
        got_status == "VERIFIED"
        and not reasons
        and all_reopen_ok
        and all_cits_support
        and narrative_ok
        and (num_checks is None or num_checks.exact)
    )

    claims = (
        ClaimAdjudication(
            claim_id=f"{cid}:main",
            supported_by_context=bool(answer_exact),
            supported_by_citation_set=bool(answer_exact and any(c.supports_claim for c in cits)),
            citations=cits,
        ),
    )

    ret_adj = None
    if exp_pages:
        gold_p_ids = frozenset(f"p{p}" for p in exp_pages)
        ranked_p_ids = tuple(dict.fromkeys(f"p{p}" for p in got_pages))
        ret_adj = RetrievalAdjudication(
            granularity="page",
            ranked_ids=ranked_p_ids,
            relevant_ids=gold_p_ids,
            gold_targets={"gold_page": gold_p_ids},
        )

    sc = ScoredCase(
        case_id=cid,
        answerable=True,
        released=True,
        answer_exact=answer_exact,
        numeric_applicable=numeric_applicable,
        numeric_checks=num_checks,
        claims=claims,
        retrieval=ret_adj,
    )
    return VnCaseAdjudication(
        case_id=cid,
        passed=answer_exact,
        unjudged=False,
        reason="ok" if answer_exact else ";".join(reasons or ["adjudication_failed"]),
        reopenable=bool(all_reopen_ok and all_cits_support),
        reopen_notes=tuple(reopen_notes),
        scored_case=sc,
    )


def verify_sec_citation_against_gold(
    source: dict[str, Any],
    gold: dict[str, Any],
    *,
    quoted_spans: Sequence[str] = (),
) -> tuple[bool, str]:
    """Independently verify one SEC citation dict against gold accession, concept, period, dimensions, unit, and locator."""
    acc = str(source.get("accession") or "").strip()
    url = str(source.get("url") or source.get("official_url") or "").strip()
    has_row_or_passage = bool(
        source.get("quoted_span")
        or source.get("row_label")
        or source.get("table_row") is not None
        or source.get("xbrl_concept")
        or source.get("locator")
    )
    if not (acc and url and has_row_or_passage):
        return False, "incomplete_sec_locator"

    gold_accs = {str(a).strip() for a in (gold.get("expected_accessions") or []) if str(a).strip()}
    if gold_accs and acc not in gold_accs:
        return False, f"accession_mismatch:{acc}"

    gold_concepts = {str(c).strip().casefold() for c in (gold.get("expected_xbrl_concepts") or []) if str(c).strip()}
    src_concept = str(source.get("xbrl_concept") or "").strip().casefold()
    if gold_concepts and src_concept and src_concept not in gold_concepts:
        return False, f"concept_mismatch:{src_concept}"

    gold_period = _norm_period(gold.get("expected_period"))
    src_period = _norm_period(source.get("period") or source.get("fiscal_period"))
    if gold_period and src_period and src_period != gold_period:
        # Allow YTD/FY component periods when computing standalone Q4 or TTM derived metrics
        if not (gold_period.startswith("Q4 ") or "TTM" in gold_period or "MEAN" in gold_period):
            return False, f"period_mismatch:{src_period}!={gold_period}"

    gold_unit = _norm_unit(gold.get("expected_unit"))
    src_unit = _norm_unit(source.get("unit"))
    if gold_unit and src_unit and gold_unit not in {"%", "pp"} and src_unit != gold_unit:
        return False, f"unit_mismatch:{src_unit}!={gold_unit}"

    gold_dims = gold.get("expected_dimensions")
    if isinstance(gold_dims, dict) and gold_dims:
        src_dims = source.get("dimensions") or {}
        if not isinstance(src_dims, dict):
            return False, "missing_expected_dimensions"
        for k, v in gold_dims.items():
            if _norm_text(src_dims.get(k)) != _norm_text(v):
                return False, f"dimension_mismatch:{k}"

    gold_spans = [str(s).strip() for s in (gold.get("expected_spans") or []) if str(s).strip()]
    if gold_spans:
        candidate_spans = [str(source.get("quoted_span") or "").strip(), *[str(q).strip() for q in quoted_spans if str(q).strip()]]
        cand_norms = [_norm_text(s) for s in candidate_spans if s]
        matched = False
        for gs in gold_spans:
            gs_norm = _norm_text(gs)
            gs_toks = [t for t in re.findall(r"[a-z0-9]+", gs_norm) if len(t) >= 3]
            for cn in cand_norms:
                if gs_norm in cn or (gs_toks and sum(1 for t in gs_toks if t in cn) / len(gs_toks) >= 0.70):
                    matched = True
                    break
            if matched:
                break
        if not matched:
            return False, "narrative_span_unsupported"

    return True, "ok"


def count_independent_sec_supporting_citations(
    sources: Sequence[dict[str, Any]],
    gold: dict[str, Any] | None,
    *,
    quoted_spans: Sequence[str] = (),
) -> tuple[int, list[str]]:
    """Count how many SEC citations actually pass independent gold verification (never blindly `len(sources)`)."""
    if not sources:
        return 0, ["no_sources"]
    if gold is None:
        return 0, ["no_independent_gold"]
    supported = 0
    reasons: list[str] = []
    for idx, src in enumerate(sources, 1):
        ok, reason = verify_sec_citation_against_gold(src, gold, quoted_spans=quoted_spans)
        if ok:
            supported += 1
        else:
            reasons.append(f"src{idx}:{reason}")
    return supported, reasons
