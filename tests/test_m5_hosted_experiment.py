"""M5 tests: bounded hosted challenger hard caps, privacy guard, and proposal-only verification."""

from __future__ import annotations

from decimal import Decimal
import json
from types import SimpleNamespace
from typing import Any

from src.runtime.hosted_challenger import (
    BoundedHostedChallenger,
    CandidatePassage,
    HostedBudgetGuard,
    M5_MAX_ATTEMPTED_CALLS,
    M5_MAX_INPUT_TOKENS,
    M5_MAX_OUTPUT_TOKENS,
    M5_MAX_TOTAL_USD,
    build_bounded_proposal_messages,
    verify_hosted_proposal,
)


class _StubGroqClient:
    def __init__(self, payloads: list[str] | None = None, raise_exc: Exception | None = None):
        self.payloads = list(payloads or [])
        self.raise_exc = raise_exc
        self.calls: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.raise_exc is not None:
            raise self.raise_exc
        content = self.payloads.pop(0) if self.payloads else '{"action":"missing_evidence","missing_item":"none"}'
        return SimpleNamespace(
            model="openai/gpt-oss-120b-rev-test",
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(prompt_tokens=420, completion_tokens=64, prompt_tokens_details=None),
        )


def _sample_candidates() -> list[CandidatePassage]:
    return [
        CandidatePassage(
            passage_id="P1",
            document_id="PFIZER_2021_10K",
            page=69,
            text="During 2021, Pfizer completed the acquisition of Trillium Therapeutics Inc. for approximately $2.2 billion.",
        ),
        CandidatePassage(
            passage_id="P2",
            document_id="PFIZER_2021_10K",
            page=70,
            text="In 2019, Pfizer completed acquisitions of Array BioPharma Inc. and Therachon Holding AG.",
        ),
    ]


def test_m5_private_upload_and_missing_credential_stay_offline() -> None:
    stub = _StubGroqClient()
    challenger = BoundedHostedChallenger(api_key="test-key", client=stub)
    out_priv = challenger.propose(
        question="What was revenue?",
        candidates=_sample_candidates(),
        is_private_upload=True,
    )
    assert out_priv.accepted is False
    assert out_priv.fallback_to_offline is True
    assert out_priv.reason == "blocked_private_upload"
    assert len(stub.calls) == 0

    no_cred = BoundedHostedChallenger(api_key="")
    out_nocred = no_cred.propose(question="What was revenue?", candidates=_sample_candidates())
    assert out_nocred.accepted is False
    assert out_nocred.fallback_to_offline is True
    assert out_nocred.reason == "missing_credential"


def test_m5_hard_budget_call_and_token_caps_enforced() -> None:
    assert M5_MAX_TOTAL_USD == Decimal("5.00")
    assert M5_MAX_ATTEMPTED_CALLS == 80
    assert M5_MAX_INPUT_TOKENS == 4_096
    assert M5_MAX_OUTPUT_TOKENS == 512

    # Hard call ceiling
    budget = HostedBudgetGuard(max_attempted_calls=1)
    stub = _StubGroqClient(['{"action":"missing_evidence","missing_item":"none"}'])
    challenger = BoundedHostedChallenger(api_key="test-key", budget=budget, client=stub)
    r1 = challenger.propose(question="Q1", candidates=_sample_candidates())
    r2 = challenger.propose(question="Q2", candidates=_sample_candidates())
    assert r1.fallback_to_offline is True
    assert r2.reason.startswith("call_cap_exhausted")
    assert len(stub.calls) == 1
    assert stub.calls[0]["max_tokens"] == 512
    assert stub.calls[0]["temperature"] == 0

    # Hard spend ceiling
    tiny_budget = HostedBudgetGuard(max_total_usd=Decimal("0.0001"))
    stub2 = _StubGroqClient()
    ch2 = BoundedHostedChallenger(api_key="test-key", budget=tiny_budget, client=stub2)
    r_cap = ch2.propose(question="Q3", candidates=_sample_candidates())
    assert r_cap.reason.startswith("budget_cap_exhausted")
    assert len(stub2.calls) == 0

    # Huge candidates must be trimmed strictly <= 4096 tokens
    huge = [
        CandidatePassage(passage_id=f"H{i}", document_id="DOC", page=i, text=("financial disclosure " * 300))
        for i in range(40)
    ]
    _, toks, _ = build_bounded_proposal_messages("What happened?", huge)
    assert toks <= M5_MAX_INPUT_TOKENS


def test_m5_verifier_accepts_verbatim_and_rejects_ungrounded_proposals() -> None:
    cands = _sample_candidates()

    # Valid verbatim passage selection with grounded number
    ok, reason, cand, quote, ans = verify_hosted_proposal(
        {
            "action": "select_passage",
            "passage_id": "P1",
            "verbatim_quote": "Pfizer completed the acquisition of Trillium Therapeutics Inc. for approximately $2.2 billion.",
            "claim_summary": "Pfizer acquired Trillium Therapeutics Inc. for approximately $2.2 billion in 2021.",
        },
        cands,
    )
    assert ok is True, reason
    assert cand is not None and cand.passage_id == "P1"
    assert quote is not None and "Trillium" in quote
    assert ans is not None and "[Source 1]" in ans

    # Reject hallucinated quote not present in candidate passage
    ok_bad_q, r_bad_q, *_ = verify_hosted_proposal(
        {
            "action": "select_passage",
            "passage_id": "P1",
            "verbatim_quote": "Pfizer acquired Moderna for $50 billion in 2021.",
            "claim_summary": "Pfizer acquired Moderna.",
        },
        cands,
    )
    assert ok_bad_q is False and r_bad_q == "quote_not_verbatim_in_candidate"

    # Reject ungrounded number invented in claim_summary (even when quote is verbatim!)
    ok_bad_n, r_bad_n, *_ = verify_hosted_proposal(
        {
            "action": "select_passage",
            "passage_id": "P1",
            "verbatim_quote": "Pfizer completed the acquisition of Trillium Therapeutics Inc. for approximately $2.2 billion.",
            "claim_summary": "Pfizer acquired Trillium for $9.9 billion.",
        },
        cands,
    )
    assert ok_bad_n is False and "ungrounded_number_in_summary:9.9" in r_bad_n

    # Reject malformed JSON & timeout cleanly -> offline fallback
    stub_bad = _StubGroqClient(["not valid json at all"])
    ch_bad = BoundedHostedChallenger(api_key="k", client=stub_bad)
    out_bad = ch_bad.propose(question="Q", candidates=cands)
    assert out_bad.accepted is False and out_bad.fallback_to_offline is True and out_bad.reason == "malformed_json_response"

    stub_to = _StubGroqClient(raise_exc=TimeoutError("Request timed out"))
    ch_to = BoundedHostedChallenger(api_key="k", client=stub_to)
    out_to = ch_to.propose(question="Q", candidates=cands)
    assert out_to.accepted is False and out_to.fallback_to_offline is True and ch_to.budget.timeout_calls == 1
