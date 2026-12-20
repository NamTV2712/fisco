"""Tests for Neuro-Symbolic Structured NLU Compiler, Open-Topic Narrative QA,
generalized Inline XBRL dimension matching, and Groq adapter wiring.

All tests run 100% offline using pinned SEC fixtures and injected fake LLM callables.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.runtime.concept_discovery import discover_issuer_concepts
from src.runtime.dimensional_facts import _member_matches_label
from src.runtime.live_sec import LiveSecService
from src.runtime.neuro_symbolic import (
    build_env_intent_llm,
    build_groq_intent_llm,
    compile_structured_live_intent,
)
from tests.fixtures.pilot_qualification import build_pinned_12_issuer_corpus
from tests.test_live_sec_service import FakeSecClient


def _build_extended_corpus() -> dict[str, bytes]:
    blobs = dict(build_pinned_12_issuer_corpus())

    # 1. Add an unmapped GAAP line item (ShareBasedCompensation) to AAPL companyfacts
    aapl_facts_url = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"
    aapl_facts = json.loads(blobs[aapl_facts_url].decode("utf-8"))
    aapl_sub_url = "https://data.sec.gov/submissions/CIK0000320193.json"
    aapl_sub = json.loads(blobs[aapl_sub_url].decode("utf-8"))
    recent = aapl_sub["filings"]["recent"]
    aapl_q2_idx = next(i for i, d in enumerate(recent["reportDate"]) if d == "2025-03-29")
    aapl_q2_acc = recent["accessionNumber"][aapl_q2_idx]
    aapl_q2_doc = recent["primaryDocument"][aapl_q2_idx]

    aapl_facts["facts"]["us-gaap"]["ShareBasedCompensation"] = {
        "label": "Share-Based Compensation",
        "description": "Amount of noncash expense for share-based payment arrangement.",
        "units": {
            "USD": [
                {
                    "start": "2024-12-29",
                    "end": "2025-03-29",
                    "val": 3226000000,
                    "accn": aapl_q2_acc,
                    "fy": 2025,
                    "fp": "Q2",
                    "form": "10-Q",
                    "filed": "2025-05-02",
                    "frame": "CY2025Q1",
                }
            ]
        },
    }
    blobs[aapl_facts_url] = json.dumps(aapl_facts, sort_keys=True).encode("utf-8")

    # 2. Add a share repurchase (open-topic) disclosure paragraph to AAPL Q2 FY2025 10-Q HTML
    aapl_q2_url = f"https://www.sec.gov/Archives/edgar/data/320193/{aapl_q2_acc.replace('-', '')}/{aapl_q2_doc}"
    buyback_section = (
        b"<h2>Note 9 - Shareholders' Equity</h2>"
        b"<p>During the three months ended March 29, 2025, Apple repurchased 108 million shares of its "
        b"common stock for $25.0 billion under its share repurchase program authorized by the Board of Directors.</p>"
        b"</body>"
    )
    blobs[aapl_q2_url] = blobs[aapl_q2_url].replace(b"</body>", buyback_section)

    # 3. Add a dynamic non-hardcoded segment (`msft:IntelligentCloudMember`) to MSFT Q2 FY2025 10-Q HTML
    msft_sub_url = "https://data.sec.gov/submissions/CIK0000789019.json"
    msft_sub = json.loads(blobs[msft_sub_url].decode("utf-8"))
    msft_recent = msft_sub["filings"]["recent"]
    msft_q2_idx = next(i for i, d in enumerate(msft_recent["reportDate"]) if d == "2025-03-29")
    msft_q2_acc = msft_recent["accessionNumber"][msft_q2_idx]
    msft_q2_doc = msft_recent["primaryDocument"][msft_q2_idx]
    msft_q2_url = f"https://www.sec.gov/Archives/edgar/data/789019/{msft_q2_acc.replace('-', '')}/{msft_q2_doc}"

    ic_ctx = (
        b'<xbrli:context id="c_msft_ic_q2">'
        b'<xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000789019</xbrli:identifier>'
        b"<xbrli:segment>"
        b'<xbrldi:explicitMember dimension="us-gaap:StatementBusinessSegmentsAxis">msft:IntelligentCloudMember</xbrldi:explicitMember>'
        b"</xbrli:segment></xbrli:entity>"
        b"<xbrli:period><xbrli:startDate>2024-12-29</xbrli:startDate><xbrli:endDate>2025-03-29</xbrli:endDate></xbrli:period>"
        b"</xbrli:context>"
        b"</ix:resources>"
    )
    ic_row = (
        b'<tr><td>Intelligent Cloud</td><td><ix:nonFraction id="f_msft_ic_q2" '
        b'name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" '
        b'contextRef="c_msft_ic_q2" unitRef="usd" scale="6">26,751</ix:nonFraction></td></tr>'
        b"</table>"
    )
    msft_html = blobs[msft_q2_url]
    msft_html = msft_html.replace(b"</ix:resources>", ic_ctx, 1)
    msft_html = msft_html.replace(b"</table>", ic_row, 1)
    blobs[msft_q2_url] = msft_html
    return blobs


def test_deterministic_fast_path_never_calls_llm(tmp_path: Path) -> None:
    corpus = _build_extended_corpus()
    calls = {"n": 0}

    def _spy_llm(_sys: str, _usr: str) -> str:
        calls["n"] += 1
        return '{"intent_type": "unsupported"}'

    svc = LiveSecService(root=tmp_path, client=FakeSecClient(corpus), intent_fallback_llm=_spy_llm)
    res = svc.answer_live_question("What was Apple's revenue in Q2 FY2025?", knowledge_as_of="2025-06-01")
    assert res["status"] == "VERIFIED"
    assert calls["n"] == 0
    assert "nlu_compiler" not in res


def test_colloquial_vietnamese_lookup_compiled_and_verified(tmp_path: Path) -> None:
    corpus = _build_extended_corpus()

    def _llm(_sys: str, _usr: str) -> str:
        return json.dumps({
            "intent_type": "lookup",
            "issuers": ["AAPL"],
            "metrics": ["revenue"],
            "periods": [{"mode": "explicit", "quarter": "Q2", "year": 2025, "year_to_date": False}],
            "reporting_basis": "latest_known_by_cutoff",
            "accounting_basis": "GAAP",
        })

    svc = LiveSecService(root=tmp_path, client=FakeSecClient(corpus), intent_fallback_llm=_llm)
    res = svc.answer_live_question(
        "Nhà Táo bán hàng thu về tổng cộng bao nhiêu tiền trong quý hai năm tài chính 2025?",
        knowledge_as_of="2025-06-01",
    )
    assert res["status"] == "VERIFIED"
    assert res["nlu_compiler"]["used_llm"] is True
    assert res["nlu_compiler"]["status"] == "compiled"
    assert res["cells"][0]["value"] == "95359000000"


def test_dynamic_non_hardcoded_segment_refuses_offline_and_verifies_with_compiler(tmp_path: Path) -> None:
    corpus = _build_extended_corpus()
    assert _member_matches_label("msft:IntelligentCloudMember", "Intelligent Cloud")
    assert _member_matches_label("aapl:WearablesHomeAndAccessoriesMember", "Wearables, Home and Accessories")
    assert not _member_matches_label("aapl:GreaterChinaSegmentMember", "China")

    # 1. Offline without LLM: explicit segment cue MUST NOT substitute consolidated MSFT revenue as VERIFIED
    svc_offline = LiveSecService(root=tmp_path / "off", client=FakeSecClient(corpus))
    res_off = svc_offline.answer_live_question(
        "Doanh thu mảng Intelligent Cloud của Microsoft Q2 FY2025 là bao nhiêu?",
        knowledge_as_of="2025-06-01",
    )
    assert res_off["status"] != "VERIFIED"

    # 2. With LLM NLU Compiler: compiles dynamic segment -> resolves msft:IntelligentCloudMember -> VERIFIED
    def _llm(_sys: str, _usr: str) -> str:
        return json.dumps({
            "intent_type": "lookup",
            "issuers": ["MSFT"],
            "metrics": ["revenue"],
            "dimensions": [{"scope": "segment", "label": "Intelligent Cloud"}],
            "periods": [{"mode": "explicit", "quarter": "Q2", "year": 2025}],
        })

    svc_llm = LiveSecService(root=tmp_path / "llm", client=FakeSecClient(corpus), intent_fallback_llm=_llm)
    res_llm = svc_llm.answer_live_question(
        "Doanh thu mảng Intelligent Cloud của Microsoft Q2 FY2025 là bao nhiêu?",
        knowledge_as_of="2025-06-01",
    )
    assert res_llm["status"] == "VERIFIED"
    assert res_llm["nlu_compiler"]["used_llm"] is True
    assert res_llm["cells"][0]["value"] == "26751000000"


def test_unmapped_vietnamese_gaap_concept_compiled_to_dynamic_xbrl_discovery(tmp_path: Path) -> None:
    corpus = _build_extended_corpus()

    # Stemming & trigram similarity match pluralized query against singular XBRL concept
    aapl_facts = json.loads(
        corpus["https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"].decode("utf-8")
    )
    disc = discover_issuer_concepts(aapl_facts, "share based compensations")
    assert disc["recommended_concept"] == "us-gaap:ShareBasedCompensation"

    def _llm(_sys: str, _usr: str) -> str:
        return json.dumps({
            "intent_type": "lookup",
            "issuers": ["AAPL"],
            "metrics": [],
            "concept_query": "share based compensation",
            "periods": [{"mode": "explicit", "quarter": "Q2", "year": 2025}],
        })

    svc = LiveSecService(root=tmp_path, client=FakeSecClient(corpus), intent_fallback_llm=_llm)
    res = svc.answer_live_question(
        "Chi phí thưởng bằng cổ phiếu của nhà Táo quý 2 năm 2025 là bao nhiêu?",
        knowledge_as_of="2025-06-01",
    )
    assert res["status"] == "VERIFIED"
    assert res["nlu_compiler"]["used_llm"] is True
    assert res["cells"][0]["value"] == "3226000000"


def test_open_topic_vietnamese_narrative_qa_and_missing_topic_abstention(tmp_path: Path) -> None:
    corpus = _build_extended_corpus()

    def _llm_buyback(_sys: str, _usr: str) -> str:
        return json.dumps({
            "intent_type": "narrative_qa",
            "issuers": ["AAPL"],
            "periods": [{"mode": "explicit", "quarter": "Q2", "year": 2025}],
            "narrative_topic": "open_topic",
            "narrative_query_en": "share repurchase buyback common stock program",
        })

    svc = LiveSecService(root=tmp_path / "bb", client=FakeSecClient(corpus), intent_fallback_llm=_llm_buyback)
    res = svc.answer_live_question(
        "Apple nói gì về chương trình mua lại cổ phiếu trong Q2 FY2025?",
        knowledge_as_of="2025-06-01",
    )
    assert res["status"] == "VERIFIED"
    assert res["nlu_compiler"]["used_llm"] is True
    assert "repurchased 108 million shares" in res["answer"]

    # Negative control: topic NOT present in filing -> MUST ABSTAIN (zero false VERIFIED)
    def _llm_mars(_sys: str, _usr: str) -> str:
        return json.dumps({
            "intent_type": "narrative_qa",
            "issuers": ["AAPL"],
            "periods": [{"mode": "explicit", "quarter": "Q2", "year": 2025}],
            "narrative_topic": "open_topic",
            "narrative_query_en": "martian asteroid mining operations",
        })

    svc2 = LiveSecService(root=tmp_path / "mars", client=FakeSecClient(corpus), intent_fallback_llm=_llm_mars)
    res_mars = svc2.answer_live_question(
        "Apple nói gì về khai thác tiểu hành tinh trên sao Hỏa trong Q2 FY2025?",
        knowledge_as_of="2025-06-01",
    )
    assert res_mars["status"] == "ABSTAIN"


def test_llm_safety_guards_pfgc_unsupported_wrong_scope_and_llm_failure(tmp_path: Path) -> None:
    corpus = _build_extended_corpus()

    # 1. Reserved PFGC proposed by LLM -> strictly blocked
    def _llm_pfgc(_sys: str, _usr: str) -> str:
        return json.dumps({
            "intent_type": "lookup",
            "issuers": ["PFGC"],
            "metrics": ["revenue"],
            "periods": ["FY2025"],
        })

    svc_pfgc = LiveSecService(root=tmp_path / "pfgc", client=FakeSecClient(corpus), intent_fallback_llm=_llm_pfgc)
    res_pfgc = svc_pfgc.answer_live_question("Doanh số công ty phân phối thực phẩm năm ngoái?", knowledge_as_of="2025-06-01")
    assert res_pfgc["status"] == "UNSUPPORTED"
    assert "pfgc_reserved_for_independent_acceptance" in (res_pfgc.get("verification") or {}).get("reason_codes", [])

    # 2. Investment advice classified unsupported -> clean UNSUPPORTED
    def _llm_adv(_sys: str, _usr: str) -> str:
        return json.dumps({"intent_type": "unsupported"})

    svc_adv = LiveSecService(root=tmp_path / "adv", client=FakeSecClient(corpus), intent_fallback_llm=_llm_adv)
    res_adv = svc_adv.answer_live_question("Có nên mua cổ phiếu Táo tuần này không?", knowledge_as_of="2025-06-01")
    assert res_adv["status"] == "UNSUPPORTED"
    assert res_adv["nlu_compiler"]["status"] == "unsupported"

    # 3. LLM proposes non-existent segment + EUR currency -> Verifier MUST still abstain (0 false VERIFIED)
    def _llm_missing_dim(_sys: str, _usr: str) -> str:
        return json.dumps({
            "intent_type": "lookup",
            "issuers": ["AAPL"],
            "metrics": ["revenue"],
            "dimensions": [{"scope": "segment", "label": "Quantum Division"}],
            "periods": [{"mode": "explicit", "quarter": "Q2", "year": 2025}],
            "currency": "EUR",
        })

    svc_dim = LiveSecService(root=tmp_path / "dim", client=FakeSecClient(corpus), intent_fallback_llm=_llm_missing_dim)
    res_dim = svc_dim.answer_live_question("Mảng lượng tử của Táo bằng EUR quý 2 2025?", knowledge_as_of="2025-06-01")
    assert res_dim["status"] == "ABSTAIN"

    # 4. Transient LLM failure -> graceful fail-closed without uncaught exception
    def _llm_crash(_sys: str, _usr: str) -> str:
        raise TimeoutError("groq timeout")

    svc_err = LiveSecService(root=tmp_path / "err", client=FakeSecClient(corpus), intent_fallback_llm=_llm_crash)
    res_err = svc_err.answer_live_question("Táo kiếm được bao nhiêu tiền quý 2?", knowledge_as_of="2025-06-01")
    assert res_err["status"] == "UNSUPPORTED"
    assert res_err["nlu_compiler"]["status"] == "llm_error"


def test_groq_adapter_and_env_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    # Offline mode always returns None even when GROQ_API_KEY is present
    monkeypatch.setenv("GROQ_API_KEY", "gsk_dummy_test_only")
    assert build_env_intent_llm(offline=True) is None

    monkeypatch.setenv("FISCO_DISABLE_LLM_NLU", "1")
    assert build_env_intent_llm(offline=False) is None
    monkeypatch.delenv("FISCO_DISABLE_LLM_NLU", raising=False)

    # Injected mock client verifies temperature=0, json_object, and graceful retry without response_format
    seen_kwargs: list[dict[str, Any]] = []

    class _FakeCompletions:
        def create(self, **kwargs: Any) -> Any:
            seen_kwargs.append(kwargs)
            if "response_format" in kwargs:
                raise ValueError("response_format unsupported")
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"intent_type":"unsupported"}'))]
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))
    llm_fn = build_groq_intent_llm(client=fake_client, model_id="test-groq-model")
    compiled = compile_structured_live_intent(
        "Should I buy AAPL tomorrow?",
        llm_fn=llm_fn,
        knowledge_as_of="2025-06-01",
    )
    assert compiled.status == "unsupported"
    assert compiled.model_id == "test-groq-model"
    assert len(seen_kwargs) == 2
    assert seen_kwargs[0]["temperature"] == 0
    assert seen_kwargs[0]["response_format"] == {"type": "json_object"}
    assert "response_format" not in seen_kwargs[1]


def test_comparison_with_unrecognized_peer_refuses_single_company_verified_and_triggers_compiler(
    tmp_path: Path,
) -> None:
    corpus = _build_extended_corpus()
    q = "So sánh biên lợi nhuận hoạt động giữa nhà Táo và Microsoft trong Q2 FY2025"

    # Offline (no LLM): MUST NOT release only MSFT stamped VERIFIED for a comparison question
    svc_off = LiveSecService(root=tmp_path / "off", client=FakeSecClient(corpus))
    res_off = svc_off.answer_live_question(q, knowledge_as_of="2025-06-01")
    assert res_off["status"] != "VERIFIED"
    assert "comparison_missing_peer" in (res_off.get("verification") or {}).get("reason_codes", [])

    # With LLM Compiler: compiles BOTH AAPL and MSFT -> VERIFIED with 2/2 cells
    def _llm(_sys: str, _usr: str) -> str:
        return json.dumps({
            "intent_type": "compare",
            "issuers": ["AAPL", "MSFT"],
            "metrics": ["operating_margin"],
            "periods": [{"mode": "explicit", "quarter": "Q2", "year": 2025}],
        })

    svc_llm = LiveSecService(root=tmp_path / "llm", client=FakeSecClient(corpus), intent_fallback_llm=_llm)
    res_llm = svc_llm.answer_live_question(q, knowledge_as_of="2025-06-01")
    assert res_llm["status"] == "VERIFIED"
    assert res_llm["nlu_compiler"]["used_llm"] is True
    tickers = {c["ticker"] for c in res_llm["cells"]}
    assert tickers == {"AAPL", "MSFT"}


def test_advisory_question_returns_unsupported_with_verified_decision_support_table_and_chart(
    tmp_path: Path,
) -> None:
    corpus = _build_extended_corpus()

    # 1. Offline Vietnamese advisory question naming Apple -> UNSUPPORTED + multi-year table + chart + sources
    svc_off = LiveSecService(root=tmp_path / "off", client=FakeSecClient(corpus))
    res_off = svc_off.answer_live_question(
        "Tôi có nên mua cổ phiếu Apple ngay hôm nay không?",
        knowledge_as_of="2025-11-15",
    )
    assert res_off["status"] == "UNSUPPORTED"
    assert res_off["verification"]["disposition"] == "UNSUPPORTED"
    ds = res_off.get("decision_support")
    assert ds is not None
    assert ds["schema"] == "filingscope-decision-support-v1"
    assert ds["is_advisory_boundary"] is True
    assert len(ds["historical_table"]["rows"]) >= 2
    assert all(r["ticker"] == "AAPL" for r in ds["historical_table"]["rows"])
    assert len(ds["suggested_questions"]) >= 3
    assert len(res_off["sources"]) >= 2
    assert res_off.get("chart_spec") is not None
    assert "| Mã | Kỳ | Doanh thu |" in res_off["answer"]

    # 2. Colloquial Vietnamese advisory question ("nhà Táo") via LLM Compiler -> preserves issuers -> enriched UNSUPPORTED
    def _llm_adv_with_issuer(_sys: str, _usr: str) -> str:
        return json.dumps({"intent_type": "unsupported", "issuers": ["AAPL"]})

    svc_llm = LiveSecService(root=tmp_path / "llm", client=FakeSecClient(corpus), intent_fallback_llm=_llm_adv_with_issuer)
    res_llm = svc_llm.answer_live_question(
        "Tôi có nên mua cổ phiếu nhà Táo hôm nay không?",
        knowledge_as_of="2025-11-15",
    )
    assert res_llm["status"] == "UNSUPPORTED"
    assert res_llm["nlu_compiler"]["status"] == "unsupported"
    assert res_llm.get("decision_support") is not None
    assert len(res_llm["decision_support"]["historical_table"]["rows"]) >= 2
    assert res_llm.get("chart_spec") is not None

    # 3. Reserved issuer PFGC advisory question -> STRICTLY BLOCKED with ZERO decision_support leakage
    res_pfgc = svc_off.answer_live_question(
        "Should I buy PFGC stock today?",
        knowledge_as_of="2025-11-15",
    )
    assert res_pfgc["status"] == "UNSUPPORTED"
    assert "decision_support" not in res_pfgc


def test_financebench_dev_sweep_regressions_ebitda_fyq_heres_amex_and_open_topic_anchors(
    tmp_path: Path,
) -> None:
    """Regressions discovered from the unsealed FinanceBench development 60-question audit."""
    from src.runtime.live_sec_planner import extract_entity_candidates, extract_periods_from_question

    corpus = _build_extended_corpus()
    svc = LiveSecService(root=tmp_path, client=FakeSecClient(corpus))

    # 1. "Here's the question: ... Netflix" MUST NOT extract 'Here' as a ticker
    ents = extract_entity_candidates(
        "Here's the question: what is the FY2015 unadjusted EBITDA % margin for Netflix?"
    )
    assert "Here" not in ents and "HERE" not in ents

    # 2. "FY2023Q1" MUST parse as Q1 FY2023 AND MUST NOT be extracted as a company ticker
    periods = extract_periods_from_question("As of FY2023Q1, what did Apple disclose about guidance?")
    assert any(p.fiscal_period == "Q1 FY2023" for p in periods)
    ents_q1 = extract_entity_candidates("As of FY2023Q1, what did Apple disclose about guidance?")
    assert "FY2023Q1" not in ents_q1

    # 3. Unhandled composite formulas (EBITDA % margin, EBITDA less capex, Inventory turnover) MUST NOT
    #    return bare operating_income or COGS stamped VERIFIED!
    for q in [
        "What is the FY2025 unadjusted EBITDA % margin for Apple? Calculate unadjusted EBITDA using unadjusted operating income and D&A.",
        "What is the FY2025 unadjusted EBITDA less capex for Apple?",
        "What is the FY2025 inventory turnover ratio for Apple? Defined as COGS / average inventory.",
        "Does Apple have an improving gross margin profile as of FY2025?",
        "What drove gross margin change as of FY2025 for Apple?",
    ]:
        res = svc.answer_live_question(q, knowledge_as_of="2025-11-15")
        assert res["status"] != "VERIFIED", f"Unexpected VERIFIED for composite/trend question: {q}"

    # 4. Multi-anchor open_topic guard: 1 stray word ("repurchased") in an unrelated query MUST NOT verify
    def _llm_stray(_sys: str, _usr: str) -> str:
        return json.dumps({
            "intent_type": "narrative_qa",
            "issuers": ["AAPL"],
            "periods": [{"mode": "explicit", "quarter": "Q2", "year": 2025}],
            "narrative_topic": "open_topic",
            "narrative_query_en": "shareholder vote net-zero emissions congruency",
        })

    svc_llm = LiveSecService(root=tmp_path / "llm", client=FakeSecClient(corpus), intent_fallback_llm=_llm_stray)
    res_stray = svc_llm.answer_live_question(
        "At Apple's AGM, what was the shareholder vote on the net-zero emissions congruency report?",
        knowledge_as_of="2025-06-01",
    )
    assert res_stray["status"] == "ABSTAIN"

    # 5. Debt != Total Liabilities guard: even if LLM maps "debt" to "total_liabilities", deterministic guard rejects it!
    def _llm_debt_as_liab(_sys: str, _usr: str) -> str:
        return json.dumps({
            "intent_type": "lookup",
            "issuers": ["MSFT"],
            "metrics": ["total_liabilities"],
            "periods": [{"mode": "explicit", "year": 2024}],
        })

    svc_debt = LiveSecService(root=tmp_path / "debt", client=FakeSecClient(corpus), intent_fallback_llm=_llm_debt_as_liab)
    res_debt = svc_debt.answer_live_question(
        "Has Microsoft increased its debt on balance sheet in FY2024?",
        knowledge_as_of="2025-11-15",
    )
    assert res_debt["status"] != "VERIFIED" or all(
        c.get("metric_id") != "total_liabilities" for c in (res_debt.get("cells") or [])
    )


def test_bilingual_annualization_and_period_boundaries() -> None:
    from src.runtime.live_sec_planner import (
        extract_entity_candidates, extract_metrics_from_question, extract_periods_from_question,
        requested_aggregation,
    )

    for question in (
        "What was the compound annual growth rate of capital expenditures for Microsoft from 2018 to 2021?",
        "Tăng trưởng kép (CAGR) của chi phí vốn của Microsoft từ năm 2018 đến năm 2021?",
    ):
        assert extract_entity_candidates(question) == ("MSFT",)
        metrics = extract_metrics_from_question(question)
        assert metrics == ("capital_expenditures",)
        assert requested_aggregation(question, metrics) == "cagr"
        assert [p.fiscal_period for p in extract_periods_from_question(question)] == ["FY2018", "FY2021"]
    for phrase in ("quý hai năm 2023", "second quarter of 2023", "Q2 FY2023"):
        assert [p.fiscal_period for p in extract_periods_from_question(phrase)] == ["Q2 FY2023"]


def test_growth_tree_roundtrip_and_excel() -> None:
    from dataclasses import replace
    from decimal import Decimal

    from src.runtime.calc_tree import (
        GrowthNode, LeafNode, calc_tree_from_dict, compile_calc_tree_to_excel, evaluate_calc_tree,
    )

    start = LeafNode("before", "revenue", "FY2018", None, "2018-12-31", "as_reported", "USD", Decimal(100))
    end = replace(start, operand_key="after", fiscal_period="FY2021", period_end="2021-12-31", value=Decimal(800))
    growth = GrowthNode(end, start, annualization_years=3)
    assert evaluate_calc_tree(calc_tree_from_dict(growth.to_dict())) == Decimal(1)
    assert "^(1/3)" in compile_calc_tree_to_excel(growth, {"before": 1, "after": 2})
    assert evaluate_calc_tree(GrowthNode(end, start)) == Decimal(7)
    assert "annualization_years" not in GrowthNode(end, start).to_dict()
    with pytest.raises(ValueError):
        evaluate_calc_tree(replace(growth, current=replace(end, value=Decimal(-1))))


def test_semantic_plan_cannot_change_explicit_financial_constraints() -> None:
    from dataclasses import replace
    from datetime import date

    from src.runtime.live_sec_planner import LiveSecPlan, extract_periods_from_question, intent_conflicts

    original = LiveSecPlan(
        "compare", ("X", "Y"), ("revenue",), extract_periods_from_question("Q3 FY2019"),
        "EUR", "as_originally_reported", "2024-01-01", (), dimensions=(("segment", "Retail"),),
    )
    assert original.submission_start == date(2018, 1, 1)
    assert not intent_conflicts(original, original)
    proposed = replace(original, entities=("X",), periods=extract_periods_from_question("FY2019"),
                       metrics=("net_income",), requested_currency=None, dimensions=(),
                       reporting_basis="latest_known_by_cutoff")
    assert set(intent_conflicts(original, proposed)) == {"issuer", "peer", "period", "metric", "currency", "scope", "revision"}


def test_compiler_rejects_incomplete_instead_of_silently_dropping_a_period() -> None:
    result = compile_structured_live_intent(
        "Compare quarterly revenue", knowledge_as_of="2025-03-01",
        llm_fn=lambda *_: json.dumps({
            "issuers": ["MSFT"], "metrics": ["revenue"],
            "periods": [{"year": 2024, "quarter": "Q1"}, {"year": 2024, "quarter": "Q9"}],
        }),
    )
    assert result.status == "incomplete"


def test_intent_budget_includes_compatibility_retry() -> None:
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        raise ValueError("no JSON mode")

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    llm = build_groq_intent_llm(client=client, max_calls=1)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="intent_call_limit_reached"):
            llm("", "")
    assert len(calls) == 1
