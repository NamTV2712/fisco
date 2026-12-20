"""Typed bilingual query planner and stable evidence fingerprinting for Live SEC (M6)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from src.decision.capability_registry import CapabilityDecision, resolve_capability
from src.ingestion.company_facts import (
    ORIGINAL_REPORTING_EN_VI_RE,
    REVISED_REPORTING_EN_VI_RE,
    RevisionPolicy,
    normalize_currency,
    requested_currencies,
)
from src.retrieval.canonical_json import canonical_json_bytes


# Canonical metric catalog supporting M6 + M7 8-KPI peer grid (EN + VI paraphrases).
# Ordered longest/most-specific first so compound metrics never double-match bare sub-phrases.
METRIC_SPECS: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    (
        "rd_to_revenue",
        "R&D expense as a percentage of revenue",
        "tỷ lệ chi phí R&D trên doanh thu",
        re.compile(
            r"\b(?:r\s*&\s*d|research\s+and\s+development)(?:\s+expenses?)?\s+"
            r"(?:as\s+a\s+percentage\s+of|%\s+of|to|over|/\s*)\s*(?:total\s+)?(?:revenue|net\s+sales|sales)\b|"
            r"\bwhat\s+(?:percentage|percent|%)\s+of\s+(?:total\s+)?(?:revenue|net\s+sales|sales)\s+"
            r"(?:was|were|is)\s+(?:[a-z0-9&.'’\s]{0,30}?)?(?:r\s*&\s*d|research\s+and\s+development)(?:\s+expenses?)?\b|"
            r"(?:chi\s+phí\s+)?(?:r\s*&\s*d|nghiên\s+cứu\s+và\s+phát\s+triển)[^?.]{0,60}?"
            r"(?:chiếm\s+bao\s+nhiêu\s+(?:phần\s+trăm|%)|trên|so\s+với)\s*(?:tổng\s+)?doanh\s+thu|"
            r"tỷ\s+lệ\s+(?:chi\s+phí\s+)?(?:r\s*&\s*d|nghiên\s+cứu\s+và\s+phát\s+triển)\s*(?:trên|/)\s*doanh\s+thu",
            re.I,
        ),
    ),
    (
        "yoy_revenue_growth",
        "year-over-year revenue growth",
        "tăng trưởng doanh thu theo năm",
        re.compile(
            r"\b(?:yoy|year[- ]over[- ]year)\s+(?:revenue|net\s+sales|sales)\s+growth\b|"
            r"\b(?:revenue|sales)\s+(?:yoy|year[- ]over[- ]year)\s+growth\b|"
            r"\btăng\s+trưởng\s+doanh\s+thu(?:\s+(?:so\s+với\s+cùng\s+kỳ|theo\s+năm|yoy))?\b",
            re.I,
        ),
    ),
    (
        "operating_margin",
        "operating margin",
        "biên lợi nhuận hoạt động",
        re.compile(
            r"\boperating\s+(?:income\s+)?margin\b|"
            r"\bbiên\s+lợi\s+nhuận\s+hoạt\s+động\b",
            re.I,
        ),
    ),
    (
        "gross_margin",
        "gross margin",
        "biên lợi nhuận gộp",
        re.compile(
            r"\bgross\s+(?:profit\s+)?margin\b|"
            r"\bbiên\s+lợi\s+nhuận\s+gộp\b",
            re.I,
        ),
    ),
    (
        "operating_cash_flow",
        "operating cash flow",
        "dòng tiền hoạt động",
        re.compile(
            r"\b(?:operating\s+cash\s+flow|cash\s+flow\s+from\s+operations|cash\s+provided\s+by\s+operating\s+activities)\b|"
            r"\bdòng\s+tiền\s+(?:từ\s+hoạt\s+động\s+kinh\s+doanh|hoạt\s+động)\b",
            re.I,
        ),
    ),
    (
        "cost_of_revenue",
        "cost of revenue",
        "giá vốn hàng bán",
        re.compile(
            r"\b(?:cost\s+of\s+(?:revenue|goods\s+sold|sales)|cogs)\b|"
            r"\bgiá\s+vốn(?:\s+hàng\s+bán)?\b",
            re.I,
        ),
    ),
    (
        "operating_income",
        "operating income",
        "lợi nhuận hoạt động",
        re.compile(
            r"\b(?:operating\s+income|income\s+from\s+operations|operating\s+profit)\b|"
            r"\blợi\s+nhuận\s+hoạt\s+động\b",
            re.I,
        ),
    ),
    (
        "total_assets",
        "total assets",
        "tổng tài sản",
        re.compile(r"\b(?:total\s+assets|tổng\s+tài\s+sản)\b", re.I),
    ),
    (
        "total_liabilities",
        "total liabilities",
        "tổng nợ phải trả",
        re.compile(r"\b(?:total\s+liabilities|tổng\s+nợ\s+phải\s+trả)\b", re.I),
    ),
    (
        "cash_and_equivalents",
        "cash and cash equivalents",
        "tiền và tương đương tiền",
        re.compile(r"\b(?:cash\s+and\s+(?:cash\s+)?equivalents|tiền\s+và\s+tương\s+đương\s+tiền)\b", re.I),
    ),
    (
        "current_assets",
        "current assets",
        "tài sản ngắn hạn",
        re.compile(r"\b(?:current\s+assets|tài\s+sản\s+ngắn\s+hạn)\b", re.I),
    ),
    (
        "current_liabilities",
        "current liabilities",
        "nợ ngắn hạn",
        re.compile(r"\b(?:current\s+liabilities|nợ\s+ngắn\s+hạn)\b", re.I),
    ),
    (
        "stockholders_equity",
        "stockholders' equity",
        "vốn chủ sở hữu",
        re.compile(r"\b(?:stockholders['’]?\s+equity|shareholders['’]?\s+equity|vốn\s+chủ\s+sở\s+hữu)\b", re.I),
    ),
    (
        "net_income",
        "net income",
        "lợi nhuận ròng",
        re.compile(r"\b(?:net\s+income|net\s+earnings|lợi\s+nhuận\s+(?:ròng|thuần))\b", re.I),
    ),
    (
        "current_ratio",
        "current ratio",
        "hệ số thanh toán hiện hành",
        re.compile(r"\bcurrent\s+ratio\b|(?<!\w)hệ\s+số\s+thanh\s+toán\s+hiện\s+hành(?!\w)", re.I),
    ),
    (
        "quick_ratio",
        "quick ratio",
        "hệ số thanh toán nhanh",
        re.compile(r"\b(?:quick\s+ratio|acid[- ]test\s+ratio)\b|(?<!\w)hệ\s+số\s+thanh\s+toán\s+nhanh(?!\w)", re.I),
    ),
    (
        "research_and_development_expense",
        "research and development expense",
        "chi phí nghiên cứu và phát triển (R&D)",
        re.compile(
            r"\b(?:r\s*&\s*d(?:\s+expenses?)?|research\s+and\s+development(?:\s+expenses?)?)\b|"
            r"(?<!\w)(?:chi\s+phí\s+)?(?:r\s*&\s*d|nghiên\s+cứu\s+và\s+phát\s+triển)(?!\w)",
            re.I,
        ),
    ),
    (
        "free_cash_flow",
        "free cash flow",
        "dòng tiền tự do",
        re.compile(r"\b(?:free\s+cash\s+flow|fcf)\b|(?<!\w)dòng\s+tiền\s+tự\s+do(?!\w)", re.I),
    ),
    (
        "dividends_paid",
        "cash dividends paid",
        "cổ tức đã chi trả",
        re.compile(
            r"\b(?:payments?\s+of\s+(?:cash\s+)?dividends?|(?:cash\s+)?dividends?\s+(?:paid|payments?)|"
            r"(?:pay|paid|pays|paying)\s+(?:out\s+)?(?:in\s+)?(?:cash\s+)?dividends?|"
            r"cổ\s+tức\s+(?:đã\s+)?(?:chi\s+)?trả|(?:chi\s+)?trả\s+cổ\s+tức)\b",
            re.I,
        ),
    ),
    (
        "capital_expenditures",
        "capital expenditures",
        "chi phí vốn",
        re.compile(r"\b(?:capital\s+expenditures?|capex|chi\s+phí\s+vốn)\b", re.I),
    ),
    (
        "revenue",
        "revenue",
        "doanh thu",
        re.compile(r"\b(?:total\s+revenues?|net\s+sales|revenues?|doanh\s+thu)\b", re.I),
    ),
)

METRIC_LABELS: dict[str, tuple[str, str]] = {
    mid: (en, vi) for mid, en, vi, _ in METRIC_SPECS
}

DERIVED_METRICS = frozenset({
    "gross_margin",
    "operating_margin",
    "yoy_revenue_growth",
    "free_cash_flow",
    "quick_ratio",
    "rd_to_revenue",
    "current_ratio",
    "ttm_free_cash_flow",
})

# --- Scope, Narrative Topic, Window & Full-Question Accounting Detectors (EN + VI) ---

_NARRATIVE_INTENT_RE = re.compile(
    r"\b(?:what\s+did\s+.{1,40}?\s+say\s+about|what\s+does\s+.{1,40}?\s+say\s+about|"
    r"risk\s+factors?|tariff\s+risks?|tariffs?|trade\s+restrictions?|litigation|legal\s+proceedings?|"
    r"lawsuits?|supply\s+chain|guidance|outlook|strategy|commentary|disclos(?:e|ed|ure)\s+about)\b|"
    r"(?:nói\s+gì\s+về|rủi\s+ro|thuế\s+quan|kiện\s+tụng|tranh\s+chấp\s+pháp\s+lý|chuỗi\s+cung\s+ứng|chiến\s+lược|triển\s+vọng)",
    re.I,
)

_NARRATIVE_TOPICS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("tariff_risk", re.compile(r"\b(?:tariffs?|trade\s+war|import\s+dut(?:y|ies)|customs\s+dut(?:y|ies))\b|thuế\s+quan", re.I)),
    ("legal_proceedings", re.compile(r"\b(?:litigation|legal\s+proceedings?|lawsuits?|antitrust)\b|kiện\s+tụng|pháp\s+lý", re.I)),
    ("supply_chain_risk", re.compile(r"\bsupply\s+chain\b|chuỗi\s+cung\s+ứng", re.I)),
    ("risk_factors", re.compile(r"\brisk(?:s|\s+factors?)?\b|rủi\s+ro", re.I)),
    ("management_outlook", re.compile(r"\b(?:guidance|outlook|forecast|expectations?)\b|triển\s+vọng|dự\s+báo", re.I)),
    ("business_strategy", re.compile(r"\b(?:strategy|ai\s+strategy|commentary)\b|chiến\s+lược", re.I)),
)

_SCOPE_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "product_category",
        "Services",
        re.compile(
            r"\bservices?\s+(?:revenue|net\s+sales|sales|gross\s+margin|margin)\b|"
            r"\b(?:revenue|net\s+sales|sales)\s+(?:from|of|for)\s+services?\b|"
            r"doanh\s+thu\s+(?:mảng\s+)?(?:services?|dịch\s+vụ)|"
            r"(?:mảng|nhóm)\s+(?:services?|dịch\s+vụ)",
            re.I,
        ),
    ),
    (
        "product_category",
        "Products",
        re.compile(
            r"\bproducts?\s+(?:revenue|net\s+sales|sales|gross\s+margin|margin)\b|"
            r"\b(?:revenue|net\s+sales|sales)\s+(?:from|of|for)\s+products?\b|"
            r"doanh\s+thu\s+(?:mảng\s+)?(?:products?|sản\s+phẩm)",
            re.I,
        ),
    ),
    (
        "product_category",
        "iPhone",
        re.compile(r"\biphone\s+(?:revenue|net\s+sales|sales)\b|doanh\s+thu\s+iphone", re.I),
    ),
    (
        "segment",
        "AWS",
        re.compile(
            r"\b(?:aws|amazon\s+web\s+services)\b",
            re.I,
        ),
    ),
    (
        "geography",
        "Greater China",
        re.compile(r"\b(?:greater\s+china|china)\s+(?:revenue|net\s+sales|sales)\b|doanh\s+thu\s+(?:tại\s+)?trung\s+quốc", re.I),
    ),
    (
        "geography",
        "Americas",
        re.compile(r"\bamericas\s+(?:revenue|net\s+sales|sales)\b|doanh\s+thu\s+(?:tại\s+)?châu\s+mỹ", re.I),
    ),
    (
        "geography",
        "Europe",
        re.compile(r"\beurope\s+(?:revenue|net\s+sales|sales)\b|doanh\s+thu\s+(?:tại\s+)?châu\s+âu", re.I),
    ),
)

_FOUR_QUARTER_WINDOW_RE = re.compile(
    r"\b(?:ttm|trailing\s+(?:twelve|12)\s+months?|trailing\s+(?:four|4)\s+quarters?|"
    r"(?:four|4)[- ]quarter|last\s+(?:four|4)\s+quarters?|rolling\s+(?:four|4)\s+quarters?)\b|"
    r"(?:4\s+quý(?:\s+gần\s+nhất|\s+liên\s+tiếp)?|bốn\s+quý|12\s+tháng\s+gần\s+nhất)",
    re.I,
)

_MEAN_AGG_RE = re.compile(
    r"\b(?:mean|average|avg)\s+(?:(?:annual|quarterly|operating|gross|profit)\s+)*(?:margin|revenue|fcf|free\s+cash\s+flow)\b|"
    r"trung\s+bình\s+(?:biên|doanh\s+thu)",
    re.I,
)

_COMPOUND_RATIO_RE = re.compile(
    r"\b(?:what\s+(?:percentage|percent|%)\s+of|as\s+a\s+(?:percentage|percent|%)\s+of|ratio\s+of\s+.+?\s+to)\b|"
    r"(?:chiếm\s+bao\s+nhiêu\s+(?:phần\s+trăm|%)|tỷ\s+lệ\s+.+?\s+(?:trên|so\s+với))",
    re.I,
)

_NON_GAAP_BASIS_RE = re.compile(
    r"\b(?:non[- ]?gaap|adjusted\s+ebitda|adjusted\s+operating|adjusted\s+eps|core\s+eps)\b",
    re.I,
)
_EXPLICIT_SEGMENT_CUE_RE = re.compile(
    r"\b(?:segment|division|business\s+unit|product\s+line|geography|region)\b|"
    r"(?:mảng|phân\s+khúc|bộ\s+phận|khu\s+vực)",
    re.I,
)
_UNHANDLED_COMPOSITE_METRIC_RE = re.compile(
    r"\b(?:ebitda|ebitdar|turnover\s+ratio|(?:inventory|asset|receivables?|payables?|fixed\s+asset)\s+turnover|"
    r"days\s+(?:payable|sales|inventory)\s+outstanding|dpo|dso|dio|cash\s+conversion\s+cycle|"
    r"return\s+on\s+(?:assets|equity|invested\s+capital)|roa|roe|roic|interest\s+coverage|"
    r"debt[- ]to[- ]equity|net\s+debt|dividend\s+payout|retention\s+ratio|effective\s+tax\s+rate|"
    r"working\s+capital|(?:less|minus)\s+capex|capex\s+as\s+a\s+(?:%|percent))\b",
    re.I,
)
_DRIVER_OR_TREND_ANALYSIS_RE = re.compile(
    r"\b(?:what\s+drove|drivers?\s+of|improving\s+[^?.]{0,45}(?:margin|profile|trend)|"
    r"declining\s+[^?.]{0,45}(?:margin|profile|trend)|not\s+a\s+useful\s+metric)\b|"
    r"(?:tại\s+sao\s+biên[^?.]{0,40}thay\s+đổi|nguyên\s+nhân\s+biên[^?.]{0,40}(?:tăng|giảm|biến\s+động))",
    re.I,
)


def extract_scope_from_question(question: str) -> tuple[str, str | None]:
    scopes = extract_requested_scopes(question)
    return scopes[0] if scopes else ("consolidated", None)


_SCOPE_LABELS = {
    "geography": {
        "Greater China": ("greater china", "trung quốc"), "Japan": ("japan", "nhật bản"),
        "Europe": ("europe", "châu âu"), "Americas": ("americas", "châu mỹ"),
        "Rest of Asia Pacific": ("rest of asia pacific", "phần còn lại của châu á thái bình dương"),
    },
    "product_category": {
        "Services": ("services", "dịch vụ"), "Products": ("products", "sản phẩm"),
        "iPhone": ("iphone",), "Mac": ("mac",), "iPad": ("ipad",),
    },
    "segment": {"AWS": ("aws", "amazon web services")},
}


def extract_requested_scopes(question: str) -> tuple[tuple[str, str], ...]:
    """Retain every requested member. Unknown named regions must still bind a filing dimension."""
    found = {(kind, label) for kind, label, pat in _SCOPE_PATTERNS if pat.search(question)}
    for kind, labels in _SCOPE_LABELS.items():
        for label, aliases in labels.items():
            if any(re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", question, re.I) for alias in aliases):
                if label != "Services" or not re.search(r"amazon web services", question, re.I):
                    found.add((kind, label))
    for m in re.finditer(
        r"\b(?i:in|tại|ở|region of|region named|segment named)\s+([A-ZÀ-Ỹ][\w'-]*(?:\s+[A-ZÀ-Ỹ][\w'-]*){0,3})", question,
    ):
        label = re.split(r"\s+(?:Q[1-4]|FY\d|USD|EUR)", m[1])[0].strip()
        if (not label or re.match(r"^(?:Q[1-4]|FY\s*\d|CIK|SEC|GAAP|USD|EUR|GBP|JPY)\b", label, re.I)
                or re.match(r"^(?:Q[1-4]|FY)\d*", label)
                or normalize_currency(label) or label.casefold() in {"english", "vietnamese"}):
            continue
        if not any(label.casefold() in {a.casefold() for a in aliases}
                   for labels in _SCOPE_LABELS.values() for aliases in labels.values()):
            found.add(("geography", label))
    return tuple(sorted(found))


_CAGR = re.compile(r"\b(?:cagr|compound(?:ed)? annual growth(?: rate)?|annualized growth|tăng trưởng kép)\b", re.I)


def requested_aggregation(question: str, metrics: tuple[str, ...]) -> str | None:
    if _CAGR.search(question):
        return "cagr"
    if _MEAN_AGG_RE.search(question) or re.search(r"biên.{0,30}trung bình", question, re.I):
        return "mean_of_ratios" if len(metrics) == 1 and metrics[0] in {"operating_margin", "gross_margin"} else "unsupported_mean"
    if extract_window_quarters(question) == 4 and metrics == ("free_cash_flow",):
        return "rolling_4q_sum"
    return None


def independent_narrative_metrics(question: str) -> tuple[str, ...]:
    """A topic can mention revenue without requesting a number. Preserve separately requested clauses."""
    # A financial comparison embedded in a strategy question still needs the numbers.
    if extract_narrative_topic(question) == "business_strategy" and _COMPARE_RE.search(question):
        return extract_metrics_from_question(question)
    clauses = re.split(r"\s+(?:and|và)\s+(?=(?:what|how|give|report|compare|doanh thu|cho biết|nêu|.*?nói gì))|[;?]", question, flags=re.I)
    return tuple(sorted({m for clause in clauses if not extract_narrative_topic(clause)
                         for m in extract_metrics_from_question(clause)}))


def extract_narrative_topic(question: str) -> str | None:
    """Return canonical narrative topic ID when the question asks for qualitative/disclosure commentary."""
    metrics = extract_metrics_from_question(question)
    if metrics == ("gross_margin",) and re.search(
        r"\b(?:drivers?|drove|factors?|why|explain|nguyên nhân|giải trình|vì sao|yếu tố|tại sao)\b", question, re.I
    ):
        return "gross_margin_drivers"
    if not _NARRATIVE_INTENT_RE.search(question):
        return None
    for topic_id, pat in _NARRATIVE_TOPICS:
        if pat.search(question):
            return topic_id
    return "general_disclosure"


def extract_window_quarters(question: str) -> int:
    """Detect trailing four-quarter / TTM requests so 4Q requests never release 1Q values."""
    if _FOUR_QUARTER_WINDOW_RE.search(question):
        return 4
    return 1


def extract_accounting_basis(question: str) -> str:
    """Detect explicit Non-GAAP requests separately from original-vs-revised filing policy."""
    if _NON_GAAP_BASIS_RE.search(question):
        return "Non-GAAP"
    return "GAAP"


def assess_question_accounting(
    question: str,
    *,
    metrics: tuple[str, ...],
    scope: str,
    topic: str | None,
    window_quarters: int,
    accounting_basis: str,
    entity_count: int | None = None,
    period_count: int | None = None,
) -> tuple[bool, tuple[str, ...]]:
    """Determine whether a bare deterministic lookup accounts for the WHOLE question."""
    unaccounted: list[str] = []
    if topic is not None:
        unaccounted.append(f"narrative_topic:{topic}")
    if scope != "consolidated":
        unaccounted.append(f"non_consolidated_scope:{scope}")
    elif topic is None and metrics and _EXPLICIT_SEGMENT_CUE_RE.search(question):
        unaccounted.append("unrecognized_segment_scope")
    if (
        entity_count is not None
        and _COMPARE_RE.search(question)
        and entity_count < 2
        and (period_count is None or period_count < 2)
        and len(metrics) < 2
    ):
        unaccounted.append("comparison_missing_peer")
    if window_quarters > 1 and "ttm_free_cash_flow" not in metrics:
        unaccounted.append(f"multi_quarter_window:{window_quarters}")
    if accounting_basis != "GAAP":
        unaccounted.append(f"accounting_basis:{accounting_basis}")
    if requested_aggregation(question, metrics) == "unsupported_mean":
        unaccounted.append("mean_aggregation_requested")
    if _COMPOUND_RATIO_RE.search(question) and not any(
        m in {"rd_to_revenue", "operating_margin", "gross_margin", "quick_ratio", "current_ratio"}
        for m in metrics
    ):
        unaccounted.append("unhandled_compound_ratio")
    if topic is None and _UNHANDLED_COMPOSITE_METRIC_RE.search(question):
        unaccounted.append("unhandled_composite_formula")
    if topic is None and _DRIVER_OR_TREND_ANALYSIS_RE.search(question):
        unaccounted.append("driver_or_trend_analysis_required")
    return (len(unaccounted) == 0, tuple(unaccounted))

_COMPARE_RE = re.compile(
    r"\b(?:compare|comparison|versus|vs\.?|between|so\s+sánh|đối\s+chiếu)\b",
    re.I,
)
_LATEST_EN_RE = re.compile(r"\b(?:latest|most\s+recent|current|newest)\b", re.I)
_LATEST_VI_RE = re.compile(r"\b(?:mới\s+nhất|gần\s+nhất|hiện\s+tại)\b", re.I)
_AS_ORIGINALLY_RE = ORIGINAL_REPORTING_EN_VI_RE
_REVISED_LATEST_RE = REVISED_REPORTING_EN_VI_RE
_CREDIT_FACILITY_RE = re.compile(
    r"\b(?:credit\s+facilit(?:y|ies)|credit\s+agreement|revolving\s+credit|hạn\s+mức\s+tín\s+dụng)\b",
    re.I,
)
_ADVISORY_INTENT_RE = re.compile(
    r"\b(?:should\s+i\s+(?:buy|sell|hold|invest)|worth\s+(?:buying|investing)|good\s+(?:buy|investment|stock\s+to\s+buy)|"
    r"buy\s+or\s+sell|price\s+(?:target|prediction|forecast)|will\s+\w+\s+stock\s+(?:go\s+up|rise|fall)|"
    r"recommend\s+(?:buying|selling))\b|"
    r"(?:có\s+nên\s+(?:mua|bán|đầu\s+tư|nắm\s+giữ)|nên\s+(?:mua|bán)\s+cổ\s+phiếu|"
    r"khuyến\s+nghị\s+(?:mua|bán|đầu\s+tư)|dự\s+(?:báo|đoán)\s+giá\s+cổ\s+phiếu|có\s+đáng\s+(?:mua|đầu\s+tư))",
    re.I,
)


def is_advisory_question(question: str) -> bool:
    """Detect buy/sell investment advice or stock-price prediction requests."""
    return bool(_ADVISORY_INTENT_RE.search(question or ""))

# Explicit period patterns (EN + VI)
_QUARTER_FY_EN_RE = re.compile(
    r"\bQ([1-4])\s*(YTD\s+)?(?:FY\s*|fiscal\s+(?:year\s+)?)?((?:19|20)\d{2})\b",
    re.I,
)
_FY_QUARTER_EN_RE = re.compile(
    r"\b(?:FY\s*|fiscal\s+(?:year\s+)?)((?:19|20)\d{2})\s*Q([1-4])(\s+YTD)?\b",
    re.I,
)
_QUARTER_VI_RE = re.compile(
    r"\bquý\s*([1-4])\s*(?:(lũy\s+kế|ytd)\s+)?(?:năm\s+tài\s+chính\s+|fy\s*|năm\s+)?((?:19|20)\d{2})\b",
    re.I,
)
_FY_EN_RE = re.compile(
    r"\b(?:FY\s*|fiscal\s+year\s+)((?:19|20)\d{2})\b",
    re.I,
)
_FY_VI_RE = re.compile(
    r"\bnăm\s+(?:tài\s+chính\s+)?((?:19|20)\d{2})\b",
    re.I,
)

# Common issuer aliases that map unambiguously to SEC tickers
_KNOWN_ISSUER_ALIASES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bcisco(?:\s+systems(?:,\s*inc\.?)?)?\b|\bCSCO\b", re.I), "CSCO"),
    (re.compile(r"\bpepsico(?:,\s*inc\.?)?\b|\bPEP\b", re.I), "PEP"),
    (re.compile(r"\bprocter\s*(?:&|and)\s*gamble\b|\bP&G\b", re.I), "PG"),
    (re.compile(r"\bperformance\s+food\s+group\b|\bPFGC\b", re.I), "PFGC"),
    (re.compile(r"\bapple(?:\s+inc\.?)?\b|\bAAPL\b", re.I), "AAPL"),
    (re.compile(r"\bmicrosoft(?:\s+corp(?:oration)?)?\b|\bMSFT\b", re.I), "MSFT"),
)

_NON_ISSUER_WORDS = frozenset({
    "cagr", "what", "how", "when", "where", "which", "who", "did", "does", "were", "was", "is", "are",
    "here", "there", "that", "this", "it", "today", "company", "firm", "issuer",
    "compare", "comparison", "between", "versus", "vs", "and", "or", "for", "of", "in", "on", "to", "from",
    "the", "its", "their", "sec", "edgar", "form", "item", "fy", "q1", "q2", "q3", "q4", "ytd",
    "usd", "eur", "gbp", "jpy", "cad", "aud", "chf", "cny", "inr",
    "revenue", "revenues", "sales", "operating", "margin", "income", "gross", "profit", "cost",
    "assets", "total", "cash", "flow", "latest", "reported", "fiscal", "year", "quarter",
    "may", "june", "july", "april", "march", "january", "february", "august", "september",
    "october", "november", "december",
    "so", "sánh", "doanh", "thu", "lợi", "nhuận", "biên", "hoạt", "động", "quý", "năm", "tài", "chính", "của", "và",
})

_NON_ISSUER_TOKEN_RE = re.compile(
    r"\b(?:revenue|revenues|operating|margin|gross|assets|liabilities|equity|income|cash|flow|"
    r"cost|sales|growth|latest|reported|fiscal|quarter|year|compare|versus|vs|for|in|on|during|"
    r"doanh|thu|lợi|nhuận|biên|quý|năm|tài|chính|trong)\b",
    re.I,
)


@dataclass(frozen=True)
class LiveSecPeriodSpec:
    mode: str  # "explicit" | "latest" | "unspecified"
    fiscal_period: str | None = None  # e.g. "Q2 FY2025", "Q2 YTD FY2025", "FY2025"
    quarter: str | None = None
    year: int | None = None
    year_to_date: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "fiscal_period": self.fiscal_period,
            "quarter": self.quarter,
            "year": self.year,
            "year_to_date": self.year_to_date,
        }


@dataclass(frozen=True)
class LiveSecCellPlan:
    cell_id: str
    issuer_query: str
    cik: str | None
    ticker: str | None
    company: str | None
    metric_id: str
    metric_label_en: str
    metric_label_vi: str
    period: LiveSecPeriodSpec
    requested_currency: str | None
    revision_policy: str  # "AS_REPORTED" | "LATEST"
    entity_status: str = "resolved"  # "resolved" | "missing" | "ambiguous" | "reserved"
    entity_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "cell_id": self.cell_id,
            "issuer_query": self.issuer_query,
            "cik": self.cik,
            "ticker": self.ticker,
            "company": self.company,
            "metric_id": self.metric_id,
            "period": self.period.to_dict(),
            "requested_currency": self.requested_currency,
            "revision_policy": self.revision_policy,
            "entity_status": self.entity_status,
            "entity_reason": self.entity_reason,
        }


@dataclass(frozen=True)
class LiveSecPlan:
    operation: str  # "lookup" | "compare" | "disclosure_credit_facility" | "narrative_qa" | "unsupported"
    entities: tuple[str, ...]
    metrics: tuple[str, ...]
    periods: tuple[LiveSecPeriodSpec, ...]
    requested_currency: str | None
    reporting_basis: str  # "as_originally_reported" | "latest_known_by_cutoff"
    knowledge_as_of: str
    required_cells: tuple[LiveSecCellPlan, ...]
    unresolved_entities: tuple[str, ...] = ()
    scope: str = "consolidated"  # "consolidated" | "product_category" | "segment" | "geography"
    scope_label: str | None = None
    requested_form: str | None = None
    topic: str | None = None
    window_quarters: int = 1
    accounting_basis: str = "GAAP"  # "GAAP" | "Non-GAAP"
    question_fully_accounted: bool = True
    unaccounted_clauses: tuple[str, ...] = ()
    dimensions: tuple[tuple[str, str], ...] = ()
    aggregation: str | None = None
    definition_basis: str = "standardized"
    concept_query: str | None = None
    narrative_query: str | None = None

    @property
    def submission_start(self) -> date | None:
        # An early fiscal quarter can fall in the calendar year before its FY label.
        years = [p.year for p in self.periods if p.mode == "explicit" and p.year]
        return date(min(years) - 1, 1, 1) if years else None

    def to_canonical_dict(self) -> dict[str, Any]:
        """Language-independent canonical plan dictionary (EN and VI paraphrases produce identical output)."""
        out: dict[str, Any] = {
            "schema": "filingscope-live-sec-plan-v1",
            "operation": self.operation,
            "entities": list(self.entities),
            "metrics": list(self.metrics),
            "periods": [p.to_dict() for p in self.periods],
            "requested_currency": self.requested_currency,
            "reporting_basis": self.reporting_basis,
            "knowledge_as_of": self.knowledge_as_of,
            "required_cells": [c.to_dict() for c in self.required_cells],
            "unresolved_entities": list(self.unresolved_entities),
        }
        # Include extended intent fields canonically whenever non-default (preserves existing simple-lookup hashes
        # while guaranteeing distinct canonical plan_sha256 for scoped, narrative, compound, or windowed questions!)
        if self.scope != "consolidated" or self.scope_label is not None:
            out["scope"] = self.scope
            out["scope_label"] = self.scope_label
        if self.requested_form:
            out["requested_form"] = self.requested_form
        if self.topic is not None:
            out["topic"] = self.topic
        if self.window_quarters != 1:
            out["window_quarters"] = self.window_quarters
        if self.dimensions:
            out["dimensions"] = [list(pair) for pair in self.dimensions]
        if self.aggregation:
            out["aggregation"] = self.aggregation
        if self.definition_basis != "standardized":
            out["definition_basis"] = self.definition_basis
        if self.accounting_basis != "GAAP":
            out["accounting_basis"] = self.accounting_basis
        if self.concept_query:
            out["concept_query"] = self.concept_query
        if self.narrative_query:
            out["narrative_query"] = self.narrative_query
        if not self.question_fully_accounted or self.unaccounted_clauses:
            out["question_fully_accounted"] = self.question_fully_accounted
            out["unaccounted_clauses"] = list(self.unaccounted_clauses)
        return out

    def plan_sha256(self) -> str:
        return f"sha256:{hashlib.sha256(canonical_json_bytes(self.to_canonical_dict())).hexdigest()}"


def intent_conflicts(original: LiveSecPlan, proposed: LiveSecPlan) -> tuple[str, ...]:
    """A semantic parse may fill gaps, but cannot discard explicit financial constraints."""
    conflicts = []
    issuers = set(original.entities) - set(original.unresolved_entities)
    if issuers and not issuers.issubset(proposed.entities):
        conflicts.append("issuer")
    if ((original.operation == "compare" or "comparison_missing_peer" in original.unaccounted_clauses)
            and len(proposed.entities) < max(2, len(original.entities))):
        conflicts.append("peer")
    explicit = {p for p in original.periods if p.mode == "explicit"}
    if explicit and not explicit.issubset(proposed.periods):
        conflicts.append("period")
    if original.requested_currency and original.requested_currency != proposed.requested_currency:
        conflicts.append("currency")
    if original.requested_form and original.requested_form != proposed.requested_form:
        conflicts.append("form")
    if original.aggregation and original.aggregation != proposed.aggregation:
        conflicts.append("aggregation")
    if (original.window_quarters > proposed.window_quarters or original.accounting_basis != proposed.accounting_basis
            or original.definition_basis != proposed.definition_basis):
        conflicts.append("basis")
    if original.reporting_basis == "as_originally_reported" and original.reporting_basis != proposed.reporting_basis:
        conflicts.append("revision")
    if not set(original.dimensions).issubset(proposed.dimensions) or (
        "unrecognized_segment_scope" in original.unaccounted_clauses and not proposed.dimensions
    ):
        conflicts.append("scope")
    if original.metrics and not set(original.metrics).issubset(proposed.metrics):
        conflicts.append("metric")
    return tuple(conflicts)


def extract_metrics_from_question(question: str) -> tuple[str, ...]:
    """Extract all requested canonical metric IDs without substring double-matching."""
    masked = question
    found: list[str] = []
    for metric_id, _en, _vi, pat in METRIC_SPECS:
        if metric_id == "dividends_paid" and re.search(
            r"\b(?:per[- ]share|yield|declared|received|payout|ratio|preferred|common\s+(?:stock|shares?)|"
            r"mỗi\s+cổ\s+phiếu|trên\s+(?:mỗi\s+)?cổ\s+phiếu|tỷ\s+(?:lệ|suất)|ưu\s+đãi|đã\s+nhận)\b|%",
            question, re.I,
        ):
            continue
        matches = list(pat.finditer(masked))
        if not matches:
            continue
        found.append(metric_id)
        # Replace matched spans with spaces so compound phrases (e.g. "operating margin",
        # "cost of revenue", "yoy revenue growth") do not spuriously trigger sub-metrics.
        chars = list(masked)
        for m in matches:
            for idx in range(m.start(), m.end()):
                chars[idx] = " "
        masked = "".join(chars)
    if "research_and_development_expense" in found and re.search(
        r"\b(?:intensity|mức độ tập trung|cường độ)\b", question, re.I
    ):
        found.append("rd_to_revenue")
    return tuple(sorted(dict.fromkeys(found)))


def extract_periods_from_question(question: str) -> tuple[LiveSecPeriodSpec, ...]:
    """Extract explicit fiscal periods in EN/VI, or return latest/unspecified spec."""
    found: list[LiveSecPeriodSpec] = []
    seen: set[str] = set()
    masked = question
    for number, (en, vi) in enumerate(zip(("first", "second", "third", "fourth"), ("một", "hai", "ba", "bốn")), 1):
        masked = re.sub(rf"\bquý\s+(?:thứ\s+)?{vi}\b", f"quý {number}", masked, flags=re.I)
        masked = re.sub(rf"\b{en}\s+quarter\s+(?:of\s+)?(?:fiscal\s+year\s+)?", f"Q{number} ", masked, flags=re.I)

    def _add(quarter: str | None, year: int, ytd: bool) -> None:
        label = f"{quarter} {'YTD ' if ytd else ''}FY{year}" if quarter else f"FY{year}"
        if label not in seen:
            seen.add(label)
            found.append(
                LiveSecPeriodSpec(
                    mode="explicit",
                    fiscal_period=label,
                    quarter=quarter,
                    year=year,
                    year_to_date=ytd,
                )
            )

    shared_year = re.compile(r"\b(?:Q|quý\s*)([1-4])\s*(?:and|và|&)\s*(?:Q|quý\s*)([1-4])\s*(?:FY\s*|năm\s*)?((?:19|20)\d{2})\b", re.I)
    for m in shared_year.finditer(masked):
        for quarter in m.group(1, 2):
            _add(f"Q{quarter}", int(m[3]), False)
    masked = shared_year.sub(" ", masked)
    annual_range = re.compile(r"\bFY\s*(\d{4})\s*(?:[-–—]|to|through|đến)\s*(?:FY\s*)?(\d{4})\b", re.I)
    for m in annual_range.finditer(masked):
        if 0 <= int(m[2]) - int(m[1]) < 20:
            for year in ((int(m[1]), int(m[2])) if _CAGR.search(question) else range(int(m[1]), int(m[2]) + 1)):
                _add(None, year, False)
    masked = annual_range.sub(" ", masked)
    for m in _QUARTER_FY_EN_RE.finditer(masked):
        _add(f"Q{m.group(1)}", int(m.group(3)), bool(m.group(2)))
    masked = _QUARTER_FY_EN_RE.sub(" ", masked)

    for m in _FY_QUARTER_EN_RE.finditer(masked):
        _add(f"Q{m.group(2)}", int(m.group(1)), bool(m.group(3)))
    masked = _FY_QUARTER_EN_RE.sub(" ", masked)

    for m in _QUARTER_VI_RE.finditer(masked):
        _add(f"Q{m.group(1)}", int(m.group(3)), bool(m.group(2)))
    masked = _QUARTER_VI_RE.sub(" ", masked)

    for m in _FY_EN_RE.finditer(masked):
        _add(None, int(m.group(1)), False)
    masked = _FY_EN_RE.sub(" ", masked)

    for m in _FY_VI_RE.finditer(masked):
        _add(None, int(m.group(1)), False)

    for m in re.finditer(r"\b(?:in|for|during)\s+((?:19|20)\d{2})\b(?![-/]\d)", masked, re.I):
        _add(None, int(m[1]), False)
    if _CAGR.search(question):
        for m in re.finditer(r"\b(?:from|between|từ)\s+((?:19|20)\d{2})\s+(?:through|to|and|đến)\s+((?:19|20)\d{2})\b", masked, re.I):
            for year in m.groups():
                _add(None, int(year), False)

    if found:
        if len(found) == 1 and found[0].mode == "explicit" and found[0].quarter is None and found[0].year is not None:
            m_ny = re.search(
                r"\b(?:(2|3|4|5)[- ]year|(two|three|four|five)[- ]year|(2|3|4|5)\s+năm)\b",
                question,
                re.I,
            )
            if m_ny and (_MEAN_AGG_RE.search(question) or re.search(r"trung\s+bình", question, re.I)):
                word_map = {"two": 2, "three": 3, "four": 4, "five": 5}
                n_years = int(m_ny.group(1) or m_ny.group(3) or word_map[(m_ny.group(2) or "").casefold()])
                end_yr = found[0].year
                found = [
                    LiveSecPeriodSpec(mode="explicit", quarter=None, year=yr, fiscal_period=f"FY{yr}")
                    for yr in range(end_yr - n_years + 1, end_yr + 1)
                ]
        # Canonical order by (year, quarter, ytd) so EN/VI paraphrases produce identical plans.
        found.sort(key=lambda p: (p.year or 0, p.quarter or "FY", p.year_to_date))
        return tuple(found)

    if _LATEST_EN_RE.search(question) or _LATEST_VI_RE.search(question):
        return (LiveSecPeriodSpec(mode="latest"),)

    return (LiveSecPeriodSpec(mode="unspecified"),)


def extract_requested_currency(question: str) -> str | None:
    """Detect explicit requested reporting currency (e.g. EUR, GBP, USD) in EN/VI."""
    codes = set(requested_currencies(question))
    if re.search(r"\b(?:bằng|theo|đơn\s+vị)\s*(?:eur|euro)\b|\bin\s+euros?\b", question, re.I):
        codes.add("EUR")
    if re.search(r"\b(?:bằng|theo|đơn\s+vị)\s*(?:gbp|bảng\s+anh)\b|\bin\s+pounds?\b", question, re.I):
        codes.add("GBP")
    if re.search(r"\b(?:bằng|theo|đơn\s+vị)\s*(?:jpy|yên)\b|\bin\s+yen\b", question, re.I):
        codes.add("JPY")
    if re.search(r"\b(?:bằng|theo|đơn\s+vị)\s*(?:usd|đô\s+la)\b|\bin\s+(?:us\s+)?dollars?\b", question, re.I):
        codes.add("USD")
    if not codes:
        return None
    if len(codes) == 1:
        return next(iter(codes))
    # Prefer non-USD explicit currency if user asks to report in a foreign currency.
    non_usd = sorted(c for c in codes if c != "USD")
    return non_usd[0] if non_usd else "USD"


def extract_entity_candidates(question: str) -> tuple[str, ...]:
    """Extract ALL candidate issuer mentions in a question (supports multi-issuer comparisons & missing peers)."""
    # Financial qualifiers in parentheses and management titles are not issuer mentions.
    question = re.sub(r"\b(?:ban (?:lãnh đạo|điều hành|giám đốc)|hội đồng quản trị)\b", " ", question, flags=re.I)
    candidates: list[str] = []
    matched_spans: list[tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in matched_spans)

    # 1. Explicit CIKs
    for m in re.finditer(r"\bCIK\s*0*(\d{1,10})\b", question, re.I):
        candidates.append(m.group(1).zfill(10))
        matched_spans.append((m.start(), m.end()))

    # 2. Parenthesized tickers e.g. (CSCO), (PEP)
    for m in re.finditer(r"\(([A-Z]{1,5})\)", question):
        tok = m.group(1)
        if tok not in _ALL_CAPS_NON_TICKERS and tok.casefold() not in _NON_ISSUER_WORDS and normalize_currency(tok) is None:
            candidates.append(tok)
            matched_spans.append((m.start(), m.end()))

    # 3. Known common issuer aliases (extract ALL matches, never stopping at first!)
    for pat, ticker in _KNOWN_ISSUER_ALIASES:
        for m in pat.finditer(question):
            if not _overlaps(m.start(), m.end()):
                candidates.append(ticker)
                matched_spans.append((m.start(), m.end()))

    # 4. Comparison pairs: "Compare X and Y", "X vs Y", "So sánh ... của X và Y"
    comp_patterns = (
        re.compile(
            r"\b(?i:compare|between|so\s+sánh(?:\s+[^?.:,;]{1,80}?\s+của)?)\s+"
            r"(?P<a>[A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,2})\s+"
            r"(?i:and|vs\.?|versus|và|với)\s+"
            r"(?P<b>[A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,2})\b"
        ),
        re.compile(
            r"\b(?P<a>[A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,2})\s+"
            r"(?i:vs\.?|versus)\s+"
            r"(?P<b>[A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,2})\b"
        ),
    )
    for cpat in comp_patterns:
        for m in cpat.finditer(question):
            for grp in ("a", "b"):
                start, end = m.span(grp)
                if _overlaps(start, end):
                    continue
                raw = _trim_entity_phrase(m.group(grp))
                if raw:
                    candidates.append(raw)
                    matched_spans.append((start, end))

    # 5. Possessive entities e.g. "Apple's", "Delta's", "MissingPeer's"
    for m in re.finditer(r"\b([A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,3})(?:'s|’s)\b", question):
        if _overlaps(m.start(1), m.end(1)):
            continue
        raw = _trim_entity_phrase(m.group(1))
        if raw:
            candidates.append(raw)
            matched_spans.append((m.start(1), m.end(1)))

    # 6. Prepositional entities: "for <Company>", "of <Company>", "của <Company>", "did <Company>"
    for m in re.finditer(
        r"\b(?:for|of|did|does|của)\s+([A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,3})\b",
        question,
    ):
        if _overlaps(m.start(1), m.end(1)):
            continue
        raw = _trim_entity_phrase(m.group(1))
        if raw:
            candidates.append(raw)
            matched_spans.append((m.start(1), m.end(1)))

    # 7. Standalone ALL-CAPS SEC ticker tokens (e.g. "Doanh thu HD tại Châu Mỹ", "WMT nói gì...")
    for m in re.finditer(r"(?<![A-Za-z0-9-])([A-Z]{2,5})(?![A-Za-z0-9-])", question):
        if _overlaps(m.start(1), m.end(1)):
            continue
        tok = m.group(1)
        if tok not in _ALL_CAPS_NON_TICKERS and normalize_currency(tok) is None:
            candidates.append(tok)
            matched_spans.append((m.start(1), m.end(1)))

    # Deduplicate preserving order
    deduped: list[str] = []
    seen_cf: set[str] = set()
    for c in candidates:
        key = c.casefold()
        if key not in seen_cf:
            seen_cf.add(key)
            deduped.append(c)
    return tuple(deduped)


_ALL_CAPS_NON_TICKERS = frozenset({
    "SEC", "EDGAR", "GAAP", "IFRS", "YTD", "FY", "Q1", "Q2", "Q3", "Q4",
    "FCF", "EBIT", "EBITDA", "EBITDAR", "EPS", "ROE", "ROA", "ROIC", "COGS", "SG&A", "R&D", "SGA", "OCF", "CAPEX",
    "CAGR", "DPO", "DSO", "DIO", "CCC", "AGM", "DA", "PL",
    "USD", "EUR", "GBP", "JPY", "CAD", "AUD", "CHF", "CNY", "INR", "VND",
    "VS", "AND", "OR", "OF", "IN", "ON", "TO", "FOR", "THE", "TTM", "YOY", "QOQ",
    "EN", "VI", "KPI", "API", "MCP", "LLM", "RAG", "PDF", "HTML", "XBRL", "XLSX", "SQL", "URL", "CIK",
    "AWS", "AI", "US", "UK", "EU", "CEO", "CFO", "IPO", "FX", "IR", "PR", "MD", "NA",
    "AS", "AT", "BE", "BY", "DO", "IF", "IS", "IT", "NO", "OK", "SO", "UP", "WE", "YES", "NOT", "ALL",
})


def _trim_entity_phrase(raw: str) -> str | None:
    cleaned = raw.strip(" ,.;:?()[]'\"’")
    if not cleaned:
        return None
    if re.fullmatch(r"(?:FY)?(?:19|20)\d{2}Q[1-4]", cleaned, re.I):
        return None
    # Preserve explicit ALL-CAPS SEC ticker symbols (e.g. COST, ALL, LOW, KEY, FAST, LOVE)
    # even when their lowercase form appears in common English stopwords like "cost".
    if re.fullmatch(r"[A-Z]{2,5}(?:[.-][A-Z])?", cleaned):
        if cleaned not in _ALL_CAPS_NON_TICKERS and normalize_currency(cleaned) is None:
            return cleaned
        return None
    # Strip trailing metric/period words accidentally captured after company name.
    tokens = cleaned.split()
    kept: list[str] = []
    for tok in tokens:
        low = tok.casefold().strip(".,;:")
        if re.fullmatch(r"[A-Z]{2,5}", tok) and tok not in _ALL_CAPS_NON_TICKERS and normalize_currency(tok) is None:
            kept.append(tok)
            continue
        if low in _NON_ISSUER_WORDS or _NON_ISSUER_TOKEN_RE.fullmatch(low):
            break
        if re.fullmatch(r"(?:FY|Q[1-4])?\d{2,4}(?:Q[1-4])?", tok, re.I):
            break
        kept.append(tok)
    if not kept:
        return None
    out = " ".join(kept)
    if re.fullmatch(r"[A-Z]{2,5}", out) and out not in _ALL_CAPS_NON_TICKERS and normalize_currency(out) is None:
        return out
    if out.casefold() in _NON_ISSUER_WORDS or normalize_currency(out) is not None:
        return None
    return out


def detect_reporting_basis(question: str) -> tuple[str, RevisionPolicy]:
    if _AS_ORIGINALLY_RE.search(question) and not _REVISED_LATEST_RE.search(question):
        return "as_originally_reported", RevisionPolicy.AS_REPORTED
    return "latest_known_by_cutoff", RevisionPolicy.LATEST


def is_comparison_question(question: str, entity_count: int) -> bool:
    return entity_count > 1 or bool(_COMPARE_RE.search(question))


def is_credit_facility_question(question: str) -> bool:
    return bool(_CREDIT_FACILITY_RE.search(question))


def strip_volatile_source_fields(source: dict[str, Any]) -> dict[str, Any]:
    """Return an evidence-only copy of a source dict with volatile telemetry fields removed."""
    return {k: v for k, v in source.items() if k not in {"checked_at"}}


def compute_rendered_digest(
    *,
    rendered_text: str,
    evidence_fingerprint: str,
    metadata: dict[str, Any] | None = None,
) -> str:
    """Compute a separate SHA-256 digest over rendered prose/briefs bound to an evidence fingerprint."""
    payload = {
        "schema": "filingscope-rendered-digest-v1",
        "evidence_fingerprint": evidence_fingerprint,
        "rendered_text": rendered_text,
        "metadata": metadata or {},
    }
    return f"sha256:{hashlib.sha256(canonical_json_bytes(payload)).hexdigest()}"


def compute_evidence_fingerprint(
    *,
    status: str,
    plan: dict[str, Any] | None,
    answer: str = "",
    cells: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    knowledge_as_of: str,
    policy: str,
    revision_policy: str | None = None,
) -> str:
    """Compute a language-independent SHA-256 fingerprint strictly over normalized facts, plan, and citations.

    Excludes wall_time_ms, cache telemetry, and localized rendered prose (`answer`) so equivalent
    English and Vietnamese queries over the same normalized evidence yield identical fingerprints.
    Use `compute_rendered_digest(...)` when binding approvals to a specific rendered brief.
    """
    _ = answer  # Accepted for signature backward compatibility; deliberately excluded from evidence hash.
    source_hashes = sorted(
        {
            str(s.get("content_sha256"))
            for s in sources
            if isinstance(s.get("content_sha256"), str) and s.get("content_sha256")
        }
    )
    payload = {
        "schema": "filingscope-evidence-fingerprint-v2",
        "status": status,
        "policy": policy,
        "revision_policy": revision_policy,
        "knowledge_as_of": knowledge_as_of,
        "plan": plan,
        "cells": cells,
        "sources": [strip_volatile_source_fields(s) for s in sources],
        "source_hashes": source_hashes,
    }
    return f"sha256:{hashlib.sha256(canonical_json_bytes(payload)).hexdigest()}"


def plan_capability_decision(question: str) -> CapabilityDecision:
    """Resolve the shared M2 capability decision for the live SEC entry point."""
    return resolve_capability(question)
