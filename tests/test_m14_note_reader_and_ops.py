"""M14 tests: generalized financial note table reader and 3 reusable SEC operations with regression guards."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from src.agent.complexity_router import ComplexityRouter, CorpusMap
from src.agent.specialist_graph import SpecialistResearchGraph
from src.decision.capability_registry import resolve_capability
from src.ingestion.financial_note_tables import inspect_statement_continuation, read_generic_note_tables
from src.research.filing_scope import FilingScope
from src.runtime.sec_m14_operations import execute_m14_operation


class _StubRetriever:
    """Minimal deterministic in-memory retriever for multi-issuer M14 tests."""

    def __init__(self, pages: dict[tuple[str, int], str], company_by_doc: dict[str, str]):
        self._pages = pages
        self._company = company_by_doc
        self.chunks = [
            {
                "chunk_id": f"{doc}:p{pg}:c0",
                "document_id": doc,
                "doc_name": doc,
                "page_number": pg,
                "text": text,
                "company": company_by_doc[doc],
                "doc_type": "EARNINGS" if "EARNINGS" in doc else "10-K",
                "source_url": f"https://www.sec.gov/Archives/{doc}.pdf",
            }
            for (doc, pg), text in pages.items()
        ]

    def retrieve(self, query: str, *, top_k: int = 10, document_ids: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        allowed = set(document_ids)
        return [c for c in self.chunks if not allowed or c["document_id"] in allowed][:top_k]

    def retrieve_statement_candidates(self, document_ids: tuple[str, ...], kind: Any, *, top_k: int = 10) -> list[dict[str, Any]]:
        return self.retrieve("statement", top_k=top_k, document_ids=document_ids)

    def get_source_page(self, doc: str, page: int) -> str | None:
        return self._pages.get((doc, page))

    def get_page_chunks(self, doc: str, page: int) -> list[dict[str, Any]]:
        return [c for c in self.chunks if c["document_id"] == doc and c["page_number"] == page]

    def get_document_sha256(self, doc: str) -> str:
        return "sha256:" + "1" * 64


_RECON_PAGE_FULL = """\
ALPHA HOSPITALITY CORP
RECONCILIATION OF NET INCOME TO ADJUSTED EBITDAR
(In thousands)
(Unaudited)
                                                Three months ended         Twelve months ended
                                            December 31,   December 31,  December 31,  December 31,
                                                   2022           2021          2022          2021
Operating income (loss)                         (1,000)        200,000     1,000,000     1,500,000
Interest expense, net of amounts capitalized    100,000        120,000       500,000       600,000
Depreciation and amortization                 1,000,000        250,000     3,000,000     1,000,000
Triple-net operating lease rent expense         500,000        200,000     1,500,000       800,000
Adjusted EBITDAR                             $  800,000                 $  3,500,000
"""

_RECON_PAGE_NO_DA = """\
ALPHA HOSPITALITY CORP
RECONCILIATION OF NET INCOME TO ADJUSTED EBITDA
(In thousands)
                                                Three months ended         Twelve months ended
                                            December 31,   December 31,  December 31,  December 31,
                                                   2022           2021          2022          2021
Net income                                      200,000        150,000       900,000     1,100,000
Operating income (loss)                         (1,000)        200,000     1,000,000     1,500,000
Interest expense, net of amounts capitalized    100,000        120,000       500,000       600,000
Adjusted EBITDA                              $  800,000                 $  2,000,000
"""

_RECON_PAGE_QUARTERLY_ONLY = """\
ALPHA HOSPITALITY CORP
RECONCILIATION OF NET INCOME TO ADJUSTED EBITDA
(In thousands)
                                                Three months ended
                                            December 31,   December 31,
                                                   2022           2021
Operating income (loss)                         (1,000)        200,000
Interest expense, net of amounts capitalized    100,000        120,000
Depreciation and amortization                 1,000,000        250,000
Adjusted EBITDA                                 800,000        900,000
"""

_INCOME_TWO_PERIOD = """\
Consolidated Statement of Income
Beta Foods Inc.
Fiscal years ended December 31, 2022 and 2021
(in millions)
                                                       2022        2021
