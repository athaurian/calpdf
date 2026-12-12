"""Printed-to-physical page mapping.

Reads the PDF's own page labels, infers offset segments from margin page
numbers, and maps a printed page token to a physical page (and back through
the label index).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Optional

import pikepdf

from calpdf.textnorm import _PURE_PAGE, _ROMAN, _page_value


@dataclass
class PageSegment:
    """A run of pages where ``physical = printed + offset`` holds."""

    offset: int
    kind: str
    first: int
    last: int
    pages: int
    physical_start: int
    physical_end: int


@dataclass(frozen=True)
class PageLabelCheck:
    """Outcome of the sampled margin-number check on ``/PageLabels``.

    ``reason`` is ``absent`` when the PDF has no labels, ``trusted`` when the
    samples agree or carry no evidence, ``identity-shift`` when a trivial
    identity map is contradicted by a consistent non-zero shift, and
    ``contradicted`` when non-identity labels are contradicted while no
    sampled page confirms them.
    """

    trusted: bool
    reason: str
    confirms: int
    shifts: dict[int, int]


def _to_roman(value: int) -> str:
    if value <= 0:
        return str(value)
    numerals = (
        (1000, "m"),
        (900, "cm"),
        (500, "d"),
        (400, "cd"),
        (100, "c"),
        (90, "xc"),
        (50, "l"),
        (40, "xl"),
        (10, "x"),
        (9, "ix"),
        (5, "v"),
        (4, "iv"),
        (1, "i"),
    )
    parts: list[str] = []
    for amount, numeral in numerals:
        while value >= amount:
            parts.append(numeral)
            value -= amount
    return "".join(parts)


def _to_letters(value: int) -> str:
    """Render *value* as lowercase letters, a, b, ..., z, aa, ab, ..."""
    parts: list[str] = []
    while value > 0:
        value, remainder = divmod(value - 1, 26)
        parts.append(chr(ord("a") + remainder))
    return "".join(reversed(parts))


def _numeric_tail(label: str) -> Optional[str]:
    match = re.search(r"(\d+)\s*$", label)
    return match.group(1) if match else None


_PAGE_LABEL_SAMPLE_FRACTIONS = (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
_PAGE_LABEL_MIN_DISAGREEMENTS = 3


def _label_token(label: str) -> Optional[tuple[str, int]]:
    """Turn a page label into the same (kind, value) pair as margin tokens."""
    text = label.strip()
    if not text:
        return None
    value = _page_value(text)
    if value is None or value <= 0:
        return None
    return ("roman" if _ROMAN.fullmatch(text) else "arabic", value)


def check_page_labels(
    labels: dict[int, str],
    page_texts: list[str],
    total_pages: int,
) -> PageLabelCheck:
    """Check ``/PageLabels`` against page numbers printed in the margins.

    Evenly spaced body pages are sampled. A trivial identity map contradicted
    by a consistent non-zero shift, or labels that no sampled page confirms
    while several pages disagree by one offset, are treated as untrusted.
    With no evidence either way the labels stay trusted, so image-heavy books
    that print few page numbers are not penalized.
    """
    if not labels:
        return PageLabelCheck(False, "absent", 0, {})
    sample_pages = sorted(
        {
            min(total_pages, max(1, round(total_pages * fraction)))
            for fraction in _PAGE_LABEL_SAMPLE_FRACTIONS
        }
    )
    identity = all(labels.get(page) == str(page) for page in range(1, total_pages + 1))
    confirms = 0
    shifts: Counter[int] = Counter()
    for page in sample_pages:
        if page < 1 or page > len(page_texts):
            continue
        tokens = _page_number_tokens(page_texts[page - 1], total_pages)
        label = _label_token(labels.get(page, ""))
        if not tokens or label is None:
            continue
        if label in tokens:
            confirms += 1
            continue
        if len(tokens) == 1 and tokens[0][0] == label[0]:
            shifts[tokens[0][1] - label[1]] += 1
    contradicted = any(
        shift != 0 and count >= _PAGE_LABEL_MIN_DISAGREEMENTS
        for shift, count in shifts.items()
    )
    if contradicted and identity:
        return PageLabelCheck(False, "identity-shift", confirms, dict(shifts))
    if contradicted and confirms == 0:
        return PageLabelCheck(False, "contradicted", confirms, dict(shifts))
    return PageLabelCheck(True, "trusted", confirms, dict(shifts))


def page_labels_verified(
    labels: dict[int, str],
    page_texts: list[str],
    total_pages: int,
) -> bool:
    """True when the sampled margin numbers do not contradict ``/PageLabels``."""
    return check_page_labels(labels, page_texts, total_pages).trusted


def _format_page_label(style: str, prefix: str, number: int) -> str:
    """Format one page label the way the PDF specification defines it."""
    style = style.lstrip("/")
    if style == "D":
        body = str(number)
    elif style == "R":
        body = _to_roman(number).upper()
    elif style == "r":
        body = _to_roman(number)
    elif style == "A":
        body = _to_letters(number).upper()
    elif style == "a":
        body = _to_letters(number)
    else:
        body = str(number)
    return f"{prefix}{body}"


def page_label_map(pdf: pikepdf.Pdf) -> dict[int, str]:
    """Return the physical-to-printed page label map from ``/PageLabels``."""
    root = pdf.Root
    if "/PageLabels" not in root:
        return {}
    labels_obj = root["/PageLabels"]
    if not isinstance(labels_obj, pikepdf.Dictionary):
        return {}
    nums = labels_obj.get("/Nums")
    if nums is None:
        return {}
    pairs: list[tuple[int, Any]] = []
    for index in range(0, len(nums) - 1, 2):
        try:
            pairs.append((int(nums[index]), nums[index + 1]))
        except (TypeError, ValueError):
            continue
    pairs.sort()
    total = len(pdf.pages)
    labels: dict[int, str] = {}
    for position, (start, spec) in enumerate(pairs):
        end = pairs[position + 1][0] if position + 1 < len(pairs) else total
        if not isinstance(spec, pikepdf.Dictionary):
            continue
        style = str(spec.get("/S", ""))
        prefix = str(spec.get("/P", ""))
        start_number = int(spec.get("/St", 1))
        for page_index in range(max(start, 0), min(end, total)):
            number = start_number + (page_index - start)
            label = _format_page_label(style, prefix, number)
            labels.setdefault(page_index + 1, label)
    return labels


def _line_numbers(line: str) -> list[str]:
    """Extract plausible page numbers from one header or footer line."""
    stripped = line.strip()
    if not stripped:
        return []
    pure = _PURE_PAGE.fullmatch(stripped)
    if pure:
        return [pure.group(1)]
    found: list[str] = []
    match = re.match(r"^(\d{1,4})\s+\S", stripped)
    if match:
        found.append(match.group(1))
    match = re.search(r"\S\s+(\d{1,4})$", stripped)
    if match:
        found.append(match.group(1))
    return found


def _page_number_tokens(text: str, total_pages: int) -> list[tuple[str, int]]:
    """Return (kind, value) page numbers found in a page's margins."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    tokens: list[tuple[str, int]] = []
    for line in [*lines[:2], *lines[-2:]]:
        for token in _line_numbers(line):
            value = _page_value(token, total_pages)
            if value is None or value <= 0:
                continue
            if value > total_pages + 100:
                continue
            if (
                token.isdigit()
                and len(token) == 4
                and 1900 <= value <= 2100
                and not _PURE_PAGE.fullmatch(line.strip())
            ):
                continue
            kind = "roman" if _ROMAN.fullmatch(token) else "arabic"
            pair = (kind, value)
            if pair not in tokens:
                tokens.append(pair)
    return tokens


