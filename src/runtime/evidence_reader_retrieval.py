"""Scoped physical-page retrieval, BM25/section-note ranking, and follow-up search for the Evidence-Gated LLM Reader."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from typing import Any, Callable, Sequence

from src.research.filing_scope import FilingScope, _normalize_form
from src.runtime.evidence_reader_verifier import _BM25_STOPWORDS, _normalize_punct

# ---------------------------------------------------------------------------
# Scoped Physical-Page Candidate Retrieval
# ---------------------------------------------------------------------------

def _narrow_scope_documents(scope: FilingScope, question: str, retriever: Any = None) -> tuple[str, ...]:
    """Order and filter authorized documents using verified fiscal metadata and explicit form constraints."""
    docs = tuple(d for d in scope.documents if scope.pinned_document in (None, d)
                 and (scope.allowed_documents is None or d in scope.allowed_documents))
    if not docs:
        return ()
    core = question.split("Filing context:", 1)[0]
    get = getattr(retriever, "get_document_metadata", None)
    metadata = {d: (get(d) or {}) if callable(get) else {} for d in docs}
    forms: set[str] = set()
    if re.search(r"\bearnings\s+release\b", core, re.I):
        forms.update(("8K", "EARNINGS"))
    if re.search(r"\b10[- ]?k\b", core, re.I):
        forms.add("10K")
    if re.search(r"\b10[- ]?q\b", core, re.I):
        forms.add("10Q")
    if scope.explicit_form:
        forms = {scope.explicit_form}
    if forms:
        filtered = tuple(d for d in docs if _normalize_form(
            metadata[d].get("verified_form") or metadata[d].get("form") or metadata[d].get("doc_type"),
        ) in forms)
        docs = filtered
    if not docs:
        return ()

    # Rank and scope remaining authorized documents via verified FilingDocumentInventory when available
    inventory = getattr(retriever, "filing_inventory", None)
    if inventory is not None and hasattr(inventory, "rank_documents"):
        from src.decision.financial_question_plan import compile_financial_question_plan

        plan = compile_financial_question_plan(core)
        docs = inventory.rank_documents(plan, docs)
        # Filter out strictly stale older filings (e.g. FY2015 10-K for a FY2022 question)
        # when verified filings covering the requested fiscal period(s) exist in scope.
        all_plan_periods = tuple(dict.fromkeys([*plan.periods, *plan.opening_periods]))
        req_years = sorted({
            int(m.group(1))
            for p in all_plan_periods
            for m in re.finditer(r"FY((?:19|20)\d{2})", p)
        })
        req_quarters = sorted({
            (int(m.group(1)), int(m.group(2)))
            for p in plan.periods
            for m in re.finditer(r"Q([1-4])\s+FY((?:19|20)\d{2})", p)
        })
        is_guidance = bool(
            re.search(
                r"\b(?:guidance|outlook|expected|projected|forecast|accelerate|decelerate)\b",
                core,
                re.I,
            )
        )
        if req_quarters and len(req_years) == 1 and not is_guidance:
            q_docs = tuple(
                d for d in docs
                if (rec := inventory.get(d)) is not None
                and rec.fiscal_quarter is not None
                and rec.fiscal_year_label is not None
                and (rec.fiscal_quarter, rec.fiscal_year_label) in req_quarters
            )
            if q_docs:
                docs = q_docs
        elif req_years:
            min_yr, max_yr = req_years[0], req_years[-1]
            lower_bound = min_yr - 1 if is_guidance else min_yr
            # Keep filings whose fiscal year is >= lower_bound when at least one matches max_yr
            matching_max = [
                d for d in docs
                if (rec := inventory.get(d)) is not None
                and rec.fiscal_year_label is not None
                and (
                    rec.fiscal_year_label == max_yr
                    or f"FY{max_yr}" in rec.comparative_periods
                )
            ]
            if matching_max:
                relevant = tuple(
                    d for d in docs
                    if (rec := inventory.get(d)) is not None
                    and rec.fiscal_year_label is not None
                    and rec.fiscal_year_label >= lower_bound
                    and (
                        rec.fiscal_year_label in req_years
                        or (is_guidance and rec.fiscal_year_label == min_yr - 1)
                        or any(f"FY{y}" in rec.comparative_periods for y in req_years)
                        or rec.fiscal_year_label == max_yr
                    )
                )
                if relevant:
                    docs = relevant

    if len(set(re.findall(r"\b(?:FY\s*)?(20\d{2})\b", core, re.I))) > 1:
        return docs
    if match := re.search(r"\bQ([1-4])\s*(?:of\s+)?(?:FY\s*)?(20\d{2})\b", core, re.I):
        quarter, year = match.groups()
        def _doc_year(d: str) -> str:
            fy = metadata[d].get("fiscal_year")
            if fy:
                return str(fy)
            rps = metadata[d].get("reporting_periods")
            return str(rps[0]) if isinstance(rps, (list, tuple)) and rps else ""

        same_quarter = tuple(
            d for d in docs if _doc_year(d) == year
            and str(metadata[d].get("fiscal_quarter", "")).upper().removeprefix("Q") == quarter
        )
        if same_quarter:
            return same_quarter
    return docs


_FINANCIAL_ACRONYM_EXPANSIONS: dict[str, str] = {
    "rli": "reserve life index proved reserves annual production",
    "rntce": "return on net tangible capital employed operating income tangible equity debt",
    "eva": "economic value added nopat operating income invested capital debt equity tax",
    "beneish": "receivables revenue gross margin depreciation selling general administrative total assets",
    "2p": "unproved reserves probable oil and gas properties",
    "non-operating": "non-operating other income gain on completion divestiture transaction special items",
    "pud": "proved undeveloped reserves drilling development",
    "1p": "proved reserves standardized measure discounted future net cash flows",
    "ebitdax": "ebitda exploration expenses interest expense operating income",
    "fcfe": "free cash flow to equity operating activities capital expenditures net borrowing",
    "fcf": "free cash flow operating activities capital expenditures",
    "o&g": "oil natural gas ngl crude oil",
    "pp&e": "property plant equipment",
    "dcf": "discounted cash flow present value",
    "yoy": "year over year prior period comparative change",
    "ops": "operations operating",
    "prod": "production",
    "cf": "cash flows operating activities",
    "capex": "capital expenditures additions to property",
    "eps": "earnings per share diluted net earnings",
    "roe": "return on equity stockholders equity net income",
    "roic": "return on invested capital",
    "cogs": "cost of goods sold cost of sales",
    "sg&a": "selling general administrative expenses",
    "dd&a": "depreciation depletion amortization",
    "boe": "barrels of oil equivalent production",
    "ngl": "natural gas liquids",
    "altman": "working capital retained earnings operating income total assets total liabilities revenue",
    "z-score": "working capital retained earnings operating income total assets total liabilities revenue",
    "ccc": "accounts receivable inventories accounts payable revenue cost of sales",
    "dacf": "operating cash flows interest expense total debt cash common shares outstanding",
    "ev/dacf": "enterprise value total debt cash operating cash flows interest expense shares outstanding",
    "ev/ebitda": "enterprise value total debt cash operating income depreciation amortization shares",
    "ev/ebitdax": "enterprise value total debt cash operating income exploration depreciation shares",
    "nav": "net asset value",
    "buyback": "share repurchase common stock repurchased treasury stock",
    "buybacks": "share repurchase common stock repurchased treasury stock",
    "marketcap": "common shares outstanding diluted shares share repurchase",
    "wacc": "long-term debt interest expense effective tax rate",
    "retention": "retention attrition renewal rate customer active accounts",
    "retain": "retention attrition renewal rate customer active accounts",
    "interest cover": "interest coverage operating income interest expense other expense income net supplemental",
    "organic": "organic revenue growth net revenue non-gaap foreign exchange acquisitions divestitures",
    "asking": "average realized sales price per barrel bbl",
    "customer": "major customers concentration percent of total revenue",
    "production": "production volumes average daily barrels oil equivalent",
    "p.a.": "annual full year total",
    "gross margin": "gross profit cost of products sold cost of goods sold cost of sales",
    "liquidated": "tangible book value per share stockholders equity common shares",
    "bankrupted": "tangible book value per share stockholders equity",
    "bankruptcy": "tangible book value per share stockholders equity",
    "spinning": "spin-off separation discontinued operations divestiture",
}

_STATEMENT_METRIC_HINT_RE = re.compile(
    r"\b(?:sales|revenue|margin|eps|earnings|net\s+income|gross\s+profit|inventory|inventories|pp&e|property|"
    r"assets|liabilities|debt|equity|capex|capital\s+expenditures?|cash\s+flow|fcfe|fcf|tax|taxes|"
    r"dividend|buyback|buybacks|repurchase|interest|ebitda|ebitdax|operating|ratio|midstream|customer|"
    r"altman|z-score|ccc|dacf|ev|nav|marketcap|market\s+cap|roe|roic|rntce|eva|beneish|wacc|liquidity|solvency|"
    r"price|boe|production|is|bs|cf)\b|%",
    re.I,
)

# Bounded in-memory cache of per-document page BM25 indexes keyed by (id(pdf_pages_or_ret), doc_id)
_BM25_DOC_CACHE: dict[tuple[int, str], tuple[dict[int, Counter[str]], Counter[str], float, int]] = {}
# Bounded in-memory cache of per-document 10-K section/Note page spans
_SECTION_MAP_CACHE: dict[tuple[int, str], list[tuple[int, int, str, frozenset[str]]]] = {}

_NOTE_HEADING_RE = re.compile(
    r"(?:^|\n|\s{2,})(?:NOTE|Note)\s+(\d{1,2})\s*(?:[-–—.:]\s*|\s+)([A-Z][A-Za-z0-9 ,&/'()-]{3,85})",
)
_ITEM_HEADING_RE = re.compile(
    r"(?:^|\n|\s{2,})(?:ITEM|Item)\s+(\d{1,2}[A-B]?)\s*[.\-–—:]\s*([A-Z][A-Za-z0-9 ,&/'()-]{3,85})",
)
_SUPP_HEADING_RE = re.compile(
    r"(Supplemental\s+Information\s+on\s+Oil\s+and\s+Gas\s+Producing\s+Activities"
    r"|Supplemental\s+Oil\s+and\s+Gas\s+Information"
    r"|Standardized\s+Measure\s+of\s+Discounted\s+Future\s+Net\s+Cash\s+Flows)",
    re.I,
)
_TABLE_SECTION_HEADING_RE = re.compile(
    r"(Consolidated\s+Statements?\s+of\s+(?:Operations|Income|Comprehensive\s+Income|Earnings|Comprehensive\s+Earnings|Cash\s+Flows|Stockholders'?\s+Equity)"
    r"|Consolidated\s+Balance\s+Sheets?"
    r"|Consolidated\s+Results\s+of\s+Operations"
    r"|Non[- ]?GAAP\s+(?:Financial\s+Measures|Reconciliations?|EBITDAX?|Free\s+Cash\s+Flow)"
    r"|Reconciliations?\s+of\s+Net\s+Earnings\s+to\s+EBITDAX?"
    r"|Net\s+Revenue\s+and\s+Organic\s+Revenue\s+Growth"
    r"|(?:Summary\s+of\s+|Net\s+)?Proved\s+(?:Oil\s+and\s+Gas\s+)?Reserves?(?:\s+Summary)?"
    r"|(?:Sales\s+)?Volumes\s+and\s+(?:Average\s+)?(?:Realized\s+)?Prices"
    r"|Card\s+Member\s+(?:Retention|Metrics)"
    r"|Supplemental\s+Income\s+Statement\s+Information)",
    re.I,
)

# General SEC 10-K financial topic -> standard Note / Item heading cues (issuer-agnostic)
_SEC_TOPIC_SECTION_CUES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("litigation", "legal", "lawsuit", "proceeding", "proceedings", "contingency", "contingencies", "royalty", "settlement", "environmental", "remediation"),
     ("legal", "contingencies", "commitments", "litigation", "environmental", "proceedings")),
    (("derivative", "derivatives", "hedging", "hedge", "hedges", "swap", "swaps", "collar", "collars", "commodity", "mark-to-market"),
     ("derivative", "derivatives", "hedging", "fair", "market", "risk")),
    (("acquisition", "acquisitions", "merger", "mergers", "divestiture", "divestitures", "combination", "goodwill", "purchase"),
     ("acquisition", "acquisitions", "divestiture", "divestitures", "business", "combination", "goodwill")),
    (("tax", "taxes", "effective", "deferred", "nol", "irc", "irs"),
     ("income", "tax", "taxes")),
    (("debt", "credit", "revolver", "revolving", "notes", "maturity", "maturities", "borrowing", "borrowings", "covenant", "covenants", "interest"),
     ("debt", "borrowing", "borrowings", "credit", "financing", "commitments", "supplemental", "other")),
    (("lease", "leases", "rou"),
     ("lease", "leases")),
    (("reserve", "reserves", "proved", "pud", "1p", "rli", "standardized", "dcf", "drilling", "acreage", "production", "barrels", "boe", "ngl", "oil", "gas", "basin"),
     ("supplemental", "oil", "gas", "reserves", "producing", "properties", "business")),
    (("dividend", "dividends", "repurchase", "repurchases", "buyback", "buybacks", "treasury", "stockholders", "shareholders", "equity", "dilution", "shares"),
     ("stockholders", "shareholders", "equity", "capital", "dividends", "stock")),
    (("segment", "segments", "midstream", "gathering", "marketing", "geographic", "customer", "customers", "concentration"),
     ("segment", "segments", "revenue", "business", "geographic")),
    (("risk", "risks", "cybersecurity", "climate", "regulatory", "regulation", "regulations", "tariff", "tariffs", "inflation", "supply"),
     ("risk", "factors", "regulatory", "cybersecurity", "environmental", "business")),
    (("retirement", "aro", "abandonment", "plugging"),
     ("retirement", "obligations", "commitments", "contingencies")),
    (("pension", "benefit", "benefits", "postretirement", "compensation", "incentive"),
     ("benefit", "benefits", "pension", "compensation", "stock-based")),
    (("retain", "retention", "attrition", "renewal", "billed", "performance", "results", "drivers", "momentum", "trend"),
     ("management", "discussion", "analysis", "results", "operations", "consolidated", "overview", "metrics")),
    (("ebitda", "ebitdax", "non-gaap", "reconciliation", "field-level", "cash margin"),
     ("non-gaap", "ebitda", "ebitdax", "reconciliation", "margin", "financial")),
    (("volumes", "prices", "realized", "asking", "boe", "bbl", "barrel", "production", "rli", "1p"),
     ("volumes", "prices", "production", "reserves", "proved", "supplemental")),
)


_NON_ASCII_RUN = re.compile(r"[^\x00-\x7f]+")


def _bm25_tokenize(text: str) -> list[str]:
    if text and not text.isascii():
        from src.ingestion.vn_pdf_parser import strip_vietnamese_diacritics

        # SEC tables can contain megabytes of padding and only a few non-ASCII symbols.
        # Fold just those spans on sparse pages, keeping the bulk path for Vietnamese.
        if len(text) > 4096 and len(text) - len(text.encode("ascii", "ignore")) < len(text) // 32:
            text = _NON_ASCII_RUN.sub(lambda m: strip_vietnamese_diacritics(m[0]), text)
        else:
            text = strip_vietnamese_diacritics(text)
    return [t for t in re.findall(r"[a-z0-9&]+", (text or "").lower()) if len(t) >= 2 and t not in _BM25_STOPWORDS]


def _expand_financial_query(question: str) -> str:
    core = question.split("Filing context:", 1)[0].strip()
    energy = bool(re.search(r"\b(?:oil|natural gas|crude|barrels?|boe|bbl|ngl|proved reserves|upstream|petroleum)\b", core, re.I))
    energy_only = {"asking", "production", "rli", "2p", "1p", "pud"}
    extras = [
        exp for acr, exp in _FINANCIAL_ACRONYM_EXPANSIONS.items()
        if (acr not in energy_only or energy)
        if re.search(rf"(?i)(?<!\w){re.escape(acr)}(?!\w)", core)
    ]
    from src.ingestion.vn_pdf_parser import strip_vietnamese_diacritics

    # Retrieval hints only. Keep original wording and verbatim evidence unchanged.
    folded = strip_vietnamese_diacritics(core).casefold()
    for phrase, terms in (
        ("doanh thu", "revenue net sales"),
        ("loi nhuan hoat dong", "operating income"),
        ("loi nhuan sau thue", "net income"),
        ("loi nhuan truoc thue", "income before taxes"),
        ("gia von hang ban", "cost of goods sold"),
        ("hang ton kho", "inventory inventories"),
        ("tong tai san", "total assets"),
        ("chi phi lai vay", "interest expense"),
    ):
        if re.search(rf"\b{phrase}\b", folded):
            extras.append(terms)
    return f"{core} {' '.join(extras)}".strip() if extras else core


def _doc_cache_generation_token(retriever: Any, doc: str) -> str:
    get_sha = getattr(retriever, "get_document_sha256", None)
    if callable(get_sha):
        val = get_sha(doc)
        if val:
            return str(val)
    scope_obj = getattr(retriever, "scope", None)
    gen = getattr(scope_obj, "corpus_generation", None)
    return str(gen or "default")


def _get_doc_bm25_index(retriever: Any, doc: str) -> tuple[dict[int, Counter[str]], Counter[str], float, int] | None:
    pdf_pages = getattr(retriever, "pdf_pages", None)
    cache_owner = pdf_pages if pdf_pages is not None else retriever
    key = (id(cache_owner), f"{doc}@{_doc_cache_generation_token(retriever, doc)}")
    cached = _BM25_DOC_CACHE.get(key)
    if cached is not None:
        return cached
    get_page = getattr(retriever, "get_source_page", None)
    if not callable(get_page):
        return None
    if pdf_pages is not None and hasattr(pdf_pages, "page_numbers"):
        page_nums = list(pdf_pages.page_numbers(doc))
    elif hasattr(retriever, "chunks"):
        page_nums = sorted({
            int(ch["page_number"]) for ch in getattr(retriever, "chunks", ())
            if (ch.get("document_id") or ch.get("doc_name")) == doc and type(ch.get("page_number")) is int
        })
    else:
        return None
    if not page_nums:
        return None
    ptoks: dict[int, Counter[str]] = {}
    df: Counter[str] = Counter()
    total_len = 0
    for pg in page_nums:
        txt = get_page(doc, pg) or ""
        cnt = Counter(_bm25_tokenize(txt))
        ptoks[pg] = cnt
        total_len += sum(cnt.values())
        df.update(cnt.keys())
    n_pages = len(ptoks)
    avgdl = total_len / max(1, n_pages)
    if len(_BM25_DOC_CACHE) > 64:
        _BM25_DOC_CACHE.clear()
    entry = (ptoks, df, avgdl, n_pages)
    _BM25_DOC_CACHE[key] = entry
    return entry


def _bm25_rank_pages(retriever: Any, docs: Sequence[str], expanded_query: str) -> list[tuple[float, str, int]]:
    qtoks = _bm25_tokenize(expanded_query)
    if not qtoks:
        return []
    scored: list[tuple[float, str, int]] = []
    for doc in docs:
        idx = _get_doc_bm25_index(retriever, doc)
        if idx is None:
            continue
        ptoks, df, avgdl, n_pages = idx
        for pg, cnt in ptoks.items():
            dl = sum(cnt.values())
            score = 0.0
            for t in qtoks:
                freq = cnt.get(t, 0)
                if freq:
                    idf = math.log((n_pages - df[t] + 0.5) / (df[t] + 0.5) + 1.0)
                    score += idf * (freq * 2.2) / (freq + 1.2 * (1.0 - 0.75 + 0.75 * dl / max(1.0, avgdl)))
            if score > 0.0:
                scored.append((score, doc, pg))
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored


def _get_doc_section_note_map(retriever: Any, doc: str) -> list[tuple[int, int, str, frozenset[str]]]:
    """Scan a filing once to locate SEC Item and Note heading page spans (cached per doc)."""
    pdf_pages = getattr(retriever, "pdf_pages", None)
    cache_owner = pdf_pages if pdf_pages is not None else retriever
    key = (id(cache_owner), f"{doc}@{_doc_cache_generation_token(retriever, doc)}")
    cached = _SECTION_MAP_CACHE.get(key)
    if cached is not None:
        return cached

    get_page = getattr(retriever, "get_source_page", None)
    if not callable(get_page):
        return []
    if pdf_pages is not None and hasattr(pdf_pages, "page_numbers"):
        page_nums = sorted(int(p) for p in pdf_pages.page_numbers(doc))
    elif hasattr(retriever, "chunks"):
        page_nums = sorted({
            int(ch["page_number"]) for ch in getattr(retriever, "chunks", ())
            if (ch.get("document_id") or ch.get("doc_name")) == doc and type(ch.get("page_number")) is int
        })
    else:
        return []
    if not page_nums:
        return []

    raw_headings: list[tuple[int, str, str]] = []  # (pg, kind, title)
    for pg in page_nums:
        txt = get_page(doc, pg) or ""
        if not txt or txt.isspace():
            continue
        # Skip Table of Contents pages (many Item listings on a single front page)
        if pg <= 4 and txt.casefold().count("item ") >= 5:
            continue
        head = txt[:1600]
        m_supp = _SUPP_HEADING_RE.search(head)
        if m_supp:
            raw_headings.append((pg, "note", m_supp.group(1).strip()))
        m_tbl = _TABLE_SECTION_HEADING_RE.search(head[:1400])
        if m_tbl:
            tbl_title = " ".join(m_tbl.group(1).split())[:80]
            raw_headings.append((pg, "table", f"[Table] {tbl_title}"))
        for m in _NOTE_HEADING_RE.finditer(head):
            title = " ".join(m.group(2).split())[:80]
            if len(title) >= 4:
                raw_headings.append((pg, "note", f"Note {m.group(1)} {title}"))
                break
        for m in _ITEM_HEADING_RE.finditer(head[:900]):
            title = " ".join(m.group(2).split())[:80]
            if len(title) >= 4:
                raw_headings.append((pg, "item", f"Item {m.group(1)} {title}"))
                break

    max_pg = max(page_nums)
    spans: list[tuple[int, int, str, frozenset[str]]] = []
    for i, (start_pg, kind, title) in enumerate(raw_headings):
        if kind == "table":
            end_pg = min(max_pg, start_pg + 1)
        else:
            end_pg = min(max_pg, start_pg + (8 if kind == "note" else 12))
            for next_pg, next_kind, _ in raw_headings[i + 1 :]:
                if next_pg > start_pg and (next_kind == kind or (kind == "note" and next_kind == "item")):
                    end_pg = min(end_pg, next_pg)
                    break
        toks = frozenset(_bm25_tokenize(title))
        if toks:
            spans.append((start_pg, end_pg, title, toks))

    if len(_SECTION_MAP_CACHE) > 64:
        _SECTION_MAP_CACHE.clear()
    _SECTION_MAP_CACHE[key] = spans
    return spans


def _section_note_boost_pages(
    retriever: Any,
    docs: Sequence[str],
    expanded_query: str,
    bm25_score_map: dict[tuple[str, int], float],
) -> list[tuple[str, int]]:
    """Rank pages belonging to 10-K Notes/Items matching the query's financial topic."""
    q_toks = set(_bm25_tokenize(expanded_query))
    if not q_toks:
        return []

    target_section_toks: set[str] = set()
    for triggers, cues in _SEC_TOPIC_SECTION_CUES:
        if any(t in q_toks for t in triggers):
            target_section_toks.update(cues)

    scored_pages: dict[tuple[str, int], float] = {}
    for doc in docs:
        spans = _get_doc_section_note_map(retriever, doc)
        for start_pg, end_pg, _title, s_toks in spans:
            direct_overlap = len(q_toks & s_toks)
            cue_overlap = len(target_section_toks & s_toks)
            span_score = direct_overlap * 2.0 + cue_overlap * 1.35
            if span_score < 1.35:
                continue
            for pg in range(start_pg, end_pg + 1):
                b_sc = bm25_score_map.get((doc, pg), 0.0)
                # Prefer pages inside the matched section that also lexically match the query
                page_sc = span_score + min(b_sc, 25.0) * 0.25 + (0.6 if pg == start_pg else 0.0)
                key = (doc, pg)
                if page_sc > scored_pages.get(key, 0.0):
                    scored_pages[key] = page_sc

    ranked = sorted(scored_pages.items(), key=lambda x: x[1], reverse=True)
    return [k for k, _ in ranked[:14]]


