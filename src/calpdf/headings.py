"""Heading candidate detection.

Typographic detection clusters spans by size and weight, and the text
fallback works from line-level signals when OCR text layers carry no usable
typography. Level assignment and page-text validation live here too.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from calpdf.document import Line, Span, _merge_lines
from calpdf.textnorm import (
    _CHAPTER_PREFIX,
    _DOT_RUN,
    _PURE_PAGE,
    _compact,
    _is_caps_line,
    _normalize_for_match,
    _normalize_space,
    _normalize_title,
    _prefix_depth,
)


@dataclass
class Heading:
    """One typographic heading candidate found in the body."""

    title: str
    page: int
    level: int
    size: float
    bold: bool
    score: float


_MARGIN_NUMBER = re.compile(r"^[\divxlcdm]+[\s.:]+|[\s.:]+[\divxlcdm]+$", re.IGNORECASE)


_NUMBERED_HEADING = re.compile(r"^(\d+(?:\.\d+)+|\d+[.)])\s+\S")


_ROMAN_HEADING = re.compile(r"^([IVXLC]+)[.)]\s+\S")


_JOIN_STOP_PREFIX = re.compile(r"^(chapter|section|part)\b", re.IGNORECASE)


def _body_size(lines: list[Line]) -> float:
    """Return the character-weighted most common font size."""
    counter: Counter[float] = Counter()
    for line in lines:
        counter[round(line.size, 1)] += len(line.text)
    if not counter:
        return 0.0
    return counter.most_common(1)[0][0]


def _repeated_margin_text(lines: list[Line]) -> set[str]:
    """Return normalized margin texts that repeat on three or more pages."""
    seen: dict[str, set[int]] = {}
    for line in lines:
        if not line.page_height:
            continue
        in_margin = (
            line.top < 0.08 * line.page_height or line.top > 0.92 * line.page_height
        )
        if not in_margin:
            continue
        key = _normalize_title(line.text)
        if key:
            seen.setdefault(key, set()).add(line.page)
    return {key for key, pages in seen.items() if len(pages) >= 3}


def _looks_like_heading_text(text: str) -> bool:
    """Filter out page numbers, URLs and boilerplate before scoring."""
    if not 2 <= len(text) <= 100:
        return False
    if not re.search(r"[A-Za-z]{2}", text):
        return False
    if re.fullmatch(r"(?:page\s+)?\d+", text, re.IGNORECASE):
        return False
    lowered = text.lower()
    if lowered.startswith(("http://", "https://", "www.")):
        return False
    return "intentionally left blank" not in lowered


def _assign_heading_levels(headings: list[Heading], max_depth: int) -> list[Heading]:
    """Assign levels by size cluster and remove duplicate headings."""
    sizes = sorted({round(heading.size, 1) for heading in headings}, reverse=True)
    clusters: list[list[float]] = []
    for size in sizes:
        if clusters and clusters[-1][-1] - size <= 0.6:
            clusters[-1].append(size)
        else:
            clusters.append([size])
    level_of = {
        size: index + 1 for index, cluster in enumerate(clusters) for size in cluster
    }
    deduped: dict[tuple[int, str], Heading] = {}
    for heading in headings:
        heading.level = min(level_of.get(round(heading.size, 1), 1), max_depth)
        key = (heading.page, _normalize_title(heading.title))
        if key not in deduped or heading.score > deduped[key].score:
            deduped[key] = heading
    return sorted(
        deduped.values(), key=lambda item: (item.page, -item.size, item.title)
    )


def heading_candidates(
    spans: list[Span], toc_pages: set[int], max_depth: int = 3
) -> list[Heading]:
    """Extract heading candidates from typography and layout.

    Font size is compared with the character-weighted body size. Candidates
    must be larger than the body (or bold), must not be running headers or
    footers, and unnumbered candidates must be locally maximal in size.
    """
    lines = _merge_lines(spans)
    if not lines:
        return []
    body = _body_size(lines)
    repeated = _repeated_margin_text(lines)
    page_sizes: dict[int, list[float]] = {}
    for line in lines:
        page_sizes.setdefault(line.page, []).append(line.size)
    page_median = {
        page: sorted(sizes)[len(sizes) // 2] for page, sizes in page_sizes.items()
    }
    raw: list[Heading] = []
    for index, line in enumerate(lines):
        if line.page in toc_pages:
            continue
        text = line.text.strip()
        if not _looks_like_heading_text(text):
            continue
        if _normalize_title(text) in repeated:
            continue
        ratio = line.size / body if body else 0.0
        local = line.size / page_median[line.page] if page_median[line.page] else 0.0
        depth = _prefix_depth(text)
        numbered = depth is not None
        if local < 1.03 and not (numbered and line.bold):
            continue
        if ratio < 1.02 and not (line.bold and ratio >= 0.97):
            continue
        if ratio < 1.10 and not numbered and not line.bold:
            continue
        if line.bold and ratio < 1.05 and text.endswith((".", ":", ",", ";")):
            continue
        if not numbered:
            neighbours = [
                other.size
                for other in lines[max(0, index - 3) : index + 4]
                if other.page == line.page and other is not line
            ]
            if neighbours and line.size < max(neighbours) - 0.01:
                continue
        score = (
            0.45 * min(ratio - 1.0, 1.5)
            + 0.20 * (1.0 if line.bold else 0.0)
            + 0.25 * (1.0 if numbered else 0.0)
            + 0.10 * min(len(text) / 60, 1.0)
        )
        raw.append(
            Heading(
                title=text,
                page=line.page,
                level=1,
                size=line.size,
                bold=line.bold,
                score=round(score, 4),
            )
        )
    return _assign_heading_levels(raw, max_depth)


def _margin_key(text: str) -> str:
    """Normalize a margin line, ignoring the page number it carries."""
    return _normalize_title(_MARGIN_NUMBER.sub(" ", text))


def _repeated_text_margins(page_texts: list[str]) -> set[str]:
    """Return normalized margin texts that appear on three or more pages."""
    seen: dict[str, set[int]] = {}
    for page, text in enumerate(page_texts, start=1):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for line in [*lines[:2], *lines[-2:]]:
            key = _margin_key(line)
            if key:
                seen.setdefault(key, set()).add(page)
    return {key for key, pages in seen.items() if len(pages) >= 3}


def text_heading_candidates(
    page_texts: list[str], toc_pages: set[int], max_depth: int = 3
) -> list[Heading]:
    """Extract heading candidates from line text instead of font typography.

    Used when span font information is degenerate, as in OCR text layers.
    Running margins (a repeated line with its page number ignored), dotted ToC
    lines and bare page numbers are excluded, and up to two following all-caps
    lines are joined to the title so a heading split over several lines stays
    whole.
    """
    repeated = _repeated_text_margins(page_texts)
    seen: set[tuple[int, str]] = set()
    headings: list[Heading] = []
    for page, text in enumerate(page_texts, start=1):
        if page in toc_pages:
            continue
        lines = [line.strip() for line in text.splitlines()]
        index = 0
        while index < len(lines):
            line = lines[index]
            if not line:
                index += 1
                continue
            label = _CHAPTER_PREFIX.match(line)
            numbered = _NUMBERED_HEADING.match(line) or _ROMAN_HEADING.match(line)
            margin = index < 2 or index >= len(lines) - 2
            blank_neighbours = (index == 0 or not lines[index - 1]) and (
                index + 1 >= len(lines) or not lines[index + 1]
            )
            caps = (
                _is_caps_line(line)
                and 2 <= len(line) <= 60
                and len(line.split()) <= 6
                and not re.search(r"\d{3,}", line)
                and not margin
                and blank_neighbours
            )
            numbers = re.findall(r"\d+", line)
            toc_like = (
                bool(_DOT_RUN.search(line))
                or len(numbers) >= 3
                or (bool(numbers) and line.endswith(","))
            )
            if (
                not (label or numbered or caps)
                or _PURE_PAGE.fullmatch(line)
                or toc_like
                or _margin_key(line) in repeated
                or not _looks_like_heading_text(line)
            ):
                index += 1
                continue
            parts = [line]
            look = index + 1
            while look < len(lines) and len(parts) < 3:
                following = lines[look].strip()
                if not following:
                    look += 1
                    continue
                if _PURE_PAGE.fullmatch(following):
                    break
                if _JOIN_STOP_PREFIX.match(following):
                    break
                if (
                    _is_caps_line(following)
                    and len(following) <= 90
                    and len(following.split()) <= 8
                    and not _DOT_RUN.search(following)
                    and _margin_key(following) not in repeated
                ):
                    parts.append(following)
                    look += 1
                else:
                    break
            title = _normalize_space(" ".join(parts))
            normalized = _normalize_title(title)
            if normalized and (page, normalized) not in seen:
                seen.add((page, normalized))
                level = min(_prefix_depth(title) or 1, max_depth)
                score = (
                    0.5 * (1.0 if label or numbered else 0.0)
                    + 0.3 * (1.0 if _is_caps_line(title) else 0.0)
                    + 0.2 * min(len(title) / 60, 1.0)
                )
                headings.append(
                    Heading(
                        title=title,
                        page=page,
                        level=level,
                        size=1.0,
                        bold=False,
                        score=round(score, 4),
                    )
                )
            index = max(look, index + 1)
    return headings


def _title_in_page(wanted: str, page: str) -> bool:
    """True when a normalized title appears in normalized page text."""
    if not page or not wanted:
        return False
    if wanted in page:
        return True
    if _compact(wanted) in _compact(page):
        return True
    tokens = wanted.split()
    if len(tokens) >= 4:
        half = " ".join(tokens[: max(3, len(tokens) // 2)])
        if half in page:
            return True
    return False


def _heading_validated(title: str, page_text: str) -> bool:
    """True when *title* can be found in the extracted text of its page.

    A heading span is only trusted when the page text agrees with it. The
    plain normalized comparison covers letter-spaced titles and a leading
    half of a long title when pdftotext reorders columns. A second comparison
    normalizes both sides for matching: NFKC folds ligatures and typographic
    punctuation, hyphenated line breaks are joined, and arabic, roman and
    English-word numbers are made equivalent. On the page side English number
    words convert only at line starts or after structural keywords, so prose
    such as ``in one case`` cannot confirm a numbered heading.
    """
    page = _normalize_title(page_text)
    wanted = _normalize_title(title)
    if _title_in_page(wanted, page):
        return True
    anchored_page = " ".join(
        _normalize_for_match(line, anchor_words=True) for line in page_text.splitlines()
    )
    return _title_in_page(_normalize_for_match(title), anchored_page)


def _major_heading_levels(
    headings: list[Heading], max_depth: int, first_body_page: int
) -> dict[float, int]:
    """Map the dominant heading sizes to levels, largest first.

    Only headings from the body are counted, so a cover title cannot take the
    first level and push every chapter down one. Sizes seen once are ignored
    in a normal book, which keeps one-off display text out of the ladder.
    """
    body = [heading for heading in headings if heading.page >= first_body_page]
    if not body:
        body = headings
    counts = Counter(round(heading.size, 1) for heading in body)
    min_count = 2 if len(headings) >= 10 else 1
    sizes = sorted(
        (size for size, count in counts.items() if count >= min_count),
        reverse=True,
    )
    return {size: index + 1 for index, size in enumerate(sizes[:max_depth])}


def _heading_output_level(heading: Heading, tier: int, max_depth: int) -> int:
    """Hierarchy for a heading: numbering prefix, else font-size tier."""
    prefix = _prefix_depth(heading.title)
    if prefix is not None and 1 <= prefix <= max_depth:
        return prefix
    return max(1, min(tier, max_depth))
