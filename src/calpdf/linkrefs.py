"""Turn textual cross-references into internal PDF link annotations.

The pipeline is detection over page text, resolution against the document's
own structure, optional positioning from text spans, and annotation writing.
Precision comes first: a reference is linked only when its target can be
verified, and anything ambiguous is dropped and counted by reason.
"""

from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

import pikepdf
import typer

from calpdf import enrich, errors, output, toc
from calpdf.common import (
    AppError,
    ErrorCode,
    atomic_replace,
    ensure_backup,
    locked_paths,
    normalize_paths,
    require_absent_output,
    same_path,
    validate_input_file,
    validate_output_dir,
    warn_about_stale_backup,
)
from calpdf.document import (
    Span as Span,
)
from calpdf.document import (
    _as_float as _as_float,
)
from calpdf.document import (
    _inherited_value as _inherited_value,
)
from calpdf.document import (
    _page_box as _page_box,
)
from calpdf.document import (
    _page_geometry as _page_geometry,
)
from calpdf.document import (
    _PageGeometry as _PageGeometry,
)
from calpdf.document import (
    _rect_to_user as _rect_to_user,
)
from calpdf.document import (
    _spans_degenerate as _spans_degenerate,
)
from calpdf.document import (
    _visual_to_user as _visual_to_user,
)
from calpdf.document import (
    signature_names as signature_names,
)
from calpdf.headings import (
    _heading_validated as _heading_validated,
)
from calpdf.headings import (
    _margin_key as _margin_key,
)
from calpdf.headings import (
    _repeated_text_margins as _repeated_text_margins,
)
from calpdf.headings import (
    heading_candidates as heading_candidates,
)
from calpdf.headings import (
    text_heading_candidates as text_heading_candidates,
)
from calpdf.pagemap import (
    PageSegment as PageSegment,
)
from calpdf.pagemap import (
    _build_label_index as _build_label_index,
)
from calpdf.pagemap import (
    _page_number_tokens as _page_number_tokens,
)
from calpdf.pagemap import (
    infer_segments as infer_segments,
)
from calpdf.pagemap import (
    map_printed_page as map_printed_page,
)
from calpdf.pagemap import (
    page_label_map as page_label_map,
)
from calpdf.pagemap import (
    page_labels_verified as page_labels_verified,
)
from calpdf.textnorm import (
    _DOT_RUN as _DOT_RUN,
)
from calpdf.textnorm import (
    _is_caps_line as _is_caps_line,
)
from calpdf.textnorm import (
    _is_roman as _is_roman,
)
from calpdf.textnorm import (
    _normalize_space as _normalize_space,
)
from calpdf.textnorm import (
    _normalize_title as _normalize_title,
)
from calpdf.textnorm import (
    _number_key as _number_key,
)
from calpdf.textnorm import (
    _page_value as _page_value,
)
from calpdf.textnorm import (
    _significant_tokens as _significant_tokens,
)
from calpdf.textnorm import (
    _title_key as _title_key,
)

# ---------------------------------------------------------------------------
# Small data containers
# ---------------------------------------------------------------------------


@dataclass
class Reference:
    """One textual cross-reference found on a page."""

    page: int
    kind: str
    label: str
    text: str
    number: str
    number_end: str | None = None


@dataclass
class HeadingRef:
    """One heading-like anchor: an outline entry or a detected heading."""

    title: str
    page: int
    key: tuple[int, ...]


@dataclass
class Link:
    """One resolved cross-reference, ready to become an annotation."""

    source_page: int
    target_page: int
    kind: str
    label: str
    text: str
    number: str
    number_end: str | None
    resolution: str
    rect: tuple[float, float, float, float] | None = None
    anchor: str | None = None


@dataclass
class ResolveContext:
    """Everything resolution needs, gathered once per document."""

    total_pages: int
    labels: dict[int, str]
    segments: list[PageSegment]
    page_texts: list[str]
    headings: list[HeadingRef] = field(default_factory=list)
    candidates: list[HeadingRef] = field(default_factory=list)
    captions: dict[tuple[str, tuple[int, ...]], dict[int, str]] = field(
        default_factory=dict
    )
    label_index: tuple[dict[str, int], dict[str, set[int]]] | None = None
    labels_verified: bool = False
    heading_index: dict[tuple[int, ...], list[HeadingRef]] = field(default_factory=dict)
    candidate_index: dict[tuple[int, ...], list[HeadingRef]] = field(
        default_factory=dict
    )
    chapter_starts: list[int] = field(default_factory=list)


