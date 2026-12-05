"""M2 tests: capability registry, shared live/frozen routing, paraphrases, reversed periods, and negative controls."""

from __future__ import annotations

from datetime import date

from src.agent.complexity_router import ComplexityRouter, CorpusMap
from src.agent.specialist_graph import SpecialistResearchGraph
from src.decision.capability_registry import (
    CAPABILITY_REGISTRY,
    TraceStopCategory,
    classify_stop_category,
    detect_capability_operation,
    resolve_capability,
)
from src.runtime.live_sec_planner import plan_capability_decision


class _StubPageRetriever:
    supports_document_scope = True

    def __init__(self, chunks: list[dict], pages: dict[tuple[str, int], str]):
        self.chunks = chunks
        self.pages = pages

    def retrieve(self, query: str, *, top_k: int, document_ids=None, **kwargs):
        allowed = set(document_ids) if document_ids else None
        out = [c for c in self.chunks if allowed is None or c["document_id"] in allowed]
        return out[:top_k]

    def retrieve_statement_candidates(self, document_ids, kind, *, top_k: int):
        allowed = set(document_ids)
        return [c for c in self.chunks if c["document_id"] in allowed][:top_k]

    def get_source_page(self, document: str, page_number: int) -> str | None:
        return self.pages.get((document, page_number))

    def get_page_chunks(self, document: str, page_number: int) -> list[dict]:
        return [c for c in self.chunks if c["document_id"] == document and c["page_number"] == page_number]


def _chunk(doc: str, company: str, page: int, text: str, idx: int = 0) -> dict:
    return {
        "doc_name": doc,
        "document_id": doc,
        "company": company,
        "chunk_id": f"{doc}_p{page:04d}_c{idx:03d}",
        "chunk_index": idx,
        "page_number": page,
        "doc_type": "10-K",
        "filing_date": "2025-02-15",
        "reporting_periods": ["2024"],
        "source_url": f"https://example.com/{doc}.pdf",
        "text": text,
    }


def test_shared_capability_decision_parity_between_frozen_and_live_entry_points() -> None:
    questions = [
        "Has Example Corp increased its debt on balance sheet between FY2024 and FY2023?",
        "Has Example Corp's acid-test ratio improved between FY2023 and FY2024?",
        "How much did Example Corp's effective income tax rate change between FY2023 and FY2024?",
        "Among operating, investing, and financing activities, which brought in the most cash flow for Example Corp in FY2024?",
        "What was the largest liability on Example Corp's balance sheet in FY2024?",
        "What was Example Corp's adjusted non-GAAP EBITDA in FY2024?",
    ]
    for q in questions:
        frozen = resolve_capability(q)
        live = plan_capability_decision(q)
        assert frozen == live


def test_reversed_periods_and_paraphrases_normalize_chronologically() -> None:
    m1 = detect_capability_operation("Did Northstar reduce its total debt between FY2024 and FY2023?")
    m2 = detect_capability_operation("Did Northstar reduce its total debt between FY2023 and FY2024?")
    assert m1 is not None and m2 is not None
    assert m1.operation_id == m2.operation_id == "debt_movement"
    assert m1.periods == m2.periods == ("FY2023", "FY2024")

    qr = detect_capability_operation("What is Northstar's acid-test ratio for FY2024?")
    etr = detect_capability_operation("How much has Northstar's effective tax rate changed between FY2024 and FY2023?")
    assert qr is not None and CAPABILITY_REGISTRY[qr.operation_id].family == "ratio"
    assert etr is not None and CAPABILITY_REGISTRY[etr.operation_id].family == "percentage_point_change"
    assert etr.periods == ("FY2023", "FY2024")


def test_stop_categories_are_orthogonal() -> None:
    assert classify_stop_category(("metric_not_recognized",)) == TraceStopCategory.OPERATION_UNSUPPORTED
    assert classify_stop_category(("eligible_filing_missing:no_balance_sheet",)) == TraceStopCategory.ELIGIBLE_FILING_MISSING
    assert classify_stop_category(("operand_missing:incomplete_comparison_set",)) == TraceStopCategory.OPERAND_MISSING
    assert classify_stop_category(("evidence_conflicting:tied_ranking",)) == TraceStopCategory.EVIDENCE_CONFLICTING


