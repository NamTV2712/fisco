"""Tests for M13 execution route trace, exact 8-K span binding, and market-qualified eval schema."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.agent.stage_trace import ExecutionRouteTrace
from src.decision.credit_facilities import evaluate_credit_facility_question
from src.decision.shareholder_votes import match_shareholder_proposal
from src.evaluation.independent_final import (
    CATEGORIES,
    Freeze,
    Membership,
    Question,
    check_membership,
    sec_issuer_id,
)
from src.local_research import public_result
from src.runtime.filing_models import Corpus, Filing


def test_execution_route_trace_is_text_free_and_strict() -> None:
    trace = ExecutionRouteTrace(
        initial_route="UNSUPPORTED",
        initial_source_capability="UNSUPPORTED",
        capability_supported=True,
        capability_operation_id="segment_sales_comparison",
        capability_family="ranking",
        executed_reader="sec_capability_ops",
        fallback_reason="initial_route_unsupported_dispatched_to_capability",
        resolved_requirements=("segment_sales_comparison",),
        first_unmet_requirement=None,
        final_disposition="VERIFIED",
        reconciled_transition=True,
    )
    assert trace.reconciled_transition is True
    with pytest.raises(Exception):
        ExecutionRouteTrace(
            initial_route="UNSUPPORTED",
            initial_source_capability="UNSUPPORTED",
            capability_supported=False,
            executed_reader="raw user prose with spaces is forbidden",
            final_disposition="UNSUPPORTED",
        )


def test_credit_facility_and_shareholder_vote_capture_exact_verbatim_spans() -> None:
    cf_text = (
        "Effective May 26, 2023, PepsiCo, Inc. terminated the $3,800,000,000 five year unsecured revolving "
        "credit agreement, dated as of May 27, 2022. There were no outstanding borrowings under the agreement. "
        "On May 26, 2023, PepsiCo entered into a new $4,200,000,000 five year unsecured revolving credit "
        "agreement among PepsiCo, as borrower, and Citibank, N.A."
    )
    cf = evaluate_credit_facility_question(
        question="By how much did PepsiCo increase its five-year unsecured revolving credit agreement on May 26, 2023?",
        company="PepsiCo",
        text=cf_text,
    )
    assert cf is not None
    norm_cf = " ".join(cf_text.split())
    assert cf.verbatim_span
    assert cf.verbatim_span in norm_cf
    assert "$3,800,000,000" in cf.verbatim_span and "$4,200,000,000" in cf.verbatim_span

    vote_text = (
        "(7) The shareholder proposal regarding a report on impacts of reproductive healthcare legislation "
        "was defeated: For 158,917,578 Against 830,627,354 Abstain 30,602,957"
    )
    prop = match_shareholder_proposal(
        question="What was the outcome of the shareholder vote on reproductive healthcare legislation at PepsiCo's AGM?",
        company="PepsiCo",
        text=vote_text,
    )
    assert prop is not None
    assert prop.verbatim_span in " ".join(vote_text.split())
    assert "158,917,578" in prop.verbatim_span and "830,627,354" in prop.verbatim_span


def test_unsupported_graph_run_emits_execution_trace_in_public_result() -> None:
    graph = SpecialistResearchGraph(router=ComplexityRouter(), retriever=None, generator=None)
    result = graph.run("Forecast Acme Corp FY2030 revenue growth.")
    assert result.execution_trace is not None
    assert result.execution_trace.executed_reader == "unsupported_route"
    assert result.execution_trace.reconciled_transition is False
    assert result.execution_trace.first_unmet_requirement is not None
    pub = public_result(result)
    assert pub["execution_trace"]["executed_reader"] == "unsupported_route"


def test_independent_final_accepts_market_qualified_issuer_ids_and_runs_without_labels() -> None:
    h = "sha256:" + "a" * 64
    freeze = Freeze(
        reviewer="independent-reviewer",
        git_sha="b" * 40,
        selection_seed=1,
        bootstrap_seed=2,
        filing_from=date(2026, 1, 1),
        filing_through=date(2026, 6, 30),
        forms=("10-K",),
        category_minimums={cat: 1 for cat in CATEGORIES},
        dataset_license="public",
        adjudication="dual-reviewer",
        success_criteria=">=80% grounded",
        exposed_membership_sha256=h,
        corpus_sha256=h,
        questions_sha256=h,
        labels_sha256=h,
        python_version="3.12",
        dependencies={"pydantic": "2"},
    )
    exposed = [
        Membership(
            cohort="vn_exposed",
            issuer_ids=("VN_HOSE:MSN", "VN_HOSE:FPT"),
            document_ids=("VN_MSN_FY2024",),
            through=date(2025, 12, 31),
        ),
        Membership(
            cohort="sec_exposed",
            issuer_ciks=(77476,),
            document_ids=("PEPSICO_2022_10K",),
            through=date(2025, 12, 31),
        ),
    ]
    assert sec_issuer_id(77476) in exposed[1].all_issuer_ids
    corpus = Corpus(
        index_id="idx-fresh",
        fingerprint=h,
        pages_sha256=h,
        embedding_manifest_sha256=h,
        chunks_sha256=h,
        index_manifest_sha256=h,
        sec_manifest_sha256=h,
        filings=(
            Filing(
                document_id="FRESH_A_2026_10K",
                cik=9000001,
                form="10-K",
                filed=date(2026, 2, 15),
                accession="0009000001-26-000001",
                source_url="https://www.sec.gov/Archives/edgar/data/9000001/000900000126000001/fresh-a.htm",
                document_sha256=h,
            ),
            Filing(
                document_id="FRESH_B_2026_10K",
                cik=9000002,
                form="10-K",
                filed=date(2026, 2, 20),
                accession="0009000002-26-000001",
                source_url="https://www.sec.gov/Archives/edgar/data/9000002/000900000226000001/fresh-b.htm",
                document_sha256=h,
            ),
        ),
    )
    questions = [
        Question(
            case_id=f"q_{cat}",
            category=cat,
            question=f"Sample blind question for {cat}?",
            issuer_ids=("US_SEC:0009000001", "US_SEC:0009000002") if cat == "multi_company" else ("US_SEC:0009000001",),
            market="US_SEC",
        )
        for cat in sorted(CATEGORIES)
    ]
    # Verify membership check succeeds with zero blind labels loaded
    check_membership(freeze, exposed, corpus, questions)

    # Overlap with exposed market-qualified VN issuer must fail closed
    overlapping = [
        *questions[:-1],
        Question(
            case_id="q_overlap",
            category="unanswerable",
            question="Overlapping exposed VN issuer?",
            issuer_ids=("VN_HOSE:MSN",),
            market="VN_HOSE",
        ),
    ]
    with pytest.raises(ValueError, match="overlaps an exposed issuer"):
        check_membership(freeze, exposed, corpus, overlapping)


def test_m13_artifacts_keep_all_sealed_issuers_disjoint() -> None:
    manifest_path = Path("docs/scorecards/m13_exposure_manifest.json")
    dev24_vn_path = Path("docs/scorecards/m13_dev24_vn.json")
    handoff_path = Path("docs/scorecards/m13_reviewer_handoff.json")
    if not manifest_path.is_file():
        pytest.skip("M13 artifacts not generated yet")
    manifest = json.loads(manifest_path.read_bytes())
    sealed_vn = set(manifest["sealed_unopened_sets"]["vn_sealed_test_reserved"]["tickers"])
    assert sealed_vn == {"SAB", "REE", "FRT", "CTG", "VPB", "VND"}
    dev24_vn = json.loads(dev24_vn_path.read_bytes())
    assert not ({c["issuer"] for c in dev24_vn["cases"]} & sealed_vn)
    handoff = json.loads(handoff_path.read_bytes())
    assert handoff["labels_physically_present"] is False
    assert handoff["dev_runner_verified_without_labels"] is True
