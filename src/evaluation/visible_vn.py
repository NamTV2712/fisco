"""Check assertions in public VN Chat against independently scored cells and PDF quotes."""

import re
from decimal import Decimal, InvalidOperation


_DIGITS = r"\d+(?:[.,]\d+)*"
_NUMBER = rf"(?:[+\-−]?{_DIGITS}|\({_DIGITS}\))"
_VALUES = re.compile(
    rf"\bVND\s+(?P<prefix_value>{_NUMBER})(?:\s+(?P<scale>thousand|million|billion))?"
    rf"|(?<![\w.,])(?P<value>{_NUMBER})\s*(?P<unit>(?:triệu|nghìn|tỷ)\s+(?:đồng|VND)|đồng|VNĐ|VND|%|pp|bps)(?!\w)",
    re.I,
)
_SCALE = {"triệu": 6, "nghìn": 3, "tỷ": 9, "million": 6, "thousand": 3, "billion": 9}
_CITATION = re.compile(r"\[Source\s+(\d+)\]", re.I)


def quantities(text):
    """Read bilingual monetary and rate displays in the public answer, preserving scale and sign."""
    values = []
    for m in _VALUES.finditer(text):
        raw = (m["prefix_value"] or m["value"]).replace("−", "-")
        if raw.startswith("("):
            raw = "-" + raw[1:-1]
        unit = (m["unit"] or m["scale"] or "VND").casefold()
        if "," in raw and "." in raw:
            grouping = "," if raw.rfind(".") > raw.rfind(",") else "."
            raw = raw.replace(grouping, "")
        elif m["prefix_value"]:
            raw = raw.replace(",", "")
        elif unit.endswith(("đồng", "vnđ")):
            raw = raw.replace(".", "")
        elif unit not in {"%", "pp", "bps"} and re.fullmatch(r"[+-]?\d{1,3}([,.]\d{3})+", raw):
            raw = raw.replace(",", "").replace(".", "")
        try:
            number = Decimal(raw.replace(",", "."))
        except InvalidOperation:
            return []
        values.append((unit, number) if unit in {"%", "pp", "bps"} else
                      ("vnd", number.scaleb(_SCALE.get(unit.split()[0], 0))))
    return values


def _refs(line):
    return [int(n) for n in _CITATION.findall(line)]


def quotes_match(answer, sources):
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    if not lines or not sources:
        return False
    # A free-standing heading can identify the filing. All subsequent text must be sourced.
    if not _refs(lines[0]) and lines[0].endswith(":") and not re.search(r"[.!?]\s", lines[0]):
        lines = lines[1:]
    if len(lines) != len(sources):
        return False
    for line, source in zip(lines, sources, strict=True):
        quote = source.get("quoted_span") or ""
        citation = source.get("citation")
        if (not quote or not line.endswith(f"“{quote}”") or _refs(line) != [citation]
                or not re.search(rf"\b(?:trang|page)\s+{source.get('page')}\b", line, re.I)):
            return False
    return True


def visible_vn_answer_matches(case, result):
    """Run alongside the independent checks of operands, dates, scope and source coordinates."""
    answer = str(result.get("answer") or "").strip()
    lines = [s.strip() for s in answer.splitlines() if s.strip()]
    sources, cells = result.get("sources") or [], result.get("cells") or []
    if not lines:
        return False
    if result.get("status") in {"ABSTAIN", "UNSUPPORTED"}:
        return bool(re.search(r"không|chưa|thiếu|từ chối|chỉ công bố|chỉ hỗ trợ|"
                              r"\b(?:no|not|cannot|only|refus\w*)\b", lines[0], re.I))
    if case.get("kind") == "explanation" or not cells:
        return quotes_match(answer, sources)
    if result.get("prior_value") and result.get("current_value"):
        if len(lines) != 3:
            return False
        header = [field.strip() for field in lines[0].strip("|").split("|")]
        fields = [field.strip(" *") for field in lines[2].strip("|").split("|")]
        if len(fields) != 6 or header[2:4] != [case.get("prior_period"), case.get("current_period")]:
            return False
        for field, operand in zip(fields[2:4], (result["prior_value"], result["current_value"]), strict=True):
            if quantities(field) != quantities(operand["display_value"]) or _refs(field) != operand["citations"]:
                return False
        change = result["change"]
        deltas = " ".join(change.get(k) or "" for k in ("delta_display", "delta_bps_display", "pct_change_display"))
        if result.get("status") == "PARTIAL" and not re.fullmatch(
            r"(?:Thiếu giải thích khớp phạm vi [\w-]+|No [\w-]+-scope explanation verified) \(PARTIAL\)", fields[5], re.I
        ):
            return False
        return result["ticker"] in fields[0] and quantities(fields[4]) == quantities(deltas)
    if len(cells) > 1 and case.get("expected_operands"):
        if len(lines) != len(cells) + 2:
            return False
        for line, cell in zip(lines[1:-1], cells, strict=True):
            if (cell["ticker"] not in line or cell["fiscal_period"] not in line
                    or quantities(line) != quantities(cell["display_value"])):
                return False
        return quantities(lines[-1]) == [("vnd", Decimal(case["expected_delta"]))]
    cell = cells[0]
    values = quantities(lines[0])
    expected = case.get("value", case.get("expected_value"))
    if case.get("expected_display"):
        expected_values = quantities(case["expected_display"])
    elif expected is not None and case.get("unit", case.get("expected_unit")) == "VND":
        expected_values = [("vnd", Decimal(str(expected)))]
    else:
        expected_values = quantities(cell.get("display_value") or "")
    if not values or values != expected_values:
        return False
    if not all(v and v in lines[0] for v in (cell.get("ticker"), cell.get("fiscal_period"))):
        return False
    if len(lines) > 2 or re.search(r"[.!?]\s+\w", lines[0].replace("**.", "")):
        return False
    if len(lines) == 2:
        footer = lines[1]
        if footer.startswith(("Công thức", "Shared formula", "Định nghĩa", "Definition")):
            operands, refs = quantities(footer), _refs(footer)
            if not operands or len(operands) != len(refs) or any(n < 1 or n > len(sources) for n in refs):
                return False
            for operand, n in zip(operands, refs, strict=True):
                source = sources[n-1]
                printed = quantities((source.get("quoted_span") or "").rsplit(":", 1)[-1])
                if len(printed) != 1:
                    return False
                unit, value = printed[0]
                if source.get("concept_id") in {"VAS:B02:11", "VAS:B03_TCTD:B03_VIII"}:
                    value = abs(value)
                if (unit, value) != operand:
                    return False
            return True
        if not footer.startswith(("Ô trong bảng:", "Table cell:", "Trích dẫn gốc:", "Source excerpt:")) or len(sources) != 1:
            return False
        if footer.split(":", 1)[1].strip().removeprefix("“").removesuffix("”") != sources[0].get("quoted_span"):
            return False
        # The cell can be printed as an expense deduction while the canonical amount is positive.
        raw_values = quantities(footer.rsplit(":", 1)[-1])
        if raw_values and values[0][0] == "vnd" and any(u != "vnd" or abs(v) != abs(values[0][1]) for u, v in raw_values):
            return False
    return bool(sources) and _refs(lines[0]) == [sources[0].get("citation")]