def test_debt_movement_quick_ratio_and_rankings_on_independent_issuer_with_negative_controls() -> None:
    cover = "FORM 10-K\nFor the fiscal year ended December 31, 2024\nCommission File Number 001-99999\nZephyr Holdings, Inc."
    bs_text = (
        "Zephyr Holdings, Inc. and Subsidiary Companies\n"
        "Consolidated Balance Sheets\n"
        "(In millions)\n"
        "December 31, 2024 December 31, 2023\n"
        "Assets\n"
        "Current assets:\n"
        "Cash and cash equivalents $ 300 $ 200\n"
        "Accounts receivable, net 400 350\n"
        "Inventories 500 550\n"
        "Total current assets 1,200 1,100\n"
        "Total assets $ 3,000 $ 2,800\n"
        "Liabilities\n"
        "Accounts payable $ 250 $ 200\n"
        "Current portion of long-term debt 100 150\n"
        "Total current liabilities 1,000 1,000\n"
        "Long-term debt 900 1,100\n"
        "Other liabilities 250 150\n"
        "Total liabilities $ 1,500 $ 1,600\n"
    )
    cf_complete = (
        "Zephyr Holdings, Inc.\n"
        "Consolidated Statements of Cash Flows\n"
        "(In millions)\n"
        "Years Ended December 31, 2024 2023\n"
        "Cash provided (used) by operations $ 620 $ 510\n"
        "Cash provided (used) by investing activities (240) (190)\n"
        "Cash provided (used) by financing activities (310) (280)\n"
    )
    cf_incomplete = (
        "Zephyr Holdings, Inc.\n"
        "Consolidated Statements of Cash Flows\n"
        "(In millions)\n"
        "Years Ended December 31, 2024 2023\n"
        "Cash provided (used) by operations $ 620 $ 510\n"
        "Cash provided (used) by investing activities (240) (190)\n"
    )

    doc = "ZEPHYR_2024_10K"
    chunks = [
        _chunk(doc, "Zephyr Holdings", 0, cover),
        _chunk(doc, "Zephyr Holdings", 10, bs_text),
        _chunk(doc, "Zephyr Holdings", 11, cf_complete),
    ]
    pages = {(doc, 0): cover, (doc, 10): bs_text, (doc, 11): cf_complete}
    router = ComplexityRouter(CorpusMap.from_chunks(chunks))
    graph = SpecialistResearchGraph(router=router, retriever=_StubPageRetriever(chunks, pages))

    # 1. Debt movement (FY2023 = 1,250 -> FY2024 = 1,000 => decreased by 250M, -20.00%)
    r_debt = graph.run("Has Zephyr Holdings increased its debt on balance sheet between FY2024 and FY2023?")
    assert r_debt.status == "VERIFIED"
    assert "No." in r_debt.answer and "250 million" in r_debt.answer and "-20.00%" in r_debt.answer

    # 2. Quick ratio change (FY2023 = (1100-550)/1000 = 0.55 -> FY2024 = (1200-500)/1000 = 0.70 => improved)
    r_qr = graph.run("Has Zephyr Holdings's quick ratio improved or declined between FY2024 and FY2023?")
    assert r_qr.status == "VERIFIED"
    assert "improved" in r_qr.answer and "0.55" in r_qr.answer and "0.70" in r_qr.answer

    # 3. Complete cash flow ranking (operating 620 > investing -240 > financing -310)
    r_cf = graph.run("Among operations, investing, and financing activities, which brought in the most cash flow for Zephyr Holdings in FY2024?")
    assert r_cf.status == "VERIFIED"
    assert "operating activities" in r_cf.answer.lower()

    # 4. Complete balance sheet liability ranking (250 + 100 + 900 + 250 = 1,500 == Total liabilities -> Long-term debt)
    r_bs = graph.run("What was the largest liability in Zephyr Holdings's Balance Sheet in 2024?")
    assert r_bs.status == "VERIFIED"
    assert r_bs.answer.startswith("Long-term debt")

    # 5. Negative control: incomplete cash flow set MUST ABSTAIN
    chunks_inc = [chunks[0], chunks[1], _chunk(doc, "Zephyr Holdings", 11, cf_incomplete)]
    pages_inc = {(doc, 0): cover, (doc, 10): bs_text, (doc, 11): cf_incomplete}
    graph_inc = SpecialistResearchGraph(
        router=ComplexityRouter(CorpusMap.from_chunks(chunks_inc)),
        retriever=_StubPageRetriever(chunks_inc, pages_inc),
    )
    r_inc = graph_inc.run("Among operations, investing, and financing activities, which brought in the most cash flow for Zephyr Holdings in FY2024?")
    assert r_inc.status == "ABSTAIN"
    assert any("incomplete_comparison_set" in c for c in r_inc.verification.reason_codes)

    # 6. Negative control: issuer substitution (wrong issuer must NOT read Zephyr's balance sheet)
    r_wrong = graph.run("Has Other Corp increased its debt on balance sheet between FY2024 and FY2023?")
    assert r_wrong.status != "VERIFIED"

    # 7. Negative control: published_by cutoff before filing date blocks release
    r_cut = graph.run(
        "Has Zephyr Holdings increased its debt on balance sheet between FY2024 and FY2023?",
        published_by=date(2024, 12, 31),
    )
    assert r_cut.status == "ABSTAIN"
    assert any("eligible_filing_missing" in c for c in r_cut.verification.reason_codes)
