"""Language detection and value-preserving translation helpers."""

from __future__ import annotations

import re
from collections import Counter
from typing import Literal


TargetLanguage = Literal["en", "vi"]

_CITATION = re.compile(r"\[Source\s+\d+\]")
_MONTHS = "January February March April May June July August September October November December".split()
_ENGLISH_DATE = re.compile(
    r"\b(?:at|on|as of)\s+(?:" + "|".join(_MONTHS) + r")\s+\d{1,2},?\s+(?:19|20)\d{2}\b",
    re.IGNORECASE,
)
_NUMBERED_VALUE = re.compile(
    r"(?<!\w)(?:(?:FY|Q|H)\s*)?\(?[$€£]?\s*-?\d[\d,]*(?:\.\d+)?%?\)?(?:-[A-Za-z]\b|[A-Za-z]{1,6})?(?!\w)",
    re.IGNORECASE,
)
_ANY_DIGIT = re.compile(r"\d")
_PLACEHOLDER = re.compile(r"ZXFSKEEP\[([A-Z]+)\]QXZ")
_LANGUAGE_HINTS = re.compile(
    r"\b(?:bao|cáo|tài|chính|doanh|thu|lợi|nhuận|tài sản|tiền|vốn|nợ|năm|quý|công ty|"
    r"bao nhiêu|như thế nào|là gì|tăng|giảm|so với|theo|của|được|nào|tại|trong)\b",
    re.IGNORECASE,
)


def is_vietnamese(text: str) -> bool:
    """Detect Vietnamese from diacritics or common words when users omit accents."""
    if re.search(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", text, re.I):
        return True
    return bool(_LANGUAGE_HINTS.search(text))


def _alpha(value: int) -> str:
    """Encode a zero-based index in letters so tokens contain no digit spans."""
    value += 1
    output = ""
    while value:
        value, digit = divmod(value - 1, 26)
        output = chr(ord("A") + digit) + output
    return output


def protect_translation_atoms(text: str) -> tuple[str, dict[str, str], list[str]]:
    """Hide citations and numeric/formula atoms while translating surrounding prose."""
    matches = list(_CITATION.finditer(text))
    occupied = [(match.start(), match.end()) for match in matches]
    for match in _ENGLISH_DATE.finditer(text):
        matches.append(match)
        occupied.append((match.start(), match.end()))
    for match in _NUMBERED_VALUE.finditer(text):
        if any(match.start() < end and match.end() > start for start, end in occupied):
            continue
        matches.append(match)
        occupied.append((match.start(), match.end()))
    matches.sort(key=lambda match: match.start())

    replacements: dict[str, str] = {}
    protected: list[str] = []
    output = text
    for index, match in reversed(list(enumerate(matches))):
        token = f"ZXFSKEEP[{_alpha(index)}]QXZ"
        replacements[token] = match.group(0)
        if _CITATION.fullmatch(match.group(0)):
            protected.append(token)
        output = output[:match.start()] + token + output[match.end():]
    protected.reverse()
    return output, replacements, protected


def restore_translation_atoms(text: str, replacements: dict[str, str], citation_tokens: list[str]) -> str:
    """Reject translations that alter numbers, citations, or their order."""
    found = _PLACEHOLDER.findall(text)
    tokens = [f"ZXFSKEEP[{letters}]QXZ" for letters in found]
    if Counter(tokens) != Counter(replacements.keys()):
        raise ValueError("Translation changed or omitted a protected value or citation")
    observed_citations = [token for token in tokens if token in citation_tokens]
    if observed_citations != citation_tokens:
        raise ValueError("Translation changed the order of source citations")
    without_tokens = _PLACEHOLDER.sub("", text)
    if _ANY_DIGIT.search(without_tokens):
        raise ValueError("Translation introduced a new numeric value")
    restored = text
    for token, original in replacements.items():
        restored = restored.replace(token, original)
    return restored.strip()


def nonnegative_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None
