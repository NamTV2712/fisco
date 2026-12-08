"""M31 tests: newline-preserving table excerpts, AST Decimal Scratchpad v2,
order-of-checks fix for intermediate operands, and Tier-3 anchored physical window recovery.
"""

from __future__ import annotations

from decimal import Decimal

from src.research.filing_scope import FilingScope
from src.runtime.evidence_gated_llm_reader import (
    _extract_formula_literals,
    _format_page_excerpt_preserving_newlines,
    _safe_eval_decimal,
    _safe_eval_decimal_steps,
    _verify_proposed_claims,
    locate_verbatim_span,
)


def test_format_page_excerpt_preserves_table_row_newlines() -> None:
    raw = (
        "Consolidated Statements of Operations\n"
        "  (in millions)     2024      2023  \n"
        "\n"
        "Total revenues    $ 15,821   $ 15,244\n"
        "Operating income     4,724      4,912\n"
    )
    out = _format_page_excerpt_preserving_newlines(raw, "Total revenues", max_chars=500)
    lines = out.splitlines()
    assert len(lines) == 4
    assert lines[0] == "Consolidated Statements of Operations"
    assert lines[2] == "Total revenues | $ 15,821 | $ 15,244"
    assert lines[3] == "Operating income | 4,724 | 4,912"


def test_ast_decimal_v2_pow_comments_unicode_abs_round() -> None:
    # Bounded integer power (DCF discount factor)
    pv = _safe_eval_decimal("1000 / (1 + 0.10) ** 3  # 3-year PV")
    assert pv is not None
    assert abs(pv - Decimal("751.3148")) < Decimal("0.01")

    # Fractional exponent (3-year CAGR) + Unicode operators + ^
    cagr = _safe_eval_decimal("(150 ÷ 100) ^ (1 / 3) − 1")
    assert cagr is not None
    assert abs(cagr - Decimal("0.144714")) < Decimal("0.001")

    # abs() and round()
    assert _safe_eval_decimal("round(abs(-12.3456), 2)") == Decimal("12.35")
    # round() ndigits is excluded from required filing literals
    assert _extract_formula_literals("round(15821 / 4724, 2)") == [Decimal("15821"), Decimal("4724")]

    # Multi-step scratchpad with comments, **, abs, round
    res, vals, lits = _safe_eval_decimal_steps([
        "cf1 = 500 / (1.08 ** 1)  # year 1",
        "cf2 = 550 / (1.08 ** 2)  # year 2",
        "total_pv = round(cf1 + cf2, 2)",
    ])
    assert res is not None
    assert abs(res - Decimal("934.50")) < Decimal("0.05")
    assert len(vals) == 3
    assert Decimal("500") in lits and Decimal("550") in lits

    # Security: huge exponents and arbitrary calls MUST remain blocked
    assert _safe_eval_decimal("10 ** 99") is None
    assert _safe_eval_decimal("__import__('os').system('echo hi')") is None
    assert _safe_eval_decimal("eval('1+1')") is None
    assert _safe_eval_decimal("len([1,2])") is None


def test_tier3_anchored_physical_window_recovers_reordered_table_and_blocks_hallucination() -> None:
    page = (
        "Summary of Proved Reserves as of December 31, 2024 "
        "Crude Oil (MMBbl) 1,245 Natural Gas (Bcf) 6,890 NGL (MMBbl) 912 Total Proved (MMBoe) 3,305 "
        "Standardized Measure of Discounted Future Net Cash Flows $ 24,610 million."
    )
    # pypdf-style reordered table quote (word order differs slightly, 100% numbers match!)
    reordered_quote = "Proved Reserves Crude Oil 1,245 Natural Gas 6,890 Total Proved 3,305"
    found = locate_verbatim_span(page, reordered_quote)
    assert found is not None
    (s0, e0), exact_slice = found
    body = " ".join(page.split())
    assert body[s0:e0] == exact_slice
    assert "1,245" in exact_slice and "6,890" in exact_slice and "3,305" in exact_slice

    # Hallucinated number (9,999 not on page) MUST be strictly rejected!
    hallucinated_quote = "Proved Reserves Crude Oil 1,245 Natural Gas 9,999 Total Proved 3,305"
    assert locate_verbatim_span(page, hallucinated_quote) is None


class _StubRetriever:
    def __init__(self, pages: dict[tuple[str, int], str]) -> None:
        self._pages = pages

    def get_source_page(self, doc: str, pg: int) -> str | None:
        return self._pages.get((doc, pg))

    def get_page_chunks(self, doc: str, pg: int) -> list[dict[str, object]]:
        txt = self._pages.get((doc, pg), "")
        return [{"chunk_id": f"{doc}_p{pg}", "document_id": doc, "page_number": pg, "text": txt}]