@dataclass
class _SpanPiece:
    """A span placed inside a merged line, with character offsets."""

    start: int
    end: int
    span: Span


@dataclass
class _SpanLine:
    """Spans merged into one visual line of text."""

    page: int
    text: str
    pieces: list[_SpanPiece]


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

_PAGE_TOKEN = r"[A-Za-z]-\d{1,4}|\d{1,4}|[ivxlcdm]{1,7}"

_PAGE_REF = re.compile(
    rf"\b(?P<label>pages?|pp?\.)\s*(?P<num>{_PAGE_TOKEN})"
    rf"(?:\s*[-\u2013\u2014]\s*(?P<end>{_PAGE_TOKEN}))?",
    re.IGNORECASE,
)

_SECTION_REF = re.compile(
    r"\b(?P<label>chapter|section|part|appendix|unit|book)\s+"
    r"(?P<num>\d{1,3}(?:\.\d{1,3})*|[ivxlcdm]{1,7}(?:\.\d{1,3})*)\b",
    re.IGNORECASE,
)

_SYMBOL_REF = re.compile(r"\u00a7\s*(?P<num>\d{1,3}(?:\.\d{1,3})*)")

_FIGURE_REF = re.compile(
    r"\b(?P<label>fig(?:ure)?\.?|plate|table)\s+"
    r"(?P<num>\d{1,3}(?:\.\d{1,3})?|[ivxlcdm]{1,7})\b",
    re.IGNORECASE,
)

_CAPTION = re.compile(
    r"^\s*(?P<label>fig(?:ure)?\.?|plate|table)\s+"
    r"(?P<num>\d{1,3}(?:\.\d{1,3})?|[ivxlcdm]{1,7})(?!\w)(?!\.\d)",
    re.IGNORECASE,
)

_LABEL_NAMES = {
    "fig": "figure",
    "fig.": "figure",
    "figure": "figure",
    "plate": "plate",
    "table": "table",
    "chapter": "chapter",
    "section": "section",
    "part": "part",
    "appendix": "appendix",
    "unit": "unit",
    "book": "book",
    "page": "page",
    "pages": "page",
    "p.": "page",
    "pp.": "page",
}


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------


def _normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Lowercase and collapse whitespace, tracking each char's origin index."""
    chars: list[str] = []
    mapping: list[int] = []
    pending_space = False
    for index, char in enumerate(text):
        if char.isspace():
            pending_space = bool(chars)
            continue
        if pending_space:
            chars.append(" ")
            mapping.append(index)
            pending_space = False
        lowered = char.lower()
        chars.append(lowered if len(lowered) == 1 else char)
        mapping.append(index)
    return "".join(chars), mapping


def _label_name(label: str) -> str:
    """Canonical label for a matched token such as ``fig.`` or ``pp.``."""
    return _LABEL_NAMES.get(label.lower(), label.lower())


def _figure_key(number: str) -> tuple[int, ...] | None:
    """Turn a figure, plate or table number into a comparable tuple."""
    return _number_key(number)


def _page_token_valid(token: str) -> bool:
    """Reject roman-looking words such as ``Mix`` that are not page numbers."""
    if token.isdigit():
        return True
    if re.fullmatch(r"[A-Za-z]-\d{1,4}", token):
        return True
    if re.fullmatch(r"[ivxlcdm]+", token, re.IGNORECASE):
        return _is_roman(token)
    return False


def _reference_is_heading(line: str, match: re.Match[str]) -> bool:
    """True when the match is the label of a heading, not a cross-reference.

    A heading starts its line, is short, and either carries no trailing text,
    is all caps, or continues with a capitalised title. Prose that starts with
    the same label continues in lower case or ends a sentence.
    """
    if line[: match.start()].strip():
        return False
    rest = line[match.end() :].strip()
    if not rest:
        return True
    if _is_caps_line(line):
        return True
    if rest.endswith((".", "?", "!")):
        return False
    if rest[0].islower():
        return False
    words = rest.split()
    return len(words) <= 8 and len(line.strip()) <= 90


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def _page_reference_ok(line: str, match: re.Match[str]) -> bool:
    """Reject code-like ``p.x`` matches where the label abuts a letter."""
    label = match.group("label")
    if not label.endswith("."):
        return True
    gap = line[match.end("label") : match.start("num")]
    return bool(gap) or match.group("num")[0].isdigit()


