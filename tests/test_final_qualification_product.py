from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Event

import pytest

from configs.offline_guard import offline_socket_guard
from scripts.qualification_ragas import COMPANY, FIXTURES, _snapshot, fixture_graph, prepare_fixture_questions
from src.evaluation.qualification_budget import (
    Completion,
    InferenceUnavailable,
    ModelBudget,
    RateLimited,
    SharedProviderBudget,
)
from src.evaluation.qualification_receipts import QualificationQuestion, question_inputs
from src.local_research import public_result
from src.runtime.application import answer_question


def _budget(path, transport, *, cap="0.000850"):
    profile = ModelBudget("fixture-model", Decimal(1), Decimal(1), max_output_tokens=64)
    return SharedProviderBudget(path, mode="fake", cap_usd=Decimal(cap),
                                transport=transport, profiles=dict.fromkeys(
                                    ("generator", "shadow_judge", "ragas_official", "ragas_financial"), profile,
                                ))


def test_shared_provider_reserves_atomically_across_independent_clients(tmp_path):
    entered = Event()
    release = Event()
    roles = []

    def transport(request):
        roles.append(request.role)
        entered.set()
        assert release.wait(5)
        return Completion("{}", 12, 2)

    path = tmp_path / "shared.sqlite"
    generator = _budget(path, transport)
    official = _budget(path, transport)
    with ThreadPoolExecutor(max_workers=2) as threads:
        first = threads.submit(generator.complete, "generator", "one", "system", "question")
        try:
            assert entered.wait(5)
            with pytest.raises(InferenceUnavailable, match="shared_budget_exhausted"):
                official.complete("ragas_official", "two", "system", "question")
        finally:
            release.set()
        assert first.result()[0].prompt_tokens == 12
    assert roles == ["generator"]
    assert generator.report()["rejected_before_transport"] == 1
    assert generator.report()["hosted_calls"] == 0


def test_retry_and_completed_request_are_accounted_on_restart(tmp_path):
    calls = []

    def transport(request):
        calls.append(request.role)
        if len(calls) == 1:
            raise RateLimited("explicit rejection")
        return Completion('{"equivalent":true}', 120, 5)

    path = tmp_path / "resume.sqlite"
    request = ("shadow_judge", "one", "evaluate", "locked result")
    first, cached = _budget(path, transport).complete(*request)
    assert first.completion_tokens == 5 and not cached
    resumed = _budget(path, transport)
    same, cached = resumed.complete(*request)
    assert same == first and cached and calls == ["shadow_judge", "shadow_judge"]
    report = resumed.report()
    assert report["charged_micros"] == 125 and report["pending_micros"] == 0
    assert report["known_rate_limits"] == 1 and report["cache_hits"] == 1
    with pytest.raises(ValueError, match="resume configuration differs"):
        _budget(path, transport, cap="0.005")


def test_ambiguous_timeout_retains_reservation_after_restart(tmp_path):
    calls = []

    def transport(request):
        calls.append(request.role)
        raise TimeoutError("connection interrupted after dispatch")

    path = tmp_path / "unknown.sqlite"
    request = ("ragas_financial", "one", "evaluate", "locked result")
    with pytest.raises(InferenceUnavailable, match="outcome_unknown"):
        _budget(path, transport).complete(*request)
    resumed = _budget(path, transport)
    with pytest.raises(InferenceUnavailable, match="previous_provider_attempt_unresolved"):
        resumed.complete(*request)
    with pytest.raises(InferenceUnavailable, match="shared_budget_exhausted"):
        resumed.complete("generator", "another", "system", "question")
    assert calls == ["ragas_financial"]
    assert resumed.report()["pending_micros"] > 0
    assert resumed.report()["hosted_spend_usd"] == "0"


