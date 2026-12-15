from __future__ import annotations

import re
from collections import Counter

from calpdf.headings import _heading_validated
from calpdf.linkrefs._shared import (
    _CAPTION,
    HeadingRef,
    Link,
    Reference,
    ResolveContext,
)
from calpdf.linkrefs.text import _figure_key, _label_name
from calpdf.pagemap import _build_label_index, _page_number_tokens, map_printed_page
from calpdf.textnorm import (
    _DOT_RUN,
    _is_roman,
    _normalize_title,
    _number_key,
    _page_value,
    _significant_tokens,
)

# ---------------------------------------------------------------------------
# Resolution helpers
# ---------------------------------------------------------------------------


def _label_index(labels: dict[int, str]) -> tuple[dict[str, int], dict[str, set[int]]]:
    """Invert a physical-to-printed label map once."""
    return _build_label_index(labels)


def _page_confirms(
    target: int,
    token: str,
    source: str,
    context: ResolveContext,
) -> bool:
    """True when the mapped target page really carries the printed number.

    ``/PageLabels`` mappings are trusted only after the book-level sampled
    check agrees with the margins. Header or footer mappings are only trusted
    when the target page's own margin repeats the number that was mapped.
    """
    if not 1 <= target <= context.total_pages:
        return False
    if source == "page-labels":
        return context.labels_verified
    text = (
        context.page_texts[target - 1] if target - 1 < len(context.page_texts) else ""
    )
    tokens = _page_number_tokens(text, context.total_pages)
    value = _page_value(token, context.total_pages)
    if value is None:
        return False
    kind = "roman" if _is_roman(token) else "arabic"
    return any(token_kind == kind and number == value for token_kind, number in tokens)


def _resolve_printed_page(
    token: str, context: ResolveContext
) -> tuple[int | None, str]:
    """Map a printed page token to a verified physical page.

    The second value is the mapping source on success, ``unverified`` when a
    mapping existed but the target page did not confirm it, and ``none`` when
    nothing could be mapped at all.
    """
    if context.label_index is None:
        context.label_index = _label_index(context.labels)
    index = context.label_index
    candidates: list[tuple[int, str]] = []
    for labels, segments, label_index in (
        (context.labels, context.segments, index),
        ({}, context.segments, None),
    ):
        page, source = map_printed_page(token, labels, segments, label_index)
        if page is None:
            continue
        if all(page != other for other, _ in candidates):
            candidates.append((page, source))
    for page, source in candidates:
        if _page_confirms(page, token, source, context):
            return page, source
    if candidates:
        return None, "unverified"
    return None, "none"


def _heading_on_page(title: str, page_text: str) -> bool:
    return _heading_validated(title, page_text)


def _heading_index(
    headings: list[HeadingRef],
) -> dict[tuple[int, ...], list[HeadingRef]]:
    """Group headings by numbering key, dropping duplicate (key, page)."""
    index: dict[tuple[int, ...], list[HeadingRef]] = {}
    seen: set[tuple[tuple[int, ...], int]] = set()
    for heading in headings:
        marker = (heading.key, heading.page)
        if marker in seen:
            continue
        seen.add(marker)
        index.setdefault(heading.key, []).append(heading)
    return index


def _caption_index(
    page_texts: list[str], skip_pages: set[int]
) -> dict[tuple[str, tuple[int, ...]], dict[int, str]]:
    """Index caption lines by label and number, recording page and text."""
    index: dict[tuple[str, tuple[int, ...]], dict[int, str]] = {}
    for page, text in enumerate(page_texts, start=1):
        if page in skip_pages:
            continue
        for line in text.splitlines():
            caption = _parse_caption(line)
            if caption is None:
                continue
            index.setdefault(caption, {}).setdefault(page, line.strip())
    return index


def _parse_caption(line: str) -> tuple[str, tuple[int, ...]] | None:
    """Return ``(label, key)`` when *line* looks like a real caption.

    A line that is only a label and a number, a dotted list-of-figures entry,
    or a long prose sentence is not a caption.
    """
    if _DOT_RUN.search(line):
        return None
    match = _CAPTION.match(line)
    if match is None:
        return None
    rest = line[match.end() :].strip(" .:-\u2013\u2014")
    if not re.search(r"[A-Za-z]{2,}", rest):
        return None
    if len(line.strip()) > 300:
        return None
    key = _figure_key(match.group("num"))
    if key is None:
        return None
    return _label_name(match.group("label")), key


def _link_from(
    reference: Reference,
    target: int,
    resolution: str,
    anchor: str | None = None,
) -> Link:
    return Link(
        source_page=reference.page,
        target_page=target,
        kind=reference.kind,
        label=reference.label,
        text=reference.text,
        number=reference.number,
        number_end=reference.number_end,
        resolution=resolution,
        anchor=anchor,
    )


def _resolve_page(
    reference: Reference, context: ResolveContext
) -> tuple[Link | None, str]:
    page, source = _resolve_printed_page(reference.number, context)
    if page is None:
        if source == "none":
            return None, "unmapped-page"
        return None, "unverified-page"
    if page == reference.page:
        return None, "self-reference"
    return _link_from(reference, page, source, anchor=reference.number), "resolved"


