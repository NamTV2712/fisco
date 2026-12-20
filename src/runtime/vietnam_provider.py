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
from copy import copy
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from src.ingestion.vn_pdf_parser import (
    VAS_TT200_CODE_TO_METRIC,
    classify_pdf_pages,
    extract_vn_hr_fact_from_text,
    normalize_ws,
    ocr_box_id,
    search_vn_pdf_passages,
    strip_vietnamese_diacritics,
    verify_vas_six_equations,
)
from src.ingestion.vn_companion_disclosures import DEFAULT_COMPANION_MANIFEST, load_companion_disclosures
from src.ingestion.vn_pdf_store import (
    DEFAULT_VN_CACHE_ROOT,
    DEFAULT_VN_MANIFEST_PATH,
    VnCellOrSpanRecord,
    VnDisclosureEvent,
    VnDocumentVersion,
    VnPilotCache,
)
from src.ingestion.vn_hose_client import (
    HoseFilingEntry,
    HoseLiveClient,
)
from src.ingestion.vn_top50_catalog import (
    DEFAULT_VN_TOP50_CATALOG_PATH,
    build_top50_issuer_directory,
    ensure_top50_filing_cached,
    find_top50_filing,
    find_top50_filing_by_source_id,
    load_vn_top50_catalog,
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
    compatible_period_operands,
    reporting_scope_key,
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

_VAS_CELL_TO_METRIC: dict[tuple[str, str], str] = {
    ("B05", "NPL"): "non_performing_loans",
    ("B05", "LOANS"): "customer_loans",
    ("B02", "01"): "gross_revenue",
    ("B02", "02"): "revenue_deductions",
    ("B02", "10"): "revenue",
    ("B02", "11"): "cost_of_revenue",
    ("B02", "20"): "gross_profit",
    ("B02", "23"): "interest_expense",
    ("B02", "25"): "selling_expenses",
    ("B02", "30"): "operating_income",
    ("B02", "50"): "pretax_income",
    ("B02", "60"): "net_income",
    ("B02", "61"): "net_income_parent",
    ("B01", "100"): "current_assets",
    ("B01", "200"): "non_current_assets",
    ("B01", "270"): "total_assets",
    ("B01", "300"): "total_liabilities",
    ("B01", "400"): "total_equity",
    ("B01", "440"): "total_liabilities_and_equity",
    # Tier-2 Banking B03/TCTD-HN (TT49/2014/TT-NHNN)
    ("B03_TCTD", "B03_I"): "net_interest_income",
    ("B03_TCTD", "B03_TOI"): "total_operating_income",
    ("B03_TCTD", "B03_VIII"): "operating_expenses_bank",
    ("B03_TCTD", "B03_XI"): "pretax_income",
    ("B03_TCTD", "B03_XIII"): "net_income",
    # Securities B02-CTCK (TT210/2014 & TT334/2016/TT-BTC)
    ("B02_CTCK", "01"): "fvtpl_gains",
    ("B02_CTCK", "06"): "brokerage_revenue",
    ("B02_CTCK", "20"): "revenue",
    ("B02_CTCK", "70"): "operating_income",
    ("B02_CTCK", "90"): "pretax_income",
    ("B02_CTCK", "200"): "net_income",
}

_VN_SEGMENT_NOTE_CUE_RE = re.compile(
    r"mảng\s+|bộ\s+phận|viễn\s+thông|cntt\s+nước\s+ngoài|cntt\s+trong\s+nước|nội\s+dung\s+số|giáo\s+dục|segment",
    re.I,
)

_VN_ADVISORY_RE = re.compile(
    r"có\s+nên\s+(?:mua|bán|đầu\s+tư|nắm\s+giữ)|nên\s+(?:mua|bán)\s+cổ\s+phiếu|khuyến\s+nghị\s+(?:mua|bán|đầu\s+tư)|"
    r"giá\s+mục\s+tiêu|dự\s+báo\s+giá\s+cổ\s+phiếu|should\s+i\s+(?:buy|sell|invest)|target\s+price|stock\s+pick",
    re.I,
)

_PARENT_PROFIT = re.compile(
    r"(?:lợi\s+nhuận\s+sau\s+thuế|\blnst\b)\s+(?:thuộc\s+về\s+|của\s+)?(?:các\s+)?cổ\s+đông\s+công\s+ty\s+mẹ"
    r"|\b(?:net\s+income|(?:net\s+)?profit(?:\s+after\s+tax)?)\s+attributable\s+to\s+"
    r"(?:(?:the\s+)?(?:owners|shareholders)\s+of\s+)?(?:the\s+)?parent\b",
    re.I,
)

_VN_METRIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("headcount", re.compile(r"nhân\s+sự|cán\s+bộ\s+nhân\s+viên|cbnv|quy\s+mô\s+lao\s+động|số\s+lượng\s+nhân\s+viên|headcount|employees", re.I)),
    ("avg_monthly_income", re.compile(r"thu\s+nhập\s+bình\s+quân|lương\s+bình\s+quân|mức\s+thu\s+nhập|average\s+(?:monthly\s+)?income", re.I)),
    ("net_interest_income", re.compile(r"thu\s+nhập\s+lãi\s+thuần|\bnii\b|net\s+interest\s+income", re.I)),
    ("total_operating_income", re.compile(r"tổng\s+thu\s+nhập\s+hoạt\s+động|\btoi\b|total\s+operating\s+income", re.I)),
    ("nim", re.compile(r"\bnim\b|biên\s+lãi\s+ròng|net\s+interest\s+margin", re.I)),
    ("cir", re.compile(r"\bcir\b|chi\s+phí\s+trên\s+thu\s+nhập|cost[- ]to[- ]income", re.I)),
    ("casa_ratio", re.compile(r"\bcasa\b|tiền\s+gửi\s+không\s+kỳ\s+hạn", re.I)),
    ("llr", re.compile(r"\bllr\b|bao\s+phủ\s+nợ\s+xấu|loan\s+loss\s+(?:reserve|coverage)", re.I)),
    ("npl_ratio", re.compile(r"tỷ\s+lệ\s+nợ\s+xấu|\bnpl\b|non[- ]performing loan(?:s)? ratio|nợ\s+xấu\s+nhóm\s+3", re.I)),
    ("fvtpl_assets", re.compile(r"\bfvtpl\b|tài\s+sản\s+tài\s+chính\s+ghi\s+nhận\s+thông\s+qua\s+lãi", re.I)),
    ("margin_loans", re.compile(r"cho\s+vay\s+margin|dư\s+nợ\s+margin|các\s+khoản\s+cho\s+vay\s+ký\s+quỹ|margin\s+loans?", re.I)),
    ("brokerage_revenue", re.compile(r"doanh\s+thu\s+(?:nghiệp\s+vụ\s+)?môi\s+giới|brokerage\s+revenue", re.I)),
    ("gross_margin", re.compile(r"biên\s+(?:lợi\s+nhuận\s+)?gộp|gross\s+margin", re.I)),
    ("operating_margin", re.compile(r"biên\s+lợi\s+nhuận\s+hoạt\s+động|operating\s+margin", re.I)),
    ("net_margin", re.compile(r"biên\s+lợi\s+nhuận\s+(?:ròng|sau\s+thuế)|net\s+(?:profit\s+)?margin", re.I)),
    ("gross_profit", re.compile(r"lợi\s+nhuận\s+gộp|gross\s+profit", re.I)),
    ("interest_expense", re.compile(r"chi\s+phí\s+lãi\s+vay|interest\s+expense", re.I)),
    ("selling_expenses", re.compile(r"chi\s+phí\s+bán\s+hàng|selling\s+expenses?", re.I)),
    ("cost_of_revenue", re.compile(r"giá\s+vốn\s+hàng\s+bán|giá\s+vốn|cost\s+of\s+(?:goods\s+sold|revenue)|\bcogs\b", re.I)),
    ("revenue_deductions", re.compile(r"các\s+khoản\s+giảm\s+trừ\s+doanh\s+thu|giảm\s+trừ\s+doanh\s+thu|revenue\s+deductions", re.I)),
    ("operating_income", re.compile(r"lợi\s+nhuận\s+thuần\s+từ\s+hoạt\s+động\s+kinh\s+doanh|lợi\s+nhuận\s+hoạt\s+động|operating\s+income", re.I)),
    ("pretax_income", re.compile(r"lợi\s+nhuận\s+(?:kế\s+toán\s+)?trước\s+thuế|\blntt\b|profit\s+before\s+tax|pre[- ]?tax\s+(?:income|profit)|income\s+before\s+(?:income\s+)?tax(?:es)?", re.I)),
    ("net_income_parent", _PARENT_PROFIT),
    ("net_income", re.compile(r"lợi\s+nhuận\s+sau\s+thuế|lợi\s+nhuận\s+ròng|\blnst\b|net\s+(?:income|profit)", re.I)),
    ("revenue", re.compile(r"doanh\s+thu\s+thuần|doanh\s+thu\s+hoạt\s+động|doanh\s+thu|net\s+(?:revenue|sales)|revenue", re.I)),
    ("total_liabilities_and_equity", re.compile(r"tổng\s+(?:cộng\s+)?nguồn\s+vốn|tổng\s+(?:cộng\s+)?nợ\s+phải\s+trả\s+và\s+vốn\s+chủ\s+sở\s+hữu|total\s+liabilities\s+and\s+equity", re.I)),
    ("total_liabilities", re.compile(r"tổng\s+(?:cộng\s+)?nợ\s+phải\s+trả|nợ\s+phải\s+trả|total\s+liabilities|\bliabilities\b", re.I)),
    ("total_assets", re.compile(r"tổng\s+(?:cộng\s+)?tài\s+sản|total\s+assets", re.I)),
    ("total_equity", re.compile(r"vốn\s+chủ\s+sở\s+hữu|\bvcsh\b|\b(?:total\s+)?equity\b", re.I)),
    ("operating_cash_flow", re.compile(r"lưu\s+chuyển\s+tiền\s+(?:thuần\s+)?từ\s+hoạt\s+động\s+kinh\s+doanh|dòng\s+tiền\s+hoạt\s+động|operating\s+cash\s+flow", re.I)),
)

def _requested_metrics(question: str) -> list[str]:
    """Keep distinct requests in order, without counting 'revenue' inside 'cost of revenue'."""
    matches = [
        (m.start(), m.end(), metric)
        for metric, pattern in _VN_METRIC_PATTERNS
        for regex in (pattern, re.compile(rf"\b{re.escape(metric)}\b", re.I))
        for m in regex.finditer(question)
    ]
    metrics: list[str] = []
    end = 0
    for start, stop, metric in sorted(matches, key=lambda hit: (hit[0], -hit[1])):
        if start >= end:
            end = stop
            if metric not in metrics:
                metrics.append(metric)
    return metrics


_NARROW_HR_ROLE_RE = re.compile(
    r"lương\s+cơ\s+bản|theo\s+chức\s+danh|theo\s+vị\s+trí|vị\s+trí\s+cụ\s+thể|"
    r"kỹ\s+sư|chuyên\s+viên|trưởng\s+phòng|giám\s+đốc\s+chi\s+nhánh|giao\s+dịch\s+viên|"
    r"\bbase\s+salary\b|\brole-specific\s+(?:pay|income)\b",
    re.I,
)

