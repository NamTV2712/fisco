"""M37 product-path regression tests reproducing M35 Top-2 Failure Families (FF1 & FF2)."""

from __future__ import annotations

from decimal import Decimal

from src.research.corpus_map import CorpusMap
from src.research.filing_scope import FilingScope
from src.runtime.evidence_gated_llm_reader import (
    _expand_financial_query,
    _format_page_excerpt_preserving_newlines,
    _number_supported,
    _retrieve_candidate_pages,
    _safe_eval_decimal,
    _safe_eval_decimal_steps,
    _verify_proposed_claims,
)


def test_ff1_assignment_and_multi_step_formula_strings_do_not_drop() -> None:
    """Reproduces SEC Dev24 m13_sec_03 & FinRank invalid_or_unsafe_formula drops."""
    # Single assignment or display-result equation in `formula`
    v1 = _safe_eval_decimal("ratio = 3645 / 270 = 13.50")
    assert v1 is not None
    assert abs(v1 - Decimal("13.5")) < Decimal("0.01")

    # Labelled or semicolon-chained multi-expression formula (like FY22 vs FY21 interest coverage)
    v2 = _safe_eval_decimal("fy2022 = 6539 / 462; fy2021 = 7369 / 488; delta = fy2022 - fy2021")
    assert v2 is not None
    assert v2 < Decimal("0")

    # Trailing unit like 'x' or '%' on display equation
    res_steps, _, _ = _safe_eval_decimal_steps(["cov22 = 6539 / 462 = 14.15x"])
    assert res_steps is not None
    assert abs(res_steps - Decimal("14.15367965")) < Decimal("0.01")


def test_ff1_standard_financial_constants_are_supported() -> None:
    """Reproduces false ungrounded_formula_literal on 6 Mcf/Boe, 366 leap days, 0.5 midpoint."""
    pool = {Decimal("713"), Decimal("805"), Decimal("825")}
    assert _number_supported(Decimal("6"), pool) is True
    assert _number_supported(Decimal("366"), pool) is True
    assert _number_supported(Decimal("0.5"), pool) is True
    # Truly arbitrary ungrounded numbers must STILL be rejected!
    assert _number_supported(Decimal("42.73"), pool) is False


def test_ff1_summary_preserves_grounded_pairwise_delta_and_blocks_fabricated_numbers() -> None:
    """Reproduces FinRank #64/#42 raw-fact-bullet fallback when summary states exact diff/pct of verified claims."""
    from src.runtime.evidence_gated_llm_reader import _filter_safe_summary_sentences

    verified_claim_nums = {Decimal("8082"), Decimal("9603")}
    all_nums = {Decimal("8082"), Decimal("9603"), Decimal("2024"), Decimal("2023")}

    # Exact delta (9603 - 8082 = 1521) and % change (-15.84%) MUST be accepted!
    good_summary = (
        "EOG's operating income fell by $1,521 million (-15.84%) from $9,603 million in 2023 to $8,082 million in 2024."
    )
    kept = _filter_safe_summary_sentences(good_summary, all_nums, verified_claim_nums)
    assert "1,521" in kept and "15.84%" in kept

    # A fabricated number ($99,999 million) MUST still be stripped!
    bad_summary = (
        "EOG's operating income was $8,082 million in 2024. "
        "Management also projected $99,999 million of phantom windfall revenue."
    )
    kept_partial = _filter_safe_summary_sentences(bad_summary, all_nums, verified_claim_nums)
    assert "8,082" in kept_partial
    assert "99,999" not in kept_partial