def test_verify_claims_runs_formula_steps_before_operand_check() -> None:
    doc = "ACME_2024_10K"
    scope = FilingScope(entity="ACME", documents=(doc,))
    p0 = "Common stock outstanding as of February 1, 2025 was 562 million shares."
    p1 = "Consolidated Balance Sheets: Total debt $ 8,851 million; Cash and cash equivalents $ 846 million."
    ret = _StubRetriever({(doc, 0): p0, (doc, 1): p1})
    page_lookup = {
        (doc, 1): {"document_id": doc, "page_0based": 0, "page_1based": 1, "full_body": p0, "page_chunks": ret.get_page_chunks(doc, 0)},
        (doc, 2): {"document_id": doc, "page_0based": 1, "page_1based": 2, "full_body": p1, "page_chunks": ret.get_page_chunks(doc, 1)},
    }
    raw_claims = [
        {
            "statement": "Common shares outstanding were 562 million.",
            "document_id": doc,
            "page_1based": 1,
            "verbatim_quote": "Common stock outstanding as of February 1, 2025 was 562 million shares.",
        },
        {
            "statement": "Total debt was $8,851 million and cash was $846 million.",
            "document_id": doc,
            "page_1based": 2,
            "verbatim_quote": "Total debt $ 8,851 million; Cash and cash equivalents $ 846 million.",
        },
        {
            # LLM lists intermediate computed `mkt_cap` (24621.22) inside `operands`!
            # Before M31 this triggered a false `ungrounded_operand` drop BEFORE `formula_steps` ran.
            "statement": "At $43.81 per share, Enterprise Value is $32,626.22 million.",
            "document_id": doc,
            "page_1based": 2,
            "verbatim_quote": "Total debt $ 8,851 million; Cash and cash equivalents $ 846 million.",
            "operands": [
                {"label": "Market Cap", "value": "24621.22", "unit": "USD million"},
                {"label": "Total Debt", "value": "8851", "unit": "USD million"},
                {"label": "Cash", "value": "846", "unit": "USD million"},
            ],
            "formula_steps": [
                "mkt_cap = 562 * 43.81",
                "ev = mkt_cap + 8851 - 846",
            ],
        },
    ]
    verified, drops, nums = _verify_proposed_claims(
        raw_claims=raw_claims,
        question="Calculate Enterprise Value assuming a share price of $43.81.",
        scope=scope,
        page_lookup=page_lookup,
        retriever=ret,
    )
    assert drops == []
    assert len(verified) == 3
    assert verified[2].calc_result == Decimal("32626.22")
    assert Decimal("24621.22") in nums

    # And a genuinely ungrounded operand WITHOUT a grounded formula MUST still be rejected!
    bad_claims = [
        raw_claims[0],
        {
            "statement": "Fake metric was 99999 million.",
            "document_id": doc,
            "page_1based": 1,
            "verbatim_quote": "Common stock outstanding as of February 1, 2025 was 562 million shares.",
            "operands": [{"label": "Fake", "value": "99999", "unit": "USD million"}],
        },
    ]
    _, bad_drops, _ = _verify_proposed_claims(
        raw_claims=bad_claims,
        question="Check fake metric.",
        scope=scope,
        page_lookup=page_lookup,
        retriever=ret,
    )
    assert "ungrounded_operand" in bad_drops


def test_ast_v2_display_chains_symbolic_headers_and_adjacent_page_reanchoring() -> None:
    # Display chain `Ratio = 3645 / 270 = 13.50` + symbolic header + & in var name + intermediate reuse
    res, vals, ext_lits = _safe_eval_decimal_steps([
        "ratio = CapEx / Production",
        "total_E&P_2024 = 6099 + 38326",
        "total_E&P_2024 = 44425",
        "ratio = 44425 / 82422 = 0.5390",
    ])
    assert res is not None
    assert abs(res - Decimal("0.5390")) < Decimal("0.001")
    # 44425 was computed in step 2, so it MUST NOT be required as an external filing literal!
    assert Decimal("44425") not in ext_lits
    assert set(ext_lits) == {Decimal("6099"), Decimal("38326"), Decimal("82422")}

    # Safe comparison step
    cmp_res, _, _ = _safe_eval_decimal_steps(["actual = 2087 + 3246", "actual > 4555"])
    assert cmp_res == Decimal("1")

    # Adjacent physical page re-anchoring (LLM writes printed page 2, verbatim quote is on physical page 3!)
    doc = "ACME_2024_10K"
    scope = FilingScope(entity="ACME", documents=(doc,))
    p1 = "Cover table of contents and overview."
    p2 = "As of December 31, 2024, ACME accrued approximately $70 million for royalty matters."
    ret = _StubRetriever({(doc, 1): p1, (doc, 2): p2})
    page_lookup = {
        (doc, 2): {"document_id": doc, "page_0based": 1, "page_1based": 2, "full_body": p1, "page_chunks": ret.get_page_chunks(doc, 1)},
    }
    verified, drops, _ = _verify_proposed_claims(
        raw_claims=[{
            "statement": "ACME accrued $70 million for royalty matters.",
            "document_id": doc,
            "page_1based": 2,  # off-by-1 printed page number!
            "verbatim_quote": "As of December 31, 2024, ACME accrued approximately $70 million for royalty matters.",
        }],
        question="What did ACME accrue for royalty matters?",
        scope=scope,
        page_lookup=page_lookup,
        retriever=ret,
    )
    assert drops == []
    assert len(verified) == 1
    assert verified[0].page_0based == 2  # accurately re-anchored to true physical page 3 (0-based 2)!

