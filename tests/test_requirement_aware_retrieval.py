"""WP5 tests: requirement-aware retrieval, non-clipping excerpts, follow-up allocation, and usage accounting."""

from __future__ import annotations

from src.retrieval.operand_coverage import Requirement, bindings, row_context, select_evidence
from src.runtime.evidence_gated_llm_reader import _retrieve_followup_pages


def test_row_context_never_clips_numeric_value_after_row_label():
    filler = "\n".join(f"Other line item {i:02d} ...................... {100 + i}  {90 + i}" for i in range(60))
    raw = (
        "ACME SYSTEMS INC.\n"
        "CONSOLIDATED BALANCE SHEETS\n"
        "(In thousands)\n"
        "As of November 30, 2015 and 2014\n"
        "2015        2014\n"
        + filler
        + "\nTotal current liabilities .................................... $ 2,213,556   $ 1,980,000\n"
        "Total liabilities ............................................   5,000,000     4,500,000\n"
    )
    needs = (Requirement("current_liabilities", "2015"),)
    excerpt = row_context(raw, needs, 2400, raw[:2400])
    assert "2015" in excerpt
    assert "Total current liabilities" in excerpt
    assert "2,213,556" in excerpt


def test_followup_admits_all_exact_requested_pages_before_neighbors_and_permits_expanded_reread():
    class _StubRetriever:
        def get_source_page(self, doc, pg):
            return f"Page {pg + 1} of {doc} with merchandise inventories 5,409 and full details. " + ("x " * 1800)

        def get_page_chunks(self, doc, pg):
            return [{"document_id": doc, "doc_name": doc, "page_number": pg, "text": f"Page {pg + 1}"}]

    class _StubScope:
        documents = ("DOC_A",)
        pinned_document = None
        allowed_documents = None

        def contains(self, ch):
            return ch.get("document_id") == "DOC_A"

    # Requesting 3 exact pages (50, 51, 52) must admit ALL 3 before neighbors
    req_pages = [
        {"document_id": "DOC_A", "page_1based": 50},
        {"document_id": "DOC_A", "page_1based": 51},
        {"document_id": "DOC_A", "page_1based": 52},
    ]
    res = _retrieve_followup_pages(
        _StubRetriever(),
        _StubScope(),  # type: ignore[arg-type]
        target_docs=("DOC_A",),
        follow_up_queries=[],
        requested_pages=req_pages,
        already_seen={( "DOC_A", 10)},
        max_new_pages=3,
    )
    assert [r["page_1based"] for r in res] == [50, 51, 52]

    # Re-requesting an already-seen page (delta=0) returns an expanded excerpt window
    reread = _retrieve_followup_pages(
        _StubRetriever(),
        _StubScope(),  # type: ignore[arg-type]
        target_docs=("DOC_A",),
        follow_up_queries=[],
        requested_pages=[{"document_id": "DOC_A", "page_1based": 11}],
        already_seen={("DOC_A", 10)},
        max_new_pages=2,
        max_chars_per_page=1000,
    )
    assert len(reread) >= 1
    assert reread[0]["page_1based"] == 11
    assert len(reread[0]["excerpt"]) > 1000


def test_select_evidence_prioritizes_cell_bound_statement_pages():
    class _FakeCell:
        def __init__(self, pg, metric, period, val):
            self.page_0based = pg
            self.canonical_metric = metric
            self.fiscal_period = period
            self.printed_value = val

    class _FakeCellIndex:
        def cells_for_document(self, doc):
            return (
                _FakeCell(58, "current_liabilities", "FY2015", "2,213,556"),
                _FakeCell(62, "operating_cash_flow", "FY2015", "1,469,502"),
            )

    pages = [
        {"document_id": "DOC_A", "page_0based": i, "excerpt": f"Narrative page {i} about business"}
        for i in range(15)
    ]
    pages.append({"document_id": "DOC_A", "page_0based": 58, "excerpt": "Total current liabilities $ 2,213,556"})
    pages.append({"document_id": "DOC_A", "page_0based": 62, "excerpt": "Operating activities $ 1,469,502"})

    reqs = (Requirement("current_liabilities", "2015"), Requirement("cash_from_operations", "2015"))
    bound_58 = bindings(reqs, pages[-2], cell_index=_FakeCellIndex())
    assert Requirement("current_liabilities", "2015") in bound_58

    selected, missing = select_evidence(reqs, pages, limit=4, cell_index=_FakeCellIndex())
    selected_pgs = {p["page_0based"] for p in selected}
    assert {58, 62}.issubset(selected_pgs)
    assert missing == ()