_MIN_SEGMENT_PAGES = 3
_MAX_SEGMENT_GAP = 10
_MIN_SEGMENT_DENSITY = 0.3


def _cluster_pages(pages: list[int], max_gap: int) -> list[list[int]]:
    """Group page votes into clusters separated by more than *max_gap* pages.

    A cluster tolerates missing pages, so one page without a margin number
    cannot split a long segment in two.
    """
    clusters: list[list[int]] = []
    for page in pages:
        if clusters and page - clusters[-1][-1] <= max_gap:
            clusters[-1].append(page)
        else:
            clusters.append([page])
    return clusters


def _segments_compatible(left: PageSegment, right: PageSegment) -> bool:
    """True when *right* can follow *left* without breaking printed order.

    Segments on disjoint physical spans are separate numbering runs, such as a
    chapter that restarts at 1, and both stay. Segments whose spans overlap
    must keep printed numbers increasing, because they claim the same pages.
    A roman segment may precede an arabic one, which is the single
    front-matter to body transition, but never follow it.
    """
    if right.physical_start < left.physical_start:
        return False
    if left.kind == "arabic" and right.kind == "roman":
        return False
    if right.physical_start > left.physical_end:
        return True
    if left.kind == "roman" and right.kind == "arabic":
        return True
    return right.first >= left.last