_VN_NOTE_TOPIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("bond_maturity", re.compile(r"trái\s+phiếu(?:\s+đáo\s+hạn|\s+doanh\s+nghiệp)?|bond\s+maturit", re.I)),
    ("related_party", re.compile(r"bên\s+liên\s+quan|giao\s+dịch\s+với\s+các\s+bên\s+liên\s+quan|related[- ]part", re.I)),
    ("project_inventory", re.compile(r"hàng\s+tồn\s+kho\s+theo\s+dự\s+án|chi\s+phí\s+sản\s+xuất\s+kinh\s+doanh\s+dở\s+dang|project\s+inventor", re.I)),
    ("auditor_opinion", re.compile(r"ý\s+kiến\s+(?:của\s+)?kiểm\s+toán|vấn\s+đề\s+cần\s+nhấn\s+mạnh|ngoại\s+trừ|auditor.?s?\s+opinion", re.I)),
    ("accounting_regime_change", re.compile(r"(?:thông\s+tư|circular)\s+(?:99|43)\b|\btt(?:99|43)\b|chuyển\s+đổi\s+chế\s+độ\s+kế\s+toán", re.I)),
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
    # Attribution to shareholders of the parent is a consolidated income statement line.
    attribution = _PARENT_PROFIT.search(question)
    folded = strip_vietnamese_diacritics(_PARENT_PROFIT.sub(" ", question)).casefold()
    if re.search(r"cong\s+ty\s+me|bao\s+cao\s+rieng|bctc\s+rieng|\brieng\s+le\b|\bseparate\b|\bstandalone\b|\bparent\b", folded):
        return "parent"
    if attribution or re.search(r"hop\s+nhat|toan\s+tap\s+doan|\bconsolidated\b|\bgroup\b", folded):
        return "consolidated"
    return None


def _extract_vn_requested_period(question: str) -> str | None:
    comparative = re.search(r"\b(?:cột|column)\s+(?:so sánh\s+|comparative\s+)?(?:năm\s+|FY\s*)?(20\d{2})\b", question, re.I)
    if comparative:
        return f"FY{comparative.group(1)}"
    m_d = re.search(r"(?:ngày|tại\s+ngày|đến\s+ngày)?\s*(30|31)\s*/\s*(0?6|0?9|12)\s*/\s*(20\d{2})", question, re.I)
    if m_d:
        mo, yr = int(m_d.group(2)), m_d.group(3)
        if mo == 6:
            return f"H1 FY{yr}"
        if mo == 9:
            return f"9M FY{yr}"
        return f"FY{yr}"
    m_9m = re.search(r"(?:lũy\s+kế\s+|luy\s+ke\s+)?(?:9\s*tháng|9\s*thang|\b9T\b|\b9M\b)\s*(?:đầu\s+năm\s+|dau\s+nam\s+|năm\s+|nam\s+|FY\s*|/)?\s*((?:19|20)\d{2})", question, re.I)
    if m_9m:
        return f"9M FY{m_9m.group(1)}"
    m_q = re.search(
        r"(?:quý|quy|Q)\s*(IV|III|II|I|[1-4])\s*(?:năm|nam|FY|/|\.)?\s*((?:19|20)\d{2})",
        question,
        re.I,
    )
    if m_q:
        roman_map = {"I": "1", "II": "2", "III": "3", "IV": "4"}
        q_tok = roman_map.get(m_q.group(1).upper(), m_q.group(1))
        return f"Q{q_tok} FY{m_q.group(2)}"
    m_h1 = re.search(r"(?:lũy\s+kế\s+|luy\s+ke\s+)?(?:6\s*tháng|6\s*thang|bán\s+niên|ban\s+nien|\bH1\b|\b6M\b|\b6T\b)\s*(?:đầu\s+năm\s+|dau\s+nam\s+|năm\s+|nam\s+|FY\s*|/)?\s*((?:19|20)\d{2})", question, re.I)
    if m_h1:
        return f"6M FY{m_h1.group(1)}"
    reversed_quarter = re.search(r"\bFY\s*((?:19|20)\d{2})\s*(?:quý|quy|Q)\s*([1-4])\b", question, re.I)
    if reversed_quarter:
        return f"Q{reversed_quarter[2]} FY{reversed_quarter[1]}"
    m_fy = re.search(r"(?:năm\s+tài\s+chính|năm|nam|FY|cuối\s+năm)\s*((?:19|20)\d{2})", question, re.I)
    if m_fy:
        return f"FY{m_fy.group(1)}"
    m_y = re.search(r"\b(20\d{2})\b", question)
    if m_y:
        return f"FY{m_y.group(1)}"
    return None


def _period_matches_request(fact_period: str, fact_period_end: str, requested_periods: set[str]) -> bool:
    if fact_period in requested_periods:
        return True
    fp_up = (fact_period or "").strip().upper()
    # Strict separation between standalone quarters (Q1/Q2/Q3/Q4) and cumulative YTD (6M/9M/FY)
    if re.fullmatch(r"Q[1-4]\s+FY20\d{2}", fp_up):
        return fp_up in {p.strip().upper() for p in requested_periods}
    if re.fullmatch(r"9M\s+FY20\d{2}", fp_up):
        return fp_up in {p.strip().upper() for p in requested_periods}
    if re.fullmatch(r"6M\s+FY20\d{2}", fp_up):
        yr = fp_up[-4:]
        return bool({p.strip().upper() for p in requested_periods} & {f"6M FY{yr}", f"H1 FY{yr}"})
    # Balance sheets at YYYY-06-30 (labeled H1 FYxxxx) satisfy H1, 6M, Q2 queries; YYYY-12-31 satisfies FY
    if fact_period_end and len(fact_period_end) >= 7:
        yr = fact_period_end[:4]
        mo = fact_period_end[5:7]
        if mo == "06":
            aliases = {f"H1 FY{yr}", f"6M FY{yr}", f"Q2 FY{yr}", f"{yr}-06-30"}
            if requested_periods & aliases:
                return True
        if mo == "12" and fp_up.startswith("FY"):
            aliases = {f"FY{yr}", f"{yr}-12-31"}
            if requested_periods & aliases:
                return True
    return False


