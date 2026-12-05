"""M5 Capped Opt-In Hosted Challenger (Proposal-Only + Independent FiSco Verification).

Design invariants:
- Offline remains the default. Hosted invocation is strictly opt-in and public-corpus only.
- Private / user-uploaded filings (`is_private_upload=True`) are hard-blocked before any network call.
- Hard caps enforced in code (not advisory):
  - Total spend <= US$5.00
  - Attempted calls <= 80 (including repeats; max_retries=0, <=1 call per question per trial)
  - Input tokens <= 4,096 per call; output tokens <= 512 per call
- The hosted model may ONLY return a structured JSON proposal (`propose_operation`, `select_passage`,
  or `missing_evidence`). FiSco independently resolves IDs, verifies verbatim quote & number grounding,
  and falls back to the offline result on any invalid proposal, timeout, missing credential, or cap hit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import hashlib
import json
import re
import time
from typing import Any, Mapping, Sequence

from configs.end_to_end import (
    GENERATOR_CACHED_INPUT_USD_PER_MILLION,
    GENERATOR_INPUT_USD_PER_MILLION,
    GENERATOR_MODEL_ID,
    GENERATOR_OUTPUT_USD_PER_MILLION,
)
from src.decision.capability_registry import CAPABILITY_REGISTRY
from src.generation.answer_generator import estimate_prompt_tokens

M5_PROMPT_VERSION = "fisco-m5-proposal-only-v1"
M5_MAX_TOTAL_USD = Decimal("5.00")
M5_MAX_ATTEMPTED_CALLS = 80
M5_MAX_INPUT_TOKENS = 4_096
M5_MAX_OUTPUT_TOKENS = 512
_SCALE = Decimal("1000000")

_NUM_TOKEN_RE = re.compile(r"\b\d+(?:,\d{3})*(?:\.\d+)?%?\b")
_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")

_SYSTEM_PROMPT = (
    "You are a bounded proposal-only financial filing assistant for FiSco. "
    "You MUST NOT invent facts, perform ungrounded math, or cite external knowledge. "
    "Inspect ONLY the provided public question, allowed operation IDs, and scoped candidate passages. "
    "Return ONLY a single JSON object (no markdown fences, no commentary) matching one of three schemas:\n"
    '1. {"action": "select_passage", "passage_id": "<exact id from candidates>", '
    '"verbatim_quote": "<exact verbatim substring copied character-for-character from that passage, 25-320 chars>", '
    '"claim_summary": "<one concise factual sentence directly answering the question using ONLY facts/numbers present in verbatim_quote>"}\n'
    '2. {"action": "propose_operation", "operation_id": "<exact id from allowed_operations>", '
    '"periods": ["FY2022"], "fiscal_year": 2022, "quarter": null}\n'
    '3. {"action": "missing_evidence", "missing_item": "<exact missing operand or disclosure>"}\n'
    "If the candidates do not directly and unambiguously answer the question, ALWAYS return missing_evidence."
)


@dataclass
class HostedBudgetGuard:
    """Hard-enforced spend, call, and token ceiling for M5 hosted experiments."""

    max_total_usd: Decimal = M5_MAX_TOTAL_USD
    max_attempted_calls: int = M5_MAX_ATTEMPTED_CALLS
    max_input_tokens: int = M5_MAX_INPUT_TOKENS
    max_output_tokens: int = M5_MAX_OUTPUT_TOKENS
    attempted_calls: int = 0
    succeeded_calls: int = 0
    failed_calls: int = 0
    timeout_calls: int = 0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_estimated_cost_usd: Decimal = Decimal("0")
    call_log: list[dict[str, Any]] = field(default_factory=list)

    def estimate_call_ceiling_usd(self, prompt_tokens: int) -> Decimal:
        in_cost = (Decimal(max(0, prompt_tokens)) * GENERATOR_INPUT_USD_PER_MILLION) / _SCALE
        out_cost = (Decimal(self.max_output_tokens) * GENERATOR_OUTPUT_USD_PER_MILLION) / _SCALE
        return in_cost + out_cost

    def can_attempt(self, prompt_tokens: int) -> tuple[bool, str | None]:
        if self.attempted_calls >= self.max_attempted_calls:
            return False, f"call_cap_exhausted:{self.attempted_calls}/{self.max_attempted_calls}"
        if prompt_tokens > self.max_input_tokens:
            return False, f"input_token_cap_exceeded:{prompt_tokens}>{self.max_input_tokens}"
        projected = self.total_estimated_cost_usd + self.estimate_call_ceiling_usd(prompt_tokens)
        if projected > self.max_total_usd:
            return False, f"budget_cap_exhausted:{projected:.4f}>{self.max_total_usd:.2f}"
        return True, None

    def record_usage(
        self,
        *,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int = 0,
        succeeded: bool = True,
        timed_out: bool = False,
    ) -> Decimal:
        uncached = max(0, prompt_tokens - max(0, cached_tokens))
        cost = (
            Decimal(uncached) * GENERATOR_INPUT_USD_PER_MILLION
            + Decimal(max(0, cached_tokens)) * GENERATOR_CACHED_INPUT_USD_PER_MILLION
            + Decimal(max(0, completion_tokens)) * GENERATOR_OUTPUT_USD_PER_MILLION
        ) / _SCALE
        self.total_prompt_tokens += max(0, prompt_tokens)
        self.total_completion_tokens += max(0, completion_tokens)
        self.total_estimated_cost_usd += cost
        if succeeded:
            self.succeeded_calls += 1
        else:
            self.failed_calls += 1
        if timed_out:
            self.timeout_calls += 1
        return cost


@dataclass(frozen=True)
class CandidatePassage:
    passage_id: str
    document_id: str
    page: int  # 0-based for SEC, 1-based for VN (preserved in metadata)
    text: str
    chunk: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChallengerOutcome:
    accepted: bool
    fallback_to_offline: bool
    action: str
    reason: str
    proposal: dict[str, Any] | None = None
    verified_answer: str | None = None
    verified_passage: CandidatePassage | None = None
    verified_quote: str | None = None
    model_id: str = GENERATOR_MODEL_ID
    model_revision: str | None = None
    prompt_sha256: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_usd: Decimal = Decimal("0")
    latency_ms: float = 0.0
    raw_content: str | None = None


def _norm_ws(text: str) -> str:
    return " ".join(str(text or "").split())


def _canonical_number(tok: str) -> str:
    cleaned = tok.replace(",", "").rstrip("%")
    try:
        return format(Decimal(cleaned).normalize(), "f")
    except Exception:
        return cleaned


def build_bounded_proposal_messages(
    question: str,
    candidates: Sequence[CandidatePassage],
    *,
    allowed_operations: Sequence[str] | None = None,
    max_input_tokens: int = M5_MAX_INPUT_TOKENS,
) -> tuple[list[dict[str, str]], int, str]:
    """Build a deterministic prompt guaranteed to stay <= `max_input_tokens`."""
    ops = list(allowed_operations) if allowed_operations is not None else sorted(CAPABILITY_REGISTRY.keys())
    trimmed_candidates: list[dict[str, Any]] = []
    # Greedily add candidates while staying strictly under max_input_tokens with safety margin
    budget_limit = max_input_tokens - 64
    for cand in candidates:
        snippet = _norm_ws(cand.text)[:1100]
        entry = {
            "passage_id": cand.passage_id,
            "document_id": cand.document_id,
            "page": cand.page,
            "text": snippet,
        }
        trial_payload = {
            "question": question,
            "allowed_operations": ops,
            "candidates": [*trimmed_candidates, entry],
        }
        msgs = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(trial_payload, ensure_ascii=False)},
        ]
        toks = estimate_prompt_tokens(msgs)
        if toks <= budget_limit:
            trimmed_candidates.append(entry)
        else:
            # Try a shorter snippet of the same candidate if we have zero candidates so far
            if not trimmed_candidates:
                entry["text"] = snippet[:400]
                trimmed_candidates.append(entry)
            break

    final_payload = {
        "question": question,
        "allowed_operations": ops,
        "candidates": trimmed_candidates,
    }
    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(final_payload, ensure_ascii=False)},
    ]
    final_tokens = estimate_prompt_tokens(messages)
    prompt_sha = hashlib.sha256(json.dumps(messages, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return messages, final_tokens, prompt_sha


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = (raw_text or "").strip()
    if not text:
        return None
    # Strip optional markdown code fences if a hosted model includes them
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.S).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return None
        try:
            parsed = json.loads(m.group(0))
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None


def verify_hosted_proposal(
    proposal: Mapping[str, Any],
    candidates: Sequence[CandidatePassage],
    *,
    allowed_operations: Sequence[str] | None = None,
) -> tuple[bool, str, CandidatePassage | None, str | None, str | None]:
    """Independently verify a hosted JSON proposal before any FiSco release.

    Returns `(ok, reason, verified_passage, verified_quote, verified_answer)`.
    """
    action = str(proposal.get("action") or "").strip()
    if action == "missing_evidence":
        missing = _norm_ws(str(proposal.get("missing_item") or "unspecified"))[:160]
        return False, f"hosted_reported_missing_evidence:{missing}", None, None, None

    if action == "propose_operation":
        op_id = str(proposal.get("operation_id") or "").strip()
        valid_ops = set(allowed_operations) if allowed_operations is not None else set(CAPABILITY_REGISTRY.keys())
        if op_id not in valid_ops:
            return False, f"invalid_operation_id:{op_id}", None, None, None
        return True, f"valid_operation_proposal:{op_id}", None, None, None

    if action != "select_passage":
        return False, f"invalid_action:{action}", None, None, None

    pid = str(proposal.get("passage_id") or "").strip()
    by_id = {c.passage_id: c for c in candidates}
    cand = by_id.get(pid)
    if cand is None:
        return False, f"unknown_passage_id:{pid}", None, None, None

    quote = _norm_ws(str(proposal.get("verbatim_quote") or ""))
    summary = _norm_ws(str(proposal.get("claim_summary") or ""))
    if len(quote) < 20 or len(quote) > 420:
        return False, f"invalid_quote_length:{len(quote)}", None, None, None
    if not summary or len(summary) > 380:
        return False, f"invalid_summary_length:{len(summary)}", None, None, None

    cand_norm = _norm_ws(cand.text).casefold()
    if quote.casefold() not in cand_norm:
        return False, "quote_not_verbatim_in_candidate", None, None, None

    # Every non-year numeric value in claim_summary MUST appear in the verbatim quote!
    quote_nums = {_canonical_number(t) for t in _NUM_TOKEN_RE.findall(quote)}
    for tok in _NUM_TOKEN_RE.findall(summary):
        if _YEAR_RE.fullmatch(tok.replace(",", "")):
            continue
        if _canonical_number(tok) not in quote_nums:
            return False, f"ungrounded_number_in_summary:{tok}", None, None, None

    # Ensure summary does not contain raw citation tokens that would break ledger citation parity
    clean_summary = re.sub(r"\[Source\s+\d+\]", "", summary).strip()
    if not clean_summary:
        return False, "empty_summary_after_strip", None, None, None
    if not clean_summary.endswith("."):
        clean_summary = clean_summary + "."
    rendered = f'{clean_summary} [Source 1]'
    return True, "verified_verbatim_passage_selection", cand, quote, rendered


class BoundedHostedChallenger:
    """Opt-in Groq proposal-only challenger with hard budget/token/privacy guards."""

    def __init__(
        self,
        *,
        api_key: str | None,
        model_id: str = GENERATOR_MODEL_ID,
        budget: HostedBudgetGuard | None = None,
        timeout_seconds: float = 25.0,
        client: Any | None = None,
    ):
        self.api_key = (api_key or "").strip()
        self.model_id = model_id
        self.budget = budget if budget is not None else HostedBudgetGuard()
        self.timeout_seconds = timeout_seconds
        self._client = client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        from groq import Groq

        self._client = Groq(api_key=self.api_key, max_retries=0, timeout=self.timeout_seconds)
        return self._client

    def propose(
        self,
        *,
        question: str,
        candidates: Sequence[CandidatePassage],
        allowed_operations: Sequence[str] | None = None,
        is_private_upload: bool = False,
    ) -> ChallengerOutcome:
        if is_private_upload:
            return ChallengerOutcome(
                accepted=False,
                fallback_to_offline=True,
                action="blocked",
                reason="blocked_private_upload",
                model_id=self.model_id,
            )
        if not self.api_key and self._client is None:
            return ChallengerOutcome(
                accepted=False,
                fallback_to_offline=True,
                action="blocked",
                reason="missing_credential",
                model_id=self.model_id,
            )
        if not candidates:
            return ChallengerOutcome(
                accepted=False,
                fallback_to_offline=True,
                action="skipped",
                reason="no_scoped_candidates",
                model_id=self.model_id,
            )

        messages, est_tokens, prompt_sha = build_bounded_proposal_messages(
            question,
            candidates,
            allowed_operations=allowed_operations,
            max_input_tokens=self.budget.max_input_tokens,
        )
        ok_budget, budget_reason = self.budget.can_attempt(est_tokens)
        if not ok_budget:
            return ChallengerOutcome(
                accepted=False,
                fallback_to_offline=True,
                action="blocked",
                reason=budget_reason or "budget_exhausted",
                model_id=self.model_id,
                prompt_sha256=prompt_sha,
            )

        # Count every attempted network call BEFORE calling so caps are strict even on error/timeout
        self.budget.attempted_calls += 1
        started = time.perf_counter()
        try:
            client = self._get_client()
            response = client.chat.completions.create(
                model=self.model_id,
                messages=messages,
                max_tokens=self.budget.max_output_tokens,
                temperature=0,
            )
        except Exception as exc:
            latency_ms = max(0.0, (time.perf_counter() - started) * 1000.0)
            is_to = "timeout" in exc.__class__.__name__.casefold() or "timed out" in str(exc).casefold()
            self.budget.record_usage(prompt_tokens=0, completion_tokens=0, succeeded=False, timed_out=is_to)
            return ChallengerOutcome(
                accepted=False,
                fallback_to_offline=True,
                action="error",
                reason=f"provider_error:{exc.__class__.__name__}",
                model_id=self.model_id,
                prompt_sha256=prompt_sha,
                latency_ms=latency_ms,
            )

        latency_ms = max(0.0, (time.perf_counter() - started) * 1000.0)
        choice = response.choices[0]
        raw_content = getattr(choice.message, "content", None) or ""
        model_rev = str(getattr(response, "model", None) or self.model_id)
        usage = getattr(response, "usage", None)
        p_tok = int(getattr(usage, "prompt_tokens", None) or est_tokens)
        c_tok = int(getattr(usage, "completion_tokens", None) or 0)
        details = getattr(usage, "prompt_tokens_details", None)
        cached = int(getattr(details, "cached_tokens", 0) or 0) if details is not None else 0
        cost = self.budget.record_usage(
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            cached_tokens=cached,
            succeeded=True,
        )

        parsed = _extract_json_object(raw_content)
        if parsed is None:
            return ChallengerOutcome(
                accepted=False,
                fallback_to_offline=True,
                action="invalid_proposal",
                reason="malformed_json_response",
                model_id=self.model_id,
                model_revision=model_rev,
                prompt_sha256=prompt_sha,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                estimated_cost_usd=cost,
                latency_ms=latency_ms,
                raw_content=raw_content[:400],
            )

        ok, ver_reason, cand, quote, rendered = verify_hosted_proposal(
            parsed,
            candidates,
            allowed_operations=allowed_operations,
        )
        return ChallengerOutcome(
            accepted=ok,
            fallback_to_offline=not ok,
            action=str(parsed.get("action") or "unknown"),
            reason=ver_reason,
            proposal=parsed,
            verified_answer=rendered,
            verified_passage=cand,
            verified_quote=quote,
            model_id=self.model_id,
            model_revision=model_rev,
            prompt_sha256=prompt_sha,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            estimated_cost_usd=cost,
            latency_ms=latency_ms,
            raw_content=raw_content[:400],
        )
