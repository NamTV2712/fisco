"""A versioned, lazy parent/child index into the frozen PDF corpus.

Parents are statement or discussion pages. Children retain the original row,
column header and chunk IDs, so no re-embedding or rewriting of P1 is needed.
"""

from collections import defaultdict
from functools import lru_cache
import re

from src.ingestion.statement_blocks import STATEMENT_TITLE, statement_rows


class FilingSectionIndex:
    version = "filing-sections-v1"

    def __init__(self, chunks):
        self.pages = defaultdict(dict)
        for chunk in chunks:
            doc, pg = chunk.get("document_id"), chunk.get("page_number")
            if doc and isinstance(pg, int):
                self.pages[doc].setdefault(pg, []).append(chunk)

    @lru_cache(maxsize=32)
    def _parents(self, document):
        result = []
        for pg, chunks in self.pages.get(document, {}).items():
            lines, rows = statement_rows(chunks)
            if rows:
                titles = tuple(l.text for l in lines if STATEMENT_TITLE.search(l.text))
                result.append((pg, titles, rows))
        return result

    def retrieve(self, scope, spec, *, top_k):
        ranked = []
        metric = "gross" if spec.metric_id == "gross_margin" else "operating"
        for doc in scope.documents:
            for pg, titles, rows in self._parents(doc):
                eligible = [r for r in rows if spec.prior_year in r.years and spec.target_year in r.years]
                labels = {r.label.lower() for r in eligible}
                direct = any(re.fullmatch(metric + r"(?: profit| income)? margin", l) for l in labels)
                stmt = any("statement" in title.lower() for title in titles)
                component = bool(labels & {"net sales", "revenues", "total revenues"}) and bool(
                    labels & ({"gross profit"} if metric == "gross" else {"operating income", "income from operations"}))
                financial = spec.has_applicability_condition and {"discount revenue", "pretax income"} <= labels
                if direct or stmt and (component or financial):
                    ranked.append((not direct, not stmt, f"_{spec.target_year}_" not in doc, doc, pg))
        result = []
        for _, _, _, doc, pg in sorted(ranked):
            for ch in sorted(self.pages[doc][pg], key=lambda c: c["chunk_id"]):
                if scope.contains(ch):
                    result.append(ch)
                    if len(result) == top_k:
                        return result
        return result
