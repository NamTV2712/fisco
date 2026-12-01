"""Combine independently verified issuer, period and clause results into one answer."""

from __future__ import annotations

import re
from typing import Any

from src.runtime.live_sec_planner import LiveSecPlan, compute_evidence_fingerprint


def combine_question_parts(
    plan: LiveSecPlan, parts: list[tuple[str, dict[str, Any]]], *, language: str,
) -> dict[str, Any]:
    verified = sum(part["status"] == "VERIFIED" for _, part in parts)
    requested = len(parts)
    counts = {"verified": verified, "requested": requested}
    if len(parts) == 1:
        label, single = parts[0]
        single_status = str(single.get("status") or "ABSTAIN")
        codes = list((single.get("verification") or {}).get("reason_codes", ()))
        unit_lbl = "claims" if single.get("narrative_claims") and not single.get("cells") else "cells"
        result = dict(
            single,
            request_coverage=counts,
            verified_cells=verified,
            requested_cells=requested,
            status_label=f"{single_status} · {verified}/{requested} {unit_lbl}",
            coverage=[{"requirement": label, "status": single_status, "reason_codes": codes}],
            coverage_sufficient=single_status == "VERIFIED",
        )
    else:
        sources, cells, claims, lines, coverage, reasons = [], [], [], [], [], []
        for index, (label, part) in enumerate(parts, 1):
            offset = len(sources)
            ids = {}
            citations = {}
            for number, source in enumerate(part.get("sources", ()), 1):
                sid = f"part{index}_{source['id']}"
                ids[source["id"]] = sid
                citations[int(source.get("citation") or number)] = number + offset
                sources.append(dict(source, id=sid, citation=number + offset))
            for cell in part.get("cells", ()):
                cells.append(dict(cell, cell_id=f"part{index}_{cell['cell_id']}",
                                  source_ids=[ids[s] for s in cell.get("source_ids", ())]))
            for claim in part.get("narrative_claims", ()):
                claims.append(dict(claim, source_id=ids[claim["source_id"]]))
            answer = re.sub(r"\[(\d+)\]", lambda m: f"[{citations.get(int(m[1]), m[1])}]", part.get("answer", ""))
            lines.append(f"{label} · {part['status']}\n{answer}")
            codes = list((part.get("verification") or {}).get("reason_codes", ()))
            coverage.append({"requirement": label, "status": part["status"], "reason_codes": codes})
            if part["status"] != "VERIFIED":
                reasons.extend(codes)
        status = "VERIFIED" if verified == requested else "PARTIAL" if verified else "ABSTAIN"
        unit_lbl = "items" if claims and not cells else "cells"
        result = {
            "route": "live_sec_composite",
            "status": status,
            "status_label": f"{status} · {verified}/{requested} {unit_lbl}",
            "verified_cells": verified,
            "requested_cells": requested,
            "cells": cells,
            "sources": sources,
            "source_mode": "live_sec",
            "knowledge_as_of": plan.knowledge_as_of,
            "narrative_claims": claims,
            "request_coverage": counts,
            "coverage": coverage,
            "coverage_sufficient": status == "VERIFIED",
            "verification": {"disposition": status, "reason_codes": list(dict.fromkeys(reasons))},
            "answer": f"{verified}/{requested}\n" + "\n\n".join(lines),
            "language": language,
        }
    original = plan.to_canonical_dict()
    if result.get("plan") != original:
        result["plan"] = original
        result["plan_sha256"] = plan.plan_sha256()
        result["evidence_fingerprint"] = compute_evidence_fingerprint(
            status=result["status"], plan=original, answer=result["answer"], cells=result.get("cells", []),
            sources=result.get("sources", []), knowledge_as_of=plan.knowledge_as_of,
            policy=result.get("route", "live_sec"), revision_policy=plan.reporting_basis,
        )
    return result