Net Revenue                                     $    80,000   $  75,000
Cost of sales                                        40,000      38,000
Gross profit                                         40,000      37,000
Operating Profit                                     12,000      10,000
Net interest expense                                 (1,000)     (1,250)
Net income                                      $     9,000   $   7,200
"""

_INCOME_CONTINUED_MISSING = """\
Consolidated Statement of Income
Beta Foods Inc.
Fiscal years ended December 31, 2022 and 2021
(in millions)
                                                       2022        2021
Net Revenue                                     $    80,000   $  75,000
Cost of sales                                        40,000      38,000
Gross profit                                         40,000      37,000
(continued on next page)
"""

_RESTRUCTURING_NOTE = """\
Note 3 — Restructuring and Impairment Charges
A summary of our productivity plan charges is as follows (in millions):
                                                       2022        2021
Cost of sales                                   $        30   $      25
Selling, general and administrative expenses            320         200
Total restructuring and impairment charges      $       350   $     225
"""

_SALES_BRIDGE_FULL = """\
Components of Fiscal 2023 Net Sales growth
                                        Three Months Ended June 30                  Twelve Months Ended June 30
 ($ million)                        Flexibles   Rigid Packaging   Total         Flexibles   Rigid Packaging   Total
 Net sales fiscal year 2023             2,777               897   3,673            11,154             3,540  14,694
 Net sales fiscal year 2022             2,967               942   3,909            11,151             3,393  14,544
 Reported Growth %                        (6)               (5)     (6)                 —                 4       1
 FX %                                       1               (1)       —               (4)               (1)     (3)
 Constant Currency Growth %               (7)               (4)     (6)                 4                 5       4
 Raw Material Pass Through %                1                 —       1                 5                 8       5
 Items affecting comparability %          (3)                 —     (2)               (2)                 —     (1)
 Comparable Constant Currency             (5)               (4)     (5)                 1               (3)       —
 Growth %
"""

_SALES_BRIDGE_MISSING_COMP = """\
Components of Fiscal 2023 Net Sales growth
                                        Three Months Ended June 30                  Twelve Months Ended June 30
 ($ million)                        Flexibles   Rigid Packaging   Total         Flexibles   Rigid Packaging   Total
 Net sales fiscal year 2023             2,777               897   3,673            11,154             3,540  14,694
 Reported Growth %                        (6)               (5)     (6)                 —                 4       1
 FX %                                       1               (1)       —               (4)               (1)     (3)
 Raw Material Pass Through %                1                 —       1                 5                 8       5