def _normalize_date_token(tok: str) -> str | None:
    m1 = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(20\d{2})", tok.strip())
    if m1:
        d, mo, y = int(m1.group(1)), int(m1.group(2)), int(m1.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    m2 = re.fullmatch(r"(20\d{2})-(\d{2})-(\d{2})", tok.strip())
    if m2:
        return tok.strip()
    return None


def _extract_two_comparison_cutoffs(question: str) -> tuple[str, str] | None:
    """Extract two dd/mm/yyyy or yyyy-mm-dd cutoff dates from a version-comparison question."""
    low = strip_vietnamese_diacritics(question).casefold()
    if not any(k in low for k in ("so sanh", "chenh lech", "khac biet", "thay doi", "compare", "diff", "phien ban")):
        return None
    dt_pat = r"(\d{1,2}/\d{1,2}/20\d{2}|20\d{2}-\d{2}-\d{2})"
    m_pair = re.search(
        rf"(?:giữa|giua|mốc|moc|từ|tu|between)[^0-9]{{0,24}}{dt_pat}[^0-9]{{1,30}}(?:và|va|với|voi|đến|den|and|vs\.?)[^0-9]{{0,24}}{dt_pat}",
        question,
        re.I,
    )
    if m_pair:
        d1 = _normalize_date_token(m_pair.group(1))
        d2 = _normalize_date_token(m_pair.group(2))
        if d1 and d2 and d1 != d2:
            return (d1, d2) if d1 < d2 else (d2, d1)
    dates: list[str] = []
    for m in re.finditer(dt_pat, question):
        norm = _normalize_date_token(m.group(1))
        if norm and norm not in dates:
            dates.append(norm)
    if len(dates) >= 2:
        # Use the last two dates so a leading balance-sheet date (e.g. "tại 30/06/2024") is never treated as a cutoff
        pair = sorted(dates[-2:])
        return pair[0], pair[1]
    return None


_VN_METRIC_LEAD_LABELS: dict[str, tuple[str, str]] = {
    "revenue": ("Doanh thu thuần", "Net revenue"),
    "gross_profit": ("Lợi nhuận gộp", "Gross profit"),
    "operating_profit": ("Lợi nhuận thuần từ hoạt động kinh doanh", "Operating profit"),
    "pretax_income": ("Tổng lợi nhuận trước thuế", "Profit before tax"),
    "net_income": ("Lợi nhuận sau thuế", "Net profit"),
    "net_income_parent": ("Lợi nhuận sau thuế của cổ đông công ty mẹ", "Net profit attributable to parent"),
    "total_assets": ("Tổng tài sản", "Total assets"),
    "total_liabilities": ("Tổng nợ phải trả", "Total liabilities"),
    "total_equity": ("Vốn chủ sở hữu", "Total equity"),
    "operating_income": ("Lợi nhuận thuần từ hoạt động kinh doanh", "Operating income"),
    "equity": ("Vốn chủ sở hữu", "Total equity"),
    "cash_and_equivalents": ("Tiền và tương đương tiền", "Cash and cash equivalents"),
    "net_interest_income": ("Thu nhập lãi thuần", "Net interest income"),
    "operating_cash_flow": ("Lưu chuyển tiền thuần từ hoạt động kinh doanh", "Operating cash flow"),
    "customer_loans": ("Cho vay khách hàng", "Customer loans"),
    "customer_deposits": ("Tiền gửi của khách hàng", "Customer deposits"),
    "margin_loans": ("Các khoản cho vay", "Margin loans"),
}


def _is_garbled_ocr_label(label: str) -> bool:
    """Detect OCR-garbled or stray-sentence-break Vietnamese row labels (e.g. 'C. N PHI TR', 'N PHI TR C.')."""
    s = " ".join((label or "").split()).strip()
    if not s:
        return True
    # Stray section-prefix period like "C. N PHI TR" or "N PHI TR C." breaks lead sentence structure
    if re.search(r"[.!?](?:\s|$)", s):
        return True
    # Multiple short all-caps tokens lacking vowels (OCR dropped Vietnamese diacritic vowels like Ợ/Ả/ẢI)
    tokens = re.findall(r"[A-Za-zÀ-ỹ]+", s)
    if len(tokens) >= 2:
        vowels = set("aeiouyAEIOUYăâêôơưĂÂÊÔƠƯáàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ")
        vowelless_caps = sum(1 for t in tokens if t.isupper() and not any(ch in vowels for ch in t))
        if vowelless_caps >= 2:
            return True
    return False


def _clean_vn_lead_metric_label(row_label: str | None, metric_id: str, out_lang: str) -> str:
    """Return a clean, sentence-safe display metric label for the headline answer without altering raw source spans."""
    raw = " ".join((row_label or "").split()).strip()
    canonical_pair = _VN_METRIC_LEAD_LABELS.get(metric_id)
    canonical = (canonical_pair[0] if out_lang == "vi" else canonical_pair[1]) if canonical_pair else ""
    if not raw or _is_garbled_ocr_label(raw) or (canonical and (out_lang == "en" or "=" in raw)):
        if canonical:
            return canonical
        cleaned = re.sub(r"[.!?]+", "", raw).strip()
        return cleaned or metric_id
    return raw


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
        top50_catalog_path: Path = DEFAULT_VN_TOP50_CATALOG_PATH,
        auto_fetch_top50: bool = False,
        auto_fetch_hose: bool = False,
        hose_client: HoseLiveClient | None = None,
        ocr_engine: Any | None = None,
        enable_pdf_extraction: bool = True,
        intent_fallback_llm: Any | None = None,
        narrative_embedder: Any | None = None,
        use_narrative_reranker: bool = False,
        companion_manifest_path: Path | None = DEFAULT_COMPANION_MANIFEST,
    ) -> None:
        self.cache = cache if cache is not None else VnPilotCache(root=root, manifest_path=manifest_path)
        self.top50_catalog_path = Path(top50_catalog_path)
        self.auto_fetch_top50 = auto_fetch_top50
        self.auto_fetch_hose = auto_fetch_hose
        self.hose_client = hose_client if hose_client is not None else HoseLiveClient(cache_root=self.cache.root)
        self.ocr_engine = ocr_engine
        self.enable_pdf_extraction = enable_pdf_extraction
        self.intent_fallback_llm = intent_fallback_llm
        self.narrative_embedder = narrative_embedder
        self.use_narrative_reranker = use_narrative_reranker
        self._companion_disclosures = load_companion_disclosures(companion_manifest_path)
        self._facts: list[NormalizedFact] = []
        self._notes: list[dict[str, Any]] = []
        self._custom_issuers: dict[str, dict[str, Any]] = {}
        self._export_source_id: str | None = None
        self._extracted_cache: dict[tuple[str, str], tuple[list[NormalizedFact], list[dict[str, Any]]]] = {}
        self._note_tables_cache: dict[str, list[Any]] = {}

    def find_companion_disclosures(
        self, *, ticker: str, market: str, fiscal_period: str, scope: str, knowledge_as_of: str | None,
    ) -> list[dict[str, Any]]:
        cutoff = date.fromisoformat(knowledge_as_of) if knowledge_as_of else None
        matches = [
            doc for doc in self._companion_disclosures.values()
            if (doc.ticker, doc.market, doc.period, doc.scope) == (ticker, market, fiscal_period, scope)
            and (cutoff is None or doc.published <= cutoff)
        ]
        matches.sort(key=lambda doc: (doc.published, doc.source_id), reverse=True)
        return [doc.as_candidate(self.cache.root) for doc in matches]

    def companion_pdf(self, source_id: str) -> tuple[Path, str] | None:
        doc = self._companion_disclosures.get(source_id)
        return (doc.local_path(self.cache.root), doc.sha256) if doc is not None else None

    def list_hose_filings(
        self,
        ticker: str,
        *,
        allow_network: bool = True,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        """List official quarterly & annual HOSE financial statement PDFs for a ticker."""
        entries = self.hose_client.list_financial_filings(
            ticker,
            allow_network=allow_network,
            force_refresh=force_refresh,
        )
        cached_sids = {v.source_id: self.cache.cached_pdf_path(v) is not None for v in self.cache.versions}
        out: list[dict[str, Any]] = []
        for e in entries:
            d = e.to_dict()
            d["cached_locally"] = bool(cached_sids.get(e.source_id, False))
            d["local_pdf_url"] = f"/api/vn/pdf/{e.source_id}.pdf" if d["cached_locally"] else None
            out.append(d)
        return out

    def fetch_hose_source(
        self, source_id: str, *, fiscal_year: int | None = None,
    ) -> tuple[VnDisclosureEvent, VnDocumentVersion, Path]:
        """Resolve the exact live listing selected in the workspace, including scope and assurance."""
        ticker = source_id.partition("_")[0]
        for entry in self.hose_client.list_financial_filings(ticker):
            if entry.source_id == source_id and entry.ticker == ticker:
                if fiscal_year is not None and fiscal_year != entry.fiscal_year:
                    raise ValueError("Fiscal year does not match the selected filing.")
                return self.hose_client.ensure_filing_cached(self.cache, entry)
        raise KeyError("The selected HOSE filing is no longer listed.")

    def fetch_hose_filing(
        self,
        ticker: str,
        *,
        requested_period: str | None = None,
        requested_scope: str | None = None,
        cutoff_iso: str | None = None,
    ) -> tuple[VnDisclosureEvent, VnDocumentVersion, Path]:
        """Discover and atomically cache one official HOSE quarterly or annual PDF on demand."""
        entry = self.hose_client.find_best_filing(
            ticker,
            requested_period=requested_period,
            requested_scope=requested_scope,
            cutoff_iso=cutoff_iso,
            allow_network=True,
        )
        if entry is None:
            raise KeyError(
                f"No official HOSE filing found for '{ticker}' (period={requested_period}, scope={requested_scope}, cutoff={cutoff_iso})."
            )
        return self.hose_client.ensure_filing_cached(self.cache, entry)

    def list_top50_catalog(self) -> list[dict[str, Any]]:
        """Return Top-50 Vietnam companies + official HOSE filings with local cache flags."""
        cached_sids = {
            v.source_id: self.cache.cached_pdf_path(v) is not None
            for v in self.cache.versions
        }
        items: list[dict[str, Any]] = []
        for co in load_vn_top50_catalog(self.top50_catalog_path):
            d = co.to_dict()
            for f in d["filings"]:
                sid = f["source_id"]
                f["cached_locally"] = bool(cached_sids.get(sid, False))
                f["local_pdf_url"] = f"/api/vn/pdf/{sid}.pdf" if f["cached_locally"] else None
            items.append(d)
        return items

    def fetch_top50_filing(
        self,
        ticker_or_source_id: str,
        *,
        fiscal_year: int | None = None,
        cutoff_iso: str | None = None,
        session: Any | None = None,
        timeout: float = 60.0,
    ) -> tuple[VnDisclosureEvent, VnDocumentVersion, Path]:
        """Download and verify one official Top-50 HOSE PDF on-demand into atomic SHA-256 cache."""
        entry = find_top50_filing_by_source_id(ticker_or_source_id, catalog_path=self.top50_catalog_path)
        if entry is None:
            resolved = self.resolve_issuer(ticker_or_source_id)
            entry = find_top50_filing(
                resolved.ticker,
                fiscal_year=fiscal_year,
                cutoff_iso=cutoff_iso,
                catalog_path=self.top50_catalog_path,
            )
        if entry is None:
            raise KeyError(f"No Top-50 official HOSE filing found for '{ticker_or_source_id}' (year={fiscal_year}).")
        return ensure_top50_filing_cached(self.cache, entry, timeout=timeout, session=session)

    def _maybe_auto_fetch_top50(
        self,
        *,
        issuer_ticker: str,
        requested_period: str | None,
        cutoff_iso: str,
        selected_source_id: str | None = None,
    ) -> VnDocumentVersion | None:
        """Lazily fetch one official Top-50 HOSE PDF when `auto_fetch_top50=True` and not cached yet."""
        if not self.auto_fetch_top50:
            return None
        if selected_source_id:
            existing = self.cache.get_version_by_source_id(selected_source_id) or self.cache.get_version(selected_source_id)
            if existing is not None and self.cache.cached_pdf_path(existing) is not None:
                return existing
            entry = find_top50_filing_by_source_id(selected_source_id, catalog_path=self.top50_catalog_path)
            if entry is not None:
                _, ver, _ = ensure_top50_filing_cached(self.cache, entry)
                return ver
            return None

        req_fy: int | None = None
        if requested_period:
            rp_up = requested_period.strip().upper()
            if rp_up.startswith(("Q", "6M", "9M", "H1")):
                # Top-50 catalog only holds annual audited PDFs; let HoseLiveClient handle quarters/H1!
                return None
            m_yr = re.search(r"(20\d{2})", rp_up)
            if m_yr:
                req_fy = int(m_yr.group(1))

        # Check if we already have a cached PDF for this ticker matching requested year & cutoff
        for ver in self.cache.versions:
            if ver.issuer != issuer_ticker:
                continue
            if self.cache.cached_pdf_path(ver) is None:
                continue
            ev = self.cache.get_event(ver.event_id)
            if ev is None or (ev.source_type == "user_upload" and not ev.published_on_vn):
                continue
            if ev.published_on_vn and ev.published_on_vn > cutoff_iso:
                continue
            if reporting_scope_key(ev.scope) != "consolidated":
                continue
            if req_fy is None or (ev.period_end == f"{req_fy}-12-31" and "q4" not in ev.document_kind.lower()):
                return ver

        entry = find_top50_filing(
            issuer_ticker,
            fiscal_year=req_fy,
            cutoff_iso=cutoff_iso,
            catalog_path=self.top50_catalog_path,
        )
        if entry is None:
            return None
        try:
            _, ver, _ = ensure_top50_filing_cached(self.cache, entry)
            return ver
        except Exception:
            return None

    def _maybe_auto_fetch_hose(
        self,
        *,
        issuer_ticker: str,
        requested_period: str | None,
        requested_scope: str | None,
        cutoff_iso: str,
    ) -> VnDocumentVersion | None:
        """Lazily fetch ONE official HOSE quarterly or annual PDF on-demand when `auto_fetch_hose=True`."""
        if not self.auto_fetch_hose or not issuer_ticker:
            return None

        target_scope = requested_scope or "consolidated"
        comparative = []
        # Check if we already have a cached PDF matching requested period + scope + cutoff
        for ver in self.cache.versions:
            if ver.issuer != issuer_ticker:
                continue
            if self.cache.cached_pdf_path(ver) is None:
                continue
            ev = self.cache.get_event(ver.event_id)
            if ev is None or (ev.source_type == "user_upload" and not ev.published_on_vn):
                continue
            if ev.published_on_vn and ev.published_on_vn > cutoff_iso:
                continue
            if reporting_scope_key(ev.scope) != target_scope:
                continue
            if requested_period is None:
                return ver
            rp_up = requested_period.strip().upper()
            ev_end = ev.period_end or ""
            if rp_up.startswith("FY") and ev_end == f"{rp_up[-4:]}-12-31" and "q4" not in ev.document_kind.lower():
                return ver
            if rp_up.startswith("Q1") and ev_end == f"{rp_up[-4:]}-03-31":
                return ver
            if rp_up.startswith(("Q2", "6M", "H1")) and ev_end == f"{rp_up[-4:]}-06-30":
                return ver
            if rp_up.startswith(("Q3", "9M")) and ev_end == f"{rp_up[-4:]}-09-30":
                return ver
            if rp_up.startswith("Q4") and ev_end == f"{rp_up[-4:]}-12-31" and "q4" in ev.document_kind.lower():
                return ver
            if ev_end[:4] >= rp_up[-4:]:
                comparative.append(ver)

        # Check comparative columns only after looking for an exact document.
        for ver in comparative:
            cached_facts, _ = self._ensure_extracted_facts_for_version(ver)
            if any(_period_matches_request(f.fiscal_period, f.period_end or "", {requested_period}) for f in cached_facts):
                return ver

        try:
            entry = self.hose_client.find_best_filing(
                issuer_ticker,
                requested_period=requested_period,
                requested_scope=requested_scope if requested_scope else target_scope,
                cutoff_iso=cutoff_iso,
                allow_network=True,
            )
            if entry is None:
                return None
            _, ver, _ = self.hose_client.ensure_filing_cached(self.cache, entry)
            return ver
        except Exception:
            return None

    def _get_ocr_engine(self) -> Any | None:
        if self.ocr_engine is not None:
            return self.ocr_engine
        try:
            from src.ingestion.vn_ocr_paddle import PaddleVnOcrEngine

            eng = PaddleVnOcrEngine(models_root=self.cache.models_dir, cpu_threads=1)
            eng.verified_models()
            self.ocr_engine = eng
            return eng
        except Exception:
            return None

    def _ensure_extracted_facts_for_version(
        self,
        ver: VnDocumentVersion,
        *, require_attribution: bool = False,
    ) -> tuple[list[NormalizedFact], list[dict[str, Any]]]:
        """Extract & verify cells from a real cached PDF version, returning `(verified_facts, abstained_cells)`."""
        if not self.enable_pdf_extraction:
            return [], []
        pdf_path = self.cache.cached_pdf_path(ver)
        if pdf_path is None or not pdf_path.is_file():
            return [], []

        mem_key = (ver.version_id, ver.content_sha256)
        # A separate indexing worker can replace a failed extraction without
        # changing the PDF hash. Re-read the shared cache on PostgreSQL requests.
        if not require_attribution and self.cache.extraction_reader is None and mem_key in self._extracted_cache:
            return self._extracted_cache[mem_key]

        from src.ingestion.vn_table_extractor import extract_and_verify_pdf_tables

        ev = self.cache.get_event(ver.event_id)
        doc = extract_and_verify_pdf_tables(
            pdf_path,
            cache=self.cache,
            ocr_engine=self._get_ocr_engine(),
            require_attribution=require_attribution,
            content_sha256=ver.content_sha256,
            official_scope=reporting_scope_key(ev.scope) if ev else None,
        )
        issuer = self.resolve_issuer(ver.issuer)
        filing_date = (ev.published_on_vn if ev else None) or ""
        form_type = ev.document_kind if ev else "financial_statements"
        rev_kind = "RESTATED" if ver.previous_version_id else "ORIGINAL"

        verified_facts: list[NormalizedFact] = []
        abstained_cells: list[dict[str, Any]] = []
        for rec in doc.cells:
            metric_id = _VAS_CELL_TO_METRIC.get((rec.statement_kind, rec.line_code or ""))
            if metric_id is None:
                continue
            if rec.verification_status != "VERIFIED" or rec.decimal_value is None:
                abstained_cells.append(
                    {
                        "metric_id": metric_id,
                        "reporting_scope": rec.scope,
                        "line_code": rec.line_code,
                        "page_1based": rec.page_1based,
                        "bbox": list(rec.bbox) if rec.bbox is not None else None,
                        "checks": list(rec.checks),
                        "raw_text": rec.raw_text,
                        "period_end": rec.period_end,
                        "period_label": rec.period_label,
                    }
                )
                continue
            val = Decimal(rec.decimal_value)
            # Normalize B02 deductions (02) and COGS (11) to canonical positive magnitude across
            # both KPMG/PwC (positive) and EY (parenthesized negative) layouts so shared Chat & Excel
            # formulas `(revenue - cost_of_revenue) / revenue` are always exact while `loc.cell_text`
            # preserves the verbatim printed string from the PDF.
            if metric_id in {"cost_of_revenue", "revenue_deductions", "operating_expenses_bank", "interest_expense", "selling_expenses"}:
                val = abs(val)
            unit_mult = int(Decimal(rec.unit_multiplier))
            loc = SourceLocator(
                locator_type="pdf_table_cell",
                filing_id=ver.version_id,
                official_url=f"{ver.pdf_url}#page={rec.page_1based}" if ver.pdf_url else None,
                content_sha256=f"sha256:{rec.content_sha256}",
                section=f"{rec.statement_kind} ({rec.scope})",
                page=rec.page_1based,
                page_index0=rec.page_index0,
                page_width=rec.page_width,
                page_height=rec.page_height,
                rotation=rec.rotation,
                bbox=rec.bbox,
                table_row=rec.table_row,
                table_column=rec.table_col,
                row_label=rec.row_label,
                column_header=rec.column_header,
                cell_text=rec.raw_text,
                quoted_span=(("" if rec.statement_kind == "B05" else f"Mã số {rec.line_code} — ")
                             + f"{rec.row_label} ({rec.column_header or rec.period_end}): {rec.raw_text} {rec.unit_label}"),
                concept_id=f"VAS:{rec.statement_kind}:{rec.line_code}",
                binding_method=rec.extraction_method,
                extraction_method=rec.extraction_method,
            )
            fact_period_end = rec.period_end or (ev.period_end if ev else "")
            if rec.period_kind == "annual" and len(fact_period_end) >= 4 and fact_period_end[:4].isdigit():
                fact_period_start: str | None = f"{fact_period_end[:4]}-01-01"
            elif rec.statement_kind == "B05" and rec.period_kind == "instant":
                fact_period_start = None
            elif ev and ev.period_start and fact_period_end == ev.period_end:
                fact_period_start = ev.period_start
            else:
                fact_period_start = None
            verified_facts.append(
                NormalizedFact(
                    fact_id=rec.record_id,
                    issuer_id=issuer.issuer_id,
                    filing_id=ver.version_id,
                    market=self.market,
                    provider=self.provider_id,
                    metric_id=metric_id,
                    fiscal_period=rec.period_label,
                    period_start=fact_period_start,
                    period_end=fact_period_end,
                    reporting_scope=rec.scope,
                    accounting_basis=ver.accounting_regime,
                    value=val,
                    currency="VND",
                    scale=unit_mult,
                    filing_date=filing_date,
                    form_type=form_type,
                    revision_kind=rev_kind,
                    original_filing_id=ver.previous_version_id,
                    locator=loc,
                )
            )
        self._extracted_cache[mem_key] = (verified_facts, abstained_cells)
        return verified_facts, abstained_cells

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
        merged = build_top50_issuer_directory(self.top50_catalog_path)
        for tk, info in VN_ISSUER_DIRECTORY.items():
            if tk in merged:
                # Preserve Top-50 metadata while honoring explicit pilot aliases/names
                merged[tk] = {
                    **merged[tk],
                    **info,
                    "aliases": tuple(dict.fromkeys((*info.get("aliases", ()), *merged[tk].get("aliases", ())))),
                }
            else:
                merged[tk] = dict(info)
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
        raw_q = question or ""
        folded = strip_vietnamese_diacritics(raw_q).casefold()
        found_with_pos: list[tuple[int, int, NormalizedIssuer]] = []
        seen: set[str] = set()
        # The composer can supply a ticker prefix or an explicit pair of
        # peers. Preserve the city/currency guards for HCM and VND in prose.
        explicit: dict[str, int] = {}
        prefix = re.match(r"\s*([a-z]{3})(?:\s+fy\d{4})?\s*:", folded)
        if prefix:
            explicit[prefix[1]] = prefix.start(1)
        pair = re.search(r"\bso sanh\b.*?\bgiua\s+([a-z]{3})\s+va\s+([a-z]{3})\b", folded)
        if pair:
            explicit.update({pair[i]: pair.start(i) for i in (1, 2)})
        for dict_idx, (ticker, info) in enumerate(self._all_issuers().items()):
            tk_low = ticker.casefold()
            match_pos: int | None = None
            if tk_low in explicit:
                match_pos = explicit[tk_low]
            elif ticker == "VND":
                # Guard against Vietnamese Dong currency mentions ("triệu VND", "tỷ VND", "(VND)")
                m = re.search(r"\bvndirect\b|chung\s+khoan\s+vnd\b|ctck\s+vnd\b|(?:ma|co\s+phieu)\s+vnd\b", folded)
                if m:
                    match_pos = m.start()
            elif ticker == "HCM":
                # Guard against city mentions ("TP. HCM", "TP HCM", "tại HCM") while matching company/ticker references
                issuer_context = re.search(
                    r"\bhsc\b|chung\s+khoan\s+(?:tp\.?\s*)?hcm\b|(?:ma|co\s+phieu|cua)\s+hcm\b"
                    r"|\bhcm(?:['’]s\b|\s+(?:nam|quy|fy20|report\w*|disclos\w*))"
                    r"|\b(?:issuer|ticker|at|of)\s+hcm\b", folded)
                city_context = re.search(r"(?:tp\.?|thanh\s+pho|tai|o|city of)\s+hcm\b|\bhcm\s+city\b", folded)
                if issuer_context and not city_context:
                    match_pos = issuer_context.start()
            elif ticker in {"BID", "GAS", "POW", "REE"}:
                # Avoid English common words ("bid", "gas", "pow") unless explicit uppercase ticker or company alias
                m = re.search(r"(?<!\w)" + re.escape(ticker) + r"(?!\w)", raw_q)
                if m:
                    match_pos = m.start()
                else:
                    for alias in info.get("aliases") or ():
                        if alias != tk_low and len(alias) >= 3:
                            ma = re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", folded)
                            if ma and (match_pos is None or ma.start() < match_pos):
                                match_pos = ma.start()
            else:
                m = re.search(r"(?<!\w)" + re.escape(tk_low) + r"(?!\w)", folded)
                if m:
                    match_pos = m.start()
                for alias in info.get("aliases") or ():
                    if len(alias) >= 3:
                        ma = re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", folded)
                        if ma and (match_pos is None or ma.start() < match_pos):
                            match_pos = ma.start()
            if match_pos is not None and ticker not in seen:
                seen.add(ticker)
                found_with_pos.append((match_pos, dict_idx, self.resolve_issuer(ticker)))
        found_with_pos.sort(key=lambda item: (item[0], item[1]))
        return [item[2] for item in found_with_pos]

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

    def _selected_version(self, source_id: str, cutoff_iso: str) -> VnDocumentVersion | None:
        ver = self.cache.get_version_by_source_id(source_id) or self.cache.get_version(source_id)
        if ver is None:
            return None
        event = self.cache.get_event(ver.event_id)
        if event is None or (event.published_on_vn and event.published_on_vn > cutoff_iso):
            return None
        return ver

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
        selected_source_id: str | None = None,
    ) -> list[NormalizedFact]:
        resolved = self.resolve_issuer(issuer)
        cutoff_iso = _parse_cutoff(knowledge_as_of).isoformat()
        wanted_metrics = set(metrics)
        wanted_periods = set(periods) if periods else None
        active_sid = selected_source_id or self._export_source_id

        candidate_facts: list[NormalizedFact] = []
        needs_table_extraction = not wanted_metrics or bool(wanted_metrics - {"headcount", "avg_monthly_income"})

        extraction_options = {"require_attribution": True} if "net_income_parent" in wanted_metrics else {}
        if active_sid:
            ver = self._selected_version(active_sid, cutoff_iso)
            if ver is None or ver.issuer != resolved.ticker:
                return []
            # Real PDF extracted facts from this exact pinned version (allows user uploads without published_on_vn!)
            pdf_facts, _ = self._ensure_extracted_facts_for_version(ver, **extraction_options) if needs_table_extraction else ([], [])
            seen_keys = {(f.filing_id, f.metric_id, f.fiscal_period, f.period_end) for f in pdf_facts}
            candidate_facts.extend(pdf_facts)
            for f in self._facts:
                if f.filing_id == ver.version_id and (f.filing_id, f.metric_id, f.fiscal_period, f.period_end) not in seen_keys:
                    candidate_facts.append(f)
        else:
            # Lazily extract verified facts from all cached official versions of this issuer known by cutoff
            pdf_facts_all: list[NormalizedFact] = []
            if needs_table_extraction:
                years = [re.search(r"(?:19|20)\d{2}", period) for period in wanted_periods or ()]
                earliest = min(m[0] for m in years if m) if years and all(years) else None
                for ver in self.cache.versions:
                    if ver.issuer != resolved.ticker:
                        continue
                    ev = self.cache.get_event(ver.event_id)
                    if ev is None:
                        continue
                    if ev.source_type == "user_upload" and not ev.published_on_vn:
                        # Unverified uploads without publication dates are only queried when explicitly selected
                        continue
                    if ev.published_on_vn and ev.published_on_vn > cutoff_iso:
                        continue
                    if earliest and ev.period_end and ev.period_end[:4] < earliest:
                        continue
                    if requested_scope and ev.scope != "as_labeled_in_section" and reporting_scope_key(ev.scope) != reporting_scope_key(requested_scope):
                        continue
                    vf, _ = self._ensure_extracted_facts_for_version(ver, **extraction_options)
                    pdf_facts_all.extend(vf)

            seen_pdf_keys = {(f.filing_id, f.metric_id, f.fiscal_period, f.period_end) for f in pdf_facts_all}
            candidate_facts.extend(pdf_facts_all)
            for f in self._facts:
                if f.issuer_id != resolved.issuer_id:
                    continue
                if (f.filing_id, f.metric_id, f.fiscal_period, f.period_end) in seen_pdf_keys:
                    continue
                candidate_facts.append(f)

        # Pass line 440 through exactly the same filters and revision policy as line 270.
        eligible_metrics = set(wanted_metrics)
        if "total_assets" in wanted_metrics:
            eligible_metrics.add("total_liabilities_and_equity")
        eligible: list[NormalizedFact] = []
        for fact in candidate_facts:
            if fact.issuer_id != resolved.issuer_id:
                continue
            if eligible_metrics and fact.metric_id not in eligible_metrics:
                continue
            if wanted_periods is not None and not _period_matches_request(fact.fiscal_period, fact.period_end or "", wanted_periods):
                continue
            if fact.filing_date and fact.filing_date > cutoff_iso:
                continue
            if requested_currency and fact.currency.upper() != requested_currency.upper():
                continue
            if requested_scope and reporting_scope_key(fact.reporting_scope) != reporting_scope_key(requested_scope):
                continue
            eligible.append(fact)

        # Group by (metric_id, fiscal_period, period_end) so Q3 standalone & 9M YTD never collide!
        grouped: dict[tuple[str, str, str], list[NormalizedFact]] = {}
        for f in eligible:
            grouped.setdefault((f.metric_id, f.fiscal_period, f.period_end or ""), []).append(f)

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

        # Prefer a reported 270. Preserve the original 440 locator when using the VAS identity.
        if "total_assets" in wanted_metrics:
            have_assets_periods = {(f.fiscal_period, f.period_end or "") for f in selected if f.metric_id == "total_assets"}
            derived = [
                replace(f, metric_id="total_assets", fact_id=f"{f.fact_id}:vas_440_to_270")
                for f in selected if f.metric_id == "total_liabilities_and_equity"
                and (f.fiscal_period, f.period_end or "") not in have_assets_periods
            ]
            selected = [f for f in selected if f.metric_id in wanted_metrics] + derived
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

        if early_iso >= late_iso:
            raise ValueError("The first cutoff must precede the second cutoff")
        # An empty metric filter asks the provider for all eligible facts, including
        # those extracted lazily from PDFs and never registered in self._facts.
        wanted = list(metrics or ())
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
        for mid in wanted or sorted(early_facts.keys() & late_facts.keys()):
            f_early = early_facts.get(mid)
            f_late = late_facts.get(mid)
            if f_early is None or f_late is None:
                continue
            if not compatible_period_operands(f_early, f_late):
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
        pinned_ver: VnDocumentVersion | None,
        requested_scope: str | None,
        requested_period: str | None,
    ) -> NormalizedFact | None:
        """Read HR fact directly from a real cached Vietnam PDF (e.g. FPT page 123, VCB page 58)."""
        filings = self.list_filings_and_events(issuer.ticker, knowledge_as_of=cutoff)
        query_hint = (
            "nhân sự tập đoàn 31/12 tổng số cán bộ"
            if metric_id == "headcount"
            else "thu nhập bình quân triệu đồng tháng"
        )
        for f in filings:
            if pinned_ver and f.filing_id != pinned_ver.version_id:
                continue
            if not f.report_date or (requested_period and requested_period != f"FY{f.report_date[:4]}"):
                continue
            ver = self.cache.get_version(f.filing_id)
            if ver is None:
                continue
            pdf_path = self.cache.cached_pdf_path(ver)
            if pdf_path is None:
                continue
            ev = self.cache.get_event(ver.event_id)
            if ev is None or (not pinned_ver and not ev.published_on_vn):
                continue
            if requested_scope and reporting_scope_key(ev.scope) != reporting_scope_key(requested_scope):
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
                scope = ev.scope
                fp = f"FY{f.report_date[:4]}"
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

    def _eligible_cached_versions(
        self,
        issuer: NormalizedIssuer,
        *,
        cutoff_iso: str,
        pinned_ver: VnDocumentVersion | None = None,
        requested_scope: str | None = None,
    ) -> list[VnDocumentVersion]:
        out: list[VnDocumentVersion] = []
        for ver in ([pinned_ver] if pinned_ver is not None else self.cache.versions):
            if ver.issuer != issuer.ticker:
                continue
            ev = self.cache.get_event(ver.event_id)
            if ev is None:
                continue
            if not ev.published_on_vn and pinned_ver is None:
                continue
            if ev.published_on_vn and ev.published_on_vn > cutoff_iso:
                continue
            if requested_scope and ev.scope != "as_labeled_in_section" and reporting_scope_key(ev.scope) != requested_scope:
                continue
            if self.cache.cached_pdf_path(ver) is not None:
                out.append(ver)
        out.sort(key=lambda v: ((self.cache.get_event(v.event_id).published_on_vn if self.cache.get_event(v.event_id) else "") or "", v.version_id))
        return out

    def _try_tier2_note_table_lookup(
        self,
        *,
        issuer: NormalizedIssuer,
        question: str,
        cutoff_iso: str,
        pinned_ver: VnDocumentVersion | None,
        out_lang: str,
        started: float,
        requested_scope: str | None = None,
        requested_period: str | None = None,
    ) -> dict[str, Any] | None:
        """Tier-2: query real geometric non-code B09-DN note / segment tables on cached digital PDFs."""
        if not self.enable_pdf_extraction:
            return None
        from src.ingestion.vn_note_table_parser import extract_noncode_note_tables, query_noncode_note_tables

        requested_scope = requested_scope or _extract_vn_requested_scope(question)
        requested_period = requested_period or _extract_vn_requested_period(question)
        versions = self._eligible_cached_versions(
            issuer, cutoff_iso=cutoff_iso, pinned_ver=pinned_ver, requested_scope=requested_scope,
        )
        for ver in reversed(versions):
            pdf_path = self.cache.cached_pdf_path(ver)
            if pdf_path is None:
                continue
            cells = self._note_tables_cache.get(ver.content_sha256)
            if cells is None:
                cells = extract_noncode_note_tables(pdf_path, content_sha256=ver.content_sha256)
                self._note_tables_cache[ver.content_sha256] = cells
            eligible = [
                cell for cell in cells
                if (not requested_scope or reporting_scope_key(cell.scope) == requested_scope)
                and (not requested_period or _period_matches_request(
                    cell.period_label, cell.period_end, {requested_period},
                ))
            ]
            hit = query_noncode_note_tables(eligible, question)
            if hit is None:
                continue
            ev = self.cache.get_event(ver.event_id)
            val = Decimal(hit.decimal_value)
            unit_mult = int(Decimal(hit.unit_multiplier))
            disp = _format_vnd_display(val, scale=unit_mult, unit="VND", out_lang=out_lang)
            bbox_q = ",".join(f"{float(v):.2f}" for v in hit.bbox)
            local_pdf_url = f"/api/vn/pdf/{ver.source_id}.pdf#page={hit.page_1based}"
            crop_url = f"/api/vn/crop?source_id={ver.source_id}&page={hit.page_1based}&bbox={bbox_q}"
            src = {
                "id": "vn_src_1",
                "citation": 1,
                "company": issuer.name,
                "ticker": issuer.ticker,
                "issuer_id": issuer.issuer_id,
                "market": self.market,
                "filing_id": ver.version_id,
                "source_id": ver.source_id,
                "form": ev.document_kind if ev else "annual_report",
                "filed": (ev.published_on_vn if ev else None) or "",
                "period": hit.period_label,
                "end": hit.period_end,
                "scope": hit.scope,
                "page": hit.page_1based,
                "page_index0": hit.page_1based - 1,
                "section": hit.table_title,
                "row_label": hit.row_label,
                "column_header": hit.column_header,
                "cell_text": hit.raw_text,
                "quoted_span": f"{hit.row_label} [{hit.column_header}]: {hit.raw_text} {hit.unit_label}",
                "extraction_method": "native_pdf_text",
                "bbox": list(hit.bbox),
                "page_width": hit.page_width,
                "page_height": hit.page_height,
                "url": f"{ver.pdf_url}#page={hit.page_1based}" if ver.pdf_url else None,
                "local_url": local_pdf_url,
                "local_pdf_url": local_pdf_url,
                "crop_image_url": crop_url,
                "content_sha256": f"sha256:{ver.content_sha256}",
            }
            check_note = " (đã đối chiếu tổng ngang = Tổng cộng)" if hit.horizontal_sum_verified else ""
            ans = (
                f"{hit.row_label} — cột **{hit.column_header}** của {issuer.name} ({issuer.ticker}, {hit.period_label}, trang {hit.page_1based}) là **{disp}** [Source 1]{check_note}."
                if out_lang == "vi"
                else f"{hit.row_label} — **{hit.column_header}** of {issuer.name} ({issuer.ticker}, {hit.period_label}, page {hit.page_1based}) is **{disp}** [Source 1]."
            )
            return {
                "status": "VERIFIED",
                "market": self.market,
                "provider": self.provider_id,
                "tier": "tier2_note_table",
                "knowledge_as_of": cutoff_iso,
                "answer": ans,
                "cells": [
                    {
                        "cell_id": f"vn_note_{issuer.ticker}_{hit.page_1based}_{hit.column_header}",
                        "ticker": issuer.ticker,
                        "company": issuer.name,
                        "issuer_id": issuer.issuer_id,
                        "market": self.market,
                        "metric_id": "note_table_cell",
                        "fiscal_period": hit.period_label,
                        "period_end": hit.period_end,
                        "reporting_scope": hit.scope,
                        "value": str(val),
                        "display_value": disp,
                        "value_kind": "amount",
                        "unit": "VND",
                        "currency": "VND",
                        "source_unit_label": hit.unit_label,
                        "scale": unit_mult,
                        "status": "verified",
                        "filing_id": ver.version_id,
                        "checks": list(hit.checks),
                    }
                ],
                "sources": [src],
                "verification": {"disposition": "VERIFIED", "reason_codes": ["vn_tier2_note_table_verified"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }
        return None

    def _try_tier3_fts_narrative_qa(
        self,
        *,
        issuer: NormalizedIssuer,
        question: str,
        cutoff_iso: str,
        pinned_ver: VnDocumentVersion | None,
        out_lang: str,
        started: float,
        requested_scope: str | None = None,
        requested_period: str | None = None,
    ) -> dict[str, Any] | None:
        """Tier-3: Vietnamese SQLite FTS5 + ALCE verbatim citation QA on real cached PDFs."""
        if not self.enable_pdf_extraction:
            return None
        from src.ingestion.vn_narrative_index import (
            get_vn_narrative_index_progress,
            search_and_verify_vn_narrative,
        )
        from src.retrieval.vn_causal_passage import asks_for_cause, find_causal_passage

        requested_scope = requested_scope or _extract_vn_requested_scope(question)
        requested_period = requested_period or _extract_vn_requested_period(question)
        versions = self._eligible_cached_versions(
            issuer, cutoff_iso=cutoff_iso, pinned_ver=pinned_ver, requested_scope=requested_scope,
        )
        incomplete_progress: tuple[VnDocumentVersion, dict[str, Any]] | None = None
        for ver in reversed(versions):
            event = self.cache.get_event(ver.event_id)
            if event is None:
                continue
            year = event.period_end[:4]
            kind = re.search(r"(?:^|_)(q[1-4]|h[12]|9m)(?:_|$)", event.document_kind, re.I)
            period = f"{kind[1].upper()} FY{year}" if kind else (f"FY{year}" if event.period_end.endswith("-12-31") else event.period_end)
            if requested_period and requested_period.replace("6M ", "H1 ") not in {period, event.period_end}:
                continue
            pdf_path = self.cache.cached_pdf_path(ver)
            if pdf_path is None:
                continue
            hits = find_causal_passage(pdf_path, cache=self.cache, content_sha256=ver.content_sha256,
                                       question=question) if asks_for_cause(question) else search_and_verify_vn_narrative(
                pdf_path,
                cache=self.cache,
                content_sha256=ver.content_sha256,
                question=question,
                top_k=2,
                mode="hybrid",
                embedder=self.narrative_embedder,
                use_reranker=self.use_narrative_reranker,
            )
            if requested_scope and event.scope == "as_labeled_in_section":
                from src.runtime.variance_explainer import _is_segment_only_scope
                hits = [h for h in hits if _extract_vn_requested_scope(h.quoted_span) == requested_scope or (
                    requested_scope == "consolidated" and "Tập đoàn" in h.quoted_span
                    and not _is_segment_only_scope(strip_vietnamese_diacritics(h.quoted_span).casefold(), metric_id="revenue")[0])]
            if not hits:
                prog = get_vn_narrative_index_progress(pdf_path, cache=self.cache, content_sha256=ver.content_sha256)
                if prog.get("status") == "in_progress" and prog.get("pending_ocr_pages"):
                    incomplete_progress = (ver, prog)
                continue
            ev = self.cache.get_event(ver.event_id)
            sources = []
            quote_lines = []
            for idx, h in enumerate(hits, 1):
                local_pdf_url = f"/api/vn/pdf/{ver.source_id}.pdf#page={h.page_1based}"
                crop_url = (
                    f"/api/vn/crop?source_id={ver.source_id}&page={h.page_1based}"
                    f"&bbox={h.bbox[0]:.2f},{h.bbox[1]:.2f},{h.bbox[2]:.2f},{h.bbox[3]:.2f}"
                    if h.bbox is not None
                    else None
                )
                src_entry: dict[str, Any] = {
                    "id": f"vn_src_{idx}",
                    "citation": idx,
                    "company": issuer.name,
                    "ticker": issuer.ticker,
                    "issuer_id": issuer.issuer_id,
                    "market": self.market,
                    "filing_id": ver.version_id,
                    "source_id": ver.source_id,
                    "form": ev.document_kind if ev else "annual_report",
                    "filed": (ev.published_on_vn if ev else None) or "",
                    "period": period,
                    "scope": ev.scope if ev else "consolidated",
                    "page": h.page_1based,
                    "page_index0": h.page_1based - 1,
                    "section": "Báo cáo thường niên / Thuyết minh BCTC",
                    "quoted_span": h.quoted_span,
                    "chunk_id": h.chunk_id,
                    "locator_precision": "text_boxes" if h.ocr_bboxes else "page",
                    "retrieval_mode": h.retrieval_mode,
                    "text_source": h.text_source,
                    "rotation": h.rotation,
                    "fts_rank": h.fts_rank,
                    "dense_rank": h.dense_rank,
                    "dense_score": h.dense_score,
                    "rrf_score": h.rrf_score,
                    "reranker_invoked": h.reranker_invoked,
                    "extraction_method": (
                        f"paddle_ocr_{h.retrieval_mode}_alce_verbatim"
                        if h.text_source == "paddle_ocr"
                        else f"{h.retrieval_mode}_alce_verbatim"
                    ),
                    "url": f"{ver.pdf_url}#page={h.page_1based}" if ver.pdf_url else None,
                    "local_url": local_pdf_url,
                    "local_pdf_url": local_pdf_url,
                    "content_sha256": f"sha256:{ver.content_sha256}",
                }
                if h.bbox is not None:
                    src_entry["bbox"] = list(h.bbox)
                    src_entry["ocr_bboxes"] = [list(b) for b in h.ocr_bboxes]
                    src_entry["ocr_box_ids"] = [ocr_box_id(ver.content_sha256, h.page_1based, b) for b in h.ocr_bboxes]
                    src_entry["ocr_confidence"] = h.ocr_confidence
                    src_entry["ocr_model_fingerprint"] = h.ocr_model_fingerprint
                    src_entry["crop_image_url"] = crop_url
                sources.append(src_entry)
                page_label = "Trang" if out_lang == "vi" else "Page"
                quote_lines.append(f"- {page_label} {h.page_1based} [Source {idx}]: “{h.quoted_span}”")
            ans = (
                f"Trích dẫn nguyên văn đã xác minh (ALCE) từ hồ sơ {issuer.name} ({issuer.ticker}):\n" + "\n".join(quote_lines)
                if out_lang == "vi"
                else f"ALCE-verified verbatim disclosure from {issuer.name} ({issuer.ticker}):\n" + "\n".join(quote_lines)
            )
            page_only = any(h.text_source != "native_clean" and not h.ocr_bboxes for h in hits)
            disposition = "PARTIAL" if page_only else "VERIFIED"
            return {
                "status": disposition,
                "market": self.market,
                "provider": self.provider_id,
                "tier": "tier3_fts5_alce_narrative",
                "retrieval_mode": hits[0].retrieval_mode,
                "reranker_invoked": any(h.reranker_invoked for h in hits),
                "knowledge_as_of": cutoff_iso,
                "answer": ans,
                "cells": [],
                "sources": sources,
                "verification": {"disposition": disposition, "reason_codes":
                    ["ocr_page_only"] if page_only else ["vn_tier3_hybrid_alce_verified"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }
        # PR4: If a scanned/garbled PDF still has pending OCR pages, warn transparently instead of claiming absence!
        if incomplete_progress is not None:
            ver, prog = incomplete_progress
            pend_n = len(prog.get("pending_ocr_pages") or [])
            tot_n = int(prog.get("total_pages") or 0)
            q_low = strip_vietnamese_diacritics(question).casefold()
            looks_narrative = any(
                kw in q_low
                for kw in (
                    "thuyet minh", "trai phieu", "kiem toan", "cong bo", "giai thich", "thong tu",
                    "no xau", "ben lien quan", "co tuc", "rui ro", "bond", "audit", "disclosure", "note",
                )
            )
            if looks_narrative:
                msg = (
                    f"Thuyết minh trong hồ sơ scan {ver.source_id} của {issuer.ticker} chưa được đọc OCR đầy đủ "
                    f"(còn {pend_n}/{tot_n} trang đang chờ xử lý), nên chưa thể kết luận thông tin này vắng mặt."
                    if out_lang == "vi"
                    else f"Narrative disclosures in scanned filing {ver.source_id} for {issuer.ticker} are not yet fully OCR-indexed "
                    f"({pend_n}/{tot_n} pages pending), so absence cannot be concluded."
                )
                return {
                    "status": "ABSTAIN",
                    "market": self.market,
                    "provider": self.provider_id,
                    "tier": "tier3_fts5_alce_narrative",
                    "incomplete_narrative_index": True,
                    "pending_ocr_pages_count": pend_n,
                    "total_pages": tot_n,
                    "knowledge_as_of": cutoff_iso,
                    "answer": msg,
                    "cells": [],
                    "sources": [],
                    "verification": {"disposition": "ABSTAIN", "reason_codes": ["vn_narrative_ocr_incomplete"]},
                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                }
        return None

    def _try_peer_comparison(
        self,
        *,
        issuers: list[NormalizedIssuer],
        metric_id: str,
        req_period: str | None,
        req_scope: str | None,
        cutoff_iso: str,
        out_lang: str,
        started: float,
    ) -> dict[str, Any] | None:
        """Compare a verified metric across 2+ Vietnam issuers using shared CalcNode arithmetic."""
        if not 2 <= len(issuers) <= 4:
            return None
        per_issuer: list[tuple[NormalizedIssuer, dict[str, Any], list[int]]] = []
        all_sources: list[dict[str, Any]] = []
        all_cells: list[dict[str, Any]] = []
        for iss in issuers[:4]:
            scope_phrase = {"consolidated": "hợp nhất", "parent": "công ty mẹ"}.get(req_scope, "")
            sub = self.answer_question(
                f"{iss.ticker}: {metric_id} {req_period or ''} {scope_phrase}",
                knowledge_as_of=cutoff_iso,
                language=out_lang,
                _allow_llm_nlu=False,
            )
            if sub.get("status") != "VERIFIED" or not sub.get("cells"):
                return None
            cell = sub["cells"][0]
            if cell.get("ticker") != iss.ticker or cell.get("metric_id") != metric_id or not sub.get("sources"):
                return None
            if any(s.get("ticker") != iss.ticker for s in sub["sources"]):
                return None
            if all_cells:
                first = all_cells[0]
                if any(cell.get(field) != first.get(field) for field in ("metric_id", "fiscal_period", "period_end", "unit")):
                    return None
                if reporting_scope_key(cell["reporting_scope"]) != reporting_scope_key(first["reporting_scope"]):
                    return None
            cit_nums: list[int] = []
            for s in sub.get("sources") or []:
                s_copy = dict(s)
                cit_num = len(all_sources) + 1
                s_copy["citation"] = cit_num
                s_copy["id"] = f"vn_src_{cit_num}"
                all_sources.append(s_copy)
                cit_nums.append(cit_num)
            per_issuer.append((iss, sub, cit_nums))
            all_cells.extend(sub["cells"])

        lines = [
            f"- **{iss.name} ({iss.ticker})**: {sub['cells'][0]['display_value']} ({sub['cells'][0]['fiscal_period']})"
            + (" " + " ".join(f"[Source {n}]" for n in cit_nums) if cit_nums else "")
            for iss, sub, cit_nums in per_issuer
        ]
        # Exact Decimal difference between first two issuers
        v0 = Decimal(per_issuer[0][1]["cells"][0]["value"])
        v1 = Decimal(per_issuer[1][1]["cells"][0]["value"])
        u0 = per_issuer[0][1]["cells"][0].get("unit", "VND")
        diff_val = v0 - v1
        if u0 == "ratio":
            pp = (diff_val * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            diff_str = f"{pp:+} điểm phần trăm (pp)" if out_lang == "vi" else f"{pp:+} pp"
        else:
            diff_str = _format_vnd_display(diff_val, scale=int(per_issuer[0][1]["cells"][0].get("scale") or 1), unit=u0, out_lang=out_lang)

        spec = VN_DERIVED_RATIO_SPECS.get(metric_id)
        label = (spec["label_vi" if out_lang == "vi" else "label_en"] if spec
                 else _clean_vn_lead_metric_label(None, metric_id, out_lang))
        ans = (
            f"So sánh chỉ tiêu **{label}** giữa các doanh nghiệp Việt Nam (ngày chốt {cutoff_iso}):\n"
            + "\n".join(lines)
            + f"\n- Chênh lệch ({per_issuer[0][0].ticker} − {per_issuer[1][0].ticker}): **{diff_str}**."
            if out_lang == "vi"
            else f"Peer comparison for **{label}** (as of {cutoff_iso}):\n"
            + "\n".join(lines)
            + f"\n- Spread ({per_issuer[0][0].ticker} - {per_issuer[1][0].ticker}): **{diff_str}**."
        )
        payload = {
            "status": "VERIFIED",
            "market": self.market,
            "provider": self.provider_id,
            "tier": "tier1_peer_compare",
            "knowledge_as_of": cutoff_iso,
            "answer": ans,
            "cells": all_cells,
            "sources": all_sources,
            "verification": {"disposition": "VERIFIED", "reason_codes": ["vn_peer_comparison_verified"]},
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
        payload["chart_spec"] = build_declarative_chart_spec(payload, language=out_lang)
        return payload

    def answer_question(
        self,
        question: str,
        *,
        knowledge_as_of: date | str | None = None,
        language: str = "auto",
        selected_source_id: str | None = None,
        requested_scope: str | None = None,
        _allow_llm_nlu: bool = True,
    ) -> dict[str, Any]:
        """Answer a Vietnamese or English question using scoped Vietnam filing evidence."""
        started = time.perf_counter()
        cutoff = _parse_cutoff(knowledge_as_of)
        cutoff_iso = cutoff.isoformat()
        is_vi = bool(re.search(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", question, re.I))
        out_lang = ("vi" if is_vi else "en") if language == "auto" else language

        if requested_scope not in {None, "parent", "consolidated"}:
            raise ValueError("Invalid reporting basis")
        inferred_scope = _extract_vn_requested_scope(question)
        if requested_scope and inferred_scope and inferred_scope != requested_scope:
            return {
                "status": "ABSTAIN", "market": self.market, "provider": self.provider_id,
                "answer": ("Please clarify the reporting basis." if out_lang == "en"
                           else "Vui lòng xác nhận phạm vi báo cáo."),
                "cells": [], "sources": [],
                "verification": {"disposition": "ABSTAIN", "reason_codes": ["reporting_scope_conflict"]},
            }

        # Cross-scope substitution trap guard (M20): refuse requests asking to substitute standalone/parent/commercial-bank
        # figures or explanations for consolidated-scope metrics (e.g. BID standalone CIR -> consolidated CIR, DGC parent -> consolidated).
        q_low = question.casefold()
        asks_consolidated = bool(re.search(r"\b(?:consolidated|hợp\s+nhất)\b", q_low))
        asks_substitute_standalone = bool(
            re.search(
                r"\b(?:using\s+only|use\s+only|dùng\b.{0,40}\bđể\s+kết\s+luận)\b.{0,80}"
                r"\b(?:standalone|parent[- ]?only|commercial[- ]?bank|công\s+ty\s+mẹ|riêng\s+lẻ)\b"
                r"|\b(?:công\s+ty\s+mẹ|riêng\s+lẻ)\b.{0,80}\b(?:để\s+kết\s+luận|cho\s+chỉ\s+tiêu)\b.{0,60}\bhợp\s+nhất\b",
                q_low,
            )
        )
        if asks_consolidated and asks_substitute_standalone:
            return {
                "status": "ABSTAIN",
                "market": self.market,
                "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso,
                "answer": (
                    "Không thể dùng số liệu hoặc giải trình phạm vi riêng lẻ / công ty mẹ / ngân hàng thương mại để thay thế cho chỉ tiêu hợp nhất."
                    if out_lang == "vi"
                    else "Cannot substitute standalone, parent-only, or commercial-bank figures to explain a consolidated-scope metric."
                ),
                "cells": [],
                "sources": [],
                "verification": {"disposition": "ABSTAIN", "reason_codes": ["scope_substitution_blocked"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        def decline(reason: str, vi: str, en: str) -> dict[str, Any]:
            return {
                "status": "ABSTAIN", "market": self.market, "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso, "cells": [], "sources": [],
                "answer": vi if out_lang == "vi" else en,
                "verification": {"disposition": "ABSTAIN", "reason_codes": [reason]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        if (asks_consolidated or _PARENT_PROFIT.search(question)) and inferred_scope == "parent":
            return decline("reporting_scope_conflict", "Hãy hỏi riêng từng phạm vi báo cáo.",
                           "Please request parent and consolidated statements separately.")

        # Resolve issuer (when selected_source_id is explicitly pinned, ALWAYS bind to that exact PDF!)
        req_scope = requested_scope or inferred_scope
        pinned_ver: VnDocumentVersion | None = None
        if selected_source_id:
            pinned_ver = self.cache.get_version_by_source_id(selected_source_id) or self.cache.get_version(selected_source_id)
            if pinned_ver is None and self.auto_fetch_top50:
                pinned_ver = self._maybe_auto_fetch_top50(
                    issuer_ticker="",
                    requested_period=None,
                    cutoff_iso=cutoff_iso,
                    selected_source_id=selected_source_id,
                )
            if pinned_ver is None:
                return {
                    "status": "ABSTAIN",
                    "market": self.market,
                    "provider": self.provider_id,
                    "knowledge_as_of": cutoff_iso,
                    "answer": (
                        f"Không tìm thấy hồ sơ Việt Nam '{selected_source_id}' trong bộ nhớ cache."
                        if out_lang == "vi"
                        else f"Selected Vietnam source '{selected_source_id}' was not found in cache."
                    ),
                    "cells": [],
                    "sources": [],
                    "verification": {"disposition": "ABSTAIN", "reason_codes": ["vn_selected_source_not_found"]},
                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                }
            mentions = self.extract_issuers_from_question(question)
            event = self.cache.get_event(pinned_ver.event_id)
            reason = None
            if any(i.ticker != pinned_ver.issuer for i in mentions):
                reason = "pinned_issuer_mismatch"
            elif event and event.published_on_vn and event.published_on_vn > cutoff_iso:
                reason = "filing_not_yet_published"
            elif (event and req_scope and reporting_scope_key(event.scope) in {"parent", "consolidated"}
                  and reporting_scope_key(event.scope) != req_scope):
                reason = "pinned_scope_mismatch"
            if reason:
                return {"status": "ABSTAIN", "market": self.market, "provider": self.provider_id,
                        "knowledge_as_of": cutoff_iso, "cells": [], "sources": [], "reason": reason,
                        "answer": ("Hồ sơ đã chọn không khớp doanh nghiệp, phạm vi báo cáo hoặc ngày chốt của câu hỏi."
                                   if out_lang == "vi" else "Check the selected filing’s issuer, reporting scope and publication date."),
                        "verification": {"disposition": "ABSTAIN", "reason_codes": [reason]}}
            issuers = [self.resolve_issuer(pinned_ver.issuer)]
        else:
            issuers = self.extract_issuers_from_question(question)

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
        cmp_cutoffs = _extract_two_comparison_cutoffs(question) if not pinned_ver else None
        period_text = question
        if cmp_cutoffs:
            # A publication date is not a fiscal year. Keep a separate balance-sheet
            # date (e.g. 30/06/2024) when the question also names two cutoffs.
            period_text = re.sub(
                r"\b(?:\d{1,2}/\d{1,2}/20\d{2}|20\d{2}-\d{2}-\d{2})\b",
                lambda m: " " if _normalize_date_token(m[0]) in cmp_cutoffs else m[0], question,
            )
        req_period = _extract_vn_requested_period(period_text)
        from src.runtime.variance_explainer import _extract_ordered_periods
        future = next((p for p in _extract_ordered_periods(period_text) if int(p[-4:]) > cutoff.year), None)
        if future or (req_period and int(req_period[-4:]) > cutoff.year):
            req_period = future or req_period
            return decline("vn_future_period",
                           f"Chưa có số liệu thực tế cho {req_period} tại ngày chốt {cutoff_iso}.",
                           f"Actual results for {req_period} are unavailable as of {cutoff_iso}.")

        # This provider presents domestic statement amounts in VND and has no FX conversion.
        if re.search(r"\b(?:USD|EUR|GBP|JPY|CNY|AUD|CAD|SGD|US dollars?|đô la Mỹ)\b|US\$", question, re.I):
            return {
                "status": "ABSTAIN", "market": self.market, "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso, "cells": [], "sources": [],
                "answer": ("Chưa hỗ trợ quy đổi ngoại tệ. Hãy hỏi số liệu bằng VND." if out_lang == "vi"
                           else "Currency conversion is unavailable. Please request the reported amount in VND."),
                "verification": {"disposition": "ABSTAIN", "reason_codes": ["vn_unsupported_currency"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        # Extraction de-duplicates tickers. A repeated peer must never
        # degrade into a single-company lookup, even when that figure exists.
        if len(issuers) == 1 and re.search(
            rf"\b{re.escape(issuer.ticker)}\s+(?:và|với|and|vs\.?|versus)\s+{re.escape(issuer.ticker)}\b",
            question, re.I,
        ):
            return decline("vn_duplicate_issuer", "Hãy chọn hai doanh nghiệp khác nhau để so sánh.",
                           "Choose two different companies to compare.")
        if len(issuers) > 1 and "revenue" in _requested_metrics(question) and any(
            item.extra.get("sector") == "banking" for item in issuers
        ):
            return decline("vn_bank_revenue_unsupported",
                           "Không thể đối chiếu doanh thu thuần theo mẫu doanh nghiệp cho ngân hàng. "
                           "Hãy thử lợi nhuận trước thuế hoặc tổng tài sản.",
                           "Net revenue is not comparable on this banking statement. Try pre-tax income or total assets.")
        if len(issuers) == 1 and re.search(r"\b(?:vs\.?|versus|so sánh|compare)\b", q_low):
            from src.runtime.live_sec_planner import extract_entity_candidates

            other = [name for name in extract_entity_candidates(question)
                     if name.isupper() and name not in {issuer.ticker, "HOSE", "HNX", "BCTC", "VAS"}]
            if other:
                return decline("unresolved_comparison_issuer", "Hãy chọn các doanh nghiệp cùng nguồn dữ liệu.",
                               "Choose companies covered by the same filing provider.")

        # On-demand official HOSE PDF fetch (single PDF per requested ticker+period) when enabled
        if pinned_ver is None and (self.auto_fetch_top50 or self.auto_fetch_hose):
            for iss in issuers[:4]:
                # The curated annual catalog contains consolidated statements only.
                ver_hit = None if req_scope == "parent" else self._maybe_auto_fetch_top50(
                    issuer_ticker=iss.ticker,
                    requested_period=req_period,
                    cutoff_iso=cutoff_iso,
                )
                if ver_hit is None and self.auto_fetch_hose:
                    self._maybe_auto_fetch_hose(
                        issuer_ticker=iss.ticker,
                        requested_period=req_period,
                        requested_scope=req_scope,
                        cutoff_iso=cutoff_iso,
                    )

        # Guard #0: Investment/stock-buying advice -> UNSUPPORTED + verified decision-support facts!
        if _VN_ADVISORY_RE.search(question):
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
                f"- {f.locator.row_label or f.metric_id} ({f.fiscal_period}): **{_format_vnd_display(f.value, scale=f.scale, unit=f.currency, out_lang=out_lang)}** [Source {i}]"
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

        if len(issuers) > 1 and (matched_note_topic or _VN_SEGMENT_NOTE_CUE_RE.search(question)):
            return decline("vn_ambiguous_requirements", "Hãy tra thuyết minh của từng doanh nghiệp riêng.",
                           "Please ask about disclosures for one company at a time.")
        if matched_note_topic is not None:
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

        from src.retrieval.vn_causal_passage import asks_for_cause
        if asks_for_cause(question) and len(set(re.findall(r"\b(?:FY)?(20\d{2})\b", question, re.I))) <= 1:
            explanation = self._try_tier3_fts_narrative_qa(
                issuer=issuer, question=question, cutoff_iso=cutoff_iso, requested_scope=req_scope,
                requested_period=req_period, pinned_ver=pinned_ver, out_lang=out_lang, started=started,
            )
            return explanation or {"status":"ABSTAIN", "market":self.market, "provider":self.provider_id,
                "knowledge_as_of":cutoff_iso, "cells":[], "sources":[],
                "answer":"Chưa tìm thấy lời giải thích đúng phạm vi." if out_lang=="vi" else "No matching causal disclosure was found.",
                "verification":{"disposition":"ABSTAIN","reason_codes":["no_matching_causal_disclosure"]}}

        # Tier-2 segment / non-code note table check BEFORE generic consolidated revenue when user asks about a specific segment!
        if _VN_SEGMENT_NOTE_CUE_RE.search(question):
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
            # A company-wide total cannot stand in for a missing segment.
            if _requested_metrics(question):
                return decline("vn_segment_unavailable", "Chưa xác minh được số liệu của mảng kinh doanh được hỏi.",
                               "No verified figure was found for the requested business segment.")

        from src.runtime.variance_explainer import parse_two_period_variance_question

        metrics = _requested_metrics(question)
        matched_metric = metrics[0] if metrics else None
        periods = _extract_ordered_periods(question)
        var_intent = parse_two_period_variance_question(question, default_metric=matched_metric)
        if len(metrics) > 1 or len(periods) > 1:
            # Leave supported two-period change questions to the variance engine.
            is_variance = (len(issuers) == 1 and len(metrics) == 1 and len(periods) == 2
                           and var_intent is not None and var_intent.metric_id is not None)
            if not is_variance:
                if (len(issuers) != 1 or not metrics or not periods or cmp_cutoffs or var_intent
                        or (len(metrics) > 1 and len(periods) > 1)
                        or any(m in VN_DERIVED_RATIO_SPECS for m in metrics)
                        or re.search(r"\b(?:column|cột)\b", question, re.I)):
                    return decline("vn_ambiguous_requirements", "Hãy tách câu hỏi theo chỉ tiêu hoặc kỳ báo cáo.",
                                   "Please separate the question by metric or reporting period.")
                return self._answer_fact_list(issuer, metrics, periods, cutoff_iso, req_scope,
                                              selected_source_id, out_lang, started)

        # Multi-issuer peer comparison (e.g. "So sánh lợi nhuận sau thuế của FPT và VCB năm 2024")
        if matched_metric is not None and not pinned_ver and len(issuers) >= 2:
            if cmp_cutoffs:
                return decline("vn_ambiguous_requirements", "Hãy đối chiếu từng doanh nghiệp riêng.",
                               "Please compare filing versions for one issuer at a time.")
            peer_res = self._try_peer_comparison(
                issuers=issuers,
                metric_id=matched_metric,
                req_period=req_period,
                req_scope=req_scope,
                cutoff_iso=cutoff_iso,
                out_lang=out_lang,
                started=started,
            )
            if peer_res is not None:
                return peer_res
            spec = VN_DERIVED_RATIO_SPECS.get(matched_metric)
            peers = ", ".join(i.ticker for i in issuers)
            detail_vi = f" Cần {spec['definition_vi']}." if spec else ""
            detail_en = f" Requires {spec['definition_en']}." if spec else ""
            return decline("incompatible_or_missing_peer_operand",
                           f"Chưa đủ số liệu đã xác minh cùng kỳ và phạm vi cho {peers}.{detail_vi}",
                           f"Comparable verified figures are missing for {peers}.{detail_en}")

        if matched_metric is None:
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

        # Version comparisons cannot use a later filing than the caller's publication cutoff.
        if cmp_cutoffs is not None:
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

        from src.runtime.variance_explainer import VarianceRequest, execute_variance_analysis

        if var_intent is not None and var_intent.metric_id is not None:
            return execute_variance_analysis(
                VarianceRequest(
                    market="VN_HOSE",
                    ticker=issuer.ticker,
                    metric_id=var_intent.metric_id,
                    prior_period=var_intent.prior_period,
                    current_period=var_intent.current_period,
                    scope=req_scope or var_intent.scope,
                    knowledge_as_of=cutoff_iso,
                    revision_policy="latest_known_by_cutoff",
                    selected_source_id=pinned_ver.source_id if pinned_ver else None,
                    require_explanation=var_intent.require_explanation,
                    language=out_lang,
                    use_reranker=self.use_narrative_reranker,
                ),
                vn_provider=self,
            )

        # Check if derived ratio (e.g. gross_margin, operating_margin, NIM, CIR, CASA, NPL, LLR)
        if matched_metric in VN_DERIVED_RATIO_SPECS:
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
                        {"metric_id": "revenue", "value": str(f_rev.value), "display_value": _format_vnd_display(f_rev.value, scale=f_rev.scale, unit=f_rev.currency, out_lang=out_lang), "locator": f_rev.locator.to_dict()},
                        {"metric_id": "cost_of_revenue", "value": str(f_cogs.value), "display_value": _format_vnd_display(f_cogs.value, scale=f_cogs.scale, unit=f_cogs.currency, out_lang=out_lang), "locator": f_cogs.locator.to_dict()},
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

        # Direct base fact lookup (structured/extracted facts first, then live PDF HR extraction fallback)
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

    def _answer_fact_list(
        self, issuer: NormalizedIssuer, metrics: list[str], periods: list[str], cutoff: str,
        scope: str | None, pin: str | None, language: str, started: float,
    ) -> dict[str, Any]:
        """Resolve a list along one axis in one scoped retrieval and check every requested slot."""
        facts = self.retrieve_financial_facts(
            issuer.ticker, metrics=metrics, periods=periods, knowledge_as_of=cutoff,
            requested_scope=scope, selected_source_id=pin,
        )
        cells, sources, lines, missing = [], [], [], []
        for metric in metrics:
            for period in periods:
                hits = [f for f in facts if f.metric_id == metric and
                        _period_matches_request(f.fiscal_period, f.period_end or "", {period})]
                if len(hits) != 1:
                    missing.append(f"{metric} ({period})")
                    continue
                cell, source, line = self._render_fact(hits[0], issuer, language, len(sources) + 1)
                cells.append(cell)
                sources.append(source)
                lines.append(line)
        if missing:
            lines.append(("Chưa xác minh được " if language == "vi" else "Missing evidence for ") + ", ".join(missing))
        status = "VERIFIED" if not missing else ("PARTIAL" if cells else "ABSTAIN")
        return {
            "status": status, "market": self.market, "provider": self.provider_id,
            "knowledge_as_of": cutoff, "answer": "\n".join(lines), "cells": cells, "sources": sources,
            "verification": {"disposition": status, "missing": missing,
                             "reason_codes": ["vn_incomplete_request" if missing else "vn_facts_verified"]},
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    def _render_fact(
        self, chosen: NormalizedFact, issuer: NormalizedIssuer, out_lang: str, citation: int,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        disp = _format_vnd_display(chosen.value, scale=chosen.scale, unit=chosen.currency, out_lang=out_lang)
        src = self._fact_to_source(chosen, issuer, citation=citation)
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
        page_label = "trang" if out_lang == "vi" else "page"
        page_str = f", {page_label} {chosen.locator.page}" if chosen.locator.page else ""
        quote_str = ""
        if chosen.locator.quoted_span:
            if chosen.locator.locator_type == "pdf_table_cell":
                label = "Ô trong bảng" if out_lang == "vi" else "Table cell"
                quote_str = f"\n{label}: {chosen.locator.quoted_span}"
            else:
                label = "Trích dẫn gốc" if out_lang == "vi" else "Source excerpt"
                quote_str = f"\n{label}: “{chosen.locator.quoted_span}”"
        lead_label = _clean_vn_lead_metric_label(chosen.locator.row_label, chosen.metric_id, out_lang)
        if chosen.fact_id.endswith(":vas_440_to_270"):
            lead_label = "Tổng tài sản (270 = 440)" if out_lang == "vi" else "Total assets (270 = 440)"
        if out_lang == "vi":
            scope_label = {"consolidated": "hợp nhất", "parent": "riêng lẻ"}.get(chosen.reporting_scope, chosen.reporting_scope)
            ans = (
                f"{lead_label} của {issuer.name} ({issuer.ticker}) "
                f"kỳ {chosen.fiscal_period} (kết thúc {chosen.period_end}, phạm vi {scope_label}, "
                f"chế độ {chosen.accounting_basis}) là **{disp}** [Source {citation}] "
                f"(hồ sơ {chosen.form_type}, công bố ngày {chosen.filing_date}{page_str}).{quote_str}"
            )
        else:
            ans = (
                f"{lead_label} of {issuer.name} ({issuer.ticker}) "
                f"for {chosen.fiscal_period} (period end {chosen.period_end}, scope={chosen.reporting_scope}, "
                f"regime={chosen.accounting_basis}) was **{disp}** [Source {citation}] "
                f"({chosen.form_type}, published {chosen.filing_date}{page_str}).{quote_str}"
            )
        return cell, src, ans

    def export_xlsx(
        self,
        issuers: Sequence[str],
        *,
        kpis: Sequence[str] = ("revenue", "gross_margin", "operating_income", "operating_margin", "net_income"),
        knowledge_as_of: date | str | None = None,
        revision_policy: str = "latest_known_by_cutoff",
        selected_source_id: str | None = None,
    ) -> bytes:
        """Build a shared Peer Grid and export a live-formula Excel workbook for Vietnam issuers."""
        provider = self
        if selected_source_id:
            ver = self._selected_version(selected_source_id, _parse_cutoff(knowledge_as_of).isoformat())
            if ver is None or any(self.resolve_issuer(i).ticker != ver.issuer for i in issuers):
                raise ValueError("Selected filing is unavailable for the requested issuer or cutoff.")
            # The HTTP server shares this provider. Only this export sees the pin.
            provider = copy(self)
            provider._export_source_id = ver.source_id
            issuers = [ver.issuer]
        grid = build_peer_grid_from_provider(
            provider, issuers, kpis=tuple(kpis),
            knowledge_as_of=knowledge_as_of, revision_policy=revision_policy,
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
        source_id = fact.filing_id.removeprefix("VN_DOC:")
        local_pdf_url = f"/api/vn/pdf/{source_id}.pdf#page={loc.page}" if loc.page else f"/api/vn/pdf/{source_id}.pdf"
        crop_url: str | None = None
        if loc.page and loc.bbox is not None and len(loc.bbox) == 4:
            bbox_q = ",".join(f"{float(v):.2f}" for v in loc.bbox)
            crop_url = f"/api/vn/crop?source_id={source_id}&page={loc.page}&bbox={bbox_q}"
        return {
            "id": f"vn_src_{citation}",
            "citation": citation,
            "company": issuer.name,
            "ticker": issuer.ticker,
            "issuer_id": issuer.issuer_id,
            "market": fact.market,
            "filing_id": fact.filing_id,
            "source_id": source_id,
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
            "local_url": local_pdf_url,
            "local_pdf_url": local_pdf_url,
            "crop_image_url": crop_url,
            "content_sha256": loc.content_sha256,
            "locator": loc.to_dict(),
        }
