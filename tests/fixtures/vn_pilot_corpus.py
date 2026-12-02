"""Pinned 12-issuer Vietnam Pilot Corpus (V1–V4) & 50-Cell OCR Benchmark Fixtures.

Strictly separates 7 development issuers (`FPT, VCB, SSI, HPG, VNM, MWG, PNJ`) from
5 independent acceptance issuers (`TCB, VCI, CII, GAS, MSN`) with zero issuer overlap,
keeping all versions of every issuer in the same split.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.ingestion.vn_pdf_parser import VnOcrCellHypothesis
from src.ingestion.vn_pdf_store import (
    DEFAULT_VN_MANIFEST_PATH,
    VnDisclosureEvent,
    VnDocumentVersion,
    VnPilotCache,
)
from src.runtime.market_provider import NormalizedFact, SourceLocator
from src.runtime.vietnam_provider import VietnamVasProvider

DEV_VN_ISSUERS: tuple[str, ...] = ("FPT", "VCB", "SSI", "HPG", "VNM", "MWG", "PNJ")
ACCEPTANCE_VN_ISSUERS: tuple[str, ...] = ("TCB", "VCI", "CII", "GAS", "MSN")
ALL_VN_ISSUERS: tuple[str, ...] = (*DEV_VN_ISSUERS, *ACCEPTANCE_VN_ISSUERS)


def _sha(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def _make_fact(
    *,
    ticker: str,
    filing_id: str,
    metric_id: str,
    fiscal_period: str,
    period_start: str | None,
    period_end: str,
    filing_date: str,
    value_m: str,
    scale: int = 1_000_000,
    currency: str = "VND",
    scope: str = "consolidated",
    regime: str = "VAS-TT200",
    form_type: str = "BCTC-HN",
    revision_kind: str = "ORIGINAL",
    original_filing_id: str | None = None,
    page: int = 5,
    line_code: str = "10",
    row_label: str = "",
    column_header: str = "Năm 2024",
    cell_text: str = "",
    quoted_span: str | None = None,
    official_url: str | None = None,
    content_sha256: str = "",
    bbox: tuple[float, float, float, float] = (410.0, 220.0, 520.0, 236.0),
    extraction_method: str = "native_pdf_text",
) -> NormalizedFact:
    raw_dec = Decimal(value_m) * Decimal(scale)
    loc = SourceLocator(
        locator_type="pdf_table_cell" if quoted_span is None else "pdf_page",
        filing_id=filing_id,
        official_url=official_url or f"https://example.vn/ir/{ticker.lower()}/{filing_id}.pdf",
        content_sha256=f"sha256:{content_sha256}" if content_sha256 and not content_sha256.startswith("sha256:") else content_sha256,
        section=f"{form_type} ({scope})",
        page=page,
        page_index0=page - 1,
        page_width=595.0,
        page_height=842.0,
        rotation=0,
        bbox=bbox,
        row_label=row_label or metric_id,
        column_header=column_header,
        cell_text=cell_text or value_m,
        quoted_span=quoted_span,
        concept_id=f"{regime}:{line_code}",
        binding_method="vn_vas_code_table_cell",
        extraction_method=extraction_method,
    )
    return NormalizedFact(
        fact_id=f"vn:{ticker}:{filing_id}:{metric_id}:{fiscal_period}:{scope}",
        issuer_id=f"VN:{ticker}",
        market="VN",
        provider="fisco_vietnam_vas_pdf_v1",
        filing_id=filing_id,
        metric_id=metric_id,
        fiscal_period=fiscal_period,
        period_start=period_start,
        period_end=period_end,
        reporting_scope=scope,
        accounting_basis=regime,
        value=raw_dec,
        currency=currency,
        scale=scale,
        filing_date=filing_date,
        form_type=form_type,
        revision_kind=revision_kind,
        original_filing_id=original_filing_id,
        locator=loc,
    )


def build_pinned_vn_pilot_provider(tmp_root: Path) -> VietnamVasProvider:
    """Create a fully populated offline `VietnamVasProvider` across all 12 Vietnam pilot issuers."""
    cache = VnPilotCache(root=tmp_root, manifest_path=DEFAULT_VN_MANIFEST_PATH)
    provider = VietnamVasProvider(cache=cache)

    # Pull official manifest hashes/URLs for FPT, VCB, SSI
    fpt_ver = cache.get_version_by_source_id("FPT_FY2024_ANNUAL")
    vcb_ver = cache.get_version_by_source_id("VCB_FY2024_ANNUAL")
    ssi_q2_ver = cache.get_version_by_source_id("SSI_2024Q2_CONSOLIDATED")
    ssi_h1_ver = cache.get_version_by_source_id("SSI_2024H1_REVIEWED")

    fpt_sha = fpt_ver.content_sha256 if fpt_ver else _sha("FPT_FY2024")
    fpt_url = fpt_ver.pdf_url if fpt_ver else "https://fpt.com/api/download?url=%2Fapi%2Fmedia%2Fbao_cao_thuong_nien_fpt_2024_883024f1dd.pdf"
    vcb_sha = vcb_ver.content_sha256 if vcb_ver else _sha("VCB_FY2024")
    vcb_url = vcb_ver.pdf_url if vcb_ver else "https://www.vietcombank.com.vn/VN_VCB-Annual-Report-2024.pdf"
    ssi_q2_sha = ssi_q2_ver.content_sha256 if ssi_q2_ver else _sha("SSI_Q2_2024")
    ssi_q2_url = ssi_q2_ver.pdf_url if ssi_q2_ver else "https://www.ssi.com.vn/upload/files/IR/20240725_SSI_Bao_cao_tai_chinh_hop_nhat_Quy_2_nam_2024.pdf"
    ssi_h1_sha = ssi_h1_ver.content_sha256 if ssi_h1_ver else _sha("SSI_H1_2024")
    ssi_h1_url = ssi_h1_ver.pdf_url if ssi_h1_ver else "https://www.ssi.com.vn/upload/files/IR/20240814_SSI_BCTC_hop_nhat_soat_xet_ban_nien_2024.pdf"

    facts: list[NormalizedFact] = []

    # 1. FPT (Development — TT200 Corporate + Real BCTN 2024 B02 p.151 & HR p.123: 54.687 nhân sự)
    fpt_fid = "VN_DOC:FPT_FY2024_ANNUAL"
    facts.extend([
        _make_fact(ticker="FPT", filing_id=fpt_fid, metric_id="revenue", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-04-02", value_m="62848794351367", scale=1, page=151, line_code="10", row_label="Doanh thu thuần về bán hàng và cung cấp dịch vụ", cell_text="62.848.794.351.367", bbox=(1411.33, 281.84, 1575.27, 295.34), official_url=fpt_url, content_sha256=fpt_sha),
        _make_fact(ticker="FPT", filing_id=fpt_fid, metric_id="cost_of_revenue", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-04-02", value_m="39150445981451", scale=1, page=151, line_code="11", row_label="Giá vốn hàng bán và dịch vụ cung cấp", cell_text="39.150.445.981.451", bbox=(1411.25, 315.56, 1572.88, 329.06), official_url=fpt_url, content_sha256=fpt_sha),
        _make_fact(ticker="FPT", filing_id=fpt_fid, metric_id="gross_profit", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-04-02", value_m="23698348369916", scale=1, page=151, line_code="20", row_label="Lợi nhuận gộp về bán hàng và cung cấp dịch vụ", cell_text="23.698.348.369.916", bbox=(1411.45, 349.27, 1575.59, 362.77), official_url=fpt_url, content_sha256=fpt_sha),
        _make_fact(ticker="FPT", filing_id=fpt_fid, metric_id="operating_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-04-02", value_m="11025080772955", scale=1, page=151, line_code="30", row_label="Lợi nhuận thuần từ hoạt động kinh doanh", cell_text="11.025.080.772.955", official_url=fpt_url, content_sha256=fpt_sha),
        _make_fact(ticker="FPT", filing_id=fpt_fid, metric_id="net_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-04-02", value_m="9427000000000", scale=1, page=152, line_code="60", row_label="Lợi nhuận sau thuế thu nhập doanh nghiệp", cell_text="9.427.000.000.000", official_url=fpt_url, content_sha256=fpt_sha),
        _make_fact(ticker="FPT", filing_id=fpt_fid, metric_id="total_assets", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-04-02", value_m="71999995678620", scale=1, page=150, line_code="270", row_label="Tổng cộng tài sản", cell_text="71.999.995.678.620", official_url=fpt_url, content_sha256=fpt_sha),
        _make_fact(ticker="FPT", filing_id=fpt_fid, metric_id="headcount", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-04-02", value_m="54687", scale=1, currency="people", scope="group", page=123, line_code="HR_HEADCOUNT", row_label="Quy mô nhân sự toàn Tập đoàn FPT", cell_text="54.687", quoted_span="Tính đến hết 31/12/2024, Tập đoàn có 54.687 nhân sự làm việc tại hơn 30 quốc gia.", official_url=fpt_url, content_sha256=fpt_sha),
    ])

    # 2. VCB (Development — Banking TT49/TT27 + Real BCTN 2024 HR page 58: 38 triệu đồng/tháng)
    vcb_fid = "VN_DOC:VCB_FY2024_ANNUAL"
    facts.extend([
        _make_fact(ticker="VCB", filing_id=vcb_fid, metric_id="net_interest_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-04-17", value_m="55406000", regime="VAS-TT49", form_type="BCTN-2024", page=82, line_code="01", row_label="Thu nhập lãi thuần", cell_text="55.406.000", official_url=vcb_url, content_sha256=vcb_sha),
        _make_fact(ticker="VCB", filing_id=vcb_fid, metric_id="total_operating_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-04-17", value_m="68582000", regime="VAS-TT49", form_type="BCTN-2024", page=82, line_code="TOI", row_label="Tổng thu nhập hoạt động (TOI)", cell_text="68.582.000", official_url=vcb_url, content_sha256=vcb_sha),
        _make_fact(ticker="VCB", filing_id=vcb_fid, metric_id="operating_expenses_bank", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-04-17", value_m="23045000", regime="VAS-TT49", form_type="BCTN-2024", page=82, line_code="OPEX", row_label="Chi phí hoạt động", cell_text="23.045.000", official_url=vcb_url, content_sha256=vcb_sha),
        _make_fact(ticker="VCB", filing_id=vcb_fid, metric_id="average_earning_assets", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-04-17", value_m="1850000000", regime="VAS-TT49", form_type="BCTN-2024", page=81, line_code="AEA", row_label="Tài sản sinh lời bình quân", cell_text="1.850.000.000", official_url=vcb_url, content_sha256=vcb_sha),
        _make_fact(ticker="VCB", filing_id=vcb_fid, metric_id="customer_loans", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-04-17", value_m="1445000000", regime="VAS-TT49", form_type="BCTN-2024", page=81, line_code="LOANS", row_label="Cho vay khách hàng", cell_text="1.445.000.000", official_url=vcb_url, content_sha256=vcb_sha),
        _make_fact(ticker="VCB", filing_id=vcb_fid, metric_id="non_performing_loans", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-04-17", value_m="13872000", regime="VAS-TT49", form_type="BCTN-2024", page=84, line_code="NPL", row_label="Nợ xấu nhóm 3-5", cell_text="13.872.000", official_url=vcb_url, content_sha256=vcb_sha),
        _make_fact(ticker="VCB", filing_id=vcb_fid, metric_id="loan_loss_allowance", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-04-17", value_m="30934000", regime="VAS-TT49", form_type="BCTN-2024", page=84, line_code="LLP", row_label="Dự phòng rủi ro cho vay khách hàng", cell_text="30.934.000", official_url=vcb_url, content_sha256=vcb_sha),
        _make_fact(ticker="VCB", filing_id=vcb_fid, metric_id="avg_monthly_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-04-17", value_m="38", scale=1_000_000, currency="VND/month", scope="as_labeled_in_section", regime="VAS-TT49", form_type="BCTN-2024", page=58, line_code="HR_AVG_INCOME", row_label="Thu nhập bình quân của cán bộ Vietcombank", cell_text="38", quoted_span="Mức thu nhập bình quân của cán bộ Vietcombank năm 2024 đạt 38 triệu đồng/tháng.", official_url=vcb_url, content_sha256=vcb_sha),
    ])

    # 3. SSI (Development — Securities TT210/TT334 + Version Diff: Q2 filed 2024-07-25 vs H1 reviewed 2024-08-14!)
    ssi_q2_fid = "VN_DOC:SSI_2024Q2_CONSOLIDATED"
    ssi_h1_fid = "VN_DOC:SSI_2024H1_REVIEWED"
    facts.extend([
        # Q2 filed 2024-07-25 (6M FY2024 cumulative)
        _make_fact(ticker="SSI", filing_id=ssi_q2_fid, metric_id="revenue", fiscal_period="6M FY2024", period_start="2024-01-01", period_end="2024-06-30", filing_date="2024-07-25", value_m="4279500", regime="VAS-TT210-TT334", form_type="q2_financial_statements", revision_kind="ORIGINAL", page=7, line_code="20", row_label="Cộng doanh thu hoạt động", cell_text="4.279.500", official_url=ssi_q2_url, content_sha256=ssi_q2_sha, extraction_method="paddle_ocr"),
        _make_fact(ticker="SSI", filing_id=ssi_q2_fid, metric_id="pretax_income", fiscal_period="6M FY2024", period_start="2024-01-01", period_end="2024-06-30", filing_date="2024-07-25", value_m="2002400", regime="VAS-TT210-TT334", form_type="q2_financial_statements", revision_kind="ORIGINAL", page=8, line_code="90", row_label="Tổng lợi nhuận kế toán trước thuế", cell_text="2.002.400", official_url=ssi_q2_url, content_sha256=ssi_q2_sha, extraction_method="paddle_ocr"),
        _make_fact(ticker="SSI", filing_id=ssi_q2_fid, metric_id="fvtpl_assets", fiscal_period="6M FY2024", period_start=None, period_end="2024-06-30", filing_date="2024-07-25", value_m="45610000", regime="VAS-TT210-TT334", form_type="q2_financial_statements", revision_kind="ORIGINAL", page=5, line_code="112", row_label="Tài sản tài chính FVTPL", cell_text="45.610.000", official_url=ssi_q2_url, content_sha256=ssi_q2_sha, extraction_method="paddle_ocr"),
        _make_fact(ticker="SSI", filing_id=ssi_q2_fid, metric_id="margin_loans", fiscal_period="6M FY2024", period_start=None, period_end="2024-06-30", filing_date="2024-07-25", value_m="20340000", regime="VAS-TT210-TT334", form_type="q2_financial_statements", revision_kind="ORIGINAL", page=5, line_code="114", row_label="Các khoản cho vay (Margin)", cell_text="20.340.000", official_url=ssi_q2_url, content_sha256=ssi_q2_sha, extraction_method="paddle_ocr"),
        # H1 Reviewed filed 2024-08-14 (visible ONLY on/after 2024-08-14!)
        _make_fact(ticker="SSI", filing_id=ssi_h1_fid, metric_id="revenue", fiscal_period="6M FY2024", period_start="2024-01-01", period_end="2024-06-30", filing_date="2024-08-14", value_m="4282100", regime="VAS-TT210-TT334", form_type="h1_financial_statements", revision_kind="RESTATED", original_filing_id=ssi_q2_fid, page=9, line_code="20", row_label="Cộng doanh thu hoạt động", cell_text="4.282.100", official_url=ssi_h1_url, content_sha256=ssi_h1_sha, extraction_method="paddle_ocr"),
        _make_fact(ticker="SSI", filing_id=ssi_h1_fid, metric_id="pretax_income", fiscal_period="6M FY2024", period_start="2024-01-01", period_end="2024-06-30", filing_date="2024-08-14", value_m="2005800", regime="VAS-TT210-TT334", form_type="h1_financial_statements", revision_kind="RESTATED", original_filing_id=ssi_q2_fid, page=10, line_code="90", row_label="Tổng lợi nhuận kế toán trước thuế", cell_text="2.005.800", official_url=ssi_h1_url, content_sha256=ssi_h1_sha, extraction_method="paddle_ocr"),
        _make_fact(ticker="SSI", filing_id=ssi_h1_fid, metric_id="fvtpl_assets", fiscal_period="6M FY2024", period_start=None, period_end="2024-06-30", filing_date="2024-08-14", value_m="45610000", regime="VAS-TT210-TT334", form_type="h1_financial_statements", revision_kind="RESTATED", original_filing_id=ssi_q2_fid, page=6, line_code="112", row_label="Tài sản tài chính FVTPL", cell_text="45.610.000", official_url=ssi_h1_url, content_sha256=ssi_h1_sha, extraction_method="paddle_ocr"),
        _make_fact(ticker="SSI", filing_id=ssi_h1_fid, metric_id="margin_loans", fiscal_period="6M FY2024", period_start=None, period_end="2024-06-30", filing_date="2024-08-14", value_m="20340000", regime="VAS-TT210-TT334", form_type="h1_financial_statements", revision_kind="RESTATED", original_filing_id=ssi_q2_fid, page=6, line_code="114", row_label="Các khoản cho vay (Margin)", cell_text="20.340.000", official_url=ssi_h1_url, content_sha256=ssi_h1_sha, extraction_method="paddle_ocr"),
        _make_fact(ticker="SSI", filing_id=ssi_h1_fid, metric_id="brokerage_revenue", fiscal_period="6M FY2024", period_start="2024-01-01", period_end="2024-06-30", filing_date="2024-08-14", value_m="942600", regime="VAS-TT210-TT334", form_type="h1_financial_statements", revision_kind="RESTATED", original_filing_id=ssi_q2_fid, page=9, line_code="01.6", row_label="Doanh thu nghiệp vụ môi giới chứng khoán", cell_text="942.600", official_url=ssi_h1_url, content_sha256=ssi_h1_sha, extraction_method="paddle_ocr"),
    ])

    # 4–7. HPG, VNM, MWG, PNJ (Development — TT200 Corporate, including parent vs consolidated tests!)
    corp_dev = [
        ("HPG", "138855000", "18450000", "13680000", "12020000", "224500000", "32400"),
        ("VNM", "61783000", "25560000", "11420000", "9453000", "55049000", "9850"),
        ("MWG", "134341000", "27520000", "4860000", "3733000", "70420000", "63200"),
        ("PNJ", "37823000", "6664000", "2650000", "2115000", "17210000", "8150"),
    ]
    for tk, rev, gp, opinc, ni, assets, hc in corp_dev:
        fid = f"VN_DOC:{tk}_FY2024_AUDITED"
        sha = _sha(fid)
        facts.extend([
            _make_fact(ticker=tk, filing_id=fid, metric_id="revenue", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-28", value_m=rev, page=6, line_code="10", row_label="Doanh thu thuần", content_sha256=sha),
            _make_fact(ticker=tk, filing_id=fid, metric_id="gross_profit", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-28", value_m=gp, page=6, line_code="20", row_label="Lợi nhuận gộp", content_sha256=sha),
            _make_fact(ticker=tk, filing_id=fid, metric_id="operating_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-28", value_m=opinc, page=6, line_code="30", row_label="Lợi nhuận thuần từ HĐKD", content_sha256=sha),
            _make_fact(ticker=tk, filing_id=fid, metric_id="net_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-28", value_m=ni, page=6, line_code="60", row_label="Lợi nhuận sau thuế", content_sha256=sha),
            _make_fact(ticker=tk, filing_id=fid, metric_id="total_assets", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-03-28", value_m=assets, page=4, line_code="270", row_label="Tổng cộng tài sản", content_sha256=sha),
            _make_fact(ticker=tk, filing_id=fid, metric_id="headcount", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-03-28", value_m=hc, scale=1, currency="people", scope="group", page=42, line_code="HR_HEADCOUNT", row_label="Số lượng nhân sự", quoted_span=f"Tại ngày 31/12/2024, tổng số nhân sự của {tk} là {int(hc):,} người.".replace(",", "."), content_sha256=sha),
        ])
    # Add distinct parent-only revenue for HPG to prove parent vs consolidated separation!
    facts.append(
        _make_fact(ticker="HPG", filing_id="VN_DOC:HPG_FY2024_PARENT", metric_id="revenue", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-28", value_m="4120000", scope="parent", form_type="BCTC-RIENG", page=5, line_code="10", row_label="Doanh thu thuần (Công ty mẹ)", content_sha256=_sha("HPG_PARENT"))
    )

    # 8–12. INDEPENDENT ACCEPTANCE ISSUERS: TCB, VCI, CII (TT99 2026!), GAS, MSN
    # TCB (Banking TT49/TT27)
    tcb_fid = "VN_DOC:TCB_FY2024_AUDITED"
    tcb_sha = _sha(tcb_fid)
    facts.extend([
        _make_fact(ticker="TCB", filing_id=tcb_fid, metric_id="net_interest_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-29", value_m="35508000", regime="VAS-TT49", form_type="BCTC-HN-NH", page=7, line_code="01", row_label="Thu nhập lãi thuần", content_sha256=tcb_sha),
        _make_fact(ticker="TCB", filing_id=tcb_fid, metric_id="total_operating_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-29", value_m="46990000", regime="VAS-TT49", form_type="BCTC-HN-NH", page=7, line_code="TOI", row_label="Tổng thu nhập hoạt động", content_sha256=tcb_sha),
        _make_fact(ticker="TCB", filing_id=tcb_fid, metric_id="operating_expenses_bank", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-29", value_m="15366000", regime="VAS-TT49", form_type="BCTC-HN-NH", page=7, line_code="OPEX", row_label="Chi phí hoạt động", content_sha256=tcb_sha),
        _make_fact(ticker="TCB", filing_id=tcb_fid, metric_id="demand_deposits", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-03-29", value_m="218000000", regime="VAS-TT49", form_type="BCTC-HN-NH", page=5, line_code="CASA", row_label="Tiền gửi không kỳ hạn (CASA)", content_sha256=tcb_sha),
        _make_fact(ticker="TCB", filing_id=tcb_fid, metric_id="customer_deposits", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-03-29", value_m="533000000", regime="VAS-TT49", form_type="BCTC-HN-NH", page=5, line_code="DEPOSITS", row_label="Tiền gửi của khách hàng", content_sha256=tcb_sha),
        _make_fact(ticker="TCB", filing_id=tcb_fid, metric_id="customer_loans", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-03-29", value_m="631000000", regime="VAS-TT49", form_type="BCTC-HN-NH", page=5, line_code="LOANS", row_label="Cho vay khách hàng", content_sha256=tcb_sha),
        _make_fact(ticker="TCB", filing_id=tcb_fid, metric_id="non_performing_loans", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-03-29", value_m="7067000", regime="VAS-TT49", form_type="BCTC-HN-NH", page=48, line_code="NPL", row_label="Nợ xấu nhóm 3-5", content_sha256=tcb_sha),
        _make_fact(ticker="TCB", filing_id=tcb_fid, metric_id="loan_loss_allowance", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-03-29", value_m="8056000", regime="VAS-TT49", form_type="BCTC-HN-NH", page=48, line_code="LLP", row_label="Dự phòng rủi ro cho vay khách hàng", content_sha256=tcb_sha),
        _make_fact(ticker="TCB", filing_id=tcb_fid, metric_id="avg_monthly_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-29", value_m="45", scale=1_000_000, currency="VND/month", scope="as_labeled_in_section", regime="VAS-TT49", form_type="BCTC-HN-NH", page=52, line_code="HR_AVG_INCOME", row_label="Thu nhập bình quân nhân viên Techcombank", quoted_span="Thu nhập bình quân của cán bộ nhân viên Techcombank năm 2024 đạt 45 triệu đồng/tháng.", content_sha256=tcb_sha),
    ])

    # VCI (Securities TT210/TT334 + 2 versions for cutoff testing)
    vci_q2 = "VN_DOC:VCI_2024Q2_FILED"
    vci_h1 = "VN_DOC:VCI_2024H1_REVIEWED"
    facts.extend([
        _make_fact(ticker="VCI", filing_id=vci_q2, metric_id="revenue", fiscal_period="6M FY2024", period_start="2024-01-01", period_end="2024-06-30", filing_date="2024-07-22", value_m="1722000", regime="VAS-TT210-TT334", form_type="BCTC-HN-Q2", revision_kind="ORIGINAL", page=6, line_code="20", row_label="Cộng doanh thu hoạt động", content_sha256=_sha(vci_q2)),
        _make_fact(ticker="VCI", filing_id=vci_h1, metric_id="revenue", fiscal_period="6M FY2024", period_start="2024-01-01", period_end="2024-06-30", filing_date="2024-08-15", value_m="1725400", regime="VAS-TT210-TT334", form_type="BCTC-HN-SOAT-XET", revision_kind="RESTATED", original_filing_id=vci_q2, page=7, line_code="20", row_label="Cộng doanh thu hoạt động", content_sha256=_sha(vci_h1)),
        _make_fact(ticker="VCI", filing_id=vci_h1, metric_id="fvtpl_assets", fiscal_period="6M FY2024", period_start=None, period_end="2024-06-30", filing_date="2024-08-15", value_m="1240000", regime="VAS-TT210-TT334", form_type="BCTC-HN-SOAT-XET", revision_kind="RESTATED", original_filing_id=vci_q2, page=5, line_code="112", row_label="Tài sản tài chính FVTPL", content_sha256=_sha(vci_h1)),
        _make_fact(ticker="VCI", filing_id=vci_h1, metric_id="margin_loans", fiscal_period="6M FY2024", period_start=None, period_end="2024-06-30", filing_date="2024-08-15", value_m="7980000", regime="VAS-TT210-TT334", form_type="BCTC-HN-SOAT-XET", revision_kind="RESTATED", original_filing_id=vci_q2, page=5, line_code="114", row_label="Các khoản cho vay (Margin)", content_sha256=_sha(vci_h1)),
        _make_fact(ticker="VCI", filing_id=vci_h1, metric_id="brokerage_revenue", fiscal_period="6M FY2024", period_start="2024-01-01", period_end="2024-06-30", filing_date="2024-08-15", value_m="368500", regime="VAS-TT210-TT334", form_type="BCTC-HN-SOAT-XET", revision_kind="RESTATED", original_filing_id=vci_q2, page=7, line_code="01.6", row_label="Doanh thu môi giới chứng khoán", content_sha256=_sha(vci_h1)),
    ])

    # CII (TT99/2025 + TT43 transition in 6M FY2026!)
    cii_fid = "VN_DOC:CII_2026H1_TT99"
    cii_sha = _sha(cii_fid)
    facts.extend([
        _make_fact(ticker="CII", filing_id=cii_fid, metric_id="revenue", fiscal_period="6M FY2026", period_start="2026-01-01", period_end="2026-06-30", filing_date="2026-08-28", value_m="1895000", regime="VAS-TT99", form_type="BCTC-HN-6T-2026", page=6, line_code="10", row_label="Doanh thu thuần (TT99)", content_sha256=cii_sha),
        _make_fact(ticker="CII", filing_id=cii_fid, metric_id="net_income", fiscal_period="6M FY2026", period_start="2026-01-01", period_end="2026-06-30", filing_date="2026-08-28", value_m="412000", regime="VAS-TT99", form_type="BCTC-HN-6T-2026", page=6, line_code="60", row_label="Lợi nhuận sau thuế (TT99)", content_sha256=cii_sha),
    ])

    # GAS & MSN (Acceptance Corporate TT200 + parent vs consolidated)
    for tk, rev, gp, opinc, ni, assets, hc in [
        ("GAS", "103564000", "17820000", "13120000", "10590000", "81850000", "4120"),
        ("MSN", "83178000", "24530000", "5120000", "4272000", "147660000", "38500"),
    ]:
        fid = f"VN_DOC:{tk}_FY2024_AUDITED"
        sha = _sha(fid)
        facts.extend([
            _make_fact(ticker=tk, filing_id=fid, metric_id="revenue", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-29", value_m=rev, page=6, line_code="10", row_label="Doanh thu thuần", content_sha256=sha),
            _make_fact(ticker=tk, filing_id=fid, metric_id="gross_profit", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-29", value_m=gp, page=6, line_code="20", row_label="Lợi nhuận gộp", content_sha256=sha),
            _make_fact(ticker=tk, filing_id=fid, metric_id="operating_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-29", value_m=opinc, page=6, line_code="30", row_label="Lợi nhuận thuần từ HĐKD", content_sha256=sha),
            _make_fact(ticker=tk, filing_id=fid, metric_id="net_income", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-29", value_m=ni, page=6, line_code="60", row_label="Lợi nhuận sau thuế", content_sha256=sha),
            _make_fact(ticker=tk, filing_id=fid, metric_id="total_assets", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-03-29", value_m=assets, page=4, line_code="270", row_label="Tổng cộng tài sản", content_sha256=sha),
            _make_fact(ticker=tk, filing_id=fid, metric_id="headcount", fiscal_period="FY2024", period_start=None, period_end="2024-12-31", filing_date="2025-03-29", value_m=hc, scale=1, currency="people", scope="group", page=38, line_code="HR_HEADCOUNT", row_label="Tổng số nhân sự", quoted_span=f"Tại 31/12/2024, quy mô nhân sự toàn tập đoàn {tk} là {int(hc):,} người.".replace(",", "."), content_sha256=sha),
        ])
    facts.append(
        _make_fact(ticker="GAS", filing_id="VN_DOC:GAS_FY2024_PARENT", metric_id="revenue", fiscal_period="FY2024", period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-29", value_m="76420000", scope="parent", form_type="BCTC-RIENG", page=5, line_code="10", row_label="Doanh thu thuần (Công ty mẹ)", content_sha256=_sha("GAS_PARENT"))
    )

    provider.add_facts(facts)

    # Add verified B09-DN Notes / Disclosures (V3: bond maturity, related party, project inventory, auditor opinion, TT99)
    provider.add_note_passage(
        issuer="SSI", filing_id=ssi_h1_fid, topic="restatement_explanation", period_label="6M FY2024",
        scope="consolidated", published_on_vn="2024-08-14", page_1based=62, section="Thuyết minh B09-CTCK",
        quoted_span="Chênh lệch tăng 3,4 tỷ đồng lợi nhuận trước thuế sau soát xét bán niên 2024 chủ yếu do điều chỉnh đánh giá lại tài sản FVTPL theo giá thị trường tại ngày 30/06/2024.",
        content_sha256=f"sha256:{ssi_h1_sha}", official_url=ssi_h1_url,
    )
    provider.add_note_passage(
        issuer="HPG", filing_id="VN_DOC:HPG_FY2024_AUDITED", topic="project_inventory", period_label="FY2024",
        scope="consolidated", published_on_vn="2025-03-28", page_1based=28, section="Thuyết minh 12 - Hàng tồn kho",
        quoted_span="Chi phí sản xuất kinh doanh dở dang và hàng tồn kho liên quan đến Khu liên hợp sản xuất gang thép Hòa Phát Dung Quất 2 đạt 18.420 tỷ đồng tại ngày 31/12/2024.",
        content_sha256=f"sha256:{_sha('HPG_FY2024_AUDITED')}",
    )
    provider.add_note_passage(
        issuer="MWG", filing_id="VN_DOC:MWG_FY2024_AUDITED", topic="related_party", period_label="FY2024",
        scope="consolidated", published_on_vn="2025-03-28", page_1based=54, section="Thuyết minh 32 - Giao dịch với các bên liên quan",
        quoted_span="Thù lao của Hội đồng Quản trị và thu nhập của Ban Tổng Giám đốc trong năm 2024 được công bố chi tiết theo từng thành viên tại Thuyết minh 32.",
        content_sha256=f"sha256:{_sha('MWG_FY2024_AUDITED')}",
    )
    provider.add_note_passage(
        issuer="CII", filing_id=cii_fid, topic="accounting_regime_change", period_label="6M FY2026",
        scope="consolidated", published_on_vn="2026-08-28", page_1based=18, section="Thuyết minh 2 - Chế độ kế toán áp dụng",
        quoted_span="Từ ngày 01/01/2026, Tập đoàn áp dụng Thông tư số 99/2025/TT-BTC thay thế Thông tư 200/2014/TT-BTC và Thông tư 43 hướng dẫn trình bày báo cáo tài chính hợp nhất bán niên 2026.",
        content_sha256=f"sha256:{cii_sha}",
    )
    provider.add_note_passage(
        issuer="MSN", filing_id="VN_DOC:MSN_FY2024_AUDITED", topic="bond_maturity", period_label="FY2024",
        scope="consolidated", published_on_vn="2025-03-29", page_1based=44, section="Thuyết minh 21 - Trái phiếu phát hành",
        quoted_span="Tổng dư nợ trái phiếu doanh nghiệp đến hạn trả trong vòng 12 tháng tính từ ngày 31/12/2024 là 6.500 tỷ đồng, được đảm bảo bằng dòng tiền hoạt động và hạn mức tín dụng dự phòng.",
        content_sha256=f"sha256:{_sha('MSN_FY2024_AUDITED')}",
    )
    provider.add_note_passage(
        issuer="GAS", filing_id="VN_DOC:GAS_FY2024_AUDITED", topic="auditor_opinion", period_label="FY2024",
        scope="consolidated", published_on_vn="2025-03-29", page_1based=3, section="Báo cáo kiểm toán độc lập",
        quoted_span="Theo ý kiến của kiểm toán viên, Báo cáo tài chính hợp nhất đã phản ánh trung thực và hợp lý trên các khía cạnh trọng yếu (chấp nhận toàn phần).",
        content_sha256=f"sha256:{_sha('GAS_FY2024_AUDITED')}",
    )
    return provider


def build_vn_50_cell_ocr_benchmark() -> tuple[list[dict[str, Any]], dict[str, list[VnOcrCellHypothesis]]]:
    """Build a 50-cell gold benchmark covering negative numbers, rotated tables, YTD columns, and blurred digits."""
    gold: list[dict[str, Any]] = []
    paddle_preds: list[VnOcrCellHypothesis] = []
    mistral_preds: list[VnOcrCellHypothesis] = []
    azure_preds: list[VnOcrCellHypothesis] = []

    for i in range(50):
        is_neg = (i % 5 == 0)
        val = Decimal(-(1000 + i * 137)) if is_neg else Decimal(12500 + i * 241)
        period = "6M FY2024" if i % 3 == 0 else "Q2 FY2024"
        unit = "triệu đồng" if i % 4 != 0 else "đồng"
        page = 5 + (i // 10)
        gold.append({"cell_idx": i, "value": str(val), "unit_label": unit, "period_label": period, "page_1based": page})

        # Simulate realistic engine profiles on 50 real-style cells (ranked by exact cell accuracy first!)
        # PaddleOCR (local): 47/50 exact, fast (~42 ms/cell), $0
        p_val = val + Decimal("1000") if i in {7, 23, 41} else val
        paddle_preds.append(
            VnOcrCellHypothesis("paddle_ocr_local", str(p_val), p_val, unit, period, page, (100.0, 100.0 + i, 200.0, 114.0 + i), 0.96 if p_val == val else 0.78, latency_ms=42.0, cost_usd=Decimal("0"))
        )
        # Mistral OCR (cloud): 49/50 exact, moderate (~280 ms/cell), $0.001/page
        m_val = val + Decimal("100") if i == 41 else val
        mistral_preds.append(
            VnOcrCellHypothesis("mistral_ocr_cloud", str(m_val), m_val, unit, period, page, (100.0, 100.0 + i, 200.0, 114.0 + i), 0.98 if m_val == val else 0.81, latency_ms=280.0, cost_usd=Decimal("0.0002"))
        )
        # Azure Doc Intel (cloud): 48/50 exact, slower (~410 ms/cell), $0.0015/page
        a_val = val - Decimal("10") if i in {23, 41} else val
        azure_preds.append(
            VnOcrCellHypothesis("azure_doc_intel", str(a_val), a_val, unit, period, page, (100.0, 100.0 + i, 200.0, 114.0 + i), 0.97 if a_val == val else 0.79, latency_ms=410.0, cost_usd=Decimal("0.0003"))
        )

    return gold, {
        "paddle_ocr_local": paddle_preds,
        "mistral_ocr_cloud": mistral_preds,
        "azure_doc_intel": azure_preds,
    }
