from __future__ import annotations

import re
from collections import Counter
from typing import Any

from calpdf.enrich._shared import (
    _CONTENTS_LINE,
    _HEADING_NOISE,
    _STRUCTURAL_LABEL,
    _TRAILING_PAGE,
    _WIDE_GAP,
)
from calpdf.textnorm import (
    _DOT_RUN,
    _PAGE_TOKEN,
    _ROMAN,
    _compact,
    _levenshtein,
    _normalize_title,
    _page_value,
    _roman_to_int,
)

# ---------------------------------------------------------------------------
# Printed ToC detection and parsing
# ---------------------------------------------------------------------------


def _valid_page_token(token: str) -> bool:
    """Reject roman-looking words such as ``Mix`` that are not page numbers."""
    if token.isdigit():
        return True
    if re.fullmatch(r"[A-Za-z]-\d{1,4}", token):
        return True
    if _ROMAN.fullmatch(token):
        return (token.islower() or token.isupper()) and _roman_to_int(token) is not None
    return False


def _valid_page_range(start: str, end: str) -> bool:
    """True when two tokens form an ascending page range of one kind.

    Mixed kinds such as ``4-I`` are rejected, and so are four-digit year
    ranges such as ``1914-1918``, which are far more likely to be dates than
    pages.
    """
    if not (_valid_page_token(start) and _valid_page_token(end)):
        return False
    start_value = _page_value(start)
    end_value = _page_value(end)
    if start_value is None or end_value is None:
        return False
    if bool(_ROMAN.fullmatch(start)) != bool(_ROMAN.fullmatch(end)):
        return False
    if (
        start.isdigit()
        and end.isdigit()
        and len(start) == 4
        and len(end) == 4
        and 1900 <= start_value <= 2100
        and 1900 <= end_value <= 2100
    ):
        return False
    return start_value <= end_value


def _plausible_range_title(title: str) -> bool:
    """True when a range title is not a merged two-column line.

    Two structural labels on one line mean two entries were glued together by
    the text extraction, so the range cannot be trusted to belong to the
    parsed title. Short titles are rejected too.
    """
    return len(_STRUCTURAL_LABEL.findall(title)) <= 1 and bool(
        re.search(r"[A-Za-z]{2}", title)
    )


def _split_entry_line(
    line: str, allow_ranges: bool = True
) -> tuple[str, str, int, str, str | None] | None:
    """Split a line into (title, page token, end column, separator, range end)."""
    stripped = line.rstrip()
    match = _TRAILING_PAGE.search(stripped)
    if match is None:
        return None
    title = _DOT_RUN.sub(" ", stripped[: match.start("sep")]).strip()
    if not re.search(r"[A-Za-z]", title):
        return None
    token = match.group("num")
    if not _valid_page_token(token):
        return None
    end_token = match.group("end")
    if end_token is not None:
        if not allow_ranges:
            return None
        if not _valid_page_range(token, end_token):
            return None
        if not _plausible_range_title(title):
            return None
    return title, token, match.end(), match.group("sep"), end_token


def _standalone_number(line: str) -> str | None:
    """Return the page token when *line* is only a number, dots aside."""
    text = _DOT_RUN.sub(" ", line.strip()).strip(" .-–—")
    match = re.fullmatch(r"(\d{1,4}|[ivxlcdm]{1,7})", text, re.IGNORECASE)
    if match is None or not _valid_page_token(match.group(1)):
        return None
    return match.group(1)


def _standalone_range(line: str) -> tuple[str, str] | None:
    """Return (start, end) when *line* is only a page range, dots aside."""
    text = _DOT_RUN.sub(" ", line.strip()).strip(" .-–—")
    match = re.fullmatch(
        rf"({_PAGE_TOKEN})\s*[-–—]\s*({_PAGE_TOKEN})", text, re.IGNORECASE
    )
    if match is None:
        return None
    start, end = match.group(1), match.group(2)
    if not _valid_page_range(start, end):
        return None
    return start, end


