"""Validated score-file comparison separating retrieved, returned, and claim-linked evidence."""

from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from pathlib import Path
from typing import Any


_DECIMAL_PLACES_RE = re.compile(
    r"\bround(?:ed)?\s+(?:your\s+answer\s+)?to\s+(?P<n>one|two|three|four|zero|\d+)\s+decimal\s+places?\b",
    re.I,
)
_WORD_TO_INT = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4}
_PERCENT_RE = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s*%")
_MONEY_RE = re.compile(
    r"(?:USD|\$)\s*(-?\d[\d,]*(?:\.\d+)?)\s*(thousand|million|billion)?\b",
    re.I,
)
_SCALE_EXP = {"": 0, "unit": 0, "thousand": 3, "million": 6, "billion": 9}


def requested_decimal_places(question: str) -> int | None:
    match = _DECIMAL_PLACES_RE.search(question)
    if match is None:
        return None
    raw = match.group("n").casefold()
    return _WORD_TO_INT.get(raw) if raw in _WORD_TO_INT else int(raw)


def _final_statement(answer: str) -> str:
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _parse_typed_number(text: str, *, default_scale: str | None = None) -> tuple[Decimal, str, int] | None:
    """Return (base_decimal, kind, displayed_decimals) from a statement or gold label."""
    pct = _PERCENT_RE.search(text)
    if pct:
        raw = pct.group(1).replace(",", "")
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        try:
            return Decimal(raw), "percent", decimals
        except DecimalException:
            return None
    money = _MONEY_RE.search(text)
    if money:
        raw = money.group(1).replace(",", "")
        scale = (money.group(2) or default_scale or "unit").casefold()
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        try:
            val = Decimal(raw).scaleb(_SCALE_EXP.get(scale, 0))
            return val, "amount", decimals
        except DecimalException:
            return None
    # Fallback for gold labels like "-$1561M" or "$1577.00"
    compact = re.search(r"(-?)\s*\$\s*(-?\d[\d,]*(?:\.\d+)?)\s*([KMB])?\b", text, re.I)
    if compact:
        sign = "-" if (compact.group(1) == "-" or compact.group(2).startswith("-")) else ""
        digits = compact.group(2).lstrip("-").replace(",", "")
        suffix = (compact.group(3) or "").upper()
        scale = {"K": "thousand", "M": "million", "B": "billion"}.get(suffix, default_scale or "unit")
        decimals = len(digits.split(".")[1]) if "." in digits else 0
        try:
            return Decimal(sign + digits).scaleb(_SCALE_EXP[scale]), "amount", decimals
        except DecimalException:
            return None
    return None


