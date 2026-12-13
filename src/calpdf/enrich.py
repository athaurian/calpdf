"""Propose a table of contents for a PDF from its own content.

Every stage is deterministic, and the input PDF is only ever read.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any

import pikepdf
import typer

from calpdf import confidence, errors, output
from calpdf.common import (
    AppError,
    guarded_output,
    validate_input_file,
    validate_output_dir,
)
from calpdf.document import (
    Line as Line,
)
from calpdf.document import (
    Span as Span,
)
from calpdf.document import (
    _decode as _decode,
)
from calpdf.document import (
    _is_bold as _is_bold,
)
from calpdf.document import (
    _make_span as _make_span,
)
from calpdf.document import (
    _merge_lines as _merge_lines,
)
from calpdf.document import (
    _parse_span_xml_strict as _parse_span_xml_strict,
)
from calpdf.document import (
    _parse_span_xml_tolerant as _parse_span_xml_tolerant,
)
from calpdf.document import (
    _spans_degenerate as _spans_degenerate,
)
from calpdf.document import (
    _SpanXmlParser as _SpanXmlParser,
)
from calpdf.document import (
    parse_bbox_xml as parse_bbox_xml,
)
from calpdf.document import (
    parse_span_xml as parse_span_xml,
)
from calpdf.headings import (
    _MARGIN_NUMBER as _MARGIN_NUMBER,
)
from calpdf.headings import (
    _NUMBERED_HEADING as _NUMBERED_HEADING,
)
from calpdf.headings import (
    _ROMAN_HEADING as _ROMAN_HEADING,
)
from calpdf.headings import (
    Heading as Heading,
)
from calpdf.headings import (
    _assign_heading_levels as _assign_heading_levels,
)
from calpdf.headings import (
    _body_size as _body_size,
)
from calpdf.headings import (
    _heading_output_level as _heading_output_level,
)
from calpdf.headings import (
    _heading_validated as _heading_validated,
)
from calpdf.headings import (
    _looks_like_heading_text as _looks_like_heading_text,
)
from calpdf.headings import (
    _major_heading_levels as _major_heading_levels,
)
from calpdf.headings import (
    _margin_key as _margin_key,
)
from calpdf.headings import (
    _repeated_margin_text as _repeated_margin_text,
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
from calpdf.hierarchy import (
    EntrySignals as EntrySignals,
)
from calpdf.hierarchy import (
    assign_global_levels as assign_global_levels,
)
from calpdf.pagemap import (
    PageSegment as PageSegment,
)
from calpdf.pagemap import (
    _build_label_index as _build_label_index,
)
from calpdf.pagemap import (
    _format_page_label as _format_page_label,
)
from calpdf.pagemap import (
    _line_numbers as _line_numbers,
)
from calpdf.pagemap import (
    _numeric_tail as _numeric_tail,
)
from calpdf.pagemap import (
    _page_number_tokens as _page_number_tokens,
)
from calpdf.pagemap import (
    _to_letters as _to_letters,
)
from calpdf.pagemap import (
    _to_roman as _to_roman,
)
from calpdf.pagemap import (
    check_page_labels as check_page_labels,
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
    _CHAPTER_PREFIX as _CHAPTER_PREFIX,
)
from calpdf.textnorm import (
    _DOT_RUN as _DOT_RUN,
)
from calpdf.textnorm import (
    _PAGE_TOKEN as _PAGE_TOKEN,
)
from calpdf.textnorm import (
    _PURE_PAGE as _PURE_PAGE,
)
from calpdf.textnorm import (
    _ROMAN as _ROMAN,
)
from calpdf.textnorm import (
    _ROMAN_PREFIX as _ROMAN_PREFIX,
)
from calpdf.textnorm import (
    _ROMAN_VALUES as _ROMAN_VALUES,
)
from calpdf.textnorm import (
    _SECTION_PREFIX as _SECTION_PREFIX,
)
from calpdf.textnorm import (
    _STOPWORDS as _STOPWORDS,
)
from calpdf.textnorm import (
    _compact as _compact,
)
from calpdf.textnorm import (
    _dice as _dice,
)
from calpdf.textnorm import (
    _feature_similarity as _feature_similarity,
)
from calpdf.textnorm import (
    _is_caps_line as _is_caps_line,
)
from calpdf.textnorm import (
    _label_level as _label_level,
)
from calpdf.textnorm import (
    _levenshtein as _levenshtein,
)
from calpdf.textnorm import (
    _normalize_space as _normalize_space,
)
from calpdf.textnorm import (
    _normalize_title as _normalize_title,
)
from calpdf.textnorm import (
    _numeric_prefix_depth as _numeric_prefix_depth,
)
from calpdf.textnorm import (
    _page_value as _page_value,
)
from calpdf.textnorm import (
    _prefix_depth as _prefix_depth,
)
from calpdf.textnorm import (
    _roman_to_int as _roman_to_int,
)
from calpdf.textnorm import (
    _significant_tokens as _significant_tokens,
)
from calpdf.textnorm import (
    _strip_numbering as _strip_numbering,
)
from calpdf.textnorm import (
    _title_features as _title_features,
)
from calpdf.textnorm import (
    _TitleFeatures as _TitleFeatures,
)
from calpdf.textnorm import (
    _trigrams as _trigrams,
)
from calpdf.textnorm import (
    title_similarity as title_similarity,
)
from calpdf.toc import count_toc_entries, read_toc, validate_toc

# ---------------------------------------------------------------------------
# Small data containers
# ---------------------------------------------------------------------------


@dataclass
class TocEntry:
    """One parsed entry from the printed table of contents."""

    title: str
    printed: str
    level: int
    indent: int
    level_source: str = "indent"
    printed_end: str | None = None
    x0: float | None = None
    font_size: float | None = None
    global_level: bool = False


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

_TRAILING_PAGE = re.compile(
    rf"(?P<sep>[\s.·…]+)(?P<num>{_PAGE_TOKEN})"
    rf"(?:\s*[-–—]\s*(?P<end>{_PAGE_TOKEN}))?\s*$",
    re.IGNORECASE,
)
_STRUCTURAL_LABEL = re.compile(
    r"\b(chapter|part|section|book|appendix|unit)\b", re.IGNORECASE
)
_HEADING_NOISE = re.compile(r"^(table of )?contents\b", re.IGNORECASE)
_CONTENTS_LINE = re.compile(
    r"^(?:[ivxlcdm\d]+\s+)?(?:table of )?contents(?:\s+[ivxlcdm\d]+)?$",
    re.IGNORECASE,
)
_WIDE_GAP = re.compile(r"\s{4,}")


def _require(name: str) -> None:
    """Raise a helpful error when a poppler tool is missing."""
    if shutil.which(name) is None:
        raise AppError(
            f"'{name}' was not found on PATH. ToC enrichment needs poppler "
            "(pdftotext, pdftohtml)."
        )


# ---------------------------------------------------------------------------
# Extraction cache
# ---------------------------------------------------------------------------

_CACHE_SCHEMA = 1
_CACHE_DIR_ENV = "CALPDF_CACHE_DIR"
_KEY_WINDOW = 64 * 1024


def default_cache_dir() -> Path:
    """Return the cache root, honoring CALPDF_CACHE_DIR and XDG_CACHE_HOME."""
    override = os.environ.get(_CACHE_DIR_ENV)
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_CACHE_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".cache"
    return root / "calpdf"


@lru_cache(maxsize=8)
def _poppler_version() -> str:
    """Return the installed poppler version, or ``unknown``."""
    try:
        proc = subprocess.run(["pdftotext", "-v"], capture_output=True, check=False)
    except OSError:
        return "unknown"
    text = _decode(proc.stderr or proc.stdout)
    match = re.search(r"version\s+([0-9][0-9.]*)", text)
    return match.group(1) if match else "unknown"


def _pdf_digest(input_pdf: Path) -> str:
    """Return a content digest of *input_pdf*.

    The digest is the SHA-256 of the first and last 64 KiB plus one 64 KiB
    slice at the middle, so it ignores the path and the file timestamps. A
    moved or restored copy keeps its cache entries, while a changed header,
    trailer or interior slice misses.
    """
    size = input_pdf.stat().st_size
    digest = hashlib.sha256()
    with open(input_pdf, "rb") as handle:
        digest.update(handle.read(_KEY_WINDOW))
        if size > _KEY_WINDOW:
            handle.seek(max(_KEY_WINDOW, size - _KEY_WINDOW))
            digest.update(handle.read(_KEY_WINDOW))
        if size > 2 * _KEY_WINDOW:
            handle.seek(size // 2)
            digest.update(handle.read(_KEY_WINDOW))
    return digest.hexdigest()


def _cache_key(input_pdf: Path) -> str:
    """Return the cache key for one PDF's extracted artifacts."""
    size = input_pdf.stat().st_size
    key_material = (
        f"{size}\0{_pdf_digest(input_pdf)}\0{_poppler_version()}\0{_CACHE_SCHEMA}"
    )
    return hashlib.sha256(key_material.encode("utf-8")).hexdigest()


def _cache_path(input_pdf: Path, kind: str, cache_dir: Path | None = None) -> Path:
    """Return the content-addressed cache file for one extraction artifact."""
    key = _cache_key(input_pdf)
    root = default_cache_dir() if cache_dir is None else Path(cache_dir)
    return root / "extract" / key[:2] / f"{key}.{kind}.json"


def _cache_payload(input_pdf: Path, kind: str) -> dict[str, Any]:
    """Return the fields every cache entry carries for validation."""
    return {
        "schema": _CACHE_SCHEMA,
        "kind": kind,
        "sha256": _pdf_digest(input_pdf),
        "poppler": _poppler_version(),
    }


def _load_cache(
    path: Path, kind: str, input_pdf: Path | None = None
) -> dict[str, Any] | None:
    """Read one cache entry, returning None when it is missing or invalid."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("schema") != _CACHE_SCHEMA or data.get("kind") != kind:
        return None
    if input_pdf is not None and data.get("sha256") != _pdf_digest(input_pdf):
        return None
    return data


def _save_cache(path: Path, payload: dict[str, Any]) -> None:
    """Write *payload* atomically, treating the cache as best effort."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            os.replace(temp_name, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temp_name)
            raise
    except OSError:
        return


def _span_record(span: Span) -> list[Any]:
    """Serialize a span into a JSON-safe list."""
    return [
        span.page,
        span.text,
        span.size,
        span.bold,
        span.top,
        span.left,
        span.width,
        span.page_height,
    ]


def _span_from_record(record: list[Any]) -> Span:
    """Rebuild a span from its serialized list."""
    page, text, size, bold, top, left, width, page_height = record
    return Span(
        int(page),
        str(text),
        float(size),
        bool(bold),
        float(top),
        float(left),
        float(width),
        float(page_height),
    )


