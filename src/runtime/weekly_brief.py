"""M8.4 Evidence-linked weekly briefing with analyst edits, financial claim recheck, reviewer approval, RBAC, and XLSX/print export."""

from __future__ import annotations

import hashlib
import html
import io
import json
import re
import threading
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from src.ingestion.sec_corpus import SourceCache
from src.retrieval.canonical_json import canonical_json_bytes
from src.runtime.live_sec_planner import compute_evidence_fingerprint, compute_rendered_digest, extract_metrics_from_question
from src.runtime.peer_grid_export import export_peer_grid_xlsx


_USD_MILLION_CLAIM_RE = re.compile(r"USD\s*(-?\d[\d,]*(?:\.\d+)?)\s*million", re.I)
_PCT_CLAIM_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)%")
_BP_CLAIM_RE = re.compile(r"([+-]?\d[\d,]*(?:\.\d+)?)\s*(?:bp|bps|basis\s+points?)\b", re.I)
_PP_CLAIM_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*(?:pp|percentage\s+points?)\b", re.I)
_PERIOD_IN_TEXT_RE = re.compile(r"\b(Q[1-4]\s+(?:YTD\s+)?FY(?:19|20)\d{2}|FY(?:19|20)\d{2})\b", re.I)


def _dec_equal(a: str, b: str, *, tol: Decimal = Decimal("0.01")) -> bool:
    try:
        return abs(Decimal(a.replace(",", "").lstrip("+")) - Decimal(b.replace(",", "").lstrip("+"))) <= tol
    except InvalidOperation:
        return False


def _collect_resolvable_evidence_ids(
    grid: dict[str, Any],
    alerts: list[dict[str, Any]],
    explanations: list[dict[str, Any]],
) -> set[str]:
    valid: set[str] = set()
    for s in grid.get("sources") or []:
        if s.get("id"):
            valid.add(str(s["id"]))
        if s.get("accession"):
            valid.add(str(s["accession"]))
    for c in grid.get("cells") or []:
        if c.get("cell_id"):
            valid.add(str(c["cell_id"]))
        for acc in c.get("operand_accessions") or []:
            valid.add(str(acc))
    for a in alerts:
        if a.get("alert_id"):
            valid.add(str(a["alert_id"]))
        if a.get("source_accession"):
            valid.add(str(a["source_accession"]))
    for exp in explanations:
        if exp.get("issuer") and exp.get("metric_id"):
            valid.add(f"calc:{exp['issuer']}:{exp['metric_id']}")
        for p in exp.get("selected_passages") or []:
            if p.get("accession"):
                valid.add(str(p["accession"]))
            if p.get("passage_id"):
                valid.add(str(p["passage_id"]))
        for d in exp.get("drivers") or []:
            if d.get("accession"):
                valid.add(str(d["accession"]))
            if d.get("locator"):
                valid.add(str(d["locator"]))
            if d.get("unit_id"):
                valid.add(str(d["unit_id"]))
        primary = exp.get("primary_evidence") or {}
        if primary.get("unit_id"):
            valid.add(str(primary["unit_id"]))
    return valid


def _detect_entities_in_text(text: str, known_entities: list[tuple[str, str, str]]) -> set[str]:
    """Return canonical entity keys (CIK or ticker) mentioned in sentence text."""
    low = text.casefold()
    matched: set[str] = set()
    for key, ticker, company in known_entities:
        if ticker and re.search(rf"\b{re.escape(ticker.casefold())}\b", low):
            matched.add(key)
        elif company:
            # Match full company name or primary first token (e.g. "Cisco", "PepsiCo")
            first_word = re.split(r"[\s,]+", company.strip())[0].casefold()
            if company.casefold() in low or (len(first_word) >= 4 and re.search(rf"\b{re.escape(first_word)}\b", low)):
                matched.add(key)
    return matched


