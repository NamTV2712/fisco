"""Cross-Market Two-Period Variance & Verified Management Explanation Engine (VN VAS/HOSE + US SEC).

Unified typed contract shared by Chat (VI/EN), HTTP API (`/api/variance/explain`), and MCP
(`explain_metric_change`).

PR2 invariants:
1. Typed `VarianceRequest` carrying market, ticker, metric_id, prior_period, current_period,
   scope, knowledge_as_of, revision_policy, pinned `selected_source_id`, and `require_explanation`.
2. Direct `MarketProvider` `NormalizedFact` acquisition (reusing derived ratio component facts &
   exact formulas; pinned single PDF accepts comparative prior-year column with column-level bbox).
3. Pre-subtraction comparability guards block mixed currency (USD vs VND), mixed period-kind
   (Q1 vs 9M/FY), and mixed scope (parent vs consolidated) BEFORE subtracting.
4. Exact unrounded `Decimal` arithmetic: ratios subtract raw ratios first, preserving exact
   `delta_ratio_exact`, `delta_pp_exact`, and `delta_bps_exact` (e.g. `0.02 bp`) alongside rounded
   integer `delta_bps`; monetary amounts normalize unit scale once; zero base returns absolute delta
   with explicit `pct_change_unavailable_reason = "prior_period_zero"`.
"""

from __future__ import annotations

import re
from urllib.parse import quote
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from src.ingestion.vn_narrative_index import search_and_verify_vn_narrative
from src.ingestion.vn_pdf_parser import normalize_ws, strip_vietnamese_diacritics
from src.runtime.value_contract import TypedMetricValue, parse_typed_metric_value

RATIO_METRICS: frozenset[str] = frozenset({"gross_margin", "operating_margin", "net_margin", "cir"})

_METRIC_ALIASES: dict[str, str] = {
    "net_interest_income": "nii",
    "total_operating_income": "toi",
    "cost_to_income": "cir",
    "profit_before_tax": "pretax_income",
    "income_before_taxes": "pretax_income",
    "net_profit": "net_income",
    "operating_revenue": "revenue",
}

_METRIC_LABELS: dict[str, tuple[str, str]] = {
    "revenue": ("Doanh thu thuần", "Revenue"),
    "gross_margin": ("Biên lợi nhuận gộp", "Gross Margin"),
    "operating_margin": ("Biên lợi nhuận hoạt động", "Operating Margin"),
    "net_margin": ("Biên lợi nhuận ròng", "Net Margin"),
    "net_income": ("Lợi nhuận sau thuế", "Net Income"),
    "net_income_parent": ("Lợi nhuận sau thuế của cổ đông công ty mẹ", "Net income attributable to parent"),
    "pretax_income": ("Lợi nhuận trước thuế", "Profit Before Tax"),
    "nii": ("Thu nhập lãi thuần", "Net Interest Income"),
    "toi": ("Tổng thu nhập hoạt động", "Total Operating Income"),
    "cir": ("Tỷ lệ chi phí/thu nhập (CIR)", "Cost-to-Income Ratio (CIR)"),
}

# Maps canonical variance metric_id -> underlying MarketProvider NormalizedFact metric_id
_PROVIDER_BASE_METRIC: dict[str, str] = {
    "revenue": "revenue",
    "net_income": "net_income",
    "net_income_parent": "net_income_parent",
    "pretax_income": "pretax_income",
    "nii": "net_interest_income",
    "toi": "total_operating_income",
}

_VN_Q_TEMPLATES: dict[str, str] = {
    "revenue": "Doanh thu thuần hợp nhất {period_vi} của {ticker} là bao nhiêu?",
    "gross_margin": "Biên lợi nhuận gộp {period_vi} của {ticker} là bao nhiêu?",
    "operating_margin": "Biên lợi nhuận hoạt động {period_vi} của {ticker} là bao nhiêu?",
    "net_margin": "Biên lợi nhuận sau thuế {period_vi} của {ticker} là bao nhiêu?",
    "net_income": "Lợi nhuận sau thuế {period_vi} của {ticker} là bao nhiêu?",
    "pretax_income": "Lợi nhuận trước thuế {period_vi} của {ticker} là bao nhiêu?",
    "nii": "Thu nhập lãi thuần {period_vi} của {ticker} là bao nhiêu?",
    "toi": "Tổng thu nhập hoạt động {period_vi} của {ticker} là bao nhiêu?",
    "cir": "Tỷ lệ CIR {period_vi} của {ticker} là bao nhiêu?",
}

_US_Q_TEMPLATES: dict[str, str] = {
    "revenue": "What was {ticker}'s {period_en} revenue?",
    "gross_margin": "What was {ticker}'s {period_en} gross margin?",
    "operating_margin": "What was {ticker}'s {period_en} operating margin?",
    "net_margin": "What was {ticker}'s {period_en} net profit margin?",
    "net_income": "What was {ticker}'s {period_en} net income?",
    "pretax_income": "What was {ticker}'s {period_en} income before taxes?",
}

_METRIC_TOPIC_CUES: dict[str, tuple[str, ...]] = {
    "revenue": ("doanh thu", "revenue", "sales", "net sales"),
    "gross_margin": ("bien loi nhuan gop", "loi nhuan gop", "gia von", "gross margin", "gross profit"),
    "operating_margin": ("bien loi nhuan hoat dong", "loi nhuan hoat dong", "operating margin", "operating income"),
    "operating_income": ("loi nhuan hoat dong", "operating income", "operating profit"),
    "net_margin": ("bien loi nhuan", "loi nhuan sau thue", "net margin", "net income"),
    "net_income": ("loi nhuan sau thue", "loi nhuan rong", "net income", "net profit"),
    "pretax_income": ("loi nhuan truoc thue", "lntt", "pre-tax", "before tax", "before income taxes"),
    "nii": ("thu nhap lai thuan", "lai thuan", "net interest income"),
    "toi": ("tong thu nhap hoat dong", "thu nhap hoat dong", "operating income"),
    "cir": ("cir", "chi phi hoat dong", "chi phi tren thu nhap", "cost-to-income"),
}

_INCREASE_CUES: tuple[str, ...] = (
    "tang", "tang truong", "cai thien", "mo rong", "vuot", "cao hon", "khoi sac",
    "increase", "increased", "grew", "growth", "improved", "higher", "expanded", "up ",
)
_DECREASE_CUES: tuple[str, ...] = (
    "giam", "suy giam", "thu hep", "thap hon", "sut giam",
    "decrease", "decreased", "declined", "lower", "compressed", "down ", "fell",
)
_CAUSAL_CUES: tuple[str, ...] = (
    "do ", "nho ", "chu yeu", "dong gop", "tu mang", "den tu", "nguyen nhan", "thuc day", "bien dong",
    "duoc thuc day boi", "dong luc dan dat", "phan lon tu", "tac dong tu",
    "due to", "driven by", "primarily", "because", "offset by", "reflecting", "attributed to", "resulted from",
    "fueled by", "led by", "supported by",
)

_COREF_START_CUES: tuple[str, ...] = (
    "thanh cong nay", "su tang truong nay", "muc tang truong nay", "tang truong nay",
    "ket qua nay", "ket qua kinh doanh tich cuc nay", "dieu nay", "muc tang nay",
    "muc giam nay", "bien dong nay", "da tang nay", "xu huong nay", "dong gop vao",
    "this increase", "this growth", "this decline", "this decrease", "this improvement",
    "this expansion", "this compression", "the increase", "the decrease", "the decline",
    "the growth", "these gains", "it was driven", "this was driven",
)

_COMPETING_METRIC_CUES: dict[str, tuple[str, ...]] = {
    "revenue": ("chi phi", "gia von", "tien thue", "khau hao", "operating expense", "cost of", "sg&a", "rent expense"),
    "gross_margin": ("chi phi ban hang", "chi phi quan ly", "sg&a", "tax rate", "interest expense"),
    "operating_margin": ("tax rate", "income tax", "thue tndn"),
    "net_income": (),
    "pretax_income": (),
    "nii": ("chi phi hoat dong", "operating expense"),
    "toi": ("chi phi hoat dong", "operating expense"),
    "cir": (),
}

_CONSOLIDATED_SCOPE_CUES: tuple[str, ...] = (
    "tap doan", "toan tap doan", "hop nhat", "tong doanh thu", "tong thu nhap", "cong ty va cac cong ty con",
    "consolidated", "company-wide", "total revenue", "total net sales", "overall gross margin",
    "group revenue", "our gross margin", "our revenue", "operating margin", "gross margin",
)

_SEGMENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Made by FPT", re.compile(r"made\s+by\s+fpt", re.I)),
    ("Dịch vụ CNTT trong nước", re.compile(r"dich\s+vu\s+cntt\s+(?:cho\s+thi\s+truong\s+)?trong\s+nuoc", re.I)),
    ("Dịch vụ CNTT nước ngoài", re.compile(r"dich\s+vu\s+cntt\s+(?:cho\s+thi\s+truong\s+)?nuoc\s+ngoai", re.I)),
    ("Dịch vụ Viễn thông", re.compile(r"linh\s+vuc\s+dich\s+vu\s+vien\s+thong", re.I)),
    ("Khối Công nghệ", re.compile(r"^\s*khoi\s+cong\s+nghe\b", re.I)),
    ("Segment", re.compile(r"\b(?:segment|division|product\s+line|business\s+unit)\b", re.I)),
)


def _split_clauses(text: str) -> list[str]:
    """Split text into sentences/clauses without breaking Vietnamese dot-thousands or decimals."""
    norm = normalize_ws(text)
    if not norm:
        return []
    # Split on sentence-ending punctuation followed by space + uppercase/digit/Vietnamese letter, or semicolons
    parts = re.split(r"(?<=[.!?])\s+(?=[A-ZĐÁÀẢÃẠĂẮẰẲẴẶÂẤẦẨẪẬÉÈẺẼẸÊẾỀỂỄỆÍÌỈĨỊÓÒỎÕỌÔỐỒỔỖỘƠỚỜỞỠỢÚÙỦŨỤƯỨỪỬỮỰÝỲỶỸỴ0-9])|;\s+", norm)
    return [p.strip() for p in parts if p and p.strip()]


