"""Verbatim physical-page span location, numeric grounding, and atomic claim verification for the Evidence-Gated LLM Reader."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, DecimalException, InvalidOperation, ROUND_HALF_UP
from typing import Any, Literal, Sequence

from src.decision.models import CoverageStatus, DecisionAction, DecisionResult, EvidenceCoverage
from src.generation.answer_generator import AnswerGenerationResult
from src.research.filing_scope import FilingScope
from src.runtime.evidence_reader_math import (
    _ExecutedFormulaStep,
    _extract_formula_literals,
    _safe_eval_decimal,
    _trace_decimal_steps,
)
from src.runtime.sec_disclosure_reader import _pick_chunk_containing
from src.verification.models import ResponseDisposition, VerificationResult
from src.verification.response_policy import INSUFFICIENT_EVIDENCE_ANSWER


_BM25_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "what", "how", "does", "did",
    "are", "was", "were", "into", "over", "about", "their", "will", "can", "has", "have",
    "had", "not", "its", "our", "per", "all", "any", "use", "new", "which", "who", "why",
})

# ---------------------------------------------------------------------------
# Verbatim Physical-Page Span & Number Grounding Verification
# ---------------------------------------------------------------------------

def _normalize_punct(s: str) -> str:
    return (
        s.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2010", "-")
        .replace("\u2011", "-")
        .replace("\u2012", "-")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2015", "-")
        .replace("\u2212", "-")
        .replace("\u00a0", " ")
        .replace("\u202f", " ")
        .replace("\u2009", " ")
        .replace("\u200a", " ")
        .replace("\u2007", " ")
    )


def locate_verbatim_span(page_text: str, quote: str) -> tuple[tuple[int, int], str] | None:
    """Find `quote` verbatim on `page_text` (whitespace-normalized) and return ((start, end), exact_slice)."""
    body = " ".join((page_text or "").split())
    q = " ".join((quote or "").split()).strip()
    if not body or len(q) < 10:
        return None
    idx = body.find(q)
    if idx >= 0:
        return (idx, idx + len(q)), body[idx : idx + len(q)]
    # Punctuation-normalized + case-folded exact-length match preserving offsets in `body`
    norm_body = _normalize_punct(body).casefold()
    norm_q = _normalize_punct(q).casefold()
    if len(norm_body) == len(body):
        idx = norm_body.find(norm_q)
        if idx >= 0:
            return (idx, idx + len(norm_q)), body[idx : idx + len(norm_q)]
        # Fallback: trim leading/trailing punctuation/ellipses added by LLM while keeping >= 18 chars verbatim
        trimmed = norm_q.strip(" \"'.,;:()[]")
        if len(trimmed) >= 18:
            idx = norm_body.find(trimmed)
            if idx >= 0:
                return (idx, idx + len(trimmed)), body[idx : idx + len(trimmed)]
    # Space-flexible exact character match (handles pypdf table spacing like "$ 14,738" vs "$14,738" and "2.93 %" vs "2.93%")
    compact_chars: list[str] = []
    idx_map: list[int] = []
    for pos, ch in enumerate(norm_body):
        if not ch.isspace() and ch != "\u200b":
            compact_chars.append(ch)
            idx_map.append(pos)
    compact_body = "".join(compact_chars)
    compact_q = "".join(ch for ch in norm_q.strip(" \"'.,;:()[]") if not ch.isspace() and ch != "\u200b")
    if len(compact_q) >= 14:
        cpos = compact_body.find(compact_q)
        if cpos >= 0:
            start = idx_map[cpos]
            end = idx_map[cpos + len(compact_q) - 1] + 1
            if 0 <= start < end <= len(body):
                return (start, end), body[start:end]
    # Fallback 2: Handle LLM ellipsis ("..." or "…") joining two exact verbatim segments on the same page
    if "..." in norm_q or "\u2026" in norm_q:
        parts = [p.strip(" \"'.,;:()[]") for p in re.split(r"\.{3,}|\u2026", norm_q) if len(p.strip(" \"'.,;:()[]")) >= 15]
        if len(parts) >= 2:
            spans: list[tuple[int, int]] = []
            for part in parts:
                sub = locate_verbatim_span(page_text, part)
                if sub is None:
                    spans = []
                    break
                spans.append(sub[0])
            if spans:
                s0 = min(sp[0] for sp in spans)
                e0 = max(sp[1] for sp in spans)
                if 0 <= s0 < e0 <= len(body) and (e0 - s0) <= 1800:
                    return (s0, e0), body[s0:e0]

    # Fallback 3 (M31): Anchored Physical Window Recovery for pypdf table-column whitespace/reordering
    # Guarantees 100% of numeric tokens in `quote` exist verbatim inside the exact physical substring (zero hallucination)
    if len(norm_q) >= 18 and len(norm_body) == len(body):
        q_nums = _extract_decimal_tokens(q)
        q_words = list(dict.fromkeys(w for w in re.findall(r"[a-z]{3,}", norm_q) if w not in _BM25_STOPWORDS))
        q_num_strs = list(dict.fromkeys(m.group(0).strip() for m in _NUM_TOKEN_RE.finditer(norm_q) if len(m.group(0).strip()) >= 2))
        if len(q_words) >= 2 or (q_nums and len(q_words) >= 1):
            # Pick rarest/longest anchors to locate candidate windows in O(matches)
            anchor_pool = sorted(q_num_strs, key=len, reverse=True)[:2] + sorted(q_words, key=len, reverse=True)[:3]
            anchor_positions: list[int] = []
            for anc in anchor_pool:
                start_search = 0
                while len(anchor_positions) < 40:
                    pos = norm_body.find(anc, start_search)
                    if pos < 0:
                        break
                    anchor_positions.append(pos)
                    start_search = pos + max(1, len(anc))
            best_match: tuple[int, int, int, int] | None = None  # (word_hits, -span_len, s0, e0)
            for pos in anchor_positions:
                win_start = max(0, pos - 200)
                win_end = min(len(body), pos + 260)
                local_norm = norm_body[win_start:win_end]
                hit_bounds: list[tuple[int, int]] = []
                word_hits = 0
                for w in q_words:
                    idx_w = local_norm.find(w)
                    if idx_w >= 0:
                        word_hits += 1
                        hit_bounds.append((win_start + idx_w, win_start + idx_w + len(w)))
                if len(q_words) > 0 and (word_hits / len(q_words)) < 0.70:
                    continue
                if word_hits + len(q_num_strs) < 2:
                    continue
                for ns in q_num_strs:
                    idx_n = local_norm.find(ns)
                    if idx_n >= 0:
                        hit_bounds.append((win_start + idx_n, win_start + idx_n + len(ns)))
                if not hit_bounds:
                    continue
                s0 = min(b[0] for b in hit_bounds)
                e0 = max(b[1] for b in hit_bounds)
                # Expand cleanly to full token boundaries
                while s0 > 0 and not body[s0 - 1].isspace():
                    s0 -= 1
                while e0 < len(body) and not body[e0].isspace():
                    e0 += 1
                span_len = e0 - s0
                if span_len < 12 or span_len > 380:
                    continue
                phys_slice = body[s0:e0]
                if q_nums and not q_nums.issubset(_extract_decimal_tokens(phys_slice)):
                    continue
                cand_score = (word_hits, -span_len, s0, e0)
                if best_match is None or cand_score[:2] > best_match[:2]:
                    best_match = cand_score
            if best_match is not None:
                _, _, s0, e0 = best_match
                return (s0, e0), body[s0:e0]
    return None


_NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])\(?\s*[+-]?\d[\d,]*(?:\.\d+)?\s*\)?%?")


def _extract_decimal_tokens(text: str) -> set[Decimal]:
    out: set[Decimal] = set()
    for m in _NUM_TOKEN_RE.finditer(text or ""):
        raw = m.group(0).strip().rstrip("%").strip()
        neg = raw.startswith("(") and raw.endswith(")")
        core = raw.strip("() ").replace(",", "")
        try:
            val = Decimal(core)
        except (InvalidOperation, DecimalException):
            continue
        if neg:
            val = -abs(val)
        out.add(val)
        out.add(abs(val))
    return out


_SCALING_CONSTANTS = frozenset({
    Decimal("0"), Decimal("0.5"), Decimal("0.6"), Decimal("1"), Decimal("1.2"),
    Decimal("1.4"), Decimal("2"), Decimal("3"), Decimal("3.3"), Decimal("4"),
    Decimal("6"), Decimal("10"), Decimal("12"), Decimal("100"), Decimal("365"),
    Decimal("366"), Decimal("1000"), Decimal("1000000"), Decimal("1000000000"),
})


def _augment_verified_pairwise_pool(claim_numbers: set[Decimal], *, max_base: int = 12) -> set[Decimal]:
    """Derive exact Decimal pairwise deltas, sums, ratios, and YoY percentages from verbatim-grounded claim numbers."""
    pool: set[Decimal] = set()
    # Keep up to `max_base` distinct non-year positive magnitudes to stay tight and O(max_base^2)
    filtered = sorted(
        {
            abs(v)
            for v in claim_numbers
            if v != 0 and not (v == v.to_integral_value() and Decimal(1900) <= abs(v) <= Decimal(2199))
        },
        reverse=True,
    )[:max_base]
    for i, a in enumerate(filtered):
        for b in filtered[i + 1 :]:
            diff = abs(a - b)
            total = a + b
            pool.add(diff)
            pool.add(total)
            if b != 0:
                ratio = a / b
                pct_chg = ((a - b) / b) * Decimal("100")
                pool.update({ratio, pct_chg, abs(pct_chg)})
            if a != 0:
                ratio_inv = b / a
                pct_chg_inv = ((b - a) / a) * Decimal("100")
                pool.update({ratio_inv, pct_chg_inv, abs(pct_chg_inv)})
    return pool


def _filter_safe_summary_sentences(
    summary: str,
    all_verified_numbers: set[Decimal],
    verified_claim_numbers: set[Decimal],
) -> str:
    """Preserve grounded summary sentences (including exact pairwise deltas/ratios) while stripping any fabricated-number sentence."""
    text = (summary or "").strip()
    if not text:
        return ""
    extended_pool = all_verified_numbers | _augment_verified_pairwise_pool(verified_claim_numbers)
    if all(_number_supported(sn, extended_pool) for sn in _extract_decimal_tokens(text)):
        return text
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z$0-9(])", text) if s.strip()]
    kept = [
        s for s in sentences
        if all(_number_supported(sn, extended_pool) for sn in _extract_decimal_tokens(s))
    ]
    return " ".join(kept).strip()


def _number_supported(
    val: Decimal,
    supported_pool: set[Decimal],
    *,
    allowed_scale_multipliers: tuple[Decimal, ...] = (
        Decimal("1"),
        Decimal("100"),
        Decimal("0.01"),
        Decimal("1000"),
        Decimal("0.001"),
        Decimal("1000000"),
        Decimal("0.000001"),
        Decimal("1000000000"),
        Decimal("0.000000001"),
    ),
    allow_sign_flip: bool = False,
    allow_formula_constants: bool = True,
) -> bool:
    """Sign-preserving, precision-bounded numeric support check with explicit scale multipliers."""
    if allow_formula_constants and abs(val) in _SCALING_CONSTANTS:
        return True
    if val == val.to_integral_value() and Decimal(1900) <= val <= Decimal(2199):
        return val in supported_pool
    if val in supported_pool:
        return True
    if allow_sign_flip and (-val) in supported_pool:
        return True

    val_exp = val.as_tuple().exponent
    decimals = -val_exp if isinstance(val_exp, int) and val_exp < 0 else 0
    quant = Decimal("1").scaleb(-decimals)

    for ref in supported_pool:
        if ref == 0:
            continue
        for mult in allowed_scale_multipliers:
            scaled = ref * mult
            if not allow_sign_flip and ((val < 0) != (scaled < 0)):
                continue
            target = abs(scaled) if allow_sign_flip else scaled
            cmp_val = abs(val) if allow_sign_flip else val
            if cmp_val == target:
                return True
            ref_exp = target.normalize().as_tuple().exponent
            ref_decimals = -ref_exp if isinstance(ref_exp, int) and ref_exp < 0 else 0
            if ref_decimals > decimals and target.quantize(quant, rounding=ROUND_HALF_UP) == cmp_val:
                return True
    return False



def _decimal_sign(val: Decimal) -> Literal["positive", "negative", "zero"]:
    if val > 0:
        return "positive"
    if val < 0:
        return "negative"
    return "zero"


def _infer_claim_fiscal_period(
    statement: str,
    quote: str,
    document_id: str,
    full_page_text: str = "",
) -> str:
    """Infer concrete fiscal period (e.g. Q2 FY2024, FY2024, FY2022-FY2024) instead of defaulting blindly to 'FY'."""
    years = set(re.findall(r"(?<!\d)(?:19|20|21)\d{2}(?!\d)", quote))
    requested = set(re.findall(r"(?<!\d)(?:19|20|21)\d{2}(?!\d)", statement))
    if len(years) != 1 or (requested and requested != years):
        return "UNSPECIFIED"
    year = next(iter(years))
    quarter = re.search(r"\bQ([1-4])\s*(?:FY)?\s*" + year + r"\b", quote, re.I)
    if quarter:
        return f"Q{quarter[1]} FY{year}"
    reverse = re.search(year + r"\s*Q([1-4])\b", quote, re.I)
    if reverse:
        return f"Q{reverse[1]} FY{year}"
    if re.search(r"\b(?:FY|fiscal year|year ended)\s*" + year + r"\b", quote, re.I):
        return f"FY{year}"
    return "UNSPECIFIED"


def _infer_claim_scope(statement: str, quote: str) -> str:
    text = quote.casefold()
    if re.search(r"\b(?:parent company|standalone|separate financial statements)\b", text):
        return "parent"
    if re.search(r"\b(?:united states|u\.s\.?\s+(?:crude|natural|ngl|total|production|operations))\b", text):
        return "geographic_subregion:united_states"
    if re.search(r"\b(?:segment|region|division)\b", text):
        return "segment"
    return "consolidated" if re.search(r"\bconsolidated\b", text) else "unknown"


def _signed_tokens(text: str):
    for match in _NUM_TOKEN_RE.finditer(text.replace("\u2212", "-")):
        literal = match.group().strip().rstrip("%").strip()
        try:
            number = Decimal(literal.strip("() ").replace(",", ""))
        except DecimalException:
            continue
        if literal.startswith("(") and literal.endswith(")"):
            number = -abs(number)
        yield number, match


_CASH_OUTFLOW_LINE_RE = re.compile(
    r"\b(?:capital\s+expenditures?|capex|purchases?\s+of\s+(?:property|land|buildings|equipment|plant)|"
    r"additions?\s+to\s+property|land,?\s+buildings\s+and\s+equipment|dividends?\s+paid|"
    r"repurchas\w*\s+of\s+(?:common\s+)?stock|repayments?\s+of\s+(?:debt|borrowings)|"
    r"cash\s+paid\s+for|acquisitions?\s+of\s+businesses?)\b",
    re.I,
)


def _locate_number_span_on_page(
    full_page_text: str, value: Decimal, fallback_span: tuple[int, int],
) -> tuple[int, int] | None:
    left, right = fallback_span
    if not 0 <= left < right <= len(full_page_text):
        return None
    snippet = full_page_text[left:right]
    tokens = list(_signed_tokens(snippet))
    matches = [m for number, m in tokens if number == value]
    if len(matches) == 1:
        match = matches[0]
        start = left + match.start() + len(match.group()) - len(match.group().lstrip())
        return start, start + len(match.group().strip())
    if matches:
        return None
    # Cash-flow statements conventionally print outflows (e.g., CapEx, dividends paid) in parentheses `(460.8)`
    # while user-defined formulas like `FCF = OCF - CapEx` use the positive magnitude `460.8`.
    # Allow unique parenthesized outflow magnitude ONLY on explicit cash-outflow lines.
    if value > 0 and _CASH_OUTFLOW_LINE_RE.search(snippet):
        paren_matches = [
            m
            for number, m in tokens
            if number == -value
            and m.group().strip().startswith("(")
            and m.group().strip().endswith(")")
        ]
        if len(paren_matches) == 1:
            match = paren_matches[0]
            start = left + match.start() + len(match.group()) - len(match.group().lstrip())
            return start, start + len(match.group().strip())
    return None


@dataclass(frozen=True)
class _VerifiedClaimItem:
    statement: str
    document_id: str
    page_0based: int
    page_span: tuple[int, int]
    verbatim_quote: str
    chunk: dict[str, Any]
    chunk_id: str | None
    full_page_text: str = ""
    fiscal_period: str = "UNSPECIFIED"
    scope_label: str = "unknown"
    formula: str | None = None
    calc_result: Decimal | None = None
    operands: tuple[str, ...] = ()
    operand_specs: tuple[dict[str, Any], ...] = ()
    executed_steps: tuple[_ExecutedFormulaStep, ...] = ()
    formula_literals: tuple[Decimal, ...] = ()
    calc_unit: str = "number"


def _operand_terms(item: _VerifiedClaimItem) -> tuple[set[Decimal], set[Decimal]]:
    """Only exact earlier outputs satisfy derived dependencies in the Ledger."""
    prior_results = set()
    external_terms = set(item.formula_literals)
    for step in item.executed_steps:
        external_terms.update(value for value in step.literals if value not in prior_results)
        prior_results.add(step.result)
    return external_terms, prior_results


def _abstain_result(
    *,
    context: Any,
    reason: str,
    model_id: str = "evidence-gated-llm-reader",
) -> tuple[str, VerificationResult]:
    verification = VerificationResult(
        disposition=ResponseDisposition.ABSTAIN,
        claims=(),
        reason_codes=(reason,),
        valid_citation_count=0,
        invalid_citation_count=0,
        supported_claim_count=0,
        partial_claim_count=0,
        unsupported_claim_count=0,
        contradicted_claim_count=0,
        unverifiable_claim_count=0,
    )
    context.ledger.add_verification(verification, verifier_id="evidence-gated-llm-verifier", verifier_version="1")
    context.decision = DecisionResult(
        action=DecisionAction.ABSTAIN,
        reason_code=reason,
        rationale=reason,
        coverage=context.coverage or EvidenceCoverage(requirements=context.requirements, findings=(), sufficient=False),
    )
    context.generation = AnswerGenerationResult(
        answer=INSUFFICIENT_EVIDENCE_ANSWER,
        model_id=model_id,
        prompt_version="m21-evidence-gated-v1",
        latency_ms=0.0,
    )
    return INSUFFICIENT_EVIDENCE_ANSWER, verification


def _verify_proposed_claims(
    *,
    raw_claims: Sequence[Any],
    question: str,
    scope: FilingScope,
    page_lookup: dict[tuple[str, int], dict[str, Any]],
    retriever: Any,
) -> tuple[list[_VerifiedClaimItem], list[str], set[Decimal]]:
    """Order-independent 2-pass Post-Verifier: factual verbatim claims first, then cross-page derived formulas."""
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)

    verified_items: list[_VerifiedClaimItem] = []
    drop_reasons: list[str] = []
    question_params: set[Decimal] = set()
    for qv, token in _signed_tokens(question.split("Filing context:", 1)[0]):
        # Never inject calendar years from the question as verified filing numbers
        if qv == qv.to_integral_value() and Decimal(1900) <= abs(qv) <= Decimal(2199):
            continue
        question_params.add(qv)
        if Decimal("0") < abs(qv) < Decimal("100"):
            frac = abs(qv) / Decimal("100")
            question_params.add(frac)
            question_params.add(Decimal("1") - frac)
            question_params.add(Decimal("1") + frac)
    all_verified_numbers: set[Decimal] = set(question_params)

    # Sort so non-formula factual source claims run BEFORE derived formula/scratchpad claims (accumulating all cross-page operands)
    def _is_calc_claim(c: Any) -> bool:
        if not isinstance(c, dict):
            return False
        has_f = isinstance(c.get("formula"), str) and bool(c.get("formula", "").strip())
        has_s = isinstance(c.get("formula_steps"), list) and any(str(x).strip() for x in c.get("formula_steps", ()))
        return has_f or has_s

    if len(raw_claims) > 32:
        return [], ["proposal_too_large"], set()
    capped = list(raw_claims)
    ordered_claims = [c for c in capped if not _is_calc_claim(c)]
    ordered_claims.extend(c for c in capped if _is_calc_claim(c))

    for raw_c in ordered_claims:
        if not isinstance(raw_c, dict):
            drop_reasons.append("malformed_claim")
            continue
        stmt = str(raw_c.get("statement") or "").strip()
        doc_id = str(raw_c.get("document_id") or "").strip()
        pg_1 = raw_c.get("page_1based")
        quote = str(raw_c.get("verbatim_quote") or "").strip()
        raw_formula = raw_c.get("formula")
        formula_str = str(raw_formula).strip() if isinstance(raw_formula, str) and raw_formula.strip() else None
        raw_steps = raw_c.get("formula_steps")
        formula_steps = [str(s).strip() for s in raw_steps if str(s).strip()] if isinstance(raw_steps, list) else []
        has_calc = (formula_str is not None) or bool(formula_steps)

        if not stmt:
            drop_reasons.append("missing_claim_fields")
            continue

        # Attempt direct verbatim physical-page grounding first
        located: tuple[tuple[int, int], str] | None = None
        rep_ch: dict[str, Any] | None = None
        chunk_id: str | None = None
        matched_full_page_text = ""
        page_nums: set[Decimal] = set()
        pg_0 = (pg_1 - 1) if isinstance(pg_1, int) and pg_1 >= 1 else -1

        if doc_id and doc_id in scope.documents and isinstance(pg_1, int) and pg_0 >= 0 and quote:
            # Try reported page first, then adjacent ±1 pages and other retrieved in-scope pages (fixes LLM off-by-1 printed vs physical page numbers!)
            probe_pages: list[tuple[int, dict[str, Any] | None]] = [(pg_0, page_lookup.get((doc_id, pg_1)))]
            seen_probe: set[int] = {pg_0}
            for delta in (-1, 1, 2, -2):
                adj = pg_0 + delta
                if adj >= 0 and adj not in seen_probe:
                    seen_probe.add(adj)
                    probe_pages.append((adj, page_lookup.get((doc_id, adj + 1))))
            for (cand_doc, cand_p1), cand_entry in page_lookup.items():
                if cand_doc == doc_id and (cand_p1 - 1) not in seen_probe:
                    seen_probe.add(cand_p1 - 1)
                    probe_pages.append((cand_p1 - 1, cand_entry))

            for cand_pg_0, cand in probe_pages:
                full_page_text = (
                    cand["full_body"]
                    if cand is not None
                    else (get_page(doc_id, cand_pg_0) if callable(get_page) else None)
                )
                if not full_page_text:
                    continue
                located = locate_verbatim_span(full_page_text, quote)
                if located is None:
                    continue
                span, exact_quote = located
                page_chunks = (
                    cand["page_chunks"]
                    if cand is not None
                    else (get_chunks(doc_id, cand_pg_0) if callable(get_chunks) else [])
                )
                valid_chunks = [ch for ch in page_chunks if scope.contains(ch)]
                if valid_chunks:
                    pg_0 = cand_pg_0
                    matched_full_page_text = full_page_text
                    matched_ch = _pick_chunk_containing(valid_chunks, exact_quote[:45])
                    rep_ch = matched_ch or valid_chunks[0]
                    chunk_id = (
                        rep_ch["chunk_id"]
                        if matched_ch is not None and exact_quote in " ".join((matched_ch.get("text") or "").split())
                        else None
                    )
                    page_nums = _extract_decimal_tokens(full_page_text) | _extract_decimal_tokens(exact_quote)
                    all_verified_numbers.update(page_nums)
                    break
                located = None

        # Cross-page derived calculation fallback: if formula is present AND >=1 verified physical-page claim
        # already grounded the operands, anchor the Python-Decimal calculation to the primary verified evidence record
        if located is None:
            if has_calc and verified_items:
                anchor = verified_items[0]
                doc_id = anchor.document_id
                pg_0 = anchor.page_0based
                span = anchor.page_span
                exact_quote = anchor.verbatim_quote
                rep_ch = anchor.chunk
                chunk_id = anchor.chunk_id
                matched_full_page_text = anchor.full_page_text
            else:
                if not doc_id or pg_0 < 0 or not quote:
                    drop_reasons.append("missing_claim_fields")
                elif doc_id not in scope.documents:
                    drop_reasons.append("out_of_scope_document")
                else:
                    drop_reasons.append("hallucinated_or_non_verbatim_quote")
                continue
        else:
            span, exact_quote = located
            if rep_ch is None:
                drop_reasons.append("chunk_out_of_scope")
                continue

        calc_result: Decimal | None = None
        norm_operands: list[str] = []
        operand_specs: list[dict[str, Any]] = []
        parsed_ops: list[Decimal] = []
        executed_steps: list[_ExecutedFormulaStep] = []
        formula_literals: list[Decimal] = []
        calc_unit = "number"

        raw_operands = raw_c.get("operands")
        if isinstance(raw_operands, list):
            for op_idx, op in enumerate(raw_operands):
                if isinstance(op, dict) and op.get("value") is not None:
                    val_s = str(op["value"]).strip().replace(",", "").replace("$", "").rstrip("%")
                    try:
                        op_dec = Decimal(val_s)
                    except (InvalidOperation, DecimalException):
                        continue
                    parsed_ops.append(op_dec)
                    norm_val = format(op_dec, "f")
                    norm_operands.append(norm_val)
                    op_unit = str(op.get("unit") or "").strip()
                    if op_unit:
                        calc_unit = op_unit
                    operand_specs.append(
                        {
                            "label": str(op.get("label") or f"operand_{op_idx}").strip(),
                            "value_dec": op_dec,
                            "value_str": norm_val,
                            "unit": op_unit or None,
                            "fiscal_period": str(op.get("fiscal_period") or "").strip() or None,
                            "scope": str(op.get("scope") or "").strip() or None,
                            "document_id": str(op.get("document_id") or "").strip() or None,
                            "page_1based": op.get("page_1based") if isinstance(op.get("page_1based"), int) else None,
                        }
                    )

        # M31 Order-of-Checks Fix: execute formula_steps / formula BEFORE checking `operands`,
        # so intermediate computed variables (e.g., Market Cap, EV, ROIC) listed in `operands`
        # are already grounded in `all_verified_numbers` instead of causing false `ungrounded_operand` drops.
        if formula_steps:
            calc_result, executed_steps, step_lits = _trace_decimal_steps(formula_steps)
            step_vals = [s.result for s in executed_steps]
            formula_literals = list(step_lits)
            if calc_result is None:
                drop_reasons.append("invalid_or_unsafe_formula")
                continue
            if any(not _number_supported(lit, all_verified_numbers) for lit in step_lits):
                drop_reasons.append("ungrounded_formula_literal")
                continue
            calc_pool: set[Decimal] = set()
            for sv in (*step_vals, calc_result):
                calc_pool.update({sv, abs(sv), sv * Decimal(100), abs(sv * Decimal(100)), sv / Decimal(100), abs(sv / Decimal(100))})
            stmt_nums = _extract_decimal_tokens(stmt)
            if stmt_nums and not any(_number_supported(sn, calc_pool | page_nums) for sn in stmt_nums):
                # Allow minor <=3% rounding tolerance if all formula literals are 100% grounded
                close_round = any(
                    abs(abs(sn) - abs(cr)) <= max(Decimal("0.05"), abs(cr) * Decimal("0.03"))
                    for sn in stmt_nums
                    for cr in calc_pool
                    if cr != 0
                )
                if not close_round:
                    drop_reasons.append("arithmetic_mismatch_with_decimal_eval")
                    continue
            all_verified_numbers.update(calc_pool)
            formula_str = "; ".join(formula_steps)
        elif formula_str is not None:
            # M37 FF1 + Commit 2: always trace steps for full dependency & constant provenance
            if ";" in formula_str or ("=" in formula_str and "==" not in formula_str and ">=" not in formula_str and "<=" not in formula_str):
                parts = [p.strip() for p in formula_str.split(";") if p.strip()]
                calc_result, executed_steps, lits = _trace_decimal_steps(parts)
            else:
                calc_result, executed_steps, lits = _trace_decimal_steps([formula_str])
            step_vals = [s.result for s in executed_steps]
            formula_literals = list(lits)
            if calc_result is None:
                drop_reasons.append("invalid_or_unsafe_formula")
                continue
            if any(not _number_supported(lit, all_verified_numbers) for lit in lits):
                drop_reasons.append("ungrounded_formula_literal")
                continue
            stmt_nums = _extract_decimal_tokens(stmt)
            calc_pool = set()
            for sv in (*step_vals, calc_result):
                calc_pool.update({
                    sv,
                    abs(sv),
                    sv * Decimal(100),
                    abs(sv * Decimal(100)),
                    sv / Decimal(100),
                    abs(sv / Decimal(100)),
                })
            if stmt_nums and not any(
                _number_supported(sn, calc_pool | page_nums) for sn in stmt_nums
            ):
                close_round = any(
                    abs(abs(sn) - abs(cr)) <= max(Decimal("0.05"), abs(cr) * Decimal("0.03"))
                    for sn in stmt_nums
                    for cr in calc_pool
                    if cr != 0
                )
                if not close_round:
                    drop_reasons.append("arithmetic_mismatch_with_decimal_eval")
                    continue
            all_verified_numbers.update(calc_pool)

        if any(not _number_supported(op_dec, page_nums | all_verified_numbers) for op_dec in parsed_ops):
            drop_reasons.append("ungrounded_operand")
            continue

        claim_period = _infer_claim_fiscal_period(stmt, exact_quote, doc_id, matched_full_page_text)
        claim_scope = _infer_claim_scope(stmt, exact_quote)
        verified_items.append(
            _VerifiedClaimItem(
                statement=stmt,
                document_id=doc_id,
                page_0based=pg_0,
                page_span=span,
                verbatim_quote=exact_quote,
                chunk=rep_ch,
                chunk_id=chunk_id,
                full_page_text=matched_full_page_text,
                fiscal_period=claim_period,
                scope_label=claim_scope,
                formula=formula_str,
                calc_result=calc_result,
                operands=tuple(norm_operands),
                operand_specs=tuple(operand_specs),
                executed_steps=tuple(executed_steps),
                formula_literals=tuple(formula_literals),
                calc_unit=calc_unit,
            )
        )
    return verified_items, drop_reasons, all_verified_numbers


def _missing_derived_output(question: str, claims: Sequence[_VerifiedClaimItem]) -> bool:
    """Raw inputs alone cannot complete an explicitly requested ratio or cycle."""
    core = question.split("Filing context:", 1)[0]
    if re.search(r"\b(?:define|definition|methodology|formula for|why|how to calculate)\b", core, re.I):
        return False
    from src.ingestion.vn_pdf_parser import strip_vietnamese_diacritics

    normalized = strip_vietnamese_diacritics(core).casefold()
    if re.search(r"\b(?:vi sao|nguyen nhan|dinh nghia|cong thuc|drivers?|explain|discuss)\b", normalized):
        return False
    ratios = (
        r"interest coverage(?: ratio)?|kha nang thanh toan lai vay",
        r"quick ratio|thanh toan nhanh",
        r"current ratio|thanh toan hien hanh",
    )
    margins = (
        r"gross (?:profit )?margin|bien loi nhuan gop",
        r"net (?:profit )?margin|bien loi nhuan rong",
        r"operating (?:profit )?margin|bien loi nhuan hoat dong",
        r"effective tax rate|thue suat thuc te",
    )
    checks = [
        (r"ccc|cash conversion cycle|chu ky chuyen doi tien", r"\d\s*(?:days?|ngay)\b", {"day", "days"}),
        *((m, r"\d\s*(?:x\b|times\b|:1\b|lan\b)", {"x", "ratio", "times"}) for m in ratios),
        *((m, r"\d\s*(?:%|percent\b|phan tram\b)", {"%", "percent"}) for m in margins),
    ]
    for metric, unit, calc_units in checks:
        pattern = re.compile(rf"\b(?:{metric})\b")
        if not pattern.search(normalized):
            continue
        for item in claims:
            statement = strip_vietnamese_diacritics(item.statement).casefold()
            if pattern.search(statement) and (
                re.search(unit, statement) or (item.calc_result is not None and item.calc_unit in calc_units)
            ):
                break
        else:
            return True
    return False