def _monotonic_segments(segments: list[PageSegment]) -> list[PageSegment]:
    """Keep the heaviest monotonic subset of *segments*.

    Weight is the number of supporting pages, so a long clean segment wins
    over short spurious ones. At most one roman-to-arabic transition is
    allowed along the chain.
    """
    if not segments:
        return []
    ordered = sorted(
        segments, key=lambda seg: (seg.physical_start, -seg.pages, seg.offset)
    )
    # dp[index][transitions] = (weight, previous index, previous state)
    dp: list[list[tuple[int, Optional[int], int]]] = [
        [(0, None, 0), (0, None, 0)] for _ in ordered
    ]
    for index, segment in enumerate(ordered):
        dp[index][0] = (segment.pages, None, 0)
        for previous in range(index):
            left = ordered[previous]
            transition = 1 if left.kind == "roman" and segment.kind == "arabic" else 0
            if not _segments_compatible(left, segment):
                continue
            for used in (0, 1 - transition):
                weight, _, _ = dp[previous][used]
                if weight == 0:
                    continue
                candidate = weight + segment.pages
                if candidate > dp[index][used + transition][0]:
                    dp[index][used + transition] = (candidate, previous, used)
    best_index = 0
    best_state = 0
    best_weight = 0
    for index in range(len(ordered)):
        for state in (0, 1):
            weight, _, _ = dp[index][state]
            if weight > best_weight:
                best_weight = weight
                best_index = index
                best_state = state
    chain: list[PageSegment] = []
    cursor: Optional[int] = best_index
    state = best_state
    while cursor is not None:
        chain.append(ordered[cursor])
        _, cursor, state = dp[cursor][state]
    chain.reverse()
    return chain


def infer_segments(
    page_texts: list[str],
    total_pages: int,
    skip_pages: Optional[set[int]] = None,
) -> list[PageSegment]:
    """Infer printed-to-physical offsets from repeating header or footer numbers.

    Every page whose margin repeats a number votes for an offset. Votes are
    clustered per offset with a gap tolerance, so a few pages without a margin
    number do not shatter a long segment. Each cluster needs at least three
    supporting pages and a minimum density. The surviving segments are then
    reduced to the heaviest chain that keeps arabic printed numbers increasing
    in physical order, allowing one roman-to-arabic front-matter transition.
    """
    skip = skip_pages or set()
    candidates: dict[int, list[tuple[str, int]]] = {}
    for index, text in enumerate(page_texts, start=1):
        if index in skip:
            continue
        tokens = _page_number_tokens(text, total_pages)
        if tokens:
            candidates[index] = tokens

    support: Counter[tuple[int, str]] = Counter()
    for page, tokens in candidates.items():
        for kind, value in tokens:
            support[(page - value, kind)] += 1

    segments: list[PageSegment] = []
    seen: set[tuple[int, str, int, int]] = set()
    for (offset, kind), votes in support.items():
        if votes < _MIN_SEGMENT_PAGES:
            continue
        pages = sorted(
            page
            for page, tokens in candidates.items()
            if any(
                token_kind == kind and page - value == offset
                for token_kind, value in tokens
            )
        )
        for run in _cluster_pages(pages, _MAX_SEGMENT_GAP):
            if len(run) < _MIN_SEGMENT_PAGES:
                continue
            span = run[-1] - run[0] + 1
            if span > 0 and len(run) / span < _MIN_SEGMENT_DENSITY:
                continue
            values = [page - offset for page in run]
            key = (offset, kind, min(values), max(values))
            if key in seen:
                continue
            seen.add(key)
            segments.append(
                PageSegment(
                    offset=offset,
                    kind=kind,
                    first=min(values),
                    last=max(values),
                    pages=len(run),
                    physical_start=run[0],
                    physical_end=run[-1],
                )
            )
    segments.sort(key=lambda seg: (seg.physical_start, seg.offset))
    return _monotonic_segments(segments)


def _build_label_index(
    labels: dict[int, str],
) -> tuple[dict[str, int], dict[str, set[int]]]:
    exact: dict[str, int] = {}
    tails: dict[str, set[int]] = {}
    for page, label in sorted(labels.items()):
        exact.setdefault(label, page)
        tail = _numeric_tail(label)
        if tail is not None:
            tails.setdefault(tail, set()).add(page)
    return exact, tails


def map_printed_page(
    printed: str,
    labels: dict[int, str],
    segments: list[PageSegment],
    label_index: Optional[tuple[dict[str, int], dict[str, set[int]]]] = None,
) -> tuple[Optional[int], str]:
    """Map one printed page token to a physical page number.

    ``/PageLabels`` are preferred because they are authoritative. Otherwise
    the header or footer segments are used, preferring the segment that
    covers the most pages. Pass *label_index* to reuse the inverted label map
    across many entries.
    """
    printed = printed.strip()
    if not printed:
        return None, "none"
    if labels:
        exact, tails = (
            label_index if label_index is not None else _build_label_index(labels)
        )
        if printed in exact:
            return exact[printed], "page-labels"
        tail = _numeric_tail(printed)
        if tail is not None:
            matches = sorted(tails.get(tail, ()))
            if len(matches) == 1:
                return matches[0], "page-labels"
    value = _page_value(printed)
    if value is None:
        return None, "none"
    kind = "roman" if _ROMAN.fullmatch(printed) else "arabic"
    for wanted in (kind, None):
        segment_matches = [
            segment
            for segment in segments
            if segment.first <= value <= segment.last
            and (wanted is None or segment.kind == wanted)
        ]
        if segment_matches:
            best = max(
                segment_matches, key=lambda seg: (seg.pages, -seg.physical_start)
            )
            return value + best.offset, "printed-numbers"
    return None, "none"
