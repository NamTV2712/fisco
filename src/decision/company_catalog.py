"""Company aliases reused and extended from the source repository catalog."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass


# Reused from Enterprise_Document_QA/src/company_entities.py at
# 2ac043347f57e257dac4e2947a57dfced8709d97, then extended by corpus metadata.
DEFAULT_COMPANY_ALIASES: dict[str, tuple[str, ...]] = {
    "AAPL": ("apple", "aapl"),
    "MSFT": ("microsoft", "msft"),
    "AMZN": ("amazon", "amzn"),
    "GOOGL": ("alphabet", "google", "googl"),
    "META": ("meta", "facebook"),
    "NVDA": ("nvidia", "nvda"),
    "TSLA": ("tesla", "tsla"),
    "MS": ("morgan stanley",),
    "MCD": ("mcdonald's", "mcdonalds"),
    "INTC": ("intel", "intc"),
    "COST": ("costco",),
    "AXP": ("american express", "amex", "axp"),
    "MGM": ("mgm resorts", "mgm resorts international", "mgm"),
    "GE": ("general electric", "ge aerospace"),
    "HON": ("honeywell", "hon"),
}

_LEGAL_SUFFIXES = {
    "inc", "incorporated", "corp", "corporation", "co", "company",
    "limited", "ltd", "plc", "llc", "lp", "holdings", "group",
}
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_WORD_TICKERS = frozenset({"COST"})


def normalize_entity(value: str) -> str:
    return " ".join(_TOKEN_RE.findall(value.casefold()))


def _base_company_alias(value: str) -> str:
    tokens = normalize_entity(value).split()
    while tokens and tokens[-1] in _LEGAL_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def filing_aliases(issuers: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Only use unambiguous short names derived from the current filing inventory."""
    owners: dict[str, set[str]] = defaultdict(set)
    for name, ticker in issuers:
        if not ticker or not name:
            continue
        owners[ticker.casefold()].add(ticker)
        owners[name.casefold()].add(ticker)
        base = _base_company_alias(name).removeprefix("the ")
        if len(base) >= 4:
            owners[base].add(ticker)
        short = base.removesuffix(" systems")
        if len(short) >= 4:
            owners[short].add(ticker)
        if "&" in name and len(base.split()) == 2:
            left, right = base.split()
            owners[f"{left} & {right}"].add(ticker)
            owners[f"{left} and {right}"].add(ticker)
            if left[0] + right[0] == ticker.casefold():
                owners[f"{left[0]}&{right[0]}"].add(ticker)
    return {alias: next(iter(ids)) for alias, ids in owners.items() if len(ids) == 1}


def expand_frozen_aliases(question: str, issuers: Iterable[tuple[str, str]]) -> str:
    """Match longest first and preserve full legal names and literal tickers."""
    rows = list(issuers)
    aliases = filing_aliases(rows)
    if not aliases:
        return question
    literals = {value.casefold() for row in rows for value in row if value}
    terms = "|".join(map(re.escape, sorted(aliases, key=len, reverse=True)))
    return re.sub(
        rf"(?<!\w)(?:{terms})(?!\w)",
        lambda m: m[0] if m[0].casefold() in literals else aliases[m[0].casefold()],
        question, flags=re.I,
    )


@dataclass(frozen=True)
class CompanyMatch:
    entity_id: str
    canonical_name: str
    matched_alias: str