# A citation to another work, not an internal cross-reference. The evidence
# is the enclosing bracket or parenthesis, a citation number right before the
# match, or an ``in [n]`` / ``of [n]`` right after it.

_CITATION_YEAR = re.compile(r"\b(?:1[89]\d{2}|20\d{2})[a-z]?\b", re.IGNORECASE)
_CITATION_ET_AL = re.compile(r"\bet\s+al\b", re.IGNORECASE)
_CITATION_NUMBER_PREFIX = re.compile(
    r"^\s*\d{1,4}(?:\s*[,;.\-\u2013\u2014]\s*\d{1,4})*"
)
_PRECEDING_CITATION = re.compile(r"\[\s*\d+(?:\s*[,;]\s*\d+)*\s*\]\s*$")
_OPEN_CITATION = re.compile(r"\[\s*\d+(?:\s*[,;]\s*\d+)*\s*,?\s*$")
_FOLLOWING_CITATION = re.compile(r"^\s*(?:in|of|from)\s*\[\s*\d")
_GROUP_PATTERNS = (
    re.compile(r"\[[^\[\]]*\]"),
    re.compile(r"\([^()]*\)"),
)

_BIBLIOGRAPHY_HEADING = re.compile(
    r"^\s*(?:\d+\.?\s*)?(?:r\s*e\s*f\s*e\s*r\s*e\s*n\s*c\s*e\s*s|"
    r"b\s*i\s*b\s*l\s*i\s*o\s*g\s*r\s*a\s*p\s*h\s*y)\b",
    re.IGNORECASE,
)
_APPENDIX_HEADING = re.compile(
    r"^\s*(?:appendix|supplementary|supplemental)\b", re.IGNORECASE
)
_ENTRY_LINE = re.compile(r"^\s*\[\d{1,3}\]")
_PAGE_LABEL = re.compile(r"\bPage\s+\d+\b")


def _is_bibliography_heading(line: str) -> bool:
    """True for a line that starts a bibliography section.

    The title may be letter-spaced and may share the line with the first
    entry in a two-column layout, so trailing entry text is allowed when it
    looks like a citation. Running prose such as "References to ..." is not
    a heading.
    """
    stripped = line.strip()
    if not stripped or len(stripped) > 120:
        return False
    match = _BIBLIOGRAPHY_HEADING.match(stripped)
    if match is None:
        return False
    rest = stripped[match.end() :].strip()
    if not rest:
        return True
    if rest[0] in "[([":
        return True
    if rest[0].isdigit():
        return True
    if re.search(r"\b(?:1[89]|20)\d{2}\b", rest):
        return True
    return rest.lower().startswith("and ")


def _is_appendix_heading(line: str) -> bool:
    """True when a line starts an appendix or supplementary section."""
    return bool(_APPENDIX_HEADING.match(line))


def _bibliography_start(
    lines_by_page: list[list[str]],
) -> tuple[int, int] | None:
    """Locate the last bibliography heading in the document.

    Only the last heading in the last three quarters counts. Per-chapter
    reference lists in books therefore never suppress the rest of the book,
    and a heading in the opening pages is ignored because it is more likely
    a section of running text than the document bibliography.
    """
    pages = len(lines_by_page)
    if pages == 0:
        return None
    first_page = pages // 4 + 1
    found: tuple[int, int] | None = None
    for page, lines in enumerate(lines_by_page, start=1):
        if page < first_page:
            continue
        for index, line in enumerate(lines):
            if _is_bibliography_heading(line):
                found = (page, index)
    return found


def _entry_pages(lines_by_page: list[list[str]]) -> set[int]:
    """Pages whose lines are mostly numbered bibliography entries.

    Some papers print no extractable bibliography heading, but their
    reference entries still start with ``[n]``. Four such lines on one page
    are enough evidence to treat the page as a reference list.
    """
    pages: set[int] = set()
    for page, lines in enumerate(lines_by_page, start=1):
        entries = sum(1 for line in lines if _ENTRY_LINE.match(line))
        if entries >= 4:
            pages.add(page)
    return pages