_COVER_PAGE_HINT_RE = re.compile(
    r"\b(?:common\s+stock\s+outstanding|shares?\s+outstanding|total\s+outstanding\s+common|"
    r"market\s*cap|ev/dacf|ev/ebitda|ev/ebitdax|ev/production|ev/1p|altman|z-score|beneish|m-score|per\s+common\s+share|nav\b|wacc\b|eva\b)\b",
    re.I,
)

# General multi-hop corporate finance sub-query decomposition ($0 deterministic, issuer-agnostic)
_COMPOSITE_FACET_QUERIES: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (re.compile(r"\b(?:rli|reserve\s+life|production\s+to\s+1p)\b", re.I),
     ("proved reserves summary MMBoe crude oil natural gas NGL total proved",
      "sales volumes average daily production MBoed MBbld MMcfd barrels per day")),
    (re.compile(r"\b(?:ev/dacf|ev/ebitdax|ev/ebitda|ev/production|ev/1p|enterprise\s+value)\b", re.I),
     ("consolidated balance sheets cash and cash equivalents long-term debt total debt",
      "consolidated statements of cash flows operating activities interest expense exploration",
      "common stock outstanding shares cover page diluted")),
    (re.compile(r"\b(?:altman|z-score|beneish|m-score)\b", re.I),
     ("consolidated balance sheets current assets current liabilities retained earnings total assets total liabilities",
      "consolidated statements of operations revenue operating income depreciation SG&A")),
    (re.compile(r"\b(?:ccc|cash\s+conversion)\b", re.I),
     ("consolidated balance sheets accounts receivable inventories accounts payable",
      "consolidated statements of operations total operating revenues cost of sales")),
    (re.compile(r"\b(?:nav\b|net\s+asset\s+value|standardized\s+measure|future\s+e&p|1p\s+cf)\b", re.I),
     ("standardized measure discounted future net cash flows future development production costs income taxes",
      "consolidated balance sheets cash long-term debt")),
    (re.compile(r"\b(?:asking\s+price|realized\s+price|costs?\s+of\s+crude|per\s+boe)\b", re.I),
     ("sales volumes and prices average realized prices crude oil natural gas NGL $/Bbl MBoed MBbld",
      "unit costs per Boe lease operating gathering processing transportation production taxes DD&A G&A")),
    (re.compile(r"\b(?:1p\s+revisions?|reserve\s+revisions?|portfolio\s+diversification)\b", re.I),
     ("proved reserves revisions of previous estimates extensions discoveries MMBoe crude oil natural gas NGL",)),
    (re.compile(r"\b(?:royalty|litigation|legal\s+issues?|lawsuit|proceedings?)\b", re.I),
     ("commitments and contingencies legal proceedings royalty underpayment litigation lawsuits material adverse effect",)),
    (re.compile(r"\binterest\s+cover(?:age)?\b", re.I),
     ("consolidated statement of income operating income income from operations",
      "interest expense other expense income net supplemental income statement information")),
    (re.compile(r"\borganic\s+(?:revenue|sales)\s+growth\b", re.I),
     ("Net Revenue and Organic Revenue Growth Reported GAAP Foreign exchange Acquisitions Non-GAAP",)),
    (re.compile(r"\bcard\s*member\s+retention\b|\bretention\s+rate\b", re.I),
     ("retention rate attrition renewals comparative trends",)),
)