def _extract_subperiod_tags(folded_text: str) -> set[str]:
    tags: set[str] = set()
    for m in re.finditer(r"\b(?:quy|q)\s*([1-4])\b", folded_text):
        tags.add(f"Q{m.group(1)}")
    if re.search(r"\b(?:9\s*thang|9m)\b", folded_text):
        tags.add("9M")
    if re.search(r"\b(?:6\s*thang|ban\s+nien|h1|6m)\b", folded_text):
        tags.add("H1")
    return tags


def _detect_segment_label(folded_text: str, heading_folded: str = "") -> str | None:
    combined = f"{heading_folded} {folded_text}".strip()
    for label, pat in _SEGMENT_PATTERNS:
        if pat.search(combined):
            return label
    m_mang = re.search(r"(?:mang|linh\s+vuc)\s+([a-z0-9\s]{3,32}?)(?:[.,;]|dat|tang|giam|ghi\s+nhan)", folded_text)
    if m_mang:
        return m_mang.group(1).strip().title()
    return None


def _is_segment_only_scope(folded_clause: str, *, heading_folded: str = "", metric_id: str) -> tuple[bool, str | None]:
    """Return `(is_segment_only, segment_label)` when a clause describes a single segment instead of consolidated group."""
    # Remove executive biography titles ("Tổng giám đốc FPT IS, Tập đoàn FPT") so they never spoof consolidated scope
    cleaned = re.sub(r"(?:tong\s+giam\s+doc|chu\s+tich|pho\s+tong\s+giam\s+doc)[^.\n]{0,60}tap\s+doan\s+\w+", " ", folded_clause)
    seg_label = _detect_segment_label(cleaned, heading_folded)
    if seg_label is None:
        return False, None

    # Explicit consolidated/group subject overrides a supporting segment mention in the driver clause
    # (e.g., "Doanh thu thuần của Tập đoàn Masan ... đóng góp ... bù đắp lại cho mảng gà trang trại")
    has_group_subject = any(
        cue in cleaned
        for cue in ("tap doan", "toan tap doan", "hop nhat", "tong doanh thu", "consolidated", "company-wide", "group revenue")
    )
    if has_group_subject and not re.search(
        r"^(?:doanh\s+thu(?:\s+va\s+\w+)?\s+(?:cua\s+)?(?:linh\s+vuc|mang|khoi|he\s+sinh\s+thai)|"
        r"(?:linh\s+vuc|he\s+sinh\s+thai\s+san\s+pham|made\s+by\s+fpt)\b)",
        cleaned.strip(),
    ):
        return False, seg_label

    # Explicit segment-subject patterns directly qualifying revenue/profit -> ALWAYS segment-only!
    if re.search(
        r"(?:doanh\s+thu(?:\s+va\s+\w+)?\s+(?:cua\s+)?(?:linh\s+vuc|mang|khoi|he\s+sinh\s+thai)|"
        r"(?:linh\s+vuc|he\s+sinh\s+thai\s+san\s+pham|made\s+by\s+fpt)\b[^.]{0,60}\b(?:doanh\s+thu|ghi\s+nhan|dat\s+lan\s+luot|tang\s+truong))",
        cleaned,
    ):
        return True, seg_label

    if has_group_subject:
        return False, seg_label
    if seg_label == "Segment" and any(cue in cleaned for cue in ("gross margin", "operating margin", "net revenue", "total revenue")):
        return False, None
    return True, seg_label

_CHANGE_INTENT_RE = re.compile(
    r"(thay\s+doi|bien\s+dong|tang\s+giam|tang\s+hay\s+giam|tang\s+bao\s+nhieu|giam\s+bao\s+nhieu|"
    r"chenh\s+lech\s+(?:giua|tu)|so\s+voi\s+(?:nam|quy|fy|q[1-4])|"
    r"how\s+much\s+did\b.*\b(?:change|increase|decrease|grow|decline)|"
    r"\b(?:changed?|change\s+in|variance|yoy\s+change|year[- ]over[- ]year)\b.*\b(?:from|between|vs\.?|versus)\b|"
    r"\b(?:from|between)\s+(?:fy\s*20\d{2}|q[1-4]\s*(?:fy)?\s*20\d{2}|20\d{2})\s+(?:to|and)\s+(?:fy\s*20\d{2}|q[1-4]\s*(?:fy)?\s*20\d{2}|20\d{2})\b|"
    r"tu\s+(?:nam|quy\s*[1-4]\s*nam|9\s*thang\s*nam|6\s*thang\s*nam|fy)?\s*20\d{2}\s+(?:sang|den|toi)\s+(?:nam|quy\s*[1-4]\s*nam|9\s*thang\s*nam|6\s*thang\s*nam|fy)?\s*20\d{2})",
    re.I,
)

_EXPLAIN_INTENT_RE = re.compile(
    r"(giai\s+thich|vi\s+sao|tai\s+sao|nguyen\s+nhan|ly\s+do|dong\s+luc|"
    r"\bwhy\b|\bexplain\b|\bdriver|\bdrivers\b|\bwhat\s+drove\b|\bhow\s+did\s+management\s+explain\b)",
    re.I,
)

_NL_METRIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("gross_margin", re.compile(r"bien\s+loi\s+nhuan\s+gop|gross\s+(?:profit\s+)?margin", re.I)),
    ("operating_margin", re.compile(r"bien\s+loi\s+nhuan\s+hoat\s+dong|operating\s+(?:profit\s+)?margin", re.I)),
    ("net_margin", re.compile(r"bien\s+loi\s+nhuan\s+(?:rong|sau\s+thue)|net\s+(?:profit\s+)?margin", re.I)),
    ("cir", re.compile(r"\bcir\b|cost[- ]to[- ]income|chi\s+phi\s*(?:/|tren)\s*thu\s+nhap", re.I)),
    ("nii", re.compile(r"thu\s+nhap\s+lai\s+thuan|net\s+interest\s+income|\bnii\b", re.I)),
    ("toi", re.compile(r"tong\s+thu\s+nhap\s+hoat\s+dong|total\s+operating\s+income|\btoi\b", re.I)),
    ("pretax_income", re.compile(r"loi\s+nhuan\s+truoc\s+thue|profit\s+before\s+tax|income\s+before\s+tax|\blntt\b", re.I)),
    ("net_income", re.compile(r"loi\s+nhuan\s+sau\s+thue|loi\s+nhuan\s+rong|net\s+income|net\s+profit|\blnst\b", re.I)),
    ("revenue", re.compile(r"doanh\s+thu\s+thuan|doanh\s+thu\s+hoat\s+dong|doanh\s+thu|\brevenue\b|\bnet\s+sales\b", re.I)),
)


@dataclass(frozen=True)
class VarianceRequest:
    """Typed two-period variance (+ optional explanation) request shared across Chat, HTTP API, and MCP."""

    market: str
    ticker: str
    metric_id: str
    prior_period: str | None
    current_period: str | None
    scope: str = "consolidated"
    knowledge_as_of: str | None = None
    revision_policy: str = "latest_known_by_cutoff"
    selected_source_id: str | None = None
    require_explanation: bool = True
    language: str = "vi"
    use_reranker: bool = False


@dataclass(frozen=True)
class ParsedVarianceIntent:
    """Result of parsing a natural-language Vietnamese or English two-period change question."""

    metric_id: str | None
    prior_period: str | None
    current_period: str | None
    scope: str
    require_explanation: bool
    missing_comparison_period: bool = False


def canonical_variance_metric(metric_id: str | None) -> str:
    m = str(metric_id or "").strip().lower()
    return _METRIC_ALIASES.get(m, m)


def _fold(text: str) -> str:
    return strip_vietnamese_diacritics(normalize_ws(text)).casefold()


def normalize_period_label(period: str | None) -> str | None:
    if not period:
        return None
    p = _fold(period).upper()
    m_q = re.fullmatch(r"Q([1-4])\s*(?:FY)?\s*(20\d{2})", p)
    if m_q:
        return f"Q{m_q.group(1)} FY{m_q.group(2)}"
    m_9m = re.fullmatch(r"9M\s*(?:FY)?\s*(20\d{2})", p)
    if m_9m:
        return f"9M FY{m_9m.group(1)}"
    m_h1 = re.fullmatch(r"(?:H1|6M)\s*(?:FY)?\s*(20\d{2})", p)
    if m_h1:
        return f"H1 FY{m_h1.group(1)}"
    m_fy = re.fullmatch(r"(?:FY)?\s*(20\d{2})", p)
    if m_fy:
        return f"FY{m_fy.group(1)}"
    return period.strip().upper()


def classify_period_kind(period: str | None) -> str:
    p = normalize_period_label(period) or ""
    if re.match(r"^Q[1-4]\s+FY20\d{2}$", p):
        return "quarter"
    if re.match(r"^9M\s+FY20\d{2}$", p):
        return "ytd_9m"
    if re.match(r"^H1\s+FY20\d{2}$", p):
        return "half_year"
    if re.match(r"^FY20\d{2}$", p):
        return "annual"
    return "unknown"


def _period_sort_key(period: str) -> tuple[int, int]:
    yr = int(_extract_year_token(period) or 0)
    kind = classify_period_kind(period)
    if kind == "quarter":
        q = int(period[1])
        return (yr, q)
    if kind == "half_year":
        return (yr, 2)
    if kind == "ytd_9m":
        return (yr, 3)
    return (yr, 4)


def _period_to_vi(period: str) -> str:
    p = normalize_period_label(period) or "FY2024"
    if p.startswith("FY") and len(p) == 6:
        return f"năm {p[2:]}"
    if p.startswith("Q") and "FY" in p:
        return f"quý {p[1]} năm {p[-4:]}"
    if p.startswith("9M") and "FY" in p:
        return f"9 tháng năm {p[-4:]}"
    if p.startswith("H1") and "FY" in p:
        return f"6 tháng đầu năm {p[-4:]}"
    return p


def _extract_year_token(period: str | None) -> str | None:
    m = re.search(r"(20\d{2})", str(period or ""))
    return m.group(1) if m else None


