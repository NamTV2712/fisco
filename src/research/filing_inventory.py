"""Versioned fiscal-period document inventory and subset corpus manifests (WP2).

Derives auditable registrant, form, fiscal-year, reporting-end-date, quarter,
and statement-availability metadata from verified filing content (with native
PDFium cover recovery before OCR), without modifying frozen source artifacts.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from src.decision.financial_question_plan import FinancialQuestionPlan
from src.research.corpus_map import CorpusMap
from src.retrieval.pdf_page_cache import FrozenPdfPages

FILING_INVENTORY_SCHEMA_VERSION = "fisco-filing-inventory-v1"
SUBSET_MANIFEST_SCHEMA_VERSION = "fisco-subset-corpus-manifest-v1"

_MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
_MONTH_MAP = {m: idx + 1 for idx, m in enumerate(_MONTHS)}
_MONTH_MAP.update({m[:3]: idx + 1 for idx, m in enumerate(_MONTHS)})
_MONTH_PAT = "|".join(sorted(_MONTH_MAP, key=len, reverse=True))

_DATE_TEXT_RE = re.compile(
    rf"\b({_MONTH_PAT})\.?\s+([1-9]|[12]\d|3[01])(?:st|nd|rd|th)?,?\s+((?:19|20)\d{{2}})\b",
    re.I,
)
_FY_ENDED_RE = re.compile(
    rf"\bfor\s+the\s+(?:fiscal\s+)?year\s+ended\s+(?:on\s+)?({_MONTH_PAT})\.?\s+([1-9]|[12]\d|3[01]),?\s+((?:19|20)\d{{2}})\b",
    re.I,
)
_Q_ENDED_RE = re.compile(
    rf"\bfor\s+the\s+(?:quarterly\s+period|quarter)\s+ended\s+(?:on\s+)?({_MONTH_PAT})\.?\s+([1-9]|[12]\d|3[01]),?\s+((?:19|20)\d{{2}})\b",
    re.I,
)
_EVENT_DATE_RE = re.compile(
    rf"\bdate\s+of\s+report(?:\s*\([^)]*\))?\s*:?\s*({_MONTH_PAT})\.?\s+([1-9]|[12]\d|3[01]),?\s+((?:19|20)\d{{2}})\b",
    re.I,
)
_FORM_10K_RE = re.compile(r"\bFORM\s+10\s*[-–]?\s*K(?P<amend>/A)?\b", re.I)
_FORM_10Q_RE = re.compile(r"\bFORM\s+10\s*[-–]?\s*Q(?P<amend>/A)?\b", re.I)
_FORM_8K_RE = re.compile(r"\bFORM\s+8\s*[-–]?\s*K(?P<amend>/A)?\b", re.I)
_FORM_20F_RE = re.compile(r"\bFORM\s+20\s*[-–]?\s*F(?P<amend>/A)?\b", re.I)
_EARNINGS_RE = re.compile(
    r"\b(?:for\s+immediate\s+release|exhibit\s+99\.1|reports\s+(?:first|second|third|fourth|q[1-4]|fiscal)\b.*results)\b",
    re.I,
)
_QUARTER_WORD_MAP = {
    "first": 1, "1st": 1, "q1": 1,
    "second": 2, "2nd": 2, "q2": 2,
    "third": 3, "3rd": 3, "q3": 3,
    "fourth": 4, "4th": 4, "q4": 4,
}
_QUARTER_MENTION_RE = re.compile(
    r"\b(first|second|third|fourth|1st|2nd|3rd|4th)[\s-]+quarter\b|\bQ([1-4])\s*(?:FY|20\d{2})\b|\b(?:FY)?20\d{2}\s*Q([1-4])\b",
    re.I,
)
_STMT_FAMILY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("income_statement", re.compile(
        r"consolidated\s+(?:condensed\s+)?statements?\s+of\s+(?:operations|income|earnings|comprehensive\s+(?:income|earnings))"
        r"|consolidated\s+income\s+statements?",
        re.I,
    )),
    ("balance_sheet", re.compile(
        r"(?:condensed\s+)?consolidated\s+balance\s+sheets?"
        r"|(?:condensed\s+)?consolidated\s+statements?\s+of\s+financial\s+position",
        re.I,
    )),
    ("cash_flow_statement", re.compile(
        r"(?:condensed\s+)?consolidated\s+statements?\s+of\s+cash\s+flows?",
        re.I,
    )),
)


def _normalize_cover_text(text: str) -> str:
    # Fix split-letter PDF artifacts like "JUL Y 29, 2023" or "JANUAR Y 1, 2023"
    cleaned = re.sub(r"\b(JANUAR|FEBRUAR|JUL)\s+Y\b", r"\1Y", text, flags=re.I)
    cleaned = re.sub(r"\b(DECEMBE|NOVEMBE|OCTOBE|SEPTEMBE)\s+R\b", r"\1R", cleaned, flags=re.I)
    return " ".join(cleaned.split())


def _parse_date_match(match: re.Match[str] | None) -> date | None:
    if match is None:
        return None
    month = _MONTH_MAP.get(match.group(1).casefold())
    if month is None:
        return None
    try:
        return date(int(match.group(3)), month, int(match.group(2)))
    except ValueError:
        return None


def _normalize_form(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"[^A-Z0-9/]", "", str(raw).upper())
    if cleaned.startswith("10K"):
        return "10-K"
    if cleaned.startswith("10Q"):
        return "10-Q"
    if cleaned.startswith("8K"):
        return "8-K"
    if cleaned.startswith("20F"):
        return "20-F"
    if cleaned.startswith("40F"):
        return "40-F"
    if "EARNINGS" in cleaned:
        return "EARNINGS"
    return None


class FilingDocumentRecord(BaseModel):
    """Auditable verified fiscal identity for one authorized document."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    document_id: str = Field(min_length=1)
    pdf_sha256: str | None = None
    registrant_name: str | None = None
    company_entity_ids: tuple[str, ...] = ()
    filing_form: str | None = None
    fiscal_year_label: int | None = None
    reporting_end_date: date | None = None
    fiscal_quarter: int | None = None
    statement_availability: dict[str, tuple[int, ...]] = Field(default_factory=dict)
    comparative_periods: tuple[str, ...] = ()
    filing_date: date | None = None
    is_amended: bool = False
    is_restated: bool = False
    metadata_source: str = "chunk_corroborated"
    conflicts: tuple[str, ...] = ()


