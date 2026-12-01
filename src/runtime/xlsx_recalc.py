"""M11.2 Workbook recalculation verifier: strict Excel formula evaluator + optional headless LibreOffice recalculation."""

from __future__ import annotations

import ast
import io
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


_CELL_REF_RE = re.compile(r"(?:'(?P<quoted>[^']+)'|(?P<sheet>[A-Za-z_][A-Za-z0-9_ ]*))!(?P<col>[A-Z]+)(?P<row>\d+)")
_SUM_RANGE_RE = re.compile(r"\bSUM\(\s*(?P<c1>[A-Z]+)(?P<r1>\d+)\s*:\s*(?P<c2>[A-Z]+)(?P<r2>\d+)\s*\)", re.I)
_LOCAL_CELL_RE = re.compile(r"\b(?P<col>[A-Z]+)(?P<row>\d+)\b")


def find_libreoffice_binary() -> str | None:
    """Locate headless LibreOffice (`soffice` / `libreoffice`) if installed on the host."""
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in (
        Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
        Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
        Path("/usr/bin/soffice"),
        Path("/usr/bin/libreoffice"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def recalculate_xlsx_with_libreoffice(xlsx_bytes: bytes, *, timeout_seconds: int = 60) -> bytes | None:
    """Recalculate all formulas using headless LibreOffice when available; returns recalculated bytes or None."""
    binary = find_libreoffice_binary()
    if binary is None:
        return None
    with tempfile.TemporaryDirectory(prefix="filingscope-lo-") as tmp:
        tmp_path = Path(tmp)
        in_path = tmp_path / "input.xlsx"
        out_dir = tmp_path / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        in_path.write_bytes(xlsx_bytes)
        subprocess.run(
            [binary, f"-env:UserInstallation={(tmp_path / 'profile').as_uri()}",
             "--headless", "--convert-to", "xlsx", "--outdir", str(out_dir), str(in_path)],
            check=True,
            capture_output=True,
            timeout=timeout_seconds,
        )
        out_path = out_dir / "input.xlsx"
        if not out_path.is_file():
            return None
        return out_path.read_bytes()


def evaluate_excel_formula(
    formula: str,
    cell_values: Mapping[tuple[str, str], Decimal],
    *,
    default_sheet: str | None = None,
) -> Decimal:
    """Strictly evaluate an arithmetic Excel formula referencing `Sheet!ColRow`, local `ColRow`, or `SUM(A1:A5)` in exact Decimal."""
    if not isinstance(formula, str) or not formula.startswith("="):
        raise ValueError(f"Expected Excel formula starting with '=': {formula!r}")
    expr = formula[1:].strip()

    # Replace sheet!cell references, SUM(colR1:colR2) ranges, and same-sheet cell references cleanly.
    env: dict[str, Decimal] = {}
    counter = 0

    def _bind(sheet: str, coord: str) -> str:
        nonlocal counter
        key = (sheet, coord)
        if key not in cell_values:
            raise KeyError(f"Formula references missing or non-numeric cell {sheet}!{coord}")
        counter += 1
        var_name = f"__cell_{counter}"
        env[var_name] = cell_values[key]
        return var_name

    def _sub_ref(match: re.Match[str]) -> str:
        sheet = (match.group("quoted") or match.group("sheet") or "").strip()
        coord = f"{match.group('col')}{match.group('row')}"
        return _bind(sheet, coord)

    rewritten = _CELL_REF_RE.sub(_sub_ref, expr)
    if "!" in rewritten:
        raise ValueError(f"Unresolved sheet reference in formula: {formula!r}")

    if default_sheet is not None:
        def _sub_sum(match: re.Match[str]) -> str:
            nonlocal counter
            c1, c2 = match.group("c1"), match.group("c2")
            r1, r2 = int(match.group("r1")), int(match.group("r2"))
            if c1 != c2 or r2 < r1:
                raise ValueError(f"Unsupported SUM range in formula: {formula!r}")
            total = Decimal("0")
            for r in range(r1, r2 + 1):
                key = (default_sheet, f"{c1}{r}")
                if key in cell_values:
                    total += cell_values[key]
            counter += 1
            var_name = f"__sum_{counter}"
            env[var_name] = total
            return var_name

        rewritten = _SUM_RANGE_RE.sub(_sub_sum, rewritten)

        def _sub_local(match: re.Match[str]) -> str:
            coord = f"{match.group('col')}{match.group('row')}"
            return _bind(default_sheet, coord)

        rewritten = _LOCAL_CELL_RE.sub(_sub_local, rewritten)

    tree = ast.parse(rewritten, mode="eval")

    def _eval_ast(node: ast.AST) -> Decimal:
        if isinstance(node, ast.Expression):
            return _eval_ast(node.body)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise ValueError(f"Unknown identifier {node.id!r} in formula {formula!r}")
            return env[node.id]
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        if isinstance(node, ast.UnaryOp):
            operand = _eval_ast(node.operand)
            if isinstance(node.op, ast.UAdd):
                return operand
            if isinstance(node.op, ast.USub):
                return -operand
            raise ValueError(f"Unsupported unary operator in formula: {formula!r}")
        if isinstance(node, ast.BinOp):
            left = _eval_ast(node.left)
            right = _eval_ast(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                if right == Decimal(0):
                    raise ZeroDivisionError(f"Division by zero in Excel formula {formula!r}")
                return left / right
            raise ValueError(f"Unsupported binary operator in formula: {formula!r}")
        raise ValueError(f"Unsupported syntax node {type(node).__name__} in Excel formula: {formula!r}")

    return _eval_ast(tree)


DIMENSIONLESS_EXCEL_UNITS = frozenset({"percent", "pp", "ratio", "bp", "shares"})


def _display_precision_tolerance(unit: str) -> Decimal:
    if unit == "percent":
        # 0.01% display precision = 0.0001 decimal ratio
        return Decimal("0.00005")
    if unit == "ratio":
        # 0.01x display precision
        return Decimal("0.0005")
    if unit == "pp":
        return Decimal("0.005")
    return Decimal("0.005")  # 0.01 USD millions display precision


def verify_workbook_against_grid(
    xlsx_bytes: bytes,
    grid: dict[str, Any],
    *,
    use_libreoffice_if_available: bool = True,
    require_libreoffice: bool = False,
    recalculated_xlsx_bytes: bytes | None = None,
) -> dict[str, Any]:
    """Recalculate every Excel formula in an exported Peer Grid workbook and verify against the API grid.

    Evaluates every verified cell formula and every YoY margin-change (pp) formula against the
    `Operands` sheet in exact Decimal, and additionally compares headless LibreOffice cached values
    when LibreOffice is installed (or raises if `require_libreoffice=True` and unavailable).
    """
    lo_bytes = recalculated_xlsx_bytes
    if lo_bytes is None and use_libreoffice_if_available:
        lo_bytes = recalculate_xlsx_with_libreoffice(xlsx_bytes)
    if require_libreoffice and lo_bytes is None:
        raise RuntimeError("Headless LibreOffice (soffice) is required but not installed on this host")

    wb_formula = load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    wb_cached = load_workbook(io.BytesIO(lo_bytes), data_only=True) if lo_bytes is not None else None

    # Build sheet cell map for numeric values on Operands sheet (and any other referenced sheets).
    cell_values: dict[tuple[str, str], Decimal] = {}
    for sname in wb_formula.sheetnames:
        ws = wb_formula[sname]
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                    try:
                        cell_values[(sname, cell.coordinate)] = Decimal(str(cell.value))
                    except InvalidOperation:
                        pass

    ws_grid = wb_formula["Peer Grid"]
    headers = [c.value for c in ws_grid[1]]
    col_idx = {str(h): i for i, h in enumerate(headers)}
    api_cells_by_id = {str(c.get("cell_id")): c for c in (grid.get("cells") or [])}

    ws_cached_grid = wb_cached["Peer Grid"] if wb_cached is not None else None

    evaluated_count = 0
    pp_evaluated_count = 0
    mismatches: list[dict[str, Any]] = []
    verified_api_ids = {key for key, cell in api_cells_by_id.items() if cell.get("status") == "verified"}
    verified_sheet_ids: set[str] = set()

    for row_num in range(2, ws_grid.max_row + 1):
        row_vals = [ws_grid.cell(row=row_num, column=i + 1).value for i in range(len(headers))]
        cell_id = str(row_vals[col_idx["Cell ID"]] or "")
        status = str(row_vals[col_idx["Status"]] or "")
        if status != "verified":
            continue

        api_cell = api_cells_by_id.get(cell_id)
        if cell_id not in verified_api_ids or api_cell is None:
            mismatches.append({"cell_id": cell_id, "reason": "verified_cell_missing_in_api_grid"})
            continue
        if cell_id in verified_sheet_ids:
            mismatches.append({"cell_id": cell_id, "reason": "duplicate_verified_workbook_cell"})
            continue
        verified_sheet_ids.add(cell_id)

        formula = row_vals[col_idx["Excel Formula"]]
        unit = str(api_cell.get("unit") or "")
        api_raw_val = Decimal(str(api_cell["value"]))
        api_scaled = api_raw_val if unit in DIMENSIONLESS_EXCEL_UNITS else (api_raw_val / Decimal("1000000"))
        tol = _display_precision_tolerance(unit)

        if not isinstance(formula, str) or not formula.startswith("="):
            mismatches.append({
                "cell_id": cell_id,
                "kpi": api_cell.get("metric_id"),
                "period": api_cell.get("fiscal_period"),
                "reason": "missing_excel_formula_on_verified_cell",
            })
            continue

        try:
            excel_val = evaluate_excel_formula(formula, cell_values)
        except Exception as exc:
            mismatches.append({
                "cell_id": cell_id,
                "kpi": api_cell.get("metric_id"),
                "period": api_cell.get("fiscal_period"),
                "formula": formula,
                "reason": f"formula_evaluation_error:{type(exc).__name__}:{exc}",
            })
            continue

        evaluated_count += 1
        if abs(excel_val - api_scaled) > tol:
            mismatches.append({
                "cell_id": cell_id,
                "kpi": api_cell.get("metric_id"),
                "period": api_cell.get("fiscal_period"),
                "formula": formula,
                "excel_value": str(excel_val.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)),
                "api_value": str(api_scaled.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)),
                "unit": unit,
                "reason": "excel_formula_disagrees_with_api",
            })

        # Verify LibreOffice cached recalculation value as well when LibreOffice ran.
        if ws_cached_grid is not None:
            lo_val = ws_cached_grid.cell(row=row_num, column=col_idx["Excel Formula"] + 1).value
            if lo_val is None or isinstance(lo_val, str):
                mismatches.append({
                    "cell_id": cell_id,
                    "formula": formula,
                    "libreoffice_value": lo_val,
                    "reason": "libreoffice_recalculation_error",
                })
            elif abs(Decimal(str(lo_val)) - api_scaled) > tol:
                mismatches.append({
                    "cell_id": cell_id,
                    "formula": formula,
                    "libreoffice_value": str(lo_val),
                    "api_value": str(api_scaled),
                    "reason": "libreoffice_disagrees_with_api",
                })

        # Check YoY Margin Change (pp) formula column when present!
        if "YoY Margin Change Formula (pp)" in col_idx:
            pp_formula = row_vals[col_idx["YoY Margin Change Formula (pp)"]]
            pp_api = api_cell.get("yoy_margin_change_pp_value")
            if pp_api is not None and not (isinstance(pp_formula, str) and pp_formula.startswith("=")):
                mismatches.append({"cell_id": cell_id, "reason": "missing_yoy_pp_formula"})
            elif isinstance(pp_formula, str) and pp_formula.startswith("=") and pp_api is not None:
                try:
                    pp_excel = evaluate_excel_formula(pp_formula, cell_values)
                    pp_evaluated_count += 1
                    if abs(pp_excel - Decimal(str(pp_api))) > Decimal("0.005"):
                        mismatches.append({
                            "cell_id": cell_id,
                            "formula": pp_formula,
                            "excel_pp": str(pp_excel),
                            "api_pp": str(pp_api),
                            "reason": "excel_pp_formula_disagrees_with_api",
                        })
                    if ws_cached_grid is not None:
                        cached_pp = ws_cached_grid.cell(row_num, col_idx["YoY Margin Change Formula (pp)"] + 1).value
                        if not isinstance(cached_pp, (int, float)) or abs(Decimal(str(cached_pp)) - Decimal(str(pp_api))) > Decimal("0.005"):
                            mismatches.append({"cell_id": cell_id, "reason": "libreoffice_pp_disagrees_with_api"})
                except Exception as exc:
                    mismatches.append({
                        "cell_id": cell_id,
                        "formula": pp_formula,
                        "reason": f"pp_formula_error:{exc}",
                    })

    for cell_id in sorted(verified_api_ids - verified_sheet_ids):
        mismatches.append({"cell_id": cell_id, "reason": "verified_api_cell_missing_in_workbook"})

    # Verify Margin Bridge sheet formulas when present (M12)!
    bridge_formulas_evaluated = 0
    if "Margin Bridge" in wb_formula.sheetnames:
        ws_mb = wb_formula["Margin Bridge"]
        ws_cached_mb = wb_cached["Margin Bridge"] if wb_cached is not None else None
        for r_idx in range(2, ws_mb.max_row + 1):
            label_cell = ws_mb.cell(row=r_idx, column=1).value
            val_cell = ws_mb.cell(row=r_idx, column=2).value
            f_cell = ws_mb.cell(row=r_idx, column=3).value
            if isinstance(f_cell, str) and f_cell.startswith("="):
                try:
                    ev_val = evaluate_excel_formula(f_cell, cell_values, default_sheet="Margin Bridge")
                    cell_values[("Margin Bridge", f"C{r_idx}")] = ev_val
                    bridge_formulas_evaluated += 1
                    if ws_cached_mb is not None:
                        cached_bridge_value = ws_cached_mb.cell(r_idx, 3).value
                        if not isinstance(cached_bridge_value, (int, float)) or abs(Decimal(str(cached_bridge_value)) - ev_val) > Decimal("0.00001"):
                            mismatches.append({"row": r_idx, "label": str(label_cell), "reason": "libreoffice_margin_bridge_disagrees"})
                    if isinstance(val_cell, (int, float)) and not isinstance(val_cell, bool):
                        if abs(ev_val - Decimal(str(val_cell))) > Decimal("0.05"):
                            mismatches.append({
                                "sheet": "Margin Bridge",
                                "row": r_idx,
                                "label": str(label_cell),
                                "formula": f_cell,
                                "excel_value": str(ev_val),
                                "stored_value": str(val_cell),
                                "reason": "margin_bridge_formula_disagrees",
                            })
                except Exception as exc:
                    mismatches.append({
                        "sheet": "Margin Bridge",
                        "row": r_idx,
                        "label": str(label_cell),
                        "formula": f_cell,
                        "reason": f"margin_bridge_formula_error:{exc}",
                    })

    return {
        "schema": "filingscope-xlsx-recalc-verification-v1",
        "libreoffice_recalculated": lo_bytes is not None,
        "formulas_evaluated": evaluated_count,
        "pp_formulas_evaluated": pp_evaluated_count,
        "bridge_formulas_evaluated": bridge_formulas_evaluated,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "passed": len(mismatches) == 0 and (evaluated_count > 0 or bridge_formulas_evaluated > 0),
    }
