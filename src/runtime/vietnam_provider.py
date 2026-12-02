"""Vietnam Market Provider (`VietnamVasProvider`) implementing FiSco's shared `MarketProvider` contract.

Shares FiSco's core Evidence Ledger, `Decimal` `CalcNode` tree, Verifier (`0 false VERIFIED`),
Peer Grid, declarative Charts, and Excel formula export across Vietnam listed & private PDF filings:
- Supports `VN` multi-venue registry (`HOSE`, `HNX`, `UPCOM`, and unlisted `user_upload` SMEs)
- Enforces point-in-time cutoff (`published_on_vn <= knowledge_as_of`, `Asia/Ho_Chi_Minh`)
- Enforces strict scope matching (`consolidated` vs `parent`/`separate`, HR group vs role-specific)
- Supports VAS-TT200 (< 2026), VAS-TT99 (>= 2026), Banking (QĐ16/TT49/TT27), Securities (TT210/TT334)
- Supports side-by-side version comparison (e.g. SSI Q2 filed vs H1 reviewed) with 2 SourceLocators
  and `Decimal` subtraction, citing explanatory disclosures ONLY when verbatim evidence exists.
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from src.ingestion.vn_pdf_parser import (
    VAS_TT200_CODE_TO_METRIC,
    classify_pdf_pages,
    extract_vn_hr_fact_from_text,
    normalize_ws,
    search_vn_pdf_passages,
    strip_vietnamese_diacritics,
    verify_vas_six_equations,
)
from src.ingestion.vn_pdf_store import (
    DEFAULT_VN_CACHE_ROOT,
    DEFAULT_VN_MANIFEST_PATH,
    VnCellOrSpanRecord,
    VnDisclosureEvent,
    VnDocumentVersion,
    VnPilotCache,
)
from src.runtime.calc_tree import (
    CalcNode,
    DivideNode,
    LeafNode,
    SubtractNode,
    evaluate_calc_tree,
    operand_key_for,
)
from src.runtime.chart_spec import build_declarative_chart_spec
from src.runtime.market_provider import (
    NormalizedFact,
    NormalizedFiling,
    NormalizedIssuer,
    SourceLocator,
    build_peer_grid_from_provider,
    vietnam_accounting_regime_for_fiscal_year,
)
from src.runtime.peer_grid_export import export_peer_grid_xlsx

VN_PROVIDER_ID = "fisco_vietnam_vas_pdf_v1"

# Official Vietnamese issuer directory for pilot & sector specialization (extensible via user uploads)
VN_ISSUER_DIRECTORY: dict[str, dict[str, Any]] = {
    "FPT": {
        "name": "Công ty Cổ phần FPT",
        "aliases": ("fpt", "tap doan fpt", "fpt corp", "fpt corporation"),
        "venue": "HOSE",
        "sector": "corporate",
        "regime_2024": "VAS-TT200",
    },
    "VCB": {
        "name": "Ngân hàng TMCP Ngoại thương Việt Nam (Vietcombank)",
        "aliases": ("vcb", "vietcombank", "ngoai thuong viet nam"),
        "venue": "HOSE",
        "sector": "banking",
        "regime_2024": "VAS-TT49",
    },
    "SSI": {
        "name": "Công ty Cổ phần Chứng khoán SSI",
        "aliases": ("ssi", "chung khoan ssi", "ssi securities"),
        "venue": "HOSE",
        "sector": "securities",
        "regime_2024": "VAS-TT210-TT334",
    },
    "HPG": {
        "name": "Công ty Cổ phần Tập đoàn Hòa Phát",
        "aliases": ("hpg", "hoa phat", "tap doan hoa phat"),
        "venue": "HOSE",
        "sector": "corporate",
        "regime_2024": "VAS-TT200",
    },
    "VNM": {
        "name": "Công ty Cổ phần Sữa Việt Nam (Vinamilk)",
        "aliases": ("vnm", "vinamilk", "sua viet nam"),
        "venue": "HOSE",
        "sector": "corporate",
        "regime_2024": "VAS-TT200",
    },
    "MWG": {
        "name": "Công ty Cổ phần Đầu tư Thế Giới Di Động",
        "aliases": ("mwg", "the gioi di dong", "mobile world"),
        "venue": "HOSE",
        "sector": "corporate",
        "regime_2024": "VAS-TT200",
    },
    "PNJ": {
        "name": "Công ty Cổ phần Vàng bạc Đá quý Phú Nhuận",
        "aliases": ("pnj", "phu nhuan", "vang bac da quy phu nhuan"),
        "venue": "HOSE",
        "sector": "corporate",
        "regime_2024": "VAS-TT200",
    },
    "TCB": {
        "name": "Ngân hàng TMCP Kỹ thương Việt Nam (Techcombank)",
        "aliases": ("tcb", "techcombank", "ky thuong viet nam"),
        "venue": "HOSE",
        "sector": "banking",
        "regime_2024": "VAS-TT49",
    },
    "VCI": {
        "name": "Công ty Cổ phần Chứng khoán Vietcap",
        "aliases": ("vci", "vietcap", "chung khoan vietcap"),
        "venue": "HOSE",
        "sector": "securities",
        "regime_2024": "VAS-TT210-TT334",
    },
    "CII": {
        "name": "Công ty Cổ phần Đầu tư Hạ tầng Kỹ thuật TP. Hồ Chí Minh",
        "aliases": ("cii", "ha tang ky thuat tp hcm"),
        "venue": "HOSE",
        "sector": "corporate",
        "regime_2024": "VAS-TT200",
    },
    "GAS": {
        "name": "Tổng Công ty Khí Việt Nam (PV GAS)",
        "aliases": ("gas", "pv gas", "khi viet nam"),
        "venue": "HOSE",
        "sector": "corporate",
        "regime_2024": "VAS-TT200",
    },
    "MSN": {
        "name": "Công ty Cổ phần Tập đoàn Masan",
        "aliases": ("msn", "masan", "tap doan masan"),
        "venue": "HOSE",
        "sector": "corporate",
        "regime_2024": "VAS-TT200",
    },
}

# Derived ratio definitions shared across Corporate (TT200/TT99), Banking (TT49/TT27), Securities (TT210/TT334)
VN_DERIVED_RATIO_SPECS: dict[str, dict[str, Any]] = {
    "gross_margin": {
        "numerator": "gross_profit",
        "denominator": "revenue",
        "label_vi": "Biên lợi nhuận gộp",
        "label_en": "Gross Margin",
        "definition_vi": "Lợi nhuận gộp (Mã 20) / Doanh thu thuần (Mã 10)",
        "definition_en": "Gross Profit (Code 20) / Net Revenue (Code 10)",
        "sectors": ("corporate",),
    },
    "operating_margin": {
        "numerator": "operating_income",
        "denominator": "revenue",
        "label_vi": "Biên lợi nhuận hoạt động",
        "label_en": "Operating Margin",
        "definition_vi": "Lợi nhuận thuần từ HĐKD (Mã 30) / Doanh thu thuần (Mã 10)",
        "definition_en": "Operating Income (Code 30) / Net Revenue (Code 10)",
        "sectors": ("corporate",),
    },
    "net_margin": {
        "numerator": "net_income",
        "denominator": "revenue",
        "label_vi": "Biên lợi nhuận ròng",
        "label_en": "Net Profit Margin",
        "definition_vi": "Lợi nhuận sau thuế (Mã 60) / Doanh thu thuần (Mã 10)",
        "definition_en": "Net Profit After Tax (Code 60) / Net Revenue (Code 10)",
        "sectors": ("corporate",),
    },
    "nim": {
        "numerator": "net_interest_income",
        "denominator": "average_earning_assets",
        "label_vi": "Biên lãi ròng (NIM)",
        "label_en": "Net Interest Margin (NIM)",
        "definition_vi": "Thu nhập lãi thuần (NII) / Tài sản sinh lời bình quân (theo QĐ16/TT49)",
        "definition_en": "Net Interest Income (NII) / Average Earning Assets (QĐ16/TT49)",
        "sectors": ("banking",),
    },
    "cir": {
        "numerator": "operating_expenses_bank",
        "denominator": "total_operating_income",
        "label_vi": "Tỷ lệ chi phí trên thu nhập (CIR)",
        "label_en": "Cost-to-Income Ratio (CIR)",
        "definition_vi": "Chi phí hoạt động / Tổng thu nhập hoạt động (TOI)",
        "definition_en": "Operating Expenses / Total Operating Income (TOI)",
        "sectors": ("banking",),
    },
    "casa_ratio": {
        "numerator": "demand_deposits",
        "denominator": "customer_deposits",
        "label_vi": "Tỷ lệ tiền gửi không kỳ hạn (CASA)",
        "label_en": "CASA Ratio",
        "definition_vi": "Tiền gửi không kỳ hạn / Tổng tiền gửi của khách hàng",
        "definition_en": "Demand Deposits / Total Customer Deposits",
        "sectors": ("banking",),
    },
    "npl_ratio": {
        "numerator": "non_performing_loans",
        "denominator": "customer_loans",
        "label_vi": "Tỷ lệ nợ xấu (NPL nhóm 3–5)",
        "label_en": "Non-Performing Loan Ratio (NPL Groups 3–5)",
        "definition_vi": "Nợ xấu (nhóm 3, 4, 5 theo TT11/TT31) / Tổng dư nợ cho vay khách hàng",
        "definition_en": "NPL (Groups 3–5) / Gross Loans to Customers",
        "sectors": ("banking",),
    },
    "llr": {
        "numerator": "loan_loss_allowance",
        "denominator": "non_performing_loans",
        "label_vi": "Tỷ lệ bao phủ nợ xấu (LLR)",
        "label_en": "Loan Loss Reserve Coverage Ratio (LLR)",
        "definition_vi": "Dự phòng rủi ro cho vay khách hàng / Tổng nợ xấu nhóm 3–5",
        "definition_en": "Loan Loss Allowance / Non-Performing Loans (Groups 3–5)",
        "sectors": ("banking",),
    },
}

_VN_METRIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("headcount", re.compile(r"nhân\s+sự|cán\s+bộ\s+nhân\s+viên|cbnv|quy\s+mô\s+lao\s+động|số\s+lượng\s+nhân\s+viên|headcount|employees", re.I)),
    ("avg_monthly_income", re.compile(r"thu\s+nhập\s+bình\s+quân|lương\s+bình\s+quân|mức\s+thu\s+nhập|average\s+(?:monthly\s+)?income", re.I)),
    ("net_interest_income", re.compile(r"thu\s+nhập\s+lãi\s+thuần|\bnii\b|net\s+interest\s+income", re.I)),
    ("total_operating_income", re.compile(r"tổng\s+thu\s+nhập\s+hoạt\s+động|\btoi\b|total\s+operating\s+income", re.I)),
    ("nim", re.compile(r"\bnim\b|biên\s+lãi\s+ròng|net\s+interest\s+margin", re.I)),
    ("cir", re.compile(r"\bcir\b|chi\s+phí\s+trên\s+thu\s+nhập|cost[- ]to[- ]income", re.I)),
    ("casa_ratio", re.compile(r"\bcasa\b|tiền\s+gửi\s+không\s+kỳ\s+hạn", re.I)),
    ("llr", re.compile(r"\bllr\b|bao\s+phủ\s+nợ\s+xấu|loan\s+loss\s+(?:reserve|coverage)", re.I)),
    ("npl_ratio", re.compile(r"tỷ\s+lệ\s+nợ\s+xấu|\bnpl\b|nợ\s+xấu\s+nhóm\s+3", re.I)),
    ("fvtpl_assets", re.compile(r"\bfvtpl\b|tài\s+sản\s+tài\s+chính\s+ghi\s+nhận\s+thông\s+qua\s+lãi", re.I)),
    ("margin_loans", re.compile(r"cho\s+vay\s+margin|dư\s+nợ\s+margin|các\s+khoản\s+cho\s+vay\s+ký\s+quỹ|margin\s+loans?", re.I)),
    ("brokerage_revenue", re.compile(r"doanh\s+thu\s+(?:nghiệp\s+vụ\s+)?môi\s+giới|brokerage\s+revenue", re.I)),
    ("gross_margin", re.compile(r"biên\s+lợi\s+nhuận\s+gộp|gross\s+margin", re.I)),
    ("operating_margin", re.compile(r"biên\s+lợi\s+nhuận\s+hoạt\s+động|operating\s+margin", re.I)),
    ("net_margin", re.compile(r"biên\s+lợi\s+nhuận\s+(?:ròng|sau\s+thuế)|net\s+(?:profit\s+)?margin", re.I)),
    ("gross_profit", re.compile(r"lợi\s+nhuận\s+gộp|gross\s+profit", re.I)),
    ("operating_income", re.compile(r"lợi\s+nhuận\s+thuần\s+từ\s+hoạt\s+động\s+kinh\s+doanh|lợi\s+nhuận\s+hoạt\s+động|operating\s+income", re.I)),
    ("pretax_income", re.compile(r"lợi\s+nhuận\s+(?:kế\s+toán\s+)?trước\s+thuế|\blntt\b|profit\s+before\s+tax", re.I)),
    ("net_income", re.compile(r"lợi\s+nhuận\s+sau\s+thuế|lợi\s+nhuận\s+ròng|\blnst\b|net\s+(?:income|profit)", re.I)),
    ("revenue", re.compile(r"doanh\s+thu\s+thuần|doanh\s+thu\s+hoạt\s+động|doanh\s+thu|net\s+revenue|revenue", re.I)),
    ("total_assets", re.compile(r"tổng\s+(?:cộng\s+)?tài\s+sản|total\s+assets", re.I)),
    ("total_equity", re.compile(r"vốn\s+chủ\s+sở\s+hữu|\bvcsh\b|total\s+equity", re.I)),
    ("operating_cash_flow", re.compile(r"lưu\s+chuyển\s+tiền\s+(?:thuần\s+)?từ\s+hoạt\s+động\s+kinh\s+doanh|dòng\s+tiền\s+hoạt\s+động|operating\s+cash\s+flow", re.I)),
)

_NARROW_HR_ROLE_RE = re.compile(
    r"lương\s+cơ\s+bản|theo\s+chức\s+danh|theo\s+vị\s+trí|vị\s+trí\s+cụ\s+thể|"
    r"kỹ\s+sư|chuyên\s+viên|trưởng\s+phòng|giám\s+đốc\s+chi\s+nhánh|giao\s+dịch\s+viên|"
    r"base\s+salary\s+(?:for|of)\s+(?:a|an|the)?\s*(?:software|branch|role|position|specific)",
    re.I,
)

_VN_NOTE_TOPIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bond_maturity", re.compile(r"trái\s+phiếu(?:\s+đáo\s+hạn|\s+doanh\s+nghiệp)?|bond\s+maturit", re.I)),
    ("related_party", re.compile(r"bên\s+liên\s+quan|giao\s+dịch\s+với\s+các\s+bên\s+liên\s+quan|related[- ]part", re.I)),
    ("project_inventory", re.compile(r"hàng\s+tồn\s+kho\s+theo\s+dự\s+án|chi\s+phí\s+sản\s+xuất\s+kinh\s+doanh\s+dở\s+dang|project\s+inventor", re.I)),
    ("auditor_opinion", re.compile(r"ý\s+kiến\s+(?:của\s+)?kiểm\s+toán|vấn\s+đề\s+cần\s+nhấn\s+mạnh|ngoại\s+trừ|auditor.?s?\s+opinion", re.I)),
    ("accounting_regime_change", re.compile(r"thông\s+tư\s+99|\btt99\b|thông\s+tư\s+43|\btt43\b|chuyển\s+đổi\s+chế\s+độ\s+kế\s+toán", re.I)),
)


def _format_vnd_display(value: Decimal, *, scale: int = 1_000_000, unit: str = "VND", out_lang: str = "vi") -> str:
    if unit == "people":
        s = f"{int(value):,}"
        return f"{s.replace(',', '.')} người" if out_lang == "vi" else f"{s} employees"
    if unit == "VND/month":
        m = (value / Decimal("1000000")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        m_str = str(m).rstrip("0").rstrip(".")
        return f"{m_str} triệu đồng/tháng" if out_lang == "vi" else f"VND {m_str} million/month"
    if unit == "ratio":
        pct = (value * Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return f"{pct}%"
    if scale >= 1_000_000_000:
        b = (value / Decimal("1000000000")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        s = f"{b:,.2f}"
        return f"{s.replace(',', '_').replace('.', ',').replace('_', '.')} tỷ đồng" if out_lang == "vi" else f"VND {s} billion"
    if scale >= 1_000_000:
        m = (value / Decimal("1000000")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        s = f"{m:,.0f}" if m == m.to_integral_value() else f"{m:,.2f}"
        return f"{s.replace(',', '_').replace('.', ',').replace('_', '.')} triệu đồng" if out_lang == "vi" else f"VND {s} million"
    s = f"{value:,.0f}"
    return f"{s.replace(',', '.')} đồng" if out_lang == "vi" else f"VND {s}"


def _parse_cutoff(cutoff: date | str | None) -> date:
    if cutoff is None:
        return date.today()
    if isinstance(cutoff, date):
        return cutoff
    return date.fromisoformat(str(cutoff).strip()[:10])


def _extract_vn_requested_scope(question: str) -> str | None:
    folded = strip_vietnamese_diacritics(question).casefold()
    if re.search(r"cong\s+ty\s+me|bao\s+cao\s+rieng|bctc\s+rieng|\bseparate\b|\bparent\b", folded):
        return "parent"
    if re.search(r"hop\s+nhat|toan\s+tap\s+doan|\bconsolidated\b|\bgroup\b", folded):
        return "consolidated"
    return None


def _extract_vn_requested_period(question: str) -> str | None:
    m_q = re.search(r"(?:quý|quy|Q)\s*([1-4])\s*(?:năm|nam|FY|/)?\s*((?:19|20)\d{2})", question, re.I)
    if m_q:
        return f"Q{m_q.group(1)} FY{m_q.group(2)}"
    m_h1 = re.search(r"(?:6\s*tháng|bán\s+niên|ban\s+nien|H1|6M)\s*(?:đầu\s+năm\s+|năm\s+|FY\s*)?((?:19|20)\d{2})", question, re.I)
    if m_h1:
        return f"6M FY{m_h1.group(1)}"
    m_fy = re.search(r"(?:năm\s+tài\s+chính|năm|nam|FY|cuối\s+năm)\s*((?:19|20)\d{2})", question, re.I)
    if m_fy:
        return f"FY{m_fy.group(1)}"
    m_y = re.search(r"\b(20\d{2})\b", question)
    if m_y:
        return f"FY{m_y.group(1)}"
    return None


class VietnamVasProvider:
    """Market-independent `MarketProvider` implementation for Vietnam corporate, bank, and securities filings."""

    market = "VN"
    provider_id = VN_PROVIDER_ID

    def __init__(
        self,
        *,
        cache: VnPilotCache | None = None,
        root: Path = DEFAULT_VN_CACHE_ROOT,
        manifest_path: Path = DEFAULT_VN_MANIFEST_PATH,
    ) -> None:
        self.cache = cache if cache is not None else VnPilotCache(root=root, manifest_path=manifest_path)
        self._facts: list[NormalizedFact] = []
        self._notes: list[dict[str, Any]] = []
        self._custom_issuers: dict[str, dict[str, Any]] = {}

    def register_issuer(
        self,
        ticker: str,
        *,
        name: str,
        venue: str | None = None,
        sector: str = "corporate",
        aliases: Sequence[str] = (),
    ) -> None:
        t = ticker.strip().upper()
        self._custom_issuers[t] = {
            "name": name,
            "venue": venue.strip().upper() if venue else None,
            "sector": sector,
            "aliases": tuple(strip_vietnamese_diacritics(a).casefold() for a in (t, name, *aliases)),
        }

    def add_facts(self, facts: Sequence[NormalizedFact]) -> None:
        self._facts.extend(facts)

    def add_note_passage(
        self,
        *,
        issuer: str,
        filing_id: str,
        topic: str,
        period_label: str,
        scope: str,
        published_on_vn: str,
        page_1based: int,
        section: str,
        quoted_span: str,
        content_sha256: str,
        official_url: str | None = None,
        bbox: tuple[float, float, float, float] | None = None,
        extraction_method: str = "native_pdf_text",
    ) -> None:
        self._notes.append(
            {
                "issuer": issuer.strip().upper(),
                "filing_id": filing_id,
                "topic": topic,
                "period_label": period_label,
                "scope": scope,
                "published_on_vn": published_on_vn,
                "page_1based": page_1based,
                "page_index0": page_1based - 1,
                "section": section,
                "quoted_span": normalize_ws(quoted_span),
                "content_sha256": content_sha256,
                "official_url": official_url,
                "bbox": bbox,
                "extraction_method": extraction_method,
            }
        )

    def _all_issuers(self) -> dict[str, dict[str, Any]]:
        merged = dict(VN_ISSUER_DIRECTORY)
        merged.update(self._custom_issuers)
        for ev in self.cache.events:
            if ev.issuer not in merged:
                merged[ev.issuer] = {
                    "name": ev.issuer,
                    "aliases": (ev.issuer.casefold(),),
                    "venue": ev.venue_at_period_end,
                    "sector": "corporate",
                }
        return merged

    def resolve_issuer(self, query: str) -> NormalizedIssuer:
        cleaned = strip_vietnamese_diacritics(query or "").strip()
        if not cleaned:
            raise ValueError("Empty Vietnam issuer query.")
        directory = self._all_issuers()
        upper = cleaned.upper()
        if upper in directory:
            info = directory[upper]
            venue = info.get("venue")
            return NormalizedIssuer(
                issuer_id=f"VN:{upper}",
                market=self.market,
                provider=self.provider_id,
                ticker=upper,
                name=str(info["name"]),
                native_id=f"{venue}:{upper}" if venue else f"PRIVATE:{upper}",
                default_currency="VND",
                accounting_regime=str(info.get("regime_2024") or "VAS-TT200"),
                extra={"venue": venue, "country": "VN", "sector": info.get("sector", "corporate")},
            )
        low = cleaned.casefold()
        for ticker, info in directory.items():
            aliases = info.get("aliases") or ()
            if low in aliases or any(re.search(r"(?<!\w)" + re.escape(a) + r"(?!\w)", low) for a in aliases if len(a) >= 3):
                venue = info.get("venue")
                return NormalizedIssuer(
                    issuer_id=f"VN:{ticker}",
                    market=self.market,
                    provider=self.provider_id,
                    ticker=ticker,
                    name=str(info["name"]),
                    native_id=f"{venue}:{ticker}" if venue else f"PRIVATE:{ticker}",
                    default_currency="VND",
                    accounting_regime=str(info.get("regime_2024") or "VAS-TT200"),
                    extra={"venue": venue, "country": "VN", "sector": info.get("sector", "corporate")},
                )
        raise ValueError(f"Could not resolve Vietnam issuer '{query}'.")

    def extract_issuers_from_question(self, question: str) -> list[NormalizedIssuer]:
        folded = strip_vietnamese_diacritics(question or "").casefold()
        found: list[NormalizedIssuer] = []
        seen: set[str] = set()
        for ticker, info in self._all_issuers().items():
            # Match ticker word or alias
            matched = bool(re.search(r"(?<!\w)" + re.escape(ticker.casefold()) + r"(?!\w)", folded))
            if not matched:
                for alias in info.get("aliases") or ():
                    if len(alias) >= 3 and re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", folded):
                        matched = True
                        break
            if matched and ticker not in seen:
                seen.add(ticker)
                found.append(self.resolve_issuer(ticker))
        return found

    def list_filings_and_events(
        self,
        issuer: str,
        *,
        knowledge_as_of: date | str | None = None,
        forms: Sequence[str] | None = None,
        start_date: date | str | None = None,
        limit: int = 20,
        force_revalidate: bool = False,
    ) -> list[NormalizedFiling]:
        resolved = self.resolve_issuer(issuer)
        cutoff = _parse_cutoff(knowledge_as_of)
        cutoff_iso = cutoff.isoformat()
        start_iso = _parse_cutoff(start_date).isoformat() if start_date is not None else None
        allowed_forms = {f.upper() for f in forms} if forms else None

        out: list[NormalizedFiling] = []
        for ver in self.cache.versions:
            if ver.issuer != resolved.ticker:
                continue
            ev = self.cache.get_event(ver.event_id)
            if ev is None:
                continue
            pub_date = ev.published_on_vn
            if pub_date is not None and pub_date > cutoff_iso:
                continue
            if start_iso is not None and pub_date is not None and pub_date < start_iso:
                continue
            if allowed_forms is not None and ev.document_kind.upper() not in allowed_forms:
                continue
            rev_kind = "RESTATED" if ver.previous_version_id else "ORIGINAL"
            out.append(
                NormalizedFiling(
                    filing_id=ver.version_id,
                    issuer_id=resolved.issuer_id,
                    market=self.market,
                    provider=self.provider_id,
                    form_type=ev.document_kind,
                    filing_date=pub_date or (ver.checked_on or ""),
                    report_date=ev.period_end,
                    published_at=f"{pub_date}T17:00:00+07:00" if pub_date else None,
                    official_url=ver.pdf_url,
                    content_sha256=f"sha256:{ver.content_sha256}" if ver.content_sha256 else "",
                    revision_kind=rev_kind,
                    original_filing_id=ver.previous_version_id,
                    accounting_regime=ver.accounting_regime,
                    reporting_scope=ev.scope,
                )
            )
        out.sort(key=lambda f: (f.filing_date, f.report_date or "", f.filing_id), reverse=True)
        return out[:limit]

    def retrieve_financial_facts(
        self,
        issuer: str,
        *,
        metrics: Sequence[str],
        periods: Sequence[str] | None = None,
        knowledge_as_of: date | str | None = None,
        revision_policy: str = "latest_known_by_cutoff",
        requested_currency: str | None = None,
        requested_scope: str | None = None,
    ) -> list[NormalizedFact]:
        resolved = self.resolve_issuer(issuer)
        cutoff_iso = _parse_cutoff(knowledge_as_of).isoformat()
        wanted_metrics = set(metrics)
        wanted_periods = set(periods) if periods else None

        eligible: list[NormalizedFact] = []
        for fact in self._facts:
            if fact.issuer_id != resolved.issuer_id:
                continue
            if wanted_metrics and fact.metric_id not in wanted_metrics:
                continue
            if wanted_periods is not None and fact.fiscal_period not in wanted_periods:
                continue
            if fact.filing_date and fact.filing_date > cutoff_iso:
                continue
            if requested_currency and fact.currency.upper() != requested_currency.upper():
                continue
            if requested_scope is not None:
                if requested_scope == "parent" and fact.reporting_scope not in {"parent", "separate"}:
                    continue
                if requested_scope == "consolidated" and fact.reporting_scope not in {"consolidated", "group"}:
                    continue
            eligible.append(fact)

        # Group by (metric_id, fiscal_period) preferring consolidated/group over parent/separate when scope unspecified
        grouped: dict[tuple[str, str], list[NormalizedFact]] = {}
        for f in eligible:
            grouped.setdefault((f.metric_id, f.fiscal_period), []).append(f)

        selected: list[NormalizedFact] = []
        for items in grouped.values():
            if requested_scope is None:
                consol = [f for f in items if f.reporting_scope in {"consolidated", "group"}]
                if consol:
                    items = consol
            items.sort(key=lambda f: (f.filing_date, f.filing_id))
            if revision_policy == "as_originally_reported":
                originals = [f for f in items if f.revision_kind == "ORIGINAL"]
                selected.append(originals[0] if originals else items[0])
            else:
                selected.append(items[-1])
        return selected

    def open_cited_evidence(
        self,
        issuer: str,
        filing_id: str,
        *,
        locator: SourceLocator | None = None,
        query: str | None = None,
        max_blocks: int = 8,
        knowledge_as_of: date | str | None = None,
    ) -> dict[str, Any]:
        resolved = self.resolve_issuer(issuer)
        ver = self.cache.get_version(filing_id) or self.cache.get_version_by_source_id(filing_id)
        ev = self.cache.get_event(ver.event_id) if ver else None
        pdf_path = self.cache.cached_pdf_path(ver) if ver else None

        page_1based = locator.page if locator and locator.page else (locator.page_index0 + 1 if locator and locator.page_index0 is not None else 1)
        page_info: dict[str, Any] = {}
        if pdf_path is not None:
            probes = classify_pdf_pages(pdf_path, pages_1based=[page_1based], include_text=True)
            if probes:
                pr = probes[0]
                page_info = {
                    **pr.to_dict(),
                    "text_excerpt": pr.text[:1200],
                }
        return {
            "market": self.market,
            "provider": self.provider_id,
            "issuer": resolved.to_dict(),
            "filing_id": filing_id,
            "official_url": (ver.pdf_url if ver else None) or (locator.official_url if locator else None),
            "official_page_url": (
                f"{ver.pdf_url}#page={page_1based}" if ver and ver.pdf_url and page_1based else None
            ),
            "local_pdf_path": str(pdf_path) if pdf_path else None,
            "content_sha256": f"sha256:{ver.content_sha256}" if ver and ver.content_sha256 else (locator.content_sha256 if locator else ""),
            "published_on_vn": ev.published_on_vn if ev else None,
            "scope": ev.scope if ev else None,
            "accounting_regime": ver.accounting_regime if ver else None,
            "locator": locator.to_dict() if locator else None,
            "page_probe": page_info,
        }

    def compare_versions(
        self,
        issuer: str,
        *,
        period: str,
        cutoff_early: date | str,
        cutoff_late: date | str,
        metrics: Sequence[str] | None = None,
        scope: str = "consolidated",
    ) -> dict[str, Any]:
        """Compare two filing versions of the same issuer/period/scope across two cutoffs (e.g. SSI 01/08 vs 15/08/2024).

        Preserves BOTH SourceLocators and exact `Decimal` subtraction. Attaches an explanation ONLY when
        a verbatim explanatory disclosure/note passage is bound to the later version.
        """
        resolved = self.resolve_issuer(issuer)
        early_iso = _parse_cutoff(cutoff_early).isoformat()
        late_iso = _parse_cutoff(cutoff_late).isoformat()

        early_filings = self.list_filings_and_events(resolved.ticker, knowledge_as_of=early_iso)
        late_filings = self.list_filings_and_events(resolved.ticker, knowledge_as_of=late_iso)

        wanted = list(metrics) if metrics else sorted({f.metric_id for f in self._facts if f.issuer_id == resolved.issuer_id and f.fiscal_period == period})
        early_facts = {
            f.metric_id: f
            for f in self.retrieve_financial_facts(
                resolved.ticker,
                metrics=wanted,
                periods=[period],
                knowledge_as_of=early_iso,
                revision_policy="latest_known_by_cutoff",
                requested_scope=scope,
            )
        }
        late_facts = {
            f.metric_id: f
            for f in self.retrieve_financial_facts(
                resolved.ticker,
                metrics=wanted,
                periods=[period],
                knowledge_as_of=late_iso,
                revision_policy="latest_known_by_cutoff",
                requested_scope=scope,
            )
        }

        diffs: list[dict[str, Any]] = []
        for mid in wanted:
            f_early = early_facts.get(mid)
            f_late = late_facts.get(mid)
            if f_early is None or f_late is None:
                continue
            if f_early.reporting_scope != f_late.reporting_scope or f_early.currency != f_late.currency:
                continue
            # Build exact Decimal CalcNode subtraction keeping both source operands
            node_early = self._leaf_from_fact(f_early, resolved)
            node_late = self._leaf_from_fact(f_late, resolved)
            diff_node = SubtractNode(left=node_late, right=node_early, unit=f_late.currency)
            delta = evaluate_calc_tree(diff_node)

            # Attach explanation ONLY if verbatim explanatory disclosure exists for the later version
            explanations = [
                n
                for n in self._notes
                if n["issuer"] == resolved.ticker
                and n["filing_id"] == f_late.filing_id
                and n["topic"] in {"restatement_explanation", "auditor_opinion"}
            ]
            diffs.append(
                {
                    "metric_id": mid,
                    "fiscal_period": period,
                    "scope": f_late.reporting_scope,
                    "currency": f_late.currency,
                    "early_filing_id": f_early.filing_id,
                    "early_published_on_vn": f_early.filing_date,
                    "early_value": str(f_early.value),
                    "early_display": _format_vnd_display(f_early.value, scale=f_early.scale, unit=f_early.currency),
                    "early_locator": f_early.locator.to_dict(),
                    "late_filing_id": f_late.filing_id,
                    "late_published_on_vn": f_late.filing_date,
                    "late_value": str(f_late.value),
                    "late_display": _format_vnd_display(f_late.value, scale=f_late.scale, unit=f_late.currency),
                    "late_locator": f_late.locator.to_dict(),
                    "delta_value": str(delta),
                    "delta_display": _format_vnd_display(delta, scale=f_late.scale, unit=f_late.currency),
                    "value_changed": delta != 0,
                    "calc_tree": diff_node.to_dict(),
                    "verified_explanation": explanations[0] if explanations else None,
                    "explanation_status": "verified_disclosure" if explanations else "arithmetic_diff_only_no_explanatory_filing",
                }
            )

        return {
            "schema": "fisco-vn-version-diff-v1",
            "market": self.market,
            "issuer": resolved.to_dict(),
            "period": period,
            "scope": scope,
            "cutoff_early": early_iso,
            "cutoff_late": late_iso,
            "early_filings_visible": [f.filing_id for f in early_filings],
            "late_filings_visible": [f.filing_id for f in late_filings],
            "diffs": diffs,
        }

    def _try_live_pdf_hr_lookup(
        self,
        *,
        issuer: NormalizedIssuer,
        metric_id: str,
        cutoff: date,
        out_lang: str,
    ) -> NormalizedFact | None:
        """Read HR fact directly from a real cached Vietnam PDF (e.g. FPT page 123, VCB page 58)."""
        filings = self.list_filings_and_events(issuer.ticker, knowledge_as_of=cutoff)
        query_hint = (
            "nhân sự tập đoàn 31/12 tổng số cán bộ"
            if metric_id == "headcount"
            else "thu nhập bình quân triệu đồng tháng"
        )
        for f in filings:
            ver = self.cache.get_version(f.filing_id)
            if ver is None:
                continue
            pdf_path = self.cache.cached_pdf_path(ver)
            if pdf_path is None:
                continue
            # Scan top candidate pages (long annual reports can mention HR across 30+ pages)
            hits = search_vn_pdf_passages(pdf_path, query_hint, top_k=40)
            best_match: tuple[int, dict[str, Any], dict[str, Any]] | None = None
            for hit in hits:
                extracted = extract_vn_hr_fact_from_text(hit["text"], metric_kind=metric_id)
                if extracted is None:
                    continue
                span_low = extracted["quoted_span"].casefold()
                # Prefer group-wide / year-end headcount statements over smaller departmental counts
                priority = 0
                if metric_id == "headcount":
                    if any(k in span_low for k in ("tập đoàn", "toàn tập đoàn", "tổng số", "31/12")):
                        priority += 3
                    if extracted["value"] >= Decimal("10000"):
                        priority += 2
                    elif extracted["value"] >= Decimal("1000"):
                        priority += 1
                else:
                    if "triệu đồng" in span_low and "thu nhập bình quân" in span_low:
                        priority += 3
                if best_match is None or priority > best_match[0]:
                    best_match = (priority, hit, extracted)
            if best_match is not None:
                _, hit, extracted = best_match
                ev = self.cache.get_event(ver.event_id)
                scope = ev.scope if ev else "group"
                fp = f"FY{(f.report_date or '2024')[:4]}"
                loc = SourceLocator(
                    locator_type="pdf_page",
                    filing_id=ver.version_id,
                    official_url=f"{ver.pdf_url}#page={hit['page_1based']}" if ver.pdf_url else None,
                    content_sha256=f"sha256:{ver.content_sha256}",
                    section="Báo cáo thường niên — Thông tin nhân sự",
                    page=hit["page_1based"],
                    page_index0=hit["page_index0"],
                    page_width=hit["width"],
                    page_height=hit["height"],
                    rotation=hit["rotation"],
                    quoted_span=extracted["quoted_span"],
                    cell_text=extracted["raw_text"],
                    concept_id=f"VN_HR:{metric_id}",
                    binding_method="native_pdf_text_regex",
                    extraction_method="native_pdf_text",
                )
                return NormalizedFact(
                    fact_id=f"vn_pdf:{ver.version_id}:{metric_id}:p{hit['page_1based']}",
                    issuer_id=issuer.issuer_id,
                    filing_id=ver.version_id,
                    market=self.market,
                    provider=self.provider_id,
                    metric_id=metric_id,
                    fiscal_period=fp,
                    period_start=None,
                    period_end=f.report_date or "",
                    reporting_scope=scope,
                    accounting_basis=ver.accounting_regime,
                    value=extracted["value"],
                    currency=extracted["unit"],
                    scale=1_000_000 if extracted["unit"] == "VND/month" else 1,
                    filing_date=f.filing_date,
                    form_type=f.form_type,
                    locator=loc,
                )
        return None

    def answer_question(
        self,
        question: str,
        *,
        knowledge_as_of: date | str | None = None,
        language: str = "auto",
        selected_source_id: str | None = None,
    ) -> dict[str, Any]:
        """Answer a Vietnamese or English question over Vietnam filings with strict 0-false-VERIFIED guards."""
        started = time.perf_counter()
        cutoff = _parse_cutoff(knowledge_as_of)
        cutoff_iso = cutoff.isoformat()
        is_vi = bool(re.search(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", question, re.I))
        out_lang = ("vi" if is_vi else "en") if language == "auto" else language

        # Resolve issuer (explicitly selected report or extracted from question)
        issuers = self.extract_issuers_from_question(question)
        if not issuers and selected_source_id:
            ver = self.cache.get_version_by_source_id(selected_source_id) or self.cache.get_version(selected_source_id)
            if ver is not None:
                issuers = [self.resolve_issuer(ver.issuer)]

        if not issuers:
            return {
                "status": "UNSUPPORTED",
                "market": self.market,
                "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso,
                "answer": (
                    "Không xác định được doanh nghiệp Việt Nam nào trong câu hỏi. Hãy nêu rõ mã cổ phiếu (ví dụ FPT, VCB, SSI, HPG, VNM, MWG, PNJ) hoặc chọn hồ sơ mẫu."
                    if out_lang == "vi"
                    else "Could not identify a Vietnam issuer from the question. Please specify a ticker (e.g. FPT, VCB, SSI, HPG, VNM, MWG, PNJ) or select a report."
                ),
                "cells": [],
                "sources": [],
                "verification": {"disposition": "UNSUPPORTED", "reason_codes": ["vn_issuer_not_resolved"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        issuer = issuers[0]
        req_scope = _extract_vn_requested_scope(question)
        req_period = _extract_vn_requested_period(question)

        # Guard #1: Narrower HR role/base-salary question MUST NOT substitute bank-wide average income!
        if _NARROW_HR_ROLE_RE.search(question):
            return {
                "status": "ABSTAIN",
                "market": self.market,
                "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso,
                "answer": (
                    f"Hồ sơ công khai của {issuer.name} ({issuer.ticker}) chỉ công bố mức thu nhập bình quân chung, không có dữ liệu lương cơ bản theo chức danh/vị trí cụ thể như yêu cầu. Hệ thống từ chối suy diễn từ số bình quân."
                    if out_lang == "vi"
                    else f"{issuer.name} ({issuer.ticker}) public filings only disclose aggregate average income, not role-specific base salary. Refusing to substitute an aggregate average."
                ),
                "cells": [],
                "sources": [],
                "verification": {"disposition": "ABSTAIN", "reason_codes": ["narrower_hr_scope_unavailable"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        # Check note/disclosure topics first (V3: bond maturity, related party, project inventory, auditor opinion, TT99)
        matched_note_topic: str | None = None
        for topic_id, pat in _VN_NOTE_TOPIC_PATTERNS:
            if pat.search(question):
                matched_note_topic = topic_id
                break

        if matched_note_topic is not None:
            note_hits = [
                n
                for n in self._notes
                if n["issuer"] == issuer.ticker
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

        # Identify requested metric
        matched_metric: str | None = None
        for mid, pat in _VN_METRIC_PATTERNS:
            if pat.search(question):
                matched_metric = mid
                break

        if matched_metric is None:
            return {
                "status": "UNSUPPORTED",
                "market": self.market,
                "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso,
                "answer": (
                    f"Chưa nhận diện được chỉ tiêu tài chính hoặc nhân sự cụ thể cho {issuer.ticker}. Hãy hỏi cụ thể như doanh thu thuần hợp nhất, lợi nhuận sau thuế, biên lợi nhuận, nhân sự, thu nhập bình quân, NIM, nợ xấu hoặc FVTPL."
                    if out_lang == "vi"
                    else f"Could not identify a supported Vietnam financial or HR metric for {issuer.ticker}."
                ),
                "cells": [],
                "sources": [],
                "verification": {"disposition": "UNSUPPORTED", "reason_codes": ["vn_metric_not_recognized"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        # Check if derived ratio (e.g. gross_margin, operating_margin, NIM, CIR, CASA, NPL, LLR)
        if matched_metric in VN_DERIVED_RATIO_SPECS:
            spec = VN_DERIVED_RATIO_SPECS[matched_metric]
            num_id = spec["numerator"]
            den_id = spec["denominator"]
            periods_arg = [req_period] if req_period else None
            facts = self.retrieve_financial_facts(
                issuer.ticker,
                metrics=[num_id, den_id],
                periods=periods_arg,
                knowledge_as_of=cutoff_iso,
                requested_scope=req_scope,
            )
            by_period: dict[str, dict[str, NormalizedFact]] = {}
            for f in facts:
                by_period.setdefault(f.fiscal_period, {})[f.metric_id] = f
            complete_periods = [p for p, mp in sorted(by_period.items()) if num_id in mp and den_id in mp]
            if not complete_periods:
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
            chosen_p = complete_periods[-1]
            f_num = by_period[chosen_p][num_id]
            f_den = by_period[chosen_p][den_id]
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
                    {"metric_id": num_id, "value": str(f_num.value), "display_value": _format_vnd_display(f_num.value, scale=f_num.scale, unit=f_num.currency, out_lang=out_lang), "locator": f_num.locator.to_dict()},
                    {"metric_id": den_id, "value": str(f_den.value), "display_value": _format_vnd_display(f_den.value, scale=f_den.scale, unit=f_den.currency, out_lang=out_lang), "locator": f_den.locator.to_dict()},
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

        # Direct base fact lookup (structured facts first, then live PDF HR extraction fallback)
        periods_arg = [req_period] if req_period else None
        facts = self.retrieve_financial_facts(
            issuer.ticker,
            metrics=[matched_metric],
            periods=periods_arg,
            knowledge_as_of=cutoff_iso,
            requested_scope=req_scope,
        )
        if not facts and matched_metric in {"headcount", "avg_monthly_income"}:
            pdf_fact = self._try_live_pdf_hr_lookup(
                issuer=issuer,
                metric_id=matched_metric,
                cutoff=cutoff,
                out_lang=out_lang,
            )
            if pdf_fact is not None and (req_period is None or pdf_fact.fiscal_period == req_period):
                facts = [pdf_fact]

        if not facts:
            reason = "vn_scope_mismatch_or_unavailable" if req_scope else "vn_fact_unavailable_by_cutoff"
            return {
                "status": "ABSTAIN",
                "market": self.market,
                "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso,
                "answer": (
                    f"Không có dữ liệu đã xác minh cho chỉ tiêu '{matched_metric}' của {issuer.ticker}"
                    + (f" kỳ {req_period}" if req_period else "")
                    + (f" phạm vi {req_scope}" if req_scope else "")
                    + f" tính đến ngày chốt {cutoff_iso}."
                    if out_lang == "vi"
                    else f"No verified data found for '{matched_metric}' of {issuer.ticker} matching the requested period/scope through {cutoff_iso}."
                ),
                "cells": [],
                "sources": [],
                "verification": {"disposition": "ABSTAIN", "reason_codes": [reason]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        # Pick the latest matching period if user didn't specify one
        facts.sort(key=lambda f: (f.period_end or "", f.filing_date, f.filing_id))
        chosen = facts[-1]
        disp = _format_vnd_display(chosen.value, scale=chosen.scale, unit=chosen.currency, out_lang=out_lang)
        src = self._fact_to_source(chosen, issuer, citation=1)
        leaf = self._leaf_from_fact(chosen, issuer)
        cell = {
            "cell_id": f"vn_cell_{issuer.ticker}_{chosen.metric_id}_{chosen.fiscal_period}",
            "ticker": issuer.ticker,
            "company": issuer.name,
            "issuer_id": issuer.issuer_id,
            "market": self.market,
            "metric_id": chosen.metric_id,
            "fiscal_period": chosen.fiscal_period,
            "period_end": chosen.period_end,
            "reporting_scope": chosen.reporting_scope,
            "accounting_basis": chosen.accounting_basis,
            "value": str(chosen.value),
            "display_value": disp,
            "unit": chosen.currency,
            "scale": chosen.scale,
            "status": "verified",
            "filing_id": chosen.filing_id,
            "filing_date": chosen.filing_date,
            "form": chosen.form_type,
            "locator": chosen.locator.to_dict(),
            "calc_tree": leaf.to_dict(),
        }
        page_str = f", trang {chosen.locator.page}" if chosen.locator.page else ""
        quote_str = f"\nTrích dẫn gốc: “{chosen.locator.quoted_span}”" if chosen.locator.quoted_span else ""
        if out_lang == "vi":
            ans = (
                f"{chosen.locator.row_label or chosen.metric_id} của {issuer.name} ({issuer.ticker}) "
                f"kỳ {chosen.fiscal_period} (kết thúc {chosen.period_end}, phạm vi {chosen.reporting_scope}, "
                f"chế độ {chosen.accounting_basis}) là **{disp}** [Source 1] "
                f"(hồ sơ {chosen.form_type}, công bố ngày {chosen.filing_date}{page_str}).{quote_str}"
            )
        else:
            ans = (
                f"{chosen.locator.row_label or chosen.metric_id} of {issuer.name} ({issuer.ticker}) "
                f"for {chosen.fiscal_period} (period end {chosen.period_end}, scope={chosen.reporting_scope}, "
                f"regime={chosen.accounting_basis}) was **{disp}** [Source 1] "
                f"({chosen.form_type}, published {chosen.filing_date}{page_str}).{quote_str}"
            )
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

    def export_xlsx(
        self,
        issuers: Sequence[str],
        *,
        kpis: Sequence[str] = ("revenue", "operating_income", "operating_margin", "net_income"),
        knowledge_as_of: date | str | None = None,
        revision_policy: str = "latest_known_by_cutoff",
    ) -> bytes:
        """Build a shared Peer Grid and export a live-formula Excel workbook for Vietnam issuers."""
        grid = build_peer_grid_from_provider(
            self,
            list(issuers),
            kpis=tuple(kpis),
            knowledge_as_of=knowledge_as_of,
            revision_policy=revision_policy,
        )
        return export_peer_grid_xlsx(grid)

    def _leaf_from_fact(self, fact: NormalizedFact, issuer: NormalizedIssuer) -> LeafNode:
        op_key = operand_key_for(
            filing_id=fact.filing_id,
            metric_id=fact.metric_id,
            period_start=fact.period_start,
            period_end=fact.period_end or "",
            reporting_scope=fact.reporting_scope,
            concept=fact.locator.concept_id,
        )
        return LeafNode(
            operand_key=op_key,
            metric_id=fact.metric_id,
            fiscal_period=fact.fiscal_period,
            period_start=fact.period_start,
            period_end=fact.period_end or "",
            reporting_basis="latest_known_by_cutoff",
            unit=fact.currency,
            value=fact.value,
            issuer_id=issuer.issuer_id,
            filing_id=fact.filing_id,
            market=self.market,
            provider=self.provider_id,
            accounting_basis=fact.accounting_basis,
            reporting_scope=fact.reporting_scope,
            concept=fact.locator.concept_id,
            scale=fact.scale,
            locator_type=fact.locator.locator_type,
        )

    @staticmethod
    def _fact_to_source(fact: NormalizedFact, issuer: NormalizedIssuer, *, citation: int) -> dict[str, Any]:
        loc = fact.locator
        url = loc.official_url
        if url and loc.page and "#page=" not in url:
            url = f"{url}#page={loc.page}"
        return {
            "id": f"vn_src_{citation}",
            "citation": citation,
            "company": issuer.name,
            "ticker": issuer.ticker,
            "issuer_id": issuer.issuer_id,
            "market": fact.market,
            "filing_id": fact.filing_id,
            "form": fact.form_type,
            "filed": fact.filing_date,
            "period": fact.fiscal_period,
            "end": fact.period_end,
            "scope": fact.reporting_scope,
            "accounting_regime": fact.accounting_basis,
            "page": loc.page,
            "page_index0": loc.page_index0,
            "section": loc.section,
            "row_label": loc.row_label,
            "column_header": loc.column_header,
            "cell_text": loc.cell_text,
            "quoted_span": loc.quoted_span,
            "concept_id": loc.concept_id,
            "extraction_method": loc.extraction_method,
            "bbox": list(loc.bbox) if loc.bbox is not None else None,
            "page_width": loc.page_width,
            "page_height": loc.page_height,
            "rotation": loc.rotation,
            "url": url,
            "content_sha256": loc.content_sha256,
            "locator": loc.to_dict(),
        }