class FilingDocumentInventory(BaseModel):
    """Versioned inventory of all authorized documents in a corpus."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = FILING_INVENTORY_SCHEMA_VERSION
    records: dict[str, FilingDocumentRecord] = Field(default_factory=dict)

    def get(self, document_id: str) -> FilingDocumentRecord | None:
        return self.records.get(document_id)

    @classmethod
    def build(
        cls,
        pages: FrozenPdfPages,
        chunks: Iterable[Mapping[str, Any]] = (),
        *,
        corpus_map: CorpusMap | None = None,
    ) -> FilingDocumentInventory:
        chunk_meta: dict[str, dict[str, Any]] = {}
        for ch in chunks:
            doc = ch.get("document_id") or ch.get("doc_name")
            if not isinstance(doc, str) or not doc:
                continue
            rec = chunk_meta.setdefault(doc, {
                "companies": set(),
                "forms": set(),
                "periods": set(),
                "filing_dates": set(),
            })
            if comp := (ch.get("company") or ch.get("company_name") or ch.get("issuer")):
                rec["companies"].add(str(comp))
            if form := (ch.get("doc_type") or ch.get("form_type") or ch.get("form")):
                norm = _normalize_form(str(form))
                if norm:
                    rec["forms"].add(norm)
            for key in ("reporting_periods", "filing_periods", "fiscal_period", "reporting_period"):
                val = ch.get(key)
                if isinstance(val, (list, tuple)):
                    rec["periods"].update(str(v) for v in val if v)
                elif val:
                    rec["periods"].add(str(val))
            if fd := (ch.get("filing_date") or ch.get("published_at")):
                rec["filing_dates"].add(str(fd)[:10])

        doc_ids = sorted(set(pages.pdf_sha256) | set(pages._page_numbers) | set(chunk_meta))
        corpus_docs = {d.document_id: d for d in corpus_map.documents} if corpus_map is not None else {}
        records: dict[str, FilingDocumentRecord] = {}

        for doc_id in doc_ids:
            meta = chunk_meta.get(doc_id, {"companies": set(), "forms": set(), "periods": set(), "filing_dates": set()})
            c_doc = corpus_docs.get(doc_id)

            # Inspect cover pages (p0, p1) with native PDFium recovery when cached p0 is empty/short
            p0 = pages.get(doc_id, 0) or ""
            p1 = pages.get(doc_id, 1) or ""
            metadata_source = "cached_cover"
            if len(p0.strip()) < 120:
                recovered = pages.recover_page_text(doc_id, 0)
                if recovered is not None and len(recovered.text.strip()) >= 40:
                    p0 = recovered.text
                    metadata_source = recovered.method
                elif len(p1.strip()) >= 40:
                    metadata_source = "cached_page1"
                else:
                    metadata_source = "chunk_corroborated"
            cover_text = _normalize_cover_text(p0 + "\n" + p1[:1800])

            # 1. Detect form & amendment status from verified cover text
            filing_form: str | None = None
            is_amended = False
            if m := _FORM_10K_RE.search(cover_text):
                filing_form = "10-K"
                is_amended = bool(m.group("amend"))
            elif m := _FORM_10Q_RE.search(cover_text):
                filing_form = "10-Q"
                is_amended = bool(m.group("amend"))
            elif m := _FORM_8K_RE.search(cover_text):
                filing_form = "8-K"
                is_amended = bool(m.group("amend"))
            elif m := _FORM_20F_RE.search(cover_text):
                filing_form = "20-F"
                is_amended = bool(m.group("amend"))
            elif _EARNINGS_RE.search(cover_text):
                filing_form = "EARNINGS"

            conflicts: list[str] = []
            chunk_forms = meta["forms"]
            if filing_form is None and len(chunk_forms) == 1:
                filing_form = next(iter(chunk_forms))
            elif filing_form is not None and chunk_forms and filing_form not in chunk_forms:
                # Earnings releases often filed as Exhibit 99.1 under 8-K or tagged EARNINGS
                if not ({filing_form} | chunk_forms <= {"8-K", "EARNINGS"}):
                    conflicts.append(f"form_conflict:cover={filing_form},chunk={sorted(chunk_forms)}")

            # 2. Extract reporting_end_date from cover text
            reporting_end_date: date | None = None
            filing_date: date | None = None
            if m_fy := _FY_ENDED_RE.search(cover_text):
                reporting_end_date = _parse_date_match(m_fy)
            elif m_q := _Q_ENDED_RE.search(cover_text):
                reporting_end_date = _parse_date_match(m_q)
            elif m_ev := _EVENT_DATE_RE.search(cover_text):
                filing_date = _parse_date_match(m_ev)
                reporting_end_date = filing_date

            # 3. Statement availability & comparative periods from verified statement pages
            stmt_avail: dict[str, list[int]] = {
                "income_statement": [],
                "balance_sheet": [],
                "cash_flow_statement": [],
            }
            stmt_years: set[int] = set()
            is_restated = False
            for pg, _kind in pages.statements.get(doc_id, ()):
                stxt = pages.get(doc_id, pg) or ""
                head = " ".join(stxt[:650].split())
                if re.search(r"\b(?:restated|as\s+restated)\b", head, re.I):
                    is_restated = True
                for fam, pat in _STMT_FAMILY_PATTERNS:
                    if pat.search(head):
                        stmt_avail[fam].append(pg)
                        break
                # Extract top comparative column years from statement header
                for line in stxt.splitlines()[:16]:
                    yrs = [int(y) for y in re.findall(r"\b((?:19|20)\d{2})\b", line)]
                    if 2 <= len(yrs) <= 4 and all(1995 <= y <= 2035 for y in yrs):
                        if yrs == sorted(yrs, reverse=True) or yrs == sorted(yrs):
                            stmt_years.update(yrs)
                            break

            # 4. Extract fiscal quarter (only for 10-Q or quarterly EARNINGS)
            fiscal_quarter: int | None = None
            if filing_form in {"10-Q", "EARNINGS"}:
                if m_qm := _QUARTER_MENTION_RE.search(cover_text):
                    if m_qm.group(1):
                        fiscal_quarter = _QUARTER_WORD_MAP.get(m_qm.group(1).casefold())
                    elif m_qm.group(2):
                        fiscal_quarter = int(m_qm.group(2))
                    elif m_qm.group(3):
                        fiscal_quarter = int(m_qm.group(3))
                # Corroborate with chunk periods or filename discovery hint ONLY if consistent with 10-Q/EARNINGS
                if fiscal_quarter is None:
                    q_from_meta = re.search(r"Q([1-4])\b", " ".join(meta["periods"]), re.I)
                    if q_from_meta:
                        fiscal_quarter = int(q_from_meta.group(1))
                if fiscal_quarter is None and (m_fn_q := re.search(r"(?:19|20)\d{2}Q([1-4])(?:_|$)", doc_id, re.I)):
                    # Verify against statement duration header ("Three Months Ended" / "Six Months" / "Nine Months")
                    # on first available statement page so filename is corroborated
                    cand_q = int(m_fn_q.group(1))
                    if cand_q == 1 or any(
                        re.search(r"\b(?:three|six|nine)\s+months\s+ended\b", (pages.get(doc_id, pg) or "")[:900], re.I)
                        for pg, _ in pages.statements.get(doc_id, ())[:2]
                    ) or filing_form == "EARNINGS":
                        fiscal_quarter = cand_q

            # 5. Resolve fiscal_year_label (corroborating cover date, statement columns, and chunk metadata)
            chunk_years = sorted({
                int(m.group(1))
                for p in meta["periods"]
                for m in re.finditer(r"\b((?:19|20)\d{2})\b", p)
            })
            fiscal_year_label: int | None = None
            if reporting_end_date is not None:
                # 52/53-week calendars ending Jan 1-7 (e.g. Jan 1, 2023) often label the FY as (year - 1)
                # when corroborated by statement column headers (2022, 2021, 2020) or chunk metadata.
                if (
                    filing_form == "10-K"
                    and reporting_end_date.month == 1
                    and reporting_end_date.day <= 7
                    and (
                        (stmt_years and max(stmt_years) == reporting_end_date.year - 1)
                        or (len(chunk_years) == 1 and chunk_years[0] == reporting_end_date.year - 1)
                    )
                ):
                    fiscal_year_label = reporting_end_date.year - 1
                elif (
                    filing_form == "10-Q"
                    and len(chunk_years) == 1
                    and abs(chunk_years[0] - reporting_end_date.year) <= 1
                ):
                    # Retail fiscal years like Best Buy FY2024 Q2 ending July 29, 2023!
                    fiscal_year_label = chunk_years[0]
                else:
                    fiscal_year_label = reporting_end_date.year
                    if (
                        len(chunk_years) == 1
                        and chunk_years[0] != reporting_end_date.year
                        and abs(chunk_years[0] - reporting_end_date.year) > 1
                    ):
                        conflicts.append(
                            f"fiscal_year_conflict:cover_end={reporting_end_date.isoformat()},chunk={chunk_years[0]}"
                        )
            elif len(chunk_years) == 1:
                fiscal_year_label = chunk_years[0]
            elif stmt_years:
                fiscal_year_label = max(stmt_years)

            # Handle earnings release reporting year from cover text if reporting_end_date missing
            if fiscal_year_label is None and (m_yr := re.search(r"\b(?:fiscal\s+)?((?:19|20)\d{2})\b", cover_text, re.I)):
                fiscal_year_label = int(m_yr.group(1))

            # Build comparative_periods
            comp_periods: list[str] = []
            if fiscal_year_label is not None:
                if fiscal_quarter is not None:
                    comp_periods.append(f"Q{fiscal_quarter} FY{fiscal_year_label}")
                    comp_periods.append(f"Q{fiscal_quarter} FY{fiscal_year_label - 1}")
                else:
                    comp_periods.append(f"FY{fiscal_year_label}")
            for yr in sorted(stmt_years, reverse=True):
                if fiscal_quarter is None:
                    lbl = f"FY{yr}"
                    if lbl not in comp_periods:
                        comp_periods.append(lbl)

            # Parse filing date from chunks if not found on cover
            if filing_date is None and len(meta["filing_dates"]) == 1:
                try:
                    filing_date = date.fromisoformat(next(iter(meta["filing_dates"])))
                except ValueError:
                    pass

            registrant = next(iter(sorted(meta["companies"])), None)
            if registrant is None and c_doc is not None and c_doc.company_names:
                registrant = c_doc.company_names[0]

            records[doc_id] = FilingDocumentRecord(
                document_id=doc_id,
                pdf_sha256=pages.pdf_sha256.get(doc_id),
                registrant_name=registrant,
                company_entity_ids=c_doc.company_entity_ids if c_doc is not None else (),
                filing_form=filing_form,
                fiscal_year_label=fiscal_year_label,
                reporting_end_date=reporting_end_date,
                fiscal_quarter=fiscal_quarter,
                statement_availability={k: tuple(sorted(set(v))) for k, v in stmt_avail.items()},
                comparative_periods=tuple(comp_periods),
                filing_date=filing_date,
                is_amended=is_amended,
                is_restated=is_restated,
                metadata_source=metadata_source,
                conflicts=tuple(conflicts),
            )
        return cls(records=records)

    def rank_documents(
        self,
        plan: FinancialQuestionPlan,
        authorized_documents: Sequence[str],
    ) -> tuple[str, ...]:
        """Rank ONLY authorized documents using verified fiscal metadata and question semantics."""
        if not authorized_documents:
            return ()
        req_forms = set(plan.filing_form_constraints)
        req_periods = set(plan.periods)
        all_req_periods = set(plan.periods) | set(plan.opening_periods)
        req_years = sorted({
            int(m.group(1))
            for p in all_req_periods
            for m in re.finditer(r"FY((?:19|20)\d{2})", p)
        })
        latest_req_year = req_years[-1] if req_years else None
        req_quarters = sorted({
            (int(m.group(1)), int(m.group(2)))
            for p in req_periods
            for m in re.finditer(r"Q([1-4])\s+FY((?:19|20)\d{2})", p)
        })
        wants_quarter = bool(req_quarters)
        wanted_families = {
            slot.statement_family
            for slot in plan.required_inputs
            if slot.statement_family in {"income_statement", "balance_sheet", "cash_flow_statement"}
        } | (set(plan.source_constraints) & {"income_statement", "balance_sheet", "cash_flow_statement"})

        def _score(doc_id: str) -> tuple[int, int, int, int, int, int, int, str]:
            rec = self.records.get(doc_id)
            if rec is None:
                return (0, 0, 0, 0, 0, 0, 0, doc_id)
            # 1. Explicit form match
            form_score = 0
            if req_forms:
                if rec.filing_form in req_forms:
                    form_score = 3
                elif "EARNINGS" in req_forms and rec.filing_form == "8-K":
                    form_score = 2
                else:
                    form_score = -2

            # 2. Exact quarter+year match (when quarterly requested)
            quarter_score = 0
            if wants_quarter:
                if rec.fiscal_quarter is not None and rec.fiscal_year_label is not None:
                    if (rec.fiscal_quarter, rec.fiscal_year_label) in req_quarters:
                        quarter_score = 4
                    elif rec.fiscal_year_label in req_years:
                        quarter_score = 1
                elif rec.filing_form == "10-K" and rec.fiscal_year_label in req_years:
                    quarter_score = 1
            else:
                # Prefer annual 10-K over 10-Q/8-K/EARNINGS for annual questions unless form specified
                if rec.filing_form == "10-K":
                    quarter_score = 2
                elif rec.filing_form in {"EARNINGS", "8-K"} and not req_forms:
                    quarter_score = 0
                else:
                    quarter_score = 1

            # 3. Exact match to latest explicitly requested fiscal year
            latest_year_score = 0
            if latest_req_year is not None and rec.fiscal_year_label is not None:
                if rec.fiscal_year_label == latest_req_year:
                    latest_year_score = 4
                elif rec.fiscal_year_label in req_years:
                    latest_year_score = 2
                elif f"FY{latest_req_year}" in rec.comparative_periods:
                    latest_year_score = 3
                elif rec.fiscal_year_label > latest_req_year:
                    # Newer comparative filing can still hold historical years, but prefer matching year first
                    latest_year_score = 1 if (rec.fiscal_year_label - latest_req_year) <= 2 else -1
                else:
                    # Older filing cannot contain newer requested fiscal years
                    latest_year_score = -3

            # 4. Comparative period coverage count
            comp_cov = sum(1 for p in all_req_periods if p in rec.comparative_periods)

            # 5. Required statement family availability
            stmt_cov = sum(
                1 for fam in wanted_families if rec.statement_availability.get(fam)
            )

            # 6. Recency tie-breaker using verified fiscal year label
            fy_tie = rec.fiscal_year_label or 0
            # 7. Prefer conflict-free records
            clean_tie = 0 if rec.conflicts else 1
            return (form_score, quarter_score, latest_year_score, comp_cov, stmt_cov, clean_tie, fy_tie, doc_id)

        return tuple(sorted(authorized_documents, key=_score, reverse=True))


def build_subset_manifest(
    corpus_dir: Path,
    chunks: Sequence[Mapping[str, Any]],
    vectors: Any,
    *,
    inventory: FilingDocumentInventory | None = None,
) -> dict[str, Any]:
    """Build a separately hashed subset manifest preserving the parent index_manifest.json unchanged."""
    parent_index = corpus_dir / "index_manifest.json"
    run_manifest_path = corpus_dir / "run_manifest.json"
    embed_manifest_path = corpus_dir / "embedding_manifest.json"

    parent_data = json.loads(parent_index.read_bytes()) if parent_index.is_file() else {}
    run_data = json.loads(run_manifest_path.read_bytes()) if run_manifest_path.is_file() else {}
    embed_data = json.loads(embed_manifest_path.read_bytes()) if embed_manifest_path.is_file() else {}

    vector_shape = tuple(getattr(vectors, "shape", (len(chunks), parent_data.get("vector_dimension", 0))))
    actual_points = len(chunks)
    if vector_shape and vector_shape[0] != actual_points:
        raise ValueError(f"Subset vector rows ({vector_shape[0]}) != chunk count ({actual_points})")
    vector_dim = int(vector_shape[1]) if len(vector_shape) >= 2 else int(parent_data.get("vector_dimension", 0))

    doc_ids = sorted({str(c.get("document_id") or c.get("doc_name")) for c in chunks})
    pdf_hashes = {
        doc: run_data.get("pdf_sha256", {}).get(doc)
        for doc in doc_ids
    }
    chunk_digest = hashlib.sha256(
        "\n".join(str(c.get("chunk_id") or idx) for idx, c in enumerate(chunks)).encode("utf-8")
    ).hexdigest()
    vec_bytes = vectors.tobytes() if hasattr(vectors, "tobytes") else b""
    vec_digest = hashlib.sha256(vec_bytes).hexdigest() if vec_bytes else None

    manifest = {
        "schema_version": SUBSET_MANIFEST_SCHEMA_VERSION,
        "corpus_dir": corpus_dir.as_posix(),
        "parent_index_id": parent_data.get("index_id"),
        "parent_point_count": parent_data.get("point_count"),
        "parent_index_manifest_sha256": (
            hashlib.sha256(parent_index.read_bytes()).hexdigest() if parent_index.is_file() else None
        ),
        "actual_point_count": actual_points,
        "vector_dimension": vector_dim,
        "document_count": len(doc_ids),
        "documents": doc_ids,
        "pdf_sha256": pdf_hashes,
        "extracted_page_cache_sha256": run_data.get("extracted_page_cache_sha256"),
        "embedding_revision": embed_data.get("embedding_revision") or embed_data.get("model_revision"),
        "chunk_roster_sha256": chunk_digest,
        "vectors_sha256": vec_digest,
        "inventory_document_count": len(inventory.records) if inventory is not None else len(doc_ids),
    }
    manifest["subset_manifest_sha256"] = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    return manifest
