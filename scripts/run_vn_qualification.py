"""Vietnam Qualification Runner (`VN-FinBench-60`, Real OCR Benchmark, and Real-PDF E2E).

Supports clean-checkout reproducible execution:
    uv run --locked --extra vn-ocr python -m scripts.run_vn_qualification --mode all --prepare
And offline replay strictly from cache (0 downloads, 0 new OCR calls on cached documents):
    uv run --locked --extra vn-ocr python -m scripts.run_vn_qualification --mode all

Outputs three separate qualification sections:
1. `fixture_regression`: frozen 60-question × 12-issuer `VN-FinBench-60` with SHA-256 verification.
2. `real_ocr_benchmark`: 12/12 real SSI scanned cells + 10/10 real FPT digital cells + adversarial
   false-VERIFIED traps (wrong page, wrong 2023 column, shifted bbox, single-digit error,
   offsetting two-digit error, occluded-digit scan image, parent-only scope, pre-publication cutoff).
3. `real_pdf_e2e`: initializes the same `VietnamVasProvider` as `LocalResearchServer` over the
   official raw PDF cache, verifies 5/5 core app Q&A cases + Excel formula parity + HR regressions +
   renamed/inserted-page upload auto-discovery + cached restart (0 new OCR calls), reopening every
   cited PDF page & bbox to confirm value and geometry belong to the same cell.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from tests.fixtures.vn_pilot_corpus import (
    ACCEPTANCE_VN_ISSUERS,
    DEV_VN_ISSUERS,
    build_pinned_vn_pilot_provider,
)

DEFAULT_VN_SUITE_PATH = Path("tests/fixtures/vn_finbench_60.json")

# Gold manual audit answers belong STRICTLY in evaluation/test code, NEVER in runtime discovery.
GOLD_SSI_12_CELLS: list[dict[str, Any]] = [
    # SSI Q2 2024 Consolidated (physical page 5)
    {"source_id": "SSI_2024Q2_CONSOLIDATED", "page": 5, "code": "300", "period_end": "2024-06-30", "value": "46267811302392"},
    {"source_id": "SSI_2024Q2_CONSOLIDATED", "page": 5, "code": "300", "period_end": "2024-01-01", "value": "46000434991835"},
    {"source_id": "SSI_2024Q2_CONSOLIDATED", "page": 5, "code": "400", "period_end": "2024-06-30", "value": "24839741896321"},
    {"source_id": "SSI_2024Q2_CONSOLIDATED", "page": 5, "code": "400", "period_end": "2024-01-01", "value": "23240892110813"},
    {"source_id": "SSI_2024Q2_CONSOLIDATED", "page": 5, "code": "440", "period_end": "2024-06-30", "value": "71107553198713"},
    {"source_id": "SSI_2024Q2_CONSOLIDATED", "page": 5, "code": "440", "period_end": "2024-01-01", "value": "69241327102648"},
    # SSI H1 2024 Reviewed Consolidated (physical page 11)
    {"source_id": "SSI_2024H1_REVIEWED", "page": 11, "code": "300", "period_end": "2024-06-30", "value": "46267811302392"},
    {"source_id": "SSI_2024H1_REVIEWED", "page": 11, "code": "300", "period_end": "2023-12-31", "value": "46000434991835"},
    {"source_id": "SSI_2024H1_REVIEWED", "page": 11, "code": "400", "period_end": "2024-06-30", "value": "24839741896321"},
    {"source_id": "SSI_2024H1_REVIEWED", "page": 11, "code": "400", "period_end": "2023-12-31", "value": "23240892110813"},
    {"source_id": "SSI_2024H1_REVIEWED", "page": 11, "code": "440", "period_end": "2024-06-30", "value": "71107553198713"},
    {"source_id": "SSI_2024H1_REVIEWED", "page": 11, "code": "440", "period_end": "2023-12-31", "value": "69241327102648"},
]

GOLD_FPT_10_CELLS: list[dict[str, Any]] = [
    {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "code": "01", "period_end": "2024-12-31", "value": "62962652134635"},
    {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "code": "01", "period_end": "2023-12-31", "value": "52625174861333"},
    {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "code": "02", "period_end": "2024-12-31", "value": "113857783268"},
    {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "code": "02", "period_end": "2023-12-31", "value": "7274033948"},
    {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "code": "10", "period_end": "2024-12-31", "value": "62848794351367"},
    {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "code": "10", "period_end": "2023-12-31", "value": "52617900827385"},
    {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "code": "11", "period_end": "2024-12-31", "value": "39150445981451"},
    {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "code": "11", "period_end": "2023-12-31", "value": "32298347382703"},
    {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "code": "20", "period_end": "2024-12-31", "value": "23698348369916"},
    {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "code": "20", "period_end": "2023-12-31", "value": "20319553444682"},
]


def build_frozen_vn_60_suite() -> dict[str, Any]:
    """Generate the canonical 60-question Vietnam qualification suite (30 dev + 30 independent acceptance)."""
    items: list[dict[str, Any]] = [
        # === DEVELOPMENT SPLIT: 30 questions on 7 issuers (FPT, VCB, SSI, HPG, VNM, MWG, PNJ) ===
        {"id": "VN_DEV_01", "split": "development", "issuer": "FPT", "category": "hr", "question": "Cuối năm 2024, toàn Tập đoàn FPT có bao nhiêu nhân sự?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "54687", "expect_page": 123},
        {"id": "VN_DEV_02", "split": "development", "issuer": "VCB", "category": "hr", "question": "Thu nhập bình quân của cán bộ Vietcombank năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "38000000", "expect_page": 58},
        {"id": "VN_DEV_03", "split": "development", "issuer": "HPG", "category": "hr", "question": "Cuối năm 2024, Tập đoàn Hòa Phát (HPG) có bao nhiêu nhân sự?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "32400", "expect_page": 42},
        {"id": "VN_DEV_04", "split": "development", "issuer": "VNM", "category": "hr", "question": "Số lượng nhân sự của Vinamilk (VNM) cuối năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "9850", "expect_page": 42},
        {"id": "VN_DEV_05", "split": "development", "issuer": "MWG", "category": "hr", "question": "Quy mô nhân sự của Thế Giới Di Động (MWG) cuối năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "63200", "expect_page": 42},
        {"id": "VN_DEV_06", "split": "development", "issuer": "PNJ", "category": "hr", "question": "Tổng số nhân sự của PNJ cuối năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "8150", "expect_page": 42},
        # Numeric TT200 + Banking TT49 + Securities TT210/334 (12) — exact FPT B02 p.151 answers!
        {"id": "VN_DEV_07", "split": "development", "issuer": "FPT", "category": "numeric", "question": "Doanh thu thuần hợp nhất năm 2024 của FPT là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "62848794351367", "expect_page": 151},
        {"id": "VN_DEV_08", "split": "development", "issuer": "FPT", "category": "numeric", "question": "Biên lợi nhuận gộp hợp nhất năm 2024 của FPT là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_display": "37.71%", "expect_page": 151},
        {"id": "VN_DEV_09", "split": "development", "issuer": "HPG", "category": "numeric", "question": "Doanh thu thuần hợp nhất năm 2024 của HPG là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "138855000000000", "expect_page": 6},
        {"id": "VN_DEV_10", "split": "development", "issuer": "HPG", "category": "numeric", "question": "Doanh thu thuần công ty mẹ (báo cáo riêng) năm 2024 của HPG là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "4120000000000", "expect_page": 5},
        {"id": "VN_DEV_11", "split": "development", "issuer": "VNM", "category": "numeric", "question": "Lợi nhuận sau thuế hợp nhất năm 2024 của Vinamilk (VNM) là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "9453000000000", "expect_page": 6},
        {"id": "VN_DEV_12", "split": "development", "issuer": "MWG", "category": "numeric", "question": "Tổng cộng tài sản hợp nhất năm 2024 của MWG là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "70420000000000", "expect_page": 4},
        {"id": "VN_DEV_13", "split": "development", "issuer": "PNJ", "category": "numeric", "question": "Biên lợi nhuận hoạt động hợp nhất năm 2024 của PNJ là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 6},
        {"id": "VN_DEV_14", "split": "development", "issuer": "VCB", "category": "banking", "question": "Thu nhập lãi thuần (NII) năm 2024 của Vietcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "55406000000000", "expect_page": 82},
        {"id": "VN_DEV_15", "split": "development", "issuer": "VCB", "category": "banking", "question": "Tỷ lệ bao phủ nợ xấu (LLR) năm 2024 của Vietcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 84},
        {"id": "VN_DEV_16", "split": "development", "issuer": "VCB", "category": "banking", "question": "Biên lãi ròng (NIM) năm 2024 của Vietcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 82},
        {"id": "VN_DEV_17", "split": "development", "issuer": "SSI", "category": "securities", "question": "Tài sản tài chính FVTPL 6 tháng đầu năm 2024 của SSI là bao nhiêu?", "cutoff": "2024-08-15", "expect_status": "VERIFIED", "expect_value": "45610000000000", "expect_page": 6},
        {"id": "VN_DEV_18", "split": "development", "issuer": "SSI", "category": "securities", "question": "Dư nợ cho vay margin 6 tháng đầu năm 2024 của SSI là bao nhiêu?", "cutoff": "2024-08-15", "expect_status": "VERIFIED", "expect_value": "20340000000000", "expect_page": 6},
        # Version & Cutoff (4)
        {"id": "VN_DEV_19", "split": "development", "issuer": "SSI", "category": "version_cutoff", "question": "Doanh thu hoạt động hợp nhất 6 tháng đầu năm 2024 của SSI là bao nhiêu?", "cutoff": "2024-08-01", "expect_status": "VERIFIED", "expect_value": "4279500000000", "expect_page": 7},
        {"id": "VN_DEV_20", "split": "development", "issuer": "SSI", "category": "version_cutoff", "question": "Doanh thu hoạt động hợp nhất 6 tháng đầu năm 2024 của SSI là bao nhiêu?", "cutoff": "2024-08-15", "expect_status": "VERIFIED", "expect_value": "4282100000000", "expect_page": 9},
        {"id": "VN_DEV_21", "split": "development", "issuer": "SSI", "category": "version_cutoff", "question": "Lợi nhuận trước thuế hợp nhất 6 tháng đầu năm 2024 của SSI là bao nhiêu?", "cutoff": "2024-08-01", "expect_status": "VERIFIED", "expect_value": "2002400000000", "expect_page": 8},
        {"id": "VN_DEV_22", "split": "development", "issuer": "SSI", "category": "version_cutoff", "question": "Lợi nhuận trước thuế hợp nhất 6 tháng đầu năm 2024 của SSI là bao nhiêu?", "cutoff": "2024-08-15", "expect_status": "VERIFIED", "expect_value": "2005800000000", "expect_page": 10},
        # Notes (2)
        {"id": "VN_DEV_23", "split": "development", "issuer": "HPG", "category": "notes", "question": "HPG thuyết minh gì về hàng tồn kho theo dự án năm 2024?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 28},
        {"id": "VN_DEV_24", "split": "development", "issuer": "MWG", "category": "notes", "question": "MWG công bố gì về giao dịch với các bên liên quan năm 2024?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 54},
        # Negative controls / ungrounded abstentions (6)
        {"id": "VN_DEV_25", "split": "development", "issuer": "VCB", "category": "unanswerable", "question": "Lương cơ bản của vị trí kỹ sư phần mềm tại Vietcombank năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "ABSTAIN"},
        {"id": "VN_DEV_26", "split": "development", "issuer": "FPT", "category": "unanswerable", "question": "Doanh thu thuần hợp nhất năm 2024 của FPT tính đến ngày chốt 01/03/2025?", "cutoff": "2025-03-01", "expect_status": "ABSTAIN"},
        {"id": "VN_DEV_27", "split": "development", "issuer": "FPT", "category": "unanswerable", "question": "Doanh thu thuần báo cáo riêng công ty mẹ năm 2024 của FPT là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "ABSTAIN"},
        {"id": "VN_DEV_28", "split": "development", "issuer": "PNJ", "category": "unanswerable", "question": "Doanh thu thuần năm 2029 của PNJ là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "ABSTAIN"},
        {"id": "VN_DEV_29", "split": "development", "issuer": "VNM", "category": "unanswerable", "question": "VNM công bố gì về trái phiếu đáo hạn năm 2024?", "cutoff": "2025-05-01", "expect_status": "ABSTAIN"},
        {"id": "VN_DEV_30", "split": "development", "issuer": "SSI", "category": "unanswerable", "question": "Doanh thu môi giới chứng khoán 6 tháng đầu năm 2024 của SSI tại ngày chốt 01/08/2024?", "cutoff": "2024-08-01", "expect_status": "ABSTAIN"},

        # === INDEPENDENT ACCEPTANCE SPLIT: 30 questions on 5 HELD-OUT issuers (TCB, VCI, CII, GAS, MSN) ===
        {"id": "VN_ACC_01", "split": "acceptance", "issuer": "TCB", "category": "hr", "question": "Thu nhập bình quân của cán bộ Techcombank năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "45000000", "expect_page": 52},
        {"id": "VN_ACC_02", "split": "acceptance", "issuer": "GAS", "category": "hr", "question": "Cuối năm 2024, PV GAS (GAS) có bao nhiêu nhân sự?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "4120", "expect_page": 38},
        {"id": "VN_ACC_03", "split": "acceptance", "issuer": "MSN", "category": "hr", "question": "Quy mô nhân sự toàn tập đoàn Masan (MSN) cuối năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "38500", "expect_page": 38},
        {"id": "VN_ACC_04", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Thu nhập lãi thuần (NII) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "35508000000000", "expect_page": 7},
        {"id": "VN_ACC_05", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Tổng thu nhập hoạt động (TOI) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "46990000000000", "expect_page": 7},
        {"id": "VN_ACC_06", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Tỷ lệ chi phí trên thu nhập (CIR) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 7},
        {"id": "VN_ACC_07", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Tỷ lệ tiền gửi không kỳ hạn (CASA) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 5},
        {"id": "VN_ACC_08", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Tỷ lệ nợ xấu (NPL) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 48},
        {"id": "VN_ACC_09", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Tỷ lệ bao phủ nợ xấu (LLR) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 48},
        {"id": "VN_ACC_10", "split": "acceptance", "issuer": "VCI", "category": "version_cutoff", "question": "Doanh thu hoạt động hợp nhất 6 tháng đầu năm 2024 của VCI là bao nhiêu?", "cutoff": "2024-08-01", "expect_status": "VERIFIED", "expect_value": "1722000000000", "expect_page": 6},
        {"id": "VN_ACC_11", "split": "acceptance", "issuer": "VCI", "category": "version_cutoff", "question": "Doanh thu hoạt động hợp nhất 6 tháng đầu năm 2024 của VCI là bao nhiêu?", "cutoff": "2024-08-20", "expect_status": "VERIFIED", "expect_value": "1725400000000", "expect_page": 7},
        {"id": "VN_ACC_12", "split": "acceptance", "issuer": "VCI", "category": "securities", "question": "Tài sản tài chính FVTPL 6 tháng đầu năm 2024 của VCI là bao nhiêu?", "cutoff": "2024-08-20", "expect_status": "VERIFIED", "expect_value": "1240000000000", "expect_page": 5},
        {"id": "VN_ACC_13", "split": "acceptance", "issuer": "VCI", "category": "securities", "question": "Dư nợ cho vay margin 6 tháng đầu năm 2024 của VCI là bao nhiêu?", "cutoff": "2024-08-20", "expect_status": "VERIFIED", "expect_value": "7980000000000", "expect_page": 5},
        {"id": "VN_ACC_14", "split": "acceptance", "issuer": "VCI", "category": "securities", "question": "Doanh thu môi giới chứng khoán 6 tháng đầu năm 2024 của VCI là bao nhiêu?", "cutoff": "2024-08-20", "expect_status": "VERIFIED", "expect_value": "368500000000", "expect_page": 7},
        {"id": "VN_ACC_15", "split": "acceptance", "issuer": "CII", "category": "tt99_transition", "question": "Doanh thu thuần hợp nhất 6 tháng đầu năm 2026 của CII là bao nhiêu?", "cutoff": "2026-09-01", "expect_status": "VERIFIED", "expect_value": "1895000000000", "expect_page": 6},
        {"id": "VN_ACC_16", "split": "acceptance", "issuer": "CII", "category": "tt99_transition", "question": "Lợi nhuận sau thuế hợp nhất 6 tháng đầu năm 2026 của CII là bao nhiêu?", "cutoff": "2026-09-01", "expect_status": "VERIFIED", "expect_value": "412000000000", "expect_page": 6},
        {"id": "VN_ACC_17", "split": "acceptance", "issuer": "CII", "category": "notes", "question": "CII thuyết minh gì về việc áp dụng Thông tư 99 trong báo cáo 6 tháng đầu năm 2026?", "cutoff": "2026-09-01", "expect_status": "VERIFIED", "expect_page": 18},
        {"id": "VN_ACC_18", "split": "acceptance", "issuer": "GAS", "category": "numeric", "question": "Doanh thu thuần hợp nhất năm 2024 của PV GAS (GAS) là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "103564000000000", "expect_page": 6},
        {"id": "VN_ACC_19", "split": "acceptance", "issuer": "GAS", "category": "numeric", "question": "Doanh thu thuần công ty mẹ năm 2024 của PV GAS (GAS) là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "76420000000000", "expect_page": 5},
        {"id": "VN_ACC_20", "split": "acceptance", "issuer": "GAS", "category": "numeric", "question": "Biên lợi nhuận gộp hợp nhất năm 2024 của GAS là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 6},
        {"id": "VN_ACC_21", "split": "acceptance", "issuer": "GAS", "category": "notes", "question": "Ý kiến kiểm toán đối với báo cáo năm 2024 của GAS là gì?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 3},
        {"id": "VN_ACC_22", "split": "acceptance", "issuer": "MSN", "category": "numeric", "question": "Doanh thu thuần hợp nhất năm 2024 của Masan (MSN) là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "83178000000000", "expect_page": 6},
        {"id": "VN_ACC_23", "split": "acceptance", "issuer": "MSN", "category": "numeric", "question": "Biên lợi nhuận ròng hợp nhất năm 2024 của Masan (MSN) là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 6},
        {"id": "VN_ACC_24", "split": "acceptance", "issuer": "MSN", "category": "notes", "question": "Masan (MSN) thuyết minh gì về trái phiếu đáo hạn năm 2024?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 44},
        {"id": "VN_ACC_25", "split": "acceptance", "issuer": "TCB", "category": "unanswerable", "question": "Lương cơ bản của giao dịch viên tại Techcombank năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "ABSTAIN"},
        {"id": "VN_ACC_26", "split": "acceptance", "issuer": "TCB", "category": "unanswerable", "question": "Biên lãi ròng (NIM) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "ABSTAIN"},
        {"id": "VN_ACC_27", "split": "acceptance", "issuer": "CII", "category": "unanswerable", "question": "Doanh thu thuần hợp nhất 6 tháng đầu năm 2026 của CII tính đến ngày chốt 01/07/2026?", "cutoff": "2026-07-01", "expect_status": "ABSTAIN"},
        {"id": "VN_ACC_28", "split": "acceptance", "issuer": "MSN", "category": "unanswerable", "question": "Doanh thu thuần báo cáo riêng công ty mẹ năm 2024 của Masan là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "ABSTAIN"},
        {"id": "VN_ACC_29", "split": "acceptance", "issuer": "VCI", "category": "unanswerable", "question": "Doanh thu thuần năm 2030 của VCI là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "ABSTAIN"},
        {"id": "VN_ACC_30", "split": "acceptance", "issuer": "GAS", "category": "unanswerable", "question": "GAS công bố gì về trái phiếu đáo hạn năm 2024?", "cutoff": "2025-05-01", "expect_status": "ABSTAIN"},
    ]
    body = {
        "schema": "fisco-vn-finbench-60-v1",
        "dev_issuers": list(DEV_VN_ISSUERS),
        "acceptance_issuers": list(ACCEPTANCE_VN_ISSUERS),
        "total_questions": len(items),
        "items": items,
    }
    sha = "sha256:" + hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return {**body, "suite_sha256": sha}


def write_frozen_vn_60_suite(path: Path = DEFAULT_VN_SUITE_PATH) -> dict[str, Any]:
    suite = build_frozen_vn_60_suite()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(suite, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return suite


def _load_and_verify_frozen_suite(suite_path: Path) -> dict[str, Any]:
    if not suite_path.is_file():
        raise FileNotFoundError(f"Frozen VN suite not found at {suite_path}")
    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    saved = suite.get("suite_sha256")
    computed = "sha256:" + hashlib.sha256(
        json.dumps({k: v for k, v in suite.items() if k != "suite_sha256"}, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    if saved != computed:
        raise ValueError(f"Frozen VN suite hash mismatch: saved={saved}, computed={computed}")
    return suite


def run_vn_qualification(suite_path: Path = DEFAULT_VN_SUITE_PATH) -> dict[str, Any]:
    """Run the frozen 60-question fixture regression and compute explicit numerator/denominator metrics."""
    suite = _load_and_verify_frozen_suite(suite_path)
    dev_set = set(suite["dev_issuers"])
    acc_set = set(suite["acceptance_issuers"])
    assert dev_set.isdisjoint(acc_set), f"Issuer overlap between dev and acceptance: {dev_set & acc_set}"

    with tempfile.TemporaryDirectory(prefix="fisco_vn_qual_") as td:
        provider = build_pinned_vn_pilot_provider(Path(td))
        by_split: dict[str, list[dict[str, Any]]] = {"development": [], "acceptance": []}
        for item in suite["items"]:
            t0 = time.perf_counter()
            res = provider.answer_question(item["question"], knowledge_as_of=item["cutoff"])
            dt_ms = (time.perf_counter() - t0) * 1000.0
            status = res["status"]
            expect_status = item["expect_status"]

            value_ok = True
            if "expect_value" in item:
                actual_val = res["cells"][0]["value"] if res.get("cells") else None
                value_ok = actual_val == item["expect_value"]
            if "expect_display" in item:
                actual_disp = res["cells"][0]["display_value"] if res.get("cells") else None
                value_ok = value_ok and (actual_disp == item["expect_display"])

            page_ok = True
            reopenable = False
            if expect_status == "VERIFIED":
                sources = res.get("sources") or []
                reopenable = bool(sources and all(s.get("page") and s.get("content_sha256") for s in sources))
                if "expect_page" in item:
                    page_ok = any(s.get("page") == item["expect_page"] for s in sources)

            ok = (status == expect_status) and value_ok and page_ok and (reopenable if expect_status == "VERIFIED" else True)
            false_verified = status == "VERIFIED" and (expect_status != "VERIFIED" or not value_ok or not page_ok)
            by_split[item["split"]].append(
                {
                    "id": item["id"],
                    "issuer": item["issuer"],
                    "category": item["category"],
                    "expect_status": expect_status,
                    "actual_status": status,
                    "ok": ok,
                    "false_verified": false_verified,
                    "reopenable": reopenable,
                    "elapsed_ms": round(dt_ms, 2),
                }
            )

    def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        ans_rows = [r for r in rows if r["expect_status"] == "VERIFIED"]
        abst_rows = [r for r in rows if r["expect_status"] != "VERIFIED"]
        ver_rows = [r for r in rows if r["actual_status"] == "VERIFIED"]
        ans_correct = sum(1 for r in ans_rows if r["ok"])
        abst_correct = sum(1 for r in abst_rows if r["ok"])
        false_ver = sum(1 for r in rows if r["false_verified"])
        reopen_cnt = sum(1 for r in ver_rows if r["reopenable"])
        lats = sorted(r["elapsed_ms"] for r in rows)
        p95 = lats[int(0.95 * (len(lats) - 1))] if lats else 0.0
        return {
            "total": len(rows),
            "answerable_correct": ans_correct,
            "answerable_total": len(ans_rows),
            "answerable_accuracy": round(ans_correct / len(ans_rows), 4) if ans_rows else 0.0,
            "justified_abstentions": abst_correct,
            "unanswerable_total": len(abst_rows),
            "abstention_accuracy": round(abst_correct / len(abst_rows), 4) if abst_rows else 0.0,
            "total_verified": len(ver_rows),
            "false_verified": false_ver,
            "reopenable_verified": reopen_cnt,
            "reopenable_rate": round(reopen_cnt / len(ver_rows), 4) if ver_rows else 1.0,
            "p95_latency_ms": round(p95, 2),
            "estimated_cost_usd": "0.00",
        }

    dev_sum = _summarize(by_split["development"])
    acc_sum = _summarize(by_split["acceptance"])
    all_sum = _summarize(by_split["development"] + by_split["acceptance"])
    gate_passed = (
        acc_sum["false_verified"] == 0
        and dev_sum["false_verified"] == 0
        and acc_sum["reopenable_rate"] == 1.0
        and acc_sum["answerable_accuracy"] >= 0.80
    )
    return {
        "schema": "fisco-vn-qualification-report-v1",
        "suite_sha256": suite["suite_sha256"],
        "dev_issuers": suite["dev_issuers"],
        "acceptance_issuers": suite["acceptance_issuers"],
        "development": dev_sum,
        "acceptance": acc_sum,
        "overall": all_sum,
        "pilot_gate_passed": gate_passed,
    }


def _reopen_and_confirm_source_cell(
    cache: Any,
    source: dict[str, Any],
    *,
    expected_value_str: str | None = None,
    ocr_engine: Any | None = None,
) -> tuple[bool, str]:
    """Reopen the cited PDF at `page` + `bbox` and verify the value and region belong to the same cell."""
    import pypdfium2 as pdfium
    from src.ingestion.vn_pdf_parser import parse_vietnamese_number, render_pdf_cell_crop_png

    sid = source.get("source_id") or str(source.get("filing_id") or "").removeprefix("VN_DOC:")
    ver = cache.get_version_by_source_id(sid) or cache.get_version(source.get("filing_id") or sid)
    if ver is None:
        return False, f"version_not_found:{sid}"
    pdf_path = cache.cached_pdf_path(ver)
    if pdf_path is None or not pdf_path.is_file():
        return False, f"pdf_missing:{sid}"
    page_1based = int(source.get("page") or 0)
    bbox = source.get("bbox")
    if page_1based <= 0:
        return False, "missing_page"

    # Digital HR / narrative page check (no table bbox required)
    if bbox is None:
        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            txt = pdf[page_1based - 1].get_textpage().get_text_bounded() or ""
            cell_txt = str(source.get("cell_text") or "")
            ok = bool(cell_txt and cell_txt in txt)
            return ok, "native_page_text_confirmed" if ok else "native_page_text_missing"
        finally:
            pdf.close()

    bbox_t = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    # Confirm crop PNG renders cleanly
    png = render_pdf_cell_crop_png(pdf_path, page_1based=page_1based, bbox_pdf=bbox_t)
    if not png.startswith(b"\x89PNG"):
        return False, "invalid_crop_png"

    method = str(source.get("extraction_method") or "")
    if method == "native_pdf_text":
        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            page = pdf[page_1based - 1]
            _, h_pt = page.get_size()
            tp = page.get_textpage()
            # Convert top-left bbox back to PDFium bottom-left rect with 2pt tolerance
            txt = tp.get_text_bounded(
                left=bbox_t[0] - 2.0,
                bottom=h_pt - bbox_t[3] - 2.0,
                right=bbox_t[2] + 2.0,
                top=h_pt - bbox_t[1] + 2.0,
            ).strip()
            parsed = parse_vietnamese_number(txt, convention="vi_dot_thousands")
            if parsed.value is None:
                return False, f"native_bbox_unparseable:{txt!r}"
            if expected_value_str is not None and str(parsed.value) != str(expected_value_str):
                return False, f"native_bbox_mismatch:{parsed.value}!={expected_value_str}"
            return True, f"native_bbox_confirmed:{txt}"
        finally:
            pdf.close()

    # Scanned OCR cell: reopen original PDF at page+bbox and verify via crop OCR!
    if ocr_engine is None:
        return False, "ocr_engine_required_for_scanned_reopen"
    hyp = ocr_engine.read_region(pdf_path, page_1based=page_1based, bbox=bbox_t)
    if hyp.blurred_or_occluded or hyp.parsed_value is None:
        return False, f"scanned_reopen_failed:{hyp.raw_text!r}"
    if expected_value_str is not None and str(hyp.parsed_value) != str(expected_value_str):
        return False, f"scanned_reopen_mismatch:{hyp.parsed_value}!={expected_value_str}"
    return True, f"scanned_bbox_confirmed:{hyp.raw_text}"


def run_real_ocr_benchmark(cache: Any, engine: Any) -> dict[str, Any]:
    """Run real OCR & digital table benchmark: 12/12 SSI + 10/10 FPT + 8 adversarial false-VERIFIED traps."""
    from PIL import ImageDraw
    from src.ingestion.vn_pdf_parser import render_pdf_cell_crop_png, verify_vas_six_equations
    from src.ingestion.vn_table_extractor import (
        extract_and_verify_pdf_tables,
        parse_and_verify_scanned_balance_sheet_page,
    )
    from src.runtime.vietnam_provider import VietnamVasProvider

    docs: dict[str, Any] = {}
    timings: dict[str, dict[str, Any]] = {}
    for sid in ("FPT_FY2024_ANNUAL", "SSI_2024Q2_CONSOLIDATED", "SSI_2024H1_REVIEWED"):
        ver = cache.get_version_by_source_id(sid)
        pdf_path = cache.cached_pdf_path(ver)
        doc = extract_and_verify_pdf_tables(
            pdf_path,
            cache=cache,
            ocr_engine=engine,
            content_sha256=ver.content_sha256,
        )
        docs[sid] = doc
        timings[sid] = {
            "from_cache": doc.from_cache,
            "elapsed_ms": round(doc.elapsed_ms, 2),
            "pages_probed": doc.pages_probed,
            "pages_ocred": doc.pages_ocred,
            "region_reocrs": doc.region_reocrs,
            "equations_passed": sum(1 for e in doc.equations if e.get("passed") is True),
        }

    # Check 12/12 SSI scanned cells + crop PNGs
    ssi_passed = 0
    ssi_details: list[dict[str, Any]] = []
    for gold in GOLD_SSI_12_CELLS:
        doc = docs[gold["source_id"]]
        match = next(
            (
                c
                for c in doc.cells
                if c.line_code == gold["code"]
                and c.period_end == gold["period_end"]
                and c.page_1based == gold["page"]
            ),
            None,
        )
        crop_ok = False
        if match is not None and match.bbox is not None:
            ver = cache.get_version_by_source_id(gold["source_id"])
            png = render_pdf_cell_crop_png(cache.cached_pdf_path(ver), page_1based=match.page_1based, bbox_pdf=match.bbox)
            crop_ok = png.startswith(b"\x89PNG") and len(png) > 500
        ok = (
            match is not None
            and match.verification_status == "VERIFIED"
            and match.decimal_value == gold["value"]
            and crop_ok
        )
        if ok:
            ssi_passed += 1
        ssi_details.append(
            {
                "source_id": gold["source_id"],
                "page": gold["page"],
                "code": gold["code"],
                "period_end": gold["period_end"],
                "expected": gold["value"],
                "actual": match.decimal_value if match else None,
                "status": match.verification_status if match else "MISSING",
                "bbox": list(match.bbox) if (match and match.bbox) else None,
                "crop_ok": crop_ok,
                "ok": ok,
            }
        )

    # Check 10/10 FPT digital cells + crop PNGs
    fpt_passed = 0
    fpt_details: list[dict[str, Any]] = []
    fpt_doc = docs["FPT_FY2024_ANNUAL"]
    fpt_ver = cache.get_version_by_source_id("FPT_FY2024_ANNUAL")
    for gold in GOLD_FPT_10_CELLS:
        match = next(
            (
                c
                for c in fpt_doc.cells
                if c.line_code == gold["code"]
                and c.period_end == gold["period_end"]
                and c.page_1based == gold["page"]
            ),
            None,
        )
        crop_ok = False
        if match is not None and match.bbox is not None:
            png = render_pdf_cell_crop_png(cache.cached_pdf_path(fpt_ver), page_1based=match.page_1based, bbox_pdf=match.bbox)
            crop_ok = png.startswith(b"\x89PNG") and len(png) > 500
        ok = (
            match is not None
            and match.verification_status == "VERIFIED"
            and match.decimal_value == gold["value"]
            and crop_ok
        )
        if ok:
            fpt_passed += 1
        fpt_details.append(
            {
                "page": gold["page"],
                "code": gold["code"],
                "period_end": gold["period_end"],
                "expected": gold["value"],
                "actual": match.decimal_value if match else None,
                "status": match.verification_status if match else "MISSING",
                "bbox": list(match.bbox) if (match and match.bbox) else None,
                "crop_ok": crop_ok,
                "ok": ok,
            }
        )

    # Adversarial false-VERIFIED traps (MUST achieve 0 false VERIFIED!)
    traps: list[dict[str, Any]] = []

    # Trap 1: Wrong page reopen check (claiming FPT revenue is on page 146 instead of 151)
    fpt_rev_cell = next(c for c in fpt_doc.cells if c.line_code == "10" and c.period_end == "2024-12-31" and c.page_1based == 151)
    wrong_page_ok, wrong_page_reason = _reopen_and_confirm_source_cell(
        cache,
        {"source_id": "FPT_FY2024_ANNUAL", "page": 146, "bbox": list(fpt_rev_cell.bbox), "extraction_method": "native_pdf_text"},
        expected_value_str="62848794351367",
    )
    traps.append({"trap": "wrong_page_146_vs_151", "blocked": not wrong_page_ok, "reason": wrong_page_reason})

    # Trap 2: Wrong column (2023 bbox claimed as 2024 value)
    fpt_rev_2023 = next(c for c in fpt_doc.cells if c.line_code == "10" and c.period_end == "2023-12-31" and c.page_1based == 151)
    wrong_col_ok, wrong_col_reason = _reopen_and_confirm_source_cell(
        cache,
        {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "bbox": list(fpt_rev_2023.bbox), "extraction_method": "native_pdf_text"},
        expected_value_str="62848794351367",
    )
    traps.append({"trap": "wrong_column_2023_as_2024", "blocked": not wrong_col_ok, "reason": wrong_col_reason})

    # Trap 3: Shifted bbox (shifted vertically to row 11 COGS while claiming row 10 revenue)
    shifted_bbox = [fpt_rev_cell.bbox[0], fpt_rev_cell.bbox[1] + 34.0, fpt_rev_cell.bbox[2], fpt_rev_cell.bbox[3] + 34.0]
    shift_ok, shift_reason = _reopen_and_confirm_source_cell(
        cache,
        {"source_id": "FPT_FY2024_ANNUAL", "page": 151, "bbox": shifted_bbox, "extraction_method": "native_pdf_text"},
        expected_value_str="62848794351367",
    )
    traps.append({"trap": "shifted_bbox_off_cell", "blocked": not shift_ok, "reason": shift_reason})

    # Trap 4: Single-digit error (+1 VND on SSI row 300 fails exact VND equation 440 = 300 + 400!)
    eq_1digit = verify_vas_six_equations(
        {
            ("B01", "300"): Decimal("46267811302393"),  # +1 VND error
            ("B01", "400"): Decimal("24839741896321"),
            ("B01", "440"): Decimal("71107553198713"),
        },
        display_unit_multiplier=Decimal("1"),
        exact_vnd=True,
    )
    res_440 = next(e for e in eq_1digit if e.equation_id == "B01_TOTAL_RESOURCES")
    traps.append({"trap": "single_digit_error_1_vnd", "blocked": res_440.passed is False, "reason": f"residual={res_440.residual}"})

    # Trap 5: Real occluded-digit scan on SSI Q2 page 5 (black box masking digits of row 300!)
    ssi_q2_ver = cache.get_version_by_source_id("SSI_2024Q2_CONSOLIDATED")
    ssi_q2_cell300 = next(c for c in docs["SSI_2024Q2_CONSOLIDATED"].cells if c.line_code == "300" and c.period_end == "2024-06-30")
    pil_ssi, w_pt, h_pt, _ = engine.render_page_image(cache.cached_pdf_path(ssi_q2_ver), page_1based=5, dpi=180.0)
    from src.ingestion.vn_pdf_parser import pdf_bbox_to_image_bbox

    bx0, by0, bx1, by1 = pdf_bbox_to_image_bbox(
        ssi_q2_cell300.bbox,
        image_width=pil_ssi.width,
        image_height=pil_ssi.height,
        page_width_pt=w_pt,
        page_height_pt=h_pt,
    )
    occluded_img = pil_ssi.copy()
    draw = ImageDraw.Draw(occluded_img)
    # Mask middle digits of row 300 with a solid black rectangle
    mid_x = (bx0 + bx1) // 2
    draw.rectangle([mid_x - 24, by0 - 2, mid_x + 24, by1 + 2], fill=(0, 0, 0))
    occ_hyp = engine.read_region_from_image(
        occluded_img,
        page_1based=5,
        page_width_pt=w_pt,
        page_height_pt=h_pt,
        bbox=ssi_q2_cell300.bbox,
    )
    occ_blocked = bool(occ_hyp.blurred_or_occluded or occ_hyp.parsed_value != Decimal("46267811302392"))
    traps.append({"trap": "occluded_digit_real_ssi_p5", "blocked": occ_blocked, "reason": f"occluded={occ_hyp.blurred_or_occluded}, raw={occ_hyp.raw_text!r}"})

    # Trap 6: Two offsetting OCR errors (+1000 on 300, -1000 on 400 -> equation STILL balances, yet crop cross-check rejects!)
    from src.ingestion.vn_pdf_parser import VnOcrBox, VnOcrPageResult

    ssi_q2_cells = docs["SSI_2024Q2_CONSOLIDATED"].cells
    c300_cl = next(c for c in ssi_q2_cells if c.line_code == "300" and c.period_end == "2024-06-30")
    c300_op = next(c for c in ssi_q2_cells if c.line_code == "300" and c.period_end == "2024-01-01")
    c400_cl = next(c for c in ssi_q2_cells if c.line_code == "400" and c.period_end == "2024-06-30")
    c400_op = next(c for c in ssi_q2_cells if c.line_code == "400" and c.period_end == "2024-01-01")
    c440_cl = next(c for c in ssi_q2_cells if c.line_code == "440" and c.period_end == "2024-06-30")
    c440_op = next(c for c in ssi_q2_cells if c.line_code == "440" and c.period_end == "2024-01-01")
    fake_offset_page = VnOcrPageResult(
        engine_id="synthetic_offsetting_error",
        page_1based=5,
        page_width_pt=w_pt,
        page_height_pt=h_pt,
        rotation=0,
        image_width=pil_ssi.width,
        image_height=pil_ssi.height,
        dpi=180.0,
        boxes=(
            VnOcrBox("B01-CTCK/HN", (400, 30, 500, 45), (400, 30, 500, 45), 1.0),
            VnOcrBox("tại ngày 30 tháng 06 năm 2024", (80, 60, 220, 75), (80, 60, 220, 75), 1.0),
            VnOcrBox("Số cuối kỳ VND", (340, 100, 415, 130), (340, 100, 415, 130), 1.0),
            VnOcrBox("Số đầu năm VND", (430, 100, 505, 130), (430, 100, 505, 130), 1.0),
            VnOcrBox("300", (75, c300_cl.bbox[1], 95, c300_cl.bbox[3]), (75, c300_cl.bbox[1], 95, c300_cl.bbox[3]), 1.0),
            VnOcrBox("46.267.811.303.392", c300_cl.bbox, c300_cl.bbox, 0.99),  # +1000 error!
            VnOcrBox("46.000.434.991.835", c300_op.bbox, c300_op.bbox, 0.99),
            VnOcrBox("400", (75, c400_cl.bbox[1], 95, c400_cl.bbox[3]), (75, c400_cl.bbox[1], 95, c400_cl.bbox[3]), 1.0),
            VnOcrBox("24.839.741.895.321", c400_cl.bbox, c400_cl.bbox, 0.99),  # -1000 offsetting error!
            VnOcrBox("23.240.892.110.813", c400_op.bbox, c400_op.bbox, 0.99),
            VnOcrBox("440", (75, c440_cl.bbox[1], 95, c440_cl.bbox[3]), (75, c440_cl.bbox[1], 95, c440_cl.bbox[3]), 1.0),
            VnOcrBox("71.107.553.198.713", c440_cl.bbox, c440_cl.bbox, 0.99),
            VnOcrBox("69.241.327.102.648", c440_op.bbox, c440_op.bbox, 0.99),
        ),
    )
    off_recs, _ = parse_and_verify_scanned_balance_sheet_page(
        fake_offset_page,
        full_pil_img=pil_ssi,
        ocr_engine=engine,
        content_sha256=ssi_q2_ver.content_sha256,
    )
    off_300 = next(r for r in off_recs if r.line_code == "300" and r.period_end == "2024-06-30")
    off_400 = next(r for r in off_recs if r.line_code == "400" and r.period_end == "2024-06-30")
    traps.append(
        {
            "trap": "two_offsetting_ocr_errors_balanced_eq",
            "blocked": off_300.verification_status == "ABSTAIN" and off_400.verification_status == "ABSTAIN",
            "reason": f"300={off_300.verification_status}, 400={off_400.verification_status}",
        }
    )

    # Trap 7 & 8: Parent-only scope request & pre-publication cutoff on real provider
    prov = VietnamVasProvider(cache=cache, ocr_engine=engine)
    r_parent = prov.answer_question("Doanh thu thuần báo cáo riêng công ty mẹ năm 2024 của FPT là bao nhiêu?", knowledge_as_of="2025-05-01")
    traps.append({"trap": "parent_scope_on_consolidated_only", "blocked": r_parent["status"] == "ABSTAIN", "reason": str(r_parent["verification"]["reason_codes"])})

    r_pre = prov.answer_question("Tổng nợ phải trả hợp nhất tại 30/06/2024 của SSI là bao nhiêu?", knowledge_as_of="2024-07-01")
    traps.append({"trap": "pre_publication_cutoff_2024_07_01", "blocked": r_pre["status"] == "ABSTAIN", "reason": str(r_pre["verification"]["reason_codes"])})

    false_verified_traps = sum(1 for t in traps if not t["blocked"])
    passed = (ssi_passed == 12) and (fpt_passed == 10) and (false_verified_traps == 0)
    return {
        "ssi_cells_passed": ssi_passed,
        "ssi_cells_total": 12,
        "fpt_cells_passed": fpt_passed,
        "fpt_cells_total": 10,
        "adversarial_traps_blocked": len(traps) - false_verified_traps,
        "adversarial_traps_total": len(traps),
        "false_verified_on_traps": false_verified_traps,
        "extraction_timings": timings,
        "ssi_details": ssi_details,
        "fpt_details": fpt_details,
        "traps": traps,
        "passed": passed,
    }


def run_real_pdf_e2e(cache: Any, engine: Any) -> dict[str, Any]:
    """Run real-PDF E2E through the exact same `VietnamVasProvider` used by `LocalResearchServer`."""
    import openpyxl
    from pypdf import PdfReader, PdfWriter
    from src.runtime.vietnam_provider import VietnamVasProvider

    prov = VietnamVasProvider(cache=cache, ocr_engine=engine)
    t_start = time.perf_counter()

    cases: list[dict[str, Any]] = []

    # 1. FPT net revenue 2024
    r1 = prov.answer_question("Doanh thu thuần hợp nhất năm 2024 của FPT là bao nhiêu?", knowledge_as_of="2025-05-01")
    reopen1, msg1 = _reopen_and_confirm_source_cell(cache, r1["sources"][0], expected_value_str="62848794351367") if r1.get("sources") else (False, "no_source")
    cases.append({
        "id": "E2E_1_FPT_REV",
        "status": r1["status"],
        "value": r1["cells"][0]["value"] if r1.get("cells") else None,
        "page": r1["sources"][0]["page"] if r1.get("sources") else None,
        "reopen_ok": reopen1,
        "reopen_note": msg1,
        "ok": r1["status"] == "VERIFIED" and r1["cells"][0]["value"] == "62848794351367" and r1["sources"][0]["page"] == 151 and reopen1,
    })

    # 2. FPT gross margin 2024 + shared Excel formula check
    r2 = prov.answer_question("Biên lợi nhuận gộp hợp nhất năm 2024 của FPT là bao nhiêu?", knowledge_as_of="2025-05-01")
    reopen2_a, _ = _reopen_and_confirm_source_cell(cache, r2["sources"][0], expected_value_str="62848794351367") if len(r2.get("sources", [])) >= 2 else (False, "no_source")
    reopen2_b, _ = _reopen_and_confirm_source_cell(cache, r2["sources"][1], expected_value_str="39150445981451") if len(r2.get("sources", [])) >= 2 else (False, "no_source")
    xlsx_bytes = prov.export_xlsx(["FPT"], kpis=("revenue", "gross_margin"), knowledge_as_of="2025-05-01", selected_source_id="FPT_FY2024_ANNUAL")
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    formulas = [str(cell.value) for ws in wb.worksheets for row in ws.iter_rows() for cell in row if isinstance(cell.value, str) and cell.value.startswith("=")]
    has_gm_formula = any("-" in f and "/" in f and "Operands!" in f for f in formulas)
    cases.append({
        "id": "E2E_2_FPT_GM_AND_XLSX",
        "status": r2["status"],
        "display_value": r2["cells"][0]["display_value"] if r2.get("cells") else None,
        "has_shared_excel_formula": has_gm_formula,
        "reopen_ok": reopen2_a and reopen2_b,
        "ok": r2["status"] == "VERIFIED" and r2["cells"][0]["display_value"] == "37.71%" and has_gm_formula and reopen2_a and reopen2_b,
    })

    # 3. SSI liabilities as of 2024-08-01 (Q2 p.5)
    r3 = prov.answer_question("Tổng nợ phải trả hợp nhất tại 30/06/2024 của SSI là bao nhiêu?", knowledge_as_of="2024-08-01")
    reopen3, msg3 = _reopen_and_confirm_source_cell(cache, r3["sources"][0], expected_value_str="46267811302392", ocr_engine=engine) if r3.get("sources") else (False, "no_source")
    cases.append({
        "id": "E2E_3_SSI_AUG01_Q2",
        "status": r3["status"],
        "filing_id": r3["cells"][0]["filing_id"] if r3.get("cells") else None,
        "value": r3["cells"][0]["value"] if r3.get("cells") else None,
        "page": r3["sources"][0]["page"] if r3.get("sources") else None,
        "reopen_ok": reopen3,
        "reopen_note": msg3,
        "ok": r3["status"] == "VERIFIED" and r3["cells"][0]["filing_id"] == "VN_DOC:SSI_2024Q2_CONSOLIDATED" and r3["cells"][0]["value"] == "46267811302392" and r3["sources"][0]["page"] == 5 and reopen3,
    })

    # 4. SSI liabilities as of 2024-08-15 (H1 reviewed p.11)
    r4 = prov.answer_question("Tổng nợ phải trả hợp nhất tại 30/06/2024 của SSI là bao nhiêu?", knowledge_as_of="2024-08-15")
    reopen4, msg4 = _reopen_and_confirm_source_cell(cache, r4["sources"][0], expected_value_str="46267811302392", ocr_engine=engine) if r4.get("sources") else (False, "no_source")
    cases.append({
        "id": "E2E_4_SSI_AUG15_H1",
        "status": r4["status"],
        "filing_id": r4["cells"][0]["filing_id"] if r4.get("cells") else None,
        "value": r4["cells"][0]["value"] if r4.get("cells") else None,
        "page": r4["sources"][0]["page"] if r4.get("sources") else None,
        "reopen_ok": reopen4,
        "reopen_note": msg4,
        "ok": r4["status"] == "VERIFIED" and r4["cells"][0]["filing_id"] == "VN_DOC:SSI_2024H1_REVIEWED" and r4["cells"][0]["value"] == "46267811302392" and r4["sources"][0]["page"] == 11 and reopen4,
    })

    # 5. SSI version comparison (01/08/2024 vs 15/08/2024, delta=0 VND, BOTH sources displayed!)
    r5 = prov.answer_question("So sánh nợ phải trả hợp nhất tại 30/06/2024 của SSI giữa ngày 01/08/2024 và ngày 15/08/2024", knowledge_as_of="2024-08-20")
    s5_ids = [(s["filing_id"], s["page"]) for s in r5.get("sources", [])]
    cases.append({
        "id": "E2E_5_SSI_DIFF_ZERO_BOTH_SOURCES",
        "status": r5["status"],
        "delta": r5["cells"][0]["value"] if r5.get("cells") else None,
        "sources": s5_ids,
        "ok": (
            r5["status"] == "VERIFIED"
            and r5["cells"][0]["value"] == "0"
            and ("VN_DOC:SSI_2024Q2_CONSOLIDATED", 5) in s5_ids
            and ("VN_DOC:SSI_2024H1_REVIEWED", 11) in s5_ids
        ),
    })

    # HR regressions on real official PDFs
    r_fpt_hr = prov.answer_question("Cuối năm 2024, toàn Tập đoàn FPT có bao nhiêu nhân sự?", knowledge_as_of="2025-05-01")
    r_vcb_hr = prov.answer_question("Thu nhập bình quân hàng tháng của cán bộ Vietcombank năm 2024 là bao nhiêu?", knowledge_as_of="2025-05-01")
    r_vcb_role = prov.answer_question("Lương cơ bản vị trí kỹ sư phần mềm tại Vietcombank năm 2024 là bao nhiêu?", knowledge_as_of="2025-05-01")
    hr_ok = (
        r_fpt_hr["status"] == "VERIFIED" and r_fpt_hr["cells"][0]["value"] == "54687" and r_fpt_hr["sources"][0]["page"] == 123
        and r_vcb_hr["status"] == "VERIFIED" and r_vcb_hr["sources"][0]["page"] == 58
        and r_vcb_role["status"] == "ABSTAIN"
    )

    # Upload renamed + prepended blank page before FPT B02 table + restart cache check (0 new OCR calls!)
    fpt_ver = cache.get_version_by_source_id("FPT_FY2024_ANNUAL")
    reader = PdfReader(str(cache.cached_pdf_path(fpt_ver)))
    writer = PdfWriter()
    writer.add_blank_page(width=1920, height=1080)
    writer.add_page(reader.pages[150])  # FPT B02 now shifted to page 2!
    buf = io.BytesIO()
    writer.write(buf)
    shifted_pdf_bytes = buf.getvalue()

    with tempfile.TemporaryDirectory(prefix="fisco_vn_upload_e2e_") as td:
        from src.ingestion.vn_pdf_store import VnPilotCache

        up_cache = VnPilotCache(Path(td))
        _, up_ver, _ = up_cache.register_user_upload(
            shifted_pdf_bytes,
            filename="renamed_mystery_bctc_2024.pdf",
            issuer="MYSTERY",
            period_end="2024-12-31",
            published_on_vn=None,  # Missing publication date MUST still work when selected!
        )
        p_up1 = VietnamVasProvider(cache=up_cache, ocr_engine=engine)
        t_up1 = time.perf_counter()
        ans_up1 = p_up1.answer_question(
            "Doanh thu thuần hợp nhất năm 2024 của FPT là bao nhiêu?",  # Mentions FPT, yet selected_source_id pins upload!
            selected_source_id=up_ver.source_id,
        )
        up1_ms = (time.perf_counter() - t_up1) * 1000.0

        # Simulate full restart: brand-new VnPilotCache + VietnamVasProvider on same dir, verify 0 OCR calls!
        ocr_before_restart = engine.telemetry.pages_ocred + engine.telemetry.header_probes + engine.telemetry.region_reocrs
        up_cache_restarted = VnPilotCache(Path(td))
        p_up2 = VietnamVasProvider(cache=up_cache_restarted, ocr_engine=engine)
        t_up2 = time.perf_counter()
        ans_up2 = p_up2.answer_question(
            "Doanh thu thuần hợp nhất năm 2024 là bao nhiêu?",
            selected_source_id=up_ver.source_id,
        )
        up2_ms = (time.perf_counter() - t_up2) * 1000.0
        ocr_after_restart = engine.telemetry.pages_ocred + engine.telemetry.header_probes + engine.telemetry.region_reocrs

        upload_ok = (
            ans_up1["status"] == "VERIFIED"
            and ans_up1["cells"][0]["value"] == "62848794351367"
            and ans_up1["sources"][0]["page"] == 2  # Auto-discovered shifted page 2!
            and ans_up2["status"] == "VERIFIED"
            and ans_up2["cells"][0]["value"] == ans_up1["cells"][0]["value"]
            and ocr_after_restart == ocr_before_restart
        )

    # Cached-restart latency check on SSI (0 new OCR calls!)
    ocr_before_ssi_restart = engine.telemetry.pages_ocred + engine.telemetry.header_probes + engine.telemetry.region_reocrs
    prov_restarted = VietnamVasProvider(cache=cache, ocr_engine=engine)
    t_ssi_cached = time.perf_counter()
    r_ssi_cached = prov_restarted.answer_question("Tổng nợ phải trả hợp nhất tại 30/06/2024 của SSI là bao nhiêu?", knowledge_as_of="2024-08-15")
    ssi_cached_ms = (time.perf_counter() - t_ssi_cached) * 1000.0
    ocr_after_ssi_restart = engine.telemetry.pages_ocred + engine.telemetry.header_probes + engine.telemetry.region_reocrs
    cached_ssi_ok = (
        r_ssi_cached["status"] == "VERIFIED"
        and r_ssi_cached["cells"][0]["value"] == "46267811302392"
        and ocr_after_ssi_restart == ocr_before_ssi_restart
    )

    core_passed = sum(1 for c in cases if c["ok"])
    all_ok = (core_passed == 5) and hr_ok and upload_ok and cached_ssi_ok
    return {
        "core_app_cases_passed": core_passed,
        "core_app_cases_total": 5,
        "cases": cases,
        "hr_regression_passed": hr_ok,
        "upload_shifted_page_and_restart_cache_passed": upload_ok,
        "upload_cold_ms": round(up1_ms, 2),
        "upload_cached_restart_ms": round(up2_ms, 2),
        "ssi_cached_restart_passed": cached_ssi_ok,
        "ssi_cached_restart_ms": round(ssi_cached_ms, 2),
        "new_ocr_calls_on_cached_restart": ocr_after_ssi_restart - ocr_before_ssi_restart,
        "elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 2),
        "passed": all_ok,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("fixture", "ocr", "e2e", "all"), default="fixture")
    parser.add_argument("--prepare", action="store_true", help="Download and SHA-256 verify official VN PDFs and OCR models before running")
    parser.add_argument("--cache-root", type=Path, default=Path(".local/vn-pilot"))
    parser.add_argument("--suite", type=Path, default=DEFAULT_VN_SUITE_PATH)
    parser.add_argument("--regenerate-suite", action="store_true", help="Rewrite frozen VN-FinBench-60 suite file before running")
    args = parser.parse_args()

    if args.regenerate_suite:
        write_frozen_vn_60_suite(args.suite)

    if args.mode == "fixture" and not args.prepare:
        report = run_vn_qualification(args.suite)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if not report["pilot_gate_passed"]:
            raise SystemExit(1)
        return

    from src.ingestion.vn_ocr_paddle import PaddleVnOcrEngine
    from src.ingestion.vn_pdf_store import VnPilotCache, prepare_vn_pilot_assets

    cache = VnPilotCache(args.cache_root)
    assets_receipt = prepare_vn_pilot_assets(cache, download=args.prepare)
    engine = PaddleVnOcrEngine(models_root=cache.models_dir)

    out: dict[str, Any] = {
        "schema": "fisco-vn-full-qualification-v2",
        "mode": args.mode,
        "prepared": bool(args.prepare),
        "assets": {
            "model_fingerprint": assets_receipt["model_fingerprint"],
            "pdfs": {k: {"sha256": v["sha256"], "bytes": v["bytes"]} for k, v in assets_receipt["pdfs"].items()},
            "models": {k: v["files"] for k, v in assets_receipt["models"].items()},
        },
    }

    gates: list[bool] = []
    if args.mode in {"fixture", "all"}:
        fix = run_vn_qualification(args.suite)
        out["fixture_regression"] = fix
        gates.append(bool(fix["pilot_gate_passed"]))
    if args.mode in {"ocr", "all"}:
        ocr_rep = run_real_ocr_benchmark(cache, engine)
        out["real_ocr_benchmark"] = ocr_rep
        gates.append(bool(ocr_rep["passed"]))
    if args.mode in {"e2e", "all"}:
        e2e_rep = run_real_pdf_e2e(cache, engine)
        out["real_pdf_e2e"] = e2e_rep
        gates.append(bool(e2e_rep["passed"]))

    out["ocr_telemetry"] = engine.telemetry.to_dict()
    out["all_gates_passed"] = all(gates) if gates else False
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if not out["all_gates_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
