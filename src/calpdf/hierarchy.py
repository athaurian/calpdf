"""Global hierarchy model for printed table-of-contents entries.

The parser assigns a level to each entry from the line in front of it. That
local view cannot tell a chapter that starts on an indented line from a
subsection, and OCR jitter turns one indentation into several. This module adds
a second pass over the whole printed ToC.

Every entry gets a discrete signature ``(keyword_class, numbering_schema,
case_style, x_indent_band, font_tier)``, with the x band and font tier from 1D
gap clustering so neither depends on pdftotext space counts. Each signature
class keeps one depth, front/back-matter sentinels are anchored to the top
chapter level, and the monotonic invariant guarantees that no step descends by
more than one level.

:func:`assign_global_levels` returns ``None`` when the ToC has no global
skeleton, so the caller keeps the local per-entry levels.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from statistics import median
from typing import Optional, Sequence

# Keyword classes.
PART = "PART"
BOOK = "BOOK"
CHAPTER = "CHAPTER"
SECTION = "SECTION"
APPENDIX = "APPENDIX"
FRONT_BACK = "FRONT_BACK"
NONE = "NONE"

# Numbering schemas.
ROMAN = "ROMAN"
ARABIC = "ARABIC"
DOTTED_2 = "DOTTED_2"
DOTTED_3 = "DOTTED_3"
ALPHA = "ALPHA"

_KEYWORD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (APPENDIX, re.compile(r"^appendix(?:es)?\b", re.IGNORECASE)),
    (PART, re.compile(r"^part\b", re.IGNORECASE)),
    (BOOK, re.compile(r"^book\b", re.IGNORECASE)),
    (CHAPTER, re.compile(r"^chapter\b", re.IGNORECASE)),
    (SECTION, re.compile(r"^section\b", re.IGNORECASE)),
    (
        FRONT_BACK,
        re.compile(
            r"^(?:preface|foreword|introduction|acknowledg|bibliography|index|"
            r"glossary|contents|dedication|epigraph|notes|references|afterword|"
            r"conclusion|prologue|epilogue|list of|abbreviations|chronology|"
            r"credits|colophon|errata)\b",
            re.IGNORECASE,
        ),
    ),
)

_LABEL = re.compile(r"^(?:chapter|part|section|appendix|unit|book)\s+", re.IGNORECASE)
_DOTTED_3 = re.compile(r"^\d+\.\d+\.\d+")
_DOTTED_2 = re.compile(r"^\d+\.\d+")
_ARABIC = re.compile(r"^\d+")
_ROMAN = re.compile(r"^[IVXLC]+(?:[.)]|\s)")
_ALPHA = re.compile(r"^[A-Za-z][.)]\s")
# A merged two-column row retains a bare page number before a section number,
# such as ``Cell 536 9.2.3 Large-Signal Operation``.
_MERGED_SECTION = re.compile(r"^\S.{0,30}?\b\d{1,4}\s+(\d+\.\d+(?:\.\d+)?)\b")

_KEYWORD_DEPTH = {
    PART: 1,
    BOOK: 1,
    CHAPTER: 1,
    APPENDIX: 1,
    FRONT_BACK: 1,
    SECTION: 2,
}
_NUMBERING_DEPTH = {
    ROMAN: 1,
    ARABIC: 1,
    DOTTED_2: 2,
    DOTTED_3: 3,
    ALPHA: 2,
}
_CONTAINERS = frozenset({PART, BOOK, CHAPTER, APPENDIX})
_KEYWORD_RANK = {PART: 0, BOOK: 0, CHAPTER: 1, APPENDIX: 1, SECTION: 2}

_SENTINELS = frozenset({FRONT_BACK, APPENDIX})
_BODY_ANCHORS = frozenset({CHAPTER, PART, BOOK})


@dataclass(frozen=True)
class EntrySignals:
    """One ToC entry as the hierarchy model sees it.

    ``x`` is the span left edge in points, ``size`` the span font size, and
    ``indent`` the pdftotext space count. ``level`` is the local level from the
    per-entry heuristics, which the global pass keeps unless its signature
    class agrees strongly.
    """

    title: str
    x: Optional[float] = None
    size: Optional[float] = None
    indent: int = 0
    level: int = 1


@dataclass(frozen=True, order=True)
class Signature:
    """Discrete structural signature of one ToC entry."""

    keyword: str
    numbering: str
    case: str
    x_band: int
    font_tier: int


def keyword_class(title: str) -> str:
    """Classify the leading structural keyword of *title*."""
    text = title.strip()
    for name, pattern in _KEYWORD_PATTERNS:
        if pattern.match(text):
            return name
    return NONE


def numbering_schema(title: str) -> str:
    """Classify the numbering prefix of *title*.

    A leading structural label is skipped, so ``Chapter 4`` is ARABIC and
    ``Part II`` is ROMAN. A merged two-column row that starts with a title
    fragment and a bare page number before a dotted section number is read as
    that section's schema.
    """
    text = title.strip()
    label = _LABEL.match(text)
    rest = text[label.end() :] if label else text
    if _DOTTED_3.match(rest):
        return DOTTED_3
    if _DOTTED_2.match(rest):
        return DOTTED_2
    if _ARABIC.match(rest):
        return ARABIC
    if _ROMAN.match(rest):
        return ROMAN
    if _ALPHA.match(rest):
        return ALPHA
    merged = _MERGED_SECTION.match(text)
    if merged is not None:
        return DOTTED_3 if merged.group(1).count(".") >= 2 else DOTTED_2
    return NONE


def case_style(title: str) -> str:
    """Classify the letter case of *title* as UPPER, TITLE or LOWER."""
    letters = [char for char in title if char.isalpha()]
    if not letters:
        return "LOWER"
    upper = sum(1 for char in letters if char.isupper()) / len(letters)
    if upper >= 0.8:
        return "UPPER"
    words = [word for word in title.split() if word[:1].isalpha()]
    if words and sum(1 for word in words if word[0].isupper()) / len(words) >= 0.6:
        return "TITLE"
    return "LOWER"


def cluster_1d(values: Sequence[float], min_gap: float) -> dict[float, int]:
    """Cluster 1D values into bands by splitting at wide gaps.

    The split threshold is ``min_gap``, raised to half the median positive gap
    when the values are spread out, so a ladder of real indentation steps is not
    fragmented by small jitter. Bands are numbered from the smallest value.
    """
    unique = sorted(set(values))
    if not unique:
        return {}
    gaps = sorted(
        b - a for a, b in zip(unique, unique[1:], strict=False) if b - a > 0.5
    )
    threshold = min_gap
    if gaps:
        threshold = max(min_gap, 0.5 * gaps[len(gaps) // 2])
    bands: list[list[float]] = [[unique[0]]]
    for value in unique[1:]:
        if value - bands[-1][-1] > threshold:
            bands.append([value])
        else:
            bands[-1].append(value)
    return {value: index + 1 for index, band in enumerate(bands) for value in band}


def _resolve_x(entries: Sequence[EntrySignals]) -> list[float]:
    """Return one x value per entry, recovering missing span edges.

    Entries parsed from pdftotext text may lack a span match. Their left edge
    is estimated from the character indent with the scale and offset fitted on
    the entries that do have both values.
    """
    pairs = [
        (entry.x, float(entry.indent))
        for entry in entries
        if entry.x is not None and entry.indent > 0
    ]
    scale = median([x / indent for x, indent in pairs]) if pairs else 5.0
    with_x = [entry.x for entry in entries if entry.x is not None]
    offset = (
        median(
            [entry.x - scale * entry.indent for entry in entries if entry.x is not None]
        )
        if with_x
        else 0.0
    )
    return [
        entry.x if entry.x is not None else scale * entry.indent + offset
        for entry in entries
    ]


def _font_tiers(sizes: Sequence[Optional[float]]) -> list[int]:
    """Return one font tier per entry, largest size first."""
    known = [size for size in sizes if size is not None and size > 0]
    if not known:
        return [1] * len(sizes)
    fill = median(known)
    values = [size if size is not None and size > 0 else fill for size in sizes]
    unique = sorted(set(values))
    clusters: list[list[float]] = [[unique[0]]]
    for value in unique[1:]:
        if value - clusters[-1][-1] > 0.6:
            clusters.append([value])
        else:
            clusters[-1].append(value)
    band = {
        value: index + 1 for index, cluster in enumerate(clusters) for value in cluster
    }
    count = len(clusters)
    return [count - band[value] + 1 for value in values]


def x_indent_bands(entries: Sequence[EntrySignals]) -> list[int]:
    """Return the 1D gap-clustered x band of every entry.

    Missing span edges are estimated from the character indent first, so the
    bands always come from one consistent horizontal coordinate.
    """
    x_values = _resolve_x(entries)
    bands = cluster_1d(x_values, 4.0)
    return [bands[x] for x in x_values]


def structural_depth(signature: Signature) -> Optional[int]:
    """Return the depth implied by structural precedence, or None.

    Keyword labels and numbering schemas each imply a depth, and the deeper
    one takes precedence when both are present (``Chapter 3.1`` is a
    second-level entry).
    """
    depths = [
        depth
        for depth in (
            _KEYWORD_DEPTH.get(signature.keyword),
            _NUMBERING_DEPTH.get(signature.numbering),
        )
        if depth is not None
    ]
    return max(depths) if depths else None


def _signatures(entries: Sequence[EntrySignals]) -> list[Signature]:
    x_values = _resolve_x(entries)
    x_bands = cluster_1d(x_values, 4.0)
    tiers = _font_tiers([entry.size for entry in entries])
    return [
        Signature(
            keyword=keyword_class(entry.title),
            numbering=numbering_schema(entry.title),
            case=case_style(entry.title),
            x_band=x_bands[x],
            font_tier=tier,
        )
        for entry, x, tier in zip(entries, x_values, tiers, strict=False)
    ]


def _transition(
    a: Signature, b: Signature, a_base: Optional[int], b_base: Optional[int]
) -> Optional[tuple[Signature, Signature]]:
    """Return the (shallower, deeper) hint for one adjacent pair, or None.

    The x band decides first because it is the printed layout. Structural
    numbering breaks ties, then keyword rank and container labels. A hint that
    contradicts two known structural depths is discarded before this.
    """
    if a == b:
        return None
    if a.x_band != b.x_band:
        return (a, b) if a.x_band < b.x_band else (b, a)
    if a_base is not None and b_base is not None and a_base != b_base:
        return (a, b) if a_base < b_base else (b, a)
    if (
        a.keyword in _KEYWORD_RANK
        and b.keyword in _KEYWORD_RANK
        and _KEYWORD_RANK[a.keyword] != _KEYWORD_RANK[b.keyword]
    ):
        return (a, b) if _KEYWORD_RANK[a.keyword] < _KEYWORD_RANK[b.keyword] else (b, a)
    if a.keyword in _CONTAINERS and b.keyword not in _CONTAINERS:
        return (a, b)
    if b.keyword in _CONTAINERS and a.keyword not in _CONTAINERS:
        return (b, a)
    return None


def _enforce_monotonic(levels: Sequence[int]) -> list[int]:
    """Normalize levels to tree depths so no step descends more than one.

    Raw levels are an ordered ladder, not counts. Walking the sequence with a
    stack of open ancestors gives each entry its depth in the tree the ladder
    describes: an entry deeper than the previous one is exactly one level
    deeper, and an entry that pops back returns to the lower depth instead of
    staying at a clamped level.
    """
    result: list[int] = []
    stack: list[int] = []
    for level in levels:
        while stack and stack[-1] >= level:
            stack.pop()
        stack.append(level)
        result.append(len(stack))
    return result


def _is_sentinel(title: str) -> bool:
    return keyword_class(title) in _SENTINELS


def _body_entry(title: str) -> bool:
    """True for an entry that anchors the body of the book."""
    return keyword_class(title) in _BODY_ANCHORS or numbering_schema(title) in (
        ARABIC,
        ROMAN,
    )


def _anchor_level(levels: Sequence[int], entries: Sequence[EntrySignals]) -> int:
    candidates = [
        level
        for entry, level in zip(entries, levels, strict=False)
        if _body_entry(entry.title)
    ]
    return min(candidates) if candidates else min(levels)


def _anchor_sentinels(
    levels: Sequence[int], entries: Sequence[EntrySignals]
) -> list[int]:
    """Pull boundary sentinels up to the top chapter level.

    A sentinel that appears before the first body entry (front matter) or
    after the last one (back matter) is a structural boundary, so it never
    nests under the last subsection of a chapter. A sentinel inside the body,
    such as an ``Introduction`` section under Chapter 1, is left alone.
    """
    anchor = _anchor_level(levels, entries)
    result = list(levels)
    for index, (entry, level) in enumerate(zip(entries, result, strict=False)):
        if not _is_sentinel(entry.title):
            continue
        before = any(_body_entry(other.title) for other in entries[:index])
        after = any(_body_entry(other.title) for other in entries[index + 1 :])
        if not before or not after:
            result[index] = min(level, anchor)
    return result


def assign_global_levels(
    entries: Sequence[EntrySignals], max_depth: Optional[int] = None
) -> Optional[list[int]]:
    """Map the ToC to a global hierarchy and repair the level sequence.

    A ToC has a global skeleton when its numbering implies at least two depths,
    or when it has more than one x band and at least one observed parent-child
    hint. Without a skeleton this returns None and the local per-entry levels
    are the best available signal.

    With a skeleton, each signature class takes the majority of its local
    levels when that majority is strong (at least five members, 90 percent
    agreement) and keeps the per-entry level otherwise. Boundary sentinels are
    then anchored to the top chapter level, and the monotonic invariant is
    enforced.
    """
    if len(entries) < 2:
        return None
    signatures = _signatures(entries)
    bases = [structural_depth(signature) for signature in signatures]
    known = {base for base in bases if base is not None}
    hints = [
        hint
        for a, b, a_base, b_base in zip(
            signatures, signatures[1:], bases, bases[1:], strict=False
        )
        if (hint := _transition(a, b, a_base, b_base)) is not None
    ]
    if not known:
        return None
    if len(known) < 2 and (
        len({signature.x_band for signature in signatures}) < 2 or not hints
    ):
        return None

    members: dict[Signature, list[int]] = {}
    for signature, entry in zip(signatures, entries, strict=False):
        members.setdefault(signature, []).append(entry.level)

    levels: list[int] = []
    for signature, entry in zip(signatures, entries, strict=False):
        counts = Counter(members[signature])
        level, count = counts.most_common(1)[0]
        support = count / len(members[signature])
        if len(members[signature]) < 5 or support < 0.9:
            level = entry.level
        # A dotted section label names its level even when the local
        # heuristics assign every line chapter level.
        if signature.keyword == SECTION and signature.numbering in (
            DOTTED_2,
            DOTTED_3,
        ):
            level = max(level, structural_depth(signature) or level)
        levels.append(level)

    levels = _anchor_sentinels(levels, entries)
    levels = _enforce_monotonic(levels)
    if max_depth is not None:
        levels = [min(level, max_depth) for level in levels]
    return levels
