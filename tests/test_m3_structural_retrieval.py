"""M3 unit tests: structural parent/child metadata, anaphoric prose expansion, and OCR box invariance through rotation."""

from __future__ import annotations

from src.ingestion.vn_narrative_index import (
    VnNarrativeChunk,
    _match_span_ocr_bboxes,
    _ocr_inventory_fingerprint,
    _ocr_offsets,
)
from src.ingestion.vn_pdf_parser import image_bbox_to_pdf_bbox, pdf_bbox_to_image_bbox
from src.retrieval.filing_sections import FilingSectionIndex, expand_anaphoric_passage, split_section_paragraphs


def test_filing_section_index_preserves_headers_units_row_groups_and_notes() -> None:
    chunks = [
        {
            "document_id": "ALPHA_2024_10K",
            "doc_name": "ALPHA_2024_10K",
            "page_number": 40,
            "chunk_id": "ALPHA_2024_10K_p0040_c000",
            "chunk_index": 0,
            "text": (
                "Alpha Corporation\n"
                "Consolidated Balance Sheets\n"
                "(In millions, except per share data)\n"
                "December 31, 2024 2023\n"
                "Current assets:\n"
                "Cash and cash equivalents $ 500 $ 400\n"
                "Total current assets 1,200 1,100\n"
            ),
        },
        {
            "document_id": "ALPHA_2024_10K",
            "doc_name": "ALPHA_2024_10K",
            "page_number": 40,
            "chunk_id": "ALPHA_2024_10K_p0040_c001",
            "chunk_index": 1,
            "text": (
                "Current liabilities:\n"
                "Short-term debt (Note 12) 200 150\n"
                "Total current liabilities 700 650\n"
            ),
        },
    ]
    idx = FilingSectionIndex(chunks)
    parents = idx.parents_for_document("ALPHA_2024_10K")
    assert len(parents) == 1
    p = parents[0]
    assert p.page_number == 40
    assert any("Consolidated Balance Sheets" in t for t in p.titles)
    assert any("millions" in u.lower() for u in p.units)
    assert "Current assets" in p.row_groups and "Current liabilities" in p.row_groups
    assert "(Note 12)" in p.notes
    assert p.child_chunk_ids == ("ALPHA_2024_10K_p0040_c000", "ALPHA_2024_10K_p0040_c001")


def test_anaphoric_prose_expansion_stays_within_section_boundaries() -> None:
    text = (
        "REVENUE OVERVIEW\n"
        "Product revenue grew 12% in FY2024 to $8.4 billion. This increase was primarily driven by higher cloud adoption.\n\n"
        "OPERATING EXPENSES\n"
        "This increase in operating costs reflected new data center leases.\n"
    )
    paras = split_section_paragraphs(text)
    assert "REVENUE OVERVIEW" in paras and "OPERATING EXPENSES" in paras

    # Positive control: attaches antecedent in the same section paragraph.
    expanded = expand_anaphoric_passage(text, "This increase was primarily driven by higher cloud adoption.")
    assert "Product revenue grew 12%" in expanded
    assert "higher cloud adoption" in expanded

    # Negative control: MUST NOT pull across the OPERATING EXPENSES heading!
    bounded = expand_anaphoric_passage(text, "This increase in operating costs reflected new data center leases.")
    assert "Product revenue" not in bounded
    assert "OPERATING EXPENSES" not in bounded
    assert "new data center leases" in bounded


def test_ocr_character_to_box_mapping_survives_rotation_and_cache_updates() -> None:
    texts = ["Ý kiến kiểm toán chấp nhận toàn phần.", "Báo cáo tài chính phản ánh trung thực và hợp lý."]
    boxes_v1 = [
        {"text": texts[0], "bbox_pdf": [10.0, 20.0, 200.0, 35.0]},
        {"text": texts[1], "bbox_pdf": [10.0, 40.0, 260.0, 55.0]},
    ]
    full_text = " ".join(texts)
    offsets = _ocr_offsets(full_text, boxes_v1)
    assert len(offsets) == 2
    chunk = VnNarrativeChunk(
        chunk_id="scan-c0",
        page_1based=5,
        chunk_index=0,
        text_orig=full_text,
        text_folded=full_text.casefold(),
        page_width=595.0,
        page_height=842.0,
        text_source="paddle_ocr",
        rotation=90,
        ocr_bboxes=tuple(tuple(b["bbox_pdf"]) for b in boxes_v1),
        ocr_box_ranges=tuple((a, b) for a, b, _ in offsets),
        ocr_box_texts=tuple(texts),
    )
    bbox, matched = _match_span_ocr_bboxes("trung thực và hợp lý", chunk)
    assert bbox == (10.0, 40.0, 260.0, 55.0)
    assert matched == ((10.0, 40.0, 260.0, 55.0),)

    # Coordinate roundtrip preserves canonical top-left PDF box geometry across landscape/portrait dimensions
    for pw, ph, iw, ih in ((595.0, 842.0, 1190, 1684), (842.0, 595.0, 1684, 1190)):
        px = pdf_bbox_to_image_bbox(bbox, page_width_pt=pw, page_height_pt=ph, image_width=iw, image_height=ih)
        rt = image_bbox_to_pdf_bbox(px, page_width_pt=pw, page_height_pt=ph, image_width=iw, image_height=ih)
        assert all(abs(a - b) < 1.0 for a, b in zip(bbox, rt))

    # Updating OCR box coordinates or rotation changes inventory fingerprint (forces clean index rebuild)
    fp1 = _ocr_inventory_fingerprint({5: {"raw_text": full_text, "rotation": 90, "boxes": boxes_v1}})
    boxes_v2 = [boxes_v1[0], {"text": texts[1], "bbox_pdf": [12.0, 42.0, 262.0, 57.0]}]
    fp2 = _ocr_inventory_fingerprint({5: {"raw_text": full_text, "rotation": 90, "boxes": boxes_v2}})
    assert fp1 != fp2