def _decompose_financial_facets(question: str) -> list[str]:
    """Decompose multi-part or composite-ratio financial questions into focused sub-queries ($0 deterministic)."""
    core = question.split("Filing context:", 1)[0].strip()
    facets: list[str] = []
    for pat, sub_qs in _COMPOSITE_FACET_QUERIES:
        if pat.search(core):
            facets.extend(sub_qs)
    # Also split explicit multi-part '&' questions into separate facet queries
    if " & " in core:
        for part in core.split(" & "):
            p = part.strip(" ?.,;")
            if len(p) >= 8:
                facets.append(_expand_financial_query(p))
    # Deduplicate preserving order (cap at 4 facets for sub-10ms latency)
    out: list[str] = []
    seen: set[str] = set()
    for f in facets:
        key = f.casefold()
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out[:4]


_MINILM_CE_LOADED = False
_MINILM_CE_MODEL: Any = None


def _rerank_pages_with_local_minilm(
    query: str,
    candidate_keys: Sequence[tuple[str, int]],
    retriever: Any,
    q_toks: set[str],
    *,
    max_candidates: int = 20,
) -> list[tuple[str, int]]:
    """Rerank top candidate pages using the local pinned MiniLM Cross-Encoder ($0, fail-safe fallback)."""
    global _MINILM_CE_LOADED, _MINILM_CE_MODEL
    if not candidate_keys or not hasattr(retriever, "pdf_pages"):
        return []
    if not _MINILM_CE_LOADED:
        _MINILM_CE_LOADED = True
        try:
            from src.runtime.mda_driver_rag import _get_real_minilm_reranker

            _MINILM_CE_MODEL = _get_real_minilm_reranker()
        except Exception:
            _MINILM_CE_MODEL = None
    if _MINILM_CE_MODEL is None:
        return []

    get_page = getattr(retriever, "get_source_page", None)
    if not callable(get_page):
        return []
    pairs: list[tuple[str, str]] = []
    valid_keys: list[tuple[str, int]] = []
    for doc, pg in candidate_keys[:max_candidates]:
        raw = get_page(doc, pg) or ""
        if not raw.strip():
            continue
        body = " ".join(raw.split())
        # Select highest lexical-density 900-char window on the page for cross-encoder scoring
        if len(body) > 950:
            best_pos, best_hits = 0, -1
            step = 350
            for pos in range(0, min(len(body), 4500), step):
                win_toks = set(_bm25_tokenize(body[pos : pos + 950]))
                h = len(win_toks & q_toks)
                if h > best_hits:
                    best_hits = h
                    best_pos = pos
            snippet = body[best_pos : best_pos + 950]
        else:
            snippet = body
        pairs.append((query, snippet))
        valid_keys.append((doc, pg))
    if not pairs:
        return []
    try:
        scores = _MINILM_CE_MODEL.predict(pairs, show_progress_bar=False)
        ranked = sorted(zip(valid_keys, scores, strict=True), key=lambda x: float(x[1]), reverse=True)
        return [k for k, _ in ranked]
    except Exception:
        return []


