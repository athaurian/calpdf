from __future__ import annotations

import re

from calpdf.headings import _margin_key, _repeated_text_margins
from calpdf.linkrefs._shared import (
    _FIGURE_REF,
    _PAGE_REF,
    _SECTION_REF,
    _SYMBOL_REF,
    Reference,
)
from calpdf.linkrefs.text import _label_name, _page_token_valid, _reference_is_heading
from calpdf.textnorm import _is_roman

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