def read_page_text(
    input_pdf: Path,
    total_pages: int | None = None,
    use_cache: bool = False,
    cache_dir: Path | None = None,
) -> list[str]:
    """Return the layout-preserving text of every page.

    When *total_pages* is known the PDF is not reopened just to count pages.
    With *use_cache* the result is stored under the cache directory and reused
    on later runs.
    """
    if total_pages is None:
        with pikepdf.open(input_pdf) as pdf:
            count = len(pdf.pages)
    else:
        count = total_pages
    cached_path = _cache_path(input_pdf, "text", cache_dir) if use_cache else None
    if cached_path is not None:
        data = _load_cache(cached_path, "text", input_pdf)
        if data is not None and isinstance(data.get("pages"), list):
            cached = [str(page) for page in data["pages"]]
            cached = cached[:count]
            cached.extend([""] * (count - len(cached)))
            return cached
    proc = subprocess.run(
        ["pdftotext", "-layout", str(input_pdf), "-"],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AppError(f"pdftotext failed: {_decode(proc.stderr).strip()[:200]}")
    pages = _decode(proc.stdout).split("\f")[:count]
    pages.extend([""] * (count - len(pages)))
    if cached_path is not None:
        payload = _cache_payload(input_pdf, "text")
        payload["pages"] = pages
        _save_cache(cached_path, payload)
    return pages


def read_span_xml(input_pdf: Path) -> str:
    """Return the ``pdftohtml -xml`` document for every page."""
    proc = subprocess.run(
        ["pdftohtml", "-xml", "-stdout", "-i", "-q", str(input_pdf)],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AppError(f"pdftohtml failed: {_decode(proc.stderr).strip()[:200]}")
    return _decode(proc.stdout)


def read_spans(
    input_pdf: Path,
    use_cache: bool = False,
    cache_dir: Path | None = None,
) -> list[Span]:
    """Return parsed text spans, reusing the extraction cache when enabled."""
    cached_path = _cache_path(input_pdf, "spans", cache_dir) if use_cache else None
    if cached_path is not None:
        data = _load_cache(cached_path, "spans", input_pdf)
        if data is not None and isinstance(data.get("spans"), list):
            try:
                return [_span_from_record(record) for record in data["spans"]]
            except (TypeError, ValueError):
                pass
    spans = parse_span_xml(read_span_xml(input_pdf))
    if cached_path is not None:
        payload = _cache_payload(input_pdf, "spans")
        payload["spans"] = [_span_record(span) for span in spans]
        _save_cache(cached_path, payload)
    return spans


def read_bbox_spans(
    input_pdf: Path,
    window: int = 30,
    use_cache: bool = False,
    cache_dir: Path | None = None,
) -> list[Span]:
    """Return word spans with coordinates for the first *window* pages.

    ``pdftohtml`` drops the invisible text layer that many scanned books
    carry, so a degenerate book can have page text but no spans. ``pdftotext
    -bbox`` reads the same text layer and keeps word positions, which is all
    the geometric ToC analysis needs. The result is cached under its own
    artifact kind, together with the page window it covers.
    """
    cached_path = _cache_path(input_pdf, "bbox", cache_dir) if use_cache else None
    if cached_path is not None:
        data = _load_cache(cached_path, "bbox", input_pdf)
        if data is not None and isinstance(data.get("spans"), list):
            cached_window = int(data.get("window", 0) or 0)
            if cached_window >= window:
                try:
                    cached = [_span_from_record(record) for record in data["spans"]]
                except (TypeError, ValueError):
                    cached = []
                if cached:
                    return [span for span in cached if span.page <= window]
    proc = subprocess.run(
        [
            "pdftotext",
            "-bbox",
            "-f",
            "1",
            "-l",
            str(window),
            str(input_pdf),
            "-",
        ],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AppError(f"pdftotext failed: {_decode(proc.stderr).strip()[:200]}")
    spans = parse_bbox_xml(_decode(proc.stdout))
    if cached_path is not None:
        payload = _cache_payload(input_pdf, "bbox")
        payload["window"] = window
        payload["spans"] = [_span_record(span) for span in spans]
        _save_cache(cached_path, payload)
    return spans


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
            "firstValue": None,
            "lastValue": None,
            "firstToken": None,
            "maxToken": None,
            "listHeader": list_header,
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
        "firstValue": first[0] if first else None,
        "lastValue": best[0] if best else None,
        "firstToken": first[1] if first else None,
        "maxToken": best[1] if best else None,
        "listHeader": list_header,
        "score": round(score, 4),
    }


def _toc_page_qualifies(score: dict[str, Any], reject_lists: bool = False) -> bool:
    """Apply the entry-density and alignment thresholds for a ToC page.

    Alignment is the strongest signal, but a very dense page of numbered
    lines is accepted without it. With *reject_lists* a page headed by a
    non-ToC list is rejected even when it scores like a ToC, because those
    lists are geometrically identical.
    """
    if reject_lists and score.get("listHeader"):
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
    if reject_lists and score.get("listHeader"):
        return False, reset_used
    if score["density"] < 0.5 or score["entries"] < 3:
        return False, reset_used
    if score["increasing"] < 0.5:
        return False, reset_used
    first_value = score.get("firstValue")
    if last_value is None or first_value is None:
        return True, reset_used
    last_page_value = score.get("lastValue")
    if last_page_value is None or last_page_value >= last_value:
        return True, reset_used
    if (
        not reset_used
        and _roman_token(last_token)
        and (score.get("firstToken") or "").isdigit()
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
        if score["lastValue"] is not None and (
            last_value is None or score["lastValue"] > last_value
        ):
            last_value = score["lastValue"]
            last_token = score["maxToken"]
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
            if score["lastValue"] is not None and score["lastValue"] >= (
                last_value or 0
            ):
                last_value = score["lastValue"]
                last_token = score["maxToken"]
            misses = 0
        else:
            misses += 1
        page += 1
    return pages


# ---------------------------------------------------------------------------
# Geometric ToC detection (degenerate spans only)
# ---------------------------------------------------------------------------

_NUMBER_COLUMN_TOLERANCE = 8.0
_MIN_SEQUENCE = 5
_MIN_MONOTONIC = 0.85
_ORDINAL_LINE = re.compile(
    r"^(?:(chapter|part|book|section|appendix|unit)\s*)?"
    r"(\d{1,4}|[ivxlcdm]{1,7})[.)]?\s+\S",
    re.IGNORECASE,
)


@dataclass
class _GeometricSignal:
    """Right-margin number sequence evidence for one page."""

    column: float
    size: int
    ratio: float
    first: int
    last: int
    distinct: int
    span: int
    contents: bool
    ordinals: int
    list_header: str | None = None
    coverage: float = 0.0
    lis: int = 0


def _group_spans_by_line(spans: list[Span]) -> list[list[Span]]:
    """Group spans of one page into visual lines by vertical overlap.

    ``_merge_lines`` buckets by ``round(top / 2)``, which is tuned for the
    text runs of ``pdftohtml``. Word boxes from ``pdftotext -bbox`` carry the
    baseline jitter of OCR, so neighbouring words of one line can land in
    different buckets.
    """
    words = sorted(spans, key=lambda span: (span.top, span.left))
    groups: list[list[Span]] = []
    for word in words:
        bottom = word.top + max(word.size, 1.0)
        joined = False
        for group in reversed(groups[-3:]):
            group_top = min(span.top for span in group)
            group_bottom = max(span.top + max(span.size, 1.0) for span in group)
            overlap = min(bottom, group_bottom) - max(word.top, group_top)
            shortest = min(bottom - word.top, group_bottom - group_top)
            if shortest > 0 and overlap / shortest >= 0.5:
                group.append(word)
                joined = True
                break
        if not joined:
            groups.append([word])
    return [sorted(group, key=lambda span: span.left) for group in groups]


def _line_from_group(group: list[Span]) -> Line:
    """Build one merged line from spans already grouped on a visual line."""
    return Line(
        page=group[0].page,
        text=_normalize_space(" ".join(span.text for span in group)),
        size=max(span.size for span in group),
        bold=any(span.bold for span in group),
        top=min(span.top for span in group),
        page_height=group[0].page_height,
        left=min(span.left for span in group),
        right=max(span.left + span.width for span in group),
    )


def _merge_geometric_lines(spans: list[Span]) -> dict[int, list[Line]]:
    """Group word spans into visual lines by vertical overlap."""
    by_page: dict[int, list[Span]] = {}
    for span in spans:
        by_page.setdefault(span.page, []).append(span)
    lines_by_page: dict[int, list[Line]] = {}
    for page, words in by_page.items():
        lines = [
            line
            for group in _group_spans_by_line(words)
            if (line := _line_from_group(group)).text
        ]
        lines.sort(key=lambda line: (line.top, line.left))
        lines_by_page[page] = lines
    return lines_by_page


def _trailing_page_number(line: Line) -> tuple[str, int] | None:
    """Return the trailing page token and value of *line*, if it has one."""
    parts = line.text.split()
    if not parts:
        return None
    token = parts[-1].strip(".,;:()[]")
    if not _valid_page_token(token):
        return None
    value = _page_value(token)
    if value is None or value <= 0:
        return None
    if token.isdigit() and len(token) == 4 and 1900 <= value <= 2100:
        return None
    return token, value


def _cluster_by_right_edge(
    items: Sequence[tuple[Any, ...]], tolerance: float = _NUMBER_COLUMN_TOLERANCE
) -> list[list[tuple[Any, ...]]]:
    """Cluster (value, right edge) pairs that share a right margin."""
    if not items:
        return []
    ordered = sorted(items, key=lambda item: item[1])
    groups = [[ordered[0]]]
    for item in ordered[1:]:
        if item[1] - groups[-1][-1][1] <= tolerance:
            groups[-1].append(item)
        else:
            groups.append([item])
    return groups


_COLUMN_RIVER_SHARE = 0.6
_COLUMN_MIN_LINES = 4
_COLUMN_MIN_CLUSTER = 3
_COLUMN_MIN_SEPARATION = 0.15


@dataclass
class _ColumnSplit:
    """One ToC page split into a left and a right text column."""

    x: float
    left: list[Span]
    right: list[Span]


def _river_x(groups: list[list[Span]], width: float) -> float | None:
    """Return the x of a vertical whitespace river crossing most lines.

    The river must sit in the middle band of the page, between 35% and 65% of
    the content width. Among positions with equal support the one closest to
    the centre wins, so a wide gutter does not drift into either column.
    """
    if len(groups) < _COLUMN_MIN_LINES or width <= 0:
        return None
    low, high = 0.35 * width, 0.65 * width
    step = max(width / 200.0, 0.5)
    best_x: float | None = None
    best_support = 0
    best_distance = math.inf
    x = low
    while x <= high:
        support = 0
        for group in groups:
            if not any(
                span.left - 0.5 <= x <= span.left + span.width + 0.5 for span in group
            ):
                support += 1
        distance = abs(x - 0.5 * width)
        if support > best_support or (
            support == best_support and distance < best_distance
        ):
            best_x, best_support, best_distance = x, support, distance
        x += step
    if best_x is None or best_support < _COLUMN_RIVER_SHARE * len(groups):
        return None
    return best_x


def _number_column_centers(groups: list[list[Span]]) -> list[float]:
    """Return the right edges of strong trailing-number clusters, in order."""
    edges: list[tuple[int, float]] = []
    for group in groups:
        line = _line_from_group(group)
        if _trailing_page_number(line) is not None:
            edges.append((0, line.right))
    centers: list[float] = []
    for cluster in _cluster_by_right_edge(edges):
        if len(cluster) < _COLUMN_MIN_CLUSTER:
            continue
        centers.append(sum(item[1] for item in cluster) / len(cluster))
    return centers


def _bimodal_split_x(
    groups: list[list[Span]], centers: list[float], width: float
) -> float | None:
    """Return a split between a left number column and the right text start."""
    if len(centers) < 2 or width <= 0:
        return None
    for left, right in zip(centers, centers[1:], strict=False):
        if right - left < _COLUMN_MIN_SEPARATION * width:
            continue
        after = [
            span.left
            for group in groups
            for span in group
            if span.left > left + _NUMBER_COLUMN_TOLERANCE
        ]
        if not after:
            continue
        start = min(after)
        if start <= left:
            continue
        return (left + start) / 2
    return None


def _stream_entry_counts(lines: list[Line]) -> tuple[int, int, int]:
    """Return title lines, page-number lines and complete entries.

    A line ending in a number only counts as a complete entry when real title
    text precedes the number, so a column of bare ``CHAP.``/``XIV.`` labels
    does not look like a parsed column.
    """
    text = 0
    edges = 0
    complete = 0
    previous_text = False
    for line in lines:
        has_text = bool(re.search(r"[A-Za-z]{2}", line.text))
        trailing = _trailing_page_number(line)
        standalone = _standalone_number(line.text)
        text += has_text
        if trailing is not None:
            edges += 1
            title = " ".join(line.text.split()[:-1])
            if re.search(r"[A-Za-z]{2}", title):
                complete += 1
        elif standalone is not None:
            edges += 1
            if previous_text:
                complete += 1
        previous_text = has_text
    return text, edges, complete


def _stream_has_entries(lines: list[Line]) -> bool:
    """True when a column stream holds complete ToC entries.

    A real column pairs almost every number with title text on the same line or
    the line above, aligns those numbers on one right margin, and has a number
    for most title lines. A stream that is mostly numbers, scatters its
    numbers, or is a pile of wrapped title fragments with a right-margin number
    column is not a second column.
    """
    text, edges, complete = _stream_entry_counts(lines)
    aligned = any(
        len(cluster) >= _COLUMN_MIN_CLUSTER
        for cluster in _cluster_by_right_edge(
            [
                (0, line.right)
                for line in lines
                if _trailing_page_number(line) is not None
                or _standalone_number(line.text) is not None
            ]
        )
    )
    return (
        text >= 2
        and edges >= 2
        and aligned
        and edges >= 0.5 * text
        and complete >= 0.8 * edges
    )


def _stream_lines(spans: list[Span]) -> list[Line]:
    """Merge one column's spans into lines in reading order."""
    lines = [_line_from_group(group) for group in _group_spans_by_line(spans)]
    lines = [line for line in lines if line.text]
    lines.sort(key=lambda line: (line.top, line.left))
    return lines


def _split_two_column_page(spans: list[Span]) -> _ColumnSplit | None:
    """Split one ToC page into two ordered column streams, or return None.

    A split needs a vertical whitespace river in the middle band or two
    separated right-aligned number clusters. Both halves must carry titles and
    page numbers, and no left-column text may reach into the right column's
    left margin, so a single-column page whose right half is only the number
    column is never split.
    """
    content = [span for span in spans if span.text.strip()]
    if len(content) < 8:
        return None
    groups = _group_spans_by_line(content)
    if len(groups) < _COLUMN_MIN_LINES:
        return None
    width = max(span.left + span.width for span in content)
    centers = _number_column_centers(groups)
    candidates = [
        x
        for x in (_river_x(groups, width), _bimodal_split_x(groups, centers, width))
        if x is not None
    ]
    seen: set[float] = set()
    for x in candidates:
        key = round(x, 1)
        if key in seen:
            continue
        seen.add(key)
        left = [span for span in content if span.left + span.width / 2 <= x]
        right = [span for span in content if span.left + span.width / 2 > x]
        if not left or not right:
            continue
        left_max = max(span.left + span.width for span in left)
        right_min = min(span.left for span in right)
        if right_min < left_max - 0.05 * width:
            continue
        if not _stream_has_entries(_stream_lines(left)):
            continue
        if not _stream_has_entries(_stream_lines(right)):
            continue
        return _ColumnSplit(x=x, left=left, right=right)
    return None


def _column_splits(spans: list[Span], pages: Sequence[int]) -> dict[int, _ColumnSplit]:
    """Detect two-column ToC pages among *pages* from span geometry."""
    wanted = set(pages)
    by_page: dict[int, list[Span]] = {}
    for span in spans:
        if span.page in wanted:
            by_page.setdefault(span.page, []).append(span)
    splits: dict[int, _ColumnSplit] = {}
    for page, page_spans in by_page.items():
        split = _split_two_column_page(page_spans)
        if split is not None:
            splits[page] = split
    return splits


def _token_coverage(original: str, assembled: str) -> float:
    """Share of the original word tokens retained in the assembled text."""
    wanted = Counter(re.findall(r"\w+", original.lower()))
    kept = Counter(re.findall(r"\w+", assembled.lower()))
    total = sum(wanted.values())
    if not total:
        return 1.0
    return sum(min(count, kept[token]) for token, count in wanted.items()) / total


def _column_page_streams(
    page_texts: list[str], splits: dict[int, _ColumnSplit]
) -> dict[int, list[str]]:
    """Return the two ordered text streams of every split ToC page.

    A stream pair is kept only when the spans retain most of the page's word
    tokens, so a page where ``pdftohtml`` dropped hidden text keeps its
    original interleaved text instead of losing entries.
    """
    streams: dict[int, list[str]] = {}
    for page, split in splits.items():
        if not 1 <= page <= len(page_texts):
            continue
        left = _stream_lines(split.left)
        right = _stream_lines(split.right)
        assembled = "\n".join(line.text for line in [*left, *right])
        if _token_coverage(page_texts[page - 1], assembled) < 0.8:
            continue
        streams[page] = [
            "\n".join(line.text for line in left),
            "\n".join(line.text for line in right),
        ]
    return streams


def _sequence_stats(
    group: Sequence[tuple[Any, ...]],
) -> tuple[int, float, int, int, int]:
    """Return size, monotonic ratio, first, last and distinct count."""
    values = [int(item[0]) for item in group]
    pairs = list(zip(values, values[1:], strict=False))
    ratio = (
        sum(1 for left, right in pairs if right >= left) / len(pairs) if pairs else 0.0
    )
    return (
        len(values),
        ratio,
        values[0],
        values[-1],
        len(set(values)),
    )


def _lis_indices(
    values: Sequence[int], kinds: Sequence[str] | None = None
) -> list[int]:
    """Indices of one longest weakly increasing subsequence.

    With *kinds* ("roman" or "arabic" per value) one roman-to-arabic reset is
    allowed, so front matter numbered i, ii, iii can hand over to 1, 2, 3.
    Ties keep the earliest indices so the result is deterministic.
    """
    count = len(values)
    if count == 0:
        return []
    if kinds is not None and len(kinds) != count:
        kinds = None
    # dp0/dp1: best length ending at i without / with the reset consumed.
    dp0 = [1] * count
    dp1 = [1] * count
    prev0 = [-1] * count
    prev1 = [-1] * count
    reset_edge = [False] * count
    best_len, best_end, best_state = 1, 0, 0
    for index in range(count):
        for earlier in range(index):
            if values[earlier] <= values[index]:
                if dp0[earlier] + 1 > dp0[index]:
                    dp0[index] = dp0[earlier] + 1
                    prev0[index] = earlier
                if dp1[earlier] + 1 > dp1[index]:
                    dp1[index] = dp1[earlier] + 1
                    prev1[index] = earlier
                    reset_edge[index] = False
            reset = (
                kinds is not None
                and kinds[earlier] == "roman"
                and kinds[index] == "arabic"
            )
            if reset and dp0[earlier] + 1 > dp1[index]:
                dp1[index] = dp0[earlier] + 1
                prev1[index] = earlier
                reset_edge[index] = True
        if dp0[index] > best_len:
            best_len, best_end, best_state = dp0[index], index, 0
        if dp1[index] > best_len:
            best_len, best_end, best_state = dp1[index], index, 1
    indices: list[int] = []
    index, state = best_end, best_state
    while index != -1:
        indices.append(index)
        if state == 0:
            index = prev0[index]
        else:
            used_reset = reset_edge[index]
            index = prev1[index]
            state = 0 if used_reset else 1
    return list(reversed(indices))


def _lis_coverage(
    values: Sequence[int], kinds: Sequence[str] | None = None
) -> tuple[int, float]:
    """Return the LIS length and its coverage of *values*."""
    if not values:
        return 0, 0.0
    indices = _lis_indices(values, kinds)
    return len(indices), len(indices) / len(values)


def _ordinal_run(lines: list[Line]) -> int:
    """Longest increasing run of ordinal-prefixed lines.

    It counts chapter-style labels (``CHAPTER II``) and numbered lines
    (``1.``, ``2.``) alike. Callers combine it with a ``Contents`` header, so
    a numbered body list alone does not qualify.
    """
    values: list[int] = []
    for line in lines:
        match = _ORDINAL_LINE.match(line.text.strip())
        if match is None:
            continue
        value = _page_value(match.group(2))
        if value is not None:
            values.append(value)
    best = 0
    run = 0
    previous: int | None = None
    for value in values:
        if previous is not None and value >= previous:
            run += 1
        else:
            run = 1
        best = max(best, run)
        previous = value
    return best


def _page_number_summary(
    lines: list[Line], total_pages: int | None = None
) -> _GeometricSignal | None:
    """Summarize the strongest right-margin number sequence on one page."""
    content = [line for line in lines if line.text.strip()]
    if not content:
        return None
    headers = [line.text for line in content[:2]]
    contents = any(_fuzzy_contents_header(text) for text in headers)
    list_header = next(
        (hit for text in headers if (hit := _non_toc_list_header(text))), None
    )
    numbers: list[tuple[int, float, str]] = []
    for line in content:
        parsed = _trailing_page_number(line)
        if parsed is None:
            continue
        if total_pages is not None and parsed[1] > total_pages + 50:
            continue
        kind = "roman" if _ROMAN.fullmatch(parsed[0]) else "arabic"
        numbers.append((parsed[1], line.right, kind))
    if len(numbers) < 3:
        return None
    best: _GeometricSignal | None = None
    strong_columns: list[float] = []
    ordinals = _ordinal_run(content)
    for group in _cluster_by_right_edge(numbers):
        size, ratio, first, last, distinct = _sequence_stats(group)
        if size < 3:
            continue
        column = sum(item[1] for item in group) / size
        lis, coverage = _lis_coverage(
            [int(item[0]) for item in group], [str(item[2]) for item in group]
        )
        if size >= 4 and coverage >= 0.5:
            strong_columns.append(column)
        candidate = _GeometricSignal(
            column=column,
            size=size,
            ratio=ratio,
            first=first,
            last=last,
            distinct=distinct,
            span=last - first,
            contents=contents,
            ordinals=ordinals,
            list_header=list_header,
            coverage=coverage,
            lis=lis,
        )
        if best is None or (size, coverage, candidate.span) > (
            best.size,
            best.coverage,
            best.span,
        ):
            best = candidate
    if best is None:
        return None
    if len(strong_columns) >= 2 and max(strong_columns) - min(strong_columns) > 20:
        # Two competing number columns indicate a two-column ToC that the
        # line grouping would interleave. Skip it instead of emitting noise.
        return None
    return best


def _geometric_page_signal(
    lines: list[Line], total_pages: int | None = None
) -> _GeometricSignal | None:
    """Score one page's right-margin number sequence and structural anchors."""
    best = _page_number_summary(lines, total_pages)
    if best is None:
        return None
    if best.list_header is not None and not best.contents:
        return None
    strong = (
        best.size >= _MIN_SEQUENCE
        and best.coverage >= _MIN_MONOTONIC
        and best.lis >= 4
        and best.distinct >= 4
        and best.span >= 5
    )
    anchored = (
        best.contents and best.size >= 3 and best.coverage >= 0.7 and best.distinct >= 3
    )
    ordinal = best.contents and best.ordinals >= 4
    if not (strong or anchored or ordinal):
        return None
    return best


def _continues_sequence(
    signal: _GeometricSignal | None, last: int, column: float
) -> bool:
    """True when a page's numbers continue the previous ToC page."""
    if signal is None:
        return False
    if signal.contents:
        return True
    if abs(signal.column - column) > 12:
        return False
    return signal.first >= last - 3 and signal.coverage >= 0.6


def _detect_geometric_toc(
    spans: list[Span], window: int, total_pages: int
) -> tuple[list[int], list[TocEntry], dict[int, float]]:
    """Detect and parse a printed ToC from span geometry.

    Returns the 1-based ToC pages, the parsed entries and the number column
    chosen for each page. The page sequence must be monotonic along a common
    right margin, and non-ToC front-matter lists are rejected.
    """
    lines_by_page = _merge_geometric_lines(spans)
    limit = min(window, max(lines_by_page, default=0))
    summaries: dict[int, _GeometricSignal] = {}
    signals: dict[int, _GeometricSignal] = {}
    for page in range(1, limit + 1):
        if page not in lines_by_page:
            continue
        summary = _page_number_summary(lines_by_page[page], total_pages)
        if summary is None:
            continue
        summaries[page] = summary
        signal = _geometric_page_signal(lines_by_page[page], total_pages)
        if signal is not None:
            signals[page] = signal
    qualifying = sorted(signals)
    if not qualifying:
        return [], [], {}
    runs: list[list[int]] = []
    for page in qualifying:
        if runs and page - runs[-1][-1] == 1:
            previous = signals[runs[-1][-1]]
            if _continues_sequence(signals[page], previous.last, previous.column):
                runs[-1].append(page)
                continue
        runs.append([page])

    def run_score(run: list[int]) -> float:
        return sum(signals[page].size + signals[page].span for page in run) + 2.0 * len(
            run
        )

    best = max(runs, key=lambda run: (run_score(run), -run[0]))
    pages = list(range(best[0], best[-1] + 1))
    columns = {page: signals[page].column for page in best if page in signals}
    last_signal = signals[best[-1]]
    last = last_signal.last
    column = last_signal.column
    misses = 0
    page = pages[-1] + 1
    while page <= limit and misses < 2:
        summary = summaries.get(page)
        if (
            summary is not None
            and (summary.list_header is None or summary.contents)
            and summary.size >= 2
            and _continues_sequence(summary, last, column)
        ):
            pages.append(page)
            columns[page] = summary.column
            last = max(last, summary.last)
            misses = 0
        else:
            misses += 1
        page += 1

    entries: list[TocEntry] = []
    for page in pages:
        entries.extend(
            _geometric_page_entries(lines_by_page.get(page, []), columns.get(page, 0.0))
        )
    if not entries:
        return [], [], {}
    leveled = _assign_levels(entries)
    if len({entry.level for entry in leveled}) > 3 and not any(
        entry.global_level for entry in leveled
    ):
        # OCR shifts the left edge of every line independently. More than
        # three indent clusters is jitter, not hierarchy, so keep only the
        # explicit numbering prefix.
        for entry in leveled:
            depth = _prefix_depth(entry.title)
            entry.level = depth if depth is not None else 1
            entry.level_source = "prefix" if depth is not None else "indent"
    return pages, leveled, columns


def _split_geometric_line(
    text: str,
) -> tuple[str, str, str | None] | None:
    """Split a line into title, page token and optional range end."""
    split = _split_entry_line(text, allow_ranges=True)
    if split is not None:
        return split[0], split[1], split[4]
    parts = text.rstrip().split()
    if len(parts) < 2:
        return None
    token = parts[-1].strip(".,;:()[]")
    if not _valid_page_token(token) or _page_value(token) is None:
        return None
    return " ".join(parts[:-1]), token, None


_TOC_COLUMN_WORDS = frozenset(
    {
        "chapter",
        "chap",
        "part",
        "section",
        "article",
        "subject",
        "page",
        "pages",
        "contents",
        "index",
        "title",
    }
)


def _toc_column_header(text: str) -> bool:
    """True for a bare column header such as ``CHAPTER PAGE``."""
    tokens = _normalize_title(text).split()
    return bool(tokens) and all(token in _TOC_COLUMN_WORDS for token in tokens)


def _aligned_value(text: str) -> tuple[int, str] | None:
    """Return the trailing page value and kind of an aligned line, if any."""
    split = _split_geometric_line(text)
    token = split[1] if split is not None else _standalone_number(text)
    if token is None:
        return None
    value = _page_value(token)
    if value is None:
        return None
    return value, ("roman" if _ROMAN.fullmatch(token) else "arabic")


def _geometric_page_entries(lines: list[Line], column: float) -> list[TocEntry]:
    """Group wrapped lines into entries and read their page numbers."""
    content = [line for line in lines if line.text.strip()]
    if not content:
        return []
    # Mask number-column outliers: a single OCR misread must not invalidate
    # the sequence or poison the page mapping of its neighbours.
    aligned_values: list[tuple[int, int, str]] = []
    if column > 0:
        for index, line in enumerate(content):
            if abs(line.right - column) <= _NUMBER_COLUMN_TOLERANCE * 1.5:
                parsed = _aligned_value(line.text.strip())
                if parsed is not None:
                    aligned_values.append((index, parsed[0], parsed[1]))
    keep: set[int] = set()
    if aligned_values:
        lis = _lis_indices(
            [value for _, value, _ in aligned_values],
            [kind for _, _, kind in aligned_values],
        )
        keep = {aligned_values[index][0] for index in lis}
    outlier_indices = {index for index, _, _ in aligned_values} - keep
    gaps = [
        later.top - earlier.top
        for earlier, later in zip(content, content[1:], strict=False)
        if later.top > earlier.top
    ]
    gaps = sorted(gaps)
    median_gap = gaps[len(gaps) // 2] if gaps else 0.0
    gap_limit = max(median_gap * 1.7, 8.0)
    entries: list[TocEntry] = []
    pending: list[tuple[str, float]] = []
    previous_top: float | None = None
    closed_indent: float | None = None
    for index, line in enumerate(content):
        text = line.text.strip()
        if _fuzzy_contents_header(text) or _toc_column_header(text):
            continue
        aligned = (
            column > 0 and abs(line.right - column) <= _NUMBER_COLUMN_TOLERANCE * 1.5
        )
        if index in outlier_indices:
            pending = []
            previous_top = line.top
            continue
        if aligned:
            split = _split_geometric_line(text)
            if split is None:
                standalone = _standalone_number(text)
                if standalone is not None:
                    split = ("", standalone, None)
            if split is not None:
                title, printed, printed_end = split
                full = _clean_title(
                    " ".join([part for part, _ in pending] + ([title] if title else []))
                )
                if full and _looks_like_title(full):
                    indent = pending[0][1] if pending else line.left
                    entries.append(
                        TocEntry(
                            title=full,
                            printed=printed,
                            printed_end=printed_end,
                            level=1,
                            indent=round(indent),
                            x0=indent,
                            font_size=line.size,
                        )
                    )
                    closed_indent = indent
                pending = []
                previous_top = line.top
                continue
        if _is_toc_noise(text):
            previous_top = line.top
            continue
        if not _looks_like_title(text):
            previous_top = line.top
            continue
        if not pending and closed_indent is not None:
            if line.left > closed_indent + 2:
                # Indented lines after a closed entry describe it. They are not
                # the start of the next entry.
                previous_top = line.top
                continue
            closed_indent = None
        if pending and previous_top is not None:
            # A line back at the entry's own left edge starts a new entry,
            # while wrapped lines keep the hanging indent. A wide vertical gap
            # is a boundary regardless of indentation. Drop the unfinished
            # title instead of gluing two entries together.
            gap = line.top - previous_top
            same_indent = line.left <= pending[0][1] + 2
            if gap > gap_limit or (same_indent and gap >= 0.8 * median_gap):
                pending = []
        pending.append((text, line.left))
        previous_top = line.top
    return entries


def _number_column(lines: list[str], allow_ranges: bool = True) -> int:
    """Return the dominant right edge of the page numbers in *lines*."""
    page_ranges = allow_ranges and not _merged_column_page(lines)
    ends = [
        split[2]
        for line in lines
        if (split := _split_entry_line(line, page_ranges)) is not None
    ]
    if len(ends) < 3:
        return 0
    return Counter(round(end / 2) * 2 for end in ends).most_common(1)[0][0]


def _has_wide_gap(separator: str) -> bool:
    """True when a title and its number are separated by several columns."""
    cleaned = separator
    for char in (".", "·", "…"):
        cleaned = cleaned.replace(char, " ")
    return len(cleaned.expandtabs(4)) >= 3


def _clean_title(text: str) -> str:
    """Normalize a title fragment gathered from one or more lines."""
    text = _DOT_RUN.sub(" ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" .-–—")


def _prefixes_consistent(depths: list[int | None]) -> bool:
    """True when the numbering prefixes form complete 1..n levels.

    A handful of unrelated numbers at line starts (years, counts) never
    produces every level from 1 to the maximum, so it is not trusted.
    """
    values = [depth for depth in depths if depth is not None]
    if len(values) < 3 or max(values) < 2:
        return False
    return set(values) == set(range(1, max(values) + 1))


def _assign_levels(
    entries: list[TocEntry], max_depth: int | None = None
) -> list[TocEntry]:
    """Assign nesting levels from numbering prefixes and indentation.

    Consistent numbering prefixes win because they encode the hierarchy
    directly, otherwise the indentation clusters are used. A global pass
    then maps signature classes to one depth across the whole ToC and
    repairs the sequence with tree invariants, keeping the local result
    when it finds no global skeleton.
    """
    indents = sorted({entry.indent for entry in entries})
    clusters: list[list[int]] = []
    for indent in indents:
        # Compare with the cluster start, not the previous value: chaining on
        # every adjacent pair would merge a whole 3..12 range into one level.
        if clusters and indent - clusters[-1][0] <= 2:
            clusters[-1].append(indent)
        else:
            clusters.append([indent])
    mapping = {
        indent: index + 1
        for index, cluster in enumerate(clusters)
        for indent in cluster
    }
    signals = [
        EntrySignals(
            title=entry.title,
            x=entry.x0,
            size=entry.font_size,
            indent=entry.indent,
            level=entry.level,
        )
        for entry in entries
    ]
    depths = [_prefix_depth(entry.title) for entry in entries]
    consistent = _prefixes_consistent(depths)
    max_prefix = max((depth for depth in depths if depth is not None), default=0)
    seen: set[tuple[str, str, str | None]] = set()
    result: list[TocEntry] = []
    for entry, depth in zip(entries, depths, strict=False):
        key = (_normalize_title(entry.title), entry.printed, entry.printed_end)
        if key in seen:
            continue
        seen.add(key)
        indent_level = mapping.get(entry.indent, 1)
        label = _label_level(entry.title)
        if label is not None:
            entry.level = label
            entry.level_source = "prefix"
        elif consistent and depth is not None:
            entry.level = depth
            entry.level_source = "prefix"
        elif consistent:
            entry.level = min(indent_level, max_prefix + 1)
            entry.level_source = "indent"
        else:
            entry.level = indent_level
            entry.level_source = "indent"
        result.append(entry)
    signals = [
        EntrySignals(
            title=entry.title,
            x=entry.x0,
            size=entry.font_size,
            indent=entry.indent,
            level=entry.level,
        )
        for entry in result
    ]
    global_levels = assign_global_levels(signals, max_depth=max_depth)
    if global_levels is not None:
        for entry, level in zip(result, global_levels, strict=False):
            entry.level = max(1, level)
            entry.global_level = True
    return result


def _line_metric(
    metrics: dict[int, list[tuple[str, float, float]]] | None,
    page: int,
    text: str,
) -> tuple[float | None, float | None]:
    """Look up the span left edge and size of a pdftotext line.

    Exact normalized text wins. Otherwise the longest shared prefix with a
    merged span line is used, because pdftotext and pdftohtml disagree on
    hyphenation and word spacing.
    """
    if not metrics:
        return None, None
    lines = metrics.get(page)
    if not lines:
        return None, None
    wanted = _normalize_title(text)
    if not wanted:
        return None, None
    best: tuple[int, float, float] | None = None
    for key, left, size in lines:
        if key == wanted:
            return left, size
        if key.startswith(wanted) or wanted.startswith(key):
            overlap = min(len(key), len(wanted))
            if overlap > 3 and (best is None or overlap > best[0]):
                best = (overlap, left, size)
    if best is None:
        return None, None
    return best[1], best[2]


def _toc_line_metrics(
    spans: list[Span],
    toc_pages: Sequence[int],
    splits: dict[int, _ColumnSplit] | None = None,
) -> dict[int, list[tuple[str, float, float]]]:
    """Index merged span lines on the ToC pages by normalized text.

    On split pages each column is indexed separately so a merged line from the
    interleaved layout does not shadow the per-column text.
    """
    pages = set(toc_pages)
    by_page: dict[int, list[Span]] = {}
    for span in spans:
        if span.page in pages:
            by_page.setdefault(span.page, []).append(span)
    metrics: dict[int, list[tuple[str, float, float]]] = {}
    for page, page_spans in by_page.items():
        split = (splits or {}).get(page)
        if split is not None:
            lines = [*_stream_lines(split.left), *_stream_lines(split.right)]
        else:
            lines = _merge_lines(page_spans)
        for line in lines:
            key = _normalize_title(line.text)
            if key:
                metrics.setdefault(page, []).append((key, line.left, line.size))
    return metrics


@dataclass
class _PendingTitle:
    """Unfinished ToC title state carried between lines and pages."""

    parts: list[str]
    indent: int = 0
    x0: float | None = None
    size: float | None = None

    def clear(self) -> None:
        self.parts = []
        self.x0 = None
        self.size = None


def _parse_toc_stream(
    text: str,
    toc_page: int,
    allow_ranges: bool,
    line_metrics: dict[int, list[tuple[str, float, float]]] | None,
    pending: _PendingTitle,
) -> list[TocEntry]:
    """Parse one text stream of a ToC page into entries.

    *pending* carries an unfinished title across lines and pages. Split
    columns get a fresh state so the left column's tail cannot glue to the
    right column's first entry.
    """
    entries: list[TocEntry] = []

    page_lines = text.expandtabs(4).splitlines()
    page_ranges = allow_ranges and not _merged_column_page(page_lines)
    column = _number_column(page_lines, page_ranges)
    for raw in page_lines:
        if not raw.strip():
            continue
        stripped = raw.strip()
        indent = len(raw) - len(raw.lstrip())
        x0, size = _line_metric(line_metrics, toc_page, stripped)
        entry_x0 = pending.x0 if pending.parts else x0
        entry_size = pending.size if pending.parts else size

        standalone_range = _standalone_range(stripped) if page_ranges else None
        if standalone_range is not None:
            if pending.parts and _plausible_range_title(" ".join(pending.parts)):
                range_start, range_end = standalone_range
                entries.append(
                    TocEntry(
                        title=_clean_title(" ".join(pending.parts)),
                        printed=range_start,
                        printed_end=range_end,
                        level=1,
                        indent=pending.indent,
                        x0=entry_x0,
                        font_size=entry_size,
                    )
                )
                pending.clear()
            continue

        standalone = _standalone_number(stripped)
        if standalone is not None:
            if pending.parts:
                entries.append(
                    TocEntry(
                        title=_clean_title(" ".join(pending.parts)),
                        printed=standalone,
                        level=1,
                        indent=pending.indent,
                        x0=entry_x0,
                        font_size=entry_size,
                    )
                )
                pending.clear()
            continue

        split = _split_entry_line(raw, page_ranges)
        if split is not None:
            title, page, end, separator, page_end = split
            if _is_toc_noise(title):
                continue
            has_dots = bool(_DOT_RUN.search(separator))
            aligned = bool(column) and abs(end - column) <= 3
            wordy = len(title.split()) >= 2 and not _is_structural_label(title)
            if not (has_dots or aligned or _has_wide_gap(separator) or wordy):
                if _looks_like_title(stripped):
                    if not pending.parts:
                        pending.indent = indent
                        pending.x0, pending.size = x0, size
                    pending.parts.append(stripped)
                continue
            full = _clean_title(" ".join([*pending.parts, title]))
            if full:
                entries.append(
                    TocEntry(
                        title=full,
                        printed=page,
                        printed_end=page_end,
                        level=1,
                        indent=pending.indent if pending.parts else indent,
                        x0=entry_x0,
                        font_size=entry_size,
                    )
                )
            pending.clear()
            continue

        if _is_toc_noise(stripped):
            continue
        if _looks_like_title(stripped):
            if not pending.parts:
                pending.indent = indent
                pending.x0, pending.size = x0, size
            pending.parts.append(stripped)
    return entries


def parse_toc_entries(
    page_texts: list[str],
    toc_pages: list[int],
    allow_ranges: bool = False,
    line_metrics: dict[int, list[tuple[str, float, float]]] | None = None,
    max_depth: int | None = None,
    page_streams: dict[int, list[str]] | None = None,
) -> list[TocEntry]:
    """Parse printed ToC entries from *toc_pages* (1-based page numbers).

    *allow_ranges* enables page ranges such as ``1-33``. It is off by default
    because a two-column ToC can merge two entries into one line, where the
    range is ambiguous. The scanned-book path enables it when typography is
    degenerate. *line_metrics* carries span left edges and sizes so the global
    hierarchy pass can cluster real x positions instead of space counts.
    *page_streams* replaces the text of a page with several ordered streams,
    one per layout column, and each stream is parsed with fresh state.
    """
    entries: list[TocEntry] = []
    streams_by_page = page_streams or {}
    pending = _PendingTitle([])
    for toc_page in toc_pages:
        if not 1 <= toc_page <= len(page_texts):
            continue
        streams = streams_by_page.get(toc_page)
        if streams:
            for text in streams:
                entries.extend(
                    _parse_toc_stream(
                        text, toc_page, allow_ranges, line_metrics, _PendingTitle([])
                    )
                )
        else:
            entries.extend(
                _parse_toc_stream(
                    page_texts[toc_page - 1],
                    toc_page,
                    allow_ranges,
                    line_metrics,
                    pending,
                )
            )
    return _assign_levels(entries, max_depth=max_depth)


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


def _combined_level(
    entry: TocEntry,
    heading: Heading,
    max_depth: int,
    indent_levels: set[int],
) -> tuple[int, str]:
    """Pick the output level and record which signal won.

    A global hierarchy level is authoritative when the ToC had a skeleton. A
    numbering prefix is explicit in the printed ToC, so it wins next.
    Indentation wins when it already produces a hierarchy (more than one
    distinct level). Otherwise the heading's font-size tier is the only
    structural signal left. The result is clamped to max_depth.
    """
    if entry.global_level:
        level, source = entry.level, "toc-global"
    elif entry.level_source == "prefix":
        level, source = entry.level, "toc-prefix"
    elif len(indent_levels) > 1:
        level, source = entry.level, "toc-indent"
    elif heading.level > 0:
        level, source = heading.level, "heading-tier"
    else:
        level, source = entry.level, "toc-indent"
    return max(1, min(level, max_depth)), source


def _page_candidates(
    physical: int | None, total: int, headings_by_page: dict[int, list[int]]
) -> Iterable[int]:
    """Return heading indices that can pass the page-distance filter."""
    if physical is None:
        return range(total)
    return sorted(
        index
        for page in range(physical - 8, physical + 9)
        for index in headings_by_page.get(page, ())
    )


def _block_token_sets(text: str, width: int = 3) -> list[frozenset[str]]:
    """Return normalized token sets for every 1..width line window."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    blocks: list[frozenset[str]] = []
    for start in range(len(lines)):
        for span in range(1, width + 1):
            if start + span > len(lines):
                break
            joined = _normalize_title(" ".join(lines[start : start + span]))
            blocks.append(frozenset(joined.split()))
    return blocks


def _snap_page_scores(
    page_texts: list[str],
    tokens: frozenset[str],
    pages: range,
    block_cache: dict[int, list[frozenset[str]]],
) -> dict[int, float]:
    """Score every page in *pages* by weighted token containment per line window.

    Tokens that appear on many pages of the window (running headers, common
    words) carry less weight than rare ones.
    """
    for page in pages:
        if page not in block_cache:
            block_cache[page] = _block_token_sets(page_texts[page - 1])
    document_frequency: Counter[str] = Counter()
    for page in pages:
        seen: set[str] = set()
        for block in block_cache[page]:
            seen |= block
        for token in seen:
            document_frequency[token] += 1
    weights = {
        token: math.log((len(pages) + 1) / (document_frequency.get(token, 0) + 1))
        + 0.25
        for token in tokens
    }
    total = sum(weights.values())
    scores: dict[int, float] = {}
    for page in pages:
        best = 0.0
        for block in block_cache[page]:
            hit = sum(weight for token, weight in weights.items() if token in block)
            best = max(best, hit / total if total else 0.0)
        scores[page] = best
    return scores


def _entry_centers(
    entry: TocEntry,
    labels: dict[int, str],
    segments: list[PageSegment],
    label_index: tuple[dict[str, int], dict[str, set[int]]],
    total_pages: int,
) -> list[tuple[int, str]]:
    """Return candidate physical pages for an entry, with their mapping source.

    The page-label mapping comes first because it is authoritative in
    born-digital PDFs. The header or footer segment mapping is added as a
    second opinion: scanned books often carry stale or overlapping page labels
    while the printed numbers in the margins stay consistent.
    """
    centers: list[tuple[int, str]] = []
    for mapping_labels, mapping_segments, index in (
        (labels, segments, label_index),
        ({}, segments, None),
    ):
        page, source = map_printed_page(
            entry.printed, mapping_labels, mapping_segments, index
        )
        if (
            page is not None
            and 1 <= page <= total_pages
            and all(page != other for other, _ in centers)
        ):
            centers.append((page, source))
    return centers


def snap_entries_to_lines(
    entries: list[TocEntry],
    page_texts: list[str],
    labels: dict[int, str],
    segments: list[PageSegment],
    total_pages: int,
    max_depth: int,
    window: int = 10,
    threshold: float = 0.3,
) -> list[dict[str, Any]]:
    """Snap parsed ToC entries to body text lines near their mapped pages.

    For each entry the mapped page is only a hint. Every page within *window*
    of a candidate mapping is scored by how many of the entry's significant
    tokens appear together in one line or a short run of lines. The entry is
    kept only when the best score reaches *threshold*, and its page becomes
    the page of that line. A wrong page is worse than a missing entry, so
    everything below the threshold is dropped.

    Returns records in the same shape as :func:`reconcile_entries`.
    """
    label_index = _build_label_index(labels)
    block_cache: dict[int, list[frozenset[str]]] = {}
    records: list[dict[str, Any]] = []
    for entry in entries:
        centers = _entry_centers(entry, labels, segments, label_index, total_pages)
        if not centers:
            continue
        tokens = _significant_tokens(entry.title)
        if not tokens:
            continue
        first = max(1, min(page for page, _ in centers) - window)
        last = min(total_pages, max(page for page, _ in centers) + window)
        scores = _snap_page_scores(
            page_texts, tokens, range(first, last + 1), block_cache
        )
        distances = {
            page: min(abs(page - center) for center, _ in centers) for page in scores
        }
        page = max(scores, key=lambda item: (scores[item], -distances[item], -item))
        score = scores[page]
        if score < threshold:
            continue
        nearest, mapping = min(centers, key=lambda item: (abs(item[0] - page), item[0]))
        distance = abs(nearest - page)
        if distance == 0:
            page_score = 1.0
        elif distance == 1:
            page_score = 0.85
        elif distance <= 3:
            page_score = 0.7
        else:
            page_score = 0.5
        level = max(1, min(entry.level, max_depth))
        if entry.global_level:
            level_source = "toc-global"
        elif entry.level_source == "prefix":
            level_source = "toc-prefix"
        else:
            level_source = "toc-indent"
        records.append(
            {
                "title": entry.title,
                "pageNumber": page,
                "level": level,
                # Provisional only: the calibration pass below replaces it
                # with the tier value.
                "confidence": round(score * page_score, 4),
                "evidence": {
                    "printedPage": entry.printed,
                    "printedPageEnd": entry.printed_end,
                    "pageMapping": mapping,
                    "headingPage": page,
                    "pageDistance": distance,
                    "titleSimilarity": round(score, 4),
                    "tocLevel": entry.level,
                    "headingLevel": None,
                    "levelSource": level_source,
                },
            }
        )
    deduped = _dedupe_records(records)
    _apply_record_provenance(deduped, page_texts, degenerate=True, max_depth=max_depth)
    return deduped


def reconcile_entries(
    entries: list[TocEntry],
    headings: list[Heading],
    labels: dict[int, str],
    segments: list[PageSegment],
    total_pages: int,
    max_depth: int,
    pre_drops: Counter[str] | None = None,
) -> list[dict[str, Any]]:
    """Match parsed ToC entries against heading candidates.

    Each entry keeps the best heading match. The provisional confidence comes
    from the ``reconciled_mapped`` provenance tier, bucketed by whether the
    printed page mapped and by title similarity. Page proximity only breaks
    ties between candidates. The provenance pass that follows upgrades a
    record to ``reconciled_confirmed`` when its title is found on the mapped
    page. Level agreement no longer contributes to confidence.
    """
    indent_levels = {entry.level for entry in entries if entry.level_source == "indent"}
    label_index = _build_label_index(labels)
    entry_features = [_title_features(entry.title) for entry in entries]
    heading_features = [_title_features(heading.title) for heading in headings]
    headings_by_page: dict[int, list[int]] = {}
    for index, heading in enumerate(headings):
        headings_by_page.setdefault(heading.page, []).append(index)
    records: list[dict[str, Any]] = []
    for entry, entry_feature in zip(entries, entry_features, strict=False):
        physical, mapping = map_printed_page(
            entry.printed, labels, segments, label_index
        )
        if physical is not None and not 1 <= physical <= total_pages:
            physical, mapping = None, "none"
        candidates = _page_candidates(physical, len(headings), headings_by_page)
        best: Heading | None = None
        best_confidence = 0.0
        best_similarity = 0.0
        best_distance: int | None = None
        for index in candidates:
            heading = headings[index]
            similarity = _feature_similarity(entry_feature, heading_features[index])
            if similarity < 0.2:
                continue
            if physical is not None:
                distance = abs(heading.page - physical)
                if distance > 8:
                    continue
            else:
                distance = None
            provisional = confidence.confidence_for(
                confidence.RECONCILED_MAPPED,
                confidence.reconciled_bucket(False, physical is not None, similarity),
            )
            closer = distance is not None and (
                best_distance is None or distance < best_distance
            )
            if provisional > best_confidence or (
                provisional == best_confidence and closer
            ):
                best = heading
                best_confidence = provisional
                best_similarity = similarity
                best_distance = distance
        if best is None:
            continue
        level, level_source = _combined_level(entry, best, max_depth, indent_levels)
        records.append(
            {
                "title": entry.title,
                "pageNumber": physical if physical is not None else best.page,
                "level": level,
                "confidence": round(best_confidence, 4),
                "evidence": {
                    "printedPage": entry.printed,
                    "printedPageEnd": entry.printed_end,
                    "pageMapping": mapping,
                    "headingPage": best.page,
                    "pageDistance": best_distance,
                    "titleSimilarity": round(best_similarity, 4),
                    "tocLevel": entry.level,
                    "headingLevel": best.level,
                    "levelSource": level_source,
                },
            }
        )
    deduped = _dedupe_records(records)
    if pre_drops is not None:
        pre_drops["reconcile_no_heading_match"] += len(entries) - len(records)
        pre_drops["reconcile_deduped"] += len(records) - len(deduped)
    return deduped


def _record_origin(record: dict[str, Any]) -> str:
    """Classify a reconciled record by where its page evidence came from.

    ``toc_matched`` is a printed ToC entry whose printed page mapped to a
    physical page, ``toc_unmatched`` is a printed ToC entry that only survived
    through a heading match because its page did not map, ``heading_only`` is a
    record produced from typographic headings alone, and ``subtree`` is a body
    sub-heading induced beneath a printed-ToC parent.
    """
    mapping = (record.get("evidence") or {}).get("pageMapping")
    if mapping == "subtree-induction":
        return "subtree"
    if mapping == "heading-only":
        return "heading_only"
    if mapping in ("page-labels", "printed-numbers"):
        return "toc_matched"
    return "toc_unmatched"


_RECOVERY_CONFIDENCE = 0.8
# The corroboration floor is two significant tokens at containment 0.8. For
# batch precision, recovery requires three tokens fully contained in one line
# or a two-line window.
_RECOVERY_CONTAINMENT = 1.0
_RECOVERY_MIN_TOKENS = 3
_RECOVERY_DUPLICATE_SIMILARITY = 0.9
_INTERIOR_NUMBER = re.compile(r"\d{2,}")
_SECTION_NUMBER = re.compile(r"\b\d+(?:\.\d+)+\b")
_CAPTION_LABEL = re.compile(
    r"^(table|figure|fig\.|example|listing|algorithm|exercise|problem|box|"
    r"theorem|lemma|corollary|definition|equation|eq\.)\b",
    re.IGNORECASE,
)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_DATEISH = re.compile(r"\d{1,4}[/-]\d{1,2}[/-]\d{1,4}")


def _recovery_title_plausible(title: str) -> bool:
    """True when a title is not a merged row, caption, or metadata line.

    A merged row glues two entries together, which leaves an interior bare
    page number, two or more section numbers, a semicolon, or two structural
    labels in one title. Caption and environment labels are not ToC entries,
    and a year or date marks a running header or printer's slug. Such a
    title can pass token confirmation on a page while being the wrong entry.
    """
    if _CAPTION_LABEL.match(title.strip()):
        return False
    if ";" in title:
        return False
    if _YEAR.search(title) or _DATEISH.search(title):
        return False
    tokens = title.split()
    if any(
        _INTERIOR_NUMBER.fullmatch(token.strip(".,;:()[]")) and index < len(tokens) - 1
        for index, token in enumerate(tokens)
    ):
        return False
    if len(_SECTION_NUMBER.findall(title)) >= 2:
        return False
    return len(_STRUCTURAL_LABEL.findall(title)) < 2


def _verbatim_confirmed(
    title: str,
    page_text: str,
    repeated_margins: frozenset[str] = frozenset(),
) -> bool:
    """True when *title* is confirmed verbatim on *page_text*.

    An exact normalized heading line is enough. Otherwise
    ``_RECOVERY_MIN_TOKENS`` significant title tokens must appear together in
    one line or a two-line window with a containment of
    ``_RECOVERY_CONTAINMENT`` or more, so scattered common words cannot
    corroborate an entry. Lines that repeat as running margins are ignored,
    so a chapter title in a header cannot confirm an unrelated entry.
    """
    wanted = _normalize_title(title)
    if not wanted:
        return False
    tokens = _significant_tokens(title)
    if len(tokens) < _RECOVERY_MIN_TOKENS:
        return False
    lines = [
        line
        for line in page_text.splitlines()
        if line.strip() and _margin_key(line) not in repeated_margins
    ]
    for line in lines:
        if _normalize_title(line) == wanted:
            return True
    blocks = _block_token_sets("\n".join(lines), width=2)
    if not blocks:
        return False
    best = max(len(tokens & block) / len(tokens) for block in blocks)
    return best >= _RECOVERY_CONTAINMENT


def _recovery_anchor(
    record: dict[str, Any],
    page_texts: list[str],
    repeated_margins: frozenset[str],
) -> bool:
    """True when a printed-ToC record can anchor a bracket interpolation.

    The anchor must have a real page mapping and its title must be confirmed
    verbatim on that mapped page, so a stale or off-by-one mapping cannot
    bracket an interpolation.
    """
    if _record_origin(record) != "toc_matched":
        return False
    page = record["pageNumber"]
    if not isinstance(page, int) or not 1 <= page <= len(page_texts):
        return False
    return _verbatim_confirmed(record["title"], page_texts[page - 1], repeated_margins)


def _printed_value(record: dict[str, Any]) -> int | None:
    """Return the printed page value of a record, or None."""
    printed = (record.get("evidence") or {}).get("printedPage")
    if printed is None:
        return None
    return _page_value(str(printed))


def _bracket_anchors(
    record: dict[str, Any],
    index: int,
    records: list[dict[str, Any]],
    page_texts: list[str],
    repeated_margins: frozenset[str],
) -> tuple[tuple[int, int, int], tuple[int, int, int]] | None:
    """Return the nearest mapped, verbatim-confirmed printed siblings.

    Each anchor is ``(printed value, physical page, level)``. The preceding
    anchor has a lower printed value and the following one a higher value, so
    the pair brackets the record.
    """
    printed = _printed_value(record)
    if printed is None:
        return None
    level = (record.get("evidence") or {}).get("tocLevel") or record["level"]
    previous: tuple[int, int, int] | None = None
    for other in reversed(records[:index]):
        other_level = (other.get("evidence") or {}).get("tocLevel") or other["level"]
        if other_level != level or not _recovery_anchor(
            other, page_texts, repeated_margins
        ):
            continue
        value = _printed_value(other)
        if value is not None and value < printed:
            previous = (value, other["pageNumber"], other["level"])
            break
    following: tuple[int, int, int] | None = None
    for other in records[index + 1 :]:
        other_level = (other.get("evidence") or {}).get("tocLevel") or other["level"]
        if other_level != level or not _recovery_anchor(
            other, page_texts, repeated_margins
        ):
            continue
        value = _printed_value(other)
        if value is not None and value > printed:
            following = (value, other["pageNumber"], other["level"])
            break
    if previous is None or following is None:
        return None
    return previous, following


def _recovery_target(
    record: dict[str, Any],
    index: int,
    records: list[dict[str, Any]],
    page_texts: list[str],
    repeated_margins: frozenset[str],
) -> tuple[int, str] | None:
    """Return (target page, reason) when a record's target page is corroborated.

    A mapped printed page is used directly. An unmapped one is interpolated
    only between the nearest preceding and following sibling anchors, and
    only when both anchors imply the same offset, so the interpolation is
    unique and lands strictly inside their physical bracket.
    """
    if _record_origin(record) == "toc_matched":
        page = record["pageNumber"]
        if isinstance(page, int) and 1 <= page <= len(page_texts):
            return page, "mapped-page"
        return None
    printed = _printed_value(record)
    if printed is None:
        return None
    anchors = _bracket_anchors(record, index, records, page_texts, repeated_margins)
    if anchors is None:
        return None
    (printed_prev, page_prev, _), (printed_next, page_next, _) = anchors
    if page_prev >= page_next:
        return None
    offset_prev = page_prev - printed_prev
    offset_next = page_next - printed_next
    if offset_prev != offset_next:
        return None
    target = printed + offset_prev
    if not page_prev < target < page_next:
        return None
    return target, "bracket-interpolation"


def _duplicates_kept(title: str, page: int, kept: list[dict[str, Any]]) -> bool:
    """True when a kept entry already covers *title* on *page*."""
    normalized = _normalize_title(title)
    for other in kept:
        if other["pageNumber"] != page:
            continue
        if _normalize_title(other["title"]) == normalized:
            return True
        if title_similarity(title, other["title"]) >= _RECOVERY_DUPLICATE_SIMILARITY:
            return True
    return False


def recover_dropped_entries(
    records: list[dict[str, Any]],
    page_texts: list[str],
    min_confidence: float,
) -> list[dict[str, Any]]:
    """Recover printed-ToC records that the confidence gate would drop.

    A record is recovered only when three locks hold: its target page is
    corroborated (a direct mapping, or a unique monotonic interpolation
    between confirmed sibling anchors), its significant title tokens are
    confirmed verbatim on that page, and it does not duplicate a kept entry
    on the same page. A recovered record takes its parsed printed-ToC level
    when one exists, otherwise one level below the deeper bracket anchor,
    is raised to at least 0.8, and carries a ``recovery`` evidence block.
    Nothing is recovered when *min_confidence* is above 0.8.
    """
    if min_confidence > _RECOVERY_CONFIDENCE:
        return records
    kept = [record for record in records if record["confidence"] >= min_confidence]
    repeated_margins = frozenset(_repeated_text_margins(page_texts))
    result: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        if record["confidence"] >= min_confidence:
            result.append(record)
            continue
        origin = _record_origin(record)
        if origin not in ("toc_matched", "toc_unmatched"):
            result.append(record)
            continue
        if not _recovery_title_plausible(record["title"]):
            result.append(record)
            continue
        target = _recovery_target(record, index, records, page_texts, repeated_margins)
        if target is None:
            result.append(record)
            continue
        page, reason = target
        if not 1 <= page <= len(page_texts):
            result.append(record)
            continue
        if not _verbatim_confirmed(
            record["title"], page_texts[page - 1], repeated_margins
        ):
            result.append(record)
            continue
        if _duplicates_kept(record["title"], page, kept):
            result.append(record)
            continue
        evidence = dict(record.get("evidence") or {})
        evidence["recovery"] = {
            "origin": origin,
            "reason": reason,
            "targetPage": page,
        }
        level = record.get("level") or 1
        toc_level = evidence.get("tocLevel")
        if isinstance(toc_level, int) and toc_level > 0:
            level = toc_level
        elif origin == "toc_unmatched":
            anchors = _bracket_anchors(
                record, index, records, page_texts, repeated_margins
            )
            if anchors is not None:
                level = max(anchors[0][2], anchors[1][2]) + 1
        recovered = dict(record)
        recovered["pageNumber"] = page
        recovered["level"] = level
        recovered["confidence"] = max(record["confidence"], _RECOVERY_CONFIDENCE)
        recovered["evidence"] = evidence
        result.append(recovered)
        kept.append(recovered)
    return result


_RECOVERY_CONTAINER = re.compile(
    r"^(part|appendix|unit|book)\b|^[IVXLC]+[.)]?\s+\S", re.IGNORECASE
)


def _is_recovery_container(entry: dict[str, Any]) -> bool:
    """True for a recovered entry that names a structural container."""
    if not (entry.get("evidence") or {}).get("recovery"):
        return False
    return bool(_RECOVERY_CONTAINER.match(entry.get("title", "").strip()))


def _nest_recovered_containers(
    entries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Nest following siblings under a recovered Part or Appendix entry.

    A recovered container matches a reference entry that has descendants, but
    sibling chapters at the same level stay roots, so the proposed tree counts
    one fewer matched ancestor than the reference for every descendant. Moving
    the following siblings under the container mirrors the reference shape.
    Only recovered containers trigger this. A kept container keeps the
    existing flat structure.
    """
    result: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for entry in entries:
        node = {
            **entry,
            "children": _nest_recovered_containers(entry.get("children") or []),
        }
        if current is not None and not _RECOVERY_CONTAINER.match(
            node.get("title", "").strip()
        ):
            current["children"].append(node)
            continue
        result.append(node)
        current = node if _is_recovery_container(node) else None
    return result


def _dedupe_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop duplicate (title, page) records, keeping the most confident."""
    keys = [
        (_normalize_title(record["title"]), record["pageNumber"]) for record in records
    ]
    best: dict[tuple[str, int], dict[str, Any]] = {}
    for record, key in zip(records, keys, strict=False):
        current = best.get(key)
        if current is None or record["confidence"] > current["confidence"]:
            best[key] = record
    return [
        record
        for record, key in zip(records, keys, strict=False)
        if best[key] is record
    ]


# ---------------------------------------------------------------------------
# Confidence tiers
# ---------------------------------------------------------------------------

_HEADING_LABEL = re.compile(
    r"^(chapter|part|section|appendix|unit|book)\s+", re.IGNORECASE
)
_ARABIC_HEADING = re.compile(r"^(\d+(?:\.\d+)*)[.)]?(?:\s+|$)")
_ROMAN_HEADING_PREFIX = re.compile(r"^([IVXLC]+)[.)]\s+")


def _heading_number(title: str) -> tuple[str, tuple[int, ...]] | None:
    """Return the structural numbering schema and value of a heading title."""
    text = title.strip()
    label = _HEADING_LABEL.match(text)
    rest = text[label.end() :] if label else text
    arabic = _ARABIC_HEADING.match(rest)
    if arabic:
        return ("arabic", tuple(int(part) for part in arabic.group(1).split(".")))
    roman = _ROMAN_HEADING_PREFIX.match(rest)
    if roman:
        value = _roman_to_int(roman.group(1))
        if value is not None:
            return ("roman", (value,))
    return None


def _numbered_runs(headings: list[Heading]) -> list[int]:
    """Return the monotonic numbered run length each heading belongs to.

    Headings are walked in document order. Consecutive members of the same
    numbering schema whose value strictly increases form one run, so
    ``Chapter 1``, ``Chapter 2``, ``Chapter 3`` has run length 3. A heading
    without a number gets 0.
    """
    keys = [_heading_number(heading.title) for heading in headings]
    runs = [0] * len(headings)
    index = 0
    while index < len(keys):
        key = keys[index]
        if key is None:
            index += 1
            continue
        end = index
        while end + 1 < len(keys):
            following = keys[end + 1]
            if following is None:
                break
            current = keys[end]
            assert current is not None
            if following[0] != current[0] or following[1] <= current[1]:
                break
            end += 1
        length = end - index + 1
        for member in range(index, end + 1):
            runs[member] = length
        index = end + 1
    return runs


def _set_provenance(
    record: dict[str, Any], tier: str, bucket: int, max_depth: int
) -> None:
    """Attach the tier, bucket, calibrated confidence and level confidence."""
    evidence = record.setdefault("evidence", {})
    evidence["provenance"] = tier
    evidence["calibrationBucket"] = bucket
    record["confidence"] = confidence.confidence_for(tier, bucket)
    record["levelConfidence"] = confidence.level_confidence(
        str(evidence.get("levelSource") or "toc-indent"),
        int(record.get("level") or 1),
        max_depth,
        evidence.get("tocLevel"),
        evidence.get("headingLevel"),
        str(record.get("title") or ""),
    )


def _apply_record_provenance(
    records: list[dict[str, Any]],
    page_texts: list[str],
    degenerate: bool,
    max_depth: int,
    overwrite: bool = False,
) -> list[dict[str, Any]]:
    """Assign provenance tiers and calibrated confidence to ToC records.

    In the snapped (degenerate) path, the book's median ToC-to-body offset is
    estimated from every record that carries both a printed and a physical
    page. A snap within two pages of that median, or one bracketed by
    consistent siblings, is ``snapped_consistent``. In the reconciled path a
    mapped page whose body text confirms the title is ``reconciled_confirmed``
    and one without body confirmation is ``reconciled_mapped``. Heading and
    subtree records carry their tier from creation and are skipped unless
    *overwrite* is set.
    """
    repeated = frozenset(_repeated_text_margins(page_texts))
    if degenerate:
        offsets: list[int] = []
        for record in records:
            printed = _printed_value(record)
            page = record.get("pageNumber")
            if printed is not None and isinstance(page, int):
                offsets.append(page - printed)
        median = confidence.median_offset(offsets)
        residuals: list[int | None] = []
        for record in records:
            printed = _printed_value(record)
            page = record.get("pageNumber")
            offset = (
                page - printed
                if printed is not None and isinstance(page, int)
                else None
            )
            residuals.append(confidence.offset_residual(offset, median))
        consistent = [residual is not None and residual <= 2 for residual in residuals]
        bracketed = [
            any(consistent[:index]) and any(consistent[index + 1 :])
            for index in range(len(records))
        ]
        for index, record in enumerate(records):
            evidence = record.get("evidence") or {}
            if not overwrite and "provenance" in evidence:
                continue
            if _record_origin(record) not in ("toc_matched", "toc_unmatched"):
                continue
            residual = residuals[index]
            score = float(evidence.get("titleSimilarity") or 0.0)
            evidence["bookMedianOffset"] = median
            evidence["offsetResidual"] = residual
            evidence["offsetBracketed"] = bracketed[index]
            if (residual is not None and residual <= 2) or bracketed[index]:
                tier = confidence.SNAPPED_CONSISTENT
                bucket = confidence.snapped_bucket(residual, bracketed[index], score)
            else:
                tier = confidence.SNAPPED_ISOLATED
                bucket = confidence.snapped_isolated_bucket(residual)
            _set_provenance(record, tier, bucket, max_depth)
        return records
    for record in records:
        evidence = record.get("evidence") or {}
        if not overwrite and "provenance" in evidence:
            continue
        origin = _record_origin(record)
        if origin in ("heading_only", "subtree"):
            continue
        mapped = origin == "toc_matched"
        page = record.get("pageNumber")
        verbatim = (
            mapped
            and isinstance(page, int)
            and 1 <= page <= len(page_texts)
            and _verbatim_confirmed(record["title"], page_texts[page - 1], repeated)
        )
        similarity = float(evidence.get("titleSimilarity") or 0.0)
        evidence["bodyConfirmed"] = verbatim
        if verbatim:
            tier = confidence.RECONCILED_CONFIRMED
        else:
            tier = confidence.RECONCILED_MAPPED
        bucket = confidence.reconciled_bucket(verbatim, mapped, similarity)
        _set_provenance(record, tier, bucket, max_depth)
    return records


def _heading_records(
    headings: list[Heading],
    page_texts: list[str],
    max_depth: int,
    first_body_page: int = 1,
    skipped: Counter[str] | None = None,
    digital: bool = True,
    total_pages: int | None = None,
) -> list[dict[str, Any]]:
    """Turn validated heading candidates into ToC records.

    Every heading is checked against the text of its own page before it is
    kept. Levels come from the dominant font-size ladder, with a numbering
    prefix taking precedence when it fits within max_depth. One heading per
    page and level is kept, the highest scoring one.

    When *digital* is true the headings come from span typography and a tier
    at book cadence can reach ``heading_cohort_digital``. Text-only fallback
    headings are capped by numbered-run regularity instead.
    """
    tiers = _major_heading_levels(headings, max_depth, first_body_page)
    size_counts = Counter(round(heading.size, 1) for heading in headings)
    runs = _numbered_runs(headings)
    run_by_key = {
        (heading.page, _normalize_title(heading.title)): run
        for heading, run in zip(headings, runs, strict=False)
    }
    records: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()
    ordered = sorted(
        headings,
        key=lambda heading: (
            heading.page,
            tiers.get(round(heading.size, 1), max_depth + 1),
            -heading.score,
            heading.title,
        ),
    )
    for heading in ordered:
        if heading.page < first_body_page:
            continue
        if not 1 <= heading.page <= len(page_texts):
            continue
        tier = tiers.get(round(heading.size, 1))
        if tier is None:
            if skipped is not None:
                skipped["heading_tier_beyond_max_depth"] += 1
            continue
        if not _heading_validated(heading.title, page_texts[heading.page - 1]):
            if skipped is not None:
                skipped["heading_not_validated"] += 1
            continue
        level = _heading_output_level(heading, tier, max_depth)
        key = (heading.page, level)
        if key in seen:
            continue
        seen.add(key)
        run = run_by_key.get((heading.page, _normalize_title(heading.title)), 0)
        cadence = (
            size_counts[round(heading.size, 1)] / total_pages if total_pages else None
        )
        numbered = _prefix_depth(heading.title) is not None
        provenance = confidence.heading_tier(digital, cadence, run)
        bucket = confidence.heading_bucket(digital, cadence, run, numbered)
        record = {
            "title": heading.title,
            "pageNumber": heading.page,
            "level": level,
            "confidence": confidence.confidence_for(provenance, bucket),
            "evidence": {
                "printedPage": None,
                "printedPageEnd": None,
                "pageMapping": "heading-only",
                "headingPage": heading.page,
                "pageDistance": 0,
                "titleSimilarity": 1.0,
                "tocLevel": None,
                "headingLevel": heading.level,
                "levelSource": "heading-only",
                "headingCadence": round(cadence, 4) if cadence is not None else None,
                "numberedRun": run,
            },
        }
        _set_provenance(record, provenance, bucket, max_depth)
        records.append(record)
    return records


def build_entry_tree(
    records: list[dict[str, Any]], max_depth: int
) -> list[dict[str, Any]]:
    """Nest flat records by level, clamping deeper entries to *max_depth*."""
    roots: list[dict[str, Any]] = []
    stack: list[tuple[int, dict[str, Any]]] = []
    for record in records:
        level = max(1, min(record["level"], max_depth))
        node = {
            "title": record["title"],
            "pageNumber": record["pageNumber"],
            "children": [],
            "confidence": record["confidence"],
            "levelConfidence": record.get("levelConfidence"),
            "evidence": record["evidence"],
        }
        while stack and stack[-1][0] >= level:
            stack.pop()
        if stack:
            stack[-1][1]["children"].append(node)
        else:
            roots.append(node)
        stack.append((level, node))
    return roots


def prune_entries(
    entries: list[dict[str, Any]],
    min_confidence: float,
    dropped: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Drop low-confidence entries and reattach their kept children upwards.

    A kept child of a dropped entry becomes a child of the nearest kept
    ancestor, or a root when there is none. It is never promoted past a kept
    ancestor on its own.

    When *dropped* is a list, every pruned node is appended to it so callers
    can audit which records the confidence threshold removed. The list is a
    diagnostic side channel and does not affect the returned tree.
    """
    result: list[dict[str, Any]] = []
    for entry in entries:
        children = prune_entries(entry.get("children") or [], min_confidence, dropped)
        confidence = entry.get("confidence")
        if confidence is None or confidence >= min_confidence:
            node = {key: value for key, value in entry.items() if key != "children"}
            node["children"] = children
            result.append(node)
        else:
            if dropped is not None:
                dropped.append(entry)
            result.extend(children)
    return result


# ---------------------------------------------------------------------------
# Merging with an existing outline
# ---------------------------------------------------------------------------


def _flatten_tree(
    entries: list[dict[str, Any]], level: int = 1
) -> list[tuple[dict[str, Any], int]]:
    """Flatten a ToC tree into (entry, level) pairs."""
    flat: list[tuple[dict[str, Any], int]] = []
    for entry in entries:
        flat.append((entry, level))
        flat.extend(_flatten_tree(entry.get("children") or [], level + 1))
    return flat


def _tree_from_flat(items: list[tuple[dict[str, Any], int]]) -> list[dict[str, Any]]:
    """Rebuild a ToC tree from (entry, level) pairs."""
    roots: list[dict[str, Any]] = []
    stack: list[tuple[int, dict[str, Any]]] = []
    for entry, level in items:
        node = {key: value for key, value in entry.items() if key != "children"}
        node["children"] = []
        while stack and stack[-1][0] >= level:
            stack.pop()
        if stack:
            stack[-1][1]["children"].append(node)
        else:
            roots.append(node)
        stack.append((level, node))
    return roots


def merge_missing(
    existing: list[dict[str, Any]],
    proposed: list[dict[str, Any]],
    tolerance: int = 2,
) -> list[dict[str, Any]]:
    """Merge *proposed* entries into *existing*, keeping every existing entry.

    Existing entries win when a proposed entry targets a page within
    *tolerance* of one they already cover. Existing entries without a page
    target are dropped because the ToC JSON format requires one.
    """
    merged: list[tuple[dict[str, Any], int, int]] = []
    for index, (entry, level) in enumerate(_flatten_tree(existing)):
        if not isinstance(entry.get("pageNumber"), int):
            continue
        merged.append((entry, level, index))
    for entry, level in _flatten_tree(proposed):
        page = entry["pageNumber"]
        if any(abs(page - other["pageNumber"]) <= tolerance for other, _, _ in merged):
            continue
        merged.append((entry, level, len(merged)))
    merged.sort(key=lambda item: (item[0]["pageNumber"], item[2]))
    return _tree_from_flat([(entry, level) for entry, level, _ in merged])


# ---------------------------------------------------------------------------
# Chapter-bounded numbered subtree induction
# ---------------------------------------------------------------------------

_SUBTREE_MIN_CHAPTERS = 3
_SUBTREE_MIN_ENTRIES = 2
_SUBTREE_MAX_TITLE = 100
_SUBTREE_MAX_WORDS = 10
_SUBTREE_MAX_LENGTH = 80
_SUBTREE_NUMBER = re.compile(r"^(\d+(?:\.\d+)+)\b")
_SUBTREE_LABEL = re.compile(
    r"^(?:chapter|part|section|appendix|unit|book)\s+", re.IGNORECASE
)
_SUBTREE_CAPTION = re.compile(
    r"^(?:figure|fig\.?|table|listing|equation|eq\.?|theorem|lemma|example|"
    r"exercises?|problems?|box)\b",
    re.IGNORECASE,
)
_SUBTREE_MARKER = re.compile(
    r"^(?:(\d+(?:\.\d+)*)\s+)?"
    r"(exercises?|problems?|programming projects?|review questions?|questions)\b",
    re.IGNORECASE,
)
_SUBTREE_MATH = ("=", "•", "→", "⋅", "±")


@dataclass
class _SubtreeCandidate:
    """One numbered body line that could extend a printed-ToC parent."""

    title: str
    page: int
    top: float
    key: tuple[int, ...]
    tier: tuple[float, bool]


def _body_tier(lines: list[Line]) -> tuple[float, bool]:
    """Return the character-weighted most common (size, bold) line tier."""
    counter: Counter[tuple[float, bool]] = Counter()
    for line in lines:
        counter[(round(line.size, 1), line.bold)] += len(line.text)
    if not counter:
        return (0.0, False)
    return counter.most_common(1)[0][0]


def _tier_rank(tier: tuple[float, bool]) -> tuple[float, int]:
    """Order font tiers by size, then boldness."""
    return (tier[0], 1 if tier[1] else 0)


def _tier_between(
    tier: tuple[float, bool],
    body: tuple[float, bool],
    parent: tuple[float, bool],
) -> bool:
    """True when *tier* sits strictly between the body and parent tiers."""
    return _tier_rank(body) < _tier_rank(tier) < _tier_rank(parent)


def _subtree_title_quality(text: str, number_end: int) -> bool:
    """True when the text after a number reads like a heading, not prose.

    Exercise descriptions and equation fragments share the numbering of real
    sections. A heading is short, starts with a capital or an opening bracket,
    and carries no math operators.
    """
    rest = text[number_end:].strip()
    if not rest:
        return False
    if len(text) > _SUBTREE_MAX_LENGTH or len(rest.split()) > _SUBTREE_MAX_WORDS:
        return False
    first = rest[0]
    if not (first.isupper() or first.isdigit() or first in "(\"'["):
        return False
    return not any(symbol in rest for symbol in _SUBTREE_MATH)


def _exercise_marker(text: str) -> tuple[int, ...] | None:
    """Return the numbering a marker blocks, or None when not a marker.

    A short standalone ``Exercises`` or ``Problems`` heading marks an
    environment. An unnumbered marker returns an empty tuple, which the caller
    expands to the chapter number. Long lines and prose that merely starts with
    the word are not markers.
    """
    stripped = text.strip()
    match = _SUBTREE_MARKER.match(stripped)
    if match is None:
        return None
    if len(stripped) > 40 or len(stripped.split()) > 6:
        return None
    if stripped[match.end() :].rstrip().endswith((".", ",", ";")):
        return None
    if match.group(1):
        return tuple(int(part) for part in match.group(1).split("."))
    return ()


def _parent_number(title: str) -> int | None:
    """Return the arabic chapter number of a parent title, or None."""
    stripped = _SUBTREE_LABEL.sub("", title.strip())
    match = re.match(r"(\d+)\b", stripped)
    return int(match.group(1)) if match else None


def _parent_font_tier(
    entry: dict[str, Any], headings: list[Heading]
) -> tuple[float, bool] | None:
    """Return the font tier of the heading a parent entry matched.

    The heading page and level recorded during reconciliation narrow the
    search. Similarity is still required, so a stale heading reference cannot
    hand the interval the wrong parent tier.
    """
    evidence = entry.get("evidence") or {}
    page = evidence.get("headingPage")
    level = evidence.get("headingLevel")
    best: Heading | None = None
    best_similarity = 0.0
    for heading in headings:
        if isinstance(page, int) and heading.page != page:
            continue
        if isinstance(level, int) and heading.level != level:
            continue
        similarity = title_similarity(heading.title, entry["title"])
        if similarity > best_similarity:
            best, best_similarity = heading, similarity
    if best is None or best_similarity < 0.5:
        return None
    return (round(best.size, 1), best.bold)


def _subtree_parents(
    tree: list[dict[str, Any]], min_confidence: float, max_depth: int
) -> list[tuple[dict[str, Any], int]]:
    """Return kept printed-ToC chapter entries that can anchor an interval.

    A parent needs room for a child below it, a mapped printed page, a single
    arabic chapter number, and a plausible title. Merged two-column rows and
    unmapped entries are not a verified skeleton.
    """
    parents: list[tuple[dict[str, Any], int]] = []
    for entry, level in _flatten_tree(tree):
        if level >= max_depth:
            continue
        if entry.get("confidence", 0.0) < min_confidence:
            continue
        if _record_origin(entry) != "toc_matched":
            continue
        if _parent_number(entry["title"]) is None:
            continue
        if not _recovery_title_plausible(entry["title"]):
            continue
        parents.append((entry, level))
    parents.sort(key=lambda item: (item[0]["pageNumber"], item[1]))
    unique: list[tuple[dict[str, Any], int]] = []
    seen_pages: set[int] = set()
    for entry, level in parents:
        page = entry["pageNumber"]
        if page in seen_pages:
            continue
        seen_pages.add(page)
        unique.append((entry, level))
    return unique


def _subtree_candidates(
    lines: list[Line],
    page_texts: list[str],
    toc_pages: set[int],
    parents: list[tuple[dict[str, Any], int]],
    headings: list[Heading],
) -> tuple[list[list[_SubtreeCandidate]], dict[tuple[float, bool], set[int]]]:
    """Collect anchored numbered lines inside each parent interval.

    A line qualifies when its number is anchored to the parent, its font tier
    lies strictly between body text and the matched parent tier, it is not a
    caption or environment label, and its title is confirmed on its own page.
    Returns the candidates per interval and the intervals in which each tier
    appears, which is what the document-wide tier lock counts.
    """
    body = _body_tier(lines)
    repeated = frozenset(_repeated_margin_text(lines))
    by_page: dict[int, list[Line]] = {}
    for line in lines:
        by_page.setdefault(line.page, []).append(line)
    intervals: list[list[_SubtreeCandidate]] = []
    tier_intervals: dict[tuple[float, bool], set[int]] = {}
    for index, (entry, _level) in enumerate(parents):
        start = entry["pageNumber"]
        end = (
            parents[index + 1][0]["pageNumber"]
            if index + 1 < len(parents)
            else len(page_texts) + 1
        )
        parent_tier = _parent_font_tier(entry, headings)
        number = _parent_number(entry["title"])
        found: list[_SubtreeCandidate] = []
        if parent_tier is not None and number is not None and end > start:
            for page in range(start, end):
                if page in toc_pages or not 1 <= page <= len(page_texts):
                    continue
                for line in by_page.get(page, ()):
                    text = line.text.strip()
                    if not text or len(text) > _SUBTREE_MAX_TITLE:
                        continue
                    if _normalize_title(text) in repeated:
                        continue
                    match = _SUBTREE_NUMBER.match(text)
                    if match is None:
                        continue
                    key = tuple(int(part) for part in match.group(1).split("."))
                    if key[0] != number or len(key) > 3:
                        continue
                    tier = (round(line.size, 1), line.bold)
                    if not _tier_between(tier, body, parent_tier):
                        continue
                    if _SUBTREE_CAPTION.match(text[match.end() :].strip()):
                        continue
                    if not _subtree_title_quality(text, match.end()):
                        continue
                    if _DOT_RUN.search(text) or not _looks_like_heading_text(text):
                        continue
                    if not _heading_validated(text, page_texts[page - 1]):
                        continue
                    found.append(_SubtreeCandidate(text, page, line.top, key, tier))
                    tier_intervals.setdefault(tier, set()).add(index)
        intervals.append(found)
    return intervals, tier_intervals


def _subtree_markers(
    lines: list[Line],
    parents: list[tuple[dict[str, Any], int]],
    page_texts: list[str],
) -> list[list[tuple[int, float, tuple[int, ...], tuple[float, int]]]]:
    """Return exercise-like markers for each parent interval.

    Each marker is ``(page, top, blocked prefix, font rank)``. A numbered
    marker blocks entries under that section, and an unnumbered one blocks the
    rest of the chapter. The font rank lets a small inline ``EXERCISE`` label
    coexist with a larger section tier, while a chapter-level ``Problems``
    heading still blocks the exercise block below it.
    """
    by_page: dict[int, list[Line]] = {}
    for line in lines:
        by_page.setdefault(line.page, []).append(line)
    markers: list[list[tuple[int, float, tuple[int, ...], tuple[float, int]]]] = []
    for index, (entry, _level) in enumerate(parents):
        start = entry["pageNumber"]
        end = (
            parents[index + 1][0]["pageNumber"]
            if index + 1 < len(parents)
            else len(page_texts) + 1
        )
        chapter = _parent_number(entry["title"]) or 0
        found: list[tuple[int, float, tuple[int, ...], tuple[float, int]]] = []
        for page in range(start, min(end, len(page_texts) + 1)):
            for line in by_page.get(page, ()):
                key = _exercise_marker(line.text)
                if key is None:
                    continue
                prefix = key if key else (chapter,)
                rank = _tier_rank((round(line.size, 1), line.bold))
                found.append((page, line.top, prefix, rank))
        markers.append(sorted(found))
    return markers


def _child_numbers(
    parent: dict[str, Any], min_confidence: float
) -> set[tuple[int, ...]]:
    """Return the section numbers of the parent's kept direct children."""
    numbers: set[tuple[int, ...]] = set()
    for child in parent.get("children") or []:
        if child.get("confidence", 0.0) < min_confidence:
            continue
        match = _SUBTREE_NUMBER.match(child["title"].strip())
        if match is not None:
            numbers.add(tuple(int(part) for part in match.group(1).split(".")))
    return numbers


def _in_environment(
    markers: list[tuple[int, float, tuple[int, ...], tuple[float, int]]],
    candidate: _SubtreeCandidate,
) -> bool:
    """True when the candidate sits inside a blocking exercise environment."""
    rank = _tier_rank(candidate.tier)
    blocked: tuple[int, ...] | None = None
    for page, top, prefix, marker_rank in markers:
        if (page, top) > (candidate.page, candidate.top):
            break
        if marker_rank >= rank:
            blocked = prefix
    return blocked is not None and candidate.key[: len(blocked)] == blocked


def _plan_subtree(
    parents: list[tuple[dict[str, Any], int]],
    intervals: list[list[_SubtreeCandidate]],
    markers: list[list[tuple[int, float, tuple[int, ...], tuple[float, int]]]],
    printed_numbers: set[tuple[int, ...]],
    covered_numbers: set[tuple[int, ...]],
    covered_titles: dict[str, set[int]],
    tier: tuple[float, bool],
    max_depth: int,
    min_confidence: float,
) -> list[tuple[dict[str, Any], _SubtreeCandidate, int]]:
    """Return the entries one tier would add after every structural lock.

    A two-level number (``k.m.1``) is planned only when its ``k.m`` parent
    exists as a kept child or is planned earlier in the same chapter, and when
    the printed ToC already demonstrates three-level numbering under ``k.m``.
    Exercise environments, numbers already present anywhere in the tree, and
    titles already proposed on the same page are skipped.
    """
    planned: list[tuple[dict[str, Any], _SubtreeCandidate, int]] = []
    numbers = set(covered_numbers)
    titles = {key: set(pages) for key, pages in covered_titles.items()}
    for index, (parent, level) in enumerate(parents):
        available = _child_numbers(parent, min_confidence)
        for candidate in _monotonic_candidates(intervals[index], tier):
            delta = len(candidate.key) - 1
            target_level = level + delta
            if target_level > max_depth or candidate.key in numbers:
                continue
            if candidate.page in titles.get(_normalize_title(candidate.title), ()):
                continue
            if delta == 2 and candidate.key[:2] not in available:
                continue
            if delta == 2 and not any(
                len(key) == 3 and key[:2] == candidate.key[:2]
                for key in printed_numbers
            ):
                continue
            if _in_environment(markers[index], candidate):
                continue
            planned.append((parent, candidate, target_level))
            available.add(candidate.key)
            numbers.add(candidate.key)
            titles.setdefault(_normalize_title(candidate.title), set()).add(
                candidate.page
            )
    return planned


def _choose_subtree_tier(
    parents: list[tuple[dict[str, Any], int]],
    intervals: list[list[_SubtreeCandidate]],
    markers: list[list[tuple[int, float, tuple[int, ...], tuple[float, int]]]],
    printed_numbers: set[tuple[int, ...]],
    covered_numbers: set[tuple[int, ...]],
    covered_titles: dict[str, set[int]],
    tier_intervals: dict[tuple[float, bool], set[int]],
    max_depth: int,
    min_confidence: float,
) -> tuple[
    tuple[float, bool] | None,
    list[tuple[dict[str, Any], _SubtreeCandidate, int]],
]:
    """Pick the one document-wide sub-heading tier and its planned entries.

    The tier must appear in at least three chapters. Among those, the tier
    that attaches the most entries wins, with ties preferring more chapters
    and then the higher rank, so the choice is deterministic. A winner with
    fewer than ``_SUBTREE_MIN_ENTRIES`` entries is not worth attaching.
    """
    best_tier: tuple[float, bool] | None = None
    best_plan: list[tuple[dict[str, Any], _SubtreeCandidate, int]] = []
    best_score: tuple[int, int, tuple[float, int]] = (-1, -1, (0.0, 0))
    for tier, chapters in tier_intervals.items():
        if len(chapters) < _SUBTREE_MIN_CHAPTERS:
            continue
        plan = _plan_subtree(
            parents,
            intervals,
            markers,
            printed_numbers,
            covered_numbers,
            covered_titles,
            tier,
            max_depth,
            min_confidence,
        )
        score = (len(plan), len(chapters), _tier_rank(tier))
        if score > best_score:
            best_tier, best_plan, best_score = tier, plan, score
    if len(best_plan) < _SUBTREE_MIN_ENTRIES:
        return None, []
    return best_tier, best_plan


def _monotonic_candidates(
    found: list[_SubtreeCandidate], tier: tuple[float, bool]
) -> list[_SubtreeCandidate]:
    """Keep the tier's candidates in strictly increasing numbering order.

    Candidates are read in page order. A repeated number or one that goes
    backwards breaks monotonicity, so it is skipped rather than allowed to
    reorder the chapter.
    """
    ordered = sorted(
        (candidate for candidate in found if candidate.tier == tier),
        key=lambda candidate: (candidate.page, candidate.top, candidate.key),
    )
    accepted: list[_SubtreeCandidate] = []
    seen: set[tuple[int, ...]] = set()
    last: tuple[int, ...] | None = None
    for candidate in ordered:
        if candidate.key in seen:
            continue
        if last is not None and candidate.key <= last:
            continue
        seen.add(candidate.key)
        accepted.append(candidate)
        last = candidate.key
    return accepted


def _subtree_node(
    candidate: _SubtreeCandidate, level: int, parent: dict[str, Any], max_depth: int
) -> dict[str, Any]:
    """Build one induced ToC node with its evidence block."""
    provenance = confidence.RECONCILED_CONFIRMED
    bucket = 2
    return {
        "title": candidate.title,
        "pageNumber": candidate.page,
        "children": [],
        "confidence": confidence.confidence_for(provenance, bucket),
        "levelConfidence": confidence.level_confidence(
            "subtree-numbering", level, max_depth
        ),
        "evidence": {
            "printedPage": None,
            "printedPageEnd": None,
            "pageMapping": "subtree-induction",
            "headingPage": candidate.page,
            "pageDistance": 0,
            "titleSimilarity": 1.0,
            "tocLevel": None,
            "headingLevel": None,
            "levelSource": "subtree-numbering",
            "provenance": provenance,
            "calibrationBucket": bucket,
            "subtree": {
                "parentTitle": parent["title"],
                "parentPage": parent["pageNumber"],
                "number": ".".join(str(part) for part in candidate.key),
                "level": level,
                "tier": [candidate.tier[0], candidate.tier[1]],
            },
        },
    }


def _insert_child(parent: dict[str, Any], node: dict[str, Any]) -> None:
    """Insert *node* among the children by page, keeping existing order."""
    children = parent.setdefault("children", [])
    position = len(children)
    for index, child in enumerate(children):
        if child["pageNumber"] > node["pageNumber"]:
            position = index
            break
    children.insert(position, node)


def _subtree_anchor(
    parent: dict[str, Any], prefix: tuple[int, ...], min_confidence: float
) -> dict[str, Any] | None:
    """Return the kept direct child numbered *prefix*, if any."""
    for child in parent.get("children") or []:
        match = _SUBTREE_NUMBER.match(child["title"].strip())
        if match is None:
            continue
        key = tuple(int(part) for part in match.group(1).split("."))
        if key == prefix and child.get("confidence", 0.0) >= min_confidence:
            return child
    return None


def _subtree_duplicate(target: dict[str, Any], candidate: _SubtreeCandidate) -> bool:
    """True when the target already covers this title or section number."""
    normalized = _normalize_title(candidate.title)
    for child in target.get("children") or []:
        if _normalize_title(child["title"]) == normalized:
            return True
        match = _SUBTREE_NUMBER.match(child["title"].strip())
        if match is None:
            continue
        key = tuple(int(part) for part in match.group(1).split("."))
        if key == candidate.key:
            return True
    return False


def induce_subtree(
    tree: list[dict[str, Any]],
    spans: list[Span],
    page_texts: list[str],
    toc_pages: set[int],
    headings: list[Heading],
    parsed: list[TocEntry],
    max_depth: int,
    min_confidence: float,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Attach numbered body sub-headings beneath verified printed-ToC parents.

    This runs only on born-digital books with a parsed printed ToC. Each kept
    chapter entry opens an interval ``[P_k, P_{k+1})``. A body line is accepted
    only when all three locks hold: one document-wide font tier strictly
    between body text and the parent tier and recurring in at least three
    chapters, a strict hierarchical number anchored to the parent and
    monotonic within the interval, and no caption or environment label.

    Returns the added nodes and a summary for the ``stats`` block.
    """
    summary: dict[str, Any] = {
        "parents": 0,
        "chapters": 0,
        "tier": None,
        "added": [],
    }
    if not tree or not spans:
        return [], summary
    lines = _merge_lines(spans)
    if not lines:
        return [], summary
    parents = _subtree_parents(tree, min_confidence, max_depth)
    summary["parents"] = len(parents)
    if len(parents) < _SUBTREE_MIN_CHAPTERS:
        return [], summary
    intervals, tier_intervals = _subtree_candidates(
        lines, page_texts, toc_pages, parents, headings
    )
    markers = _subtree_markers(lines, parents, page_texts)
    printed_numbers = {
        tuple(int(part) for part in match.group(1).split("."))
        for entry in parsed
        if (match := _SUBTREE_NUMBER.match(entry.title.strip())) is not None
    }
    covered_numbers: set[tuple[int, ...]] = set()
    covered_titles: dict[str, set[int]] = {}
    for entry, _level in _flatten_tree(tree):
        covered_titles.setdefault(_normalize_title(entry["title"]), set()).add(
            entry["pageNumber"]
        )
        match = _SUBTREE_NUMBER.match(entry["title"].strip())
        if match is not None:
            covered_numbers.add(tuple(int(part) for part in match.group(1).split(".")))
    tier, plan = _choose_subtree_tier(
        parents,
        intervals,
        markers,
        printed_numbers,
        covered_numbers,
        covered_titles,
        tier_intervals,
        max_depth,
        min_confidence,
    )
    if tier is None:
        return [], summary
    summary["tier"] = [tier[0], tier[1]]
    summary["chapters"] = len(tier_intervals[tier])
    added: list[dict[str, Any]] = []
    for parent, candidate, target_level in plan:
        target = parent
        if len(candidate.key) - 1 == 2:
            anchor = _subtree_anchor(parent, candidate.key[:2], min_confidence)
            if anchor is None:
                continue
            target = anchor
        if _subtree_duplicate(target, candidate):
            continue
        node = _subtree_node(candidate, target_level, parent, max_depth)
        _insert_child(target, node)
        added.append(node)
    summary["added"] = [
        {
            "title": node["title"],
            "pageNumber": node["pageNumber"],
            "level": node["evidence"]["subtree"]["level"],
            "parentTitle": node["evidence"]["subtree"]["parentTitle"],
            "parentPage": node["evidence"]["subtree"]["parentPage"],
            "number": node["evidence"]["subtree"]["number"],
            "tier": node["evidence"]["subtree"]["tier"],
        }
        for node in added
    ]
    return added, summary


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def _fill_empty_titles(entries: list[Any], filled: list[str]) -> None:
    """Give blank ToC titles a page-based placeholder, keeping the tree shape."""
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        title = entry.get("title")
        if isinstance(title, str) and not title.strip():
            page = entry.get("pageNumber", "?")
            entry["title"] = f"Untitled (page {page})"
            filled.append(entry["title"])
        children = entry.get("children")
        if isinstance(children, list):
            _fill_empty_titles(children, filled)


def collect_enrich(
    input_pdf: Path,
    pages: int = 30,
    max_depth: int = 3,
    min_confidence: float = 0.8,
    only_missing: bool = False,
    merge_tolerance: int = 2,
    headings_only: bool = False,
    use_cache: bool = True,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Collect a proposed ToC for *input_pdf* from its own content.

    The returned dict has the proposed ``entries`` (ToC JSON format plus
    ``confidence`` and ``evidence`` keys), the detected ``tocPages``, the
    ``pageMapping`` summary, ``stats`` and ``warnings``. The PDF is never
    written to.
    """
    validate_input_file(input_pdf, label="Input PDF")
    if pages <= 0:
        raise AppError("--pages must be positive.")
    if max_depth <= 0:
        raise AppError("--max-depth must be positive.")
    if not 0.0 <= min_confidence <= 1.0:
        raise AppError("--min-confidence must be between 0 and 1.")
    if merge_tolerance < 0:
        raise AppError("--merge-tolerance must be zero or positive.")
    _require("pdftotext")
    _require("pdftohtml")

    with pikepdf.open(input_pdf) as pdf:
        total_pages = len(pdf.pages)
        labels = page_label_map(pdf)
    if total_pages == 0:
        raise AppError("Input PDF has no pages.")

    page_texts = read_page_text(
        input_pdf, total_pages, use_cache=use_cache, cache_dir=cache_dir
    )
    label_check = check_page_labels(labels, page_texts, total_pages) if labels else None
    if label_check is not None and not label_check.trusted:
        labels = {}
    spans = read_spans(input_pdf, use_cache=use_cache, cache_dir=cache_dir)
    degenerate = _spans_degenerate(spans)
    toc_pages = detect_toc_pages(
        page_texts, pages, allow_ranges=degenerate, reject_lists=degenerate
    )
    geometric_entries: list[TocEntry] | None = None
    geometric_spans: list[Span] = []
    if degenerate and not toc_pages:
        geometric_spans = spans
        if not geometric_spans:
            try:
                geometric_spans = read_bbox_spans(
                    input_pdf, pages, use_cache=use_cache, cache_dir=cache_dir
                )
            except AppError:
                geometric_spans = []
        geom_pages, geom_parsed, _ = _detect_geometric_toc(
            geometric_spans, pages, total_pages
        )
        if geom_pages and geom_parsed:
            toc_pages = geom_pages
            geometric_entries = geom_parsed
    column_spans = spans or geometric_spans
    if toc_pages and not column_spans:
        # Without pdftohtml spans, word boxes from pdftotext still carry the
        # geometry needed to recognize a two-column ToC.
        try:
            column_spans = read_bbox_spans(
                input_pdf, max(toc_pages), use_cache=use_cache, cache_dir=cache_dir
            )
        except AppError:
            column_spans = []
    column_splits = _column_splits(column_spans, toc_pages) if toc_pages else {}
    segments = infer_segments(page_texts, total_pages, skip_pages=set(toc_pages))
    headings = heading_candidates(spans, set(toc_pages), max_depth)
    if degenerate:
        headings = text_heading_candidates(page_texts, set(toc_pages), max_depth)
    first_body_page = max(toc_pages) + 1 if toc_pages else 1

    warnings: list[str] = []
    if label_check is not None and not label_check.trusted:
        warnings.append(
            "Page labels were ignored because sampled margin numbers "
            f"disagree with them ({label_check.reason}). Page numbers are "
            "mapped from inferred header or footer segments instead."
        )
    parsed: list[TocEntry] = []
    pre_drops: Counter[str] = Counter()
    heading_skipped: Counter[str] = Counter()
    dropped_nodes: list[dict[str, Any]] = []
    snapped = False
    pipeline = "heading-only"
    if headings_only:
        records = _heading_records(
            headings,
            page_texts,
            max_depth,
            first_body_page,
            heading_skipped,
            digital=not degenerate,
            total_pages=total_pages,
        )
        pipeline = "headings-only"
    elif toc_pages:
        line_metrics = (
            None
            if geometric_entries is not None
            else _toc_line_metrics(column_spans, toc_pages, column_splits)
        )
        parsed = (
            geometric_entries
            if geometric_entries is not None
            else parse_toc_entries(
                page_texts,
                toc_pages,
                allow_ranges=degenerate,
                line_metrics=line_metrics,
                max_depth=max_depth,
                page_streams=_column_page_streams(page_texts, column_splits),
            )
        )
        if parsed:
            if degenerate:
                records = snap_entries_to_lines(
                    parsed, page_texts, labels, segments, total_pages, max_depth
                )
                snapped = bool(records)
                if not records:
                    records = _heading_records(
                        headings,
                        page_texts,
                        max_depth,
                        first_body_page,
                        heading_skipped,
                        digital=False,
                        total_pages=total_pages,
                    )
                    pipeline = "heading-fallback"
                else:
                    pipeline = "snap"
            else:
                records = reconcile_entries(
                    parsed,
                    headings,
                    labels,
                    segments,
                    total_pages,
                    max_depth,
                    pre_drops,
                )
                _apply_record_provenance(
                    records, page_texts, degenerate=False, max_depth=max_depth
                )
                records = recover_dropped_entries(records, page_texts, min_confidence)
                _apply_record_provenance(
                    [
                        record
                        for record in records
                        if (record.get("evidence") or {}).get("recovery")
                    ],
                    page_texts,
                    degenerate=False,
                    max_depth=max_depth,
                    overwrite=True,
                )
                pipeline = "reconcile"
        else:
            records = _heading_records(
                headings,
                page_texts,
                max_depth,
                first_body_page,
                heading_skipped,
                digital=not degenerate,
                total_pages=total_pages,
            )
            pipeline = "heading-fallback"
            warnings.append(
                "Printed ToC pages were detected but no entries could be "
                "parsed. Only typographic headings are proposed."
            )
    else:
        records = _heading_records(
            headings,
            page_texts,
            max_depth,
            first_body_page,
            heading_skipped,
            digital=not degenerate,
            total_pages=total_pages,
        )
        warnings.append(
            f"No printed table of contents found in the first {pages} pages. "
            "Only typographic headings are proposed."
        )

    tree = _nest_recovered_containers(build_entry_tree(records, max_depth))
    subtree_info: dict[str, Any] | None = None
    if not degenerate and parsed and not headings_only:
        _, subtree_info = induce_subtree(
            tree,
            spans,
            page_texts,
            set(toc_pages),
            headings,
            parsed,
            max_depth,
            min_confidence,
        )
    proposed = prune_entries(tree, min_confidence, dropped_nodes)
    existing = read_toc(input_pdf) if only_missing else []
    final = (
        merge_missing(existing, proposed, merge_tolerance) if only_missing else proposed
    )

    filled: list[str] = []
    _fill_empty_titles(final, filled)
    if filled:
        warnings.append(
            f"Filled {len(filled)} empty ToC title(s), for example {filled[0]!r}."
        )

    errors = validate_toc(final, total_pages)
    if errors:
        raise AppError("Generated ToC failed validation:\n" + "\n".join(errors[:5]))

    # Funnel counters for the evaluation harness. Mapping is repeated here so
    # the existing pipeline functions and their return values stay unchanged.
    parsed_depth = max((entry.level for entry in parsed), default=0)
    mapped_entries = 0
    if parsed:
        label_index = _build_label_index(labels)
        if degenerate:
            mapped_entries = sum(
                1
                for entry in parsed
                if _entry_centers(entry, labels, segments, label_index, total_pages)
            )
        else:
            for entry in parsed:
                physical = map_printed_page(
                    entry.printed, labels, segments, label_index
                )[0]
                if physical is not None and 1 <= physical <= total_pages:
                    mapped_entries += 1

    mapping_counts = Counter(record["evidence"]["pageMapping"] for record in records)
    if mapping_counts.get("page-labels"):
        source = "page-labels"
    elif mapping_counts.get("printed-numbers"):
        source = "printed-numbers"
    elif mapping_counts.get("heading-only"):
        source = "heading-only"
    elif labels:
        source = "page-labels"
    elif segments:
        source = "printed-numbers"
    else:
        source = "none"
    confidences = sorted(record["confidence"] for record in records)
    record_origins: Counter[str] = Counter(_record_origin(record) for record in records)
    kept_origins: Counter[str] = Counter(
        _record_origin(entry) for entry, _ in _flatten_tree(proposed)
    )
    provenance_counts: Counter[str] = Counter(
        str((record.get("evidence") or {}).get("provenance") or "none")
        for record in records
    )
    kept_provenance: Counter[str] = Counter(
        str((entry.get("evidence") or {}).get("provenance") or "none")
        for entry, _ in _flatten_tree(proposed)
    )
    drop_audit = []
    for node in dropped_nodes:
        evidence = node.get("evidence") or {}
        drop_audit.append(
            {
                "title": node["title"],
                "pageNumber": node["pageNumber"],
                "level": node.get("level"),
                "confidence": node.get("confidence"),
                "levelConfidence": node.get("levelConfidence"),
                "provenance": evidence.get("provenance"),
                "calibrationBucket": evidence.get("calibrationBucket"),
                "origin": _record_origin(node),
                "reason": "min_confidence",
                "tocLevel": evidence.get("tocLevel"),
                "headingLevel": evidence.get("headingLevel"),
            }
        )
    recovered_audit = []
    recovered_origins: Counter[str] = Counter()
    for record in records:
        recovery = (record.get("evidence") or {}).get("recovery")
        if not recovery:
            continue
        evidence = record.get("evidence") or {}
        recovered_origins[recovery["origin"]] += 1
        recovered_audit.append(
            {
                "title": record["title"],
                "pageNumber": record["pageNumber"],
                "confidence": record["confidence"],
                "origin": recovery["origin"],
                "reason": recovery["reason"],
                "level": record.get("level"),
                "tocLevel": evidence.get("tocLevel"),
                "titleSimilarity": evidence.get("titleSimilarity"),
                "pageDistance": evidence.get("pageDistance"),
                "headingPage": evidence.get("headingPage"),
                "printedPage": evidence.get("printedPage"),
            }
        )
    first_toc_header = ""
    if toc_pages and 1 <= toc_pages[0] <= len(page_texts):
        for line in page_texts[toc_pages[0] - 1].splitlines():
            if line.strip():
                first_toc_header = line.strip()
                break
    raw_parsed = [[entry.title, _page_value(entry.printed)] for entry in parsed]
    return {
        "file": str(input_pdf),
        "pages": total_pages,
        "tocPages": toc_pages,
        "pageMapping": {
            "source": source,
            "labelsTrusted": label_check is None or label_check.trusted,
            "labelsReason": label_check.reason if label_check else "absent",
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
            "used": dict(mapping_counts),
        },
        "entries": final,
        "stats": {
            "parsedEntries": len(parsed),
            "parsedDepth": parsed_depth,
            "mappedEntries": mapped_entries,
            "headings": len(headings),
            "matched": len(records),
            "kept": count_toc_entries(final),
            "minConfidence": min_confidence,
            "minRecordConfidence": confidences[0] if confidences else None,
            "medianConfidence": (
                round(confidences[len(confidences) // 2], 4) if confidences else None
            ),
            "pipeline": pipeline,
            "snapped": snapped,
            "recordOrigins": dict(record_origins),
            "keptOrigins": dict(kept_origins),
            "provenance": dict(provenance_counts),
            "keptProvenance": dict(kept_provenance),
            "dropAudit": drop_audit,
            "recoveredAudit": recovered_audit,
            "recoveredOrigins": dict(recovered_origins),
            "preRecordDrops": dict(pre_drops + heading_skipped),
            "firstTocHeader": first_toc_header,
            "rawParsed": raw_parsed,
            "subtreeInduced": subtree_info,
        },
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _format_ranges(pages: list[int]) -> str:
    """Render sorted page numbers as ranges, such as ``9-11, 15``."""
    if not pages:
        return ""
    ranges: list[str] = []
    start = previous = pages[0]
    for page in pages[1:]:
        if page == previous + 1:
            previous = page
            continue
        ranges.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = page
    ranges.append(str(start) if start == previous else f"{start}-{previous}")
    return ", ".join(ranges)


def _render_tree_lines(
    entries: list[dict[str, Any]], lines: list[str], depth: int = 0
) -> None:
    """Append an indented tree with confidence values to *lines*."""
    for entry in entries:
        confidence = entry.get("confidence")
        page = entry["pageNumber"]
        if confidence is None:
            suffix = f"  (p. {page})"
        else:
            suffix = f"  (p. {page}, confidence {confidence:.2f})"
        lines.append(f"{'  ' * depth}{entry['title']}{suffix}")
        _render_tree_lines(entry.get("children") or [], lines, depth + 1)


def render_enrich_text(result: dict[str, Any]) -> str:
    """Render a ``collect_enrich`` result as a human-readable report."""
    lines = [f"{result['file']}: {result['pages']} pages"]
    if result["tocPages"]:
        lines.append(f"Printed ToC on pages {_format_ranges(result['tocPages'])}.")
    else:
        lines.append("No printed ToC detected.")
    mapping = result["pageMapping"]
    lines.append(
        f"Page mapping: {mapping['source']} ({len(mapping['segments'])} segment(s))."
    )
    stats = result["stats"]
    lines.append(
        f"Parsed {stats['parsedEntries']} entries, detected {stats['headings']} "
        f"headings, kept {stats['kept']} at confidence >= {stats['minConfidence']:.2f}."
    )
    for warning in result["warnings"]:
        lines.append(f"Warning: {warning}")
    lines.append("")
    _render_tree_lines(result["entries"], lines)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class EnrichFormat(StrEnum):
    json = "json"
    text = "text"


def enrich_toc(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    output_file: Path | None = typer.Option(
        None, "--output", "-o", help="Output file (default: stdout)"
    ),
    fmt: EnrichFormat = typer.Option(
        EnrichFormat.json,
        "--format",
        "-f",
        help="Output format: 'json' (default, apply-toc compatible) or 'text'.",
    ),
    only_missing: bool = typer.Option(
        False,
        "--only-missing",
        help="Keep the existing outline and add only entries it does not cover.",
    ),
    merge_tolerance: int = typer.Option(
        2,
        "--merge-tolerance",
        help="Pages of slack when --only-missing decides an entry is covered.",
    ),
    headings_only: bool = typer.Option(
        False,
        "--headings-only",
        help="Build the ToC from validated typographic headings only.",
    ),
    min_confidence: float = typer.Option(
        0.8,
        "--min-confidence",
        help="Drop entries whose confidence is below this value (0-1).",
    ),
    max_depth: int = typer.Option(
        3, "--max-depth", help="Maximum nesting depth of the proposed ToC."
    ),
    pages: int = typer.Option(
        30, "--pages", help="How many leading pages to search for the printed ToC."
    ),
    no_cache: bool = typer.Option(
        False,
        "--no-cache",
        help="Disable the extraction cache for page text and spans.",
    ),
    cache_dir: Path | None = typer.Option(
        None,
        "--cache-dir",
        help="Directory for cached extraction results (default: user cache dir).",
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
) -> None:
    """Propose a table of contents for a PDF from its own content.

    The command reads the printed ToC pages, maps printed page numbers to
    physical pages, detects headings from the text layout, and reconciles the
    two into a confidence-scored ToC. The PDF is never modified. JSON output
    uses the same entry format as 'export-toc', plus 'confidence' and
    'evidence' keys, so it can be passed to 'apply-toc'.
    """
    try:
        result = collect_enrich(
            input_pdf,
            pages=pages,
            max_depth=max_depth,
            min_confidence=min_confidence,
            only_missing=only_missing,
            merge_tolerance=merge_tolerance,
            headings_only=headings_only,
            use_cache=not no_cache,
            cache_dir=cache_dir,
        )
        if fmt is EnrichFormat.text:
            if output_file:
                output.warning(
                    "--output is ignored with --format text (text is always "
                    "printed to the terminal)."
                )
            output.raw(render_enrich_text(result))
        else:
            data = json.dumps(result["entries"], indent=2, ensure_ascii=False)
            if output_file:
                validate_output_dir(output_file)
                with guarded_output(output_file, overwrite) as target:
                    assert target is not None
                    target.write_text(data + "\n", encoding="utf-8")
                output.info(
                    f"Wrote {count_toc_entries(result['entries'])} proposed "
                    f"entries to '{output_file}'."
                )
            else:
                output.raw(data)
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