def _merged_column_line(line: str) -> bool:
    """True when a line holds title text from two or more layout columns."""
    parts = _WIDE_GAP.split(line.strip())
    return sum(1 for part in parts if re.search(r"[A-Za-z]{2}", part)) >= 2


def _merged_column_page(lines: list[str]) -> bool:
    """True when a page looks like merged multi-column text."""
    content = [line for line in lines if line.strip()]
    if not content:
        return False
    merged = sum(1 for line in content if _merged_column_line(line))
    return merged >= 3 and merged / len(content) >= 0.1


def _is_toc_noise(text: str) -> bool:
    """True for running headers such as ``Contents`` or a bare page number."""
    stripped = text.strip()
    if _CONTENTS_LINE.match(stripped):
        return True
    if re.match(r"^\d+\s+(chapter|part|section|appendix)\b", stripped, re.IGNORECASE):
        return True
    return bool(re.fullmatch(r"[ivxlcdm\d]+", stripped, re.IGNORECASE))


def _is_structural_label(title: str) -> bool:
    """True for a bare ``Chapter 1`` style label that is not an entry."""
    return bool(
        re.fullmatch(
            r"(chapter|part|section|appendix|unit|book)\s*[\divxlcdm]*",
            title.strip(),
            re.IGNORECASE,
        )
    )


def _looks_like_title(text: str) -> bool:
    """True when a line can plausibly be part of an entry title."""
    if not 2 <= len(text) <= 160:
        return False
    if not re.search(r"[A-Za-z]{2}", text):
        return False
    if _DOT_RUN.fullmatch(text):
        return False
    lowered = text.lower()
    return not lowered.startswith(("http://", "https://", "www."))


_NON_TOC_LIST_WORDS = (
    "illustration",
    "plate",
    "figure",
    "table",
    "map",
    "diagram",
    "index",
    "errata",
    "errat",
)


def _non_toc_list_header(text: str) -> str | None:
    """Return the list keyword when *text* names a non-ToC front-matter list.

    Lists of illustrations, plates, figures, tables, maps, diagrams, an index
    or errata are geometrically indistinguishable from a ToC, so they must be
    rejected by their header. A header that also says ``Contents`` is kept,
    which covers ``Table of Contents`` itself.
    """
    normalized = _normalize_title(text)
    if not normalized or "content" in normalized:
        return None
    for word in _NON_TOC_LIST_WORDS:
        if word in normalized:
            return word
    return None


def _fuzzy_contents_header(text: str) -> bool:
    """True when *text* is a ``CONTENTS`` header, tolerating OCR noise.

    Letter-spaced headings collapse under the compact form, so
    ``C O N T E N T S`` becomes ``contents``. A short prefix comparison keeps
    ``CONTENTS OF VOLUME IV`` and misspellings such as ``COKTENTS`` while
    rejecting ordinary words that merely start with ``content``.
    """
    compact = _compact(_normalize_title(text))
    if not compact:
        return False
    for label in ("contents", "tableofcontents", "content"):
        prefix = compact[: len(label) + 2]
        if abs(len(prefix) - len(label)) <= 2 and _levenshtein(prefix, label) <= 2:
            return True
    return False


