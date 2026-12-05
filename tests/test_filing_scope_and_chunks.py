from datetime import date

from src.agent.complexity_router import ComplexityRouter, CorpusMap
from src.agent.specialist_graph import SpecialistResearchGraph
from src.ingestion.vn_narrative_index import (
    VnNarrativeChunk, _chunk_ranges, _match_span_ocr_bboxes, _native_sections,
    _ocr_inventory_fingerprint, _split_vietnamese_sentences,
)
from src.local_research import public_result
from src.research.filing_scope import FilingScope
from src.runtime.sec_frozen_variance import try_answer_frozen_sec_margin_variance


def test_relative_year_columns_use_the_independently_pinned_filing_year():
    from scripts.run_filing_evidence_replay import fiscal_column_matches
    case = {"source_id": "MWG_FY2024_HOSE_AUDITED", "year": 2024}
    assert fiscal_column_matches("Năm nay", case)
    assert fiscal_column_matches("Năm trước", dict(case, year=2023))
    assert not fiscal_column_matches("Năm trước", case)
    assert not fiscal_column_matches("2024 và 2023", case)
    assert not fiscal_column_matches("Năm nay", dict(case, source_id="private_upload"))


class CandidateRetriever:
    supports_document_scope = True

    def __init__(self, chunks):
        self.chunks = chunks

    def retrieve(self, query, *, top_k, **filters):
        # Intentionally ignore the requested document to exercise the release boundary.
        return self.chunks[:top_k]


def chunk(doc, company, i, text):
    return dict(doc_name=doc, document_id=doc, company=company, chunk_id=f"{doc}-c00{i}",
                chunk_index=i, page_number=26, filing_date="2023-02-09", text=text)


def test_amex_rejects_other_issuers_statement_even_with_permissive_adapter():
    question = "Does AMEX have an improving operating margin profile as of 2022?"
    false = chunk("BESTBUY_2022_10K", "Best Buy", 0, "(Percent of sales) 2022 2021\nOperating margin 20 % 10 %")
    right = chunk("AMERICANEXPRESS_2022_10K", "American Express", 0, "Table of contents")
    corpus = CorpusMap.from_chunks([right, false])
    result = SpecialistResearchGraph(router=ComplexityRouter(corpus), retriever=CandidateRetriever([false])).run(question)
    assert result.status == "ABSTAIN" and not result.citation_evidence_ids
    assert try_answer_frozen_sec_margin_variance(question, [false])["status"] == "ABSTAIN"
    assert not FilingScope.resolve(question, corpus, pinned_document=false["document_id"]).documents
    assert not FilingScope.resolve(question, corpus, published_by=date(2023, 1, 1)).contains(right)


def test_3m_ledger_cells_and_public_claims_are_stable_under_reversed_retrieval():
    q = "What drove operating margin change as of FY2022 for 3M?"
    table = chunk("3M_2022_10K", "3M", 0, "(Percent of net sales) 2022 2021 Change\n"
                  "Selling, general and administrative expenses (SG&A) 26.5 20.4 6.1\nOperating income margin 19.1 % 20.8 %")
    note = chunk("3M_2022_10K", "3M", 1, "SG&A, measured as a percent of sales, increased in 2022 when compared to the same period last year. "
                 "SG&A was impacted by increased litigation costs related to Combat Arms Earplugs.")
    for ordered in ([table, note], [note, table]):
        graph = SpecialistResearchGraph(router=ComplexityRouter(CorpusMap.from_chunks(ordered)), retriever=CandidateRetriever(ordered))
        output = graph.run(q)
        assert output.status == output.verification.disposition == "VERIFIED" and "-170 bps" in output.answer
        facts = [r for r in output.ledger_snapshot.evidence_records if r.row_label == "Operating income margin"]
        assert {(r.chunk_id, r.fiscal_period, r.table_column, r.raw_value) for r in facts} == {
            (table["chunk_id"], "FY2021", 1, "20.8"), (table["chunk_id"], "FY2022", 0, "19.1")}
        published = public_result(output)
        assert published["verification"]["claims"] and all(c["source_ids"] for c in published["verification"]["claims"])
        assert all(c.request_id == output.request_id for c in output.ledger_snapshot.calculations)
        assert graph.run(q.replace("FY2022", "Q1 2022")).status == "ABSTAIN"