def _page_looks_bibliographic(lines: list[str]) -> bool:
    """True when a page reads like a continuation of a reference list.

    This is only asked while a bibliography is already open, so a single
    numbered entry or a page full of publication years is enough evidence.
    """
    if any(_ENTRY_LINE.match(line) for line in lines):
        return True
    years = sum(1 for line in lines if _CITATION_YEAR.search(line))
    return years >= 6


def _citation_like(group: str) -> bool:
    """True when a bracketed or parenthesized group cites another work."""
    inner = group[1:-1]
    if _CITATION_YEAR.search(inner) or _CITATION_ET_AL.search(inner):
        return True
    return bool(_CITATION_NUMBER_PREFIX.match(inner))


def _citation_context(line: str, match: re.Match[str], previous_line: str = "") -> bool:
    """True when *match* belongs to a citation of another document.

    The previous line is part of the search window because citations wrap:
    ``[4,`` at the end of one line and ``Section 4]`` at the start of the next
    are one bracket.
    """
    start, end = match.start(), match.end()
    prefix = f"{previous_line[-200:]} {line}" if previous_line else line
    offset = len(prefix) - len(line)
    for pattern in _GROUP_PATTERNS:
        for group in pattern.finditer(prefix):
            if (
                group.start() <= start + offset
                and end + offset <= group.end()
                and _citation_like(group.group(0))
            ):
                return True
    before = prefix[: start + offset]
    if _PRECEDING_CITATION.search(before) or _OPEN_CITATION.search(before):
        return True
    return bool(_FOLLOWING_CITATION.match(line[end:]))


def _number_valid(kind: str, token: str) -> bool:
    """Validate a reference number for its kind of reference.

    A zero-padded component such as ``02`` is not a section number. It is an
    annotation split label or a code, so it is rejected.
    """
    if kind == "page":
        return _page_token_valid(token)
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3})*", token):
        return all(len(part) == 1 or part[0] != "0" for part in token.split("."))
    return _is_roman(token)


_PROOF = re.compile(r"\bproof\b", re.IGNORECASE)


def _is_proof_part(line: str, match: re.Match[str]) -> bool:
    """True for a lower-case ``part 1`` label inside a proof."""
    if match.group("label").lower() != "part":
        return False
    if match.group(0)[:1].isupper():
        return False
    return bool(_PROOF.search(line[: match.start()]))


def _add_reference(
    found: list[Reference],
    page: int,
    kind: str,
    label: str,
    match: re.Match[str],
    number: str,
    number_end: str | None = None,
) -> None:
    """Append one reference when its number is plausible."""
    if not _number_valid(kind, number):
        return
    if number_end is not None and not _page_token_valid(number_end):
        number_end = None
    found.append(
        Reference(
            page=page,
            kind=kind,
            label=_label_name(label),
            text=match.group(0).strip(),
            number=number,
            number_end=number_end,
        )
    )


