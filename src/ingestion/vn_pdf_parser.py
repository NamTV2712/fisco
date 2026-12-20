"""Vietnam PDF Page Classifier, Vietnamese Number/Unit Normalizer, VAS Statement Parser,
6 Gold Accounting Equations Verifier, Pluggable OCR Adapters, and Bounded Targeted Re-OCR.

Design invariants (from `docs/VN_MARKET_PILOT_PLAN.md`):
- Page/region-level OCR routing: native digital text pages read directly (`pypdf`/`Docling`),
  while scanned pages (`0` native chars, e.g. SSI Q2/H1 2024) route to local OCR first.
- Reversible Vietnamese number normalization: `(1.234,50)` in `triệu đồng` -> `Decimal("-1234.50") * 10^6 VND`.
- Line codes are strictly scoped by `(statement_kind, accounting_regime, line_code, scope, period)`
  so B02 Code `20` (Gross Profit) never collides with B03 Code `20` (Operating Cash Flow).
- Six TT200/TT99 accounting equations catch arithmetic/OCR errors, AND cell-level confidence /
  agreement checks catch offsetting OCR errors so no blurred or unverified digit is ever stamped VERIFIED.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pypdf import PdfReader

from src.ingestion.vn_pdf_store import VnCellOrSpanRecord

# --- Vietnamese Unicode & Diacritic Helpers ---

_VI_DECOMPOSE_MAP = str.maketrans({"đ": "d", "Đ": "D"})


def normalize_vietnamese_nfc(text: str) -> str:
    """Normalize Vietnamese text to Unicode NFC while preserving diacritics for verbatim quotes."""
    return unicodedata.normalize("NFC", text or "")


def strip_vietnamese_diacritics(text: str) -> str:
    """Fold Vietnamese diacritics for accent-insensitive search keys (never used for quotes)."""
    nfc = normalize_vietnamese_nfc(text).translate(_VI_DECOMPOSE_MAP)
    nfd = unicodedata.normalize("NFD", nfc)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", normalize_vietnamese_nfc(text)).strip()


# --- Page-Level Quality Classifier ---


@dataclass(frozen=True)
class VnPageProbe:
    page_index0: int
    page_1based: int
    width: float
    height: float
    rotation: int
    native_chars: int
    corrupted_char_ratio: float
    image_count: int
    classification: str  # "native_text" | "scanned_image" | "hybrid"
    text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index0": self.page_index0,
            "page_1based": self.page_1based,
            "width": self.width,
            "height": self.height,
            "rotation": self.rotation,
            "native_chars": self.native_chars,
            "corrupted_char_ratio": round(self.corrupted_char_ratio, 4),
            "image_count": self.image_count,
            "classification": self.classification,
        }


def _corrupted_ratio(text: str) -> float:
    if not text:
        return 0.0
    bad = sum(1 for ch in text if ch == "\ufffd" or (ord(ch) < 32 and ch not in "\n\r\t"))
    return bad / len(text)


def classify_pdf_pages(
    pdf_path: Path,
    *,
    pages_1based: Sequence[int] | None = None,
    include_text: bool = True,
) -> list[VnPageProbe]:
    """Classify each requested PDF page as `native_text`, `scanned_image`, or `hybrid`."""
    reader = PdfReader(str(pdf_path))
    total = len(reader.pages)
    target_indices = (
        [p - 1 for p in pages_1based if 1 <= p <= total]
        if pages_1based is not None
        else list(range(total))
    )
    probes: list[VnPageProbe] = []
    for idx0 in target_indices:
        page = reader.pages[idx0]
        box = page.cropbox or page.mediabox
        width = float(box.width) if box is not None else 0.0
        height = float(box.height) if box is not None else 0.0
        rotation = int(page.get("/Rotate", 0) or 0) % 360
        raw_text = page.extract_text() or ""
        clean = normalize_ws(raw_text)
        n_chars = len(clean)
        bad_ratio = _corrupted_ratio(clean)
        try:
            img_count = len(list(page.images))
        except Exception:
            img_count = 0

        if n_chars < 40 or bad_ratio >= 0.15:
            cls = "scanned_image"
        elif img_count > 0 and n_chars < 350:
            cls = "hybrid"
        else:
            cls = "native_text"

        probes.append(
            VnPageProbe(
                page_index0=idx0,
                page_1based=idx0 + 1,
                width=width,
                height=height,
                rotation=rotation,
                native_chars=n_chars,
                corrupted_char_ratio=bad_ratio,
                image_count=img_count,
                classification=cls,
                text=clean if include_text else "",
            )
        )
    return probes


# --- Reversible Vietnamese Number & Unit Normalizer ---


@dataclass(frozen=True)
class ParsedVnNumber:
    raw_text: str
    status: str  # "parsed" | "zero" | "dash_empty" | "blank" | "ambiguous" | "unparseable"
    value: Decimal | None
    convention: str  # "vi_dot_thousands" | "en_comma_thousands" | "plain" | "ambiguous"
    candidate_values: tuple[Decimal, ...] = ()


_VI_THOUSANDS_RE = re.compile(r"^\d{1,3}(?:\.\d{3})+(?:,\d+)?$")
_EN_THOUSANDS_RE = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
_SINGLE_DOT_3_RE = re.compile(r"^\d{1,3}\.\d{3}$")
_SINGLE_COMMA_3_RE = re.compile(r"^\d{1,3},\d{3}$")
_VI_DECIMAL_ONLY_RE = re.compile(r"^\d+,\d{1,2}$")
_EN_DECIMAL_ONLY_RE = re.compile(r"^\d+\.\d{1,2}$")
_PLAIN_INT_RE = re.compile(r"^\d+$")


def infer_table_number_convention(raw_cells: Sequence[str], *, language: str = "vi") -> str:
    """Infer whether a table uses Vietnamese dot-thousands (`1.234.567,50`) or English comma-thousands."""
    vi_votes = 0
    en_votes = 0
    for cell in raw_cells:
        s = re.sub(r"[\s()−–—\-]", "", cell or "")
        if not s:
            continue
        if re.fullmatch(r"\d{1,3}(?:\.\d{3}){2,}(?:,\d+)?", s) or re.fullmatch(r"\d+(?:\.\d{3})*,\d{1,2}", s):
            vi_votes += 2
        elif re.fullmatch(r"\d{1,3}(?:,\d{3}){2,}(?:\.\d+)?", s) or re.fullmatch(r"\d+(?:,\d{3})*\.\d{1,2}", s):
            en_votes += 2
    if vi_votes > en_votes:
        return "vi_dot_thousands"
    if en_votes > vi_votes:
        return "en_comma_thousands"
    return "vi_dot_thousands" if language == "vi" else "en_comma_thousands"


def parse_vietnamese_number(
    raw_text: str,
    *,
    convention: str = "vi_dot_thousands",
    allow_ambiguous_single_group: bool = False,
) -> ParsedVnNumber:
    """Reversibly parse a Vietnamese or English financial table number into exact `Decimal`.

    Distinguishes blank, dash (`-`/`—`), explicit zero, negative parentheses `(1.234,50)`,
    and ambiguous strings like `1.234` when `convention='auto'`.
    """
    raw = normalize_vietnamese_nfc(raw_text or "").strip()
    if not raw:
        return ParsedVnNumber(raw_text=raw_text, status="blank", value=None, convention="plain")
    if raw in {"-", "—", "–", "--", "N/A", "n/a", "nil"}:
        return ParsedVnNumber(raw_text=raw_text, status="dash_empty", value=None, convention="plain")

    neg = False
    work = raw
    if work.startswith("(") and work.endswith(")"):
        neg = True
        work = work[1:-1].strip()
    if work.startswith(("-", "−", "–")):
        neg = True
        work = work[1:].strip()
    work = work.replace(" ", "").rstrip("%")

    if not work:
        return ParsedVnNumber(raw_text=raw_text, status="unparseable", value=None, convention="plain")

    # Plain integer
    if _PLAIN_INT_RE.fullmatch(work):
        val = Decimal(work)
        val = -val if neg and val != 0 else val
        return ParsedVnNumber(
            raw_text=raw_text,
            status="zero" if val == 0 else "parsed",
            value=val,
            convention="plain",
        )

    # Ambiguous single 3-digit separator when convention is explicitly 'auto'
    if convention == "auto" and not allow_ambiguous_single_group:
        if _SINGLE_DOT_3_RE.fullmatch(work):
            as_int = Decimal(work.replace(".", ""))
            as_dec = Decimal(work)
            if neg:
                as_int, as_dec = -as_int, -as_dec
            return ParsedVnNumber(
                raw_text=raw_text,
                status="ambiguous",
                value=None,
                convention="ambiguous",
                candidate_values=(as_int, as_dec),
            )
        if _SINGLE_COMMA_3_RE.fullmatch(work):
            as_int = Decimal(work.replace(",", ""))
            as_dec = Decimal(work.replace(",", "."))
            if neg:
                as_int, as_dec = -as_int, -as_dec
            return ParsedVnNumber(
                raw_text=raw_text,
                status="ambiguous",
                value=None,
                convention="ambiguous",
                candidate_values=(as_int, as_dec),
            )

    used_conv = "vi_dot_thousands" if convention in {"vi_dot_thousands", "auto"} else "en_comma_thousands"
    if used_conv == "vi_dot_thousands":
        if _VI_THOUSANDS_RE.fullmatch(work) or _VI_DECIMAL_ONLY_RE.fullmatch(work):
            norm = work.replace(".", "").replace(",", ".")
        elif _EN_THOUSANDS_RE.fullmatch(work):
            norm = work.replace(",", "")
            used_conv = "en_comma_thousands"
        elif _EN_DECIMAL_ONLY_RE.fullmatch(work):
            norm = work
            used_conv = "en_comma_thousands"
        elif re.fullmatch(r"\d{1,3}(?:[.,]\d{3}){2,}", work):
            # Scanned Vietnamese VND integer where 1 interior dot thousands separator was OCR'd as a comma (e.g. '18,874.658.707.398')
            norm = work.replace(".", "").replace(",", "")
        else:
            return ParsedVnNumber(raw_text=raw_text, status="unparseable", value=None, convention=used_conv)
    else:
        if _EN_THOUSANDS_RE.fullmatch(work) or _EN_DECIMAL_ONLY_RE.fullmatch(work):
            norm = work.replace(",", "")
        elif _VI_THOUSANDS_RE.fullmatch(work) or _VI_DECIMAL_ONLY_RE.fullmatch(work):
            norm = work.replace(".", "").replace(",", ".")
            used_conv = "vi_dot_thousands"
        else:
            return ParsedVnNumber(raw_text=raw_text, status="unparseable", value=None, convention=used_conv)

    try:
        val = Decimal(norm)
    except InvalidOperation:
        return ParsedVnNumber(raw_text=raw_text, status="unparseable", value=None, convention=used_conv)
    if not val.is_finite():
        return ParsedVnNumber(raw_text=raw_text, status="unparseable", value=None, convention=used_conv)
    if neg and val != 0:
        val = -val
    return ParsedVnNumber(
        raw_text=raw_text,
        status="zero" if val == 0 else "parsed",
        value=val,
        convention=used_conv,
    )


def detect_vn_table_unit(header_text: str) -> tuple[str, Decimal, str]:
    """Detect Vietnamese statement monetary/count unit from table header text.

    Returns `(currency_or_unit, multiplier, display_unit_label)`.
    """
    folded = strip_vietnamese_diacritics(header_text or "").casefold()
    if re.search(r"ty\s+d.?ng|ty\s+vnd|vnd\s+billion|billions?\s+of\s+vnd", folded):
        return ("VND", Decimal("1000000000"), "tỷ đồng")
    if re.search(r"tri.?u\s+d.?ng\s*/\s*th.?ng|tri.?u\s+vnd\s*/\s*th.?ng", folded):
        return ("VND/month", Decimal("1000000"), "triệu đồng/tháng")
    if re.search(r"tri.?u\s+d.?ng|tri.?u\s+vnd|vnd\s+million|millions?\s+of\s+vnd", folded):
        return ("VND", Decimal("1000000"), "triệu đồng")
    if re.search(r"ngh.?n\s+d.?ng|ng.?n\s+d.?ng|ngh.?n\s+vnd|vnd\s+thousand|thousands?\s+of\s+vnd", folded):
        return ("VND", Decimal("1000"), "nghìn đồng")
    if re.search(r"don\s+vi\s+tinh\s*:?\s*(?:dong|vnd)\b|\(\s*(?:dong|vnd)\s*\)", folded):
        return ("VND", Decimal("1"), "đồng")
    if re.search(r"\bnhan\s+su\b|\bcan\s+bo\b", folded) or re.search(
        r"\bnguoi\b(?!\s+(?:lap|ky|dai\s+dien|kiem|soat|phu\s+trach|dung\s+dau|tiep))", folded
    ):
        return ("people", Decimal("1"), "người")
    if "%" in folded or "phan tram" in folded:
        return ("%", Decimal("1"), "%")
    return ("VND", Decimal("1"), "đồng")


# --- VAS Line Code Registry (Strictly Scoped by Statement Kind!) ---

VAS_TT200_CODE_TO_METRIC: dict[tuple[str, str], tuple[str, str, str]] = {
    # B01-DN Balance Sheet
    ("B01", "100"): ("current_assets", "Tài sản ngắn hạn", "Current Assets"),
    ("B01", "110"): ("cash_and_equivalents", "Tiền và các khoản tương đương tiền", "Cash and Cash Equivalents"),
    ("B01", "140"): ("inventory", "Hàng tồn kho", "Inventories"),
    ("B01", "200"): ("non_current_assets", "Tài sản dài hạn", "Non-Current Assets"),
    ("B01", "270"): ("total_assets", "Tổng cộng tài sản", "Total Assets"),
    ("B01", "300"): ("total_liabilities", "Nợ phải trả", "Total Liabilities"),
    ("B01", "310"): ("current_liabilities", "Nợ ngắn hạn", "Current Liabilities"),
    ("B01", "330"): ("non_current_liabilities", "Nợ dài hạn", "Non-Current Liabilities"),
    ("B01", "400"): ("total_equity", "Vốn chủ sở hữu", "Total Equity"),
    ("B01", "440"): ("total_liabilities_and_equity", "Tổng cộng nguồn vốn", "Total Liabilities and Equity"),
    # B02-DN Income Statement (Notice Code 20 here = Gross Profit, NOT B03 Operating Cash Flow!)
    ("B02", "01"): ("gross_revenue", "Doanh thu bán hàng và cung cấp dịch vụ", "Gross Revenue"),
    ("B02", "02"): ("revenue_deductions", "Các khoản giảm trừ doanh thu", "Revenue Deductions"),
    ("B02", "10"): ("revenue", "Doanh thu thuần về bán hàng và cung cấp dịch vụ", "Net Revenue"),
    ("B02", "11"): ("cost_of_revenue", "Giá vốn hàng bán", "Cost of Goods Sold"),
    ("B02", "20"): ("gross_profit", "Lợi nhuận gộp về bán hàng và cung cấp dịch vụ", "Gross Profit"),
    ("B02", "30"): ("operating_income", "Lợi nhuận thuần từ hoạt động kinh doanh", "Operating Income"),
    ("B02", "50"): ("pretax_income", "Tổng lợi nhuận kế toán trước thuế", "Profit Before Tax"),
    ("B02", "60"): ("net_income", "Lợi nhuận sau thuế thu nhập doanh nghiệp", "Net Profit After Tax"),
    ("B02", "61"): ("net_income_parent", "Lợi nhuận sau thuế của công ty mẹ", "Net Profit Attributable to Parent"),
    ("B02", "70"): ("basic_eps", "Lãi cơ bản trên cổ phiếu", "Basic EPS"),
    # B03-DN Cash Flow Statement (Code 20 here = Operating Cash Flow!)
    ("B03", "20"): ("operating_cash_flow", "Lưu chuyển tiền thuần từ hoạt động kinh doanh", "Operating Cash Flow"),
    ("B03", "21"): ("capital_expenditures", "Tiền chi để mua sắm, xây dựng TSCĐ", "Capital Expenditures"),
    ("B03", "30"): ("investing_cash_flow", "Lưu chuyển tiền thuần từ hoạt động đầu tư", "Investing Cash Flow"),
    ("B03", "40"): ("financing_cash_flow", "Lưu chuyển tiền thuần từ hoạt động tài chính", "Financing Cash Flow"),
    ("B03", "50"): ("net_cash_flow", "Lưu chuyển tiền thuần trong kỳ", "Net Cash Flow"),
    ("B03", "60"): ("beginning_cash", "Tiền và tương đương tiền đầu kỳ", "Beginning Cash"),
    ("B03", "61"): ("fx_effect_on_cash", "Ảnh hưởng của thay đổi tỷ giá hối đoái", "FX Effect on Cash"),
    ("B03", "70"): ("ending_cash", "Tiền và tương đương tiền cuối kỳ", "Ending Cash"),
    # Banking (QĐ16 / TT49 / TT27)
    ("B02_BANK", "01"): ("net_interest_income", "Thu nhập lãi thuần", "Net Interest Income (NII)"),
    ("B02_BANK", "TOI"): ("total_operating_income", "Tổng thu nhập hoạt động (TOI)", "Total Operating Income (TOI)"),
    ("B02_BANK", "OPEX"): ("operating_expenses_bank", "Chi phí hoạt động", "Operating Expenses"),
    ("B02_BANK", "PBT"): ("pretax_income", "Lợi nhuận trước thuế", "Profit Before Tax"),
    ("B01_BANK", "LOANS"): ("customer_loans", "Cho vay khách hàng", "Loans to Customers"),
    ("B01_BANK", "DEPOSITS"): ("customer_deposits", "Tiền gửi của khách hàng", "Customer Deposits"),
    ("B01_BANK", "CASA"): ("demand_deposits", "Tiền gửi không kỳ hạn (CASA)", "Demand Deposits (CASA)"),
    ("B01_BANK", "NPL"): ("non_performing_loans", "Nợ xấu (nhóm 3-5)", "Non-Performing Loans (Groups 3-5)"),
    ("B01_BANK", "LLP"): ("loan_loss_allowance", "Dự phòng rủi ro cho vay khách hàng", "Loan Loss Allowance"),
    # Securities (TT210 / TT334)
    ("B01_SEC", "112"): ("fvtpl_assets", "Tài sản tài chính ghi nhận thông qua lãi/lỗ (FVTPL)", "FVTPL Financial Assets"),
    ("B01_SEC", "114"): ("margin_loans", "Các khoản cho vay (Margin & ứng trước)", "Margin and Customer Loans"),
    ("B02_SEC", "01.1"): ("fvtpl_gains", "Lãi từ các tài sản tài chính ghi nhận thông qua lãi/lỗ (FVTPL)", "FVTPL Gains"),
    ("B02_SEC", "01.6"): ("brokerage_revenue", "Doanh thu nghiệp vụ môi giới chứng khoán", "Brokerage Revenue"),
    ("B02_SEC", "20"): ("total_operating_revenue_sec", "Cộng doanh thu hoạt động", "Total Operating Revenue"),
    ("B02_SEC", "90"): ("pretax_income", "Tổng lợi nhuận kế toán trước thuế", "Profit Before Tax"),
    ("B02_SEC", "100"): ("net_income", "Lợi nhuận kế toán sau thuế", "Net Profit After Tax"),
}


# --- Six Gold VAS Accounting Equations + Cell-Level Verification ---


@dataclass(frozen=True)
class VasEquationCheck:
    equation_id: str
    statement_kind: str
    formula: str
    lhs_code: str
    rhs_codes: tuple[str, ...]
    lhs_value: str | None
    rhs_value: str | None
    residual: str | None
    tolerance: str
    passed: bool | None  # True | False | None (operands not all present)
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "equation_id": self.equation_id,
            "statement_kind": self.statement_kind,
            "formula": self.formula,
            "lhs_code": self.lhs_code,
            "rhs_codes": list(self.rhs_codes),
            "lhs_value": self.lhs_value,
            "rhs_value": self.rhs_value,
            "residual": self.residual,
            "tolerance": self.tolerance,
            "passed": self.passed,
            "reason": self.reason,
        }


def verify_vas_six_equations(
    cells_by_stmt_code: dict[tuple[str, str], Decimal],
    *,
    display_unit_multiplier: Decimal = Decimal("1"),
    exact_vnd: bool = False,
) -> list[VasEquationCheck]:
    """Verify the gold TT200/TT99/TT210 accounting equations on same-statement, same-period, same-scope cells.

    When `exact_vnd=True` and `display_unit_multiplier == Decimal("1")`, checks exact equality to
    0 VND (`tol = 0`) so even a single-digit OCR or parsing error is rejected. Otherwise, rounding
    tolerance scales strictly with the filing's displayed unit (`±1 * display_unit_multiplier` per summand).
    """
    specs: list[tuple[str, str, str, str, tuple[tuple[str, int], ...]]] = [
        ("B01_TOTAL_ASSETS_SPLIT", "B01", "270 = 100 + 200", "270", (("100", 1), ("200", 1))),
        ("B01_ACCOUNTING_IDENTITY", "B01", "270 = 300 + 400", "270", (("300", 1), ("400", 1))),
        ("B02_NET_REVENUE", "B02", "10 = 01 - 02", "10", (("01", 1), ("02", -1))),
        ("B02_GROSS_PROFIT", "B02", "20 = 10 - 11", "20", (("10", 1), ("11", -1))),
        ("B03_NET_CASH_FLOW", "B03", "50 = 20 + 30 + 40", "50", (("20", 1), ("30", 1), ("40", 1))),
        ("B03_ENDING_CASH", "B03", "70 = 60 + 50 + 61", "70", (("60", 1), ("50", 1), ("61", 1))),
    ]
    if ("B01", "440") in cells_by_stmt_code:
        specs.append(("B01_TOTAL_RESOURCES", "B01", "440 = 300 + 400", "440", (("300", 1), ("400", 1))))
    if ("B02", "50") in cells_by_stmt_code and ("B02", "30") in cells_by_stmt_code and ("B02", "40") in cells_by_stmt_code:
        specs.append(("B02_PRETAX_INCOME", "B02", "50 = 30 + 40", "50", (("30", 1), ("40", 1))))
    if ("B02", "61") in cells_by_stmt_code and ("B02", "62") in cells_by_stmt_code:
        specs.append(("B02_PROFIT_ATTRIBUTION", "B02", "60 = 61 + 62", "60", (("61", 1), ("62", 1))))
    if ("B02", "60") in cells_by_stmt_code and ("B02", "50") in cells_by_stmt_code and ("B02", "51") in cells_by_stmt_code:
        if ("B02", "52") in cells_by_stmt_code:
            specs.append(("B02_NET_INCOME", "B02", "60 = 50 - 51 - 52", "60", (("50", 1), ("51", -1), ("52", -1))))
        else:
            specs.append(("B02_NET_INCOME", "B02", "60 = 50 - 51", "60", (("50", 1), ("51", -1))))
    results: list[VasEquationCheck] = []
    for eq_id, stmt, formula, lhs_code, rhs_terms in specs:
        lhs = cells_by_stmt_code.get((stmt, lhs_code))
        rhs_codes = tuple(code for code, _ in rhs_terms)
        tol = (
            Decimal("0")
            if exact_vnd and display_unit_multiplier == Decimal("1")
            else display_unit_multiplier * Decimal(len(rhs_terms))
        )
        if lhs is None or any((stmt, c) not in cells_by_stmt_code for c in rhs_codes):
            results.append(
                VasEquationCheck(
                    equation_id=eq_id,
                    statement_kind=stmt,
                    formula=formula,
                    lhs_code=lhs_code,
                    rhs_codes=rhs_codes,
                    lhs_value=str(lhs) if lhs is not None else None,
                    rhs_value=None,
                    residual=None,
                    tolerance=str(tol),
                    passed=None,
                    reason="incomplete_operands",
                )
            )
            continue

        rhs_sum = Decimal(0)
        if eq_id == "B02_NET_INCOME":
            # KPMG prints tax expense 51 positive & deferred tax benefit 52 negative -> 50 - 51 - 52;
            # EY prints tax expense 51 negative & deferred tax benefit 52 positive -> 50 + 51 + 52.
            v50 = cells_by_stmt_code[("B02", "50")]
            v51 = cells_by_stmt_code[("B02", "51")]
            v52 = cells_by_stmt_code.get(("B02", "52"), Decimal(0))
            if v51 < 0:
                rhs_sum = v50 + v51 + v52
            else:
                rhs_sum = v50 - v51 - v52
        else:
            for code, sign in rhs_terms:
                val = cells_by_stmt_code[(stmt, code)]
                # For B02 deductions (02) and COGS (11), filings may print them either positive or negative
                if stmt == "B02" and sign == -1:
                    rhs_sum -= abs(val)
                else:
                    rhs_sum += Decimal(sign) * val
        residual = lhs - rhs_sum
        ok = abs(residual) <= tol
        results.append(
            VasEquationCheck(
                equation_id=eq_id,
                statement_kind=stmt,
                formula=formula,
                lhs_code=lhs_code,
                rhs_codes=rhs_codes,
                lhs_value=str(lhs),
                rhs_value=str(rhs_sum),
                residual=str(residual),
                tolerance=str(tol),
                passed=ok,
                reason=None if ok else "vas_accounting_equation_mismatch",
            )
        )
    return results


# --- Pluggable OCR Engine Protocol, Bounded Cell Re-OCR & 50-Cell Evaluator ---


def ocr_box_id(content_sha256: str, page: int, bbox: Sequence[float]) -> str:
    coordinates = ",".join(f"{point:.2f}" for point in bbox)
    return f"{content_sha256}:p{page}:{coordinates}"


@dataclass(frozen=True)
class VnOcrBox:
    """Single OCR-detected text region in both rendered image pixels and canonical top-left PDF points."""

    text: str
    bbox_px: tuple[float, float, float, float]
    bbox_pdf: tuple[float, float, float, float]
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "bbox_px": [round(float(v), 2) for v in self.bbox_px],
            "bbox_pdf": [round(float(v), 2) for v in self.bbox_pdf],
            "confidence": round(float(self.confidence), 4),
        }


@dataclass(frozen=True)
class VnOcrPageResult:
    """Full-page or cropped-region OCR result with PDF coordinate mapping."""

    engine_id: str
    page_1based: int
    page_width_pt: float
    page_height_pt: float
    rotation: int
    image_width: int
    image_height: int
    dpi: float
    boxes: tuple[VnOcrBox, ...]
    latency_ms: float = 0.0
    model_fingerprint: str = ""
    debug_overlay_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "page_1based": self.page_1based,
            "page_width_pt": round(self.page_width_pt, 2),
            "page_height_pt": round(self.page_height_pt, 2),
            "rotation": self.rotation,
            "image_width": self.image_width,
            "image_height": self.image_height,
            "dpi": self.dpi,
            "boxes": [b.to_dict() for b in self.boxes],
            "latency_ms": round(self.latency_ms, 2),
            "model_fingerprint": self.model_fingerprint,
            "debug_overlay_path": self.debug_overlay_path,
        }


def image_bbox_to_pdf_bbox(
    bbox_px: tuple[float, float, float, float],
    *,
    image_width: int,
    image_height: int,
    page_width_pt: float,
    page_height_pt: float,
    crop_offset_px: tuple[float, float] = (0.0, 0.0),
    full_image_width: int | None = None,
    full_image_height: int | None = None,
) -> tuple[float, float, float, float]:
    """Convert pixel coordinates `(x0, y0, x1, y1)` on a rendered (possibly cropped) image back to top-left PDF points."""
    fw = float(full_image_width or image_width or 1)
    fh = float(full_image_height or image_height or 1)
    ox, oy = crop_offset_px
    sx = page_width_pt / fw
    sy = page_height_pt / fh
    x0 = max(0.0, min(page_width_pt, (bbox_px[0] + ox) * sx))
    y0 = max(0.0, min(page_height_pt, (bbox_px[1] + oy) * sy))
    x1 = max(0.0, min(page_width_pt, (bbox_px[2] + ox) * sx))
    y1 = max(0.0, min(page_height_pt, (bbox_px[3] + oy) * sy))
    return (round(min(x0, x1), 2), round(min(y0, y1), 2), round(max(x0, x1), 2), round(max(y0, y1), 2))


def pdf_bbox_to_image_bbox(
    bbox_pdf: tuple[float, float, float, float],
    *,
    image_width: int,
    image_height: int,
    page_width_pt: float,
    page_height_pt: float,
) -> tuple[int, int, int, int]:
    """Convert canonical top-left PDF point coordinates `(x0, y0, x1, y1)` to integer pixel coordinates."""
    sx = float(image_width) / max(1.0, page_width_pt)
    sy = float(image_height) / max(1.0, page_height_pt)
    x0 = max(0, min(image_width, int(round(bbox_pdf[0] * sx))))
    y0 = max(0, min(image_height, int(round(bbox_pdf[1] * sy))))
    x1 = max(0, min(image_width, int(round(bbox_pdf[2] * sx))))
    y1 = max(0, min(image_height, int(round(bbox_pdf[3] * sy))))
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def render_pdf_cell_crop_png(
    pdf_path: Path,
    *,
    page_1based: int,
    bbox_pdf: tuple[float, float, float, float],
    dpi: float = 180.0,
    context_pad_x_pt: float = 180.0,
    context_pad_y_pt: float = 48.0,
) -> bytes:
    """Render a contextual PNG crop of a PDF page with a crisp red highlight box around `bbox_pdf`."""
    import io
    import pypdfium2 as pdfium
    from PIL import ImageDraw

    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        page = pdf[page_1based - 1]
        page_w_pt, page_h_pt = page.get_size()
        scale = dpi / 72.0
        full_img = page.render(scale=scale).to_pil().convert("RGB")
        img_w, img_h = full_img.size

        bx0, by0, bx1, by1 = pdf_bbox_to_image_bbox(
            bbox_pdf,
            image_width=img_w,
            image_height=img_h,
            page_width_pt=page_w_pt,
            page_height_pt=page_h_pt,
        )
        pad_x = int(round(context_pad_x_pt * (img_w / max(1.0, page_w_pt))))
        pad_y = int(round(context_pad_y_pt * (img_h / max(1.0, page_h_pt))))
        cx0 = max(0, bx0 - pad_x)
        cy0 = max(0, by0 - pad_y)
        cx1 = min(img_w, bx1 + pad_x)
        cy1 = min(img_h, by1 + pad_y)

        crop = full_img.crop((cx0, cy0, max(cx0 + 10, cx1), max(cy0 + 10, cy1)))
        draw = ImageDraw.Draw(crop)
        rx0, ry0 = max(0, bx0 - cx0 - 3), max(0, by0 - cy0 - 3)
        rx1, ry1 = min(crop.width - 1, bx1 - cx0 + 3), min(crop.height - 1, by1 - cy0 + 3)
        draw.rectangle([rx0, ry0, rx1, ry1], outline=(220, 38, 38), width=3)

        buf = io.BytesIO()
        crop.save(buf, format="PNG")
        return buf.getvalue()
    finally:
        pdf.close()


@dataclass(frozen=True)
class VnOcrCellHypothesis:
    engine_id: str
    raw_text: str
    parsed_value: Decimal | None
    unit_label: str
    period_label: str
    page_1based: int
    bbox: tuple[float, float, float, float] | None
    confidence: float
    latency_ms: float = 0.0
    cost_usd: Decimal = Decimal("0")
    blurred_or_occluded: bool = False


@runtime_checkable
class VnOcrEngine(Protocol):
    """Pluggable OCR engine contract (local PaddleOCR, Mistral OCR, Azure Doc Intelligence, etc.)."""

    engine_id: str
    is_local: bool

    def read_page(
        self,
        pdf_path: Path,
        *,
        page_1based: int,
        dpi: float = 180.0,
        crop_pdf_bbox: tuple[float, float, float, float] | None = None,
        save_debug_overlay_path: Path | None = None,
    ) -> VnOcrPageResult:
        ...

    def read_region(
        self,
        pdf_path: Path,
        *,
        page_1based: int,
        bbox: tuple[float, float, float, float] | None = None,
        context_hint: str | None = None,
    ) -> VnOcrCellHypothesis:
        ...


@dataclass(frozen=True)
class CellVerificationDecision:
    status: str  # "VERIFIED" | "NEEDS_REVIEW" | "UNVERIFIED"
    reasons: tuple[str, ...]
    final_value: Decimal | None
    re_ocr_attempted: bool
    hypotheses: tuple[VnOcrCellHypothesis, ...]


def verify_ocr_cell_with_bounded_reocr(
    primary: VnOcrCellHypothesis,
    *,
    equation_checks: Sequence[VasEquationCheck] = (),
    statement_kind: str = "",
    line_code: str | None = None,
    reocr_engine: VnOcrEngine | None = None,
    pdf_path: Path | None = None,
    min_confidence: float = 0.92,
) -> CellVerificationDecision:
    """Verify an OCR-extracted cell with at most 1 bounded re-OCR pass on suspicious/blurred/mismatched cells.

    Prevents both single-digit OCR errors AND offsetting two-digit errors that still balance an equation.
    """
    reasons: list[str] = []
    if primary.parsed_value is None:
        reasons.append("ocr_unparseable_value")
    if primary.blurred_or_occluded or primary.confidence < min_confidence:
        reasons.append("blurred_or_low_confidence_cell")

    failed_eqs = [
        eq.equation_id
        for eq in equation_checks
        if eq.passed is False
        and eq.statement_kind == statement_kind
        and (line_code == eq.lhs_code or (line_code is not None and line_code in eq.rhs_codes))
    ]
    if failed_eqs:
        reasons.append(f"equation_mismatch:{','.join(failed_eqs)}")

    if not reasons:
        return CellVerificationDecision(
            status="VERIFIED",
            reasons=(),
            final_value=primary.parsed_value,
            re_ocr_attempted=False,
            hypotheses=(primary,),
        )

    # At most 1 bounded re-OCR call on the cell crop + label + header + unit
    if reocr_engine is not None and pdf_path is not None:
        second = reocr_engine.read_region(
            pdf_path,
            page_1based=primary.page_1based,
            bbox=primary.bbox,
            context_hint=f"{statement_kind}:{line_code or ''}",
        )
        hyps = (primary, second)
        if (
            second.parsed_value is not None
            and not second.blurred_or_occluded
            and second.confidence >= min_confidence
            and not failed_eqs
            and primary.parsed_value == second.parsed_value
        ):
            return CellVerificationDecision(
                status="VERIFIED",
                reasons=(),
                final_value=second.parsed_value,
                re_ocr_attempted=True,
                hypotheses=hyps,
            )
        if primary.parsed_value != second.parsed_value:
            reasons.append("ocr_hypotheses_disagree")
        return CellVerificationDecision(
            status="NEEDS_REVIEW",
            reasons=tuple(dict.fromkeys(reasons)),
            final_value=None,
            re_ocr_attempted=True,
            hypotheses=hyps,
        )

    return CellVerificationDecision(
        status="UNVERIFIED",
        reasons=tuple(dict.fromkeys(reasons)),
        final_value=None,
        re_ocr_attempted=False,
        hypotheses=(primary,),
    )


def evaluate_ocr_engines_on_cells(
    gold_cells: Sequence[dict[str, Any]],
    predictions_by_engine: dict[str, Sequence[VnOcrCellHypothesis]],
) -> list[dict[str, Any]]:
    """Rank OCR engines strictly by exact cell accuracy (value + unit + period + page), then latency & cost."""
    n_gold = len(gold_cells)
    scoreboard: list[dict[str, Any]] = []
    for engine_id, preds in predictions_by_engine.items():
        exact = 0
        value_only = 0
        latencies: list[float] = []
        total_cost = Decimal("0")
        for gold, pred in zip(gold_cells, preds):
            latencies.append(float(pred.latency_ms))
            total_cost += pred.cost_usd
            g_val = Decimal(str(gold["value"]))
            val_ok = pred.parsed_value == g_val
            if val_ok:
                value_only += 1
            unit_ok = strip_vietnamese_diacritics(pred.unit_label).casefold() == strip_vietnamese_diacritics(
                str(gold["unit_label"])
            ).casefold()
            period_ok = pred.period_label.strip().casefold() == str(gold["period_label"]).strip().casefold()
            page_ok = int(pred.page_1based) == int(gold["page_1based"])
            if val_ok and unit_ok and period_ok and page_ok:
                exact += 1
        sorted_lat = sorted(latencies)
        p95 = sorted_lat[int(0.95 * (len(sorted_lat) - 1))] if sorted_lat else 0.0
        scoreboard.append(
            {
                "engine_id": engine_id,
                "exact_cells": exact,
                "total_cells": n_gold,
                "exact_accuracy": round(exact / n_gold, 4) if n_gold else 0.0,
                "value_only_accuracy": round(value_only / n_gold, 4) if n_gold else 0.0,
                "p95_latency_ms": round(p95, 2),
                "total_cost_usd": str(total_cost),
            }
        )
    scoreboard.sort(key=lambda r: (-r["exact_accuracy"], r["p95_latency_ms"], Decimal(r["total_cost_usd"])))
    return scoreboard


# --- Native Text Passage & HR / Disclosure Extractor ---


def search_vn_pdf_passages(
    pdf_path: Path,
    query: str,
    *,
    top_k: int = 5,
    pages_1based: Sequence[int] | None = None,
) -> list[dict[str, Any]]:
    """Search Vietnamese PDF pages using accent-preserving + accent-folded token overlap."""
    probes = classify_pdf_pages(pdf_path, pages_1based=pages_1based, include_text=True)
    q_nfc = normalize_ws(query).casefold()
    q_folded = strip_vietnamese_diacritics(q_nfc)
    q_tokens = [t for t in re.findall(r"[a-z0-9]{2,}", q_folded) if t not in {"bao", "nhieu", "cua", "la", "nam", "trong", "tai", "co", "ve"}]
    if not q_tokens:
        return []

    scored: list[tuple[float, VnPageProbe]] = []
    for pr in probes:
        if not pr.text:
            continue
        p_folded = strip_vietnamese_diacritics(pr.text).casefold()
        hits = sum(1.0 for tok in q_tokens if re.search(r"\b" + re.escape(tok) + r"\b", p_folded))
        if hits <= 0:
            continue
        # Bonus when Vietnamese exact accented tokens also match
        p_nfc = pr.text.casefold()
        accent_tokens = [t for t in re.findall(r"[^\W\d_]{2,}", q_nfc) if len(t) >= 2]
        accent_bonus = 0.25 * sum(1.0 for t in accent_tokens if t in p_nfc)
        scored.append((hits + accent_bonus, pr))

    scored.sort(key=lambda item: (item[0], -item[1].page_1based), reverse=True)
    out: list[dict[str, Any]] = []
    for score, pr in scored[:top_k]:
        out.append(
            {
                "page_index0": pr.page_index0,
                "page_1based": pr.page_1based,
                "width": pr.width,
                "height": pr.height,
                "rotation": pr.rotation,
                "classification": pr.classification,
                "score": round(score, 3),
                "text": pr.text,
            }
        )
    return out


def extract_vn_hr_fact_from_text(
    page_text: str,
    *,
    metric_kind: str,  # "headcount" | "avg_monthly_income"
) -> dict[str, Any] | None:
    """Extract a verified HR fact verbatim from Vietnamese Annual Report page text."""
    clean = normalize_ws(page_text)
    # Match sentence body without breaking on Vietnamese dot-thousands separators (e.g. 54.687 or 30.000)
    sent_ch = r"(?:(?![.!?](?:\s|$)).)"
    if metric_kind == "headcount":
        # Matches e.g. "54.687 nhân sự" or "tổng số nhân sự ... 54.687"
        patterns = (
            re.compile(
                rf"({sent_ch}{{0,160}}?\b(\d{{1,3}}(?:[.,]\d{{3}})+)\s*(?:nhân\s+sự|cán\s+bộ|nhân\s+viên|người\s+lao\s+động|CBNV){sent_ch}{{0,160}}[.!?]?)",
                re.I,
            ),
            re.compile(
                rf"({sent_ch}{{0,160}}?(?:quy\s+mô\s+nhân\s+sự|tổng\s+số\s+(?:nhân\s+sự|cán\s+bộ|nhân\s+viên|lao\s+động)|nhân\s+sự\s+toàn\s+tập\s+đoàn){sent_ch}{{0,100}}?\b(\d{{1,3}}(?:[.,]\d{{3}})+)\b{sent_ch}{{0,140}}[.!?]?)",
                re.I,
            ),
        )
        for pat in patterns:
            m = pat.search(clean)
            if m:
                span = m.group(1).strip()
                raw_num = m.group(2).strip()
                parsed = parse_vietnamese_number(raw_num, convention="vi_dot_thousands")
                if parsed.value is not None:
                    return {
                        "metric_id": "headcount",
                        "raw_text": raw_num,
                        "value": parsed.value,
                        "unit": "people",
                        "unit_label": "người",
                        "quoted_span": span,
                    }
    elif metric_kind == "avg_monthly_income":
        patterns = (
            re.compile(
                rf"({sent_ch}{{0,160}}?(?:thu\s+nhập\s+bình\s+quân){sent_ch}{{0,120}}?\b(\d{{1,3}}(?:[.,]\d{{1,2}})?)\s*(triệu\s+đồng\s*/\s*(?:người\s*/\s*)?tháng|triệu\s+đồng/tháng){sent_ch}{{0,140}}[.!?]?)",
                re.I,
            ),
            re.compile(
                rf"({sent_ch}{{0,160}}?\b(\d{{1,3}}(?:[.,]\d{{1,2}})?)\s*(triệu\s+đồng\s*/\s*(?:người\s*/\s*)?tháng|triệu\s+đồng/tháng){sent_ch}{{0,120}}?(?:thu\s+nhập\s+bình\s+quân){sent_ch}{{0,120}}[.!?]?)",
                re.I,
            ),
        )
        for pat in patterns:
            m = pat.search(clean)
            if m:
                span = m.group(1).strip()
                raw_num = m.group(2).strip()
                parsed = parse_vietnamese_number(raw_num, convention="vi_dot_thousands")
                if parsed.value is not None:
                    return {
                        "metric_id": "avg_monthly_income",
                        "raw_text": raw_num,
                        "value": parsed.value * Decimal("1000000"),
                        "display_value": f"{raw_num} triệu đồng/tháng",
                        "unit": "VND/month",
                        "unit_label": "triệu đồng/tháng",
                        "quoted_span": span,
                    }
    return None