def evaluate_final_result_and_format(
    *,
    question: str,
    answer: str,
    gold_answer: str,
    requested_scale: str | None = None,
) -> dict[str, Any]:
    """Check typed final-result numeric agreement and requested-format adherence separately."""
    req_decimals = requested_decimal_places(question)
    final_line = _final_statement(answer)
    gold_parsed = _parse_typed_number(gold_answer, default_scale=requested_scale)
    if gold_parsed is None or not final_line:
        return {
            "typed_scored": False,
            "typed_final_result_exact": None,
            "requested_decimal_places": req_decimals,
            "observed_decimal_places": None,
            "requested_format_adherent": None,
        }
    pred_parsed = _parse_typed_number(final_line, default_scale=None)
    if pred_parsed is None:
        return {
            "typed_scored": True,
            "typed_final_result_exact": False,
            "requested_decimal_places": req_decimals,
            "observed_decimal_places": None,
            "requested_format_adherent": False if req_decimals is not None else None,
        }
    pred_val, pred_kind, pred_dec = pred_parsed
    gold_val, gold_kind, gold_dec = gold_parsed
    if pred_kind != gold_kind:
        return {
            "typed_scored": True,
            "typed_final_result_exact": False,
            "requested_decimal_places": req_decimals,
            "observed_decimal_places": pred_dec,
            "requested_format_adherent": False,
        }
    if pred_kind == "percent":
        compare_places = req_decimals if req_decimals is not None else gold_dec
        quantum = Decimal(1).scaleb(-compare_places)
        numeric_match = pred_val.quantize(quantum, rounding=ROUND_HALF_UP) == gold_val.quantize(
            quantum, rounding=ROUND_HALF_UP,
        )
        format_ok = (pred_dec == req_decimals) if req_decimals is not None else True
    else:
        scale_exp = _SCALE_EXP.get(requested_scale or "unit", 0)
        pred_scaled = pred_val.scaleb(-scale_exp)
        gold_scaled = gold_val.scaleb(-scale_exp)
        # Allow rounding to the gold label's displayed decimal precision (e.g. $4.60 vs 4.625B -> 1 decimal).
        if gold_dec == 2 and str(gold_scaled).endswith("0"):
            tol = Decimal("0.05")
        elif gold_dec == 0 or gold_scaled == gold_scaled.to_integral_value():
            tol = Decimal("0.5")
        else:
            tol = Decimal("0.05")
        numeric_match = abs(pred_scaled - gold_scaled) <= tol
        scale_ok = (requested_scale is None) or (requested_scale in final_line.casefold())
        dec_ok = (pred_dec == req_decimals) if req_decimals is not None else True
        format_ok = scale_ok and dec_ok
    return {
        "typed_scored": True,
        "typed_final_result_exact": bool(numeric_match),
        "requested_decimal_places": req_decimals,
        "observed_decimal_places": pred_dec,
        "requested_format_adherent": bool(format_ok),
    }


def claim_linked_zero_based_pages(result: dict[str, Any]) -> set[tuple[str, int]]:
    """Return zero-based (document, page) pairs only for sources linked to SUPPORTED claims."""
    sources_by_id = {
        source["id"]: source
        for source in result.get("sources", [])
        if isinstance(source, dict) and isinstance(source.get("id"), str)
    }
    linked_ids: set[str] = set()
    verification = result.get("verification") or {}
    for claim in verification.get("claims", []):
        if claim.get("status") == "SUPPORTED":
            linked_ids.update(
                sid for sid in claim.get("source_ids", []) if isinstance(sid, str)
            )
    pages: set[tuple[str, int]] = set()
    for sid in linked_ids:
        src = sources_by_id.get(sid)
        if src is None:
            continue
        doc = src.get("document")
        page = src.get("page")
        if isinstance(doc, str) and doc and isinstance(page, int) and not isinstance(page, bool) and page >= 1:
            pages.add((doc, page - 1))
    return pages