def detect_references(
    page_texts: list[str], skip_pages: set[int] | None = None
) -> list[Reference]:
    """Find page, section and figure references in the running text.

    Lines that are themselves headings are not references, and *skip_pages*
    (typically the printed ToC) is ignored entirely so ToC entries are never
    turned into links.
    """
    skip = skip_pages or set()
    repeated_margins = _repeated_text_margins(page_texts)
    lines_by_page = [text.splitlines() for text in page_texts]
    biblio_start = _bibliography_start(lines_by_page)
    biblio_page = biblio_start[0] if biblio_start is not None else None
    entry_pages = _entry_pages(lines_by_page)
    found: list[Reference] = []
    in_bibliography = False
    for page, lines in enumerate(lines_by_page, start=1):
        if page in skip:
            continue
        if (
            in_bibliography
            and page != biblio_page
            and not _page_looks_bibliographic(lines)
        ):
            in_bibliography = False
        previous_line = ""
        for index, line in enumerate(lines):
            if biblio_start is not None and (page, index) == biblio_start:
                in_bibliography = True
            if in_bibliography and _is_appendix_heading(line):
                in_bibliography = False
            if in_bibliography or page in entry_pages:
                previous_line = line
                continue
            if not line.strip():
                previous_line = line
                continue
            margin = index < 2 or index >= len(lines) - 2
            if margin and _margin_key(line) in repeated_margins:
                previous_line = line
                continue
            page_grid = len(_PAGE_LABEL.findall(line)) >= 2
            for match in _PAGE_REF.finditer(line):
                if _reference_is_heading(line, match):
                    continue
                if not _page_reference_ok(line, match):
                    continue
                if page_grid or _citation_context(line, match, previous_line):
                    continue
                _add_reference(
                    found,
                    page,
                    "page",
                    match.group("label"),
                    match,
                    match.group("num"),
                    match.group("end"),
                )
            for match in _SECTION_REF.finditer(line):
                if _reference_is_heading(line, match):
                    continue
                if _is_proof_part(line, match):
                    continue
                if _citation_context(line, match, previous_line):
                    continue
                _add_reference(
                    found,
                    page,
                    "section",
                    match.group("label"),
                    match,
                    match.group("num"),
                )
            for match in _SYMBOL_REF.finditer(line):
                if _reference_is_heading(line, match):
                    continue
                if _citation_context(line, match, previous_line):
                    continue
                _add_reference(
                    found, page, "section", "section", match, match.group("num")
                )
            for match in _FIGURE_REF.finditer(line):
                if _reference_is_heading(line, match):
                    continue
                if _citation_context(line, match, previous_line):
                    continue
                _add_reference(
                    found,
                    page,
                    "figure",
                    match.group("label"),
                    match,
                    match.group("num"),
                )
            previous_line = line
    return found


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


# ---------------------------------------------------------------------------
# Annotation writing
# ---------------------------------------------------------------------------


def _destination_point(
    pdf: pikepdf.Pdf, page_number: int
) -> tuple[float, float] | None:
    """Return the visible top-left of a target page in user space."""
    geometry = _page_geometry(pdf.pages[page_number - 1].obj, "/CropBox")
    if geometry.rotate is None:
        return None
    _width, visual_height = geometry.visual_size()
    x, y = _visual_to_user(0.0, visual_height, geometry)
    return round(x, 2), round(y, 2)


def _existing_annotation(page_obj: Any, rect: tuple[float, ...], target: Any) -> bool:
    annots = page_obj.get("/Annots")
    if annots is None:
        return False
    for annot in annots:
        if not isinstance(annot, pikepdf.Dictionary):
            continue
        if str(annot.get("/Subtype", "")) != "/Link":
            continue
        existing = annot.get("/Rect")
        if existing is None or len(existing) != 4:
            continue
        try:
            if any(
                abs(float(existing[index]) - rect[index]) > 0.5 for index in range(4)
            ):
                continue
        except (TypeError, ValueError):
            continue
        dest = annot.get("/Dest")
        if not isinstance(dest, pikepdf.Array) or len(dest) == 0:
            continue
        try:
            if dest[0].objgen == target.objgen:
                return True
        except AttributeError:
            continue
    return False


def add_link_annotations(pdf: pikepdf.Pdf, links: list[Link]) -> int:
    """Add one internal link annotation per link, skipping duplicates.

    The destination is ``/XYZ`` at the top-left of the target page, so the
    reader lands at the top of the page rather than at a stale scroll offset.
    """
    written = 0
    for link in links:
        if link.rect is None:
            continue
        if not 1 <= link.target_page <= len(pdf.pages):
            continue
        page = pdf.pages[link.source_page - 1]
        target = pdf.pages[link.target_page - 1].obj
        rect = tuple(float(value) for value in link.rect)
        if _existing_annotation(page.obj, rect, target):
            continue
        destination_point = _destination_point(pdf, link.target_page)
        if destination_point is None:
            continue
        destination = pikepdf.Array(
            [
                target,
                pikepdf.Name("/XYZ"),
                destination_point[0],
                destination_point[1],
                None,
            ]
        )
        annotation = pdf.make_indirect(
            pikepdf.Dictionary(
                {
                    "/Type": pikepdf.Name("/Annot"),
                    "/Subtype": pikepdf.Name("/Link"),
                    "/Rect": pikepdf.Array(list(rect)),
                    "/Border": pikepdf.Array([0, 0, 0]),
                    "/F": 4,
                    "/Dest": destination,
                }
            )
        )
        if "/Annots" not in page.obj:
            page.obj["/Annots"] = pdf.make_indirect(pikepdf.Array())
        page.obj["/Annots"].append(annotation)
        written += 1
    return written


