"""M15 tests: structure-preserving chunking and ALCE/FinRank counterfactual evidence-control checks."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from src.decision.capability_registry import resolve_capability
from src.research.filing_scope import FilingScope
from src.retrieval.structure_chunks import build_structure_preserving_chunks, structure_rerank_score
from src.runtime.sec_m14_operations import execute_m14_operation


class _MemoryRetriever:
    def __init__(self, pages: dict[tuple[str, int], str], company_by_doc: dict[str, str]):
        self._pages = pages
        self.chunks = [
            {
                "chunk_id": f"{doc}:p{pg}:c0",
                "document_id": doc,
                "doc_name": doc,
                "page_number": pg,
                "text": txt,
                "company": company_by_doc[doc],
                "doc_type": "EARNINGS" if "EARNINGS" in doc else "10-K",
                "source_url": f"https://www.sec.gov/Archives/{doc}.pdf",
            }
            for (doc, pg), txt in pages.items()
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
        return "sha256:" + "2" * 64


_RECON_VALID = """\
OMEGA RESORTS CORP
RECONCILIATION OF NET INCOME TO ADJUSTED EBITDAR
(In thousands)
                                                Three months ended         Twelve months ended
                                            December 31,   December 31,  December 31,  December 31,
                                                   2022           2021          2022          2021
Net income                                      200,000        150,000       900,000     1,100,000
Operating income (loss)                         (1,000)        200,000     1,000,000     1,500,000
Interest expense, net of amounts capitalized    100,000        120,000       500,000       600,000
Depreciation and amortization                 1,000,000        250,000     2,000,000     1,000,000
Triple-net operating lease rent expense         500,000        200,000     1,000,000       800,000
Adjusted EBITDAR                             $  800,000                 $  4,000,000
"""

_RECON_ALT_VALID = """\
OMEGA RESORTS CORP — REVISED FILING EXHIBIT
RECONCILIATION OF NET INCOME TO ADJUSTED EBITDAR
(In thousands)
                                                Three months ended         Twelve months ended
                                            December 31,   December 31,  December 31,  December 31,
                                                   2022           2021          2022          2021