def recheck_edited_sentences(
    sentences: list[dict[str, Any]],
    *,
    grid: dict[str, Any],
    explanations: list[dict[str, Any]],
    alerts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """M11.3: Bind every edited financial claim (USD, %, pp, bp) to its own entity, period, metric, unit, and evidence IDs."""
    alerts_list = alerts or []
    valid_ev_ids = _collect_resolvable_evidence_ids(grid, alerts_list, explanations)
    verified_cells = [c for c in (grid.get("cells") or []) if c.get("status") == "verified"]

    # Build known entity lookup: (canonical_entity_key, ticker, company_name)
    known_entities: list[tuple[str, str, str]] = []
    seen_ent: set[str] = set()
    for c in verified_cells:
        ekey = str(c.get("cik") or c.get("ticker") or c.get("issuer_query") or "")
        if ekey and ekey not in seen_ent:
            seen_ent.add(ekey)
            known_entities.append((ekey, str(c.get("ticker") or ""), str(c.get("company") or "")))
    for exp in explanations:
        ekey = str(exp.get("cik") or exp.get("issuer") or "")
        if ekey and ekey not in seen_ent:
            seen_ent.add(ekey)
            known_entities.append((ekey, str(exp.get("issuer") or ""), str(exp.get("company") or exp.get("issuer") or "")))

    issues: list[dict[str, Any]] = []

    for s in sentences:
        sid = str(s.get("sentence_id") or "")
        txt = str(s.get("text") or "")
        links = [str(x) for x in (s.get("evidence_links") or []) if str(x).strip()]
        claim = s.get("claim") if isinstance(s.get("claim"), dict) else {}

        has_numeric = bool(
            _USD_MILLION_CLAIM_RE.search(txt)
            or _PCT_CLAIM_RE.search(txt)
            or _BP_CLAIM_RE.search(txt)
            or _PP_CLAIM_RE.search(txt)
        )

        # 1. Resolvable evidence link check
        if has_numeric and not links:
            issues.append({
                "sentence_id": sid,
                "reason": "missing_evidence_link",
                "detail": "Financial sentence has no linked source or calculation ID.",
            })
        unresolved = [lk for lk in links if lk not in valid_ev_ids]
        if unresolved:
            issues.append({
                "sentence_id": sid,
                "reason": "unresolved_evidence_link",
                "detail": f"Evidence IDs do not resolve in pinned brief: {unresolved}",
            })
        comparison_periods: set[str] = set()
        if claim.get("segment") is not None and s.get("section") == "management_explanations":
            scoped = [
                exp for exp in explanations
                if exp.get("schema") == "filingscope-margin-bridge-v1"
                and exp.get("cik") == claim.get("cik")
                and exp.get("issuer") == claim.get("ticker")
                and exp.get("metric_id") == claim.get("metric_id")
                and exp.get("current_period") == claim.get("period")
                and exp.get("segment_scope") == claim.get("segment")
                and exp.get("net_change_bp") == claim.get("net_change_bp")
            ]
            comparison_periods.update(str(exp.get("prior_period") or "").upper() for exp in scoped)
            # The bridge wording is derived from several separately verified assertions.
            # Editing it as prose can reverse an individual driver with every number unchanged.
            normalized = " ".join(txt.split()).strip(".")
            if not any(
                normalized in {" ".join(str(exp.get(key) or "").split()).strip(".")
                               for key in ("summary", "summary_en", "summary_vi")}
                for exp in scoped
            ):
                issues.append({
                    "sentence_id": sid,
                    "reason": "edited_margin_attribution_requires_reverification",
                    "detail": "Re-run the margin explanation to change a verified attribution.",
                })

        # 2. Entity & period scoping for this sentence
        bound_entity = str(claim.get("cik") or claim.get("ticker") or "").strip() or None
        text_entities = _detect_entities_in_text(txt, known_entities)
        if bound_entity and text_entities:
            # Resolve bound_entity ticker->cik alias before flagging mismatch
            bound_aliases = {bound_entity}
            for ekey, tkr, _comp in known_entities:
                if bound_entity in {ekey, tkr}:
                    bound_aliases.update({ekey, tkr})
            if not text_entities <= bound_aliases:
                issues.append({
                    "sentence_id": sid,
                    "reason": "entity_claim_mismatch",
                    "detail": f"Sentence mentions {sorted(text_entities)} but is bound to {bound_entity}.",
                })
        target_entities: set[str] = set()
        if text_entities:
            target_entities.update(text_entities)
        elif bound_entity:
            for ekey, tkr, _comp in known_entities:
                if bound_entity in {ekey, tkr}:
                    target_entities.add(ekey)
            if not target_entities:
                target_entities.add(bound_entity)

        text_periods = {m.group(1).upper() for m in _PERIOD_IN_TEXT_RE.finditer(txt)}
        bound_period = str(claim.get("period") or "").upper() or None
        target_periods = {bound_period} if bound_period else text_periods
        bound_metric = str(claim.get("metric_id") or "") or None
        if bound_period and text_periods and not text_periods <= {bound_period} | comparison_periods:
            issues.append({
                "sentence_id": sid, "reason": "period_claim_mismatch",
                "detail": f"Sentence periods {sorted(text_periods)} do not match {bound_period}.",
            })

        if s.get("section") == "peer_grid" and bound_metric:
            mentioned_metrics = set(extract_metrics_from_question(txt.replace("_", " ")))
            if mentioned_metrics != {bound_metric}:
                issues.append({
                    "sentence_id": sid, "reason": "metric_claim_mismatch",
                    "detail": f"Sentence must name the bound metric {bound_metric}.",
                })
            if not has_numeric:
                issues.append({
                    "sentence_id": sid, "reason": "missing_typed_claim_amount",
                    "detail": "Retain the verified amount and its display unit in the edited sentence.",
                })

        def _cell_matches_scope(cell: dict[str, Any]) -> bool:
            c_ent = str(cell.get("cik") or cell.get("ticker") or cell.get("issuer_query") or "")
            c_tkr = str(cell.get("ticker") or "")
            if target_entities and not ({c_ent, c_tkr} & target_entities):
                return False
            if target_periods and str(cell.get("fiscal_period") or "").upper() not in target_periods:
                return False
            if bound_metric and cell.get("metric_id") != bound_metric:
                return False
            cell_links = set(cell.get("source_ids") or cell.get("operand_accessions") or [])
            if cell_links and not cell_links <= set(links):
                return False
            return True

        scoped_cells = [c for c in verified_cells if _cell_matches_scope(c)]
        scoped_exps = [
            e for e in explanations
            if s.get("section") != "peer_grid"
            and (not target_entities or ({str(e.get("cik") or ""), str(e.get("issuer") or "")} & target_entities))
            and (not bound_period or str(e.get("current_period") or "").upper() == bound_period)
            and (not bound_metric or e.get("metric_id") == bound_metric)
            and (not claim.get("segment") or e.get("segment_scope") == claim["segment"])
        ]

        # Collect scoped allowed values by unit
        allowed_usd: list[str] = []
        allowed_pct: list[str] = []
        allowed_pp: list[str] = []
        allowed_bp: list[str] = []

        for c in scoped_cells:
            disp = str(c.get("display_value") or "")
            for m in _USD_MILLION_CLAIM_RE.finditer(disp):
                allowed_usd.append(m.group(1).replace(",", ""))
            for m in _PCT_CLAIM_RE.finditer(disp):
                allowed_pct.append(m.group(1))
            yoy_pp = str(c.get("yoy_margin_change_pp") or "")
            for m in _PP_CLAIM_RE.finditer(yoy_pp):
                allowed_pp.append(m.group(1))
                try:
                    allowed_bp.append(str(Decimal(m.group(1)) * Decimal(100)))
                except InvalidOperation:
                    pass
        for exp in scoped_exps:
            for fld in ("prior_margin_pct", "current_margin_pct", "start_margin_pct", "end_margin_pct"):
                if exp.get(fld) is not None:
                    allowed_pct.append(str(exp[fld]))
            if exp.get("delta_pp"):
                for m in _PP_CLAIM_RE.finditer(str(exp["delta_pp"])):
                    allowed_pp.append(m.group(1))
                    try:
                        allowed_bp.append(str(Decimal(m.group(1)) * Decimal(100)))
                    except InvalidOperation:
                        pass
            if exp.get("net_change_bp") is not None:
                allowed_bp.append(str(exp["net_change_bp"]))
            if exp.get("residual_bp") is not None:
                allowed_bp.append(str(exp["residual_bp"]))
            for drv in exp.get("drivers") or []:
                if drv.get("impact_bp") is not None:
                    allowed_bp.append(str(drv["impact_bp"]))

        # 3. Validate USD claims strictly against scoped entity/period cells
        for m in _USD_MILLION_CLAIM_RE.finditer(txt):
            num_norm = m.group(1).replace(",", "")
            if not any(_dec_equal(num_norm, a, tol=Decimal("0.01")) for a in allowed_usd):
                issues.append({
                    "sentence_id": sid,
                    "reason": "edited_financial_claim_mismatch",
                    "detail": (
                        f"Claimed USD {num_norm} million is not supported for entity={sorted(target_entities)} "
                        f"period={sorted(target_periods)}."
                    ),
                })

        # 4. Validate percentage claims strictly against scoped entity/period cells & explanations
        for m in _PCT_CLAIM_RE.finditer(txt):
            pct_norm = m.group(1)
            if not any(_dec_equal(pct_norm, a, tol=Decimal("0.01")) for a in allowed_pct):
                issues.append({
                    "sentence_id": sid,
                    "reason": "edited_financial_claim_mismatch",
                    "detail": (
                        f"Claimed {pct_norm}% is not supported for entity={sorted(target_entities)} "
                        f"period={sorted(target_periods)}."
                    ),
                })

        # 5. Validate percentage-point (pp) claims
        for m in _PP_CLAIM_RE.finditer(txt):
            pp_norm = m.group(1)
            if not any(_dec_equal(pp_norm, a, tol=Decimal("0.01")) for a in allowed_pp):
                issues.append({
                    "sentence_id": sid,
                    "reason": "unsupported_percentage_points_claim",
                    "detail": f"Claimed {pp_norm} pp is not supported for entity={sorted(target_entities)}.",
                })

        # 6. Validate basis-point (bp / basis points) claims (rejects hallucinated e.g. 700 bp!)
        for m in _BP_CLAIM_RE.finditer(txt):
            bp_norm = m.group(1).replace(",", "")
            if not any(_dec_equal(bp_norm, a, tol=Decimal(0)) for a in allowed_bp):
                issues.append({
                    "sentence_id": sid,
                    "reason": "unsupported_basis_points_claim",
                    "detail": f"Claimed {bp_norm} bp is not supported by any verified margin bridge or calculation for entity={sorted(target_entities)}.",
                })

    return {
        "passed": len(issues) == 0,
        "issue_count": len(issues),
        "issues": issues,
    }


class WeeklyBriefStore:
    """Revision-tracked weekly briefing workflow with analyst edits, claim recheck, reviewer approval, and viewer gating."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / "briefs.json"
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"schema": "filingscope-briefs-v1", "briefs": {}}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"schema": "filingscope-briefs-v1", "briefs": {}}

    def _save(self, store: dict[str, Any]) -> None:
        SourceCache._atomic_write(self.path, canonical_json_bytes(store))

    def create_draft(
        self,
        *,
        title: str,
        workspace_id: str,
        author: str,
        grid: dict[str, Any],
        alerts: list[dict[str, Any]],
        management_explanations: list[dict[str, Any]],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Generate an evidence-linked weekly briefing draft pinning one cutoff and all source snapshots."""
        ts = (now or datetime.now(UTC)).isoformat()
        sentences: list[dict[str, Any]] = []
        idx = 0

        for alert in alerts:
            idx += 1
            sentences.append({
                "sentence_id": f"s_{idx}",
                "section": "material_changes",
                "text": (
                    f"{alert.get('company') or alert.get('ticker')} ({alert.get('period')}): "
                    f"{alert.get('reason')} (previous: {alert.get('previous_value')}, "
                    f"current: {alert.get('current_value')})."
                ),
                "evidence_links": [str(alert["alert_id"]), str(alert["source_accession"])],
            })

        for cell in grid.get("cells") or []:
            if cell.get("status") == "verified":
                idx += 1
                derived_tag = " [derived]" if cell.get("derived") else ""
                sentences.append({
                    "sentence_id": f"s_{idx}",
                    "section": "peer_grid",
                    "text": (
                        f"{cell.get('company')} ({cell.get('ticker')}) {cell.get('metric_id')} for "
                        f"{cell.get('fiscal_period')} ({cell.get('period_start')}..{cell.get('period_end')}): "
                        f"{cell.get('display_value')}{derived_tag}."
                    ),
                    "evidence_links": list(cell.get("source_ids") or cell.get("operand_accessions") or []),
                    "claim": {
                        "cik": cell.get("cik"),
                        "ticker": cell.get("ticker"),
                        "entity": cell.get("company"),
                        "period": cell.get("fiscal_period"),
                        "metric_id": cell.get("metric_id"),
                        "unit": cell.get("unit"),
                        "value": cell.get("value"),
                    },
                })

        for exp in management_explanations:
            idx += 1
            primary = exp.get("primary_evidence") or {}
            links = [
                d.get("unit_id") or d["accession"] for d in exp.get("drivers") or []
                if d.get("unit_id") or d.get("accession")
            ]
            if primary.get("unit_id"):
                links.insert(0, primary["unit_id"])
            if not links:
                links = [p["accession"] for p in (exp.get("selected_passages") or []) if p.get("accession")]
            if not links:
                links = [f"calc:{exp.get('issuer')}:{exp.get('metric_id')}"]
            sentences.append({
                "sentence_id": f"s_{idx}",
                "section": "management_explanations",
                "text": str(exp.get("summary") or ""),
                "evidence_links": list(dict.fromkeys(links)),
                "claim": {
                    "cik": exp.get("cik"),
                    "ticker": exp.get("issuer"),
                    "entity": exp.get("company") or exp.get("issuer"),
                    "period": exp.get("current_period"),
                    "metric_id": exp.get("metric_id"),
                    "segment": exp.get("segment_scope"),
                    "net_change_bp": exp.get("net_change_bp"),
                },
            })

        unresolved_items: list[dict[str, Any]] = []
        for cell in grid.get("cells") or []:
            if cell.get("status") != "verified":
                unresolved_items.append({
                    "kind": "unresolved_cell",
                    "issuer": cell.get("company") or cell.get("issuer_query"),
                    "metric_id": cell.get("metric_id"),
                    "period": cell.get("fiscal_period"),
                    "status": cell.get("status"),
                    "reason": cell.get("reason"),
                })
        for exp in management_explanations:
            if not (exp.get("driver_verified") or exp.get("drivers")):
                unresolved_items.append({
                    "kind": "unverified_driver",
                    "issuer": exp.get("issuer"),
                    "metric_id": exp.get("metric_id"),
                    "reason": exp.get("driver_status"),
                })
        if grid.get("comparability_flags"):
            unresolved_items.append({
                "kind": "comparability_warning",
                "flags": list(grid["comparability_flags"]),
                "ranking_suppressed": bool(grid.get("ranking_suppressed")),
            })

        recheck = recheck_edited_sentences(
            sentences,
            grid=grid,
            explanations=management_explanations,
            alerts=alerts,
        )
        brief_id = f"brief-{hashlib.sha256(f'{workspace_id}:{title}:{ts}'.encode('utf-8')).hexdigest()[:12]}"
        rendered_text = "\n".join(s["text"] for s in sentences)
        rev_fp = compute_evidence_fingerprint(
            status="DRAFT",
            plan={
                "brief_id": brief_id, "revision": 1, "title": title, "claims": sentences,
                "explanations": [exp.get("evidence_fingerprint") for exp in management_explanations],
            },
            answer=rendered_text,
            cells=grid.get("cells") or [],
            sources=grid.get("sources") or [],
            knowledge_as_of=str(grid.get("knowledge_as_of") or ""),
            policy="weekly_brief",
            revision_policy=grid.get("revision_policy"),
        )
        rendered_digest = compute_rendered_digest(
            rendered_text=rendered_text,
            evidence_fingerprint=rev_fp,
            metadata={"brief_id": brief_id, "revision": 1, "title": title},
        )
        rev1 = {
            "revision_number": 1,
            "revision_id": f"{brief_id}:r1",
            "status": "DRAFT",
            "edited_by": author,
            "edited_at": ts,
            "sentences": sentences,
            "recheck": recheck,
            "evidence_fingerprint": rev_fp,
            "rendered_brief_digest": rendered_digest,
            "approved_by": None,
            "approved_at": None,
        }
        brief = {
            "brief_id": brief_id,
            "workspace_id": workspace_id,
            "title": title,
            "knowledge_as_of": grid.get("knowledge_as_of"),
            "pinned_grid_fingerprint": grid.get("evidence_fingerprint"),
            "grid": grid,
            "alerts": alerts,
            "management_explanations": management_explanations,
            "unresolved_items": unresolved_items,
            "revisions": [rev1],
            "approved_revision_id": None,
            "created_at": ts,
            "updated_at": ts,
        }
        with self._lock:
            store = self._load()
            store.setdefault("briefs", {})[brief_id] = brief
            self._save(store)
        return brief

    def edit_draft(
        self,
        brief_id: str,
        *,
        editor: str,
        sentences: list[dict[str, Any]],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Create a new draft revision and automatically recheck all edited financial claims."""
        with self._lock:
            store = self._load()
            brief = store.get("briefs", {}).get(brief_id)
            if brief is None:
                raise KeyError(f"Unknown brief_id: {brief_id}")
            baseline = {s["sentence_id"]: s for s in brief["revisions"][0]["sentences"]}
            proposed_ids = [s.get("sentence_id") for s in sentences]
            if len(set(proposed_ids)) != len(proposed_ids) or not set(proposed_ids) <= baseline.keys():
                raise ValueError("Edits must refer to unique sentences in the original brief.")
            sentences = [{**baseline[s["sentence_id"]], "text": s.get("text", "")} for s in sentences]
            ts = (now or datetime.now(UTC)).isoformat()
            recheck = recheck_edited_sentences(
                sentences,
                grid=brief["grid"],
                explanations=brief["management_explanations"],
                alerts=brief.get("alerts") or [],
            )
            rev_num = len(brief["revisions"]) + 1
            rev_id = f"{brief_id}:r{rev_num}"
            rendered_text = "\n".join(str(s.get("text") or "") for s in sentences)
            rev_fp = compute_evidence_fingerprint(
                status="DRAFT" if recheck["passed"] else "RECHECK_FAILED",
                plan={
                    "brief_id": brief_id, "revision": rev_num, "title": brief["title"], "claims": sentences,
                    "explanations": [exp.get("evidence_fingerprint") for exp in brief["management_explanations"]],
                },
                answer=rendered_text,
                cells=brief["grid"].get("cells") or [],
                sources=brief["grid"].get("sources") or [],
                knowledge_as_of=str(brief.get("knowledge_as_of") or ""),
                policy="weekly_brief",
                revision_policy=brief["grid"].get("revision_policy"),
            )
            rendered_digest = compute_rendered_digest(
                rendered_text=rendered_text,
                evidence_fingerprint=rev_fp,
                metadata={"brief_id": brief_id, "revision": rev_num, "title": brief["title"]},
            )
            new_rev = {
                "revision_number": rev_num,
                "revision_id": rev_id,
                "status": "DRAFT" if recheck["passed"] else "RECHECK_FAILED",
                "edited_by": editor,
                "edited_at": ts,
                "sentences": sentences,
                "recheck": recheck,
                "evidence_fingerprint": rev_fp,
                "rendered_brief_digest": rendered_digest,
                "approved_by": None,
                "approved_at": None,
            }
            brief["revisions"].append(new_rev)
            brief["updated_at"] = ts
            self._save(store)
            return new_rev

    def approve_revision(
        self,
        brief_id: str,
        revision_id: str,
        *,
        reviewer: str,
        expected_rendered_digest: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Approve one specific verified revision; blocks approval if claim recheck or digest mismatches."""
        with self._lock:
            store = self._load()
            brief = store.get("briefs", {}).get(brief_id)
            if brief is None:
                raise KeyError(f"Unknown brief_id: {brief_id}")
            rev = next((r for r in brief["revisions"] if r["revision_id"] == revision_id), None)
            if rev is None:
                raise KeyError(f"Unknown revision_id: {revision_id}")
            if not rev["recheck"]["passed"]:
                raise ValueError(
                    f"Cannot approve revision {revision_id}: edited financial claim recheck failed "
                    f"({rev['recheck']['issues']})"
                )
            if expected_rendered_digest is not None and rev.get("rendered_brief_digest") != expected_rendered_digest:
                raise ValueError(
                    f"Cannot approve revision {revision_id}: rendered_brief_digest mismatch."
                )
            ts = (now or datetime.now(UTC)).isoformat()
            rev["status"] = "APPROVED"
            rev["approved_by"] = reviewer
            rev["approved_at"] = ts
            brief["approved_revision_id"] = revision_id
            brief["updated_at"] = ts
            self._save(store)
            return rev

    def get_brief(self, brief_id: str, *, viewer_only: bool = False) -> dict[str, Any]:
        store = self._load()
        brief = store.get("briefs", {}).get(brief_id)
        if brief is None:
            raise KeyError(f"Unknown brief_id: {brief_id}")
        if viewer_only:
            approved_id = brief.get("approved_revision_id")
            if not approved_id:
                raise PermissionError("Brief has no approved revision accessible to viewer role.")
            approved_rev = next(r for r in brief["revisions"] if r["revision_id"] == approved_id)
            return {
                **brief,
                "revisions": [approved_rev],
                "active_revision": approved_rev,
            }
        return {**brief, "active_revision": brief["revisions"][-1]}

    @staticmethod
    def export_print_ready_html(brief: dict[str, Any], *, revision_id: str | None = None) -> str:
        revs = brief.get("revisions") or []
        rev = (
            next((r for r in revs if r["revision_id"] == revision_id), revs[-1])
            if revision_id
            else revs[-1]
        )
        parts = [
            "<!doctype html><html><head><meta charset='utf-8'>",
            f"<title>{html.escape(str(brief['title']))}</title>",
            "<style>body{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;line-height:1.5}"
            ".meta{color:#555;font-size:.9rem}.sent{margin:.4rem 0}.links{color:#0366d6;font-size:.85rem}</style>",
            "</head><body>",
            f"<h1>{html.escape(str(brief['title']))}</h1>",
            f"<p class='meta'>Cutoff: {html.escape(str(brief.get('knowledge_as_of')))} | "
            f"Revision: {html.escape(str(rev['revision_id']))} ({html.escape(str(rev['status']))}) | "
            f"Approved by: {html.escape(str(rev.get('approved_by') or 'Pending'))} | "
            f"Fingerprint: {html.escape(str(rev['evidence_fingerprint']))}</p>",
            "<h2>Evidence-Linked Brief</h2>",
        ]
        for s in rev.get("sentences") or []:
            links = ", ".join(str(x) for x in (s.get("evidence_links") or []))
            parts.append(
                f"<p class='sent'><strong>[{html.escape(str(s.get('section', '')))}]</strong> "
                f"{html.escape(str(s.get('text', '')))} "
                f"<span class='links'>[{html.escape(links)}]</span></p>"
            )
        if brief.get("unresolved_items"):
            parts.append("<h2>Unresolved Items &amp; Comparability Warnings</h2><ul>")
            for u in brief["unresolved_items"]:
                parts.append(f"<li>{html.escape(json.dumps(u, sort_keys=True))}</li>")
            parts.append("</ul>")
        for exp in brief.get("management_explanations") or []:
            if exp.get("schema") != "filingscope-margin-bridge-v1":
                continue
            parts.append("<h2>Margin contributions</h2><ul>")
            for driver in exp.get("drivers") or []:
                label = html.escape(str(driver["driver"]))
                bp = driver.get("impact_bp")
                amount = f"{bp:+d} bp" if bp is not None else "Undisclosed"
                quote = html.escape(str(driver.get("quoted_span") or ""))
                url = str(driver.get("official_url") or "")
                source = html.escape(str(driver.get("locator") or driver.get("accession") or "Filing"))
                if url.startswith("https://www.sec.gov/Archives/edgar/data/"):
                    source = f"<a href='{html.escape(url, quote=True)}'>{source}</a>"
                parts.append(f"<li>{label} · {amount} · {source}<blockquote>{quote}</blockquote></li>")
            parts.append("</ul>")
        parts.append("</body></html>")
        return "\n".join(parts)

    @staticmethod
    def export_brief_xlsx(brief: dict[str, Any], *, revision_id: str | None = None) -> bytes:
        """Export the brief's source-linked peer grid XLSX with an attached Brief & Approvals worksheet."""
        bridge = next(
            (exp for exp in brief.get("management_explanations") or []
             if exp.get("schema") == "filingscope-margin-bridge-v1"),
            None,
        )
        base_bytes = export_peer_grid_xlsx(brief["grid"], margin_bridge=bridge)
        wb = load_workbook(io.BytesIO(base_bytes))
        ws = wb.create_sheet(title="Weekly Brief")
        revs = brief.get("revisions") or []
        rev = (
            next((r for r in revs if r["revision_id"] == revision_id), revs[-1])
            if revision_id
            else revs[-1]
        )
        ws.append(["Brief ID", brief["brief_id"]])
        ws.append(["Title", brief["title"]])
        ws["B2"].data_type = "s"
        ws.append(["Cutoff", brief.get("knowledge_as_of")])
        ws.append(["Revision", rev["revision_id"]])
        ws.append(["Status", rev["status"]])
        ws.append(["Approved By", rev.get("approved_by") or ""])
        ws.append(["Approved At", rev.get("approved_at") or ""])
        ws.append(["Evidence Fingerprint", rev["evidence_fingerprint"]])
        ws.append([])
        ws.append(["Sentence ID", "Section", "Statement", "Evidence Links"])
        for s in rev.get("sentences") or []:
            ws.append([
                s.get("sentence_id"),
                s.get("section"),
                s.get("text"),
                ", ".join(str(x) for x in (s.get("evidence_links") or [])),
            ])
            for cell in ws[ws.max_row]:
                if cell.data_type == "f":
                    cell.data_type = "s"
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