class CompanyCatalog:
    """Resolve query mentions against a caller-supplied document catalog."""

    def __init__(self, aliases: Mapping[str, Iterable[str]] | None = None):
        source = aliases or DEFAULT_COMPANY_ALIASES
        normalized: dict[str, tuple[str, ...]] = {}
        names: dict[str, str] = {}
        alias_owners: dict[str, set[str]] = defaultdict(set)
        for raw_entity_id, raw_aliases in source.items():
            entity_id = str(raw_entity_id).strip()
            if not entity_id:
                continue
            raw_alias_list = [str(alias).strip() for alias in raw_aliases if alias]
            candidates = {entity_id, *raw_alias_list}
            expanded = set(candidates)
            for alias in tuple(candidates):
                base = _base_company_alias(alias)
                if base:
                    expanded.add(base)
            clean_aliases = tuple(
                sorted(
                    {alias.strip() for alias in expanded if normalize_entity(alias)},
                    key=lambda alias: (-len(normalize_entity(alias)), alias.casefold(), alias),
                )
            )
            normalized[entity_id] = clean_aliases
            names[entity_id] = next(
                iter(sorted(raw_alias_list, key=lambda alias: (-len(alias), alias.casefold(), alias))),
                entity_id,
            )
            for alias in clean_aliases:
                alias_owners[normalize_entity(alias)].add(entity_id)
        self._aliases = normalized
        self._names = names
        self._alias_owners = dict(alias_owners)
        self._identifier_owners: dict[str, set[str]] = defaultdict(set)
        self._issuer_ciks: dict[str, set[int]] = defaultdict(set)

    def register_identifiers(self, entity: str, symbols: Iterable[str], ciks: Iterable[str]) -> None:
        """Keep identifiers separate from legal names and from document ownership."""
        if entity not in self._aliases:
            return
        for symbol in symbols:
            if re.fullmatch(r"[A-Z]{2,5}", symbol):
                self._identifier_owners[symbol].add(entity)
        for cik in ciks:
            if re.fullmatch(r"\d{1,10}", cik) and int(cik):
                self._issuer_ciks[entity].add(int(cik))
                self._identifier_owners[f"CIK {int(cik)}"].add(entity)

    @classmethod
    def from_document_rows(
        cls,
        rows: Iterable[Mapping[str, object]],
        *,
        base: Mapping[str, Iterable[str]] | None = None,
    ) -> "CompanyCatalog":
        base_aliases = base or DEFAULT_COMPANY_ALIASES
        aliases: dict[str, set[str]] = {
            entity: set(values) for entity, values in base_aliases.items()
        }
        base_alias_to_ids: dict[str, set[str]] = defaultdict(set)
        for entity_id, values in base_aliases.items():
            for value in values:
                base_alias_to_ids[normalize_entity(_base_company_alias(value))].add(entity_id)
        for row in rows:
            company = row.get("company")
            ticker = row.get("ticker")
            if not isinstance(company, str) or not company.strip():
                continue
            company_key = normalize_entity(_base_company_alias(company))
            base_matches = base_alias_to_ids.get(company_key, set())
            entity_id = (
                ticker.strip().upper()
                if isinstance(ticker, str) and ticker.strip()
                else next(iter(base_matches))
                if len(base_matches) == 1
                else _base_company_alias(company).upper().replace(" ", "_")
            )
            aliases.setdefault(entity_id, set()).add(company.strip())
            base_alias = _base_company_alias(company)
            if base_alias:
                aliases[entity_id].add(base_alias)
            if isinstance(ticker, str) and ticker.strip():
                aliases[entity_id].add(ticker.strip())
        return cls(aliases)

    def identify(self, text: str) -> tuple[CompanyMatch, ...]:
        matches: dict[str, tuple[int, int, str]] = {}
        folded = text.casefold()
        for entity_id, aliases in self._aliases.items():
            for alias in aliases:
                requires_uppercase = (
                    alias.upper() == entity_id
                    and (entity_id in _WORD_TICKERS or bool(re.fullmatch(r"[A-Z]{1,2}", entity_id)))
                )
                pattern = re.compile(
                    rf"(?<![\w]){re.escape(entity_id if requires_uppercase else alias)}(?![\w])",
                    0 if requires_uppercase else re.I,
                )
                found = pattern.search(text if requires_uppercase else folded)
                if found is None:
                    continue
                current = matches.get(entity_id)
                candidate = (found.start(), -len(alias), alias)
                if current is None or candidate < current:
                    matches[entity_id] = candidate
        for token, owners in self._identifier_owners.items():
            if token.startswith("CIK "):
                found = re.search(rf"\bCIK\s*[:#]?\s*0*{token[4:]}\b", text, re.I)
            else:
                found = re.search(rf"(?<!\w){token}(?!\w)", text, re.I)
                if token in {"EPS", "EBIT", "ROE", "ROA", "FCF", "NAV", "CFO", "CEO", "USD", "GAAP", "SEC"}:
                    found = re.search(rf"(?:\$|\bticker\s*[:=]?\s*){token}(?!\w)", text, re.I)
                    if not found:
                        continue
                # An unmarked common word or a short lowercase token is not a ticker.
                if found and not (found[0][-len(token):].isupper() or (len(token) >= 3 and found[0][0].isupper()
                                                        and found[0][-1].isupper())):
                    continue
            if not found:
                continue
            competing = self._alias_owners.get(normalize_entity(token), set())
            if len(owners | competing) != 1:
                return ()
            entity = next(iter(owners))
            if len(self._issuer_ciks[entity]) > 1:
                return ()
            matches.setdefault(entity, (found.start(), -len(token), token))
        ordered = sorted(matches.items(), key=lambda item: (item[1][0], item[0]))
        result = []
        for entity_id, (_, _, alias) in ordered:
            owners = self._alias_owners.get(normalize_entity(alias), set())
            if len(owners) > 1:
                continue
            result.append(
                CompanyMatch(
                    entity_id=entity_id,
                    canonical_name=self._names[entity_id],
                    matched_alias=alias,
                )
            )
        return tuple(result)

    def metadata_entity_id(self, *values: object) -> str | None:
        for raw in values:
            if not isinstance(raw, str) or not raw.strip():
                continue
            normalized = normalize_entity(raw)
            exact = [
                entity_id
                for entity_id, aliases in self._aliases.items()
                if any(normalize_entity(alias) == normalized for alias in aliases)
            ]
            if len(exact) == 1:
                return exact[0]
            # SEC document IDs commonly begin with their ticker.
            prefix = normalized.split()[0].upper() if normalized else ""
            if prefix in self._aliases:
                return prefix
        return None

    def aliases_for(self, entity_id: str) -> tuple[str, ...]:
        return self._aliases.get(entity_id, ())