def test_ff2_exhibit_index_demoted_for_financial_metric_queries_but_kept_for_exhibit_queries() -> None:
    """Reproduces EOG p.110-116 Exhibit Index hijacking top retrieval on Altman Z / CCC / EVA / RLI."""
    chunks = [
        {
            "chunk_id": "eog_exh_112",
            "document_id": "EOG_FY2024_10K",
            "doc_name": "EOG_FY2024_10K",
            "company": "EOG Resources",
            "ticker": "EOG",
            "page_number": 112,
            "text": "EXHIBITS Exhibit Number Description 10.1(f)+ Form of Performance Unit Award Agreement EOG Resources Form 10-K 2024 Incorporated by Reference",
        },
        {
            "chunk_id": "eog_exh_113",
            "document_id": "EOG_FY2024_10K",
            "doc_name": "EOG_FY2024_10K",
            "company": "EOG Resources",
            "ticker": "EOG",
            "page_number": 113,
            "text": "EXHIBITS Exhibit Number Description 10.2(n)+ Form of Restricted Stock Unit Award Agreement EOG Resources Form 10-K 2024",
        },
        {
            "chunk_id": "eog_bs_63",
            "document_id": "EOG_FY2024_10K",
            "doc_name": "EOG_FY2024_10K",
            "company": "EOG Resources",
            "ticker": "EOG",
            "page_number": 63,
            "text": "Consolidated Balance Sheets Accounts Receivable 2,670 Inventories 985 Accounts Payable 2,527 Total Current Assets 11,230 Total Assets 47,186",
        },
    ]
    pages = {(c["document_id"], c["page_number"]): c["text"] for c in chunks}

    class _Ret:
        supports_document_scope = True

        def __init__(self) -> None:
            self.chunks = chunks

        def retrieve(self, query: str, *, top_k: int, document_ids=None, **kwargs):
            del query, document_ids, kwargs
            # Simulate dense retrieval mistakenly ranking Exhibit Index pages FIRST
            return list(chunks)[:top_k]

        def get_source_page(self, doc: str, pg: int):
            return pages.get((doc, pg))

        def get_page_chunks(self, doc: str, pg: int):
            return [c for c in chunks if c["document_id"] == doc and c["page_number"] == pg]

    corpus = CorpusMap.from_chunks(chunks)
    scope = FilingScope.resolve("EOG current CCC?", corpus)
    ranked_fin = _retrieve_candidate_pages(_Ret(), scope, "EOG current CCC?", max_pages=3)
    assert ranked_fin, "Expected candidate pages"
    assert ranked_fin[0]["page_0based"] == 63, f"Balance sheet p63 must rank above Exhibit Index, got {[p['page_0based'] for p in ranked_fin]}"

    # When the user explicitly asks about Exhibits / Equity Compensation Award Agreements, Exhibit pages MUST NOT be suppressed!
    ranked_exh = _retrieve_candidate_pages(
        _Ret(),
        scope,
        "What equity compensation award agreements are listed in EOG's Exhibit Index?",
        max_pages=3,
    )
    assert ranked_exh[0]["page_0based"] in {112, 113}

    # Acronym expansion includes RNTCE / EVA / 2P cleanly
    assert "tangible" in _expand_financial_query("RNTCE for company in 2023?").lower()
    assert "invested capital" in _expand_financial_query("Current EVA?").lower()


def test_ff2_table_excerpt_preserves_column_separators_and_headers() -> None:
    """Reproduces EOG p.86 Level 2 -> Level 3 column shift error (d448453a)."""
    raw_table = (
        "Note 13 — Fair Value Measurements (in millions)\n"
        "                                          (Level 1)        (Level 2)        (Level 3)         Total\n"
        "Natural Gas Basis Swaps                   $      —         $      1         $      —          $   1\n"
        "Brent Linked Gas Sales Contract                  —                —              110            110\n"
    )
    excerpt = _format_page_excerpt_preserving_newlines(raw_table, "Brent Linked Gas Sales Contract", max_chars=2000)
    assert "|" in excerpt
    assert "(Level 1) | (Level 2) | (Level 3) | Total" in excerpt
    assert "Natural Gas Basis Swaps | $ — | $ 1 | $ — | $ 1" in excerpt

    # Also verify long-page truncation retains top table headers when slicing mid-page
    long_page = (
        "Consolidated Fair Value Table (in millions)\n"
        "(Level 1)        (Level 2)        (Level 3)         Total\n"
        + ("Filler narrative line about derivative policy and valuation methodology.\n" * 40)
        + "Brent Linked Gas Sales Contract                  —                —              110            110\n"
    )
    sliced = _format_page_excerpt_preserving_newlines(long_page, "Brent Linked Gas Sales Contract", max_chars=500)
    assert "(Level 1) | (Level 2) | (Level 3) | Total" in sliced
    assert "Brent Linked Gas Sales Contract" in sliced
