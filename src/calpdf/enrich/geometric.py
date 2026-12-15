from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from calpdf.document import Line, Span, _merge_lines
from calpdf.enrich._shared import TocEntry
from calpdf.enrich.toc_detect import (
    _fuzzy_contents_header,
    _is_structural_label,
    _is_toc_noise,
    _looks_like_title,
    _merged_column_page,
    _non_toc_list_header,
    _plausible_range_title,
    _split_entry_line,
    _standalone_number,
    _standalone_range,
    _valid_page_token,
)
from calpdf.hierarchy import EntrySignals, assign_global_levels
from calpdf.textnorm import (
    _DOT_RUN,
    _ROMAN,
    _label_level,
    _normalize_space,
    _normalize_title,
    _page_value,
    _prefix_depth,
)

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