def write_links(
    input_pdf: Path,
    links: list[Link],
    output_pdf: Path | None = None,
    in_place: bool = False,
    *,
    invalidate_signatures: bool = False,
    overwrite: bool = False,
    from_backup: bool = False,
) -> tuple[Path, Path | None, int]:
    """Write the annotated PDF and return (output, backup, annotations added).

    A digitally signed input is refused unless *invalidate_signatures* is
    set, because adding annotations invalidates the signature.
    """
    validate_input_file(input_pdf, label="Input PDF")
    with pikepdf.open(input_pdf) as pdf:
        signed = signature_names(pdf)
    if signed and not invalidate_signatures:
        raise AppError(
            f"Input PDF is digitally signed ({', '.join(signed)}). Writing "
            "links invalidates the signature. Pass --invalidate-signatures "
            "to proceed anyway.",
            ErrorCode.WRITE,
            {"reason": "signed"},
        )

    if in_place or output_pdf is None or same_path(input_pdf, output_pdf):
        # Follow a symlink: the write must replace the real file, not the link.
        out_file, backup_file = normalize_paths(input_pdf.resolve())
        in_place = True
    else:
        out_file = output_pdf
        backup_file = None

    validate_output_dir(out_file)
    with locked_paths(out_file):
        require_absent_output(None if in_place else out_file, overwrite)
        if in_place:
            assert backup_file is not None  # guaranteed by normalize_paths
            ensure_backup(out_file, backup_file)
            if from_backup:
                warn_about_stale_backup(out_file, backup_file)
                source = backup_file
            else:
                source = out_file
        else:
            source = input_pdf

        expected = out_file.stat() if in_place else None
        with pikepdf.open(source) as pdf:
            written = add_link_annotations(pdf, links)
            atomic_replace(
                out_file, lambda path: pdf.save(path), expected_stat=expected
            )
    return out_file, backup_file, written


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def _require_tools() -> None:
    """Raise a helpful error when a poppler tool is missing."""
    for name in ("pdftotext", "pdftohtml"):
        if shutil.which(name) is None:
            raise AppError(
                f"'{name}' was not found on PATH. link-refs needs poppler "
                "(pdftotext, pdftohtml)."
            )


def _flatten_outline(
    entries: list[dict[str, Any]],
) -> list[tuple[str, int]]:
    """Flatten a ToC tree into (title, page) pairs with a page target."""
    flat: list[tuple[str, int]] = []
    for entry in entries:
        page = entry.get("pageNumber")
        title = entry.get("title") or ""
        if isinstance(page, int) and page >= 1 and title:
            flat.append((title, page))
        flat.extend(_flatten_outline(entry.get("children") or []))
    return flat


def _outline_headings(entries: list[dict[str, Any]]) -> list[HeadingRef]:
    headings: list[HeadingRef] = []
    for title, page in _flatten_outline(entries):
        key = _title_key(title)
        if key is not None:
            headings.append(HeadingRef(title=title, page=page, key=key))
    return headings


def _candidate_headings(
    spans: list[Span],
    page_texts: list[str],
    toc_pages: set[int],
    max_depth: int = 3,
) -> list[HeadingRef]:
    """Detect heading candidates from spans, with the text fallback."""
    if _spans_degenerate(spans):
        found = text_heading_candidates(page_texts, toc_pages, max_depth)
    else:
        found = heading_candidates(spans, toc_pages, max_depth)
    headings: list[HeadingRef] = []
    for heading in found:
        key = _title_key(heading.title)
        if key is not None:
            headings.append(HeadingRef(title=heading.title, page=heading.page, key=key))
    return headings


def _mapping_source(
    links: list[Link], labels: dict[int, str], segments: list[PageSegment]
) -> str:
    """Summarize which page mapping was used."""
    sources = {link.resolution for link in links}
    if "page-labels" in sources:
        return "page-labels"
    if "printed-numbers" in sources:
        return "printed-numbers"
    if labels:
        return "page-labels"
    if segments:
        return "printed-numbers"
    return "none"