def test_same_industry_same_year_competitor_is_not_an_operand(tmp_path):
    from src.ingestion.vn_pdf_store import VnPilotCache
    from src.runtime.vietnam_provider import VietnamVasProvider
    q = "Does Apple have an improving operating margin profile as of 2022?"
    competitor = chunk("MICROSOFT_2022_10K", "Microsoft", 0, "(Percent of sales) 2022 2021\nOperating margin 20 % 10 %")
    assert try_answer_frozen_sec_margin_variance(q, [competitor])["status"] == "ABSTAIN"
    cache = VnPilotCache(tmp_path / "vn")
    result = VietnamVasProvider(cache=cache).answer_question("Thu nhập lãi thuần 2024 của TCB là bao nhiêu?",
                                                            selected_source_id="VCB_FY2024_ANNUAL")
    assert result["status"] == "ABSTAIN" and not result["sources"]
    assert "pinned_issuer_mismatch" in result["verification"]["reason_codes"]


def test_vietnamese_boundaries_length_and_ocr_geometry():
    assert _split_vietnamese_sentences("Có 54.687 người năm 2024. Năm sau.") == ["Có 54.687 người năm 2024.", "Năm sau."]
    paragraph = " ".join(["vốn"] * 520)
    assert all(len(paragraph[a:b].split()) <= 230 for a, b in _chunk_ranges(paragraph, 160, 230, 1))
    assert len(list(_native_sections("Kết thúc năm 2024.\nĐịnh hướng sản phẩm Made\nby FPT\nNăm sau có sản phẩm mới."))) == 2
    box = (10., 11., 20., 22.)
    item = VnNarrativeChunk("id", 1, 0, "một hai một", "mot hai mot", ocr_bboxes=(box,), ocr_box_ranges=((4, 7),))
    assert _match_span_ocr_bboxes("hai", item) == (box, (box,))
    assert _match_span_ocr_bboxes("một", item) == _match_span_ocr_bboxes("khác", item) == (None, ())
    assert _ocr_inventory_fingerprint({1: {"raw_text":"hai","boxes":[{"bbox":box}]}}) != _ocr_inventory_fingerprint(
        {1: {"raw_text":"hai","boxes":[{"bbox":(11., 11., 20., 22.)}]}})


def test_ir_balance_sheet_uses_the_printed_registrant_and_physical_child(tmp_path):
    import hashlib
    import json
    import numpy as np
    from src.retrieval.frozen_dense import FrozenDenseRetriever
    from src.retrieval.pdf_page_cache import FrozenPdfPages

    doc = "EXAMPLE_2024_10K"
    title = "Example Corporation\nConsolidated Balance Sheets\n(in millions)\nDecember 31, 2024 2023\n"
    table = "Assets\nCurrent assets:\nCash and cash equivalents $ 10 $ 9\nTotal current assets $ 30 $ 28\nTotal assets $ 55 $ 50"
    question = "How much were Example Corporation's total current assets at the end of FY2024 in USD millions?"

    def answer(registrant, child):
        parent = title.replace("Example Corporation", registrant)
        p = tmp_path / "pages.jsonl"
        p.write_bytes(json.dumps(dict(doc_name=doc, page_number=0, text=parent + "\n" + table)).encode() + b"\n")
        pages = FrozenPdfPages(p, expected_sha256="sha256:" + hashlib.sha256(p.read_bytes()).hexdigest())
        chunks = [dict(chunk(doc, "Example Corporation", i, text), page_number=0, doc_type="10k",
                       source_url="https://example.com/ir/report.pdf", reporting_periods=["2024"])
                  for i, text in enumerate((parent + "Other current assets $ 30 $ 28", child))]
        class Encoder:
            def embed_query(self, query):
                return [1.]
        ret = FrozenDenseRetriever(chunks, np.ones((2, 1)), Encoder(), pdf_pages=pages)
        graph = SpecialistResearchGraph(router=ComplexityRouter(CorpusMap.from_chunks(chunks)), retriever=ret)
        return public_result(graph.run(question))

    result = answer("Example Corporation", table)
    assert result["status"] == "VERIFIED"
    claim, = result["verification"]["claims"]
    source, = [s for s in result["sources"] if s["id"] in claim["source_ids"]]
    assert source["chunk_id"].endswith("c001") and source["table_column"] == 0
    assert source["table_row"] == 8 and source["period"] == "FY2024" and source["value"] == "$ 30"
    assert answer("Example Corporation Bank Subsidiary", table)["status"] == "ABSTAIN"
    assert answer("Example Corporation", "Other assets $ 30 $ 28")["status"] == "ABSTAIN"