Net income                                      200,000        150,000       900,000     1,100,000
Operating income (loss)                         (1,000)        200,000     1,000,000     1,500,000
Interest expense, net of amounts capitalized    100,000        120,000       500,000       600,000
Depreciation and amortization                 1,000,000        250,000     2,000,000     1,000,000
Triple-net operating lease rent expense         500,000        200,000     1,000,000       800,000
Adjusted EBITDAR                             $  800,000                 $  4,000,000
"""


def test_structure_preserving_chunks_attach_coordinates_and_score_headers() -> None:
    pages = {("OMEGA_2022Q4_EARNINGS", 13): _RECON_VALID}
    base_chunks = [{"chunk_id": "c1", "document_id": "OMEGA_2022Q4_EARNINGS", "page_number": 13, "text": _RECON_VALID}]
    enriched = build_structure_preserving_chunks(base_chunks, pages)
    assert len(enriched) == 1
    meta = enriched[0]["structure_metadata"]
    assert meta["scale"] == "thousands"
    assert "FY2022" in meta["periods"]
    assert meta["source_coordinates"] == {"document_id": "OMEGA_2022Q4_EARNINGS", "page_number": 13}
    assert structure_rerank_score("reconciliation adjusted EBITDAR FY2022", enriched[0]) > 0.0


def test_alce_counterfactual_removing_supporting_cell_withdraws_claim() -> None:
    q = "What was Omega Resorts' interest coverage ratio using FY2022 Adjusted EBIT as the numerator and annual Interest Expense as the denominator?"
    cap = resolve_capability(q)
    assert cap.match is not None

    # 1. Original valid evidence -> VERIFIED (Adjusted EBIT = 4,000,000 - 1,000,000 - 2,000,000 = 1,000,000 / 500,000 = 2.00x)
    ret_valid = _MemoryRetriever({("OMEGA_2022Q4_EARNINGS", 13): _RECON_VALID}, {"OMEGA_2022Q4_EARNINGS": "Omega Resorts Corp"})
    scope = FilingScope("OMEGA", ("OMEGA_2022Q4_EARNINGS",))
    res_ok = execute_m14_operation(cap.match, question=q, retriever=ret_valid, scope=scope, aliases=("Omega Resorts", "Omega"), company_name="Omega Resorts")
    assert res_ok["status"] == "VERIFIED"
    assert res_ok["result_value"] == Decimal("2.00")

    # 2. Counterfactual removal: delete the supporting D&A row -> claim MUST be withdrawn (ABSTAIN)!
    removed_da = "\n".join(line for line in _RECON_VALID.splitlines() if "Depreciation and amortization" not in line)
    ret_removed = _MemoryRetriever({("OMEGA_2022Q4_EARNINGS", 13): removed_da}, {"OMEGA_2022Q4_EARNINGS": "Omega Resorts Corp"})
    res_withdrawn = execute_m14_operation(cap.match, question=q, retriever=ret_removed, scope=scope, aliases=("Omega Resorts", "Omega"), company_name="Omega Resorts")
    assert res_withdrawn["status"] == "ABSTAIN"

    # 3. Counterfactual substitution: replace original document with alternate valid exhibit -> still VERIFIED bound to new doc!
    ret_sub = _MemoryRetriever({("OMEGA_2022Q4_EARNINGS_ALT", 5): _RECON_ALT_VALID}, {"OMEGA_2022Q4_EARNINGS_ALT": "Omega Resorts Corp"})
    scope_sub = FilingScope("OMEGA", ("OMEGA_2022Q4_EARNINGS_ALT",))
    res_sub = execute_m14_operation(cap.match, question=q, retriever=ret_sub, scope=scope_sub, aliases=("Omega Resorts", "Omega"), company_name="Omega Resorts")
    assert res_sub["status"] == "VERIFIED"
    assert res_sub["result_value"] == Decimal("2.00")
    assert all(c.document_id == "OMEGA_2022Q4_EARNINGS_ALT" and c.page == 5 for c in res_sub["cells"])


def test_alce_counterfactual_removing_qualifier_withdraws_management_payment() -> None:
    q = "How much does Zeta Bio expect to pay to spin off Unit B in the future?"
    cap = resolve_capability(q)
    assert cap.match is not None
    full_text = (
        "Zeta Bio Inc. Management Discussion.\n"
        "We expect to incur costs of approximately $400 million in connection with separating Unit B, "
        "of which approximately 75% has been incurred since inception and through Q2 2023."
    )
    ret_ok = _MemoryRetriever({("ZETA_2023Q2_10Q", 12): full_text}, {"ZETA_2023Q2_10Q": "Zeta Bio Inc."})
    scope = FilingScope("ZETA", ("ZETA_2023Q2_10Q",))
    res_ok = execute_m14_operation(cap.match, question=q, retriever=ret_ok, scope=scope, aliases=("Zeta Bio", "Zeta"), company_name="Zeta Bio")
    assert res_ok["status"] == "VERIFIED"
    assert res_ok["result_value"] == Decimal("100.00")

    # Remove the "% incurred" qualifier -> system MUST withdraw instead of guessing remaining cost!
    stripped = "Zeta Bio Inc. Management Discussion.\nWe expect to incur costs of approximately $400 million in connection with separating Unit B."
    ret_no_qual = _MemoryRetriever({("ZETA_2023Q2_10Q", 12): stripped}, {"ZETA_2023Q2_10Q": "Zeta Bio Inc."})
    res_no_qual = execute_m14_operation(cap.match, question=q, retriever=ret_no_qual, scope=scope, aliases=("Zeta Bio", "Zeta"), company_name="Zeta Bio")
    assert res_no_qual["status"] == "ABSTAIN"