def _extract_ordered_periods(question: str) -> list[str]:
    """Extract distinct reporting periods mentioned in a question in order of appearance."""
    folded = _fold(question)
    # Remove dd/mm/yyyy full cutoff dates so cutoff dates aren't mistaken for fiscal years
    cleaned = re.sub(r"\b\d{1,2}[/.\-]\d{1,2}[/.\-]20\d{2}\b", " ", folded)
    cleaned = re.sub(r"\b20\d{2}-\d{2}-\d{2}\b", " ", cleaned)
    cleaned = re.sub(r"ngay\s+\d{1,2}\s+thang\s+\d{1,2}\s+nam\s+20\d{2}", " ", cleaned)

    tokens: list[tuple[int, int, str]] = []
    # Match quarterly, 9M, 6M/H1 first
    patterns: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], str]], ...] = (
        (re.compile(r"\bfy\s*(20\d{2})\s*(?:quy|q)\s*([1-4])\b", re.I), lambda m: f"Q{m[2]} FY{m[1]}"),
        (re.compile(r"\b(?:quy|q)\s*([1-4])\s*(?:nam|fy)?\s*(20\d{2})\b", re.I), lambda m: f"Q{m.group(1)} FY{m.group(2)}"),
        (re.compile(r"\b(?:9\s*thang|9m)\s*(?:dau\s*)?(?:nam|fy)?\s*(20\d{2})\b", re.I), lambda m: f"9M FY{m.group(1)}"),
        (re.compile(r"\b(?:6\s*thang|ban\s+nien|h1|6m)\s*(?:dau\s*)?(?:nam|fy)?\s*(20\d{2})\b", re.I), lambda m: f"H1 FY{m.group(1)}"),
        (re.compile(r"\b(?:fy|nam)\s*(20\d{2})\b", re.I), lambda m: f"FY{m.group(1)}"),
        (re.compile(r"\b(20\d{2})\b"), lambda m: f"FY{m.group(1)}"),
    )
    occupied: list[tuple[int, int]] = []
    for pat, fmt in patterns:
        for m in pat.finditer(cleaned):
            s, e = m.span()
            if any(not (e <= os or s >= oe) for os, oe in occupied):
                continue
            occupied.append((s, e))
            tokens.append((s, e, fmt(m)))

    tokens.sort(key=lambda x: x[0])
    out: list[str] = []
    for _, _, p in tokens:
        if p not in out:
            out.append(p)
    return out


def parse_two_period_variance_question(
    question: str,
    *,
    default_metric: str | None = None,
) -> ParsedVarianceIntent | None:
    """Detect and parse a single-issuer two-period variance/change question in VI or EN.

    Returns `None` if the question is NOT a two-period variance query.
    Returns `ParsedVarianceIntent(..., missing_comparison_period=True)` when the user asks
    for a change/variance without providing two periods.
    """
    folded = _fold(question)
    if not _CHANGE_INTENT_RE.search(folded):
        return None
    # Do NOT intercept version-cutoff comparisons ("giữa mốc 01/08/2024 và 15/08/2024")
    if len(re.findall(r"\b\d{1,2}[/.\-]\d{1,2}[/.\-]20\d{2}\b", folded)) >= 2:
        return None

    metric_id = canonical_variance_metric(default_metric) if default_metric else None
    if metric_id not in _METRIC_LABELS:
        metric_id = None
        for mid, pat in _NL_METRIC_PATTERNS:
            if pat.search(folded):
                metric_id = mid
                break

    req_scope = "parent" if ("cong ty me" in folded or "bao cao rieng" in folded or "parent only" in folded) else "consolidated"
    if metric_id == "net_income_parent":
        req_scope = "consolidated"
    require_explanation = bool(_EXPLAIN_INTENT_RE.search(folded))
    periods = _extract_ordered_periods(question)

    if len(periods) < 2:
        return ParsedVarianceIntent(
            metric_id=metric_id,
            prior_period=periods[0] if periods else None,
            current_period=None,
            scope=req_scope,
            require_explanation=require_explanation,
            missing_comparison_period=True,
        )

    # Order prior -> current chronologically when user wrote "2024 so với 2023" / "2024 vs 2023"
    p1, p2 = periods[0], periods[1]
    if _period_sort_key(p1) > _period_sort_key(p2):
        p1, p2 = p2, p1

    return ParsedVarianceIntent(
        metric_id=metric_id,
        prior_period=p1,
        current_period=p2,
        scope=req_scope,
        require_explanation=require_explanation,
        missing_comparison_period=False,
    )


def verify_management_explanation_passage(
    passage_text: str,
    *,
    metric_id: str,
    direction: str,  # "increase" | "decrease" | "unchanged"
    current_period: str,
    target_scope: str = "consolidated",
    heading_context: str = "",
    preceding_sentence: str = "",
) -> tuple[bool, dict[str, Any], str]:
    """Clause-level verification of a verbatim disclosure passage for metric, scope, period, direction, and causal driver.

    PR3 invariants:
    - Evaluates bindings INSIDE the same clause (or an explicit coreference-linked pair with the immediately
      preceding sentence / section heading). Unrelated adjacent sentences such as
      "Doanh thu đi ngang. Chi phí tăng do tiền thuê tăng." MUST be rejected!
    - Enforces sub-period granularity: a Q1 passage NEVER verifies a Q4 or FY change of the same year.
    - Distinguishes consolidated-scope explanations from segment-level context (`segment_only:<label>`).
    """
    folded_full = _fold(passage_text)
    heading_folded = _fold(heading_context)
    if len(folded_full) < 20:
        return (
            False,
            {"metric": False, "direction": False, "period": False, "causal": False, "clause_bound": False, "scope": False},
            "passage_too_short",
        )

    topic_cues = _METRIC_TOPIC_CUES.get(metric_id, (metric_id,))
    competing_cues = _COMPETING_METRIC_CUES.get(metric_id, ())

    # 1. Period & sub-period granularity check (Q1 != Q4, Q1 != FY!)
    norm_p = normalize_period_label(current_period) or current_period
    yr = _extract_year_token(norm_p)
    p_kind = classify_period_kind(norm_p)
    target_sub = None
    if p_kind == "quarter":
        target_sub = norm_p[:2]  # Q1..Q4
    elif p_kind == "ytd_9m":
        target_sub = "9M"
    elif p_kind == "half_year":
        target_sub = "H1"

    context_for_period = f"{heading_folded} {_fold(preceding_sentence)} {folded_full}".strip()
    year_ok = (yr in context_for_period) if yr else True
    found_subs = _extract_subperiod_tags(folded_full)
    subperiod_ok = True
    if target_sub is not None:
        # Target is a specific quarter / 9M / H1 -> passage MUST mention that exact sub-period and NOT only another quarter!
        if found_subs and target_sub not in found_subs:
            subperiod_ok = False
        elif not found_subs and target_sub not in _extract_subperiod_tags(context_for_period):
            subperiod_ok = False
    else:
        # Target is full-year FYxxxx -> reject passages exclusively about a single quarter (e.g. "Quý 1 năm 2024" without full year)
        if found_subs:
            without_sub_yr = re.sub(r"\b(?:quy\s*[1-4]|q[1-4]|9\s*thang|6\s*thang|ban\s+nien)\s*(?:dau\s*)?(?:nam|fy)?\s*20\d{2}\b", " ", folded_full)
            if not re.search(rf"\b(?:ca\s+nam|nam\s+{yr}|fy\s*{yr}|full\s+year)\b", without_sub_yr):
                subperiod_ok = False
    period_ok = bool(year_ok and subperiod_ok)

    # 2. Build candidate evaluation units: individual clauses + explicit coreference pairs (prev + curr)
    raw_clauses = _split_clauses(passage_text)
    if preceding_sentence and preceding_sentence.strip():
        all_clauses = [preceding_sentence.strip(), *raw_clauses]
        start_idx = 1
    else:
        all_clauses = raw_clauses
        start_idx = 0

    eval_units: list[tuple[str, bool]] = []  # (folded_unit, used_coref)
    for idx in range(start_idx, len(all_clauses)):
        cur_f = _fold(all_clauses[idx])
        eval_units.append((cur_f, False))
        if idx > 0:
            starts_coref = any(cur_f.startswith(c) or f" {c} " in f" {cur_f[:60]} " for c in _COREF_START_CUES)
            if starts_coref:
                prev_f = _fold(all_clauses[idx - 1])
                eval_units.append((f"{prev_f} {cur_f}", True))

    def _dir_matches(txt: str) -> bool:
        has_inc = any(c in txt for c in _INCREASE_CUES)
        has_dec = any(c in txt for c in _DECREASE_CUES)
        has_flat = ("di ngang" in txt) or ("khong doi" in txt) or ("on dinh" in txt) or ("unchanged" in txt) or ("flat" in txt)
        if direction == "increase":
            return has_inc and not (has_flat and not has_inc)
        if direction == "decrease":
            return has_dec and not (has_flat and not has_dec)
        return has_flat

    best_checks: dict[str, bool] = {
        "metric": False,
        "direction": False,
        "period": period_ok,
        "causal": False,
        "clause_bound": False,
        "scope": True,
    }
    best_score = -1
    segment_match_info: tuple[dict[str, bool], str] | None = None

    for unit_f, _used_coref in eval_units:
        if re.search(r"\b(?:cagr|tang truong kep|compound annual growth rate)\b", unit_f):
            continue
        if metric_id == "net_income" and target_scope == "consolidated":
            parent_attribution = re.search(
                r"\b(?:npat post.mi|sau (?:loi ich|phan bo) co dong thieu so|"
                r"after minority interests?|attributable to (?:owners|shareholders) of the parent)\b", unit_f,
            )
            total_attribution = re.search(
                r"\b(?:npat pre.mi|loi nhuan sau thue (?:\(npat\) )?cua tap doan|total net income|consolidated net income)\b", unit_f,
            )
            if parent_attribution and not total_attribution:
                continue
        # Check if metric appears in this clause (or heading if clause has explicit coref)
        m_in_unit = any(c in unit_f for c in topic_cues)
        m_in_heading = bool(heading_folded) and any(c in heading_folded for c in topic_cues) and any(
            c in unit_f[:60] for c in _COREF_START_CUES
        )
        m_ok = bool(m_in_unit or m_in_heading)
        d_ok = _dir_matches(unit_f)
        c_ok = any(c in unit_f for c in _CAUSAL_CUES)

        # Reject when a competing metric owns the clause and target metric is absent
        if not m_ok and any(cc in unit_f for cc in competing_cues):
            continue

        clause_bound = bool(m_ok and d_ok and c_ok)
        is_seg_only, seg_label = _is_segment_only_scope(unit_f, heading_folded=heading_folded, metric_id=metric_id)
        scope_ok = not (target_scope == "consolidated" and is_seg_only)

        cur_checks: dict[str, bool] = {
            "metric": m_ok,
            "direction": d_ok,
            "period": period_ok,
            "causal": c_ok,
            "clause_bound": clause_bound,
            "scope": scope_ok,
        }
        sc_val = int(m_ok) + int(d_ok) + int(c_ok) + int(period_ok) + int(scope_ok) + (2 if clause_bound else 0)
        if sc_val > best_score:
            best_score = sc_val
            best_checks = cur_checks

        if clause_bound and period_ok and scope_ok:
            return True, cur_checks, "verified"
        if clause_bound and period_ok and is_seg_only and segment_match_info is None:
            segment_match_info = (cur_checks, f"segment_only:{seg_label or 'segment'}")

    if segment_match_info is not None:
        return False, segment_match_info[0], segment_match_info[1]

    if not period_ok:
        return False, best_checks, "unmatched:period" if year_ok else "unmatched:period"
    failed = [k for k in ("metric", "direction", "period", "causal", "clause_bound", "scope") if not best_checks.get(k)]
    return False, best_checks, "unmatched:" + ",".join(failed or ["clause_bound"])


