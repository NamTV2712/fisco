"""M4.3 tests: credit facilities, shareholder votes, Pfizer temporal negative, and bounded span selector."""

from __future__ import annotations

import json
from typing import Any

from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.decision.credit_facilities import evaluate_credit_facility_question
from src.decision.disclosure_span_selector import BoundedDisclosureSpanSelector, CandidateSpan
from src.decision.shareholder_votes import is_historical_spinoff_cost_only, match_shareholder_proposal
from src.research.corpus_map import CorpusMap


class _StubRetriever:
    supports_concurrent_retrieval = False

    def __init__(self, chunks: list[dict[str, Any]]):
        self._chunks = chunks
        self.statement_document_ids = frozenset()
        self.trusted_statement_documents = frozenset()

    def retrieve(self, query: str, top_k: int = 8, filters: dict[str, Any] | None = None, **kwargs: Any):
        doc_filter = (filters or {}).get("doc_name")
        docs = set(doc_filter) if isinstance(doc_filter, (list, set, tuple)) else ({doc_filter} if doc_filter else None)
        return [c for c in self._chunks if docs is None or c["doc_name"] in docs][:top_k]


def _chunk(doc: str, company: str, ticker: str, form: str, year: str, page: int, text: str) -> dict[str, Any]:
    return {
        "chunk_id": f"{doc}-p{page}",
        "document_id": doc,
        "doc_name": doc,
        "company": company,
        "ticker": ticker,
        "doc_type": form,
        "reporting_periods": [year],
        "page_number": page,
        "section": "document",
        "source_url": f"https://www.sec.gov/Archives/edgar/data/1/{doc}.pdf",
        "text": text,
    }


PEPSI_CREDIT_8K = """Item 8.01. Other Events.
Effective May 26, 2023, PepsiCo, Inc. terminated the $3,800,000,000 364 day unsecured revolving credit agreement, dated as of May 27, 2022. There were no outstanding borrowings under the 2022 364 Day Credit Agreement at the time of its termination.
On May 26, 2023, PepsiCo entered into a new $4,200,000,000 364 day unsecured revolving credit agreement. The 2023 364 Day Credit Agreement enables PepsiCo and its borrowing subsidiaries to borrow up to $4,200,000,000 in U.S. Dollars and/or Euros. PepsiCo may also, upon the agreement of either the then existing lenders or of additional banks not currently party to the 2023 364 Day Credit Agreement, increase the commitments under the 2023 364 Day Credit Agreement to up to $4,950,000,000.
Effective May 26, 2023, PepsiCo terminated the $3,800,000,000 five year unsecured revolving credit agreement, dated as of May 27, 2022. There were no outstanding borrowings under the 2022 Five Year Credit Agreement at the time of its termination.
On May 26, 2023, PepsiCo entered into a new $4,200,000,000 five year unsecured revolving credit agreement. The 2023 Five Year Credit Agreement enables PepsiCo and its borrowing subsidiaries to borrow up to $4,200,000,000 in U.S. Dollars and/or Euros, including a $750,000,000 swing line subfacility for Euro-denominated borrowings. PepsiCo may also, upon the agreement of either the then existing lenders or of additional banks, increase the commitments to up to $4,950,000,000.
"""

PEPSI_AGM_8K = """Item 5.07. Submission of Matters to a Vote of Security Holders.
PepsiCo, Inc. held its 2023 Annual Meeting of Shareholders on May 3, 2023.
(5) The shareholder proposal regarding independent Board Chair was defeated:
For 250,838,697
Against 746,982,272
Abstain 22,326,920
(8) The shareholder proposal regarding a congruency report on net-zero emissions policies was defeated:
For 19,718,780
Against 977,228,788
Abstain 23,200,321
Broker Non-Votes 172,969,325
"""


def test_credit_facility_increase_and_total_capacity_pepsico_and_second_issuer():
    chunks = [_chunk("PEPSICO_2023_8K_dated-2023-05-30", "PepsiCo", "PEP", "8-K", "2023", 1, PEPSI_CREDIT_8K)]
    graph = SpecialistResearchGraph(router=ComplexityRouter(CorpusMap.from_chunks(chunks)), retriever=_StubRetriever(chunks))

    # 1. PepsiCo 00705: five-year increase = USD 400,000,000 (accordion $4.95B & $750M swingline ignored)
    r_inc = graph.run("By how much did Pepsico increase its unsecured five year revolving credit agreement on May 26, 2023?")
    assert r_inc.status == "VERIFIED"
    assert "USD 400,000,000" in r_inc.answer

    # 2. PepsiCo 00882: total committed borrowing capacity = USD 8,400,000,000 ($4.2B + $4.2B; accordion ignored)
    r_cap = graph.run("As of May 26, 2023, what is the total amount Pepsico may borrow under its unsecured revolving credit agreements?")
    assert r_cap.status == "VERIFIED"
    assert "USD 8,400,000,000" in r_cap.answer

    # 3. Second issuer generalization (Beta Corp single-sentence from-to increase)
    beta_text = (
        "On June 15, 2024, Beta Corp amended its five-year revolving credit facility, increasing aggregate "
        "borrowing capacity from $1.5 billion to $2.0 billion. Beta Corp may request an accordion increase of up to $500 million."
    )
    beta_ans = evaluate_credit_facility_question(
        question="How much did Beta Corp increase its five-year credit facility on June 15, 2024?",
        company="Beta Corp",
        text=beta_text,
    )
    assert beta_ans is not None
    assert str(beta_ans.amount_usd) == "500000000"

    # 4. Negative controls: accordion-only text and wrong date MUST withhold!
    accordion_only = (
        "On May 26, 2023, Beta Corp may request an option to increase its five-year credit facility from $1.5 billion to $2.0 billion."
    )
    assert evaluate_credit_facility_question(
        question="How much did Beta Corp increase its five-year credit facility on May 26, 2023?",
        company="Beta Corp",
        text=accordion_only,
    ) is None
    assert evaluate_credit_facility_question(
        question="How much did PepsiCo increase its five-year credit facility on June 1, 2023?",
        company="PepsiCo",
        text=PEPSI_CREDIT_8K,
    ) is None


