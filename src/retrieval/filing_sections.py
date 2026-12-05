"""A versioned, lazy parent/child index into the frozen PDF corpus (M3 structural v2).

Parents are statement or discussion pages carrying table headers, row groups,
units, evidence lines, and footnote references. Children retain the original row,
column header, and chunk IDs, so no re-embedding or rewriting of P1 is needed.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import re
from typing import Any, Sequence

from src.ingestion.statement_blocks import STATEMENT_TITLE, statement_rows


_UNIT_LINE_RE = re.compile(
    r"\b(?:in\s+)?(thousands|millions|billions)\b|\b(?:USD|EUR|GBP|CAD)\b|\$",
    re.I,
)
_ROW_GROUP_RE = re.compile(
    r"^(?:assets|current assets|non[- ]?current assets|liabilities|current liabilities|"
    r"non[- ]?current liabilities|(?:stockholders['’]?|shareholders['’]?)\s+equity|"
    r"operating activities|investing activities|financing activities|"
    r"revenues?|costs? and expenses|operating expenses):?$",
    re.I,
)
_NOTE_REF_RE = re.compile(r"\((?:see\s+)?note\s+\d+[a-z]?\)|\([a-z]\)", re.I)
_SECTION_HEADING_RE = re.compile(
    r"^(?:ITEM\s+\d+[A-Z]?\.?|NOTE\s+\d+\b|PART\s+[IVX]+\b|[A-Z][A-Z0-9 ,&/\-]{4,60})$"
)
_ANAPHORIC_START_RE = re.compile(
    r"^(?:this|these|that|those|such)\s+(?:increase|decrease|decline|growth|change|reduction|improvement|expansion|drop|factors?|trends?|results?|drivers?)\b"
    r"|^the\s+(?:increase|decrease|decline|growth|change)\s+(?:was|were|is|reflects|primarily)\b",
    re.I,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(])")


@dataclass(frozen=True)
class StructuralParent:
    """One physical statement or discussion page with preserved table structure."""

    document_id: str
    page_number: int
    titles: tuple[str, ...]
    units: tuple[str, ...]
    row_groups: tuple[str, ...]
    notes: tuple[str, ...]
    rows: tuple[Any, ...]
    child_chunk_ids: tuple[str, ...]


def split_section_paragraphs(text: str) -> list[str]:
    """Split prose into section-bounded paragraphs without merging across section headings."""
    paragraphs: list[str] = []
    current: list[str] = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        if _SECTION_HEADING_RE.match(line) and len(line.split()) <= 10:
            if current:
                paragraphs.append(" ".join(current))
                current = []
            paragraphs.append(line)
            continue
        current.append(line)
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs


def expand_anaphoric_passage(chunk_text: str, matched_sentence: str) -> str:
    """Attach the immediately preceding sentence in the same section paragraph when anaphoric."""
    target = " ".join(matched_sentence.split())
    if not target or not _ANAPHORIC_START_RE.match(target):
        return target
    for para in split_section_paragraphs(chunk_text):
        if _SECTION_HEADING_RE.match(para) and len(para.split()) <= 10:
            continue
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(para) if s.strip()]
        for idx, sent in enumerate(sentences):
            if target in sent or sent == target:
                if idx > 0:
                    prev = sentences[idx - 1]
                    if not (_SECTION_HEADING_RE.match(prev) and len(prev.split()) <= 10):
                        return f"{prev} {sent}"
                return sent
    return target


class FilingSectionIndex:
    version = "filing-sections-v2"

    def __init__(self, chunks: Sequence[dict[str, Any]]):
        self.pages: dict[str, dict[int, list[dict[str, Any]]]] = defaultdict(dict)
        for chunk in chunks:
            doc, pg = chunk.get("document_id"), chunk.get("page_number")
            if doc and isinstance(pg, int):
                self.pages[doc].setdefault(pg, []).append(chunk)

    @lru_cache(maxsize=64)
    def _parents(self, document: str) -> tuple[StructuralParent, ...]:
        result: list[StructuralParent] = []
        for pg, chunks in sorted(self.pages.get(document, {}).items()):
            ordered = sorted(chunks, key=lambda c: c["chunk_id"])
            lines, rows = statement_rows(ordered)
            if not rows:
                continue
            titles = tuple(l.text for l in lines if STATEMENT_TITLE.search(l.text))
            units = tuple(dict.fromkeys(l.text for l in lines[:18] if _UNIT_LINE_RE.search(l.text)))
            row_groups = tuple(dict.fromkeys(l.text.rstrip(":") for l in lines if _ROW_GROUP_RE.match(l.text.strip())))
            notes = tuple(dict.fromkeys(m.group(0) for l in lines for m in _NOTE_REF_RE.finditer(l.text)))
            result.append(
                StructuralParent(
                    document_id=document,
                    page_number=pg,
                    titles=titles,
                    units=units,
                    row_groups=row_groups,
                    notes=notes,
                    rows=tuple(rows),
                    child_chunk_ids=tuple(c["chunk_id"] for c in ordered),
                )
            )
        return tuple(result)

    def parents_for_document(self, document: str) -> tuple[StructuralParent, ...]:
        """Expose parsed structural parent metadata for inspection and testing."""
        return self._parents(document)

    def retrieve(self, scope: Any, spec: Any, *, top_k: int) -> list[dict[str, Any]]:
        ranked = []
        metric = "gross" if spec.metric_id == "gross_margin" else "operating"
        for doc in scope.documents:
            for parent in self._parents(doc):
                eligible = [r for r in parent.rows if spec.prior_year in r.years and spec.target_year in r.years]
                labels = {r.label.lower() for r in eligible}
                direct = any(re.fullmatch(metric + r"(?: profit| income)? margin", l) for l in labels)
                stmt = any("statement" in title.lower() for title in parent.titles)
                has_unit = bool(parent.units)
                component = bool(labels & {"net sales", "revenues", "total revenues"}) and bool(
                    labels & ({"gross profit"} if metric == "gross" else {"operating income", "income from operations"})
                )
                financial = spec.has_applicability_condition and {"discount revenue", "pretax income"} <= labels
                if direct or stmt and (component or financial):
                    ranked.append((not direct, not stmt, not has_unit, f"_{spec.target_year}_" not in doc, doc, parent.page_number))
        result: list[dict[str, Any]] = []
        for _, _, _, _, doc, pg in sorted(ranked):
            for ch in sorted(self.pages[doc][pg], key=lambda c: c["chunk_id"]):
                if scope.contains(ch):
                    result.append(ch)
                    if len(result) == top_k:
                        return result
        return result