def load_validated_score(score_path: Path) -> dict[str, Any]:
    """Load a versioned score-public receipt and require all mandatory comparison fields."""
    data = json.loads(score_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Score file must be a JSON object: {score_path}")
    for required in ("schema", "prediction_sha256", "prediction_manifest", "groups", "cases"):
        if required not in data:
            raise ValueError(f"Missing required score field '{required}' in {score_path}")
    groups = data["groups"]
    if "overall" not in groups or not isinstance(groups["overall"], dict):
        raise ValueError(f"Score file missing required 'groups.overall' aggregate: {score_path}")
    overall = groups["overall"]
    for field in ("case_count", "status_counts", "all_gold_evidence_pages_present", "route_eligible_count", "retriever_invoked_count"):
        if field not in overall or overall[field] is None:
            raise ValueError(f"Score file missing required overall field '{field}': {score_path}")
    return data


def _load_predictions(pred_path: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    manifest: dict[str, Any] | None = None
    preds: dict[str, dict[str, Any]] = {}
    with pred_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            if manifest is None and row.get("type") == "manifest":
                manifest = row
            elif row.get("type") == "prediction":
                preds[row["case_id"]] = row
    if manifest is None:
        raise ValueError(f"Prediction file missing manifest header: {pred_path}")
    return manifest, preds


def _load_timings(timing_path: Path | None) -> dict[str, dict[str, Any]]:
    if timing_path is None or not timing_path.is_file():
        return {}
    out: dict[str, dict[str, Any]] = {}
    with timing_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("type") == "timing":
                out[row["case_id"]] = row
    return out


def fixed_slot_operand_coverage(
    preds: dict[str, dict[str, Any]],
    *,
    fixed_slots: dict[str, list[str]],
) -> dict[str, Any]:
    """Measure operand coverage over a fixed, invariant (case_id -> required slot keys) map."""
    total_slots = 0
    covered_slots = 0
    for cid, expected in sorted(fixed_slots.items()):
        row = preds.get(cid)
        ans = (row or {}).get("answer") or {}
        found_keys: set[str] = set()
        for src in ans.get("sources", []):
            if isinstance(src, dict):
                metric = src.get("metric") or src.get("label") or src.get("id")
                if isinstance(metric, str) and metric:
                    found_keys.add(metric.casefold())
        # Also honor explicit verification claims when sources carry metric identifiers.
        ver = ans.get("verification") or {}
        for claim in ver.get("claims", []):
            if claim.get("status") == "SUPPORTED":
                text = str(claim.get("text") or "").casefold()
                for slot in expected:
                    if slot.casefold() in text:
                        found_keys.add(slot.casefold())
        for slot in expected:
            total_slots += 1
            if slot.casefold() in found_keys:
                covered_slots += 1
    return {
        "numerator": covered_slots,
        "denominator": total_slots,
        "rate": round(covered_slots / total_slots, 4) if total_slots else None,
    }


def compare_versioned_runs(
    *,
    baseline_score_path: Path,
    baseline_pred_path: Path,
    challenger_score_path: Path,
    challenger_pred_path: Path,
    labels_path: Path,
    baseline_timing_path: Path | None = None,
    challenger_timing_path: Path | None = None,
) -> dict[str, Any]:
    """Compare two versioned runs directly from validated score & prediction files."""
    from src.decision.requirement_extractor import EvidenceRequirementExtractor

    base_score = load_validated_score(baseline_score_path)
    chal_score = load_validated_score(challenger_score_path)
    base_manifest, base_preds = _load_predictions(baseline_pred_path)
    chal_manifest, chal_preds = _load_predictions(challenger_pred_path)
    if base_preds.keys() != chal_preds.keys():
        raise ValueError("Compared runs do not cover the same case_id set")
    labels = json.loads(labels_path.read_text(encoding="utf-8"))
    base_timings = _load_timings(baseline_timing_path)
    chal_timings = _load_timings(challenger_timing_path)
    extractor = EvidenceRequirementExtractor()

    def summarize(score_doc: dict[str, Any], manifest: dict[str, Any], preds: dict[str, dict[str, Any]], timings: dict[str, dict[str, Any]]) -> dict[str, Any]:
        overall = score_doc["groups"]["overall"]
        claim_linked_complete = 0
        retrieved_union_complete = 0
        typed_exact = 0
        typed_total = 0
        format_adherent = 0
        format_total = 0
        format_misses: list[dict[str, Any]] = []
        provider_calls_total = 0
        llm_calls_total = 0
        for cid, row in sorted(preds.items()):
            ans = row["answer"]
            provider_usage = row.get("provider_usage") or {}
            provider_calls_total += int(provider_usage.get("attempted_calls", 0))
            llm_calls_total += int((ans.get("usage") or {}).get("llm_calls", 0))
            gold_pages = {
                (ev["doc_name"], int(ev["evidence_page_num"]))
                for ev in labels[cid].get("evidence", [])
                if ev.get("doc_name") and ev.get("evidence_page_num") is not None
            }
            linked = claim_linked_zero_based_pages(ans)
            if gold_pages and gold_pages.issubset(linked):
                claim_linked_complete += 1
            t_row = timings.get(cid, {})
            ret_calls = [c for c in t_row.get("retriever_calls", []) if c.get("method") == "retrieve"]
            if ret_calls:
                union_top10 = {
                    (cand.get("document_id"), cand.get("page_number"))
                    for c in ret_calls
                    for cand in c.get("candidates", [])[:10]
                }
                if gold_pages and gold_pages.issubset(union_top10):
                    retrieved_union_complete += 1
            if ans.get("status") == "VERIFIED":
                req = extractor.extract(row["question"])
                ev = evaluate_final_result_and_format(
                    question=row["question"],
                    answer=ans.get("answer", ""),
                    gold_answer=labels[cid].get("answer", ""),
                    requested_scale=req.requested_scale,
                )
                if ev["typed_scored"]:
                    typed_total += 1
                    if ev["typed_final_result_exact"]:
                        typed_exact += 1
                if ev["requested_format_adherent"] is not None:
                    format_total += 1
                    if ev["requested_format_adherent"]:
                        format_adherent += 1
                    else:
                        format_misses.append({
                            "case_id": cid,
                            "gold": labels[cid].get("answer"),
                            "final_statement": _final_statement(ans.get("answer", "")),
                            "requested_decimal_places": ev["requested_decimal_places"],
                            "observed_decimal_places": ev["observed_decimal_places"],
                        })
        writer_model_id = manifest.get("answer_model_id") or manifest.get("model_id")
        provider_enabled = manifest.get("provider_limits") is not None
        return {
            "score_sha256": f"sha256:{hashlib.sha256(json.dumps(score_doc, sort_keys=True).encode('utf-8')).hexdigest()}",
            "prediction_sha256": score_doc["prediction_sha256"],
            "answer_model_id": writer_model_id,
            "translation_model_id": manifest.get("translation_model_id"),
            "provider_enabled": provider_enabled,
            "provider_calls_total": provider_calls_total,
            "llm_calls_total": llm_calls_total,
            "case_count": overall["case_count"],
            "status_counts": overall["status_counts"],
            "route_eligible_count": overall["route_eligible_count"],
            "retriever_invoked_count": overall["retriever_invoked_count"],
            "returned_sources_all_gold_pages": overall["all_gold_evidence_pages_present"],
            "claim_linked_sources_all_gold_pages": claim_linked_complete,
            "retrieved_pages_top10_union_complete": retrieved_union_complete,
            "typed_final_result_exact_on_verified": {"numerator": typed_exact, "denominator": typed_total},
            "requested_format_adherent_on_verified": {"numerator": format_adherent, "denominator": format_total},
            "format_misses": format_misses,
        }

    base_summary = summarize(base_score, base_manifest, base_preds, base_timings)
    chal_summary = summarize(chal_score, chal_manifest, chal_preds, chal_timings)
    writer_matched = (
        base_summary["answer_model_id"] == chal_summary["answer_model_id"]
        and base_summary["translation_model_id"] == chal_summary["translation_model_id"]
        and base_summary["provider_enabled"] == chal_summary["provider_enabled"]
        and (base_summary["llm_calls_total"] == 0) == (chal_summary["llm_calls_total"] == 0)
    )
    return {
        "schema": "filingscope-validated-run-comparison-v1",
        "writer_settings_matched": writer_matched,
        "writer_mismatch_note": (
            None
            if writer_matched
            else (
                f"Baseline answer_model_id={base_summary['answer_model_id']} "
                f"(provider_enabled={base_summary['provider_enabled']}, llm_calls={base_summary['llm_calls_total']}) "
                f"vs challenger answer_model_id={chal_summary['answer_model_id']} "
                f"(provider_enabled={chal_summary['provider_enabled']}, llm_calls={chal_summary['llm_calls_total']})."
            )
        ),
        "baseline": base_summary,
        "challenger": chal_summary,
    }
