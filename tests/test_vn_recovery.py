"""Regression tests for numbered disclosures, scanned tables and additive recovery."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.ingestion.vn_loan_quality import loan_quality_cells
from src.ingestion.vn_narrative_index import (
    _fold_narrative_query,
    _project_detail_score,
    _named_passage,
    _numbered_name,
)
from src.ingestion.vn_pdf_parser import VnOcrBox, VnOcrPageResult
from src.ingestion.vn_recovery import merge_verified
from src.ingestion.vn_table_extractor import _split_scanned_codes, _vnd_display


def box(text, x, y, right):
    bounds = (x, y, right, y + 10)
    return VnOcrBox(text, bounds, bounds, 0.99)


def bank_page():
    boxes = [
        box("Phân tích chất lượng nợ cho vay", 48, 100, 229),
        box("31/12/2021", 300, 120, 366),
        box("Triệu VND", 303, 135, 366),
        box("31/12/2020", 405, 120, 471),
        box("Triệu VND", 403, 135, 471),
    ]
    for i, (name, amount) in enumerate(
        zip(
            (
                "Nợ đủ tiêu chuẩn",
                "Nợ cần chú ý",
                "Nợ dưới tiêu chuẩn",
                "Nợ nghi ngờ",
                "Nợ có khả năng mất vốn",
                "Tổng cộng",
            ),
            ("180.000", "8.000", "2.000", "4.000", "6.000", "200.000"),
            strict=True,
        )
    ):
        y = 160 + i * 17
        boxes.extend(
            [box(name, 50, y, 243), box(amount, 310, y, 366), box("9.999", 414, y, 471)]
        )
    return VnOcrPageResult("test", 7, 600, 800, 0, 1200, 1600, 144, tuple(boxes))


def extract(page, *, end="2021-12-31", scope="consolidated", mismatch=False):
    def crop(image, *, bbox, **kwargs):
        amount = next(b.text for b in page.boxes if b.bbox_pdf == bbox)
        value = Decimal(amount.replace(".", ""))
        return SimpleNamespace(
            parsed_value=value + int(mismatch),
            raw_text=amount,
            confidence=0.99,
            blurred_or_occluded=False,
        )

    engine = SimpleNamespace(
        render_page_image=lambda *args, **kwargs: (None, 600, 800, 0),
        read_region_from_image=crop,
    )
    return loan_quality_cells(
        page,
        pdf=Path("example.pdf"),
        sha="abc",
        period_end=end,
        scope=scope,
        engine=engine,
    )


def test_credit_quality_reconciles_five_rows_and_uses_the_dated_column():
    npl, total = extract(bank_page())
    assert Decimal(npl.decimal_value) / Decimal(total.decimal_value) == Decimal("0.06")
    assert npl.raw_text == "2.000 + 4.000 + 6.000"
    assert npl.period_end == total.period_end == "2021-12-31"
    assert npl.bbox == (310, 194, 366, 238)
    assert total.decimal_value == "200000000000"
    assert npl.reocr_checked and total.reocr_checked


@pytest.mark.parametrize(
    "idx,text",
    [(2, "USD"), (5, "Nợ nghi ngờ"), (12, "2.001"), (21, "200.001"), (6, "18,00")],
)
def test_inconsistent_credit_quality_table_must_not_release(idx, text):
    page = bank_page()
    boxes = list(page.boxes)
    boxes[idx] = replace(boxes[idx], text=text)
    assert not extract(replace(page, boxes=tuple(boxes)))


def test_wrong_period_scope_and_conflicting_crops_are_rejected():
    page = bank_page()
    assert not extract(page, end="2022-12-31")
    assert not extract(page, scope="as_labeled_in_section")
    assert not extract(page, mismatch=True)


def test_recovery_preserves_verified_cells_and_rejects_conflicting_columns():
    npl, total = extract(bank_page())
    before = {"content_sha256": "abc", "cells": [total.to_dict()]}
    assert merge_verified(before, [npl, replace(total, decimal_value="123")]) == before
    assert merge_verified(before, [npl, npl]) == before
    assert merge_verified(before, [replace(npl, content_sha256="other")]) == before
    after = merge_verified(before, [npl, total])
    assert after["cells"] == [total.to_dict(), npl.to_dict()]
    assert merge_verified(after, [npl, total]) == after
    assert before["cells"] == [total.to_dict()]


def test_numbered_name_requires_exact_match_and_stops_at_the_next_project():
    anchor = _numbered_name("Tiến độ khu công nghiệp Bình Minh 3 năm 2021?")
    assert anchor == "binh minh 3"
    chunk = SimpleNamespace(text_folded="binh minh 2", text_orig="Bình Minh 2")
    assert _numbered_name("tiến độ bình minh 3", [chunk]) == anchor
    assert _named_passage("Bình Minh 30. Bình Minh 2.", anchor) is None
    text = "Bình Minh 2 đã đóng. Bình Minh 3 dự kiến khởi công. Bình Minh 4 đang xây."
    assert _named_passage(text, anchor) == "Bình Minh 3 dự kiến khởi công."
    assert _numbered_name("Doanh thu Bình Minh 2024?") is None
    assert _numbered_name("Bình Minh 3.5 tỷ đồng") is None


def test_code_split_requires_alignment_and_repeated_anchors():
    boxes = tuple(
        box(s, 60, 180 + i * 20, 205)
        for i, s in enumerate(
            [
                "10 3. Doanh thu thuần",
                "11 4. Giá vốn",
                "205. Lợi nhuận gộp",
                "30 11. Lợi nhuận",
            ]
        )
    )
    page = replace(bank_page(), boxes=boxes)
    assert [b.text for b in _split_scanned_codes(page, "B02")][::2] == [
        "10",
        "11",
        "20",
        "30",
    ]
    assert _split_scanned_codes(replace(page, boxes=boxes[:1]), "B02") == list(
        boxes[:1]
    )
    assert _vnd_display("123.456,789") == "123.456.789"
    assert _vnd_display("123.456,78") == "123.456,78"


@pytest.mark.parametrize("omit,expected", [(None, "VERIFIED"), (3, "ABSTAIN")])
def test_bank_without_income_subtotal_requires_every_component(omit, expected):
    from src.ingestion.vn_sector_ocr_extractors import (
        parse_and_verify_scanned_banking_b03_page,
    )

    boxes = [
        box("B03/TCTD-HN", 235, 40, 340),
        box("Hợp nhất", 100, 56, 184),
        box("2021", 405, 110, 440),
        box("2020", 495, 110, 530),
        box("triệu đồng", 390, 125, 440),
    ]
    labels = [
        "Thu nhập lãi thuần",
        "Lãi thuần từ hoạt động dịch vụ",
        "Lãi thuần từ kinh doanh ngoại hối",
        "Lãi từ mua bán chứng khoán kinh doanh",
        "Lãi từ mua bán chứng khoán đầu tư",
        "Lãi thuần từ hoạt động khác",
        "Thu nhập từ góp vốn, mua cổ phần",
        "Chi phí hoạt động",
        "Lợi nhuận thuần từ hoạt động kinh doanh trước chi phí dự phòng",
    ]
    for i, label in enumerate(labels):
        if omit == i:
            continue
        value = "1.000" if i < 7 else ("(2.000)" if i == 7 else "5.000")
        y = 165 + i * 22
        boxes.extend(
            (box(label, 50, y, 299), box(value, 400, y, 440), box(value, 490, y, 530))
        )

    def crop(image, *, bbox, **kwargs):
        raw = next(b.text for b in boxes if b.bbox_pdf == bbox)
        return SimpleNamespace(
            parsed_value=Decimal(-2000 if "(" in raw else 1000),
            raw_text=raw,
            confidence=0.99,
            blurred_or_occluded=False,
        )

    records, _ = parse_and_verify_scanned_banking_b03_page(
        replace(bank_page(), boxes=tuple(boxes)),
        full_pil_img=None,
        ocr_engine=SimpleNamespace(read_region_from_image=crop),
        content_sha256="abc",
    )
    assert [r.verification_status for r in records if r.line_code == "B03_VIII"] == [
        expected,
        expected,
    ]


def test_project_details_rank_measurements_of_the_subject_above_adjacent_equipment():
    q = _fold_narrative_query("Binh Minh 3 design capacity and construction progress")
    name = "binh minh 3"

    def score(text):
        return _project_detail_score(q, _fold_narrative_query(text), name)

    assert score("Bình Minh 3 công suất 100 tấn.") > score(
        "Bình Minh 3 đang thi công. Máy phát công suất 12 MW."
    )
    assert score("Tiến độ Bình Minh 3 quý I/2020 và quý II/2021") > score(
        "Tiến độ Bình Minh 3 quý I/2020"
    )
