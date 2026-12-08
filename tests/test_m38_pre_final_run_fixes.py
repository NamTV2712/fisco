"""Regression tests for the 4 pre-final-run general fixes ($0.00 offline)."""

from __future__ import annotations

from src.decision.capability_registry import detect_capability_operation
from src.research.corpus_map import CorpusMap
from src.research.filing_scope import FilingScope
from src.runtime.evidence_gated_llm_reader import (
    _SYSTEM_PROMPT,
    _retrieve_candidate_pages,
)


def test_ebitdax_interest_coverage_escalates_while_standard_and_mgm_stay_deterministic() -> None:
    """Custom EBITDAX/EBITDA coverage escalates to LLM reader; standard EBIT & MGM EBITDAR stay deterministic."""
    # Custom EBITDAX variant -> MUST NOT be intercepted by EBIT interest_coverage op
    m_ebitdax = detect_capability_operation(
        "Interest coverage ratio (calculation with EBITDAX)? Filing context: Devon Energy Corporation (DVN), Form 10-K for FY2024."
    )
    assert m_ebitdax is None

    # Standard EBIT interest coverage -> stays deterministic
    m_std = detect_capability_operation(
        "What is PepsiCo's FY2022 interest coverage ratio (Operating Profit / Net interest expense)?"
    )
    assert m_std is not None and m_std.operation_id == "user_defined_ratio"

    # MGM Adjusted EBIT / annual interest expense -> stays deterministic
    m_mgm = detect_capability_operation(
        "What was MGM Resorts' FY2022 adjusted EBIT divided by annual interest expense?"
    )
    assert m_mgm is not None and m_mgm.operation_id == "user_defined_ratio"


def test_balanced_three_statement_and_cover_p0_p1_pinning() -> None:
    """Balanced pinning includes 1 IS + 1 BS + 1 CF AND both cover pages (0 and 1) for shares outstanding."""
    chunks = [
        {"chunk_id": "c0", "document_id": "ACME_2024_10K", "doc_name": "ACME_2024_10K", "company": "Acme Corp", "ticker": "ACME", "page_number": 0, "text": "FORM 10-K Annual Report Acme Corp"},
        {"chunk_id": "c1", "document_id": "ACME_2024_10K", "doc_name": "ACME_2024_10K", "company": "Acme Corp", "ticker": "ACME", "page_number": 1, "text": "As of February 13, 2025, Acme Corp had 553,926,330 shares of common stock outstanding."},
        {"chunk_id": "c20", "document_id": "ACME_2024_10K", "doc_name": "ACME_2024_10K", "company": "Acme Corp", "ticker": "ACME", "page_number": 20, "text": "Risk factors production taxes narrative without financial tables."},
        {"chunk_id": "c62", "document_id": "ACME_2024_10K", "doc_name": "ACME_2024_10K", "company": "Acme Corp", "ticker": "ACME", "page_number": 62, "text": "Consolidated Statements of Income and Comprehensive Income\nRevenues 23,698 24,186\nTaxes Other Than Income 1,249 1,310\nOperating Income 8,082 9,603\nNet Income 6,403 7,594"},
        {"chunk_id": "c63", "document_id": "ACME_2024_10K", "doc_name": "ACME_2024_10K", "company": "Acme Corp", "ticker": "ACME", "page_number": 63, "text": "Consolidated Balance Sheets\nCash 7,092 5,278\nCurrent Assets 11,230 9,500\nTotal Assets 47,186 43,857\nLong-Term Debt 4,220 3,773"},
        {"chunk_id": "c65", "document_id": "ACME_2024_10K", "doc_name": "ACME_2024_10K", "company": "Acme Corp", "ticker": "ACME", "page_number": 65, "text": "Consolidated Statements of Cash Flows\nOperating Activities 12,143 11,340\nCapital Expenditures 6,372 6,041\nDividends Paid 2,087 1,920"},
    ]
    pages = {(c["document_id"], c["page_number"]): c["text"] for c in chunks}

    class _Ret:
        supports_document_scope = True

        def __init__(self) -> None:
            self.chunks = chunks

        def retrieve(self, query: str, *, top_k: int, document_ids=None, **kwargs):
            del query, document_ids, kwargs
            return [chunks[2]]  # simulate dense retrieval returning only narrative p20

        def get_source_page(self, doc: str, pg: int):
            return pages.get((doc, pg))

        def get_page_chunks(self, doc: str, pg: int):
            return [c for c in chunks if c["document_id"] == doc and c["page_number"] == pg]

    corpus = CorpusMap.from_chunks(chunks)
    scope = FilingScope.resolve("Acme Corp production taxes impact on IS, BS, CF?", corpus)
    cands = _retrieve_candidate_pages(_Ret(), scope, "Acme Corp production taxes impact on IS, BS, CF?", max_pages=10)
    got_pages = {c["page_0based"] for c in cands}
    assert {62, 63, 65} <= got_pages, f"Expected all 3 primary statements (IS/BS/CF), got {got_pages}"

    cands_cov = _retrieve_candidate_pages(
        _Ret(),
        scope,
        "What was Acme Corp common stock outstanding as of Feb 13, 2025?",
        max_pages=10,
    )
    assert 1 in {c["page_0based"] for c in cands_cov}


def test_system_prompt_locks_standard_analyst_conventions() -> None:
    assert "Interest Coverage = Operating Income (EBIT) / Interest Expense" in _SYSTEM_PROMPT
    assert "EVERY individual year-over-year step" in _SYSTEM_PROMPT
    assert "$ millions / MMBoe = $/Boe" in _SYSTEM_PROMPT


def test_top2_bm25_and_dense_pages_never_washed_out_by_auxiliary_boosts() -> None:
    """Reproduces DVN#p43 (EBITDAX reconciliation) & DVN#p80 being washed out despite rank #1/#2."""
    chunks = [
        {
            "chunk_id": f"c_{pg}",
            "document_id": "ACME_2024_10K",
            "doc_name": "ACME_2024_10K",
            "company": "Acme Corp",
            "ticker": "ACME",
            "page_number": pg,
            "text": (
                "Reconciliation of Net Earnings to EBITDAX Financing costs net 363 EBITDAX 7739"
                if pg == 43
                else f"Note {pg} Debt and Interest Commitments general narrative text page {pg}"
            ),
        }
        for pg in (10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 43)
    ]
    pages = {(c["document_id"], c["page_number"]): c["text"] for c in chunks}

    class _Ret:
        supports_document_scope = True

        def __init__(self) -> None:
            self.chunks = chunks

        def retrieve(self, query: str, *, top_k: int, document_ids=None, **kwargs):
            del query, document_ids, kwargs
            # Rank p43 first in dense, followed by 10 generic debt notes
            ordered = [chunks[-1]] + chunks[:-1]
            return ordered[:top_k]

        def get_source_page(self, doc: str, pg: int):
            return pages.get((doc, pg))

        def get_page_chunks(self, doc: str, pg: int):
            return [c for c in chunks if c["document_id"] == doc and c["page_number"] == pg]

    corpus = CorpusMap.from_chunks(chunks)
    scope = FilingScope.resolve("Acme Corp Interest coverage ratio calculation with EBITDAX?", corpus)
    cands = _retrieve_candidate_pages(_Ret(), scope, "Acme Corp Interest coverage ratio calculation with EBITDAX?", max_pages=10)
    got_pages = [c["page_0based"] for c in cands]
    assert 43 in got_pages[:3], f"Top-1/2 EBITDAX page 43 must stay at top of candidates, got {got_pages}"