def test_shareholder_vote_outcome_pepsico_second_issuer_and_controls():
    chunks = [_chunk("PEPSICO_2023_8K_dated-2023-05-05", "PepsiCo", "PEP", "8-K", "2023", 3, PEPSI_AGM_8K)]
    graph = SpecialistResearchGraph(router=ComplexityRouter(CorpusMap.from_chunks(chunks)), retriever=_StubRetriever(chunks))

    # 1. PepsiCo 01482: congruency report on net-zero emissions policies was defeated
    res = graph.run(
        "At the Pepsico AGM held on May 3, 2023, what was the outcome of the shareholder vote on the "
        "shareholder proposal for a congruency report by Pepsico on net-zero emissions policies?"
    )
    assert res.status == "VERIFIED"
    assert "defeated" in res.answer.lower()
    assert "19,718,780" in res.answer

    # 2. Second issuer approval
    other = """(4) The shareholder proposal regarding annual climate lobbying disclosure was approved:
For 610,000,000
Against 320,000,000
Abstain 12,000,000
"""
    prop = match_shareholder_proposal(
        question="What was the outcome of the shareholder proposal regarding climate lobbying disclosure at Gamma Corp?",
        company="Gamma Corp",
        text=other,
    )
    assert prop is not None and prop.outcome == "approved"

    # 3. Negative control: vote counts contradict stated outcome -> withhold!
    contradicted = """(4) The shareholder proposal regarding annual climate lobbying disclosure was defeated:
For 610,000,000
Against 320,000,000
"""
    assert match_shareholder_proposal(
        question="What was the outcome of the shareholder proposal regarding climate lobbying disclosure at Gamma Corp?",
        company="Gamma Corp",
        text=contradicted,
    ) is None


def test_pfizer_temporal_negative_does_not_assert_new_2023_spinoff():
    pfizer_q2_2023_text = (
        "We expect to incur costs of approximately $700 million in connection with separating Upjohn, "
        "of which approximately 90% has been incurred since inception."
    )
    question = "As of Q2'2023, is Pfizer spinning off any large business segments?"
    assert is_historical_spinoff_cost_only(question, pfizer_q2_2023_text) is True

    chunks = [_chunk("Pfizer_2023Q2_10Q", "Pfizer", "PFE", "10-Q", "2023", 40, pfizer_q2_2023_text)]
    graph = SpecialistResearchGraph(router=ComplexityRouter(CorpusMap.from_chunks(chunks)), retriever=_StubRetriever(chunks))
    res = graph.run(question)
    # MUST NOT release a false VERIFIED affirmative answer claiming a 2023 spin-off!
    assert res.status != "VERIFIED"


def test_bounded_disclosure_span_selector_verifies_span_ids_and_fails_closed():
    spans = [
        CandidateSpan(span_id="s1", document_id="DOC", page_number=1, text="Terminated $3.8B facility."),
        CandidateSpan(span_id="s2", document_id="DOC", page_number=1, text="Entered $4.2B facility."),
    ]

    # Disabled selector makes 0 calls
    disabled = BoundedDisclosureSpanSelector(caller=None).select(
        question="Credit facility increase?", disclosure_kind="credit_facility", candidates=spans,
    )
    assert disabled.attempted is False and disabled.calls == 0

    class _FakeCaller:
        def __init__(self, reply: str):
            self.reply = reply
            self.calls = 0

        def select_json(self, *, system_prompt: str, user_prompt: str, max_tokens: int):
            self.calls += 1
            return self.reply, 120, 40, 0.0002

    # Valid bounded 1-call selection
    ok_caller = _FakeCaller(json.dumps({
        "selections": [
            {"span_id": "s1", "role": "facility_terminated"},
            {"span_id": "s2", "role": "facility_entered"},
        ]
    }))
    ok = BoundedDisclosureSpanSelector(caller=ok_caller).select(
        question="Credit facility increase?", disclosure_kind="credit_facility", candidates=spans,
    )
    assert ok.attempted is True and ok.calls == 1 and ok.failure_reason is None
    assert [s.span_id for s in ok.verified_spans] == ["s1", "s2"]

    # Hallucinated span_id fails closed!
    bad_caller = _FakeCaller(json.dumps({
        "selections": [{"span_id": "s999_invented", "role": "facility_entered"}]
    }))
    bad = BoundedDisclosureSpanSelector(caller=bad_caller).select(
        question="Credit facility increase?", disclosure_kind="credit_facility", candidates=spans,
    )
    assert bad.failure_reason == "unverified_span_id_or_role"
    assert bad.verified_spans == ()