def test_item8_cover_requires_matching_registrant_and_an_unnamed_primary_statement():
    from src.decision.statement_columns import item8_statement_date
    cover = ("FORM 10-K\nFor the fiscal year ended June 30, 2024\nCommission File Number 001-12345\n"
             "Example Corporation\n(Exact name of registrant as specified in its charter)")
    page = "Table of Contents\nPART II\nItem 8. Financial Statements and Supplementary Data\nIncome Statements"
    assert item8_statement_date(cover, page, ("Example",)) == date(2024, 6, 30)
    assert item8_statement_date(cover, page, ("Other Issuer",)) is None
    assert item8_statement_date(cover, page.replace("Income Statements", "Subsidiary Inc.\nIncome Statements"), ("Example",)) is None
    assert item8_statement_date(cover.replace("10-K", "10-K/A"), page, ("Example",)) is None


def test_ocr_section_offsets_and_cached_table_units():
    from src.ingestion.vn_narrative_index import _ocr_offsets, _ocr_sections
    from src.ingestion.vn_table_extractor import ExtractedTableDocument, _detect_unit_from_header
    from decimal import Decimal
    texts = ["Ý kiến của chúng tôi về báo cáo tài chính năm nay.", "Vấn đề khác",
             "Một đơn vị khác đã kiểm toán báo cáo tài chính năm trước."]
    boxes = [dict(text=t, bbox_pdf=[10, y, 200, y + 10]) for t, y in zip(texts, (10, 30, 50))]
    text = " ".join(texts)
    offsets = _ocr_offsets(text, boxes)
    sections = list(_ocr_sections(text, offsets))
    assert sections == [(0, texts[0]), (offsets[1][0], " ".join(texts[1:]))]
    assert all(text[pos:pos + len(section)] == section for pos, section in sections)
    assert _detect_unit_from_header("Đơn vị tính: Triệu VND") == (Decimal("1000000"), "triệu đồng")
    record = dict(record_id="row", content_sha256="doc", page_index0=0, page_1based=1, statement_kind="B01",
                  column_header="31.12.2024 VND 83.177.720 83.177.720", raw_text="83.177.720",
                  decimal_value="83177720000000", unit_multiplier="1000000", unit_label="VND")
    cached = ExtractedTableDocument.from_dict(dict(cache_key="k", content_sha256="doc", parser_version="1",
        model_fingerprint="1", rules_version="1", cells=[record]))
    assert cached.cells[0].unit_label == "triệu đồng" and cached.cells[0].raw_text == "83.177.720"
    assert cached.cells[0].column_header == "31.12.2024"


def test_visible_answer_binds_amount_to_issuer_period_and_source():
    from src.evaluation.visible_vn import visible_vn_answer_matches
    span = "Doanh thu (2024): 12.345 triệu đồng"
    result = dict(status="VERIFIED", cells=[dict(ticker="ABC", fiscal_period="FY2024", display_value="12.345 triệu đồng")],
                  sources=[dict(quoted_span=span, citation=1)], answer="Doanh thu ABC FY2024 là 12.345 triệu đồng [Source 1].")
    assert visible_vn_answer_matches({}, result)
    assert visible_vn_answer_matches({}, dict(result, answer="ABC revenue in FY2024 was VND 12,345 million [Source 1]."))
    for wrong in ("12.345 đồng", "0 đồng", "12.345 tỷ đồng"):
        assert not visible_vn_answer_matches({}, dict(result, answer=result["answer"].replace("12.345 triệu đồng", wrong)))
    assert not visible_vn_answer_matches({}, dict(result, answer=result["answer"] + " Doanh nghiệp đã đóng cửa."))
    narrative = dict(status="VERIFIED", cells=[], sources=[dict(citation=1, page=2, quoted_span="Văn bản gốc.")])
    assert visible_vn_answer_matches({}, dict(narrative, answer="- Trang 2 [Source 1]: “Văn bản gốc.”"))
    assert not visible_vn_answer_matches({}, dict(narrative, answer="- Trang 3 [Source 1]: “Văn bản gốc.”"))


def test_margin_applicability_rejects_an_appended_percent_and_accepts_equivalent_wording():
    from src.evaluation.filing_dev import _judge_margin, _visible_claim_tokens
    label = {"answer": "Performance is not measured through operating margin"}
    answer = "Operating margin is not reported on the income statement. [Source 1]"
    assert _judge_margin(label, answer)
    assert _visible_claim_tokens(answer) == _visible_claim_tokens(answer.replace("is not reported", "was not disclosed"))
    fake = answer + " In FY2022 operating margin was 95%."
    assert not _judge_margin(label, fake)
    assert _visible_claim_tokens(fake) != _visible_claim_tokens(answer)