def score_toc_page(text: str, allow_ranges: bool = True) -> dict[str, Any]:
    """Score how much *text* looks like a printed table of contents."""
    lines = [line for line in text.splitlines() if line.strip()]
    page_ranges = allow_ranges and not _merged_column_page(lines)
    hits: list[tuple[str, str, int, str, str | None]] = []
    for line in lines:
        split = _split_entry_line(line, page_ranges)
        if split is not None:
            hits.append(split)
    list_header = None
    for line in lines[:2]:
        list_header = _non_toc_list_header(line)
        if list_header is not None:
            break
    if not hits:
        return {
            "entries": 0,
            "density": 0.0,
            "aligned": 0.0,
            "increasing": 0.0,
            "first_value": None,
            "last_value": None,
            "first_token": None,
            "max_token": None,
            "list_header": list_header,
            "score": 0.0,
        }
    ends = [hit[2] for hit in hits]
    mode_end = Counter(round(end / 2) * 2 for end in ends).most_common(1)[0][0]
    aligned = sum(1 for end in ends if abs(end - mode_end) <= 3) / len(ends)
    numbered = [
        (value, hit[1]) for hit in hits if (value := _page_value(hit[1])) is not None
    ]
    values = [value for value, _ in numbered]
    increasing = 0.0
    if len(values) > 1:
        pairs = list(zip(values, values[1:], strict=False))
        increasing = sum(1 for left, right in pairs if right >= left) / len(pairs)
    density = len(hits) / len(lines)
    heading = 1.0 if _HEADING_NOISE.search(text[:400]) else 0.0
    score = 0.5 * density + 0.3 * aligned + 0.1 * increasing + 0.1 * heading
    best = max(numbered, key=lambda item: item[0]) if numbered else None
    first = min(numbered, key=lambda item: item[0]) if numbered else None
    return {
        "entries": len(hits),
        "density": round(density, 4),
        "aligned": round(aligned, 4),
        "increasing": round(increasing, 4),
        "first_value": first[0] if first else None,
        "last_value": best[0] if best else None,
        "first_token": first[1] if first else None,
        "max_token": best[1] if best else None,
        "list_header": list_header,
        "score": round(score, 4),
    }


def _toc_page_qualifies(score: dict[str, Any], reject_lists: bool = False) -> bool:
    """Apply the entry-density and alignment thresholds for a ToC page.

    Alignment is the strongest signal, but a very dense page of numbered
    lines is accepted without it. With *reject_lists* a page headed by a
    non-ToC list is rejected even when it scores like a ToC, because those
    lists are geometrically identical.
    """
    if reject_lists and score.get("list_header"):
        return False
    return (
        score["entries"] >= 3
        and score["density"] >= 0.35
        and score["increasing"] >= 0.5
        and (score["aligned"] >= 0.5 or score["density"] >= 0.6)
    )


def _contents_running_header(text: str) -> bool:
    """True when the page margin carries a ``Contents`` running header.

    The whole line must be a contents header, so ``CHAPTER CONTENTS`` from a
    chapter's own list does not count.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    return any(_CONTENTS_LINE.match(line) for line in [*lines[:2], *lines[-2:]])


_BODY_OPENER = re.compile(
    r"^(preface|foreword|introduction|prologue|epilogue|chapter|part|section|"
    r"appendix|bibliography|references|acknowledg|index|notes|glossary|errata|"
    r"list of)\b",
    re.IGNORECASE,
)
_BARE_STRUCTURAL = re.compile(
    r"^(chapter|part|section|appendix|unit|book)\s*[\divxlcdm]*\.?$", re.IGNORECASE
)
_MULTI_PAGE_LIST = re.compile(r"\d+\s*,\s*\d+(?:\s*[,\u2013-]\s*\d+)*\s*$")


def _body_opener_header(text: str) -> bool:
    """True when the top of *text* opens a body section or a non-ToC list.

    A bare ``Chapter 1`` label is not a body opener because it can be the
    first line of a wrapped ToC entry. A header with a title, such as
    ``Chapter 1. Introduction`` or ``Index``, is.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in lines[:2]:
        if _CONTENTS_LINE.match(line) or _fuzzy_contents_header(line):
            return False
        if not _BODY_OPENER.match(line):
            continue
        if _BARE_STRUCTURAL.match(line):
            continue
        if _split_entry_line(line) is not None:
            continue
        return True
    return False


