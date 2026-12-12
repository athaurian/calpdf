"""Shared text normalization, numbering and similarity helpers.

These helpers are used by the enrich-toc parser, the link-refs resolver and
the evaluation harness. They operate on plain strings only: folding titles
to a comparable form, parsing roman numerals and section keys, and measuring
token or trigram overlap.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional


_PAGE_TOKEN = r"[A-Za-z]-\d{1,4}|\d{1,4}|[ivxlcdm]{1,7}"


_DOT_RUN = re.compile(r"(?:[.·…]\s*){2,}")


_PURE_PAGE = re.compile(
    r"^[\[(]?\s*(?:page\s+)?(\d{1,4}|[ivxlcdm]{1,7})\s*[\])]?$",
    re.IGNORECASE,
)


_SECTION_PREFIX = re.compile(r"^(\d+(?:\.\d+)*)[.)]?\s")


_CHAPTER_PREFIX = re.compile(
    r"^(chapter|part|section|appendix|unit|book)\b", re.IGNORECASE
)


_ROMAN_PREFIX = re.compile(r"^([IVXLC]+)[.)]?\s+\S")


_ROMAN = re.compile(r"^[ivxlcdm]+j?$", re.IGNORECASE)


_ROMAN_VALUES = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


_CANONICAL_ROMAN = re.compile(
    r"m{0,4}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
)


_ARCHAIC_ROMAN = re.compile(
    r"m{0,4}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,4})"
)


_MAX_ROMAN_PAGE = 150


def _roman_to_int(text: str) -> Optional[int]:
    """Convert a roman numeral to an integer, or return None.

    Only canonical numerals are accepted, so English words spelled with roman
    letters such as ``civil`` and ``mild`` do not become numbers. ``mix`` is a
    canonical 1009 (M + IX) and is left to the page cap. Historical forms are
    tolerated only in lowercase text, the shape OCR leaves in scanned margins:
    a trailing ``j`` stands for ``i`` and a run of four ``i`` characters is
    allowed. Uppercase prose such as initials ``IJ`` or ``IIII`` stays
    non-numeric.
    """
    lowered = text.lower()
    archaic = text == lowered
    if archaic and len(lowered) > 1 and lowered.endswith("j"):
        lowered = lowered[:-1] + "i"
    if not lowered or not (
        _CANONICAL_ROMAN.fullmatch(lowered)
        or (archaic and _ARCHAIC_ROMAN.fullmatch(lowered))
    ):
        return None
    total = 0
    previous = 0
    for char in reversed(lowered):
        value = _ROMAN_VALUES.get(char)
        if value is None:
            return None
        if value < previous:
            total -= value
        else:
            total += value
            previous = value
    return total if total > 0 else None


def _page_value(token: str, max_roman: Optional[int] = None) -> Optional[int]:
    """Turn a printed page token into an integer.

    Roman values are capped at ``min(max_roman, 150)`` so dates such as
    ``MDCCCXC`` and stray ``M``/``D``/``C`` tokens never map to pages in the
    hundreds. Arabic and letter-numbered tokens are not capped.
    """
    token = token.strip()
    if token.isdigit():
        return int(token)
    if _ROMAN.fullmatch(token):
        value = _roman_to_int(token)
        if value is None:
            return None
        limit = (
            _MAX_ROMAN_PAGE if max_roman is None else min(max_roman, _MAX_ROMAN_PAGE)
        )
        return value if value <= limit else None
    match = re.fullmatch(r"[A-Za-z]-(\d+)", token)
    if match:
        return int(match.group(1))
    return None


def _normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=65536)
def _normalize_title(title: str) -> str:
    text = unicodedata.normalize("NFKD", title)
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


_HYPHEN_BREAK = re.compile(r"(?<=[A-Za-z])-[ \t]*\n[ \t]*(?=[a-z])")


_ENGLISH_NUMBERS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
    "thousand": 1000,
}

_NUMBER_CONTEXT = frozenset(
    {
        "chapter",
        "part",
        "section",
        "book",
        "appendix",
        "unit",
        "volume",
        "vol",
        "act",
        "scene",
        "figure",
        "fig",
        "table",
        "plate",
        "page",
        "p",
    }
)


def _parse_number_words(tokens: list[str], start: int) -> tuple[int, int]:
    total = 0
    current = 0
    index = start
    while index < len(tokens):
        word = tokens[index]
        if word == "and" and index > start:
            index += 1
            continue
        value = _ENGLISH_NUMBERS.get(word)
        if value is None:
            break
        if value == 100:
            current = max(current, 1) * 100
        elif value == 1000:
            total += max(current, 1) * 1000
            current = 0
        else:
            current += value
        index += 1
    return total + current, index - start


def _canonical_number_tokens(normalized: str, anchor_words: bool = False) -> str:
    """Rewrite arabic, roman and English number tokens to one arabic form.

    ``chapter 3``, ``chapter iii`` and ``chapter three`` all become
    ``chapter 3`` so a heading title can confirm a target page that prints the
    number in any of the three notations. Single-letter roman numerals convert
    only after a structural keyword, so the pronoun ``i`` and variables such as
    ``x`` stay words.

    With *anchor_words*, an English number word run converts only at the start
    of the text or directly after a structural keyword. Page text normalized
    this way keeps ordinary prose such as ``in one case`` as words, so prose
    cannot confirm a numbered heading.
    """
    tokens = normalized.split()
    result: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in _ENGLISH_NUMBERS:
            anchored = (
                not anchor_words
                or index == 0
                or (bool(result) and result[-1] in _NUMBER_CONTEXT)
            )
            if anchored:
                value, consumed = _parse_number_words(tokens, index)
                result.append(str(value))
                index += consumed
                continue
        if re.fullmatch(r"[ivxlcdm]+", token):
            roman = _roman_to_int(token)
            if (
                roman is not None
                and roman <= _MAX_ROMAN_PAGE
                and (len(token) >= 2 or (result and result[-1] in _NUMBER_CONTEXT))
            ):
                result.append(str(roman))
                index += 1
                continue
        result.append(token)
        index += 1
    return " ".join(result)


@lru_cache(maxsize=65536)
def _normalize_for_match(text: str, anchor_words: bool = False) -> str:
    """Normalize text for heading-to-page confirmation.

    Compatibility forms (ligatures, curly quotes, dashes) are folded with
    NFKC, hyphenated line breaks are joined, and number tokens are made
    comparable across arabic, roman and English-word notations. With
    *anchor_words*, English number words convert only at the start of the text
    or after a structural keyword, which keeps prose from confirming a heading
    number.
    """
    text = unicodedata.normalize("NFKC", text)
    text = _HYPHEN_BREAK.sub("", text)
    return _canonical_number_tokens(_normalize_title(text), anchor_words)


@lru_cache(maxsize=65536)
def _strip_numbering(text: str) -> str:
    text = re.sub(
        r"^(chapter|part|section|appendix|unit|book)\s+[\divxlcdm]+[.)]?\s*",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"^\d+(?:\.\d+)*[.)]?\s*", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _compact(text: str) -> str:
    """Remove spaces, for titles that are letter-spaced in the PDF."""
    return text.replace(" ", "")


@lru_cache(maxsize=65536)
def _trigrams(text: str) -> frozenset[str]:
    padded = f"  {text} "
    return frozenset(padded[index : index + 3] for index in range(len(padded) - 2))


def _dice(left: frozenset[str], right: frozenset[str]) -> float:
    """Sørensen-Dice coefficient of two sets."""
    if not left or not right:
        return 0.0
    return 2 * len(left & right) / (len(left) + len(right))


@dataclass(frozen=True)
class _TitleFeatures:
    normalized: str
    stripped: str
    compact: str
    normalized_trigrams: frozenset[str]
    stripped_trigrams: frozenset[str]
    compact_trigrams: frozenset[str]
    tokens: frozenset[str]


@lru_cache(maxsize=65536)
def _title_features(title: str) -> _TitleFeatures:
    normalized = _normalize_title(title)
    stripped = _strip_numbering(normalized)
    compact = _compact(normalized)
    return _TitleFeatures(
        normalized=normalized,
        stripped=stripped,
        compact=compact,
        normalized_trigrams=_trigrams(normalized),
        stripped_trigrams=_trigrams(stripped),
        compact_trigrams=_trigrams(compact),
        tokens=frozenset(stripped.split()),
    )


def _feature_similarity(left: _TitleFeatures, right: _TitleFeatures) -> float:
    """Compare two precomputed feature sets with the title_similarity rules."""
    if not left.normalized or not right.normalized:
        return 0.0
    best = _dice(left.normalized_trigrams, right.normalized_trigrams)
    if left.stripped and right.stripped:
        best = max(best, _dice(left.stripped_trigrams, right.stripped_trigrams))
    if left.compact and right.compact:
        best = max(best, _dice(left.compact_trigrams, right.compact_trigrams))
    if len(left.tokens) >= 3 and len(right.tokens) >= 3:
        overlap = len(left.tokens & right.tokens) / max(
            len(left.tokens), len(right.tokens)
        )
        best = max(best, overlap)
    return round(best, 4)


def title_similarity(left: str, right: str) -> float:
    """Return a 0-1 similarity between two entry or heading titles."""
    return _feature_similarity(_title_features(left), _title_features(right))


_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "but",
        "by",
        "for",
        "from",
        "had",
        "has",
        "have",
        "he",
        "her",
        "his",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "my",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "she",
        "so",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "upon",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
    ]
)


def _significant_tokens(title: str) -> frozenset[str]:
    """Return the content tokens of a title for line matching."""
    tokens = _normalize_title(title).split()
    significant = [
        token
        for token in tokens
        if len(token) > 1 and token not in _STOPWORDS and not token.isdigit()
    ]
    if significant:
        return frozenset(significant)
    return frozenset(token for token in tokens if token not in _STOPWORDS)


def _numeric_prefix_depth(title: str) -> Optional[int]:
    match = _SECTION_PREFIX.match(title)
    if match is None:
        return None
    return match.group(1).count(".") + 1


def _label_level(title: str) -> Optional[int]:
    if _CHAPTER_PREFIX.match(title) or _ROMAN_PREFIX.match(title):
        return 1
    compact = _compact(_normalize_title(title))
    if re.match(r"^(chapter|part|section|appendix|unit|book)\d", compact):
        return 1
    return None


def _prefix_depth(title: str) -> Optional[int]:
    numeric = _numeric_prefix_depth(title)
    if numeric is not None:
        return numeric
    return _label_level(title)


def _is_caps_line(text: str) -> bool:
    """True when at least 80 percent of the letters are upper case."""
    letters = [char for char in text if char.isalpha()]
    if len(letters) < 2:
        return False
    return sum(1 for char in letters if char.isupper()) / len(letters) >= 0.8


def _is_roman(token: str) -> bool:
    """True for a plausible roman numeral, all lower or all upper case."""
    if not re.fullmatch(r"[ivxlcdm]+j?", token, re.IGNORECASE):
        return False
    if token != token.lower() and token != token.upper():
        return False
    return _roman_to_int(token) is not None


def _number_key(number: str) -> Optional[tuple[int, ...]]:
    """Turn ``2.1``, ``3`` or a roman numeral into a comparable tuple.

    A letter-labelled child number such as ``C.3`` keeps its full key
    ``(100, 3)`` so it can never be confused with its parent ``C``.
    """
    number = number.strip()
    if re.fullmatch(r"\d+(?:\.\d+)*", number):
        return tuple(int(part) for part in number.split("."))
    child = re.fullmatch(r"([ivxlcdm]+)((?:\.\d+)+)", number, re.IGNORECASE)
    if child is not None and _is_roman(child.group(1)):
        value = _roman_to_int(child.group(1))
        if value is not None:
            return (value, *(int(part) for part in child.group(2)[1:].split(".")))
    if _is_roman(number):
        value = _roman_to_int(number)
        return (value,) if value is not None else None
    return None


def _title_key(title: str) -> Optional[tuple[int, ...]]:
    stripped = title.strip()
    label = re.match(
        r"^(chapter|part|section|appendix|unit|book)\s+", stripped, re.IGNORECASE
    )
    if label:
        stripped = stripped[label.end() :]
    match = re.match(r"(\d+(?:\.\d+)*)\b", stripped)
    if match:
        return _number_key(match.group(1))
    match = re.match(r"([ivxlcdm]+)((?:\.\d+)*)\b", stripped, re.IGNORECASE)
    if match:
        return _number_key(match.group(1) + (match.group(2) or ""))
    return None


def _token_f1(left: frozenset[str], right: frozenset[str]) -> float:
    """Token-level F1 between two token sets."""
    if not left or not right:
        return 0.0
    overlap = len(left & right)
    if not overlap:
        return 0.0
    return 2 * overlap / (len(left) + len(right))


def _levenshtein(left: str, right: str) -> int:
    """Edit distance between two strings."""
    if left == right:
        return 0
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for row, char_left in enumerate(left, start=1):
        current = [row]
        for column, char_right in enumerate(right, start=1):
            current.append(
                min(
                    current[column - 1] + 1,
                    previous[column] + 1,
                    previous[column - 1] + (char_left != char_right),
                )
            )
        previous = current
    return previous[-1]


def _levenshtein_similarity(left: str, right: str) -> float:
    longest = max(len(left), len(right))
    if longest == 0:
        return 0.0
    return 1.0 - _levenshtein(left, right) / longest