def validate_operand_comparability(
    *,
    prior_val: TypedMetricValue,
    current_val: TypedMetricValue,
    prior_period: str,
    current_period: str,
    prior_scope: str | None,
    current_scope: str | None,
) -> tuple[bool, str | None]:
    """Block incompatible operands BEFORE subtraction: currency, period-kind, or reporting scope mismatch."""
    pk_prior = classify_period_kind(prior_period)
    pk_curr = classify_period_kind(current_period)
    if pk_prior != "unknown" and pk_curr != "unknown" and pk_prior != pk_curr:
        return False, f"incompatible_period_kind:{pk_prior}!={pk_curr}"

    ps = str(prior_scope or "").strip().casefold()
    cs = str(current_scope or "").strip().casefold()
    if ps and cs and ps != cs:
        return False, f"incompatible_scope:{ps}!={cs}"

    is_ratio_p = prior_val.value_kind in {"ratio", "percent"}
    is_ratio_c = current_val.value_kind in {"ratio", "percent"}
    if is_ratio_p != is_ratio_c:
        return False, f"incompatible_value_kind:{prior_val.value_kind}!={current_val.value_kind}"
    if not is_ratio_p:
        pc = str(prior_val.currency or prior_val.unit or "").strip().upper()
        cc = str(current_val.currency or current_val.unit or "").strip().upper()
        if pc and cc and pc != cc:
            return False, f"incompatible_currency:{pc}!={cc}"
    return True, None