def _index_signature(text: str, score: dict[str, Any]) -> bool:
    """True when *text* reads like an index rather than a ToC page.

    Two shapes are recognized: at least two entries ending in a comma
    separated multi-page list, or titles in alphabetical order whose printed
    numbers are not monotonic.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    parsed = [(line, split) for line in lines if (split := _split_entry_line(line))]
    if len(parsed) < 3:
        return False
    multi_page = sum(1 for line, _ in parsed if _MULTI_PAGE_LIST.search(line))
    if multi_page >= 2 and multi_page >= 0.2 * len(parsed):
        return True
    if len(parsed) < 4 or score["increasing"] >= 0.5:
        return False
    firsts = [_normalize_title(split[0]).split()[:1] for _, split in parsed]
    initials = [word[0] for word in firsts if word]
    if len(initials) < 4:
        return False
    ordered = sum(
        1 for left, right in zip(initials, initials[1:], strict=False) if right >= left
    )
    return ordered / (len(initials) - 1) >= 0.8


def _roman_token(token: str | None) -> bool:
    return bool(token) and bool(_ROMAN.fullmatch(token or ""))


def _toc_continuation(
    text: str,
    score: dict[str, Any],
    last_value: int | None,
    reject_lists: bool = False,
    last_token: str | None = None,
    reset_used: bool = False,
) -> tuple[bool, bool]:
    """True when *text* looks like a later page of the same printed ToC.

    A ``Contents`` running header is enough when the page has at least one
    entry. Without it the page must stay dense and continue the previous
    page numbers, so a chapter's own contents list is not swallowed. A page
    that opens a body section or a non-ToC list, or reads like an index,
    never continues a ToC. One roman-to-arabic reset is allowed, and the
    returned flag records whether it was consumed.
    """
    if _body_opener_header(text):
        return False, reset_used
    if _index_signature(text, score):
        return False, reset_used
    if _contents_running_header(text):
        return score["entries"] >= 1, reset_used
    if reject_lists and score.get("list_header"):
        return False, reset_used
    if score["density"] < 0.5 or score["entries"] < 3:
        return False, reset_used
    if score["increasing"] < 0.5:
        return False, reset_used
    first_value = score.get("first_value")
    if last_value is None or first_value is None:
        return True, reset_used
    last_page_value = score.get("last_value")
    if last_page_value is None or last_page_value >= last_value:
        return True, reset_used
    if (
        not reset_used
        and _roman_token(last_token)
        and (score.get("first_token") or "").isdigit()
    ):
        return True, True
    return False, reset_used


def detect_toc_pages(
    page_texts: list[str],
    window: int = 30,
    allow_ranges: bool = True,
    reject_lists: bool = False,
) -> list[int]:
    """Return the 1-based ToC pages found in the first *window* pages.

    The strongest contiguous run is the core. Later pages are appended as
    continuations while they still look like the same ToC, which covers
    multi-page ToCs with a low-density page in the middle. *reject_lists*
    drops pages headed by a list of plates, figures or tables.
    """
    limit = min(window, len(page_texts))
    scores = [score_toc_page(text, allow_ranges) for text in page_texts[:limit]]
    qualifying = [
        index + 1
        for index, score in enumerate(scores)
        if _toc_page_qualifies(score, reject_lists)
    ]
    if not qualifying:
        return []
    runs: list[list[int]] = []
    for page in qualifying:
        if runs and page - runs[-1][-1] <= 2:
            runs[-1].append(page)
        else:
            runs.append([page])

    def run_score(run: list[int]) -> float:
        return sum(scores[page - 1]["entries"] for page in run) + 2.0 * len(run)

    best = max(runs, key=lambda run: (run_score(run), -run[0]))
    pages = list(range(best[0], best[-1] + 1))
    last_value: int | None = None
    last_token: str | None = None
    for page in best:
        score = scores[page - 1]
        if score["last_value"] is not None and (
            last_value is None or score["last_value"] > last_value
        ):
            last_value = score["last_value"]
            last_token = score["max_token"]
    misses = 0
    reset_used = False
    page = pages[-1] + 1
    while page <= limit and misses < 2:
        text = page_texts[page - 1]
        score = scores[page - 1]
        continues, reset_used = _toc_continuation(
            text, score, last_value, reject_lists, last_token, reset_used
        )
        if continues:
            pages.append(page)
            if score["last_value"] is not None and score["last_value"] >= (
                last_value or 0
            ):
                last_value = score["last_value"]
                last_token = score["max_token"]
            misses = 0
        else:
            misses += 1
        page += 1
    return pages
