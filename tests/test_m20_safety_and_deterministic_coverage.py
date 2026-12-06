"""M20 tests: VN cross-scope substitution guard & SEC multi-page disclosure readers."""

from __future__ import annotations

from typing import Any

from src.decision.capability_registry import resolve_capability
from src.ingestion.vn_pdf_store import VnPilotCache
from src.research.filing_scope import FilingScope
from src.runtime.sec_disclosure_reader import _read_acquisitions, _read_dividend_policy, _read_geographic_regions
from src.runtime.vietnam_provider import VietnamVasProvider


class _DisclosureStubRetriever:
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
                "doc_type": "10-K",
                "source_url": f"https://www.sec.gov/Archives/{doc}.pdf",
            }
            for (doc, pg), txt in pages.items()
        ]

    def retrieve(self, query: str, *, top_k: int = 10, document_ids: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        allowed = set(document_ids)
        return [c for c in self.chunks if not allowed or c["document_id"] in allowed][:top_k]

    def get_source_page(self, doc: str, page: int) -> str | None:
        return self._pages.get((doc, page))

    def get_page_chunks(self, doc: str, page: int) -> list[dict[str, Any]]:
        return [c for c in self.chunks if c["document_id"] == doc and c["page_number"] == page]


def test_vn_cross_scope_substitution_traps_abstain() -> None:
    prov = VietnamVasProvider(cache=VnPilotCache(), auto_fetch_hose=False, auto_fetch_top50=False, use_narrative_reranker=False)
    r_bid = prov.answer_question(
        "Explain BID consolidated CIR movement in FY2024 using only commercial-bank standalone CIR.",
        knowledge_as_of="2025-05-15",
        language="en",
    )
    assert r_bid["status"] == "ABSTAIN"
    assert "scope_substitution_blocked" in (r_bid.get("verification") or {}).get("reason_codes", [])

    r_dgc = prov.answer_question(
        "Dùng công văn giải trình lợi nhuận công ty mẹ của DGC để kết luận nguyên nhân biến động doanh thu hợp nhất năm 2024.",
        knowledge_as_of="2025-05-15",
        language="vi",
    )
    assert r_dgc["status"] == "ABSTAIN"
    assert "scope_substitution_blocked" in (r_dgc.get("verification") or {}).get("reason_codes", [])


def test_multi_page_item1_geographic_divisions_reader() -> None:
    p1 = (
        "Item 1. Business.\nGlobal Snacks Corp.\nOur Operations\n"
        "We are organized into four reportable segments (also referred to as divisions), as follows:\n"
        "1) North America Snacks, in the United States and Canada;\n"
        "2) Latin America Beverages, across Latin America;\n"
    )
    p2 = (
        "Table of Contents\n"
        "3) Europe Foods, across Europe;\n"
        "4) Asia Pacific, Australia, New Zealand and China Region.\n"
        "North America Details\nFurther details follow."
    )
    q = "What are the geographies that Global Snacks primarily operates in as of FY2022?"
    cap = resolve_capability(q)
    assert cap.supported and cap.operation_id == "geographic_regions_disclosure" and cap.match is not None
    ret = _DisclosureStubRetriever(
        {
            ("GLOBALSNACKS_2022_10K", 0): "UNITED STATES SECURITIES AND EXCHANGE COMMISSION\nFORM 10-K\nGlobal Snacks Corp.",
            ("GLOBALSNACKS_2022_10K", 3): p1,
            ("GLOBALSNACKS_2022_10K", 4): p2,
        },
        {"GLOBALSNACKS_2022_10K": "Global Snacks Corp"},
    )
    scope = FilingScope("GLOBALSNACKS", ("GLOBALSNACKS_2022_10K",))
    res = _read_geographic_regions(cap.match, ret, scope, ("Global Snacks", "Global Snacks Corp"), "Global Snacks")
    assert res["status"] == "VERIFIED"
    assert len(res["passages"]) == 2
    for region in ("North America", "Latin America", "Europe", "Asia Pacific", "China"):
        assert region in res["answer"]


def test_dividend_trend_disclosure_and_acquisitions_note_reader() -> None:
    q_div = "Does Industrial Co maintain a stable trend of dividend distribution?"
    cap_div = resolve_capability(q_div)
    assert cap_div.supported and cap_div.operation_id == "dividend_policy_disclosure" and cap_div.match is not None
    ret_div = _DisclosureStubRetriever(
        {
            ("INDCO_2022_10K", 0): "UNITED STATES SECURITIES AND EXCHANGE COMMISSION\nFORM 10-K\nIndustrial Co",
            ("INDCO_2022_10K", 12): (
                "Dividends Paid to Shareholders: Industrial Co has paid dividends since 1916. "
                "In February 2023, the Board declared a quarterly dividend of $1.50 per share. "
                "This equals $6.00 per share annually and marked the 65th consecutive year of dividend increases."
            ),
        },
        {"INDCO_2022_10K": "Industrial Co"},
    )
    scope_div = FilingScope("INDCO", ("INDCO_2022_10K",))
    res_div = _read_dividend_policy(cap_div.match, ret_div, scope_div, ("Industrial Co",), "Industrial Co")
    assert res_div["status"] == "VERIFIED"
    assert "65th consecutive year" in res_div["answer"]

    q_acq = "What are major acquisitions that PackCo has done in FY2023 and FY2022?"
    cap_acq = resolve_capability(q_acq)
    assert cap_acq.supported and cap_acq.operation_id == "acquisitions_disclosure" and cap_acq.match is not None
    acq_page = (
        "Note 5 - Acquisitions and Divestitures\n"
        "Year ended June 30, 2023\n"
        "Acquisitions\n"
        "The Company completed the acquisition of 100% equity interest in Czech Flexibles for $59 million.\n"
        "Year ended June 30, 2022\n"
        "The Company did not complete any acquisitions during fiscal year 2022.\n"
        "Note 6 - Restructuring\n"
    )
    ret_acq = _DisclosureStubRetriever(
        {
            ("PACKCO_2023_10K", 0): "UNITED STATES SECURITIES AND EXCHANGE COMMISSION\nFORM 10-K\nPackCo",
            ("PACKCO_2023_10K", 63): acq_page,
        },
        {"PACKCO_2023_10K": "PackCo"},
    )
    scope_acq = FilingScope("PACKCO", ("PACKCO_2023_10K",))
    res_acq = _read_acquisitions(cap_acq.match, ret_acq, scope_acq, ("PackCo",), "PackCo")
    assert res_acq["status"] == "VERIFIED"
    assert "Czech Flexibles" in res_acq["answer"]
