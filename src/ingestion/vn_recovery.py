"""Offline, additive verification of unresolved statement rows and indexed notes."""

from collections import Counter
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.ingestion.vn_loan_quality import loan_quality_cells
from src.ingestion.vn_narrative_index import (
    _load_all_persisted_ocr_pages,
    save_vn_ocr_page_json,
)
from src.ingestion.vn_pdf_parser import VasEquationCheck, VnOcrBox, VnOcrPageResult
from src.ingestion.vn_pdf_store import VnCellOrSpanRecord, VnPilotCache
from src.ingestion.vn_sector_ocr_extractors import (
    parse_and_verify_scanned_banking_b03_page,
    parse_and_verify_scanned_securities_b02_pages,
)
from src.ingestion.vn_table_extractor import (
    _detect_statement_kind_from_header,
    _verify_balance_sheet_cells,
    parse_and_verify_scanned_balance_sheet_page,
    parse_and_verify_scanned_income_statement_page,
)


def merge_verified(
    doc: dict[str, Any], candidates: list[VnCellOrSpanRecord]
) -> dict[str, Any]:
    """Never replace released evidence or promote disputed/ambiguous columns."""

    def key(row):
        return tuple(
            row[k]
            for k in (
                "statement_kind",
                "line_code",
                "scope",
                "period_end",
                "period_label",
            )
        )

    def group(row):
        return tuple(
            row[k] for k in ("statement_kind", "scope", "period_end", "period_label")
        )

    rows = {r["record_id"]: r for r in doc["cells"]}
    if len(rows) != len(doc["cells"]):
        return doc
    existing = {
        key(r): r for r in rows.values() if r["verification_status"] == "VERIFIED"
    }

    # A new OCR reading must not change the date, ordering or scale of an existing column.
    def column(row):
        return (row["statement_kind"], row["page_1based"], row["table_col"])

    known = {column(r): (group(r), r["unit_multiplier"]) for r in rows.values()}
    fresh = [
        c.to_dict()
        for c in candidates
        if c.verification_status == "VERIFIED"
        and c.content_sha256 == doc["content_sha256"]
        and c.decimal_value is not None
        and c.reocr_checked
        and c.equation_ids
    ]
    counts = Counter(key(r) for r in fresh)
    blocked = set()
    for r in fresh:
        if column(r) in known and known[column(r)] != (group(r), r["unit_multiplier"]):
            blocked.add(group(r))
        old = existing.get(key(r))
        if counts[key(r)] != 1 or (
            old
            and (
                Decimal(old["decimal_value"]) != Decimal(r["decimal_value"])
                or old["unit_multiplier"] != r["unit_multiplier"]
            )
        ):
            blocked.add(group(r))
    for r in fresh:
        if group(r) in blocked or key(r) in existing:
            continue
        old = rows.get(r["record_id"])
        if old and (old["verification_status"] == "VERIFIED" or key(old) != key(r)):
            continue
        rows[r["record_id"]] = r
    return {**doc, "cells": list(rows.values())}


def _restore(data: dict[str, Any]) -> VnOcrPageResult:
    return VnOcrPageResult(
        engine_id=data["engine_id"],
        page_1based=data["page_1based"],
        page_width_pt=data["page_width_pt"],
        page_height_pt=data["page_height_pt"],
        rotation=data["rotation"],
        image_width=data["image_width"],
        image_height=data["image_height"],
        dpi=data["dpi"],
        model_fingerprint=data["model_fingerprint"],
        boxes=tuple(
            VnOcrBox(
                b["text"], tuple(b["bbox_px"]), tuple(b["bbox_pdf"]), b["confidence"]
            )
            for b in data["boxes"]
        ),
    )


def recover_tables(
    pdf: Path,
    doc: dict[str, Any],
    *,
    cache: VnPilotCache,
    engine: Any,
    scope: str,
    period_end: str,
) -> dict[str, Any]:
    if scope not in {"parent", "consolidated"}:
        return doc
    sha = doc["content_sha256"]
    saved = _load_all_persisted_ocr_pages(cache, sha)
    rows = doc["cells"]
    targets = {
        (c["page_1based"], c["statement_kind"])
        for c in rows
        if c["verification_status"] == "ABSTAIN"
    }
    kinds = {kind for _, kind in targets}
    for row in rows:
        if row["statement_kind"] in {"B01", "B02_CTCK"} & kinds:
            targets.add((row["page_1based"], row["statement_kind"]))
    candidates: list[VnCellOrSpanRecord] = []
    for n, data in saved.items():
        if data["model_fingerprint"] != engine.model_fingerprint:
            continue
        page = _restore(data)
        candidates.extend(
            loan_quality_cells(
                page,
                pdf=pdf,
                sha=sha,
                period_end=period_end,
                scope=scope,
                engine=engine,
            )
        )
        if "B01" in kinds and not any(
            c["verification_status"] == "VERIFIED" for c in rows
        ):
            kind = _detect_statement_kind_from_header(data["raw_text"][:260])
            if kind in {"B01", "B02"}:
                targets.add((n, kind))
    recovered, equations = _recheck_pages(
        pdf, targets, saved, cache=cache, engine=engine, sha=sha, scope=scope
    )
    candidates.extend(recovered)
    merged = merge_verified(doc, candidates)
    if merged["cells"] != rows:
        merged["equations"] = [
            *doc["equations"],
            *(e.to_dict() for e in equations if e.passed),
        ]
    return merged


def _recheck_pages(
    pdf: Path,
    targets: set[tuple[int, str]],
    saved: dict[int, dict[str, Any]],
    *,
    cache: VnPilotCache,
    engine: Any,
    sha: str,
    scope: str,
) -> tuple[list[VnCellOrSpanRecord], list[VasEquationCheck]]:
    """Re-read affected rows, verifying multi-page statements as one document."""
    candidates = []
    balance = []
    securities = []
    equations = []
    parsers: dict[str, Callable[..., Any]] = {
        "B01": parse_and_verify_scanned_balance_sheet_page,
        "B02": parse_and_verify_scanned_income_statement_page,
        "B03_TCTD": parse_and_verify_scanned_banking_b03_page,
    }
    for n, kind in sorted(targets):
        snapshot = saved.get(n)
        reuse = bool(
            snapshot and snapshot["model_fingerprint"] == engine.model_fingerprint
        )
        dpi = snapshot["dpi"] if reuse and snapshot else 215.0
        image, w, h, rot = engine.render_page_image(pdf, page_1based=n, dpi=dpi)
        if reuse and snapshot:
            page = _restore(snapshot)
        else:
            page = engine.read_pil_image(
                image,
                page_1based=n,
                page_width_pt=w,
                page_height_pt=h,
                rotation=rot,
                dpi=dpi,
                save_debug_overlay_path=None,
                is_header_probe=False,
            )
            save_vn_ocr_page_json(page, cache=cache, content_sha256=sha)
        if kind == "B02_CTCK":
            securities.append((page, image))
            continue
        parser = parsers.get(kind)
        if parser is None:
            continue
        records, checks = parser(
            page,
            full_pil_img=image,
            ocr_engine=engine,
            content_sha256=sha,
            official_scope=scope,
        )
        if kind == "B01":
            balance.extend(records)
        else:
            candidates.extend(records)
            equations.extend(checks)
    if securities:
        records, checks = parse_and_verify_scanned_securities_b02_pages(
            securities, ocr_engine=engine, content_sha256=sha, official_scope=scope
        )
        candidates.extend(records)
        equations.extend(checks)
    if balance:
        records, checks = _verify_balance_sheet_cells(balance)
        candidates.extend(records)
        equations.extend(checks)
    return candidates, equations