_EXHIBITS_QUERY_RE = re.compile(
    r"\b(?:exhibit|exhibits|award\s+agreement|equity\s+compensation\s+plan|omnibus|"
    r"signator|signatures|power\s+of\s+attorney|bylaws|charter|articles\s+of\s+incorporation)\b",
    re.I,
)
_BOILERPLATE_EXHIBIT_PAGE_RE = re.compile(
    r"(?:exhibit\s+number\s+description|exhibits\s+not\s+incorporated\s+herein\s+by\s+reference|"
    r"form\s+of\s+(?:performance\s+unit|restricted\s+stock|stock\s+option|change\s+of\s+control).*agreement|"
    r"pursuant\s+to\s+the\s+requirements\s+of\s+section\s+13\s+or\s+15\(d\))",
    re.I,
)


def _is_boilerplate_exhibit_page(raw_text: str) -> bool:
    """Detect Item 15 Exhibit Index or Signatures boilerplate pages that crowd out financial statements."""
    if not raw_text:
        return False
    norm = " ".join(raw_text.split())
    if _BOILERPLATE_EXHIBIT_PAGE_RE.search(norm[:1500]):
        return True
    if len(re.findall(r"\b10\.\d+\([a-z0-9]+\)", norm)) >= 3:
        return True
    return False


