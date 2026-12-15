from __future__ import annotations

from collections import Counter

from calpdf.document import Span, _PageGeometry, _rect_to_user
from calpdf.linkrefs._shared import Link, _SpanLine, _SpanPiece
from calpdf.linkrefs.text import _normalize_with_map
from calpdf.textnorm import _normalize_space

# ---------------------------------------------------------------------------
# Positioning from spans
# ---------------------------------------------------------------------------


def _span_lines(spans: list[Span]) -> dict[int, list[_SpanLine]]:
    """Merge spans into per-page visual lines with character offsets."""
    groups: dict[tuple[int, int], list[Span]] = {}
    for span in spans:
        groups.setdefault((span.page, round(span.top / 2)), []).append(span)
    lines: dict[int, list[_SpanLine]] = {}
    for (page, _), group in sorted(groups.items()):
        texts: list[str] = []
        pieces: list[_SpanPiece] = []
        cursor = 0
        for span in sorted(group, key=lambda item: item.left):
            text = _normalize_space(span.text)
            if not text:
                continue
            if pieces:
                cursor += 1
            start = cursor
            cursor += len(text)
            texts.append(text)
            pieces.append(_SpanPiece(start, cursor, span))
        if not pieces:
            continue
        lines.setdefault(page, []).append(
            _SpanLine(page=page, text=" ".join(texts), pieces=pieces)
        )
    return lines


def _piece_bounds(piece: _SpanPiece, start: int, end: int) -> tuple[float, float]:
    """Horizontal bounds of the matched character range inside one span."""
    span = piece.span
    length = max(piece.end - piece.start, 1)
    left_fraction = max(0, start - piece.start) / length
    right_fraction = min(length, end - piece.start) / length
    width = span.width if span.width > 0 else length * max(span.size, 1.0) * 0.5
    return (
        span.left + width * left_fraction,
        span.left + width * right_fraction,
    )


def _occurrence_is_whole(haystack: str, position: int, length: int) -> bool:
    """True when the match is not a prefix of a longer word or number."""
    if position > 0 and haystack[position - 1].isalnum():
        return False
    after = position + length
    if after >= len(haystack):
        return True
    following = haystack[after]
    if following.isalnum():
        return False
    return not (following == "." and haystack[after + 1 : after + 2].isdigit())


def _rect_for_text(
    lines: dict[int, list[_SpanLine]], page: int, needle_text: str
) -> tuple[float, float, float, float] | None:
    """Locate *needle_text* in one page's span lines and return its rectangle.

    Only whole occurrences count, so ``Section 3`` is never positioned on
    ``Section 3.2`` and ``Table I`` is never positioned on ``table III``.
    """
    needle, _ = _normalize_with_map(needle_text)
    if not needle:
        return None
    for line in lines.get(page, []):
        haystack, mapping = _normalize_with_map(line.text)
        position = haystack.find(needle)
        while position >= 0 and not _occurrence_is_whole(
            haystack, position, len(needle)
        ):
            position = haystack.find(needle, position + 1)
        if position < 0:
            continue
        start = mapping[position]
        end = mapping[position + len(needle) - 1] + 1
        overlapping = [
            piece for piece in line.pieces if piece.start < end and piece.end > start
        ]
        if not overlapping:
            continue
        xs: list[float] = []
        for piece in overlapping:
            left, right = _piece_bounds(piece, start, end)
            xs.extend((left, right))
        top = min(piece.span.top for piece in overlapping)
        size = max((piece.span.size for piece in overlapping), default=10.0) or 10.0
        height = (
            overlapping[0].span.page_height
            if overlapping[0].span.page_height > 0
            else top + size
        )
        x0 = max(0.0, min(xs) - 0.5)
        x1 = max(x0 + 1.0, max(xs) + 0.5)
        y1 = min(height, height - top + 0.5)
        y0 = max(0.0, y1 - size - 1.0)
        if y1 <= y0:
            continue
        return (round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2))
    return None


def position_links(
    links: list[Link],
    spans: list[Span],
    page_geometry: dict[int, _PageGeometry] | None = None,
) -> tuple[list[Link], Counter[str]]:
    """Attach a rectangle to every link that can be located in the spans.

    When *page_geometry* is given, pdftohtml visual coordinates are converted
    to unrotated PDF user space for each source page.
    """
    lines = _span_lines(spans)
    heights: dict[int, float] = {}
    for span in spans:
        heights[span.page] = max(heights.get(span.page, 0.0), span.page_height)
    positioned: list[Link] = []
    dropped: Counter[str] = Counter()
    seen: set[tuple[int, tuple[float, ...], int]] = set()
    for link in links:
        geometry = (page_geometry or {}).get(link.source_page)
        if geometry is not None and geometry.rotate is None:
            dropped["malformed-rotation"] += 1
            continue
        rect = _rect_for_text(lines, link.source_page, link.text)
        if rect is None:
            dropped["no-position"] += 1
            continue
        if geometry is not None:
            page_height = heights.get(link.source_page, 0.0)
            _width, visual_height = geometry.visual_size()
            scale = (
                page_height / visual_height
                if page_height > 0 and visual_height > 0
                else 1.0
            )
            rect = _rect_to_user(rect, geometry, scale)
        marker = (link.source_page, rect, link.target_page)
        if marker in seen:
            dropped["duplicate"] += 1
            continue
        seen.add(marker)
        link.rect = rect
        positioned.append(link)
    return positioned, dropped