def plan_links(
    input_pdf: Path,
    pages: int = 30,
    max_links: int = 500,
    use_cache: bool = True,
    cache_dir: Path | None = None,
) -> tuple[dict[str, Any], list[Link]]:
    """Detect and resolve cross-references, returning the report and links."""
    validate_input_file(input_pdf, label="Input PDF")
    if pages <= 0:
        raise AppError("--pages must be positive.")
    if max_links < 0:
        raise AppError("--max-links must not be negative.")
    _require_tools()

    with pikepdf.open(input_pdf) as pdf:
        total_pages = len(pdf.pages)
        labels = page_label_map(pdf)
        outline = toc.read_toc_from_pdf(pdf)
        page_geometry = {
            index: _page_geometry(page.obj)
            for index, page in enumerate(pdf.pages, start=1)
        }
    if total_pages == 0:
        raise AppError("Input PDF has no pages.")

    page_texts = enrich.read_page_text(
        input_pdf, total_pages, use_cache=use_cache, cache_dir=cache_dir
    )
    toc_pages = enrich.detect_toc_pages(page_texts, pages)
    skip_pages = set(toc_pages)
    segments = infer_segments(page_texts, total_pages, skip_pages=skip_pages)
    spans = enrich.read_spans(input_pdf, use_cache=use_cache, cache_dir=cache_dir)

    outline_headings = _outline_headings(outline)
    context = ResolveContext(
        total_pages=total_pages,
        labels=labels,
        labels_verified=page_labels_verified(labels, page_texts, total_pages),
        segments=segments,
        page_texts=page_texts,
        headings=outline_headings,
        candidates=_candidate_headings(spans, page_texts, skip_pages),
        captions=_caption_index(page_texts, skip_pages),
        chapter_starts=_chapter_starts(outline_headings),
    )
    references = detect_references(page_texts, skip_pages)
    links, dropped = resolve_references(references, context)
    positioned, position_drops = position_links(links, spans, page_geometry)
    dropped.update(position_drops)

    if len(positioned) > max_links:
        dropped["max-links"] += len(positioned) - max_links
        positioned = positioned[:max_links]

    warnings: list[str] = []
    if not segments and not labels:
        warnings.append(
            "No page numbering was detected, so page references cannot be "
            "resolved. Add page labels or keep the printed page numbers in "
            "the margins."
        )
    if not outline and not context.candidates:
        warnings.append(
            "No outline or heading candidates were found, so chapter and "
            "section references cannot be resolved."
        )

    report = {
        "schemaVersion": 1,
        "file": str(input_pdf),
        "pages": total_pages,
        "tocPages": toc_pages,
        "pageMapping": {
            "source": _mapping_source(positioned, labels, segments),
            "segments": [
                {
                    "offset": segment.offset,
                    "kind": segment.kind,
                    "first": segment.first,
                    "last": segment.last,
                    "pages": segment.pages,
                }
                for segment in segments
            ],
        },
        "stats": {
            "detected": len(references),
            "resolved": len(positioned),
            "dropped": len(references) - len(positioned),
            "droppedByReason": dict(sorted(dropped.items())),
            "written": 0,
            "maxLinks": max_links,
        },
        "links": [_link_record(link) for link in positioned],
        "warnings": warnings,
    }
    return report, positioned


