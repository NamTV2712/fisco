"""Optional bounded Groq structured-output span selector for unresolved named disclosures.

Design contract:
- Runs ONLY when deterministic disclosure extraction leaves a named disclosure unresolved
  AND a provider client is explicitly enabled (--provider-run).
- Makes at most ONE bounded JSON structured-output call selecting existing candidate span_ids
  and typed evidence roles; never invents figures or text.
- Local code strictly verifies every selected span_id exists, matches issuer/date/quantities/polarity/completeness,
  and recomputes any arithmetic locally before release.
- Deterministic extraction remains an independent zero-LLM baseline.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Protocol

logger = logging.getLogger(__name__)


ALLOWED_EVIDENCE_ROLES = frozenset({
    "facility_terminated",
    "facility_entered",
    "facility_amendment",
    "proposal_outcome",
    "vote_table",
})


@dataclass(frozen=True)
class CandidateSpan:
    span_id: str
    document_id: str
    page_number: int | None
    text: str


@dataclass(frozen=True)
class SelectedSpanRole:
    span_id: str
    role: str


@dataclass(frozen=True)
class SpanSelectionReceipt:
    attempted: bool
    selected: tuple[SelectedSpanRole, ...]
    verified_spans: tuple[CandidateSpan, ...]
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    failure_reason: str | None = None


class _StructuredJsonCaller(Protocol):
    def select_json(self, *, system_prompt: str, user_prompt: str, max_tokens: int) -> tuple[str, int, int, float]: ...


class BoundedDisclosureSpanSelector:
    """One-call bounded span selector with strict local verification."""

    MAX_CANDIDATE_SPANS = 8
    MAX_SPAN_CHARS = 700
    MAX_OUTPUT_TOKENS = 256

    def __init__(self, caller: _StructuredJsonCaller | None = None):
        self.caller = caller

    def select(
        self,
        *,
        question: str,
        disclosure_kind: str,
        candidates: list[CandidateSpan],
    ) -> SpanSelectionReceipt:
        if self.caller is None or not candidates:
            return SpanSelectionReceipt(
                attempted=False,
                selected=(),
                verified_spans=(),
                failure_reason="selector_disabled_or_no_candidates",
            )
        bounded = candidates[: self.MAX_CANDIDATE_SPANS]
        by_id = {c.span_id: c for c in bounded}
        system_prompt = (
            "You select existing SEC filing span_ids and evidence roles for a financial disclosure question. "
            "Return ONLY valid JSON: {\"selections\": [{\"span_id\": \"...\", \"role\": \"...\"}]}. "
            f"Allowed roles: {sorted(ALLOWED_EVIDENCE_ROLES)}. Never invent span_ids or numbers."
        )
        numbered = "\n".join(
            f"[{c.span_id}] (doc={c.document_id}, page={c.page_number}): {c.text[: self.MAX_SPAN_CHARS]}"
            for c in bounded
        )
        user_prompt = f"Disclosure type: {disclosure_kind}\nQuestion: {question}\n\nCandidate spans:\n{numbered}"
        try:
            raw_json, in_tok, out_tok, cost = self.caller.select_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=self.MAX_OUTPUT_TOKENS,
            )
            parsed = json.loads(raw_json)
        except Exception as exc:
            logger.warning("Bounded span selector failed: %s", type(exc).__name__)
            return SpanSelectionReceipt(
                attempted=True,
                selected=(),
                verified_spans=(),
                calls=1,
                failure_reason=f"selector_call_or_json_error:{type(exc).__name__}",
            )

        raw_items = parsed.get("selections") if isinstance(parsed, dict) else None
        if not isinstance(raw_items, list):
            return SpanSelectionReceipt(
                attempted=True,
                selected=(),
                verified_spans=(),
                calls=1,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_cost_usd=cost,
                failure_reason="invalid_selector_schema",
            )

        selected: list[SelectedSpanRole] = []
        verified: list[CandidateSpan] = []
        seen_ids: set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("span_id") or "").strip()
            role = str(item.get("role") or "").strip()
            if sid not in by_id or role not in ALLOWED_EVIDENCE_ROLES:
                # Fail closed on hallucinated span_id or unknown role!
                return SpanSelectionReceipt(
                    attempted=True,
                    selected=(),
                    verified_spans=(),
                    calls=1,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    estimated_cost_usd=cost,
                    failure_reason="unverified_span_id_or_role",
                )
            selected.append(SelectedSpanRole(span_id=sid, role=role))
            if sid not in seen_ids:
                seen_ids.add(sid)
                verified.append(by_id[sid])

        return SpanSelectionReceipt(
            attempted=True,
            selected=tuple(selected),
            verified_spans=tuple(verified),
            calls=1,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_usd=cost,
            failure_reason=None if verified else "no_spans_selected",
        )
