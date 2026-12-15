"""Turn textual cross-references into internal PDF link annotations.

The pipeline is detection over page text, resolution against the document's
own structure, optional positioning from text spans, and annotation writing.
Precision comes first: a reference is linked only when its target can be
verified, and anything ambiguous is dropped and counted by reason.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from calpdf.document import Span
from calpdf.pagemap import PageSegment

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