def collect_links(
    input_pdf: Path,
    pages: int = 30,
    max_links: int = 500,
    use_cache: bool = True,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Detect and resolve cross-references without writing to the PDF."""
    report, _links = plan_links(
        input_pdf,
        pages=pages,
        max_links=max_links,
        use_cache=use_cache,
        cache_dir=cache_dir,
    )
    return report


def _link_record(link: Link) -> dict[str, Any]:
    """Serialize one link for the JSON report."""
    record: dict[str, Any] = {
        "page": link.source_page,
        "target": link.target_page,
        "kind": link.kind,
        "label": link.label,
        "text": link.text,
        "printedPage": link.number,
        "resolution": link.resolution,
    }
    if link.number_end is not None:
        record["printedPageEnd"] = link.number_end
    if link.anchor is not None:
        record["anchor"] = link.anchor
    if link.rect is not None:
        record["rect"] = list(link.rect)
    return record


def render_links_text(result: dict[str, Any]) -> str:
    """Render a ``collect_links`` result as a human-readable report."""
    lines = [f"{result['file']}: {result['pages']} pages"]
    if result["tocPages"]:
        lines.append(
            "Skipped printed ToC pages: "
            + ", ".join(str(page) for page in result["tocPages"])
            + "."
        )
    lines.append(
        f"Page mapping: {result['pageMapping']['source']} "
        f"({len(result['pageMapping']['segments'])} segment(s))."
    )
    stats = result["stats"]
    lines.append(
        f"Detected {stats['detected']} references, kept {stats['resolved']}, "
        f"dropped {stats['dropped']}."
    )
    for reason, count in stats["droppedByReason"].items():
        lines.append(f"  {reason}: {count}")
    for warning in result["warnings"]:
        lines.append(f"Warning: {warning}")
    if result["links"]:
        lines.append("")
        for link in result["links"]:
            suffix = (
                f" ({link['printedPage']}-{link['printedPageEnd']})"
                if link.get("printedPageEnd")
                else f" ({link['printedPage']})"
                if link["kind"] == "page"
                else ""
            )
            lines.append(
                f"  p. {link['page']} -> {link['target']}  "
                f"{link['kind']:<7} {link['text']}{suffix}"
            )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class LinkFormat(StrEnum):
    json = "json"
    text = "text"


def link_refs(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    output_pdf: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Write the annotated PDF here (required unless --in-place or --dry-run)",
    ),
    in_place: bool = typer.Option(
        False,
        "--in-place",
        help="Annotate the input PDF in place, keeping a '.bak' backup",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Report the links without writing anything"
    ),
    fmt: LinkFormat = typer.Option(
        LinkFormat.json,
        "--format",
        "-f",
        help="Report format: 'json' (default) or 'text'.",
    ),
    max_links: int = typer.Option(
        500, "--max-links", help="Maximum number of link annotations to keep."
    ),
    pages: int = typer.Option(
        30,
        "--pages",
        help="How many leading pages to search for ToC-like front matter.",
    ),
    no_cache: bool = typer.Option(
        False, "--no-cache", help="Disable the extraction cache for text and spans."
    ),
    cache_dir: Path | None = typer.Option(
        None,
        "--cache-dir",
        help="Directory for cached extraction results (default: user cache dir).",
    ),
    invalidate_signatures: bool = typer.Option(
        False,
        "--invalidate-signatures",
        help="Allow writing to a digitally signed PDF, invalidating its signatures.",
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    from_backup: bool = typer.Option(
        False,
        "--from-backup",
        help="Read the '.bak' backup as the source instead of the current PDF",
    ),
) -> None:
    """Add internal links for page, chapter, section and figure cross-references.

    References such as 'page 42', 'pp. 12-15', 'chapter 3', 'section 2.1' or
    'fig. 7' are detected in the text. Printed page numbers are mapped to
    physical pages with the same mapping as 'enrich-toc', sections are matched
    against the outline or detected headings, and figures only link when a
    matching caption line exists. Ambiguous references are dropped, never
    guessed. The annotated PDF is written to '--output', or in place with
    '--in-place'. The JSON report on stdout lists every link and every drop
    reason.
    """
    try:
        if not dry_run and not in_place and output_pdf is None:
            raise AppError(
                "Choose a destination: '--output PATH', '--in-place', or '--dry-run'."
            )
        result, links = plan_links(
            input_pdf,
            pages=pages,
            max_links=max_links,
            use_cache=not no_cache,
            cache_dir=cache_dir,
        )
        if not dry_run:
            if links:
                out_file, _backup, written = write_links(
                    input_pdf,
                    links,
                    output_pdf,
                    in_place,
                    invalidate_signatures=invalidate_signatures,
                    overwrite=overwrite,
                    from_backup=from_backup,
                )
                result["outputFile"] = str(out_file)
                result["stats"]["written"] = written
            else:
                result["stats"]["written"] = 0

        if fmt is LinkFormat.text:
            output.raw(render_links_text(result))
        else:
            output.raw(json.dumps(result, indent=2, ensure_ascii=False))
        for warning in result["warnings"]:
            output.warning(warning)

    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
