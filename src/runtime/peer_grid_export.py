"""M7 XLSX exporter for verified peer grids with live Excel formulas, units, and SEC accessions."""

from __future__ import annotations

import io
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font


def _scale_monetary_to_millions(value_str: str, unit: str) -> tuple[float, str]:
    val = Decimal(value_str)
    if unit == "percent":
        return float(val), "percent"
    if unit == "USD":
        return float(val / Decimal("1000000")), "USD millions"
    return float(val / Decimal("1000000")), f"{unit} millions"


def export_peer_grid_xlsx(grid: dict[str, Any], output_path: Path | None = None) -> bytes:
    """Export a Peer Grid payload to an .xlsx workbook preserving exact values, live Excel formulas, units, and accessions."""
    wb = Workbook()

    # Sheet 1: Peer Grid
    ws_grid = wb.active
    assert ws_grid is not None
    ws_grid.title = "Peer Grid"

    # Sheet 2: Operands (referenced by live Excel formulas in Peer Grid!)
    ws_ops = wb.create_sheet(title="Operands")
    # Sheet 3: Provenance
    ws_prov = wb.create_sheet(title="Provenance")

    bold = Font(bold=True)

    op_headers = [
        "Source ID",
        "Company",
        "Ticker",
        "Metric",
        "Fiscal Period",
        "Value (Scaled)",
        "Unit",
        "Raw Value",
        "Period Start",
        "Period End",
        "Accession",
        "Original Accession",
        "Form",
        "Filing Date",
        "Locator Type",
        "Section / Table Cell",
        "XBRL Concept",
        "Concept Mapping Version",
        "Official URL",
        "Content SHA-256",
    ]
    ws_ops.append(op_headers)
    for cell in ws_ops[1]:
        cell.font = bold

    # Map source_id -> Excel row number on Operands sheet (value in column F)
    source_row_by_id: dict[str, int] = {}
    source_by_id: dict[str, dict[str, Any]] = {}
    for idx, src in enumerate(grid.get("sources") or [], start=2):
        sid = str(src.get("id") or f"src_{idx}")
        source_row_by_id[sid] = idx
        source_by_id[sid] = src
        norm_val = src.get("normalized_value") or src.get("raw_value") or "0"
        unit_raw = str(src.get("unit") or "USD")
        scaled_num, scaled_unit = _scale_monetary_to_millions(str(norm_val), unit_raw)
        loc_desc = (
            f"{src.get('section')} [row {src.get('table_row')}, col {src.get('table_column')}]"
            if src.get("locator_type") == "html_table_cell"
            else str(src.get("section") or "")
        )
        ws_ops.append([
            sid,
            src.get("company"),
            src.get("ticker"),
            src.get("metric_id") or src.get("metric"),
            src.get("period"),
            scaled_num,
            scaled_unit,
            str(norm_val),
            src.get("start"),
            src.get("end"),
            src.get("accession"),
            src.get("original_accession"),
            src.get("form"),
            src.get("filed"),
            src.get("locator_type"),
            loc_desc,
            src.get("xbrl_concept"),
            src.get("concept_mapping_version"),
            src.get("url"),
            src.get("content_sha256"),
        ])

    grid_headers = [
        "Cell ID",
        "Company",
        "Ticker",
        "CIK",
        "KPI",
        "Fiscal Period",
        "Period Start",
        "Period End",
        "Duration (Days)",
        "Value",
        "Excel Formula",
        "Unit",
        "Display Value",
        "YoY Margin Change (pp)",
        "Derived",
        "Derivation Method",
        "Status",
        "Reason",
        "Comparability Flags",
        "Accessions",
        "Official URLs",
    ]
    ws_grid.append(grid_headers)
    for cell in ws_grid[1]:
        cell.font = bold

    for c in grid.get("cells") or []:
        sids = list(c.get("source_ids") or [])
        accessions = list(c.get("operand_accessions") or [])
        urls = [str(source_by_id[s].get("url") or "") for s in sids if s in source_by_id]

        num_val: float | None = None
        unit_out = str(c.get("unit") or "")
        if c.get("value") is not None and c.get("status") == "verified":
            num_val, unit_out = _scale_monetary_to_millions(str(c["value"]), unit_out)

        excel_formula: str | None = None
        if c.get("status") == "verified" and sids:
            method = c.get("derivation_method")
            if method == "ytd_difference" and len(sids) >= 2:
                r1 = source_row_by_id.get(sids[0])
                r2 = source_row_by_id.get(sids[1])
                if r1 and r2:
                    excel_formula = f"=Operands!F{r1}-Operands!F{r2}"
            elif method == "margin_ratio" and len(sids) >= 2:
                # For operating margin: num/den; for gross margin with COGS: (rev - cogs)/rev
                expr_txt = str(c.get("formula_expression") or "")
                r1 = source_row_by_id.get(sids[0])
                r2 = source_row_by_id.get(sids[1])
                if r1 and r2:
                    if "-" in expr_txt:
                        excel_formula = f"=(Operands!F{r1}-Operands!F{r2})/Operands!F{r1}"
                    else:
                        excel_formula = f"=Operands!F{r1}/Operands!F{r2}"
            elif method == "yoy_growth" and len(sids) >= 2:
                r1 = source_row_by_id.get(sids[0])
                r2 = source_row_by_id.get(sids[1])
                if r1 and r2:
                    excel_formula = f"=(Operands!F{r1}-Operands!F{r2})/Operands!F{r2}"
            elif not c.get("derived"):
                r1 = source_row_by_id.get(sids[0])
                if r1:
                    excel_formula = f"=Operands!F{r1}"

        ws_grid.append([
            c.get("cell_id"),
            c.get("company") or c.get("issuer_query"),
            c.get("ticker"),
            c.get("cik"),
            c.get("metric_id"),
            c.get("fiscal_period"),
            c.get("period_start"),
            c.get("period_end"),
            c.get("duration_days"),
            num_val,
            excel_formula,
            unit_out,
            c.get("display_value"),
            c.get("yoy_margin_change_pp"),
            bool(c.get("derived", False)),
            c.get("derivation_method"),
            c.get("status"),
            c.get("reason"),
            ", ".join(c.get("comparability_flags") or []),
            ", ".join(accessions),
            ", ".join(urls),
        ])

    ws_prov.append(["Field", "Value"])
    for cell in ws_prov[1]:
        cell.font = bold
    for key in (
        "schema",
        "status",
        "knowledge_as_of",
        "revision_policy",
        "concept_mapping_version",
        "display_quarters",
        "history_quarters",
        "ranking_suppressed",
        "evidence_fingerprint",
    ):
        ws_prov.append([key, str(grid.get(key))])
    ws_prov.append(["comparability_flags", ", ".join(grid.get("comparability_flags") or [])])

    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(data)
    return data
