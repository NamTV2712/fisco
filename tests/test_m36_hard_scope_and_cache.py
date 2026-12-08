"""M36 mandatory 10-case hard-scope, fiscal-period, multi-issuer, and cache-isolation regression suite.

Gate: 0 observed hard-scope violations across all 10 scenarios.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from src.research.corpus_map import CorpusMap
from src.research.filing_scope import (
    FilingScope,
    ScopedFilingRetriever,
    resolve_fiscal_period_window,
)
from src.runtime.evidence_gated_llm_reader import (
    _expand_financial_query,
    _retrieve_followup_pages,
)
from src.runtime.llm_disk_cache import (
    CacheScopeContext,
    SqliteLLMCache,
    wrap_with_disk_cache,
)


class _StubMultiDocRetriever:
    """In-memory stub retriever supporting document_ids and source pages for hard-scope tests."""

    supports_document_scope = True

    def __init__(self, chunks: list[dict[str, Any]], pages: dict[tuple[str, int], str]) -> None:
        self.chunks = chunks
        self._pages = pages

    def retrieve(self, query: str, *, top_k: int, document_ids=None, **kwargs: Any) -> list[dict[str, Any]]:
        # Deliberately ignore document_ids if unguarded to prove ScopedFilingRetriever enforces hard filtering!
        del query, kwargs
        if document_ids is None:
            return list(self.chunks)[:top_k]
        allowed = set(document_ids)
        return [c for c in self.chunks if (c.get("document_id") or c.get("doc_name")) in allowed][:top_k]

    def get_source_page(self, document: str, page_number: int) -> str | None:
        return self._pages.get((document, page_number))

    def get_page_chunks(self, document: str, page_number: int) -> list[dict[str, Any]]:
        return [
            c for c in self.chunks
            if (c.get("document_id") or c.get("doc_name")) == document and c.get("page_number") == page_number
        ]


def _build_two_issuer_corpus() -> tuple[CorpusMap, list[dict[str, Any]], dict[tuple[str, int], str]]:
    chunks = [
        {
            "chunk_id": "msft_2023_p1",
            "document_id": "MICROSOFT_2023_10K",
            "doc_name": "MICROSOFT_2023_10K",
            "company": "Microsoft",
            "form": "10-K",
            "filing_date": "2023-07-27",
            "page_number": 0,
            "workspace_id": "ws_credit",
            "corpus_generation": "gen_2",
            "text": "Microsoft FY2023 Revenue was $211,915 million. FY2022 Revenue was $198,270 million.",
        },
        {
            "chunk_id": "msft_2024_amend_p1",
            "document_id": "MICROSOFT_2023_10KA",
            "doc_name": "MICROSOFT_2023_10KA",
            "company": "Microsoft",
            "form": "10-K/A",
            "filing_date": "2024-02-15",
            "page_number": 0,
            "workspace_id": "ws_credit",
            "corpus_generation": "gen_2",
            "text": "Post-cutoff amendment: restated revenue $212,000 million.",
        },
        {
            "chunk_id": "msft_other_doc_p1",
            "document_id": "MICROSOFT_2023Q3_10Q",
            "doc_name": "MICROSOFT_2023Q3_10Q",
            "company": "Microsoft",
            "form": "10-Q",
            "filing_date": "2023-04-25",
            "page_number": 0,
            "workspace_id": "ws_credit",
            "corpus_generation": "gen_2",
            "text": "The secret answer is only in this unpinned 10-Q: $52,857 million.",
        },
        {
            "chunk_id": "amcor_2023_p1",
            "document_id": "AMCOR_2023_10K",
            "doc_name": "AMCOR_2023_10K",
            "company": "Amcor",
            "form": "10-K",
            "filing_date": "2023-08-17",
            "page_number": 0,
            "workspace_id": "ws_credit",
            "corpus_generation": "gen_2",
            "text": "Amcor FY2023 Net Sales were $14,694 million.",
        },
    ]
    pages = {(c["document_id"], c["page_number"]): c["text"] for c in chunks}
    return CorpusMap.from_chunks(chunks), chunks, pages


# 1. Issuer swap
def test_m36_01_issuer_swap_blocks_cross_issuer_chunks() -> None:
    corpus, chunks, pages = _build_two_issuer_corpus()
    scope = FilingScope.resolve("What was Microsoft FY2023 revenue?", corpus)
    assert "MICROSOFT_2023_10K" in scope.documents
    assert "AMCOR_2023_10K" not in scope.documents
    assert scope.contains(chunks[0]) is True
    assert scope.contains(chunks[3]) is False
    scoped_ret = ScopedFilingRetriever(_StubMultiDocRetriever(chunks, pages), scope)
    assert scoped_ret.get_source_page("AMCOR_2023_10K", 0) is None
    assert all(c["company"] == "Microsoft" for c in scoped_ret.retrieve("revenue", top_k=10))


# 2. Year shift (zero hardcoded years in query expansion)
def test_m36_02_year_shift_query_expansion_has_no_hardcoded_years() -> None:
    expanded = _expand_financial_query("What was revenue growth YoY in FY2027 vs FY2026?")
    assert "2024" not in expanded
    assert "2023" not in expanded
    assert "2022" not in expanded
    assert "year over year" in expanded.lower()


# 3. Jun / Sep / Dec FYE fiscal period resolution
def test_m36_03_fiscal_period_resolution_jun_sep_dec_fye() -> None:
    # Microsoft / Amcor: June FYE (fye_month=6) -> Q1 FY2024 ends Sep 2023; FY2024 ends Jun 2024
    jun_q1 = resolve_fiscal_period_window(fye_month=6, fiscal_year=2024, period_label="Q1")
    assert (jun_q1["calendar_end_year"], jun_q1["calendar_end_month"], jun_q1["duration_months"]) == (2023, 9, 3)
    # Apple: September FYE (fye_month=9) -> Q1 FY2025 ends Dec 2024
    sep_q1 = resolve_fiscal_period_window(fye_month=9, fiscal_year=2025, period_label="Q1")
    assert (sep_q1["calendar_end_year"], sep_q1["calendar_end_month"], sep_q1["duration_months"]) == (2024, 12, 3)
    # Calendar Dec FYE (fye_month=12) -> Q2 FY2025 ends Jun 2025
    dec_q2 = resolve_fiscal_period_window(fye_month=12, fiscal_year=2025, period_label="Q2")
    assert (dec_q2["calendar_end_year"], dec_q2["calendar_end_month"], dec_q2["duration_months"]) == (2025, 6, 3)


# 4. Standalone Q vs YTD separation
def test_m36_04_standalone_quarter_vs_ytd_strict_separation() -> None:
    q2_standalone = resolve_fiscal_period_window(fye_month=12, fiscal_year=2025, period_label="Q2")
    q2_ytd = resolve_fiscal_period_window(fye_month=12, fiscal_year=2025, period_label="Q2 YTD")
    nine_m = resolve_fiscal_period_window(fye_month=12, fiscal_year=2025, period_label="9M")
    assert q2_standalone["is_ytd"] is False and q2_standalone["duration_months"] == 3
    assert q2_ytd["is_ytd"] is True and q2_ytd["duration_months"] == 6
    assert nine_m["is_ytd"] is True and nine_m["duration_months"] == 9
    assert q2_standalone["period_kind"] != q2_ytd["period_kind"]


# 5. Same numeric value in two columns (distinct column-period binding)
def test_m36_05_same_value_in_two_columns_preserves_distinct_period_binding() -> None:
    from src.ingestion.financial_note_tables import read_generic_note_tables

    table_text = (
        "Note 14 — Revenue Disaggregation (in millions)\n"
        "Year Ended December 31,\n"
        "                                         2024         2023\n"
        "Total revenues                        $   500      $   500\n"
        "Operating income                          120          120\n"
    )
    tables = read_generic_note_tables("ACME_2024_10K", 48, table_text)
    assert tables, "Expected generic year-column note table parser to capture 2-column table"
    col_headers = {col.header for tbl in tables for col in tbl.columns}
    assert {"FY2024", "FY2023"} <= col_headers
    rev_cells = [
        (col.header, row.cells[idx].value)
        for tbl in tables
        for row in tbl.rows
        if "total revenues" in row.label.casefold()
        for idx, col in enumerate(tbl.columns)
        if idx < len(row.cells)
    ]
    assert len(rev_cells) == 2
    assert {hdr for hdr, _ in rev_cells} == {"FY2024", "FY2023"}
    assert all(str(val) == "500" for _, val in rev_cells)


# 6. Renamed PDF (document_id / metadata drives scope, not filename pattern)
def test_m36_06_renamed_pdf_resolves_by_metadata_not_filename() -> None:
    chunks = [
        {
            "chunk_id": "upload_1",
            "document_id": "upload_2026_001_renamed_file",
            "doc_name": "upload_2026_001_renamed_file",
            "company": "Amcor",
            "form": "10-K",
            "filing_date": "2023-08-17",
            "page_number": 0,
            "text": "Amcor FY2023 Net Sales $14,694 million.",
        }
    ]
    corpus = CorpusMap.from_chunks(chunks)
    scope = FilingScope.resolve("What was Amcor net sales?", corpus, explicit_form="10-K")
    assert scope.documents == ("upload_2026_001_renamed_file",)
    assert scope.contains(chunks[0]) is True


# 7. Post-cutoff amendment rejected fail-closed
def test_m36_07_post_cutoff_amendment_blocked_fail_closed() -> None:
    corpus, chunks, pages = _build_two_issuer_corpus()
    cutoff = date(2023, 12, 31)
    scope = FilingScope.resolve("What was Microsoft FY2023 revenue?", corpus, published_by=cutoff)
    assert "MICROSOFT_2023_10K" in scope.documents
    assert "MICROSOFT_2023_10KA" not in scope.documents
    assert scope.contains(chunks[1]) is False
    scoped_ret = ScopedFilingRetriever(_StubMultiDocRetriever(chunks, pages), scope)
    assert scoped_ret.get_source_page("MICROSOFT_2023_10KA", 0) is None
    assert all(c["document_id"] != "MICROSOFT_2023_10KA" for c in scoped_ret.retrieve("restated revenue", top_k=10))


# 8. Pinned PDF when another doc has the answer (enforced in Round 1 AND Round 2 follow-up!)
def test_m36_08_pinned_document_blocks_unpinned_doc_in_round1_and_round2() -> None:
    corpus, chunks, pages = _build_two_issuer_corpus()
    scope = FilingScope.resolve(
        "What was Microsoft Q3 revenue?",
        corpus,
        pinned_document="MICROSOFT_2023_10K",
    )
    assert scope.documents == ("MICROSOFT_2023_10K",)
    scoped_ret = ScopedFilingRetriever(_StubMultiDocRetriever(chunks, pages), scope)
    # Even if Round-2 LLM explicitly requests the unpinned 10-Q page where the answer lives, it MUST be blocked!
    followup = _retrieve_followup_pages(
        scoped_ret,
        scope,
        target_docs=scope.documents,
        follow_up_queries=("secret answer 52857",),
        requested_pages=({"document_id": "MICROSOFT_2023Q3_10Q", "page_1based": 1},),
        already_seen={("MICROSOFT_2023_10K", 0)},
    )
    assert followup == []
    assert scoped_ret.get_source_page("MICROSOFT_2023Q3_10Q", 0) is None


# 9. Cache hit after permission change / scope change
def test_m36_09_cache_checks_permission_before_hit_and_isolates_scopes(tmp_path: Path) -> None:
    cache = SqliteLLMCache(tmp_path / "m36_cache.sqlite")
    calls = {"n": 0}

    def _fake_llm(sys_p: str, usr_p: str) -> str:
        calls["n"] += 1
        return f"resp_{calls['n']}"

    _fake_llm.model_id = "test-model"  # type: ignore[attr-defined]

    state = {"authorized": True, "role": "analyst_a", "cutoff": "2024-12-31", "pin": ""}

    def _scope() -> CacheScopeContext:
        return CacheScopeContext.from_allowed_documents(
            workspace_id="ws_1",
            principal_role=state["role"],
            corpus_generation="gen_1",
            knowledge_as_of=state["cutoff"],
            pinned_document=state["pin"],
            policy_version="v1",
            allowed_documents=("DOC_A",),
        )

    wrapped = wrap_with_disk_cache(
        _fake_llm,
        cache=cache,
        scope_provider=_scope,
        authorize_fn=lambda: state["authorized"],
    )

    assert wrapped("sys", "usr") == "resp_1"
    assert wrapped("sys", "usr") == "resp_1"  # valid hit under identical scope
    assert calls["n"] == 1

    # Role change MUST miss cache
    state["role"] = "analyst_b"
    assert wrapped("sys", "usr") == "resp_2"
    assert calls["n"] == 2

    # Cutoff change MUST miss cache
    state["cutoff"] = "2025-03-01"
    assert wrapped("sys", "usr") == "resp_3"
    assert calls["n"] == 3

    # Permission revoked MUST fail BEFORE cache lookup (never return cached resp_3!)
    state["authorized"] = False
    with pytest.raises(PermissionError):
        wrapped("sys", "usr")
    cache.close()


# 10. 2-issuer comparison missing 1 side (per-side budget & explicit missing_entities detection)
def test_m36_10_two_issuer_missing_one_side_never_silently_masks_missing_issuer() -> None:
    corpus, chunks, pages = _build_two_issuer_corpus()
    # Ask for Microsoft (in corpus) vs Pfizer (NOT in this corpus)
    scope = FilingScope.resolve_multi(
        "Compare Microsoft vs Pfizer FY2023 revenue",
        corpus,
        expected_entities=("microsoft", "pfizer"),
    )
    assert scope.missing_entities == ("pfizer",)
    budgets = scope.allocate_per_entity_budget(10)
    assert len(budgets) == 2 and list(budgets.values()) == [5, 5]

    # When both issuers ARE in corpus (Microsoft + Amcor), each gets its own dedicated slice
    both_scope = FilingScope.resolve_multi(
        "Compare Microsoft vs Amcor FY2023 revenue",
        corpus,
        expected_entities=("microsoft", "amcor"),
    )
    assert both_scope.missing_entities == ()
    scoped_ret = ScopedFilingRetriever(_StubMultiDocRetriever(chunks, pages), both_scope)
    hits = scoped_ret.retrieve("revenue", top_k=4)
    companies_returned = {h["company"] for h in hits}
    assert companies_returned == {"Microsoft", "Amcor"}
