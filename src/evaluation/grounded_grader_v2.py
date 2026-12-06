"""Grounded Grader V2: parallel, non-breaking evaluator for numeric, rounding, qualitative, and provenance checks.

Preserves the frozen M6 grader untouched (`src/evaluation/filing_dev.py` and `replay_comparison.py`
are never modified). Every passing V2 verdict strictly requires verified physical-page provenance.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from typing import Any, Callable, Mapping

from src.evaluation.replay_comparison import claim_linked_zero_based_pages


LLMJudgeFn = Callable[[str, str], str]

GRADER_V2_VERSION = "fisco-grounded-grader-v2.0"

_SCALE_MAP: dict[str, int] = {
    "": 0,
    "unit": 0,
    "units": 0,
    "k": 3,
    "thousand": 3,
    "thousands": 3,
    "m": 6,
    "mn": 6,
    "mm": 6,
    "million": 6,
    "millions": 6,
    "b": 9,
    "bn": 9,
    "billion": 9,
    "billions": 9,
}

_MONEY_V2_RE = re.compile(
    r"(?:(?P<neg1>-)\s*)?(?:USD|US\$|\$|EUR|€|GBP|£)\s*(?P<num1>-?\d[\d,]*(?:\.\d+)?)\s*(?P<unit1>billions?|millions?|thousands?|bn|mn|mm|b|m|k)?(?![a-zA-Z])"
    r"|(?P<num2>-?\d[\d,]*(?:\.\d+)?)\s*(?P<unit2>billions?|millions?|thousands?|bn|mn|mm)?\s*(?:\$|USD)\b",
    re.I,
)
_PP_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*(percentage\s+points?|pp|basis\s+points?|bps)\b", re.I)
_PCT_RE = re.compile(r"([+-]?\d[\d,]*(?:\.\d+)?)\s*%")
_PURE_NUM_RE = re.compile(r"(?<![A-Za-z0-9$€£.-])([+-]?\d[\d,]*(?:\.\d+)?)\s*(x)?(?![A-Za-z0-9%])")
_STOPWORDS = frozenset({
    "the", "and", "for", "that", "with", "from", "this", "was", "were", "are", "has", "have",
    "had", "not", "its", "their", "into", "under", "about", "during", "between", "based", "fiscal",
    "year", "years", "company", "inc", "corp", "corporation", "reported", "following", "through",
    "out", "per", "any", "all", "can", "will", "which", "who", "what", "does", "did", "been",
    "also", "more", "than", "over", "each", "such", "other", "both", "very", "pretty", "most",
    "some", "there", "these", "those", "they", "our", "your", "she", "him", "her", "his",
    "essence", "various", "use", "cases", "among", "three", "total", "balance", "sheet", "data",
})


@dataclass(frozen=True)
class TypedQuantity:
    value: Decimal
    kind: str  # "amount" | "percent" | "pp" | "ratio"
    decimals: int
    scale_exp: int
    raw: str


def _parse_decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", ""))
    except DecimalException:
        return None


def extract_typed_quantities(text: str, *, default_scale: str | None = None) -> list[TypedQuantity]:
    """Extract all typed numeric quantities (money, pp/bps, percent, dimensionless ratio) without losing any kind."""
    out: list[TypedQuantity] = []
    default_exp = _SCALE_MAP.get((default_scale or "").casefold(), 0)
    # Strip citation brackets [Source N] and markdown bullet hyphens at start of multi-bullet lists
    cleaned = re.sub(r"\[Source\s+\d+\]", " ", text, flags=re.I)
    if len(re.findall(r"(?m)^\s*-\s*\S", cleaned)) >= 2:
        cleaned = re.sub(r"(?m)^(\s*)-\s*", r"\1", cleaned)

    for m in _MONEY_V2_RE.finditer(cleaned):
        raw_num = (m.group("num1") or m.group("num2") or "").replace(",", "")
        neg = "-" if (m.group("neg1") == "-" and not raw_num.startswith("-")) else ""
        unit = (m.group("unit1") or m.group("unit2") or "").casefold()
        dec = _parse_decimal(neg + raw_num)
        if dec is None:
            continue
        exp = _SCALE_MAP.get(unit, 0) if unit else default_exp
        decimals = len(raw_num.split(".")[1]) if "." in raw_num else 0
        out.append(TypedQuantity(dec.scaleb(exp), "amount", decimals, exp, m.group(0)))

    for m in _PP_RE.finditer(cleaned):
        dec = _parse_decimal(m.group(1))
        if dec is None:
            continue
        unit = m.group(2).casefold()
        if "bp" in unit or "basis" in unit:
            dec = dec / Decimal(100)
        decimals = len(m.group(1).split(".")[1]) if "." in m.group(1) else 0
        out.append(TypedQuantity(dec, "pp", decimals, 0, m.group(0)))

    for m in _PCT_RE.finditer(cleaned):
        dec = _parse_decimal(m.group(1))
        if dec is None:
            continue
        decimals = len(m.group(1).split(".")[1]) if "." in m.group(1) else 0
        out.append(TypedQuantity(dec, "percent", decimals, 0, m.group(0)))

    # Pure dimensionless numbers / ratios (excluding 4-digit calendar years 1990-2035)
    for m in _PURE_NUM_RE.finditer(cleaned):
        raw_num = m.group(1).replace(",", "")
        dec = _parse_decimal(raw_num)
        if dec is None:
            continue
        if not m.group(2) and "." not in raw_num and Decimal(1990) <= dec <= Decimal(2035):
            continue
        decimals = len(raw_num.split(".")[1]) if "." in raw_num else 0
        out.append(TypedQuantity(dec, "ratio", decimals, 0, m.group(0)))

    return out


def _amounts_match(pred: TypedQuantity, gold: TypedQuantity) -> tuple[bool, bool]:
    """Return (matched, is_exact_not_rounding) comparing two monetary amounts."""
    if pred.value == gold.value:
        return True, True
    # Compare at gold's displayed scale (e.g. $2.5bn -> 1e9, $1616.00 in millions -> 1e6)
    g_exp = gold.scale_exp or pred.scale_exp
    pred_s = pred.value.scaleb(-g_exp)
    gold_s = gold.value.scaleb(-g_exp)
    if pred_s == gold_s:
        return True, True
    # Check standard financial rounding to gold's displayed precision (e.g. 5466.312 -> 5466.00; 4.625 -> 4.60; 2.544 -> 2.5)
    if gold.decimals == 0 or gold_s == gold_s.to_integral_value():
        if pred_s.quantize(Decimal("1"), rounding=ROUND_HALF_UP) == gold_s.quantize(Decimal("1"), rounding=ROUND_HALF_UP):
            return True, False
    if gold.decimals == 2 and f"{gold_s:.2f}".endswith("0"):
        if pred_s.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) == gold_s.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP):
            return True, False
    q = Decimal(1).scaleb(-gold.decimals)
    if pred_s.quantize(q, rounding=ROUND_HALF_UP) == gold_s.quantize(q, rounding=ROUND_HALF_UP):
        return True, False
    if gold_s != 0 and abs(pred_s - gold_s) / abs(gold_s) <= Decimal("0.005"):
        return True, False
    return False, False


def _polarity(text: str) -> str | None:
    low = text.strip().casefold()
    if re.search(r"\bnegative\b", low) and re.search(r"\b(?:0|zero)\b", low):
        return "negative_or_zero"
    if re.match(r"^(?:yes\b|positive\b)", low):
        return "yes"
    if re.match(r"^(?:no\b|none\b|there are none\b)", low):
        return "no"
    if re.search(r"\b(?:flat|unchanged|0\s*%|zero)\b", low) and not re.search(r"\b(?:increased|decreased)\s+by\s+[1-9]", low):
        return "zero_or_flat"
    if re.search(r"\b(?:grew|growth was\s+[+]?\d|positive year over year|increased|improved|expanded)\b", low):
        return "yes"
    if re.search(r"\b(?:decreased|declined|deteriorated|contracted|growth was\s+-\d)\b", low):
        return "no"
    return None


def _content_tokens(text: str) -> set[str]:
    clean = re.sub(r"\[Source\s+\d+\]", " ", text, flags=re.I)
    return {
        tok for tok in re.findall(r"[a-z0-9]+", clean.casefold())
        if len(tok) >= 3 and tok not in _STOPWORDS and not (tok.isdigit() and 1990 <= int(tok) <= 2035)
    }


def _check_securities_list_match(answer: str, gold: str) -> bool:
    """Verify complete match of listed debt securities (coupon %, maturity year, exchange symbols)."""
    coupons = set(re.findall(r"\d+\.\d+%", gold))
    years = set(re.findall(r"\bdue\s+(20\d{2})\b", gold, re.I))
    symbols = set(re.findall(r"\b[A-Z]{2,5}\d{2}\b", gold))
    if not (coupons and years):
        return False
    return coupons <= set(re.findall(r"\d+\.\d+%", answer)) and years <= set(re.findall(r"\bdue\s+(20\d{2})\b", answer, re.I)) and (
        not symbols or symbols <= set(re.findall(r"\b[A-Z]{2,5}\d{2}\b", answer))
    )


def _check_numeric_match_v2(
    *,
    answer: str,
    gold: str,
    requested_scale: str | None,
) -> tuple[str, str] | None:
    """Return (verdict, detail) if gold has a primary scoreable numeric/ratio/pp target, else None."""
    gold_items = extract_typed_quantities(gold, default_scale=requested_scale)
    if not gold_items:
        return None
    # Skip multi-item securities lists (handled by securities list matcher)
    if len(re.findall(r"\d+\.\d+%\s+Notes\s+due", gold, re.I)) >= 2:
        return None

    pred_lines = [line.strip() for line in answer.splitlines() if line.strip()]
    final_line = pred_lines[-1] if pred_lines else ""
    pred_final = extract_typed_quantities(final_line, default_scale=requested_scale)
    pred_all = extract_typed_quantities(answer, default_scale=requested_scale)

    # Prioritize explicit money/pp/percent over bare ratio numbers in gold
    for kind in ("pp", "amount", "percent", "ratio"):
        g_kind = [q for q in gold_items if q.kind == kind]
        if not g_kind:
            continue
        # Only use bare "ratio" when gold has NO money/pp/percent AND is a short numeric/ratio reference
        if kind == "ratio" and (any(q.kind in {"amount", "percent", "pp"} for q in gold_items) or len(gold.split()) > 6):
            continue
        target = g_kind[0]
        candidates = [q for q in pred_final if q.kind == kind] or [q for q in pred_all if q.kind == kind]
        # Margin deltas in gold often write "by 0.8%" while candidate reports "0.8 pp" or "80 bps"
        if kind == "percent" and re.search(r"\bby\s+" + re.escape(target.raw), gold, re.I):
            pp_cands = [q for q in pred_final if q.kind == "pp"] or [q for q in pred_all if q.kind == "pp"]
            if pp_cands:
                q_tol = Decimal(1).scaleb(-target.decimals)
                for cand in pp_cands:
                    if abs(cand.value).quantize(q_tol, rounding=ROUND_HALF_UP) == abs(target.value).quantize(q_tol, rounding=ROUND_HALF_UP):
                        return ("grounded_exact", f"margin_delta_pp:{cand.raw}~={target.raw}")
        # Allow pure-ratio gold like "77.78" with requested_scale="million" to compare against pred "amount" too!
        if not candidates and kind == "ratio" and requested_scale:
            scale_exp = _SCALE_MAP.get(requested_scale.casefold(), 0)
            target_as_amt = TypedQuantity(target.value.scaleb(scale_exp), "amount", target.decimals, scale_exp, target.raw)
            amt_cands = [q for q in pred_final if q.kind == "amount"] or [q for q in pred_all if q.kind == "amount"]
            for cand in amt_cands:
                ok, exact = _amounts_match(cand, target_as_amt)
                if ok:
                    return ("grounded_exact" if exact else "grounded_rounding_or_format_equivalent", f"amount_match:{cand.raw}~={target.raw}")
            if amt_cands:
                return ("numeric_mismatch", f"pred={amt_cands[0].raw} vs gold={target.raw}")
        if not candidates:
            return ("numeric_mismatch", f"missing_{kind}_for_gold={target.raw}")

        for cand in candidates:
            if kind == "amount":
                ok, exact = _amounts_match(cand, target)
                if ok:
                    # Also enforce Yes/No polarity agreement if gold explicitly opens with Yes/No
                    g_pol = _polarity(gold)
                    p_pol = _polarity(final_line) or _polarity(answer)
                    if g_pol in {"yes", "no"} and p_pol in {"yes", "no"} and g_pol != p_pol:
                        return ("polarity_mismatch", f"pred_pol={p_pol} vs gold_pol={g_pol}")
                    return ("grounded_exact" if exact else "grounded_rounding_or_format_equivalent", f"amount_match:{cand.raw}~={target.raw}")
            elif kind in {"percent", "pp", "ratio"}:
                q = Decimal(1).scaleb(-target.decimals)
                if cand.value == target.value:
                    return ("grounded_exact", f"{kind}_exact:{cand.raw}=={target.raw}")
                if cand.value.quantize(q, rounding=ROUND_HALF_UP) == target.value.quantize(q, rounding=ROUND_HALF_UP):
                    return ("grounded_rounding_or_format_equivalent", f"{kind}_rounded:{cand.raw}~={target.raw}")
        return ("numeric_mismatch", f"pred={candidates[0].raw} vs gold={target.raw}")
    return None


def _check_qualitative_rubric_v2(*, answer: str, gold: str) -> tuple[str, str]:
    """Deterministic qualitative equivalence check (securities list, polarity + content recall)."""
    if _check_securities_list_match(answer, gold):
        return "grounded_qualitative_verified", "securities_list_exact_match"

    # Match "not applicable / not reported / not a useful metric" qualitative disclosures
    if re.search(r"\b(?:not\s+(?:applicable|useful|reported|disclosed|measured)|does\s+not\s+report)\b", gold, re.I):
        if re.search(r"\b(?:not\s+(?:applicable|useful|reported|disclosed|measured)|does\s+not\s+report)\b", answer, re.I):
            return "grounded_qualitative_verified", "metric_not_applicable_match"

    g_clean = re.sub(r"\s+", " ", gold.strip().casefold()).rstrip(".")
    a_clean = re.sub(r"\[source\s+\d+\]", "", answer.casefold())
    a_clean = re.sub(r"\s+", " ", a_clean).strip(" *.")
    if g_clean == a_clean or (len(g_clean) >= 12 and g_clean in a_clean):
        return "grounded_qualitative_verified", "exact_text_match"

    g_pol = _polarity(gold)
    a_pol = _polarity(answer)

    # Handle explicit "negative EBIT -> coverage ratio is zero" / "real growth was flat (0%)"
    if g_pol in {"zero_or_flat", "negative_or_zero"}:
        if a_pol == g_pol or (g_pol == "zero_or_flat" and re.search(r"\b(?:0\s*%|flat|unchanged)\b", a_clean)) or (
            g_pol == "negative_or_zero" and re.search(r"\bnegative\b", a_clean) and re.search(r"\b(?:0|zero)\b", a_clean)
        ):
            return "grounded_qualitative_verified", f"polarity_match:{g_pol}"
        return "qualitative_mismatch", f"expected_{g_pol}_got_{a_pol}"

    if g_pol in {"yes", "no"} and a_pol in {"yes", "no"} and g_pol != a_pol:
        return "polarity_mismatch", f"pred_pol={a_pol} vs gold_pol={g_pol}"

    g_toks = _content_tokens(gold)
    a_toks = _content_tokens(answer)
    if not g_toks:
        return ("grounded_qualitative_verified", "polarity_only_match") if (g_pol and g_pol == a_pol) else ("unjudged_qualitative", "no_content_tokens")

    # Normalize light stem/plural variants ("operations" ~ "operating", "packaging" ~ "packaging", "rest of the world" ~ "rest of world")
    def _stem(t: str) -> str:
        for suf in ("ations", "ating", "ation", "ing", "ies", "es", "ed", "s"):
            if len(t) > len(suf) + 3 and t.endswith(suf):
                return t[:-len(suf)]
        return t

    a_stems = {_stem(t) for t in a_toks} | a_toks
    matched = [t for t in g_toks if t in a_stems or _stem(t) in a_stems]
    recall = len(matched) / len(g_toks)

    if g_pol in {"yes", "no"} and g_pol == a_pol and recall >= 0.45:
        return "grounded_qualitative_verified", f"polarity_and_terms_recall={recall:.2f}"
    if recall >= 0.65:
        return "grounded_qualitative_verified", f"content_terms_recall={recall:.2f}"
    return "qualitative_mismatch", f"low_content_recall={recall:.2f}"


def _run_blind_llm_judge(
    *,
    question: str,
    answer: str,
    gold: str,
    llm_judge_fn: LLMJudgeFn,
) -> dict[str, Any]:
    system_prompt = (
        "You are an independent financial audit judge. Compare a candidate answer against a reference answer "
        "for factual and financial equivalence. Respond strictly in JSON: "
        '{"verdict": "EQUIVALENT" | "DISAGREE" | "GOLD_LABEL_DEFECT", "reason": "<short technical reason>"}. '
        "Mark GOLD_LABEL_DEFECT only when the candidate explicitly shows exact cited source arithmetic proving the reference answer has a math error."
    )
    user_prompt = json.dumps({"question": question, "reference_answer": gold, "candidate_answer": answer}, ensure_ascii=False)
    prompt_sha = hashlib.sha256((system_prompt + "\n" + user_prompt).encode("utf-8")).hexdigest()[:16]
    try:
        raw = llm_judge_fn(system_prompt, user_prompt)
        m = re.search(r"\{[\s\S]*\}", raw or "")
        parsed = json.loads(m.group(0)) if m else {}
        verdict = str(parsed.get("verdict") or "ERROR").upper()
        if verdict not in {"EQUIVALENT", "DISAGREE", "GOLD_LABEL_DEFECT"}:
            verdict = "ERROR"
        return {
            "verdict": verdict,
            "reason": str(parsed.get("reason") or "")[:240],
            "model_id": getattr(llm_judge_fn, "model_id", "custom_judge"),
            "prompt_sha256": prompt_sha,
        }
    except Exception as exc:
        return {"verdict": "ERROR", "reason": f"judge_error:{type(exc).__name__}", "prompt_sha256": prompt_sha}


def judge_grounded_v2(
    label: Mapping[str, Any],
    result: Mapping[str, Any],
    *,
    requested_scale: str | None = None,
    reopenable_locations: list[dict[str, Any]] | None = None,
    llm_judge_fn: LLMJudgeFn | None = None,
) -> dict[str, Any]:
    """Evaluate one prediction with mandatory provenance gating + V2 numeric/rounding/qualitative scoring."""
    status = str(result.get("status") or "ABSTAIN")
    if status not in {"VERIFIED", "PARTIAL"}:
        return {"verdict": "withheld", "passed": False, "detail": f"status={status}", "provenance_ok": False}

    cited = claim_linked_zero_based_pages(dict(result))
    expected_pages = {(e["doc_name"], e["evidence_page_num"]) for e in label.get("evidence", ())}
    if not cited:
        return {"verdict": "unsupported_source", "passed": False, "detail": "no_claim_linked_sources", "provenance_ok": False}
    if expected_pages and not (expected_pages <= cited):
        return {"verdict": "review_alternate_page", "passed": False, "detail": "expected_page_not_cited", "provenance_ok": False}
    if reopenable_locations is not None:
        if not reopenable_locations or not all(loc.get("printed_value_or_span_found") for loc in reopenable_locations):
            return {"verdict": "unlocated_source", "passed": False, "detail": "source_span_not_reopenable", "provenance_ok": False}

    answer = str(result.get("answer") or "")
    gold = str(label.get("answer") or "")
    question = str(label.get("question") or "")

    num_res = _check_numeric_match_v2(answer=answer, gold=gold, requested_scale=requested_scale)
    if num_res is not None:
        verdict, detail = num_res
    else:
        verdict, detail = _check_qualitative_rubric_v2(answer=answer, gold=gold)

    # Check explicit source-backed gold arithmetic defect or blind LLM judge cross-check on qualitative answers
    judge_info: dict[str, Any] | None = None
    if llm_judge_fn is not None and verdict in {"numeric_mismatch", "qualitative_mismatch", "grounded_qualitative_verified"}:
        judge_info = _run_blind_llm_judge(question=question, answer=answer, gold=gold, llm_judge_fn=llm_judge_fn)
        if verdict == "numeric_mismatch" and judge_info.get("verdict") == "GOLD_LABEL_DEFECT":
            verdict = "gold_label_defect_disclosed"
            detail = f"llm_judge_confirmed_gold_defect:{judge_info.get('reason','')}"
        elif verdict == "qualitative_mismatch" and judge_info.get("verdict") == "EQUIVALENT":
            verdict = "grounded_qualitative_verified"
            detail = f"blind_llm_judge_verified:{judge_info.get('reason','')[:120]}"

    passed = verdict in {
        "grounded_exact",
        "grounded_rounding_or_format_equivalent",
        "grounded_qualitative_verified",
    }
    return {
        "verdict": verdict,
        "passed": passed,
        "detail": detail,
        "provenance_ok": True,
        "llm_judge": judge_info,
    }