def test_paired_evaluators_share_ordered_generation_context_on_all_60_ids(tmp_path):
    inputs = tmp_path / "questions.jsonl"
    prepare_fixture_questions(inputs)
    roster = tuple(q for q in question_inputs(inputs) if q.suite == "financebench_dev60")
    reference = {(q.suite, q.id): {"answer": "reference"} for q in roster}
    rows = [dict(q.model_dump(), answer="prediction", status="VERIFIED", measurement="EXECUTED",
                 generation_context=[{"filing_excerpts": [{"text": "first"}, {"text": "second"}]},
                                     {"filing_excerpts": [{"text": "third"}]}]) for q in roster]
    snapshot = _snapshot(rows, reference, "frozen-preview")
    assert len(snapshot) == 60 and snapshot[0]["retrieved_contexts"] == ["first", "second", "third"]
    assert snapshot[0]["prediction_sha256"] == "frozen-preview"
    assert all(len(row["context_sha256"]) == 64 for row in snapshot)
    with pytest.raises(ValueError, match="complete Dev60 snapshot"):
        _snapshot(rows[:59], reference, "frozen-preview")


@pytest.mark.parametrize("case", tuple(FIXTURES))
def test_actual_product_fixtures_resolve_to_ledger(case):
    question, expected = FIXTURES[case]
    graph, pages = fixture_graph(QualificationQuestion(
        id=case, suite="dry_run", question=question, issuer=COMPANY,
    ))
    graph.enable_offline_recovery = True
    with offline_socket_guard():
        execution = answer_question(graph, question, pinned_document="outside-allowlist" if case == "denied" else None)
    data = public_result(execution)
    assert data["status"] == expected
    if case in {"denied", "deterministic"}:
        assert execution.recovery_passes == 0
    if case in {"numeric", "causal", "causal-missing", "numeric-missing"}:
        assert execution.recovery_passes == 1
        cited = {s["id"]: s for s in data["sources"] if s["citation"] is not None}
        ledger = execution.ledger_snapshot
        assert set(cited) <= {e.evidence_id for e in ledger.evidence_records}
        for claim in data["verification"]["claims"]:
            assert set(claim["source_ids"]) <= cited.keys()
            assert claim["id"] in {c.claim_id for c in ledger.claims}
        for source in cited.values():
            start, end = source["page_text_span"]
            assert pages.get(source["document"], source["page"] - 1)[start:end] == source["value"]
    if case == "numeric":
        assert data["calculations"][0]["result"] == "19.30"
        assert len(data["calculations"][0]["inputs"]) == 2
    if case == "denied":
        assert not data["sources"]


def test_hold_missing_price_without_discarding_valid_earnings():
    graph, _ = fixture_graph(QualificationQuestion(
        id="deterministic", suite="dry_run", question=FIXTURES["deterministic"][0], issuer=COMPANY,
    ))
    graph.enable_offline_recovery = True
    with offline_socket_guard():
        result = graph.run(f"Does {COMPANY} have positive working capital based on FY2024 data and what was its realized price?")
    assert result.status == "PARTIAL"
    assert "-1,561,000,000" in result.answer
    assert "missing_multipart_requirements" in result.verification.reason_codes


def test_financial_claim_binding_is_source_local():
    from src.runtime.evidence_gated_llm_reader import (
        _infer_claim_fiscal_period, _infer_claim_scope, _locate_number_span_on_page,
    )

    for name in ("issuer_FY2023", "issuer_FY2026"):
        assert _infer_claim_fiscal_period("FY2024 revenue", "Revenue 100", name) == "UNSPECIFIED"
    assert _infer_claim_scope("Consolidated sales", "European segment revenue") == "segment"
    page = "Sales 100. Net income (100)"
    assert _locate_number_span_on_page(page, Decimal("-100"), (0, 9)) is None
    assert _locate_number_span_on_page(page, Decimal("100"), (11, len(page))) is None
    assert _locate_number_span_on_page(page, Decimal("-100"), (11, len(page))) == (22, 27)


def test_statement_instructions_are_not_extra_outputs():
    from src.agent.specialist_graph import _has_uncovered_multipart_clause

    question = "Use the statement of income and statement of cash flows. What is the EBITDA margin?"
    assert not _has_uncovered_multipart_clause(question, "EBITDA margin is 5%.")
    assert _has_uncovered_multipart_clause("What are revenue and dividend yield?", "Revenue was 100.")
