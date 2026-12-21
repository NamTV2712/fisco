"""Vietnam VAS issuer catalog, metric/ratio/note regexes, and period/scope/currency parsers."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from src.ingestion.vn_pdf_parser import strip_vietnamese_diacritics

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