def _resolve_section(
    reference: Reference, context: ResolveContext
) -> tuple[Link | None, str]:
    key = _number_key(reference.number)
    if key is None:
        return None, "unmapped-section"
    for source, headings in (
        ("outline", context.headings),
        ("heading", context.candidates),
    ):
        if source == "outline":
            if not context.heading_index and headings:
                context.heading_index = _heading_index(headings)
            index = context.heading_index
        else:
            if not context.candidate_index and headings:
                context.candidate_index = _heading_index(headings)
            index = context.candidate_index
        matches = index.get(key)
        if not matches:
            continue
        if source == "heading" and len(key) == 1:
            # A bare "Chapter 3" must not match an arbitrary numbered
            # subsection such as "3. Echoing Salience".
            word = reference.label
            if word in ("chapter", "part", "book", "unit"):
                matches = [
                    heading
                    for heading in matches
                    if re.search(rf"\b{word}\b", heading.title, re.IGNORECASE)
                ]
                if not matches:
                    continue
        pages = {heading.page for heading in matches}
        if len(pages) > 1:
            return None, "ambiguous-section"
        heading = matches[0]
        if heading.page == reference.page:
            return None, "self-reference"
        text = (
            context.page_texts[heading.page - 1]
            if heading.page - 1 < len(context.page_texts)
            else ""
        )
        confirmed = _heading_confirms(heading.title, text)
        if not confirmed and source == "outline" and len(matches) == 1:
            confirmed = _number_line_confirms(heading.title, reference.number, text)
        if not confirmed:
            return None, "unverified-section"
        return (
            _link_from(reference, heading.page, source, anchor=heading.title),
            "resolved",
        )
    return None, "unmapped-section"


def _unwrapped_text(text: str) -> str:
    """Join wrapped lines and undo end-of-line hyphenation."""
    text = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text)
    return text.replace("\n", " ")


def _heading_confirms(title: str, page_text: str) -> bool:
    """True when *title* appears in the page text, wrapped lines included."""
    return _heading_on_page(title, page_text) or _heading_on_page(
        title, _unwrapped_text(page_text)
    )


def _number_line_confirms(title: str, number: str, page_text: str) -> bool:
    """Confirm a unique outline entry by its number and a title token.

    The number must start a line on the target page, and at least one
    non-stopword token of the outline title must appear within two lines of it.
    """
    significant = _significant_tokens(title)
    if not significant:
        return False
    pattern = re.compile(rf"^\s*{re.escape(number)}(?![\d.])")
    lines = page_text.splitlines()
    for index, line in enumerate(lines):
        if pattern.match(line) is None:
            continue
        window = _unwrapped_text(" ".join(lines[max(0, index - 2) : index + 3]))
        tokens = set(_normalize_title(window).split())
        if tokens & significant:
            return True
    return False


def _chapter_starts(headings: list[HeadingRef]) -> list[int]:
    """Return a verified chapter partition from top-level heading pages."""
    pages = sorted({heading.page for heading in headings if len(heading.key) == 1})
    return pages if len(pages) >= 2 else []


def _chapter_bounds(
    page: int, starts: list[int], total_pages: int
) -> tuple[int, int] | None:
    """Return the half-open chapter interval containing *page*."""
    if not starts or page < starts[0]:
        return None
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else total_pages + 1
        if start <= page < end:
            return start, end
    return None


def _resolve_figure(
    reference: Reference, context: ResolveContext
) -> tuple[Link | None, str]:
    key = _figure_key(reference.number)
    if key is None:
        return None, "unmapped-figure"
    captions = context.captions.get((reference.label, key), {})
    if not captions:
        return None, "caption-not-found"
    if len(captions) > 1:
        starts = context.chapter_starts or _chapter_starts(context.headings)
        bounds = _chapter_bounds(reference.page, starts, context.total_pages)
        if bounds is None:
            return None, "ambiguous-caption"
        start, end = bounds
        inside = {
            page: caption for page, caption in captions.items() if start <= page < end
        }
        if len(inside) != 1:
            return None, "ambiguous-caption"
        captions = inside
    page, caption = next(iter(captions.items()))
    if page == reference.page:
        return None, "self-reference"
    return _link_from(reference, page, "caption", anchor=caption), "resolved"


def resolve_references(
    references: list[Reference], context: ResolveContext
) -> tuple[list[Link], Counter[str]]:
    """Resolve references to links, counting every drop by reason."""
    links: list[Link] = []
    dropped: Counter[str] = Counter()
    for reference in references:
        if reference.kind == "page":
            link, reason = _resolve_page(reference, context)
        elif reference.kind == "section":
            link, reason = _resolve_section(reference, context)
        else:
            link, reason = _resolve_figure(reference, context)
        if link is not None:
            links.append(link)
        else:
            dropped[reason] += 1
    return links, dropped