def _compute_change(
    prior_val: TypedMetricValue,
    current_val: TypedMetricValue,
    *,
    language: str,
) -> dict[str, Any]:
    """Compute exact Decimal delta.

    - Ratios: subtract raw unrounded ratios FIRST, preserving exact `delta_ratio_exact`,
      `delta_pp_exact`, and `delta_bps_exact` (e.g. `0.02 bp`) alongside rounded display `delta_bps`.
    - Monetary amounts: normalize unit scale ONCE before subtraction. If prior == 0, still return
      exact absolute delta and explain why `%` YoY growth is unavailable.
    """
    if prior_val.value_kind in {"ratio", "percent"} and current_val.value_kind in {"ratio", "percent"}:
        prior_ratio = prior_val.raw_value / Decimal("100") if prior_val.value_kind == "percent" else prior_val.raw_value
        curr_ratio = current_val.raw_value / Decimal("100") if current_val.value_kind == "percent" else current_val.raw_value
        delta_ratio_exact = curr_ratio - prior_ratio
        delta_pp_exact = delta_ratio_exact * Decimal("100")
        delta_bps_exact = delta_ratio_exact * Decimal("10000")
        delta_pp_2dp = delta_pp_exact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        bps_rounded = int(delta_bps_exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        direction = "increase" if delta_ratio_exact > 0 else ("decrease" if delta_ratio_exact < 0 else "unchanged")
        pp_typed = TypedMetricValue(raw_value=delta_pp_2dp, value_kind="percentage_point", unit="pp")
        sign_bps = "+" if bps_rounded > 0 else ""
        return {
            "direction": direction,
            "value_kind": "percentage_point",
            "unit": "pp",
            "delta_raw": str(delta_pp_2dp),
            "delta_ratio_exact": format(delta_ratio_exact.normalize(), "f"),
            "delta_pp_exact": format(delta_pp_exact.normalize(), "f"),
            "delta_bps_exact": format(delta_bps_exact.normalize(), "f"),
            "delta_display": pp_typed.format_display(language=language, signed=True),
            "delta_bps": bps_rounded,
            "delta_bps_display": f"{sign_bps}{bps_rounded} bps",
            "pct_change_raw": None,
            "pct_change_display": None,
            "pct_change_unavailable_reason": "ratio_metric_uses_pp_and_bps",
        }

    # Normalize unit scale ONCE before subtraction
    p_amt = prior_val.raw_value * prior_val.scale_factor
    c_amt = current_val.raw_value * current_val.scale_factor
    delta_amt = c_amt - p_amt
    direction = "increase" if delta_amt > 0 else ("decrease" if delta_amt < 0 else "unchanged")
    delta_typed = TypedMetricValue(
        raw_value=delta_amt,
        value_kind="amount",
        unit=current_val.unit,
        currency=current_val.currency,
        scale_factor=Decimal("1"),
    )
    pct_raw: str | None = None
    pct_disp: str | None = None
    pct_unavail: str | None = None
    if p_amt != 0:
        pct = ((delta_amt / abs(p_amt)) * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        pct_raw = str(pct)
        pct_typed = TypedMetricValue(raw_value=pct, value_kind="percent", unit="%")
        pct_disp = pct_typed.format_display(language=language, signed=True)
    else:
        pct_unavail = "prior_period_zero"
    return {
        "direction": direction,
        "value_kind": "amount",
        "unit": current_val.unit,
        "currency": current_val.currency,
        "delta_raw": str(delta_amt),
        "delta_display": ("+" if delta_amt > 0 else "") + delta_typed.format_display(language=language),
        "delta_bps": None,
        "delta_bps_display": None,
        "pct_change_raw": pct_raw,
        "pct_change_display": pct_disp,
        "pct_change_unavailable_reason": pct_unavail,
    }


@dataclass(frozen=True)
class _ResolvedOperand:
    typed_value: TypedMetricValue
    period: str
    scope: str
    sources: list[dict[str, Any]]
    cell: dict[str, Any]


def _resolve_vn_operand_from_provider(
    vn_provider: Any,
    *,
    ticker: str,
    metric_id: str,
    period: str,
    scope: str,
    cutoff: str,
    revision_policy: str,
    selected_source_id: str | None,
    language: str,
) -> _ResolvedOperand | None:
    """Resolve one VN period operand directly from `VietnamVasProvider.retrieve_financial_facts`."""
    if not hasattr(vn_provider, "retrieve_financial_facts") or not hasattr(vn_provider, "resolve_issuer"):
        return None
    issuer = vn_provider.resolve_issuer(ticker)
    if issuer is None:
        return None

    # Derived ratios: reuse exact component NormalizedFacts & Decimal division formula!
    if metric_id in RATIO_METRICS:
        from src.runtime.vietnam_provider import VN_DERIVED_RATIO_SPECS

        spec = VN_DERIVED_RATIO_SPECS.get(metric_id)
        if spec is None:
            return None
        num_id = spec["numerator"]
        den_id = spec["denominator"]
        wanted = [num_id, den_id] + (["cost_of_revenue"] if metric_id == "gross_margin" else [])
        facts = vn_provider.retrieve_financial_facts(
            issuer.ticker,
            metrics=wanted,
            periods=[period],
            knowledge_as_of=cutoff,
            revision_policy=revision_policy,
            requested_scope=scope,
            selected_source_id=selected_source_id,
        )
        by_m = {f.metric_id: f for f in facts}
        if metric_id == "gross_margin" and "revenue" in by_m and "cost_of_revenue" in by_m:
            f_rev, f_cogs = by_m["revenue"], by_m["cost_of_revenue"]
            if f_rev.value == 0:
                return None
            ratio_val = (f_rev.value - f_cogs.value) / f_rev.value
            srcs = [
                vn_provider._fact_to_source(f_rev, issuer, citation=1),
                vn_provider._fact_to_source(f_cogs, issuer, citation=2),
            ]
            actual_scope = f_rev.reporting_scope or scope
            actual_period = f_rev.fiscal_period or period
            period_end = f_rev.period_end
            basis = f_rev.accounting_basis
        elif num_id in by_m and den_id in by_m:
            f_num, f_den = by_m[num_id], by_m[den_id]
            if f_den.value == 0:
                return None
            ratio_val = abs(f_num.value) / f_den.value if metric_id == "cir" else (f_num.value / f_den.value)
            srcs = [
                vn_provider._fact_to_source(f_num, issuer, citation=1),
                vn_provider._fact_to_source(f_den, issuer, citation=2),
            ]
            actual_scope = f_num.reporting_scope or scope
            actual_period = f_num.fiscal_period or period
            period_end = f_num.period_end
            basis = f_num.accounting_basis
        else:
            return None

        tv = TypedMetricValue(raw_value=ratio_val, value_kind="ratio", unit="%", currency=None)
        cell = {
            "cell_id": f"vn_var_{issuer.ticker}_{metric_id}_{actual_period}",
            "ticker": issuer.ticker,
            "company": issuer.name,
            "issuer_id": issuer.issuer_id,
            "market": "VN_HOSE",
            "metric_id": metric_id,
            "fiscal_period": actual_period,
            "period_end": period_end,
            "scope": actual_scope,
            "reporting_scope": actual_scope,
            "accounting_basis": basis,
            "value": str(ratio_val),
            "value_kind": "ratio",
            "unit": "%",
            "display_value": tv.format_display(language=language),
            "status": "verified",
        }
        return _ResolvedOperand(typed_value=tv, period=actual_period, scope=actual_scope, sources=srcs, cell=cell)

    base_mid = _PROVIDER_BASE_METRIC.get(metric_id, metric_id)
    facts = vn_provider.retrieve_financial_facts(
        issuer.ticker,
        metrics=[base_mid],
        periods=[period],
        knowledge_as_of=cutoff,
        revision_policy=revision_policy,
        requested_scope=scope,
        selected_source_id=selected_source_id,
    )
    if not facts:
        return None
    f = facts[-1]
    tv = TypedMetricValue(
        raw_value=Decimal(str(f.value)),
        value_kind="amount",
        unit=f.currency or "VND",
        currency=f.currency or "VND",
        scale_factor=Decimal("1"),
    )
    src = vn_provider._fact_to_source(f, issuer, citation=1)
    actual_scope = f.reporting_scope or scope
    actual_period = f.fiscal_period or period
    cell = {
        "cell_id": f"vn_var_{issuer.ticker}_{metric_id}_{actual_period}",
        "ticker": issuer.ticker,
        "company": issuer.name,
        "issuer_id": issuer.issuer_id,
        "market": "VN_HOSE",
        "metric_id": metric_id,
        "fiscal_period": actual_period,
        "period_end": f.period_end,
        "scope": actual_scope,
        "reporting_scope": actual_scope,
        "accounting_basis": f.accounting_basis,
        "value": str(tv.raw_value),
        "value_kind": "amount",
        "unit": tv.unit,
        "currency": tv.currency,
        "display_value": tv.format_display(language=language),
        "status": "verified",
    }
    return _ResolvedOperand(typed_value=tv, period=actual_period, scope=actual_scope, sources=[src], cell=cell)


def _sec_fact_to_source(f: Any, *, ticker: str, citation: int) -> dict[str, Any]:
    loc = getattr(f, "locator", None)
    return {
        "id": f"sec_src_{citation}",
        "citation": citation,
        "ticker": ticker,
        "market": "US_SEC",
        "filing_id": getattr(f, "filing_id", None),
        "accession": getattr(f, "filing_id", None),
        "form": getattr(f, "form_type", None),
        "filed": getattr(f, "filing_date", None),
        "period": getattr(f, "fiscal_period", None),
        "end": getattr(f, "period_end", None),
        "scope": getattr(f, "reporting_scope", "consolidated") or "consolidated",
        "unit": getattr(f, "currency", "USD"),
        "xbrl_concept": getattr(loc, "concept_id", None) if loc else None,
        "url": getattr(loc, "official_url", None) if loc else None,
        "quoted_span": getattr(loc, "quoted_span", None) if loc else None,
        "locator": loc.to_dict() if loc and hasattr(loc, "to_dict") else None,
    }


def _resolve_sec_operand_from_provider(
    sec_service: Any,
    *,
    ticker: str,
    metric_id: str,
    period: str,
    scope: str,
    cutoff: str,
    revision_policy: str,
    language: str,
) -> _ResolvedOperand | None:
    """Resolve one US SEC period operand directly via `SecEdgarProvider.retrieve_financial_facts`."""
    if not hasattr(sec_service, "resolve_issuer") or not hasattr(sec_service, "_load_company_facts"):
        return None
    from src.runtime.market_provider import SecEdgarProvider

    provider = SecEdgarProvider(sec_service)
    base_mid = _PROVIDER_BASE_METRIC.get(metric_id, metric_id)
    if metric_id in RATIO_METRICS:
        comp_map = {
            "gross_margin": ("gross_profit", "revenue"),
            "operating_margin": ("operating_income", "revenue"),
            "net_margin": ("net_income", "revenue"),
        }
        # Ask SecEdgarProvider for derived metric AND components in one pass
        wanted = [metric_id, *comp_map.get(metric_id, ())]
        facts = provider.retrieve_financial_facts(
            ticker,
            metrics=wanted,
            periods=[period],
            knowledge_as_of=cutoff,
            revision_policy=revision_policy,
        )
        by_m = {f.metric_id: f for f in facts}
        if metric_id in by_m:
            f = by_m[metric_id]
            raw_dec = Decimal(str(f.value))
            # SecEdgarProvider emits ratio fractions (e.g. 0.6462)
            tv = TypedMetricValue(raw_value=raw_dec, value_kind="ratio", unit="%", currency=None)
            srcs = [_sec_fact_to_source(f, ticker=ticker, citation=1)]
            actual_scope = f.reporting_scope or scope
            actual_period = f.fiscal_period or period
        elif metric_id in comp_map and comp_map[metric_id][0] in by_m and comp_map[metric_id][1] in by_m:
            f_num, f_den = by_m[comp_map[metric_id][0]], by_m[comp_map[metric_id][1]]
            if Decimal(str(f_den.value)) == 0:
                return None
            raw_dec = Decimal(str(f_num.value)) / Decimal(str(f_den.value))
            tv = TypedMetricValue(raw_value=raw_dec, value_kind="ratio", unit="%", currency=None)
            srcs = [
                _sec_fact_to_source(f_num, ticker=ticker, citation=1),
                _sec_fact_to_source(f_den, ticker=ticker, citation=2),
            ]
            actual_scope = f_num.reporting_scope or scope
            actual_period = f_num.fiscal_period or period
        else:
            return None
        cell = {
            "cell_id": f"sec_var_{ticker}_{metric_id}_{actual_period}",
            "ticker": ticker,
            "market": "US_SEC",
            "metric_id": metric_id,
            "fiscal_period": actual_period,
            "scope": actual_scope,
            "value": str(tv.raw_value),
            "value_kind": "ratio",
            "unit": "%",
            "display_value": tv.format_display(language=language),
            "status": "verified",
        }
        return _ResolvedOperand(typed_value=tv, period=actual_period, scope=actual_scope, sources=srcs, cell=cell)

    facts = provider.retrieve_financial_facts(
        ticker,
        metrics=[base_mid],
        periods=[period],
        knowledge_as_of=cutoff,
        revision_policy=revision_policy,
    )
    if not facts:
        return None
    f = facts[-1]
    curr = str(getattr(f, "currency", None) or "USD").upper()
    tv = TypedMetricValue(
        raw_value=Decimal(str(f.value)),
        value_kind="amount",
        unit=curr,
        currency=curr,
        scale_factor=Decimal("1"),
    )
    srcs = [_sec_fact_to_source(f, ticker=ticker, citation=1)]
    actual_scope = f.reporting_scope or scope
    actual_period = f.fiscal_period or period
    cell = {
        "cell_id": f"sec_var_{ticker}_{metric_id}_{actual_period}",
        "ticker": ticker,
        "market": "US_SEC",
        "metric_id": metric_id,
        "fiscal_period": actual_period,
        "scope": actual_scope,
        "value": str(tv.raw_value),
        "value_kind": "amount",
        "unit": tv.unit,
        "currency": tv.currency,
        "display_value": tv.format_display(language=language),
        "status": "verified",
    }
    return _ResolvedOperand(typed_value=tv, period=actual_period, scope=actual_scope, sources=srcs, cell=cell)


def _resolve_operand_via_stub_fallback(
    *,
    market: str,
    ticker: str,
    metric_id: str,
    period: str,
    scope: str,
    cutoff: str,
    language: str,
    vn_provider: Any | None,
    sec_service: Any | None,
) -> _ResolvedOperand | None:
    """Fallback ONLY for lightweight test stubs that implement `answer_question` / `answer_live_question`."""
    default_currency = "VND" if market == "VN_HOSE" else "USD"
    if market == "VN_HOSE" and vn_provider is not None and hasattr(vn_provider, "answer_question"):
        tmpl = _VN_Q_TEMPLATES.get(metric_id)
        if tmpl is None:
            return None
        res = vn_provider.answer_question(tmpl.format(ticker=ticker, period_vi=_period_to_vi(period)), knowledge_as_of=cutoff, language=language)
    elif market == "US_SEC" and sec_service is not None and hasattr(sec_service, "answer_live_question"):
        tmpl = _US_Q_TEMPLATES.get(metric_id)
        if tmpl is None:
            return None
        res = sec_service.answer_live_question(tmpl.format(ticker=ticker, period_en=period), knowledge_as_of=cutoff, language="en")
    else:
        return None

    cells = list(res.get("cells") or [])
    if res.get("status") != "VERIFIED" or not cells:
        return None
    c0 = cells[0]
    tv = parse_typed_metric_value(
        c0.get("value"),
        value_kind=c0.get("value_kind"),
        unit=c0.get("unit") or ("%" if metric_id in RATIO_METRICS else default_currency),
        currency=None if metric_id in RATIO_METRICS else (c0.get("currency") or default_currency),
        display_hint=c0.get("display_value"),
        is_ratio_metric=metric_id in RATIO_METRICS,
    )
    if tv is None:
        return None
    actual_scope = str(c0.get("reporting_scope") or c0.get("scope") or scope).strip().casefold()
    actual_period = normalize_period_label(c0.get("fiscal_period") or period) or period
    return _ResolvedOperand(
        typed_value=tv,
        period=actual_period,
        scope=actual_scope,
        sources=list(res.get("sources") or []),
        cell={**c0, "fiscal_period": actual_period, "scope": actual_scope},
    )


def execute_variance_analysis(
    request: VarianceRequest,
    *,
    vn_provider: Any | None = None,
    sec_service: Any | None = None,
    clock: Callable[[], date] | None = None,
    prior_operand_override: _ResolvedOperand | None = None,
    current_operand_override: _ResolvedOperand | None = None,
    companion_disclosures: Sequence[Mapping[str, Any]] | None = None,
    use_legacy_fixed_topics: bool = False,
) -> dict[str, Any]:
    """Single shared execution path for Chat (VI/EN), HTTP API, and MCP two-period variance analysis."""
    started = time.perf_counter()
    lang = "en" if request.language == "en" else "vi"
    tk = str(request.ticker).strip().upper()
    mid = canonical_variance_metric(request.metric_id)
    mkt_norm = "VN_HOSE" if str(request.market or "").strip().upper() in {"VN", "VN_HOSE", "HOSE"} else "US_SEC"
    today_fn = clock if clock is not None else (lambda: datetime.now(timezone.utc).date())
    cutoff = str(request.knowledge_as_of).strip() if request.knowledge_as_of else today_fn().isoformat()
    req_scope = str(request.scope or "consolidated").strip().casefold()

    if mid not in _METRIC_LABELS:
        return {
            "schema": "fisco-variance-explanation-v1",
            "status": "UNSUPPORTED",
            "market": mkt_norm,
            "ticker": tk,
            "metric_id": mid,
            "error": f"unsupported_metric:{mid}",
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    p_period = normalize_period_label(request.prior_period)
    c_period = normalize_period_label(request.current_period)
    if not p_period or not c_period:
        msg = (
            f"Vui lòng nêu rõ hai kỳ cần so sánh cho chỉ tiêu {_METRIC_LABELS[mid][0]} của {tk} (ví dụ: năm 2023 và năm 2024)."
            if lang == "vi"
            else f"Please specify both comparison periods for {tk}'s {_METRIC_LABELS[mid][1]} (for example, FY2023 and FY2024)."
        )
        return {
            "schema": "fisco-variance-explanation-v1",
            "status": "ABSTAIN",
            "market": mkt_norm,
            "ticker": tk,
            "metric_id": mid,
            "prior_period": p_period,
            "current_period": c_period,
            "scope": req_scope,
            "knowledge_as_of": cutoff,
            "reason": "missing_comparison_period",
            "needs_clarification": True,
            "answer": msg,
            "cells": [],
            "sources": [],
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    # Pre-check period-kind compatibility BEFORE fetching facts!
    pk_p, pk_c = classify_period_kind(p_period), classify_period_kind(c_period)
    if pk_p != "unknown" and pk_c != "unknown" and pk_p != pk_c:
        msg = (
            f"Không thể tính biến động do trộn loại kỳ không tương thích ({p_period} [{pk_p}] vs {c_period} [{pk_c}])."
            if lang == "vi"
            else f"Cannot compute variance across incompatible period types ({p_period} [{pk_p}] vs {c_period} [{pk_c}])."
        )
        return {
            "schema": "fisco-variance-explanation-v1",
            "status": "ABSTAIN",
            "market": mkt_norm,
            "ticker": tk,
            "metric_id": mid,
            "prior_period": p_period,
            "current_period": c_period,
            "scope": req_scope,
            "knowledge_as_of": cutoff,
            "reason": f"incompatible_period_kind:{pk_p}!={pk_c}",
            "answer": msg,
            "cells": [],
            "sources": [],
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    metric_label = _METRIC_LABELS[mid][0 if lang == "vi" else 1]

    # 1. Resolve BOTH operands directly from MarketProvider NormalizedFact (fallback to stub only if needed)
    if prior_operand_override is not None and current_operand_override is not None:
        prior_op, curr_op = prior_operand_override, current_operand_override
    elif mkt_norm == "VN_HOSE":
        if vn_provider is None:
            return {"schema": "fisco-variance-explanation-v1", "status": "UNAVAILABLE", "error": "vn_provider_unavailable"}
        if hasattr(vn_provider, "retrieve_financial_facts"):
            prior_op = _resolve_vn_operand_from_provider(
                vn_provider,
                ticker=tk,
                metric_id=mid,
                period=p_period,
                scope=req_scope,
                cutoff=cutoff,
                revision_policy=request.revision_policy,
                selected_source_id=request.selected_source_id,
                language=lang,
            )
            curr_op = _resolve_vn_operand_from_provider(
                vn_provider,
                ticker=tk,
                metric_id=mid,
                period=c_period,
                scope=req_scope,
                cutoff=cutoff,
                revision_policy=request.revision_policy,
                selected_source_id=request.selected_source_id,
                language=lang,
            )
        else:
            prior_op = _resolve_operand_via_stub_fallback(
                market=mkt_norm, ticker=tk, metric_id=mid, period=p_period, scope=req_scope, cutoff=cutoff, language=lang, vn_provider=vn_provider, sec_service=None
            )
            curr_op = _resolve_operand_via_stub_fallback(
                market=mkt_norm, ticker=tk, metric_id=mid, period=c_period, scope=req_scope, cutoff=cutoff, language=lang, vn_provider=vn_provider, sec_service=None
            )
    else:
        if sec_service is None:
            return {"schema": "fisco-variance-explanation-v1", "status": "UNAVAILABLE", "error": "sec_service_unavailable"}
        if hasattr(sec_service, "resolve_issuer") and hasattr(sec_service, "_load_company_facts"):
            prior_op = _resolve_sec_operand_from_provider(
                sec_service,
                ticker=tk,
                metric_id=mid,
                period=p_period,
                scope=req_scope,
                cutoff=cutoff,
                revision_policy=request.revision_policy,
                language=lang,
            )
            curr_op = _resolve_sec_operand_from_provider(
                sec_service,
                ticker=tk,
                metric_id=mid,
                period=c_period,
                scope=req_scope,
                cutoff=cutoff,
                revision_policy=request.revision_policy,
                language=lang,
            )
        else:
            prior_op = _resolve_operand_via_stub_fallback(
                market=mkt_norm, ticker=tk, metric_id=mid, period=p_period, scope=req_scope, cutoff=cutoff, language=lang, vn_provider=None, sec_service=sec_service
            )
            curr_op = _resolve_operand_via_stub_fallback(
                market=mkt_norm, ticker=tk, metric_id=mid, period=c_period, scope=req_scope, cutoff=cutoff, language=lang, vn_provider=None, sec_service=sec_service
            )

    if prior_op is None or curr_op is None:
        msg = (
            f"Không đủ hai số liệu đã xác minh cho chỉ tiêu {metric_label} của {tk} ({p_period} và {c_period}, phạm vi {req_scope}) tính đến {cutoff}."
            if lang == "vi"
            else f"Could not verify both {p_period} and {c_period} operands for {tk}'s {metric_label} (scope={req_scope}) as of {cutoff}."
        )
        return {
            "schema": "fisco-variance-explanation-v1",
            "status": "ABSTAIN",
            "market": mkt_norm,
            "ticker": tk,
            "metric_id": mid,
            "prior_period": p_period,
            "current_period": c_period,
            "scope": req_scope,
            "knowledge_as_of": cutoff,
            "reason": "missing_verified_endpoint_values",
            "prior_status": "VERIFIED" if prior_op is not None else "ABSTAIN",
            "current_status": "VERIFIED" if curr_op is not None else "ABSTAIN",
            "parts": {
                "operands": {
                    "status": "ABSTAIN",
                    "prior_status": "VERIFIED" if prior_op is not None else "ABSTAIN",
                    "current_status": "VERIFIED" if curr_op is not None else "ABSTAIN",
                    "sources": [],
                },
                "calculation": {"status": "ABSTAIN", "sources": []},
                "explanation": {
                    "status": "NOT_REQUESTED" if not request.require_explanation else "ABSTAIN",
                    "scope": req_scope,
                    "sources": [],
                    "segment_contexts": [],
                },
            },
            "answer": msg,
            "cells": [],
            "sources": [],
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    # 2. Enforce strict operand comparability BEFORE subtracting (currency, period-kind, scope!)
    comp_ok, comp_reason = validate_operand_comparability(
        prior_val=prior_op.typed_value,
        current_val=curr_op.typed_value,
        prior_period=prior_op.period,
        current_period=curr_op.period,
        prior_scope=prior_op.scope,
        current_scope=curr_op.scope,
    )
    if not comp_ok:
        msg = (
            f"Bị chặn trước phép trừ do hai toán hạng không tương thích ({comp_reason})."
            if lang == "vi"
            else f"Blocked before subtraction due to incompatible operands ({comp_reason})."
        )
        return {
            "schema": "fisco-variance-explanation-v1",
            "status": "ABSTAIN",
            "market": mkt_norm,
            "ticker": tk,
            "metric_id": mid,
            "prior_period": prior_op.period,
            "current_period": curr_op.period,
            "scope": req_scope,
            "knowledge_as_of": cutoff,
            "reason": comp_reason,
            "parts": {
                "operands": {"status": "ABSTAIN", "reason": comp_reason, "sources": []},
                "calculation": {"status": "ABSTAIN", "reason": comp_reason, "sources": []},
                "explanation": {
                    "status": "NOT_REQUESTED" if not request.require_explanation else "ABSTAIN",
                    "scope": req_scope,
                    "sources": [],
                    "segment_contexts": [],
                },
            },
            "answer": msg,
            "cells": [],
            "sources": [],
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    # 3. Exact Decimal subtraction & unified source list with unique citation IDs
    change = _compute_change(prior_op.typed_value, curr_op.typed_value, language=lang)
    src_prefix = "vn_src" if mkt_norm == "VN_HOSE" else "sec_src"
    sources: list[dict[str, Any]] = []
    prior_src_ids: list[int] = []
    current_src_ids: list[int] = []
    for s in prior_op.sources:
        cid_num = len(sources) + 1
        sources.append({**s, "id": f"{src_prefix}_{cid_num}", "citation": cid_num, "role": "prior_value", "market": mkt_norm})
        prior_src_ids.append(cid_num)
    for s in curr_op.sources:
        cid_num = len(sources) + 1
        sources.append({**s, "id": f"{src_prefix}_{cid_num}", "citation": cid_num, "role": "current_value", "market": mkt_norm})
        current_src_ids.append(cid_num)

    # 4. Search & strictly verify management explanation passages (consolidated vs labeled segment context!)
    verified_explanations: list[dict[str, Any]] = []
    segment_contexts: list[dict[str, Any]] = []
    rejected_candidates: list[dict[str, Any]] = []
    explanation_search: list[dict[str, Any]] = []

    if request.require_explanation:
        if mkt_norm == "VN_HOSE" and vn_provider is not None and hasattr(vn_provider, "cache"):
            sid = request.selected_source_id or (str(curr_op.sources[0].get("source_id") or "").strip() if curr_op.sources else "")
            ver = vn_provider.cache.get_version_by_source_id(sid) if sid else None
            pdf_path = vn_provider.cache.cached_pdf_path(ver) if ver is not None else None
            candidate_docs: list[dict[str, Any]] = []
            if ver is not None and pdf_path is not None and pdf_path.is_file():
                candidate_docs.append(
                    {
                        "pdf_path": pdf_path,
                        "source_id": ver.source_id,
                        "content_sha256": ver.content_sha256,
                        "source_role": "audited_financial_statements",
                        "published_date": getattr(ver, "published_date", None),
                        "official_url": getattr(ver, "official_url", None),
                    }
                )
            if request.selected_source_id is None:
                discover = getattr(vn_provider, "find_companion_disclosures", None)
                companions = companion_disclosures
                if companions is None and callable(discover):
                    companions = discover(ticker=tk, market=mkt_norm, fiscal_period=curr_op.period,
                                          scope=curr_op.scope, knowledge_as_of=cutoff)
                for cd in companions or ():
                    if str(cd.get("ticker") or "").strip().upper() != tk:
                        continue
                    cd_period = normalize_period_label(cd.get("period")) or str(cd.get("period") or "")
                    if cd_period != curr_op.period or cd.get("market", mkt_norm) != mkt_norm:
                        continue
                    cd_scope = str(cd.get("scope") or "").strip().casefold()
                    if cd_scope != curr_op.scope:
                        continue
                    cd_pub = str(cd.get("published_date") or "").strip()
                    try:
                        published = date.fromisoformat(cd_pub)
                    except ValueError:
                        continue
                    if cutoff and published > date.fromisoformat(cutoff):
                        continue
                    cd_path = Path(str(cd.get("local_path") or ""))
                    cd_sid = str(cd.get("doc_id") or cd.get("source_id") or "")
                    if not cd_sid:
                        continue
                    receipt: dict[str, Any] = {"source_id": cd_sid, "available": False, "passages_retrieved": 0}
                    explanation_search.append(receipt)
                    if not cd_path.is_file():
                        receipt["reason"] = "companion_pdf_missing"
                        continue
                    raw_sha = str(cd.get("content_sha256") or "").removeprefix("sha256:").lower()
                    from src.ingestion.vn_pdf_store import sha256_hex_file

                    if not re.fullmatch(r"[0-9a-f]{64}", raw_sha) or sha256_hex_file(cd_path) != raw_sha:
                        receipt["reason"] = "companion_pdf_hash_mismatch"
                        rejected_candidates.append({
                            "source_id": cd.get("doc_id") or cd.get("source_id"),
                            "reason": "companion_pdf_hash_mismatch",
                        })
                        continue
                    receipt["available"] = True
                    candidate_docs.append(
                        {
                            "pdf_path": cd_path,
                            "source_id": cd_sid,
                            "content_sha256": raw_sha,
                            "source_role": str(cd.get("source_role") or "companion_disclosure"),
                            "published_date": cd_pub or None,
                            "official_url": cd.get("official_url"),
                            "receipt": receipt,
                        }
                    )

            if candidate_docs:
                from src.ingestion.vn_narrative_index import ensure_vn_fts_index
                from src.retrieval.vn_causal_passage import find_causal_passage

                dir_word = (
                    "tăng trưởng động lực thúc đẩy đóng góp khối"
                    if change["direction"] == "increase"
                    else "giảm nguyên nhân biến động ảnh hưởng"
                )
                scope_word = "tập đoàn hợp nhất" if curr_op.scope == "consolidated" else "công ty mẹ"
                retrieval_metric = _METRIC_LABELS[mid][0]
                expl_query = f"{retrieval_metric} {scope_word} {curr_op.period} {dir_word} {tk}"
                causal_q = f"Vì sao {retrieval_metric} {scope_word} năm {_extract_year_token(curr_op.period) or ''} của {tk} {'tăng' if change['direction'] == 'increase' else 'giảm'}?"

                for doc_info in candidate_docs:
                    if verified_explanations:
                        break
                    d_pdf = doc_info["pdf_path"]
                    d_sha = doc_info["content_sha256"]
                    d_sid = doc_info["source_id"]
                    if use_legacy_fixed_topics:
                        hits = find_causal_passage(
                            d_pdf,
                            cache=vn_provider.cache,
                            content_sha256=d_sha,
                            question=causal_q,
                            legacy_fixed_topics=True,
                        )
                    else:
                        hits = search_and_verify_vn_narrative(
                            d_pdf,
                            cache=vn_provider.cache,
                            content_sha256=d_sha,
                            question=expl_query,
                            top_k=10 if doc_info["source_role"] != "audited_financial_statements" else 6,
                            mode="hybrid",
                            use_reranker=request.use_reranker,
                        )
                        if doc_info["source_role"] != "audited_financial_statements":
                            dyn_hits = find_causal_passage(
                                d_pdf,
                                cache=vn_provider.cache,
                                content_sha256=d_sha,
                                question=causal_q,
                                legacy_fixed_topics=False,
                            )
                            seen_cids = {h.chunk_id for h in hits}
                            hits = [*[h for h in hits], *[h for h in dyn_hits if h.chunk_id not in seen_cids]]

                    if "receipt" in doc_info:
                        doc_info["receipt"]["passages_retrieved"] = len(hits)
                    _, all_chunks = ensure_vn_fts_index(d_pdf, cache=vn_provider.cache, content_sha256=d_sha)
                    chunk_map = {c.chunk_id: c.text_orig for c in all_chunks}

                    # For consolidated companion disclosures, rank chunks carrying explicit group/consolidated cues first
                    # so subsidiary-only paragraphs never preempt consolidated group explanations.
                    if doc_info["source_role"] != "audited_financial_statements" and curr_op.scope == "consolidated":
                        def _group_priority(h_item: Any) -> int:
                            body = _fold(chunk_map.get(h_item.chunk_id, h_item.quoted_span))
                            # Strip running header chrome like "Masan Group Bao cao Thuong nien 2024" before checking group cue
                            body_no_hdr = re.sub(r"^\d+\s+[^.\n]{0,60}bao\s+cao\s+thuong\s+nien\s+20\d{2}\s+\d*\s*", "", body)
                            has_grp = any(c in body_no_hdr for c in ("tap doan", "toan tap doan", "hop nhat", "tong doanh thu", "consolidated"))
                            return 0 if has_grp else 1
                        hits = sorted(hits, key=_group_priority)

                    for h in hits:
                        full_text = chunk_map.get(h.chunk_id, h.quoted_span)
                        # In companion Annual Reports, require consolidated/group anchor in the body (outside page header)
                        # when explaining a consolidated metric so subsidiary-only sections are not misattributed to the Group.
                        if doc_info["source_role"] != "audited_financial_statements" and curr_op.scope == "consolidated":
                            body_f = re.sub(
                                r"^\d+\s+[^.\n]{0,60}bao\s+cao\s+thuong\s+nien\s+20\d{2}\s+\d*\s*",
                                "",
                                _fold(full_text),
                            )
                            if not any(c in body_f for c in ("tap doan", "toan tap doan", "hop nhat", "tong doanh thu", "consolidated")):
                                rejected_candidates.append(
                                    {"source_id": d_sid, "page": h.page_1based, "reason": "companion_missing_consolidated_group_anchor", "preview": h.quoted_span[:120]}
                                )
                                continue
                        ok_exp, checks, reason = verify_management_explanation_passage(
                            full_text,
                            metric_id=mid,
                            direction=change["direction"],
                            current_period=curr_op.period,
                            target_scope=curr_op.scope,
                        )
                        quote_to_cite = h.quoted_span
                        if ok_exp:
                            span_ok, _, _ = verify_management_explanation_passage(
                                h.quoted_span,
                                metric_id=mid,
                                direction=change["direction"],
                                current_period=curr_op.period,
                                target_scope=curr_op.scope,
                            )
                            exact = " ".join(quote_to_cite.split()) in " ".join(full_text.split())
                            if not span_ok or not exact:
                                quote_to_cite = full_text.strip()
                            if not quote_to_cite or len(quote_to_cite) > 1600:
                                rejected_candidates.append({"source_id": d_sid, "page": h.page_1based,
                                                            "reason": "verified_span_exceeds_citation_budget"})
                                continue
                            cit_num = len(sources) + 1
                            if "receipt" in doc_info:
                                doc_info["receipt"]["explanation_supported"] = True
                            pdf_url = f"/api/vn/pdf/{quote(d_sid, safe='')}.pdf#page={h.page_1based}"
                            sources.append(
                                {
                                    "id": f"vn_src_{cit_num}",
                                    "citation": cit_num,
                                    "role": "management_explanation",
                                    "source_role": doc_info["source_role"],
                                    "market": "VN_HOSE",
                                    "source_id": d_sid,
                                    "official_url": doc_info.get("official_url"),
                                    "local_pdf_url": pdf_url,
                                    "published_date": doc_info.get("published_date"),
                                    "content_sha256": f"sha256:{d_sha}",
                                    "page": h.page_1based,
                                    "period": curr_op.period,
                                    "scope": curr_op.scope,
                                    "quoted_span": quote_to_cite,
                                    "retrieval_mode": h.retrieval_mode,
                                }
                            )
                            verified_explanations.append(
                                {
                                    "citation": cit_num,
                                    "source_id": d_sid,
                                    "source_role": doc_info["source_role"],
                                    "page": h.page_1based,
                                    "scope": curr_op.scope,
                                    "quoted_span": quote_to_cite,
                                    "checks": checks,
                                }
                            )
                        elif reason.startswith("segment_only:"):
                            seg_label = reason.split(":", 1)[1] or "Segment"
                            cit_num = len(sources) + 1
                            seg_quote = h.quoted_span if len(h.quoted_span) >= 80 else full_text[:360].strip()
                            sources.append(
                                {
                                    "id": f"vn_src_{cit_num}",
                                    "citation": cit_num,
                                    "role": "segment_context",
                                    "source_role": doc_info["source_role"],
                                    "segment_label": seg_label,
                                    "market": "VN_HOSE",
                                    "source_id": d_sid,
                                    "official_url": doc_info.get("official_url"),
                                    "published_date": doc_info.get("published_date"),
                                    "content_sha256": f"sha256:{d_sha}",
                                    "page": h.page_1based,
                                    "period": curr_op.period,
                                    "scope": f"segment:{seg_label}",
                                    "quoted_span": seg_quote,
                                    "retrieval_mode": h.retrieval_mode,
                                }
                            )
                            segment_contexts.append(
                                {
                                    "citation": cit_num,
                                    "source_id": d_sid,
                                    "page": h.page_1based,
                                    "segment_label": seg_label,
                                    "quoted_span": seg_quote,
                                    "checks": checks,
                                }
                            )
                        else:
                            rejected_candidates.append(
                                {"source_id": d_sid, "page": h.page_1based, "reason": reason, "checks": checks, "preview": h.quoted_span[:120]}
                            )
        elif mkt_norm == "US_SEC" and sec_service is not None:
            candidate_passages: list[tuple[str, dict[str, Any]]] = []
            if mid in {"gross_margin", "operating_margin"} and hasattr(sec_service, "explain_margin_change"):
                try:
                    mb = sec_service.explain_margin_change(
                        issuer=tk,
                        metric_id=mid,
                        period_label=curr_op.period,
                        knowledge_as_of=cutoff,
                        language=lang,
                    )
                    for drv in mb.get("drivers") or []:
                        span = str(drv.get("quoted_span") or drv.get("quote") or drv.get("text") or "").strip()
                        if span:
                            candidate_passages.append((span, drv))
                    prim = mb.get("primary_evidence") or {}
                    if prim.get("quoted_span"):
                        candidate_passages.append((str(prim["quoted_span"]), prim))
                except Exception:
                    pass
            for span, src_meta in candidate_passages:
                ok_exp, checks, reason = verify_management_explanation_passage(
                    span,
                    metric_id=mid,
                    direction=change["direction"],
                    current_period=curr_op.period,
                    target_scope=curr_op.scope,
                )
                if ok_exp:
                    cit_num = len(sources) + 1
                    sources.append(
                        {
                            **src_meta,
                            "id": f"sec_src_{cit_num}",
                            "citation": cit_num,
                            "role": "management_explanation",
                            "market": "US_SEC",
                            "quoted_span": span,
                        }
                    )
                    verified_explanations.append({"citation": cit_num, "quoted_span": span, "checks": checks})
                elif reason.startswith("segment_only:"):
                    seg_label = reason.split(":", 1)[1] or "Segment"
                    cit_num = len(sources) + 1
                    sources.append(
                        {
                            **src_meta,
                            "id": f"sec_src_{cit_num}",
                            "citation": cit_num,
                            "role": "segment_context",
                            "segment_label": seg_label,
                            "market": "US_SEC",
                            "quoted_span": span,
                        }
                    )
                    segment_contexts.append({"citation": cit_num, "segment_label": seg_label, "quoted_span": span, "checks": checks})
                else:
                    rejected_candidates.append({"reason": reason, "checks": checks, "preview": span[:120]})

    # 5. Strict part-level & overall status gating (segment_contexts NEVER promote PARTIAL -> VERIFIED!)
    if not request.require_explanation:
        overall_status = "VERIFIED"
        explanation_status = "not_requested"
        expl_part_status = "NOT_REQUESTED"
    elif verified_explanations:
        overall_status = "VERIFIED"
        explanation_status = "verified"
        expl_part_status = "VERIFIED"
    else:
        overall_status = "PARTIAL"
        explanation_status = "withheld_unmatched"
        expl_part_status = "ABSTAIN"

    operand_sources = [s for s in sources if s.get("role") in {"prior_value", "current_value"}]
    explanation_sources = [s for s in sources if s.get("role") == "management_explanation"]
    parts_payload = {
        "operands": {
            "status": "VERIFIED",
            "prior_citations": prior_src_ids,
            "current_citations": current_src_ids,
            "sources": operand_sources,
        },
        "calculation": {
            "status": "VERIFIED",
            "direction": change["direction"],
            "delta_display": change["delta_display"],
            "sources": operand_sources,
        },
        "explanation": {
            "status": expl_part_status,
            "scope": curr_op.scope,
            "sources": explanation_sources,
            "segment_contexts": segment_contexts,
        },
    }

    # Build clean side-by-side comparison markdown with clickable sources & labeled segment context
    chg_txt = change["delta_display"]
    if change.get("pct_change_display"):
        chg_txt = f"{chg_txt} ({change['pct_change_display']})"
    elif change.get("pct_change_unavailable_reason") == "prior_period_zero":
        chg_txt = f"{chg_txt} ({'kỳ gốc = 0, không tính %' if lang == 'vi' else 'prior period = 0, % N/A'})"
    elif change.get("delta_bps_display"):
        chg_txt = f"{chg_txt} ({change['delta_bps_display']})"

    if not request.require_explanation:
        expl_col = "Không yêu cầu" if lang == "vi" else "Not requested"
    elif verified_explanations:
        expl_col = f"Đã xác minh ({curr_op.scope})" if lang == "vi" else f"Verified ({curr_op.scope})"
    else:
        expl_col = (
            f"Thiếu giải thích khớp phạm vi {curr_op.scope} (PARTIAL)"
            if lang == "vi"
            else f"No {curr_op.scope}-scope explanation verified (PARTIAL)"
        )

    p_cits_str = " ".join(f"[Source {i}]" for i in prior_src_ids)
    c_cits_str = " ".join(f"[Source {i}]" for i in current_src_ids)
    md_lines = [
        f"| Doanh nghiệp | Chỉ tiêu | {prior_op.period} | {curr_op.period} | Biến động | Giải thích |"
        if lang == "vi"
        else f"| Issuer | Metric | {prior_op.period} | {curr_op.period} | Change | Explanation |",
        "|---|---|---:|---:|---|---|",
        f"| **{tk}** ({mkt_norm}) | {metric_label} | {prior_op.typed_value.format_display(language=lang)} {p_cits_str} | "
        f"{curr_op.typed_value.format_display(language=lang)} {c_cits_str} | **{chg_txt}** | {expl_col} |",
    ]
    if verified_explanations:
        md_lines.append("")
        md_lines.append(
            f"**Giải thích đã xác minh (phạm vi {curr_op.scope}):**"
            if lang == "vi"
            else f"**Verified management explanation ({curr_op.scope} scope):**"
        )
        for ve in verified_explanations[:2]:
            pg_str = f" (trang {ve['page']})" if ve.get("page") else ""
            md_lines.append(f"- [Source {ve['citation']}]{pg_str}: “{ve['quoted_span']}”")
    if segment_contexts:
        md_lines.append("")
        md_lines.append(
            "**Bối cảnh theo mảng (không thay thế giải thích hợp nhất):**"
            if lang == "vi"
            else "**Segment context (labeled; does not verify consolidated scope):**"
        )
        for sc_ctx in segment_contexts[:2]:
            pg_str = f" (trang {sc_ctx['page']})" if sc_ctx.get("page") else ""
            md_lines.append(
                f"- **[{sc_ctx['segment_label']}]** [Source {sc_ctx['citation']}]{pg_str}: “{sc_ctx['quoted_span']}”"
            )

    prior_cell_out = {**prior_op.cell, "role": "prior_value", "citations": prior_src_ids}
    curr_cell_out = {**curr_op.cell, "role": "current_value", "citations": current_src_ids}

    return {
        "schema": "fisco-variance-explanation-v1",
        "status": overall_status,
        "explanation_status": explanation_status,
        "require_explanation": request.require_explanation,
        "market": mkt_norm,
        "ticker": tk,
        "metric_id": mid,
        "metric_label": metric_label,
        "prior_period": prior_op.period,
        "current_period": curr_op.period,
        "scope": curr_op.scope,
        "revision_policy": request.revision_policy,
        "selected_source_id": request.selected_source_id,
        "knowledge_as_of": cutoff,
        "prior_value": {**prior_op.typed_value.to_dict(language=lang), "period": prior_op.period, "scope": prior_op.scope, "citations": prior_src_ids},
        "current_value": {**curr_op.typed_value.to_dict(language=lang), "period": curr_op.period, "scope": curr_op.scope, "citations": current_src_ids},
        "change": change,
        "parts": parts_payload,
        "cells": [prior_cell_out, curr_cell_out],
        "management_explanations": verified_explanations,
        "segment_contexts": segment_contexts,
        "rejected_explanation_candidates": rejected_candidates[:5],
        "explanation_search": explanation_search,
        "sources": sources,
        "answer": "\n".join(md_lines),
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


def explain_metric_change(
    *,
    ticker: str,
    metric_id: str,
    prior_period: str = "FY2023",
    current_period: str = "FY2024",
    market: str = "VN_HOSE",
    scope: str = "consolidated",
    revision_policy: str = "latest_known_by_cutoff",
    selected_source_id: str | None = None,
    require_explanation: bool = True,
    vn_provider: Any | None = None,
    sec_service: Any | None = None,
    knowledge_as_of: str | None = None,
    language: str = "vi",
    use_reranker: bool = False,
    clock: Callable[[], date] | None = None,
    companion_disclosures: Sequence[Mapping[str, Any]] | None = None,
    use_legacy_fixed_topics: bool = False,
) -> dict[str, Any]:
    """Backward-compatible entry point delegating to the unified `execute_variance_analysis` engine."""
    req = VarianceRequest(
        market=market,
        ticker=ticker,
        metric_id=metric_id,
        prior_period=prior_period,
        current_period=current_period,
        scope=scope,
        knowledge_as_of=knowledge_as_of,
        revision_policy=revision_policy,
        selected_source_id=selected_source_id,
        require_explanation=require_explanation,
        language=language,
        use_reranker=use_reranker,
    )
    return execute_variance_analysis(
        req,
        vn_provider=vn_provider,
        sec_service=sec_service,
        clock=clock,
        companion_disclosures=companion_disclosures,
        use_legacy_fixed_topics=use_legacy_fixed_topics,
    )
