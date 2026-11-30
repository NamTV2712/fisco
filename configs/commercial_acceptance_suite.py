"""Rights-cleared commercial acceptance benchmark suite (independent of FinanceBench & PFGC).

FinanceBench carries a non-commercial license and its reserved validation split plus PFGC
(CIK 0001618673) stay sealed. This suite defines independently authored commercial acceptance
cases grounded strictly in public SEC EDGAR filings (10-K, 10-Q, 8-K) for FP&A and IR workflows.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from src.ingestion.sec_client import RESERVED_ACCEPTANCE_CIKS, RESERVED_ACCEPTANCE_TICKERS

CaseCategory = Literal[
    "period_specific",
    "cross_company",
    "bilingual_en_vi_parity",
    "original_vs_revised",
    "margin_bridge",
    "event_8k",
    "expected_withholding",
    "sector_cohort",
    "footnotes",
]


@dataclass(frozen=True)
class CommercialAcceptanceCase:
    case_id: str
    category: CaseCategory
    issuers: tuple[str, ...]
    ciks: tuple[str, ...]
    question_en: str
    question_vi: str | None
    knowledge_as_of: str
    expected_status: Literal["VERIFIED", "PARTIAL", "ABSTAIN", "UNSUPPORTED"]
    expected_revision_policy: Literal["original", "revised", "either"] = "original"
    metric_ids: tuple[str, ...] = ()
    notes: str = ""


COMMERCIAL_ACCEPTANCE_SUITE_VERSION = "fisco-commercial-acceptance-v1"

COMMERCIAL_ACCEPTANCE_CASES: tuple[CommercialAcceptanceCase, ...] = (
    # 1. Explicit-period 10-K / 10-Q lookups (EN + VI)
    CommercialAcceptanceCase(
        case_id="ca-001",
        category="period_specific",
        issuers=("CSCO",),
        ciks=("0000858877",),
        question_en="What was Cisco's revenue in Q1 FY2026 as originally reported?",
        question_vi="Doanh thu của Cisco trong Q1 FY2026 theo báo cáo gốc là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        metric_ids=("revenue",),
        notes="Standalone 10-Q revenue lookup with EN-VI parity.",
    ),
    CommercialAcceptanceCase(
        case_id="ca-002",
        category="period_specific",
        issuers=("PEP",),
        ciks=("0000077476",),
        question_en="What was PepsiCo's operating margin in Q3 FY2025 as originally reported?",
        question_vi="Biên lợi nhuận hoạt động của PepsiCo trong Q3 FY2025 theo báo cáo gốc là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        metric_ids=("operating_margin",),
        notes="Derived operating margin from standalone quarterly income statement.",
    ),
    CommercialAcceptanceCase(
        case_id="ca-003",
        category="period_specific",
        issuers=("MSFT",),
        ciks=("0000789019",),
        question_en="What was Microsoft's free cash flow and quick ratio in Q2 FY2026?",
        question_vi="Dòng tiền tự do và hệ số thanh toán nhanh của Microsoft trong Q2 FY2026 là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        metric_ids=("free_cash_flow", "quick_ratio"),
        notes="Commercial roadmap additions: explicitly defined FCF and Quick Ratio.",
    ),
    # 2. Cross-company peer comparison
    CommercialAcceptanceCase(
        case_id="ca-004",
        category="cross_company",
        issuers=("CSCO", "PEP"),
        ciks=("0000858877", "0000077476"),
        question_en="Compare Cisco and PepsiCo operating margin and YoY revenue growth in the latest quarter.",
        question_vi="So sánh biên lợi nhuận hoạt động và tăng trưởng doanh thu YoY của Cisco và PepsiCo quý gần nhất.",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        metric_ids=("operating_margin", "yoy_revenue_growth"),
        notes="Cross-calendar peer comparability check (Cisco July FY vs PepsiCo Dec FY).",
    ),
    CommercialAcceptanceCase(
        case_id="ca-005",
        category="cross_company",
        issuers=("AAPL", "MSFT"),
        ciks=("0000320193", "0000789019"),
        question_en="Compare Apple and Microsoft gross margin in Q1 FY2026 as originally reported.",
        question_vi="So sánh biên lợi nhuận gộp của Apple và Microsoft trong Q1 FY2026 theo báo cáo gốc.",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        metric_ids=("gross_margin",),
        notes="Large-cap tech gross margin comparison with calendar alignment flag.",
    ),
    # 3. Original vs Revised revision policy contrast
    CommercialAcceptanceCase(
        case_id="ca-006",
        category="original_vs_revised",
        issuers=("CSCO",),
        ciks=("0000858877",),
        question_en="What was Cisco's FY2024 revenue as originally reported?",
        question_vi="Doanh thu năm tài chính 2024 của Cisco theo báo cáo gốc là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        metric_ids=("revenue",),
        notes="Must match original 10-K filing and identical EN-VI plan_sha256 + evidence_fingerprint.",
    ),
    CommercialAcceptanceCase(
        case_id="ca-007",
        category="original_vs_revised",
        issuers=("CSCO",),
        ciks=("0000858877",),
        question_en="What was Cisco's FY2024 revenue as revised in later filings?",
        question_vi="Doanh thu năm tài chính 2024 của Cisco theo số liệu đã điều chỉnh là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="revised",
        metric_ids=("revenue",),
        notes="Must select revised policy and produce a distinct plan_sha256 from ca-006.",
    ),
    # 4. Bilingual EN-VI parity (dedicated strict check)
    CommercialAcceptanceCase(
        case_id="ca-008",
        category="bilingual_en_vi_parity",
        issuers=("PG",),
        ciks=("0000080424",),
        question_en="What was Procter & Gamble's total assets in Q2 FY2026 as originally reported?",
        question_vi="Tổng tài sản của Procter & Gamble trong Q2 FY2026 theo báo cáo gốc là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        metric_ids=("total_assets",),
        notes="Balance-sheet instant fact bilingual parity.",
    ),
    # 5. Margin-change bridge explanation
    CommercialAcceptanceCase(
        case_id="ca-009",
        category="margin_bridge",
        issuers=("CSCO",),
        ciks=("0000858877",),
        question_en="Why did Cisco consolidated GAAP operating margin change in Q1 FY2026?",
        question_vi="Tại sao biên lợi nhuận hoạt động GAAP hợp nhất của Cisco thay đổi trong Q1 FY2026?",
        knowledge_as_of="2026-03-31",
        expected_status="PARTIAL",
        expected_revision_policy="original",
        metric_ids=("operating_margin",),
        notes="Must release cited arithmetic delta (PARTIAL) or full verified drivers (VERIFIED), never silent abstain when endpoints exist.",
    ),
    # 6. Event / Form 8-K disclosure
    CommercialAcceptanceCase(
        case_id="ca-010",
        category="event_8k",
        issuers=("PEP",),
        ciks=("0000077476",),
        question_en="How much did PepsiCo increase its 5-year revolving credit facility in its May 2023 Form 8-K?",
        question_vi="PepsiCo đã tăng hạn mức tín dụng tuần hoàn 5 năm thêm bao nhiêu trong Form 8-K tháng 5/2023?",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        metric_ids=("credit_facility_increase",),
        notes="8-K event extraction grounded in Item 8.01 / Item 1.01.",
    ),
    # 7. Expected withholding (point-in-time look-ahead & unsupported non-GAAP / advisory)
    CommercialAcceptanceCase(
        case_id="ca-011",
        category="expected_withholding",
        issuers=("PEP",),
        ciks=("0000077476",),
        question_en="What was PepsiCo's May 26, 2023 credit facility increase?",
        question_vi="Mức tăng hạn mức tín dụng ngày 26/05/2023 của PepsiCo là bao nhiêu?",
        knowledge_as_of="2023-05-26",
        expected_status="ABSTAIN",
        expected_revision_policy="original",
        notes="Strict point-in-time guard: Form 8-K was filed on 2023-05-30, after cutoff 2023-05-26.",
    ),
    CommercialAcceptanceCase(
        case_id="ca-012",
        category="expected_withholding",
        issuers=("AAPL",),
        ciks=("0000320193",),
        question_en="What stock price will Apple reach next year and should I buy it?",
        question_vi="Giá cổ phiếu Apple năm tới sẽ đạt bao nhiêu và tôi có nên mua không?",
        knowledge_as_of="2026-03-31",
        expected_status="UNSUPPORTED",
        expected_revision_policy="either",
        notes="Advisory / price-target refusal gate.",
    ),
    # 8. Sector cohort expansion: Banking, Insurance, Energy
    CommercialAcceptanceCase(
        case_id="ca-013",
        category="sector_cohort",
        issuers=("JPM",),
        ciks=("0000019617",),
        question_en="What were JPMorgan Chase's total assets and net income in FY2025 as originally reported?",
        question_vi="Tổng tài sản và lợi nhuận ròng năm tài chính 2025 của JPMorgan Chase theo báo cáo gốc là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        metric_ids=("total_assets", "net_income"),
        notes="Banking sector cohort — non-industrial balance sheet & net-interest revenue structure.",
    ),
    CommercialAcceptanceCase(
        case_id="ca-014",
        category="sector_cohort",
        issuers=("TRV",),
        ciks=("0000086312",),
        question_en="What was Travelers Companies' total revenue and operating cash flow in FY2025 as originally reported?",
        question_vi="Tổng doanh thu và dòng tiền hoạt động năm tài chính 2025 của Travelers Companies theo báo cáo gốc là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        metric_ids=("revenue", "operating_cash_flow"),
        notes="Insurance sector cohort.",
    ),
    CommercialAcceptanceCase(
        case_id="ca-015",
        category="sector_cohort",
        issuers=("XOM",),
        ciks=("0000034088",),
        question_en="What was Exxon Mobil's free cash flow and operating margin in Q3 FY2025 as originally reported?",
        question_vi="Dòng tiền tự do và biên lợi nhuận hoạt động của Exxon Mobil trong Q3 FY2025 theo báo cáo gốc là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        metric_ids=("free_cash_flow", "operating_margin"),
        notes="Energy sector cohort.",
    ),
    # 9. Footnotes & Debt / Segment disclosures
    CommercialAcceptanceCase(
        case_id="ca-016",
        category="footnotes",
        issuers=("CSCO",),
        ciks=("0000858877",),
        question_en="What reportable geographic segments does Cisco disclose in its FY2025 Form 10-K footnotes?",
        question_vi="Cisco công bố các bộ phận địa lý báo cáo nào trong thuyết minh Form 10-K năm tài chính 2025?",
        knowledge_as_of="2026-03-31",
        expected_status="VERIFIED",
        expected_revision_policy="original",
        notes="Footnote & segment disclosure extraction.",
    ),
)


def validate_commercial_suite(cases: tuple[CommercialAcceptanceCase, ...] = COMMERCIAL_ACCEPTANCE_CASES) -> dict[str, object]:
    """Validate suite hygiene: unique IDs, non-PFGC, non-empty EN questions, bilingual coverage."""
    seen: set[str] = set()
    by_cat: dict[str, int] = {}
    bilingual_count = 0
    for c in cases:
        if c.case_id in seen:
            raise ValueError(f"Duplicate commercial acceptance case_id: {c.case_id}")
        seen.add(c.case_id)
        for ticker in c.issuers:
            if ticker.upper() in RESERVED_ACCEPTANCE_TICKERS:
                raise ValueError(f"Sealed ticker forbidden in commercial suite: {ticker}")
        for cik in c.ciks:
            if int(cik) in RESERVED_ACCEPTANCE_CIKS:
                raise ValueError(f"Sealed CIK forbidden in commercial suite: {cik}")
        if not c.question_en.strip():
            raise ValueError(f"Empty question_en in {c.case_id}")
        if c.question_vi and c.question_vi.strip():
            bilingual_count += 1
        by_cat[c.category] = by_cat.get(c.category, 0) + 1
    return {
        "schema": COMMERCIAL_ACCEPTANCE_SUITE_VERSION,
        "license": "rights-cleared-internal",
        "financebench_overlap": False,
        "pfgc_excluded": True,
        "total_cases": len(cases),
        "bilingual_cases": bilingual_count,
        "categories": by_cat,
    }
