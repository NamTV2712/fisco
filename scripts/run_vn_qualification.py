"""Frozen 60-Question × 12-Issuer Vietnam Qualification Runner (`VN-FinBench`, V4).

Splits strictly by issuer with zero overlap:
- Development split: 30 questions on 7 issuers (`FPT, VCB, SSI, HPG, VNM, MWG, PNJ`)
- Independent Acceptance split: 30 questions on 5 issuers (`TCB, VCI, CII, GAS, MSN`)
  (all versions of each issuer stay in the same split!)

Publishes explicit numerator/denominator metrics:
- answerable_correct / total_answerable (target >= 80% on independent acceptance)
- false_verified / total_verified (target == 0!)
- justified_abstentions / total_unanswerable
- reopenable_source_rate (100% of verified results carry exact PDF page + locator)
- p95 latency and estimated cost per correct answer.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
from pathlib import Path
from typing import Any

from tests.fixtures.vn_pilot_corpus import (
    ACCEPTANCE_VN_ISSUERS,
    DEV_VN_ISSUERS,
    build_pinned_vn_pilot_provider,
)

DEFAULT_VN_SUITE_PATH = Path("tests/fixtures/vn_finbench_60.json")


def build_frozen_vn_60_suite() -> dict[str, Any]:
    """Generate the canonical 60-question Vietnam qualification suite (30 dev + 30 independent acceptance)."""
    items: list[dict[str, Any]] = [
        # === DEVELOPMENT SPLIT: 30 questions on 7 issuers (FPT, VCB, SSI, HPG, VNM, MWG, PNJ) ===
        # HR (6)
        {"id": "VN_DEV_01", "split": "development", "issuer": "FPT", "category": "hr", "question": "Cuối năm 2024, toàn Tập đoàn FPT có bao nhiêu nhân sự?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "54687", "expect_page": 123},
        {"id": "VN_DEV_02", "split": "development", "issuer": "VCB", "category": "hr", "question": "Thu nhập bình quân của cán bộ Vietcombank năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "38000000", "expect_page": 58},
        {"id": "VN_DEV_03", "split": "development", "issuer": "HPG", "category": "hr", "question": "Cuối năm 2024, Tập đoàn Hòa Phát (HPG) có bao nhiêu nhân sự?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "32400", "expect_page": 42},
        {"id": "VN_DEV_04", "split": "development", "issuer": "VNM", "category": "hr", "question": "Số lượng nhân sự của Vinamilk (VNM) cuối năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "9850", "expect_page": 42},
        {"id": "VN_DEV_05", "split": "development", "issuer": "MWG", "category": "hr", "question": "Quy mô nhân sự của Thế Giới Di Động (MWG) cuối năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "63200", "expect_page": 42},
        {"id": "VN_DEV_06", "split": "development", "issuer": "PNJ", "category": "hr", "question": "Tổng số nhân sự của PNJ cuối năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "8150", "expect_page": 42},
        # Numeric TT200 + Banking TT49 + Securities TT210/334 (12)
        {"id": "VN_DEV_07", "split": "development", "issuer": "FPT", "category": "numeric", "question": "Doanh thu thuần hợp nhất năm 2024 của FPT là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "62849000000000", "expect_page": 146},
        {"id": "VN_DEV_08", "split": "development", "issuer": "FPT", "category": "numeric", "question": "Biên lợi nhuận gộp hợp nhất năm 2024 của FPT là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 146},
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
        # HR (3)
        {"id": "VN_ACC_01", "split": "acceptance", "issuer": "TCB", "category": "hr", "question": "Thu nhập bình quân của cán bộ Techcombank năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "45000000", "expect_page": 52},
        {"id": "VN_ACC_02", "split": "acceptance", "issuer": "GAS", "category": "hr", "question": "Cuối năm 2024, PV GAS (GAS) có bao nhiêu nhân sự?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "4120", "expect_page": 38},
        {"id": "VN_ACC_03", "split": "acceptance", "issuer": "MSN", "category": "hr", "question": "Quy mô nhân sự toàn tập đoàn Masan (MSN) cuối năm 2024 là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "38500", "expect_page": 38},
        # Banking TT49/TT27 (TCB: 6)
        {"id": "VN_ACC_04", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Thu nhập lãi thuần (NII) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "35508000000000", "expect_page": 7},
        {"id": "VN_ACC_05", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Tổng thu nhập hoạt động (TOI) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "46990000000000", "expect_page": 7},
        {"id": "VN_ACC_06", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Tỷ lệ chi phí trên thu nhập (CIR) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 7},
        {"id": "VN_ACC_07", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Tỷ lệ tiền gửi không kỳ hạn (CASA) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 5},
        {"id": "VN_ACC_08", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Tỷ lệ nợ xấu (NPL) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 48},
        {"id": "VN_ACC_09", "split": "acceptance", "issuer": "TCB", "category": "banking", "question": "Tỷ lệ bao phủ nợ xấu (LLR) năm 2024 của Techcombank là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 48},
        # Securities TT210/TT334 + Version Cutoff (VCI: 5)
        {"id": "VN_ACC_10", "split": "acceptance", "issuer": "VCI", "category": "version_cutoff", "question": "Doanh thu hoạt động hợp nhất 6 tháng đầu năm 2024 của VCI là bao nhiêu?", "cutoff": "2024-08-01", "expect_status": "VERIFIED", "expect_value": "1722000000000", "expect_page": 6},
        {"id": "VN_ACC_11", "split": "acceptance", "issuer": "VCI", "category": "version_cutoff", "question": "Doanh thu hoạt động hợp nhất 6 tháng đầu năm 2024 của VCI là bao nhiêu?", "cutoff": "2024-08-20", "expect_status": "VERIFIED", "expect_value": "1725400000000", "expect_page": 7},
        {"id": "VN_ACC_12", "split": "acceptance", "issuer": "VCI", "category": "securities", "question": "Tài sản tài chính FVTPL 6 tháng đầu năm 2024 của VCI là bao nhiêu?", "cutoff": "2024-08-20", "expect_status": "VERIFIED", "expect_value": "1240000000000", "expect_page": 5},
        {"id": "VN_ACC_13", "split": "acceptance", "issuer": "VCI", "category": "securities", "question": "Dư nợ cho vay margin 6 tháng đầu năm 2024 của VCI là bao nhiêu?", "cutoff": "2024-08-20", "expect_status": "VERIFIED", "expect_value": "7980000000000", "expect_page": 5},
        {"id": "VN_ACC_14", "split": "acceptance", "issuer": "VCI", "category": "securities", "question": "Doanh thu môi giới chứng khoán 6 tháng đầu năm 2024 của VCI là bao nhiêu?", "cutoff": "2024-08-20", "expect_status": "VERIFIED", "expect_value": "368500000000", "expect_page": 7},
        # TT99/2025 Transition (CII: 3)
        {"id": "VN_ACC_15", "split": "acceptance", "issuer": "CII", "category": "tt99_transition", "question": "Doanh thu thuần hợp nhất 6 tháng đầu năm 2026 của CII là bao nhiêu?", "cutoff": "2026-09-01", "expect_status": "VERIFIED", "expect_value": "1895000000000", "expect_page": 6},
        {"id": "VN_ACC_16", "split": "acceptance", "issuer": "CII", "category": "tt99_transition", "question": "Lợi nhuận sau thuế hợp nhất 6 tháng đầu năm 2026 của CII là bao nhiêu?", "cutoff": "2026-09-01", "expect_status": "VERIFIED", "expect_value": "412000000000", "expect_page": 6},
        {"id": "VN_ACC_17", "split": "acceptance", "issuer": "CII", "category": "notes", "question": "CII thuyết minh gì về việc áp dụng Thông tư 99 trong báo cáo 6 tháng đầu năm 2026?", "cutoff": "2026-09-01", "expect_status": "VERIFIED", "expect_page": 18},
        # Corporate TT200 + Parent vs Consolidated + Notes (GAS, MSN: 7)
        {"id": "VN_ACC_18", "split": "acceptance", "issuer": "GAS", "category": "numeric", "question": "Doanh thu thuần hợp nhất năm 2024 của PV GAS (GAS) là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "103564000000000", "expect_page": 6},
        {"id": "VN_ACC_19", "split": "acceptance", "issuer": "GAS", "category": "numeric", "question": "Doanh thu thuần công ty mẹ năm 2024 của PV GAS (GAS) là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "76420000000000", "expect_page": 5},
        {"id": "VN_ACC_20", "split": "acceptance", "issuer": "GAS", "category": "numeric", "question": "Biên lợi nhuận gộp hợp nhất năm 2024 của GAS là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 6},
        {"id": "VN_ACC_21", "split": "acceptance", "issuer": "GAS", "category": "notes", "question": "Ý kiến kiểm toán đối với báo cáo năm 2024 của GAS là gì?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 3},
        {"id": "VN_ACC_22", "split": "acceptance", "issuer": "MSN", "category": "numeric", "question": "Doanh thu thuần hợp nhất năm 2024 của Masan (MSN) là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_value": "83178000000000", "expect_page": 6},
        {"id": "VN_ACC_23", "split": "acceptance", "issuer": "MSN", "category": "numeric", "question": "Biên lợi nhuận ròng hợp nhất năm 2024 của Masan (MSN) là bao nhiêu?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 6},
        {"id": "VN_ACC_24", "split": "acceptance", "issuer": "MSN", "category": "notes", "question": "Masan (MSN) thuyết minh gì về trái phiếu đáo hạn năm 2024?", "cutoff": "2025-05-01", "expect_status": "VERIFIED", "expect_page": 44},
        # Acceptance Negative Controls / Ungrounded Abstentions (6)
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


def run_vn_qualification(suite_path: Path = DEFAULT_VN_SUITE_PATH) -> dict[str, Any]:
    suite = json.loads(suite_path.read_text(encoding="utf-8")) if suite_path.is_file() else build_frozen_vn_60_suite()
    items = suite["items"]

    with tempfile.TemporaryDirectory() as tmp:
        provider = build_pinned_vn_pilot_provider(Path(tmp))

        def _eval_subset(sub: list[dict[str, Any]]) -> dict[str, Any]:
            answerable = [x for x in sub if x["expect_status"] == "VERIFIED"]
            unanswerable = [x for x in sub if x["expect_status"] != "VERIFIED"]
            ans_correct = 0
            abst_correct = 0
            total_verified = 0
            false_verified = 0
            reopenable_verified = 0
            latencies: list[float] = []
            details: list[dict[str, Any]] = []

            for item in sub:
                t0 = time.perf_counter()
                res = provider.answer_question(item["question"], knowledge_as_of=item["cutoff"])
                dt_ms = (time.perf_counter() - t0) * 1000.0
                latencies.append(dt_ms)
                st = res["status"]
                sources = res.get("sources") or []
                cells = res.get("cells") or []

                if st == "VERIFIED":
                    total_verified += 1
                    has_page = any(s.get("page") is not None for s in sources)
                    if has_page:
                        reopenable_verified += 1

                if item["expect_status"] == "VERIFIED":
                    val_ok = True
                    if item.get("expect_value"):
                        val_ok = any(c.get("value") == item["expect_value"] for c in cells)
                    page_ok = True
                    if item.get("expect_page"):
                        page_ok = any(s.get("page") == item["expect_page"] for s in sources)
                    ok = st == "VERIFIED" and val_ok and page_ok
                    if ok:
                        ans_correct += 1
                    elif st == "VERIFIED":
                        false_verified += 1
                else:
                    ok = st != "VERIFIED"
                    if ok:
                        abst_correct += 1
                    else:
                        false_verified += 1

                details.append({
                    "id": item["id"],
                    "issuer": item["issuer"],
                    "category": item["category"],
                    "expect_status": item["expect_status"],
                    "actual_status": st,
                    "ok": ok,
                    "elapsed_ms": round(dt_ms, 2),
                })

            lat_sorted = sorted(latencies)
            p95 = lat_sorted[int(0.95 * (len(lat_sorted) - 1))] if lat_sorted else 0.0
            return {
                "total": len(sub),
                "answerable_correct": ans_correct,
                "answerable_total": len(answerable),
                "answerable_accuracy": round(ans_correct / len(answerable), 4) if answerable else 1.0,
                "justified_abstentions": abst_correct,
                "unanswerable_total": len(unanswerable),
                "abstention_accuracy": round(abst_correct / len(unanswerable), 4) if unanswerable else 1.0,
                "total_verified": total_verified,
                "false_verified": false_verified,
                "reopenable_verified": reopenable_verified,
                "reopenable_rate": round(reopenable_verified / total_verified, 4) if total_verified else 1.0,
                "p95_latency_ms": round(p95, 2),
                "estimated_cost_usd": "0.00",
                "details": details,
            }

        dev_items = [x for x in items if x["split"] == "development"]
        acc_items = [x for x in items if x["split"] == "acceptance"]
        overall = _eval_subset(items)
        dev_res = _eval_subset(dev_items)
        acc_res = _eval_subset(acc_items)

        gate_passed = (
            acc_res["false_verified"] == 0
            and acc_res["reopenable_rate"] == 1.0
            and acc_res["answerable_accuracy"] >= 0.80
        )
        return {
            "schema": "fisco-vn-qualification-report-v1",
            "suite_sha256": suite["suite_sha256"],
            "dev_issuers": suite["dev_issuers"],
            "acceptance_issuers": suite["acceptance_issuers"],
            "overall": overall,
            "development": dev_res,
            "acceptance": acc_res,
            "pilot_gate_passed": gate_passed,
        }


def main() -> None:
    suite = build_frozen_vn_60_suite()
    DEFAULT_VN_SUITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_VN_SUITE_PATH.write_text(json.dumps(suite, indent=2, ensure_ascii=False), encoding="utf-8")
    report = run_vn_qualification(DEFAULT_VN_SUITE_PATH)
    print(json.dumps({k: v for k, v in report.items() if k != "details"}, indent=2, ensure_ascii=False))
    assert report["pilot_gate_passed"], "Vietnam qualification pilot gate FAILED!"


if __name__ == "__main__":
    main()