"""

_MGMT_PAYMENT_PAGE = """\
ITEM 2. MANAGEMENT'S DISCUSSION AND ANALYSIS
Gamma Pharma Inc.
We expect to incur costs of approximately $500 million in connection with separating Division X, of which approximately 80% has been incurred since inception and through Q2 2023.
"""


def test_generic_note_table_parser_and_continuation_guard() -> None:
    recon_tables = read_generic_note_tables("ALPHA_2022Q4_EARNINGS", 13, _RECON_PAGE_FULL)
    assert len(recon_tables) == 1
    assert recon_tables[0].family == "non_gaap_reconciliation"
    assert [c.basis for c in recon_tables[0].columns] == ["quarterly", "quarterly", "annual", "annual"]

    bridge_tables = read_generic_note_tables("DELTA_2023Q4_EARNINGS", 9, _SALES_BRIDGE_FULL)
    assert len(bridge_tables) == 1
    assert bridge_tables[0].family == "sales_growth_bridge"
    assert any("Comparable Constant Currency Growth %" in r.label for r in bridge_tables[0].rows)

    note_tables = read_generic_note_tables("BETA_2022_10K", 77, _RESTRUCTURING_NOTE)
    assert len(note_tables) == 1
    assert any("Total restructuring" in r.label for r in note_tables[0].rows)

    complete, cont = inspect_statement_continuation(_INCOME_TWO_PERIOD)
    assert complete is True and cont is False
    complete2, cont2 = inspect_statement_continuation(_INCOME_CONTINUED_MISSING)
    assert complete2 is False and cont2 is True


def test_user_defined_ratio_multi_issuer_and_basis_period_guards() -> None:
    # Issuer 1: Adjusted EBIT = 3,500,000 - 1,500,000 - 3,000,000 = -1,000,000; Interest = 500,000 -> -2.00x (negative -> 0)
    q1 = "What was Alpha Hospitality's interest coverage ratio using FY2022 Adjusted EBIT as the numerator and annual Interest Expense as the denominator?"
    cap1 = resolve_capability(q1)
    assert cap1.supported and cap1.operation_id == "user_defined_ratio" and cap1.match is not None
    ret1 = _StubRetriever({("ALPHA_2022Q4_EARNINGS", 13): _RECON_PAGE_FULL}, {"ALPHA_2022Q4_EARNINGS": "Alpha Hospitality Corp"})
    scope1 = FilingScope("ALPHA", ("ALPHA_2022Q4_EARNINGS",))
    res1 = execute_m14_operation(cap1.match, question=q1, retriever=ret1, scope=scope1, aliases=("Alpha Hospitality", "Alpha"), company_name="Alpha Hospitality")
    assert res1["status"] == "VERIFIED"
    assert res1["result_value"] == Decimal("-2.00")
    assert "negative" in res1["answer"].lower()

    # Regression guard 1: Missing D&A (only EBITDA available) MUST NOT swap EBITDA in for Adjusted EBIT!
    ret_no_da = _StubRetriever({("ALPHA_2022Q4_EARNINGS", 13): _RECON_PAGE_NO_DA}, {"ALPHA_2022Q4_EARNINGS": "Alpha Hospitality Corp"})
    res_no_da = execute_m14_operation(cap1.match, question=q1, retriever=ret_no_da, scope=scope1, aliases=("Alpha Hospitality", "Alpha"), company_name="Alpha Hospitality")
    assert res_no_da["status"] == "ABSTAIN"
    assert "adjusted_ebit_basis_mismatch" in res_no_da["reason"]

    # Regression guard 2: Quarterly-only table MUST NOT be used for annual denominator!
    ret_q_only = _StubRetriever({("ALPHA_2022Q4_EARNINGS", 13): _RECON_PAGE_QUARTERLY_ONLY}, {"ALPHA_2022Q4_EARNINGS": "Alpha Hospitality Corp"})
    res_q_only = execute_m14_operation(cap1.match, question=q1, retriever=ret_q_only, scope=scope1, aliases=("Alpha Hospitality", "Alpha"), company_name="Alpha Hospitality")
    assert res_q_only["status"] == "ABSTAIN"

    # Explicit quarterly-as-annual trap question MUST stop release
    q_trap = "Using FY2022 Q4 quarterly interest expense as annual denominator, what is Alpha's FY2022 interest coverage?"
    cap_trap = resolve_capability(q_trap)
    assert cap_trap.match is not None
    res_trap = execute_m14_operation(cap_trap.match, question=q_trap, retriever=ret1, scope=scope1, aliases=("Alpha Hospitality", "Alpha"), company_name="Alpha Hospitality")
    assert res_trap["status"] == "ABSTAIN"
    assert "quarterly_rejected" in res_trap["reason"]

    # Issuer 2 (concise analyst paraphrase): two-period GAAP interest cover comparison (8.00x -> 12.00x, improved!)
    q2 = "Beta Foods FY2022 interest cover vs FY2021 — improved or deteriorated?"
    cap2 = resolve_capability(q2)
    assert cap2.supported and cap2.operation_id == "user_defined_ratio" and cap2.match is not None
    ret2 = _StubRetriever({("BETA_2022_10K", 61): _INCOME_TWO_PERIOD}, {"BETA_2022_10K": "Beta Foods Inc."})
    scope2 = FilingScope("BETA", ("BETA_2022_10K",))
    res2 = execute_m14_operation(cap2.match, question=q2, retriever=ret2, scope=scope2, aliases=("Beta Foods", "Beta"), company_name="Beta Foods")
    assert res2["status"] == "VERIFIED"
    assert res2["result_value"] == Decimal("4.00")
    assert "improved" in res2["answer"].lower()


def test_disclosed_amount_with_exclusions_and_missing_exclusion_partial() -> None:
    q_full = "What was Delta's real change in sales in FY2023 vs FY2022 excluding FX, pass-through costs, and one-off items?"
    cap = resolve_capability(q_full)
    assert cap.supported and cap.operation_id == "disclosed_amount_with_exclusions" and cap.match is not None
    ret_full = _StubRetriever({("DELTA_2023Q4_EARNINGS", 9): _SALES_BRIDGE_FULL}, {"DELTA_2023Q4_EARNINGS": "Delta Packaging"})
    scope = FilingScope("DELTA", ("DELTA_2023Q4_EARNINGS",))
    res_full = execute_m14_operation(cap.match, question=q_full, retriever=ret_full, scope=scope, aliases=("Delta Packaging", "Delta"), company_name="Delta Packaging")
    assert res_full["status"] == "VERIFIED"
    assert res_full["result_value"] == Decimal("0")
    assert len(res_full["cells"]) >= 4  # reported + FX + pass-through + one-off as separate operands

    # Regression guard: missing one explicitly requested exclusion MUST return PARTIAL and name missing operand!
    ret_missing = _StubRetriever({("DELTA_2023Q4_EARNINGS", 9): _SALES_BRIDGE_MISSING_COMP}, {"DELTA_2023Q4_EARNINGS": "Delta Packaging"})
    res_partial = execute_m14_operation(cap.match, question=q_full, retriever=ret_missing, scope=scope, aliases=("Delta Packaging", "Delta"), company_name="Delta Packaging")
    assert res_partial["status"] == "PARTIAL"
    assert "one_off_comparability" in res_partial["reason"]
    assert "one_off_comparability" in res_partial["answer"]


def test_explicit_disclosure_or_absence_and_forecast_and_continuation_guards() -> None:
    # 1. Management-expected future payment ($500M * (1 - 80%) = $100M)
    q_pay = "How much does Gamma Pharma expect to pay to spin off Division X in the future?"
    cap_pay = resolve_capability(q_pay)
    assert cap_pay.supported and cap_pay.operation_id == "explicit_disclosure_or_absence" and cap_pay.match is not None
    ret_pay = _StubRetriever({("GAMMA_2023Q2_10Q", 40): _MGMT_PAYMENT_PAGE}, {"GAMMA_2023Q2_10Q": "Gamma Pharma Inc."})
    scope_pay = FilingScope("GAMMA", ("GAMMA_2023Q2_10Q",))
    res_pay = execute_m14_operation(cap_pay.match, question=q_pay, retriever=ret_pay, scope=scope_pay, aliases=("Gamma Pharma", "Gamma"), company_name="Gamma Pharma")
    assert res_pay["status"] == "VERIFIED"
    assert res_pay["result_value"] == Decimal("100.00")
    assert "future cash payments cannot be inferred" in res_pay["answer"]
    assert "future payment disclosed" not in res_pay["answer"]

    # System-generated forecast MUST remain UNSUPPORTED
    q_fc = "Forecast Gamma Pharma's FY2028 revenue and net income."
    assert resolve_capability(q_fc).supported is False
    graph = SpecialistResearchGraph(router=ComplexityRouter(), retriever=None, generator=None)
    assert graph.run(q_fc).status == "UNSUPPORTED"

    # 2. Named line absent on complete income statement + disclosed in Note 3 ($350M)
    q_abs = "What is the quantity of restructuring costs directly outlined in Beta Foods' income statements for FY2022? If not outlined state 0."
    cap_abs = resolve_capability(q_abs)
    assert cap_abs.supported and cap_abs.operation_id == "explicit_disclosure_or_absence" and cap_abs.match is not None
    ret_abs = _StubRetriever(
        {("BETA_2022_10K", 61): _INCOME_TWO_PERIOD, ("BETA_2022_10K", 77): _RESTRUCTURING_NOTE},
        {"BETA_2022_10K": "Beta Foods Inc."},
    )
    scope_beta = FilingScope("BETA", ("BETA_2022_10K",))
    res_abs = execute_m14_operation(cap_abs.match, question=q_abs, retriever=ret_abs, scope=scope_beta, aliases=("Beta Foods", "Beta"), company_name="Beta Foods")
    assert res_abs["status"] == "VERIFIED"
    assert res_abs["result_value"] == Decimal("350")
    assert "0 directly outlined" in res_abs["answer"]
    assert "350" in res_abs["answer"]
    assert "embedded within operating expense" not in res_abs["answer"]

    # Regression guard: statement continuing onto a missing page MUST abstain, NEVER declare absence!
    ret_cont = _StubRetriever(
        {("BETA_2022_10K", 61): _INCOME_CONTINUED_MISSING},
        {"BETA_2022_10K": "Beta Foods Inc."},
    )
    res_cont = execute_m14_operation(cap_abs.match, question=q_abs, retriever=ret_cont, scope=scope_beta, aliases=("Beta Foods", "Beta"), company_name="Beta Foods")
    assert res_cont["status"] == "ABSTAIN"
    assert "incomplete_statement_continuation" in res_cont["reason"]
