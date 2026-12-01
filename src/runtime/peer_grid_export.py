"""M11.1–M11.2 XLSX exporter compiling typed CalcNode trees directly into auditable Excel formulas."""

from __future__ import annotations

import io
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font

from src.runtime.calc_tree import (
    calc_tree_from_dict,
    compile_calc_tree_to_excel,
    operand_key_for,
)


def _scale_monetary_to_millions(value_str: str, unit: str) -> tuple[float, str]:
    val = Decimal(value_str)
    if unit == "percent":
        return float(val), "percent"
    if unit == "pp":
        return float(val), "pp"
    if unit == "ratio":
        return float(val), "ratio"
    if unit == "USD":
        return float(val / Decimal("1000000")), "USD millions"
    return float(val / Decimal("1000000")), f"{unit} millions"


def export_peer_grid_xlsx(
    grid: dict[str, Any],
    output_path: Path | None = None,
    *,
    margin_bridge: dict[str, Any] | None = None,
    scenario: dict[str, Any] | None = None,
) -> bytes:
    """Export a Peer Grid payload to an .xlsx workbook by compiling each cell's CalcNode tree into Excel formulas."""
    wb = Workbook()

    # Sheet 1: Peer Grid
    ws_grid = wb.active
    assert ws_grid is not None
    ws_grid.title = "Peer Grid"

    # Sheet 2: Operands (referenced by compiled Excel formulas in Peer Grid!)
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
        "Reporting Scope",
        "Dimensions",
    ]
    ws_ops.append(op_headers)
    for cell in ws_ops[1]:
        cell.font = bold

    # Map BOTH source_id and canonical dimension-aware operand_key -> Excel row number on Operands sheet (value in col F)
    source_row_by_id: dict[str, int] = {}
    row_by_operand_key: dict[str, int] = {}
    source_by_id: dict[str, dict[str, Any]] = {}
    for idx, src in enumerate(grid.get("sources") or [], start=2):
        sid = str(src.get("id") or f"src_{idx}")
        source_row_by_id[sid] = idx
        source_by_id[sid] = src
        explicit_okey = src.get("operand_key")
        okey = str(explicit_okey) if explicit_okey else operand_key_for(
            filing_id=str(src.get("filing_id") or src.get("accession") or ""),
            metric_id=str(src.get("metric_id") or src.get("metric") or ""),
            period_start=src.get("start"),
            period_end=str(src.get("end") or ""),
            dimensions=src.get("dimensions"),
            reporting_scope=src.get("reporting_scope"),
            concept=src.get("xbrl_concept") if (src.get("dimensions") or (src.get("reporting_scope") and src.get("reporting_scope") != "consolidated")) else None,
        )
        row_by_operand_key.setdefault(okey, idx)
        # Also register base non-concept key for dimension-scoped sources if concept was present
        if src.get("dimensions") or (src.get("reporting_scope") and src.get("reporting_scope") != "consolidated"):
            okey_no_concept = operand_key_for(
                filing_id=str(src.get("filing_id") or src.get("accession") or ""),
                metric_id=str(src.get("metric_id") or src.get("metric") or ""),
                period_start=src.get("start"),
                period_end=str(src.get("end") or ""),
                dimensions=src.get("dimensions"),
                reporting_scope=src.get("reporting_scope"),
            )
            row_by_operand_key.setdefault(okey_no_concept, idx)

        norm_val = src.get("normalized_value") or src.get("raw_value") or "0"
        unit_raw = str(src.get("unit") or "USD")
        scaled_num, scaled_unit = _scale_monetary_to_millions(str(norm_val), unit_raw)
        loc_desc = (
            f"{src.get('section')} [row {src.get('table_row')}, col {src.get('table_column')}]"
            if src.get("locator_type") == "html_table_cell"
            else str(src.get("section") or "")
        )
        raw_dims = src.get("dimensions")
        if isinstance(raw_dims, dict):
            dims_str = "; ".join(f"{k}={v}" for k, v in sorted(raw_dims.items()))
        elif isinstance(raw_dims, (list, tuple)):
            dims_str = "; ".join(f"{p[0]}={p[1]}" for p in raw_dims if len(p) == 2)
        else:
            dims_str = ""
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
            src.get("reporting_scope") or "consolidated",
            dims_str,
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
        "YoY Margin Change Formula (pp)",
        "Derived",
        "Derivation Method",
        "Status",
        "Reason",
        "Comparability Flags",
        "Accessions",
        "Official URLs",
        "Formula Version",
        "Formula Variant",
        "Snapshot Revision",
        "Definition Basis",
        "Reconciliation",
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
        if c.get("status") == "verified":
            tree_dict = c.get("calc_tree")
            if isinstance(tree_dict, dict):
                node = calc_tree_from_dict(tree_dict)
                excel_formula = compile_calc_tree_to_excel(
                    node,
                    row_by_operand_key,
                    sheet="Operands",
                    value_col="F",
                )
            elif sids:
                # Backward compatibility for legacy serialized grids without calc_tree
                r1 = source_row_by_id.get(sids[0])
                if r1 and not c.get("derived"):
                    excel_formula = f"=Operands!F{r1}"

        pp_formula: str | None = None
        pp_tree_dict = c.get("yoy_margin_change_calc_tree")
        if isinstance(pp_tree_dict, dict):
            pp_node = calc_tree_from_dict(pp_tree_dict)
            pp_formula = compile_calc_tree_to_excel(
                pp_node,
                row_by_operand_key,
                sheet="Operands",
                value_col="F",
            )

        rec_obj = c.get("reconciliation") if isinstance(c.get("reconciliation"), dict) else None
        rec_text = ""
        if rec_obj:
            adj_desc = "; ".join(f"{a.get('item')}={a.get('amount')}" for a in (rec_obj.get("reconciliation_adjustments") or []))
            rec_text = (
                f"GAAP {rec_obj.get('comparable_gaap_metric_id')}={rec_obj.get('comparable_gaap_value')} "
                f"+ [{adj_desc}] = {rec_obj.get('nongaap_value')} (residual={rec_obj.get('residual')})"
            )
        def_basis = c.get("definition_basis") or ("fisco_standardized" if c.get("derived") else "reported_gaap")

        ws_grid.append([
            c.get("cell_id"),
            c.get("company") or c.get("issuer_query"),
            c.get("ticker"),
            c.get("cik") or c.get("issuer_id"),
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
            pp_formula,
            bool(c.get("derived", False)),
            c.get("derivation_method"),
            c.get("status"),
            c.get("reason"),
            ", ".join(c.get("comparability_flags") or []),
            ", ".join(accessions),
            ", ".join(urls),
            c.get("formula_version"),
            c.get("formula_variant"),
            c.get("snapshot_revision") or grid.get("snapshot_revision"),
            def_basis,
            rec_text or None,
        ])

    # Optional Sheet 4: Margin Bridge (M12 — exact signed basis-point contributions + live SUM reconciliation formula!)
    if margin_bridge is not None:
        ws_mb = wb.create_sheet(title="Margin Bridge")
        wb.active = ws_mb
        ws_mb.freeze_panes = "B11"
        for column, width in {"A": 43, "B": 27, "C": 18, "D": 18, "E": 25, "F": 53, "G": 48, "H": 24}.items():
            ws_mb.column_dimensions[column].width = width
        ws_mb.append(["Field", "Value", "Formula"])
        for cell in ws_mb[1]:
            cell.font = bold
        ws_mb.append(["Issuer", margin_bridge.get("issuer"), None])
        ws_mb.append(["Metric / Scope", f"{margin_bridge.get('metric_id')} ({margin_bridge.get('segment_scope')})", None])
        ws_mb.append(["Period Comparison", f"{margin_bridge.get('prior_period')} -> {margin_bridge.get('current_period')}", None])
        ws_mb.append(["Start Margin (%)", float(margin_bridge["start_margin_pct"]) if margin_bridge.get("start_margin_pct") is not None else None, None])
        ws_mb.append(["End Margin (%)", float(margin_bridge["end_margin_pct"]) if margin_bridge.get("end_margin_pct") is not None else None, None])
        has_endpoints = all(margin_bridge.get(k) is not None for k in ("start_margin_pct", "end_margin_pct"))
        ws_mb.append([
            "Observed Net Change (bp)", margin_bridge.get("net_change_bp"),
            "=(B6-B5)*100" if has_endpoints else None,
        ])
        ws_mb.append(["Reconciliation Status", margin_bridge.get("reconciliation_status"), None])
        ws_mb.append([])
        ws_mb.append([
            "Driver", "Signed Contribution (bp)", "Direction", "Kind", "Accession",
            "Section / Locator", "Quoted Span", "Official Filing",
        ])
        hdr_row = ws_mb.max_row
        for cell in ws_mb[hdr_row]:
            cell.font = bold
        first_drv_row = hdr_row + 1
        drivers = list(margin_bridge.get("drivers") or [])
        for drv in drivers:
            ws_mb.append([
                drv.get("driver"),
                drv.get("impact_bp"),
                drv.get("direction"),
                drv.get("kind"),
                drv.get("accession"),
                drv.get("locator"),
                drv.get("quoted_span"),
                drv.get("official_url"),
            ])
            url_cell = ws_mb.cell(row=ws_mb.max_row, column=8)
            if isinstance(url_cell.value, str) and url_cell.value.startswith("https://www.sec.gov/Archives/edgar/data/"):
                url_cell.hyperlink = url_cell.value
                url_cell.style = "Hyperlink"
        last_drv_row = ws_mb.max_row
        if drivers and any(d.get("impact_bp") is not None for d in drivers):
            sum_row = last_drv_row + 1
            ws_mb.append([
                "Sum of Quantified Drivers (bp)",
                margin_bridge["sum_quantified_bp"],
                f"=SUM(B{first_drv_row}:B{last_drv_row})",
                "reconciliation",
                None,
                None,
                None,
            ])
            ws_mb.append([
                "Unexplained Residual (bp)",
                margin_bridge.get("residual_bp"),
                f"={'C7' if has_endpoints else 'B7'}-C{sum_row}",
                "residual",
                None,
                None,
                None,
            ])

    # Optional Sheet 5: Editable Scenario (cited starting values, explicit assumptions, live Excel formulas)
    if scenario is not None:
        ws_sc = wb.create_sheet(title="Scenario")
        ws_sc.append(["Field", "Value", "Excel Formula", "Unit / Note"])
        for cell in ws_sc[1]:
            cell.font = bold
        sc_unit = str(scenario.get("currency") or "USD")
        base_rev, scaled_unit = _scale_monetary_to_millions(str(scenario["base_revenue"]), sc_unit)
        base_cost, _ = _scale_monetary_to_millions(str(scenario["base_operating_costs"]), sc_unit)
        ws_sc.append(["Issuer", scenario.get("issuer"), None, str(scenario.get("market") or "US_SEC")])
        ws_sc.append(["Base Fiscal Period", scenario.get("base_period"), None, str(scenario.get("base_filing_id") or "")])
        ws_sc.append(["Base Revenue (Cited)", base_rev, None, scaled_unit])
        ws_sc.append(["Base Operating Costs (Cited)", base_cost, None, scaled_unit])
        ws_sc.append(["Base Operating Income", float(Decimal(str(scenario["base_operating_income"])) / Decimal("1000000")), "=B4-B5", scaled_unit])
        ws_sc.append(["Base Operating Margin", float(Decimal(str(scenario["base_operating_margin"]))), "=B6/B4", "ratio"])
        ws_sc.append(["Revenue Growth Assumption", float(Decimal(str(scenario["revenue_growth_assumption"]))), None, "ratio (e.g. 0.08 = +8%)"])
        ws_sc.append(["Operating Cost Growth Assumption", float(Decimal(str(scenario["operating_cost_growth_assumption"]))), None, "ratio"])
        ws_sc.append(["Projected Revenue", float(Decimal(str(scenario["projected_revenue"])) / Decimal("1000000")), "=B4*(1+B8)", scaled_unit])
        ws_sc.append(["Projected Operating Costs", float(Decimal(str(scenario["projected_operating_costs"])) / Decimal("1000000")), "=B5*(1+B9)", scaled_unit])
        ws_sc.append(["Projected Operating Income", float(Decimal(str(scenario["projected_operating_income"])) / Decimal("1000000")), "=C10-C11", scaled_unit])
        ws_sc.append(["Projected Operating Margin", float(Decimal(str(scenario["projected_operating_margin"]))), "=C12/C10", "ratio"])
        ws_sc.append(["Operating Margin Delta (bp)", float(Decimal(str(scenario["margin_delta_bp"]))), "=(C13-C7)*10000", "bp"])

    ws_prov.append(["Field", "Value"])
    for cell in ws_prov[1]:
        cell.font = bold
    for key in (
        "schema",
        "market",
        "provider",
        "status",
        "knowledge_as_of",
        "revision_policy",
        "concept_mapping_version",
        "formula_registry_version",
        "snapshot_revision",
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
