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
from src.runtime.live_sec_planner import compute_evidence_fingerprint
from src.runtime.peer_grid_export import export_peer_grid_xlsx


_USD_MILLION_CLAIM_RE = re.compile(r"USD\s*(-?\d[\d,]*(?:\.\d+)?)\s*million", re.I)
_PCT_CLAIM_RE = re.compile(r"(-?\d+(?:\.\d+)?)%")


def _extract_verified_claim_tokens(grid: dict[str, Any], explanations: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    """Build the set of verified numeric display values (USD millions and percentages) allowed in edited claims."""
    usd_vals: set[str] = set()
    pct_vals: set[str] = set()
    for cell in grid.get("cells") or []:
        if cell.get("status") != "verified":
            continue
        disp = str(cell.get("display_value") or "")
        for m in _USD_MILLION_CLAIM_RE.finditer(disp):
            usd_vals.add(m.group(1).replace(",", ""))
        for m in _PCT_CLAIM_RE.finditer(disp):
            pct_vals.add(m.group(1))
    for exp in explanations:
        for field in ("prior_margin_pct", "current_margin_pct"):
            if exp.get(field) is not None:
                pct_vals.add(str(exp[field]))
    return usd_vals, pct_vals


def recheck_edited_sentences(
    sentences: list[dict[str, Any]],
    *,
    grid: dict[str, Any],
    explanations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Recheck all financial numbers in edited brief sentences against verified grid cells & calculations."""
    allowed_usd, allowed_pct = _extract_verified_claim_tokens(grid, explanations)
    issues: list[dict[str, Any]] = []

    for s in sentences:
        sid = str(s.get("sentence_id") or "")
        txt = str(s.get("text") or "")
        links = s.get("evidence_links") or []
        if not links and (_USD_MILLION_CLAIM_RE.search(txt) or _PCT_CLAIM_RE.search(txt)):
            issues.append({
                "sentence_id": sid,
                "reason": "missing_evidence_link",
                "detail": "Financial sentence has no linked source or calculation ID.",
            })
        for m in _USD_MILLION_CLAIM_RE.finditer(txt):
            num_norm = m.group(1).replace(",", "")
            if num_norm not in allowed_usd:
                issues.append({
                    "sentence_id": sid,
                    "reason": "edited_financial_claim_mismatch",
                    "detail": f"Claimed USD {num_norm} million is not supported by any verified grid cell.",
                })
        for m in _PCT_CLAIM_RE.finditer(txt):
            pct_norm = m.group(1)
            if pct_norm not in allowed_pct:
                # Try numeric decimal equivalence (e.g. 25.0 vs 25.00)
                matched_equiv = False
                try:
                    d = Decimal(pct_norm)
                    for a in allowed_pct:
                        if Decimal(a) == d:
                            matched_equiv = True
                            break
                except InvalidOperation:
                    pass
                if not matched_equiv:
                    issues.append({
                        "sentence_id": sid,
                        "reason": "edited_financial_claim_mismatch",
                        "detail": f"Claimed percentage {pct_norm}% is not supported by any verified calculation.",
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
                })

        for exp in management_explanations:
            idx += 1
            links = [p["accession"] for p in (exp.get("selected_passages") or []) if p.get("accession")]
            if not links:
                links = [f"calc:{exp.get('issuer')}:{exp.get('metric_id')}"]
            sentences.append({
                "sentence_id": f"s_{idx}",
                "section": "management_explanations",
                "text": str(exp.get("summary") or ""),
                "evidence_links": list(dict.fromkeys(links)),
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
            if not exp.get("driver_verified"):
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

        recheck = recheck_edited_sentences(sentences, grid=grid, explanations=management_explanations)
        brief_id = f"brief-{hashlib.sha256(f'{workspace_id}:{title}:{ts}'.encode('utf-8')).hexdigest()[:12]}"
        rev_fp = compute_evidence_fingerprint(
            status="DRAFT",
            plan={"brief_id": brief_id, "revision": 1, "title": title},
            answer="\n".join(s["text"] for s in sentences),
            cells=grid.get("cells") or [],
            sources=grid.get("sources") or [],
            knowledge_as_of=str(grid.get("knowledge_as_of") or ""),
            policy="weekly_brief",
            revision_policy=grid.get("revision_policy"),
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
            ts = (now or datetime.now(UTC)).isoformat()
            recheck = recheck_edited_sentences(
                sentences,
                grid=brief["grid"],
                explanations=brief["management_explanations"],
            )
            rev_num = len(brief["revisions"]) + 1
            rev_id = f"{brief_id}:r{rev_num}"
            rev_fp = compute_evidence_fingerprint(
                status="DRAFT" if recheck["passed"] else "RECHECK_FAILED",
                plan={"brief_id": brief_id, "revision": rev_num, "title": brief["title"]},
                answer="\n".join(str(s.get("text") or "") for s in sentences),
                cells=brief["grid"].get("cells") or [],
                sources=brief["grid"].get("sources") or [],
                knowledge_as_of=str(brief.get("knowledge_as_of") or ""),
                policy="weekly_brief",
                revision_policy=brief["grid"].get("revision_policy"),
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
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Approve one specific verified revision; blocks approval if claim recheck failed."""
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
        parts.append("</body></html>")
        return "\n".join(parts)

    @staticmethod
    def export_brief_xlsx(brief: dict[str, Any], *, revision_id: str | None = None) -> bytes:
        """Export the brief's source-linked peer grid XLSX with an attached Brief & Approvals worksheet."""
        base_bytes = export_peer_grid_xlsx(brief["grid"])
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
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