def _format_page_excerpt_preserving_newlines(
    raw_text: str,
    anchor_snippet: str,
    max_chars: int,
) -> str:
    """Preserve physical PDF table row breaks AND multi-space column boundaries (` | `) + top table headers."""
    formatted_lines: list[str] = []
    for raw_ln in (raw_text or "").splitlines():
        stripped = raw_ln.strip()
        if not stripped:
            continue
        # Attach standalone currency symbols to adjacent tokens (`$   1` -> `$ 1`) before splitting wide column gaps
        compact_curr = re.sub(r"\$\s{2,}(?=[0-9(—–-])", "$ ", stripped)
        if re.search(r"[ \t]{3,}", compact_curr):
            cols = [" ".join(part.split()) for part in re.split(r"[ \t]{3,}", compact_curr) if part.strip()]
            formatted_lines.append(" | ".join(cols))
        else:
            formatted_lines.append(" ".join(compact_curr.split()))
    structured = "\n".join(ln for ln in formatted_lines if ln)
    if not structured:
        return ""
    if max_chars <= 0:
        return ""
    if len(structured) <= max_chars:
        return structured
    header_block = "\n".join(formatted_lines[:4]).strip()
    anchor = " ".join((anchor_snippet or "").split())[:60]
    pos = structured.find(anchor) if anchor else -1
    if pos < 0 and anchor:
        # The stored chunk may have collapsed the whitespace that became column separators.
        tokens = anchor.replace("|", " ").split()
        match = re.search(r"(?:\s|\|)+".join(map(re.escape, tokens)), structured, re.I) if tokens else None
        pos = match.start() if match else structured.casefold().find(anchor[:30].casefold())
    if pos > 0:
        header_prefix = (header_block + "\n...\n") if header_block and pos > len(header_block) else ""
        if len(header_prefix) + min(max_chars, max(80, len(anchor))) > max_chars:
            header_prefix = ""
        avail = max_chars - len(header_prefix)
        start = max(0, pos - avail // 3)
        nl = structured.rfind("\n", max(0, start - 120), start + 1)
        if nl >= 0 and nl + 1 + avail > pos:
            start = nl + 1
        if header_prefix and start <= len(header_block):
            header_prefix = ""
            avail = max_chars
        return header_prefix + structured[start : start + avail]
    return structured[:max_chars]


def _transaction_excerpt(question: str, text: str, limit: int, fallback: str) -> str:
    """Anchor on acquisition notes and dated completion language instead of incidental mentions."""
    if re.search(r"\bacquired\b|\bacquisitions?\b", question, re.I):
        anchor = re.search(r"(?:\b[A-Z]\. |Note \d+\.? )Acquisitions\b", text)
        if not anchor:
            anchor = re.search(r"On \w+ \d+, \d{4}, we acquired\b", text, re.I)
    elif re.search(r"\bspin(?:ning)?[ -]?off\b", question, re.I):
        anchor = re.search(r"(?:completed (?:the )?transaction to spin.off|spun.off on \w+ \d+, \d{4})", text, re.I)
    else:
        return fallback
    if not anchor:
        return fallback
    start = max(0, min(len(text)-limit, anchor.start()-limit//4))
    return text[start:start+limit]


def _unsupported_current_transaction(question, summary, claims):
    if not re.search(r"\bspin(?:ning)?[ -]?off\b", question, re.I):
        return False
    answer = " ".join([summary, *(c.statement for c in claims)])
    ongoing = re.search(r"\b(?:ongoing|currently|is completing|is spinning off|in progress)\b",answer,re.I)
    if not ongoing or re.search(r"\b(?:no|not|without)\b.{0,35}\b(?:ongoing|currently|in progress)\b",answer,re.I):
        return False
    return not any(re.search(r"\b(?:plans? to|intends? to|expects? to|in the process of|will)\b.{0,65}?"
                             r"spin(?:ning)?[ -]?off\b",c.verbatim_quote,re.I) for c in claims)


def _retrieve_candidate_pages(
    retriever: Any,
    scope: FilingScope,
    question: str,
    *,
    max_pages: int = 10,
    max_chars_per_page: int = 3200,
    use_minilm_rerank: bool = False,
    pool_size: int | None = None,
    row_needs: tuple = (),
    structured_hits: Sequence[tuple[str, int]] = (),
    prioritize_coverage: bool = False,
    trace: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Retrieve deduplicated in-scope physical pages via Multi-Facet BM25 + Section/Note Map + Dense + Local MiniLM Cross-Encoder RRF + statement/cover pinning."""
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page) or not hasattr(retriever, "retrieve"):
        return []

    target_docs = _narrow_scope_documents(scope, question, retriever)
    if not target_docs:
        return []
    expanded_q = _expand_financial_query(question)
    core_q = question.split("Filing context:", 1)[0].strip()

    # 1. Single-pass dense retrieval (up to 40 scoped candidates)
    hits = list(retriever.retrieve(expanded_q, top_k=max(40, max_pages * 4), document_ids=target_docs))

    dense_rank: list[tuple[str, int]] = []
    chunk_by_page: dict[tuple[str, int], dict[str, Any]] = {}
    for ch in hits:
        doc = ch.get("document_id") or ch.get("doc_name")
        pg = ch.get("page_number")
        if not isinstance(doc, str) or type(pg) is not int or doc not in target_docs or not scope.contains(ch):
            continue
        key = (doc, pg)
        if key not in chunk_by_page:
            chunk_by_page[key] = ch
            dense_rank.append(key)

    # 2. Page-level BM25 lexical retrieval over physical pages (catches acronyms, proper nouns, note headings)
    bm25_hits = _bm25_rank_pages(retriever, target_docs, expanded_q)
    bm25_score_map = {(doc, pg): sc for sc, doc, pg in bm25_hits}

    # 2b. 10-K Section & Footnote Structure Map boost (general SEC Item/Note awareness)
    section_rank = _section_note_boost_pages(retriever, target_docs, expanded_q, bm25_score_map)

    # 2c. Multi-Facet Sub-Query BM25 ($0 deterministic decomposition for multi-hop financial ratios & '&' questions)
    facet_queries = _decompose_financial_facets(question)
    facet_rankings = [_bm25_rank_pages(retriever, target_docs, fq)[:12] for fq in facet_queries]

    # 3. Reciprocal Rank Fusion (BM25 + Dense prioritized over auxiliary section/facet boosts so top-2 lexical/dense pages never wash out)
    # M37 FF2: Demote boilerplate Item 15 Exhibit Index / Signatures pages unless explicitly requested
    wants_exhibits = bool(_EXHIBITS_QUERY_RE.search(core_q))
    rrf: dict[tuple[str, int], float] = defaultdict(float)
    for rank, (_, doc, pg) in enumerate(bm25_hits[:40], start=1):
        rrf[(doc, pg)] += 1.85 / (15.0 + rank)
    for rank, key in enumerate(dense_rank[:40], start=1):
        rrf[key] += 1.45 / (15.0 + rank)
    for rank, key in enumerate(section_rank[:14], start=1):
        rrf[key] += 0.85 / (18.0 + rank)
    for f_hits in facet_rankings:
        for rank, (_, doc, pg) in enumerate(f_hits[:10], start=1):
            rrf[(doc, pg)] += 0.90 / (18.0 + rank)
    # Independent statement votes require scoped chunk metadata before admission.
    admitted = dict.fromkeys(
        k for k in structured_hits if k[0] in target_docs and
        (k in rrf or (pool_size and callable(get_chunks) and any(scope.contains(c) for c in get_chunks(*k))))
    )
    for rank, key in enumerate(admitted, start=1):
        rrf[key] += 0.90 / (18.0 + rank)
    if trace is not None:
        trace.update(bm25=[(d, p) for _, d, p in bm25_hits], dense=dense_rank, structured=list(admitted),
                     reranked=False)
    if not wants_exhibits:
        for key in list(rrf.keys()):
            if _is_boilerplate_exhibit_page(get_page(key[0], key[1]) or ""):
                rrf[key] *= 0.15

    # Prefer verified higher-ranked fiscal documents from FilingDocumentInventory on close retrieval scores
    # and prefer 10-K over 10-Q / short earnings releases on annual questions unless explicitly asked.
    doc_rank_map = {doc: idx for idx, doc in enumerate(target_docs)}
    asks_earnings = bool(
        re.search(
            r"\bearnings\s+release\b|\bguidance\b|\boutlook\b|\bexpected\b|\bprojected\b|\bforecast\b",
            core_q,
            re.I,
        )
    )
    asks_quarter = bool(re.search(r"\bQ[1-4]\b|\b(?:first|second|third|fourth)\s+quarter\b|\b10[- ]?q\b", core_q, re.I))
    inv_ref = getattr(retriever, "filing_inventory", None)
    has_10k_in_scope = bool(
        inv_ref is not None
        and any((r := inv_ref.get(d)) is not None and r.filing_form == "10K" for d in target_docs)
    )
    for key in list(rrf.keys()):
        d_idx = doc_rank_map.get(key[0], 3)
        if d_idx == 0:
            rrf[key] *= 1.18
        elif d_idx == 1:
            rrf[key] *= 1.05
        if inv_ref is not None:
            rec = inv_ref.get(key[0])
            if rec is not None and not asks_earnings and rec.filing_form == "EARNINGS":
                rrf[key] *= 0.72
            if rec is not None and not asks_quarter and not asks_earnings and has_10k_in_scope and rec.filing_form == "10Q":
                rrf[key] *= 0.65

    pre_ce_keys = [k for k, _ in sorted(rrf.items(), key=lambda x: x[1], reverse=True)]

    # 3b. Optional local pinned MiniLM Cross-Encoder reranking (opt-in; MS-MARCO web-trained model can downrank dense tables)
    if use_minilm_rerank:
        ce_rank = _rerank_pages_with_local_minilm(core_q, pre_ce_keys, retriever, set(_bm25_tokenize(expanded_q)), max_candidates=20)
        if trace is not None:
            trace["reranked"] = bool(ce_rank)
        for rank, key in enumerate(ce_rank, start=1):
            rrf[key] += 0.55 / (22.0 + rank)

    ranked_keys = [k for k, _ in sorted(rrf.items(), key=lambda x: x[1], reverse=True)]

    # 4. 1-page continuation boost for top-ranked pages (multi-page segment / MD&A / note tables)
    continuation_keys: list[tuple[str, int]] = []
    for doc, pg in ranked_keys[:5]:
        for adj in (pg + 1, pg - 1):
            if adj >= 0 and (doc, adj) not in continuation_keys and bm25_score_map.get((doc, adj), 0.0) > 0.0:
                continuation_keys.append((doc, adj))

    # 5. Primary Consolidated Financial Statement (balanced 1 IS + 1 BS + 1 CF) + Cover Page (p0 & p1) pinning
    stmt_keys: list[tuple[str, int]] = []
    if _COVER_PAGE_HINT_RE.search(core_q) and target_docs:
        for cov_pg in (0, 1):
            if get_page(target_docs[0], cov_pg):
                stmt_keys.append((target_docs[0], cov_pg))
    pdf_pages = getattr(retriever, "pdf_pages", None)
    # Pin consolidated statements only when the question actually involves statement metrics/operands
    # (avoid crowding out MD&A / segment / narrative pages on pure qualitative or segment questions).
    is_segment_or_narrative = bool(
        re.search(r"\b(?:segment|segments|business\s+line|product\s+categor|customer\s+concentration|major\s+customer|retention|retain|acquisitions?|spin[\s-]?off|spinning\s+off|tangible\s+book\s+value)\b", core_q, re.I)
    )
    if _STATEMENT_METRIC_HINT_RE.search(expanded_q) and target_docs and not is_segment_or_narrative:
        _stmt_role_patterns: tuple[tuple[str, re.Pattern[str]], ...] = (
            ("income", re.compile(r"consolidated\s+statements?\s+of\s+(?:operations|income|comprehensive\s+income|earnings|comprehensive\s+earnings)", re.I)),
            ("balance", re.compile(r"consolidated\s+balance\s+sheets?", re.I)),
            ("cashflow", re.compile(r"consolidated\s+statements?\s+of\s+cash\s+flows?", re.I)),
        )
        best_by_role: dict[str, tuple[int, int, int, float, str, int]] = {}
        seen_st: set[tuple[str, int]] = set(stmt_keys)

        def _consider_stmt_page(doc_cand: str, pg_cand: int, *, verified_stmt: int, doc_rank: int = 0) -> None:
            if (doc_cand, pg_cand) in seen_st or pg_cand < 2:
                return
            full_txt = get_page(doc_cand, pg_cand) or ""
            head_txt = " ".join(full_txt[:450].split())
            if not head_txt:
                return
            head_low = head_txt.casefold()
            # Many SEC filings print a running "Table of Contents" hyperlink at the top of statement pages.
            # Reject actual TOC index pages (listing Item 1/2/3/7) or Notes headers, not genuine statements.
            if "notes to consolidated financial statements" in head_low[:160]:
                return
            if "table of contents" in head_low[:120] and re.search(r"\bitem\s+1\b.*\bitem\s+2\b", full_txt[:1500], re.I | re.S):
                return
            for role_name, pat in _stmt_role_patterns:
                if pat.search(head_txt[:320]):
                    has_nums = 1 if len(re.findall(r"\b\d{1,3},\d{3}\b", full_txt)) >= 4 else 0
                    # Prefer top-ranked fiscal document (from verified FilingDocumentInventory) + verified statement
                    score = (-doc_rank, verified_stmt, has_nums, bm25_score_map.get((doc_cand, pg_cand), 0.0), doc_cand, pg_cand)
                    prev = best_by_role.get(role_name)
                    if prev is None or score[:4] > prev[:4]:
                        best_by_role[role_name] = score
                    break

        for doc_idx, doc in enumerate(target_docs):
            if pdf_pages is not None and hasattr(pdf_pages, "statements"):
                for pg, _kind in pdf_pages.statements.get(doc, ()):
                    _consider_stmt_page(doc, pg, verified_stmt=1, doc_rank=doc_idx)
            for start_pg, _end_pg, title, _ in _get_doc_section_note_map(retriever, doc):
                if any(pat.search(title) for _, pat in _stmt_role_patterns):
                    _consider_stmt_page(doc, start_pg, verified_stmt=0, doc_rank=doc_idx)

        # Emit up to 1 Income Statement + 1 Balance Sheet + 1 Cash Flow Statement (prioritizing verified top-ranked doc)
        role_picks = sorted(best_by_role.values(), key=lambda x: x[:4], reverse=True)
        for _, _, _, _, doc, pg in role_picks[:3]:
            if (doc, pg) not in seen_st:
                seen_st.add((doc, pg))
                stmt_keys.append((doc, pg))

    # Guarantee top-2 BM25 & top-1 Dense non-exhibit anchors + balanced primary statements (IS/BS/CF + cover p0/p1) are never crowded out
    facet_anchor_keys: list[tuple[str, int]] = []
    for f_hits in facet_rankings:
        if f_hits:
            facet_anchor_keys.append((f_hits[0][1], f_hits[0][2]))

    direct_anchors: list[tuple[str, int]] = []
    for _, doc, pg in bm25_hits[:2]:
        if wants_exhibits or not _is_boilerplate_exhibit_page(get_page(doc, pg) or ""):
            direct_anchors.append((doc, pg))
    for doc, pg in dense_rank[:2]:
        if wants_exhibits or not _is_boilerplate_exhibit_page(get_page(doc, pg) or ""):
            direct_anchors.append((doc, pg))

    selected: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    # 1) Top direct lexical/dense anchors (never washed out by auxiliary boosts)
    for k in direct_anchors:
        if k not in seen and len(selected) < max_pages:
            seen.add(k)
            selected.append(k)
    # 2) Top fused RRF pages while reserving exact space for pinned statements/cover + top-1 facet anchor + top-2 continuations
    unseen_stmt = [k for k in stmt_keys if k not in seen]
    unseen_cont = [k for k in continuation_keys[:3] if k not in seen and k not in unseen_stmt]
    reserved_slots = min(len(unseen_stmt) + min(1, len(facet_anchor_keys)) + min(2, len(unseen_cont)), max(0, max_pages - len(selected)))
    primary_budget = max(len(selected), max_pages - reserved_slots)
    if prioritize_coverage:
        # Cover missing facets only. Preserve direct anchors, statement reservations and tie order.
        pools = [{(d, p) for _, d, p in hits[:3] if (d, p) in rrf} for hits in facet_rankings]
        missing = [pool for pool in pools if pool and not pool.intersection(seen)]
        while missing and len(selected) < primary_budget:
            best = max(ranked_keys, key=lambda key: sum(key in pool for pool in missing))
            selected.append(best)
            seen.add(best)
            missing = [pool for pool in missing if best not in pool]
    for k in ranked_keys:
        if len(selected) >= primary_budget:
            break
        if k not in seen:
            seen.add(k)
            selected.append(k)
    # 3) Balanced primary statements (1 IS + 1 BS + 1 CF) & cover pages (p0, p1) BEFORE optional continuations
    for k in stmt_keys:
        if k not in seen and len(selected) < max_pages:
            seen.add(k)
            selected.append(k)
    # 4) Multi-hop facet anchors + continuation + remaining RRF slots
    for k in facet_anchor_keys:
        if k not in seen and len(selected) < max_pages:
            seen.add(k)
            selected.append(k)
    for k in continuation_keys[:3]:
        if k not in seen and len(selected) < max_pages:
            seen.add(k)
            selected.append(k)
    for k in ranked_keys:
        if k not in seen and len(selected) < max_pages:
            seen.add(k)
            selected.append(k)

    pages: list[dict[str, Any]] = []
    if pool_size:
        selected = list(dict.fromkeys([*selected, *ranked_keys]))[:pool_size]
    for doc, pg in selected:
        raw_text = get_page(doc, pg)
        if not raw_text or not raw_text.strip():
            continue
        page_chunks = get_chunks(doc, pg) if callable(get_chunks) else []
        valid_chunks = [c for c in page_chunks if scope.contains(c)]
        rep_ch = chunk_by_page.get((doc, pg)) or (valid_chunks[0] if valid_chunks else None)
        if rep_ch is None:
            continue
        body = " ".join(raw_text.split())
        excerpt = _format_page_excerpt_preserving_newlines(raw_text, str(rep_ch.get("text") or ""), max_chars_per_page)
        excerpt = _transaction_excerpt(question, raw_text, max_chars_per_page, excerpt)
        if row_needs:
            from src.retrieval.operand_coverage import row_context
            excerpt = row_context(raw_text, row_needs, max_chars_per_page, excerpt)
        pages.append({
            "document_id": doc,
            "page_0based": pg,
            "page_1based": pg + 1,
            "section_header": _page_section_label(retriever, doc, pg),
            "full_body": body,
            "excerpt": excerpt,
            "rep_chunk": rep_ch,
            "page_chunks": valid_chunks or [rep_ch],
        })
        if len(pages) >= (pool_size or max_pages):
            break
    return pages


# ---------------------------------------------------------------------------
# Structured JSON Proposer Prompt
# ---------------------------------------------------------------------------

def _build_pageindex_lite_tree(
    retriever: Any,
    docs: Sequence[str],
    *,
    max_entries: int = 38,
) -> list[dict[str, Any]]:
    """Build a compact zero-cost PageIndex-Lite hierarchical document tree with exact 1-based physical page ranges ($0 indexing)."""
    trees: list[dict[str, Any]] = []
    per_doc_cap = min(max_entries, 24) if len(docs) > 2 else max_entries
    for doc in docs[:3]:
        spans = _get_doc_section_note_map(retriever, doc)
        if not spans:
            continue
        entries: list[str] = ["p1: Cover Page (verify disclosed fields)"]
        seen_sig: set[tuple[int, str]] = set()
        for start_pg, end_pg, title, _ in spans:
            sig = (start_pg, title[:28].casefold())
            if sig in seen_sig:
                continue
            seen_sig.add(sig)
            if len(entries) >= per_doc_cap:
                break
            p_rng = f"p{start_pg + 1}" if end_pg <= start_pg else f"p{start_pg + 1}-{end_pg + 1}"
            entries.append(f"{p_rng}: {title[:72]}")
            if len(entries) >= max_entries:
                break
        if len(entries) > 1:
            trees.append({"document_id": doc, "physical_page_tree": entries})
    return trees


def _extract_toc_excerpts(retriever: Any, docs: Sequence[str], *, max_chars: int = 1400) -> list[dict[str, Any]]:
    """Extract compact Table of Contents excerpts from front pages (0..3) so the reader can locate Notes/Items."""
    get_page = getattr(retriever, "get_source_page", None)
    if not callable(get_page):
        return []
    tocs: list[dict[str, Any]] = []
    for doc in docs[:2]:
        for pg in range(4):
            raw = get_page(doc, pg) or ""
            if not raw.strip():
                continue
            low = raw.casefold()
            if ("table of contents" in low or ("item 1." in low and "item 7." in low)) and "item 8" in low:
                tocs.append({
                    "document_id": doc,
                    "page_1based": pg + 1,
                    "toc": " ".join(raw.split())[:max_chars],
                })
                break
    return tocs


def _page_section_label(retriever: Any, doc: str, pg: int) -> str:
    """Return a concise Contextual Section/Note header for `(doc, pg)` from the 10-K Structure Map ($0)."""
    if pg == 0:
        return "Cover Page"
    spans = _get_doc_section_note_map(retriever, doc)
    # Prefer the most specific (narrowest / Note-level) span covering `pg`
    best: tuple[int, str] | None = None
    for start_pg, end_pg, title, _ in spans:
        if start_pg <= pg <= end_pg:
            width = end_pg - start_pg
            if best is None or width < best[0]:
                best = (width, title)
    return best[1] if best is not None else "Filing Body"


def _build_page_entry(
    retriever: Any,
    scope: FilingScope,
    doc: str,
    pg: int,
    *,
    rep_chunk: dict[str, Any] | None = None,
    max_chars_per_page: int = 3200,
) -> dict[str, Any] | None:
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page) or doc not in scope.documents or pg < 0:
        return None
    raw_text = get_page(doc, pg)
    if not raw_text or not raw_text.strip():
        return None
    page_chunks = get_chunks(doc, pg) if callable(get_chunks) else []
    valid_chunks = [c for c in page_chunks if scope.contains(c)]
    chosen = rep_chunk if (rep_chunk is not None and scope.contains(rep_chunk)) else (valid_chunks[0] if valid_chunks else None)
    if chosen is None:
        return None
    body = " ".join(raw_text.split())
    excerpt = _format_page_excerpt_preserving_newlines(raw_text, str(chosen.get("text") or ""), max_chars_per_page)
    return {
        "document_id": doc,
        "page_0based": pg,
        "page_1based": pg + 1,
        "section_header": _page_section_label(retriever, doc, pg),
        "full_body": body,
        "excerpt": excerpt,
        "rep_chunk": chosen,
        "page_chunks": valid_chunks or [chosen],
    }


def _retrieve_followup_pages(
    retriever: Any,
    scope: FilingScope,
    *,
    target_docs: tuple[str, ...],
    follow_up_queries: Sequence[str],
    requested_pages: Sequence[dict[str, Any]],
    already_seen: set[tuple[str, int]],
    max_new_pages: int = 8,
    max_chars_per_page: int = 3200,
    page_entry_builder: Callable[..., dict[str, Any] | None] | None = None,
) -> list[dict[str, Any]]:
    """Bounded Round-2 retrieval driven by the LLM's explicit missing-item queries and TOC page hints."""
    build_entry = page_entry_builder or _build_page_entry
    new_entries: list[dict[str, Any]] = []
    seen = set(already_seen)

    allowed_docs = tuple(d for d in target_docs if d in scope.documents and scope.pinned_document in (None, d)
                         and (scope.allowed_documents is None or d in scope.allowed_documents))
    if not allowed_docs:
        return []
    # Visit every explicitly requested physical page before offset guesses.
    # One request must not exhaust the budget with its neighbours.
    if max_new_pages <= 0:
        return []
    for delta in (0, 1, 2, -1):
        for req in requested_pages[:8]:
            if not isinstance(req, dict):
                continue
            default_doc = allowed_docs[0] if len(allowed_docs) == 1 else ""
            doc = str(req.get("document_id") or default_doc).strip()
            pg_1 = req.get("page_1based")
            if doc not in allowed_docs or type(pg_1) is not int or pg_1 < 1:
                continue
            pg_0 = pg_1 - 1 + delta
            if pg_0 < 0:
                continue
            if (doc, pg_0) in seen:
                # Permit an expanded re-read on delta=0 when an explicitly requested page may have been clipped earlier
                if delta != 0:
                    continue
                entry = build_entry(retriever, scope, doc, pg_0, max_chars_per_page=max(max_chars_per_page, 6000))
                if entry is not None:
                    new_entries.append(entry)
                    if len(new_entries) >= max_new_pages:
                        return new_entries
                continue
            entry = build_entry(retriever, scope, doc, pg_0, max_chars_per_page=max(max_chars_per_page, 4800))
            if entry is not None:
                seen.add((doc, pg_0))
                new_entries.append(entry)
                if len(new_entries) >= max_new_pages:
                    return new_entries

    # 2. Run Hybrid BM25 + Dense search on each targeted follow-up query
    for fq in follow_up_queries[:3]:
        fq_str = str(fq or "").strip()
        if not fq_str:
            continue
        expanded = _expand_financial_query(fq_str)
        bm25_hits = _bm25_rank_pages(retriever, allowed_docs, expanded)
        dense_hits = (
            list(retriever.retrieve(expanded, top_k=10, document_ids=allowed_docs))
            if hasattr(retriever, "retrieve")
            else []
        )
        rrf: dict[tuple[str, int], float] = defaultdict(float)
        ch_map: dict[tuple[str, int], dict[str, Any]] = {}
        for rank, (_, doc, pg) in enumerate(bm25_hits[:20], start=1):
            rrf[(doc, pg)] += 1.4 / (15.0 + rank)
        for rank, ch in enumerate(dense_hits[:15], start=1):
            doc = ch.get("document_id") or ch.get("doc_name")
            pg = ch.get("page_number")
            if isinstance(doc, str) and type(pg) is int and doc in allowed_docs and scope.contains(ch):
                rrf[(doc, pg)] += 1.0 / (15.0 + rank)
                ch_map.setdefault((doc, pg), ch)
        for (doc, pg), _ in sorted(rrf.items(), key=lambda x: x[1], reverse=True):
            if (doc, pg) in seen:
                continue
            entry = build_entry(
                retriever,
                scope,
                doc,
                pg,
                rep_chunk=ch_map.get((doc, pg)),
                max_chars_per_page=max_chars_per_page,
            )
            if entry is not None:
                seen.add((doc, pg))
                new_entries.append(entry)
                if len(new_entries) >= max_new_pages:
                    return new_entries
    return new_entries
