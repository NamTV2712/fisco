"""WP10 tests: provider reliability, categorized failures, shared cumulative budget, and resume integrity."""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.evaluation.qualification_budget import (
    AuthFailure,
    Completion,
    CompletionRequest,
    InferenceUnavailable,
    InvalidProviderRequest,
    ModelBudget,
    PreSubmitConnectionError,
    RateLimited,
    SharedProviderBudget,
)


def _profiles() -> dict[str, ModelBudget]:
    gen = ModelBudget("openai/gpt-oss-120b", Decimal("0.33"), Decimal("0.71"), max_output_tokens=3072, max_input_tokens=32768)
    return {"generator": gen}


def test_completed_request_resumes_from_cache_without_duplicate_billing(tmp_path):
    calls = 0

    def transport(req: CompletionRequest) -> Completion:
        nonlocal calls
        calls += 1
        return Completion('{"answerable":true}', 400, 120, provider_request_id="req-123", finish_reason="stop")

    db = tmp_path / "shared-provider.sqlite"
    b1 = SharedProviderBudget(db, mode="hosted", cap_usd=Decimal("2.00"), profiles=_profiles(), transport=transport)
    c1, hit1 = b1.complete("generator", "q1", "sys", "usr")
    assert not hit1 and calls == 1 and c1.provider_request_id == "req-123"

    # Restart with new budget instance sharing the exact same ledger -> cache hit, 0 extra calls!
    b2 = SharedProviderBudget(db, mode="hosted", cap_usd=Decimal("2.00"), profiles=_profiles(), transport=transport)
    c2, hit2 = b2.complete("generator", "q1", "sys", "usr")
    assert hit2 and calls == 1 and c2.content == c1.content

    # Changing reasoning_effort or prompt_revision changes fingerprint -> fresh request!
    c3, hit3 = b2.complete("generator", "q1", "sys", "usr", reasoning_effort="medium")
    assert not hit3 and calls == 2


def test_rate_limit_retries_and_categorized_non_retryable_failures(tmp_path):
    attempts = 0

    def flaky_rl(req: CompletionRequest) -> Completion:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RateLimited("429")
        return Completion('{"ok":true}', 100, 50, finish_reason="length")

    db = tmp_path / "rl.sqlite"
    budget = SharedProviderBudget(
        db, mode="hosted", cap_usd=Decimal("2.00"), profiles=_profiles(),
        transport=flaky_rl, max_rate_limit_attempts=3,
    )
    comp, hit = budget.complete("generator", "q_rl", "sys", "usr")
    assert not hit and attempts == 3 and comp.finish_reason == "length"
    rep = budget.report()
    assert rep["known_rate_limits"] == 2
    assert rep["truncated_responses"] == 1

    # Only proven pre-send failures are eligible for one retry.
    for exc_cls, expected_msg in (
        (AuthFailure, "provider_auth_failure"),
        (InvalidProviderRequest, "provider_invalid_request"),
        (PreSubmitConnectionError, "provider_pre_submit_connection_error"),
    ):
        err_calls = 0

        def fail_t(req: CompletionRequest, _exc=exc_cls) -> Completion:
            nonlocal err_calls
            err_calls += 1
            raise _exc("boom")

        b_err = SharedProviderBudget(
            tmp_path / f"{expected_msg}.sqlite", mode="hosted", cap_usd=Decimal("2.00"),
            profiles=_profiles(), transport=fail_t,
        )
        with pytest.raises(InferenceUnavailable, match=expected_msg):
            b_err.complete("generator", "q_err", "sys", "usr")
        assert err_calls == (2 if exc_cls is PreSubmitConnectionError else 1)
        # Reservation released (state is not 'reserved' or 'unknown')
        assert b_err.report()["pending_micros"] == 0


def test_indeterminate_timeout_retains_reservation_and_shared_budget_cap_enforced(tmp_path):
    def timeout_t(req: CompletionRequest) -> Completion:
        raise RuntimeError("read timeout")

    db = tmp_path / "shared.sqlite"
    b1 = SharedProviderBudget(db, mode="hosted", cap_usd=Decimal("0.01"), profiles=_profiles(), transport=timeout_t)
    with pytest.raises(InferenceUnavailable, match="provider_attempt_outcome_unknown"):
        b1.complete("generator", "q_timeout", "sys", "usr")

    rep = b1.report()
    assert rep["pending_micros"] > 0

    # A second client sharing the same cumulative budget DB sees the preserved reservation & enforces the cap!
    def ok_t(req: CompletionRequest) -> Completion:
        return Completion("{}", 10, 10)

    b2 = SharedProviderBudget(db, mode="hosted", cap_usd=Decimal("0.01"), profiles=_profiles(), transport=ok_t)
    with pytest.raises(InferenceUnavailable, match="previous_provider_attempt_unresolved"):
        b2.complete("generator", "q_timeout", "sys", "usr")

    # Independent question with tiny remaining cap hits shared_budget_exhausted if cost exceeds remaining cap
    with pytest.raises(InferenceUnavailable, match="shared_budget_exhausted"):
        b2.complete("generator", "q_other", "s" * 20000, "u" * 10000)
