#!/usr/bin/env python3
"""Evaluate ``enrich-toc`` against the outline a PDF already has.

The harness is a development tool and is not installed with the package or
run by pytest. It takes PDF files or directories, runs the enrichment on each
one, and compares the proposed entries with the existing outline using the
ICDAR/Xerox style measures: title, link, level and complete entry, each as
precision, recall and F1.

The level measure is depth-aligned. Instead of comparing absolute tree depth,
it compares how many matched ancestors sit above each entry. An unmatched
Part node in the reference outline therefore does not shift the level of every
child below it. Title and link keep their absolute, unchanged definitions.

The run is deterministic (files are processed in sorted order) and read-only
(the input PDFs are never written to).

With ``--icdar-xml``, the reference ToC is read from the ICDAR structure
extraction ground truth instead of the PDF outline. Books are matched by
bookid, so the PDF files must be named ``<bookid>.pdf``.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import functools
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from calpdf import enrich  # noqa: E402
from calpdf.common import AppError  # noqa: E402
from calpdf.textnorm import (  # noqa: E402
    _levenshtein as _levenshtein,
)
from calpdf.textnorm import (  # noqa: E402
    _levenshtein_similarity as _levenshtein_similarity,
)
from calpdf.textnorm import (  # noqa: E402
    _token_f1 as _token_f1,
)
from calpdf.toc import read_toc  # noqa: E402

TITLE_THRESHOLD = 0.8
FUZZY_THRESHOLD = 0.8
ZERO_FUZZY_OVERLAP = 0.6
ZERO_MONOTONIC_LOW = 0.5
ZERO_OVER_PROPOSAL = 2.0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Compare enrich-toc output with a PDF's existing outline. "
            "Directories are searched recursively."
        )
    )
    parser.add_argument("paths", nargs="+", type=Path, help="PDF files or directories")
    parser.add_argument(
        "--min-confidence",
        type=float,
        default=0.8,
        help="Confidence threshold passed to collect_enrich (default 0.8)",
    )
    parser.add_argument(
        "--max-depth",
        type=int,
        default=3,
        help="Maximum ToC depth passed to collect_enrich (default 3)",
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=30,
        help="ToC search window passed to collect_enrich (default 30)",
    )
    parser.add_argument(
        "--tolerance",
        type=int,
        default=1,
        help="Page distance still counted as a link match (default 1)",
    )
    parser.add_argument(
        "--min-reference",
        type=int,
        default=1,
        help="Skip PDFs with fewer reference entries than this (default 1)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Evaluate at most this many PDFs, 0 means all (default 0)",
    )
    parser.add_argument(
        "--jobs",
        "-j",
        type=int,
        default=1,
        help="Evaluate this many books in parallel processes (default 1)",
    )
    parser.add_argument(
        "--headings-only",
        action="store_true",
        help="Evaluate heading-only generation instead of the default mode",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable the extraction cache",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=None,
        help="Directory for cached extraction results (default: user cache dir)",
    )
    parser.add_argument(
        "--icdar-xml",
        type=Path,
        default=None,
        help=(
            "ICDAR structure-extraction ground truth XML. PDF files are "
            "matched by bookid, so name them <bookid>.pdf"
        ),
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="List unmatched proposed entries per book",
    )
    parser.add_argument(
        "--diagnostics",
        action="store_true",
        help=(
            "Add fuzzy title metrics, conditional metrics, per-book funnel "
            "counters, zero-score partitions and the Calibre recall breakdown"
        ),
    )
    parser.add_argument(
        "--dump-confidence",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            "Write one JSONL row per proposed entry with its provenance tier, "
            "calibration bucket and match outcome (input for "
            "tools/calibrate-confidence.py)"
        ),
    )
    parser.add_argument(
        "--holdout",
        type=Path,
        default=None,
        metavar="SPLIT",
        help=(
            "Evaluate only the books of a holdout split JSON (see "
            "--split-mode). Holdout books are evaluated only at milestones, "
            "never during inner-loop tuning."
        ),
    )
    parser.add_argument(
        "--split-mode",
        choices=("holdout", "dev"),
        default="holdout",
        help="Which side of the split --holdout selects (default: holdout)",
    )
    return parser.parse_args(argv)


def collect_pdfs(paths: list[Path]) -> list[Path]:
    """Expand files and directories into a sorted, deduplicated PDF list."""
    found: dict[Path, None] = {}
    for path in paths:
        if path.is_dir():
            for candidate in sorted(path.rglob("*")):
                if candidate.is_file() and candidate.suffix.lower() == ".pdf":
                    found[candidate] = None
        elif path.is_file():
            found[path] = None
        else:
            raise AppError(f"Path '{path}' not found.")
    return sorted(found)


def load_split(path: Path) -> dict[str, Any]:
    """Load a split JSON written by the holdout split builder."""
    return json.loads(path.read_text(encoding="utf-8"))


def apply_split(
    paths: list[Path],
    split: dict[str, Any],
    mode: str = "holdout",
    corpus: str = "icdar",
) -> list[Path]:
    """Keep only the books on one side of a split.

    The split stores ``dev`` and ``holdout`` id lists per corpus under
    ``corpora``. A book matches by absolute path, file name or stem, so the
    Calibre section can disambiguate duplicate file names with full paths
    while the ICDAR section uses bookids. Paths outside both lists are
    dropped so a holdout run can never include a dev book by accident.
    Holdout books are meant for milestone evaluation only.
    """
    section = (split.get("corpora") or {}).get(corpus) or {}
    ids = set(section.get(mode) or [])
    return [
        path
        for path in paths
        if str(path) in ids or path.name in ids or path.stem in ids
    ]


def _icdar_entries(element: ET.Element) -> list[dict[str, Any]]:
    """Convert one ICDAR ``toc-entry`` subtree to harness entries.

    An entry without a title or a numeric page is dropped, and its
    children are promoted to the nearest kept ancestor.
    """
    children: list[dict[str, Any]] = []
    for child in element:
        if child.tag == "toc-entry":
            children.extend(_icdar_entries(child))
    title = (element.get("title") or "").strip()
    page = element.get("page") or ""
    if title and page.isdigit():
        return [{"title": title, "page_number": int(page), "children": children}]
    return children


@functools.lru_cache(maxsize=4)
def parse_icdar_ground_truth(xml_path: Path) -> dict[str, list[dict[str, Any]]]:
    """Parse an ICDAR ground truth XML into bookid -> nested ToC entries.

    The result is cached per process, so parallel workers parse the file
    once each.
    """
    root = ET.parse(xml_path).getroot()
    books: dict[str, list[dict[str, Any]]] = {}
    for book in root.iter("book"):
        bookid = (book.findtext("bookid") or "").strip()
        if not bookid:
            continue
        entries: list[dict[str, Any]] = []
        for child in book:
            if child.tag == "toc-entry":
                entries.extend(_icdar_entries(child))
        books[bookid] = entries
    return books


def flatten(
    entries: list[dict[str, Any]],
    level: int = 1,
    parent: int | None = None,
    flat: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Flatten a ToC tree into records with level and parent index."""
    if flat is None:
        flat = []
    for entry in entries:
        index = len(flat)
        page = entry.get("page_number")
        if isinstance(page, int) and page >= 1:
            evidence = entry.get("evidence") or {}
            flat.append(
                {
                    "title": entry.get("title", ""),
                    "page_number": page,
                    "level": level,
                    "confidence": entry.get("confidence"),
                    "parent": parent,
                    "provenance": evidence.get("provenance"),
                    "bucket": evidence.get("calibration_bucket"),
                    "level_confidence": entry.get("level_confidence"),
                }
            )
            child_parent = index
        else:
            child_parent = parent
        flatten(entry.get("children") or [], level + 1, child_parent, flat)
    return flat


def match_entries(
    proposed: list[dict[str, Any]],
    reference: list[dict[str, Any]],
    tolerance: int,
) -> list[tuple[int, int, float, int]]:
    """Greedily match proposed entries to reference entries by title.

    Returns (proposed index, reference index, similarity, page distance)
    tuples. Each entry is used at most once.
    """
    proposed_features = [enrich._title_features(entry["title"]) for entry in proposed]
    reference_features = [enrich._title_features(entry["title"]) for entry in reference]
    pairs: list[tuple[float, int, int, int]] = []
    for proposed_index, proposed_feature in enumerate(proposed_features):
        for reference_index, reference_feature in enumerate(reference_features):
            similarity = enrich._feature_similarity(proposed_feature, reference_feature)
            if similarity < TITLE_THRESHOLD:
                continue
            distance = abs(
                proposed[proposed_index]["page_number"]
                - reference[reference_index]["page_number"]
            )
            pairs.append((similarity, -distance, proposed_index, reference_index))
    pairs.sort(reverse=True)

    used_proposed: set[int] = set()
    used_reference: set[int] = set()
    matched: list[tuple[int, int, float, int]] = []
    for similarity, negative_distance, proposed_index, reference_index in pairs:
        if proposed_index in used_proposed or reference_index in used_reference:
            continue
        used_proposed.add(proposed_index)
        used_reference.add(reference_index)
        matched.append(
            (proposed_index, reference_index, similarity, -negative_distance)
        )
    return matched


_FUZZY_PREFIXES = (
    re.compile(
        r"^(?:chapter|part|section|appendix|unit|book)\s+[\divxlcdm]+[.)]?\s*",
        re.IGNORECASE,
    ),
    re.compile(r"^\d+(?:\.\d+)*[.)]?\s+"),
    re.compile(r"^[IVXLC]+[.)]\s+"),
)


@functools.lru_cache(maxsize=65536)
def fuzzy_normalize(title: str) -> str:
    """Normalize a title for fuzzy comparison, stripping leading labels.

    Leading structural labels (``Chapter 1``), section numbers (``1.2``) and
    roman numerals with punctuation (``I.``) are removed before the calpdf
    ASCII/lowercase folding, and any remaining leading number is dropped.
    """
    text = title.strip()
    changed = True
    while changed:
        changed = False
        for pattern in _FUZZY_PREFIXES:
            stripped = pattern.sub("", text, count=1)
            if stripped != text:
                text = stripped
                changed = True
    text = enrich._strip_numbering(enrich._normalize_title(text))
    return re.sub(r"^\d+\s+", "", text).strip()


@functools.lru_cache(maxsize=65536)
def _fuzzy_features(title: str) -> tuple[str, frozenset[str], Counter[str]]:
    """Return (normalized text, token set, character counts) for a title."""
    text = fuzzy_normalize(title)
    return text, frozenset(text.split()), Counter(text)


def _fuzzy_pair(
    left: tuple[str, frozenset[str], Counter[str]],
    right: tuple[str, frozenset[str], Counter[str]],
) -> float:
    """Fuzzy similarity of two titles, exact above the match threshold.

    Below the threshold only an upper bound is returned, which is enough for
    filtering because the bound never understates the true similarity.
    """
    left_text, left_tokens, left_chars = left
    right_text, right_tokens, right_chars = right
    token = _token_f1(left_tokens, right_tokens)
    longest = max(len(left_text), len(right_text))
    if longest == 0:
        return 0.0
    length_bound = min(len(left_text), len(right_text)) / longest
    if length_bound < FUZZY_THRESHOLD and token < FUZZY_THRESHOLD:
        return max(token, length_bound)
    overlap = sum((left_chars & right_chars).values())
    bound = max(token, overlap / longest)
    if bound < FUZZY_THRESHOLD:
        return bound
    return max(token, _levenshtein_similarity(left_text, right_text))


def match_entries_fuzzy(
    proposed: list[dict[str, Any]],
    reference: list[dict[str, Any]],
    tolerance: int,
) -> list[tuple[int, int, float, int]]:
    """Greedily match entries whose fuzzy title similarity reaches 0.8.

    Returns (proposed index, reference index, similarity, page distance)
    tuples. Each entry is used at most once, like the strict tier.
    """
    proposed_features = [_fuzzy_features(entry["title"]) for entry in proposed]
    reference_features = [_fuzzy_features(entry["title"]) for entry in reference]
    pairs: list[tuple[float, int, int, int]] = []
    for proposed_index, proposed_feature in enumerate(proposed_features):
        for reference_index, reference_feature in enumerate(reference_features):
            similarity = _fuzzy_pair(proposed_feature, reference_feature)
            if similarity < FUZZY_THRESHOLD:
                continue
            distance = abs(
                proposed[proposed_index]["page_number"]
                - reference[reference_index]["page_number"]
            )
            pairs.append((similarity, -distance, proposed_index, reference_index))
    pairs.sort(reverse=True)

    used_proposed: set[int] = set()
    used_reference: set[int] = set()
    matched: list[tuple[int, int, float, int]] = []
    for similarity, negative_distance, proposed_index, reference_index in pairs:
        if proposed_index in used_proposed or reference_index in used_reference:
            continue
        used_proposed.add(proposed_index)
        used_reference.add(reference_index)
        matched.append(
            (proposed_index, reference_index, similarity, -negative_distance)
        )
    return matched


def max_fuzzy_overlap(
    proposed: list[dict[str, Any]], reference: list[dict[str, Any]]
) -> float:
    proposed_features = [_fuzzy_features(entry["title"]) for entry in proposed]
    reference_features = [_fuzzy_features(entry["title"]) for entry in reference]
    best = 0.0
    candidates: list[tuple[float, int, int]] = []
    for proposed_index, proposed_feature in enumerate(proposed_features):
        for reference_index, reference_feature in enumerate(reference_features):
            left_text, left_tokens, left_chars = proposed_feature
            right_text, right_tokens, right_chars = reference_feature
            token = _token_f1(left_tokens, right_tokens)
            best = max(best, token)
            longest = max(len(left_text), len(right_text))
            if longest == 0:
                continue
            length_bound = min(len(left_text), len(right_text)) / longest
            if length_bound <= best and token <= best:
                continue
            overlap = sum((left_chars & right_chars).values())
            bound = max(token, overlap / longest)
            if bound > best:
                candidates.append((bound, proposed_index, reference_index))
    candidates.sort(reverse=True)
    for bound, proposed_index, reference_index in candidates:
        if bound <= best:
            break
        best = max(
            best,
            _levenshtein_similarity(
                proposed_features[proposed_index][0],
                reference_features[reference_index][0],
            ),
        )
    return round(best, 4)


def monotonic_ratio(entries: list[dict[str, Any]]) -> float:
    """Fraction of adjacent entry page numbers that do not decrease."""
    pages = [entry["page_number"] for entry in entries]
    pairs = list(zip(pages, pages[1:], strict=False))
    if not pairs:
        return 1.0
    return sum(1 for left, right in pairs if right >= left) / len(pairs)


def pages_monotonic_ratio(pages: list[int | None]) -> float:
    """Fraction of adjacent known page numbers that do not decrease.

    Pairs where either side is unknown (a non-numeric printed page) are
    skipped. Returns 1.0 when nothing is comparable.
    """
    pairs = [
        (left, right)
        for left, right in zip(pages, pages[1:], strict=False)
        if left is not None and right is not None
    ]
    if not pairs:
        return 1.0
    return sum(1 for left, right in pairs if right >= left) / len(pairs)


_NON_TOC_LIST_WORDS = (
    "illustrations",
    "plates",
    "figures",
    "tables",
    "maps",
    "diagrams",
    "index",
    "errata",
)


def non_toc_list_header(line: str) -> bool:
    """True when a ToC-page header line names a non-ToC front-matter list."""
    lowered = line.lower()
    return any(
        re.search(rf"\b{re.escape(word)}\b", lowered) for word in _NON_TOC_LIST_WORDS
    )


_INTERIOR_DIGIT = re.compile(r"\d{2,}")


def has_interior_digit(title: str) -> bool:
    """True when a title carries a multi-digit token before its last token.

    Merged two-column ToC rows put one row's page number in the middle of the
    next row's title, which leaves a bare multi-digit token somewhere except
    at the end.
    """
    tokens = title.split()
    return any(
        _INTERIOR_DIGIT.fullmatch(token) and index < len(tokens) - 1
        for index, token in enumerate(tokens)
    )


def interior_digit_ratio(titles: list[str]) -> float:
    if not titles:
        return 0.0
    return sum(1 for title in titles if has_interior_digit(title)) / len(titles)


def _median_length(titles: list[str]) -> float:
    lengths = sorted(len(title.strip()) for title in titles)
    if not lengths:
        return 0.0
    middle = len(lengths) // 2
    if len(lengths) % 2:
        return float(lengths[middle])
    return (lengths[middle - 1] + lengths[middle]) / 2


def title_length_ratio(
    proposed: list[dict[str, Any]], reference: list[dict[str, Any]]
) -> float:
    proposed_length = _median_length([entry["title"] for entry in proposed])
    reference_length = _median_length([entry["title"] for entry in reference])
    return proposed_length / max(reference_length, 1.0)


def max_token_containment(
    proposed: list[dict[str, Any]], reference: list[dict[str, Any]]
) -> float:
    """Best ``|A ∩ B| / min(|A|, |B|)`` over proposed/reference title pairs.

    High containment with a low length ratio means the proposal is a
    truncated or wrapped prefix of the reference title.
    """
    reference_tokens = [
        frozenset(enrich._normalize_title(entry["title"]).split())
        for entry in reference
    ]
    best = 0.0
    for entry in proposed:
        tokens = frozenset(enrich._normalize_title(entry["title"]).split())
        if not tokens:
            continue
        for other in reference_tokens:
            if not other:
                continue
            best = max(best, len(tokens & other) / min(len(tokens), len(other)))
    return round(best, 4)


def empty_folded_ratio(entries: list[dict[str, Any]]) -> float:
    """Fraction of titles that fold to fewer than two ASCII characters.

    Such titles are erased by the NFKD/ASCII normalization, which typically
    means a non-Latin script.
    """
    if not entries:
        return 0.0
    return sum(
        1 for entry in entries if len(enrich._normalize_title(entry["title"])) < 2
    ) / len(entries)


_HIERARCHICAL_NUMBER = re.compile(
    r"^\s*(?:(?:chapter|part|section|unit|appendix)\s+)?\d+\.\d+",
    re.IGNORECASE,
)


def has_hierarchical_number(title: str) -> bool:
    return bool(_HIERARCHICAL_NUMBER.match(title))


def zero_score_bucket(funnel: dict[str, Any]) -> str:
    """Partition a zero-title book into the review's four diagnostic buckets.

    (a) parsed but nothing survived reconciliation, (b) over-proposed and
    non-monotonic, (c) strong fuzzy overlap, (d) everything else, low fuzzy
    overlap. The buckets are checked in that order and are exhaustive.
    """
    parsed = funnel["parsed_count"]
    post_conf = funnel["post_conf_count"]
    reference = funnel["reference_count"]
    fuzzy = funnel["max_fuzzy_title_overlap"]
    monotonic = funnel["monotonic_ratio"]
    if parsed > 0 and post_conf == 0:
        return "a"
    if post_conf >= ZERO_OVER_PROPOSAL * max(reference, 1) and monotonic < (
        ZERO_MONOTONIC_LOW
    ):
        return "b"
    if fuzzy >= ZERO_FUZZY_OVERLAP:
        return "c"
    return "d"


ZERO_MAPPED_LOW = 0.2
ZERO_LEN_HIGH = 1.5
ZERO_LEN_LOW = 0.6
ZERO_CONTAINMENT_HIGH = 0.6
ZERO_EMPTY_FOLDED = 0.5
ZERO_INTERNAL_DIGITS = 0.5


def zero_score_bucket_v2(record: dict[str, Any]) -> str:
    """Refined partition of a zero-title book.

    ``(0)`` is split out first: a book with no detected ToC page is a
    detection miss, not a parse or match failure. For detected books ``(a)``
    and ``(b)`` are re-checked with the new counters, then the round-1
    ``(c)``/``(d)`` split applies. Books still in ``(d)`` are sub-split by
    script erasure (``d1``), merged columns (``d2``), truncated or wrapped
    titles (``d3``) and everything else (``d4``).
    """
    funnel = record["funnel"]
    if funnel["detected_toc_pages"] == 0:
        return "0"
    if funnel["parsed_count"] > 0 and (
        funnel["mapped_to_parsed_ratio"] < ZERO_MAPPED_LOW
        or funnel["toc_source_ratio"] == 0
    ):
        return "a"
    if (
        funnel["non_toc_list_hit"]
        or (
            funnel["parsed_count"] > 1
            and funnel["raw_parsed_monotonic_ratio"] < ZERO_MONOTONIC_LOW
        )
        or (
            funnel["post_conf_count"]
            >= ZERO_OVER_PROPOSAL * max(funnel["reference_count"], 1)
            and funnel["monotonic_ratio"] < ZERO_MONOTONIC_LOW
        )
    ):
        return "b"
    if zero_score_bucket(funnel) == "c":
        return "c"
    if funnel["empty_folded_ref_ratio"] >= ZERO_EMPTY_FOLDED:
        return "d1"
    if (
        funnel["len_ratio"] >= ZERO_LEN_HIGH
        and funnel["internal_digit_ratio"] >= ZERO_INTERNAL_DIGITS
    ):
        return "d2"
    if (
        funnel["len_ratio"] <= ZERO_LEN_LOW
        and funnel["max_token_containment"] >= ZERO_CONTAINMENT_HIGH
    ):
        return "d3"
    return "d4"


def recall_bucket(
    *,
    fuzzy_matched: bool,
    detected_toc: bool,
    post_conf_count: int,
    proposed_count: int,
    parsed_count: int,
    parsed_depth: int,
    reference_depth: int,
) -> int:
    """Classify one missed reference entry into the review's four buckets.

    1. No printed ToC was detected and heading proposals were pruned by the
       confidence threshold.
    2. A printed ToC was detected and parsed, but its depth was shallower than
       the reference outline.
    3. No usable printed ToC (not detected, or detected but nothing parsed),
       or a detected ToC whose depth was not the limiting factor.
    4. The entry has a fuzzy match, so it matched structurally but failed the
       strict title tier.
    """
    if fuzzy_matched:
        return 4
    if not detected_toc:
        return 1 if post_conf_count > proposed_count else 3
    if parsed_count > 0 and parsed_depth < reference_depth:
        return 2
    return 3


def _matched_ancestors(
    index: int, entries: list[dict[str, Any]], matched: set[int]
) -> int:
    count = 0
    parent = entries[index].get("parent")
    while parent is not None:
        if parent in matched:
            count += 1
        parent = entries[parent].get("parent")
    return count


def _levels_align(
    proposed_index: int,
    reference_index: int,
    proposed: list[dict[str, Any]],
    reference: list[dict[str, Any]],
    matched_proposed: set[int],
    matched_reference: set[int],
) -> bool:
    """True when both entries sit at the same depth below matched ancestors."""
    return _matched_ancestors(
        proposed_index, proposed, matched_proposed
    ) == _matched_ancestors(reference_index, reference, matched_reference)


def level_matches(
    matched: list[tuple[int, int, float, int]],
    proposed: list[dict[str, Any]],
    reference: list[dict[str, Any]],
) -> int:
    """Count matched pairs with an aligned level.

    The comparison is relative to matched ancestors, not absolute tree depth,
    so unmatched Part nodes do not shift every child's level.
    """
    matched_proposed = {item[0] for item in matched}
    matched_reference = {item[1] for item in matched}
    return sum(
        1
        for proposed_index, reference_index, _, _ in matched
        if _levels_align(
            proposed_index,
            reference_index,
            proposed,
            reference,
            matched_proposed,
            matched_reference,
        )
    )


def complete_matches(
    matched: list[tuple[int, int, float, int]],
    proposed: list[dict[str, Any]],
    reference: list[dict[str, Any]],
    tolerance: int,
) -> int:
    """Count matched pairs whose link and aligned level both agree."""
    matched_proposed = {item[0] for item in matched}
    matched_reference = {item[1] for item in matched}
    return sum(
        1
        for proposed_index, reference_index, _, distance in matched
        if distance <= tolerance
        and _levels_align(
            proposed_index,
            reference_index,
            proposed,
            reference,
            matched_proposed,
            matched_reference,
        )
    )


def prf(correct: int, proposed: int, reference: int) -> tuple[float, float, float]:
    precision = correct / proposed if proposed else 0.0
    recall = correct / reference if reference else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return precision, recall, f1


def evaluate_book(
    path: Path,
    args: argparse.Namespace,
) -> dict[str, Any] | None:
    """Evaluate one PDF, returning metric counts or None when skipped."""
    if args.icdar_xml is not None:
        entries = parse_icdar_ground_truth(args.icdar_xml).get(path.stem)
        if entries is None:
            return None
        reference = flatten(entries)
    else:
        reference = flatten(read_toc(path))
    if len(reference) < args.min_reference:
        return None
    result = enrich.collect_enrich(
        path,
        pages=args.pages,
        max_depth=args.max_depth,
        min_confidence=args.min_confidence,
        headings_only=args.headings_only,
        use_cache=not args.no_cache,
        cache_dir=args.cache_dir,
    )
    proposed = flatten(result["entries"])
    matched = match_entries(proposed, reference, args.tolerance)

    level_correct = level_matches(matched, proposed, reference)
    link_correct = sum(1 for _, _, _, distance in matched if distance <= args.tolerance)
    complete_correct = complete_matches(matched, proposed, reference, args.tolerance)
    record = {
        "file": str(path),
        "name": path.name,
        "bookid": path.stem,
        "proposed": len(proposed),
        "reference": len(reference),
        "title": len(matched),
        "link": link_correct,
        "level": level_correct,
        "complete": complete_correct,
        "toc_pages": result["toc_pages"],
        "mapping": result["page_mapping"]["source"],
        "unmatched": [
            proposal["title"]
            for index, proposal in enumerate(proposed)
            if index not in {item[0] for item in matched}
        ],
        "title_fuzzy": 0,
        "funnel": None,
        "recall_buckets": None,
        "subtree_audit": None,
    }
    if args.dump_confidence is not None:
        matched_proposed = {item[0] for item in matched}
        corpus = "icdar" if args.icdar_xml is not None else "calibre"
        record["confidence_rows"] = [
            {
                "book": f"{corpus}:{path.stem}",
                "corpus": corpus,
                "title": entry["title"],
                "page": entry["page_number"],
                "level": entry["level"],
                "tier": entry.get("provenance"),
                "bucket": entry.get("bucket"),
                "confidence": entry.get("confidence"),
                "level_confidence": entry.get("level_confidence"),
                "matched": index in matched_proposed,
            }
            for index, entry in enumerate(proposed)
        ]
    if not args.diagnostics:
        return record

    stats = result.get("stats") or {}
    fuzzy_matched = match_entries_fuzzy(proposed, reference, args.tolerance)
    kept_origins = stats.get("kept_origins") or {}
    raw_parsed = stats.get("raw_parsed") or []
    parsed_titles = [pair[0] for pair in raw_parsed]
    raw_pages = [pair[1] for pair in raw_parsed]
    proposed_count = stats.get("kept", len(proposed))
    parsed_count = stats.get("parsed_entries", 0)
    mapped_count = stats.get("mapped_entries", 0)
    kept_from_toc = kept_origins.get("toc_matched", 0) + kept_origins.get(
        "toc_unmatched", 0
    )
    first_toc_header = stats.get("first_toc_header", "")
    funnel = {
        "detected_toc_pages": len(result["toc_pages"]),
        "parsed_count": parsed_count,
        "post_map_count": mapped_count,
        "post_conf_count": stats.get("matched", 0),
        "proposed_count": proposed_count,
        "reference_count": len(reference),
        "max_fuzzy_title_overlap": max_fuzzy_overlap(proposed, reference),
        "monotonic_ratio": round(monotonic_ratio(proposed), 4),
        "first_toc_header": first_toc_header,
        "toc_source_ratio": round(kept_from_toc / max(proposed_count, 1), 4),
        "mapped_to_parsed_ratio": round(mapped_count / max(parsed_count, 1), 4),
        "non_toc_list_hit": non_toc_list_header(first_toc_header),
        "raw_parsed_monotonic_ratio": round(pages_monotonic_ratio(raw_pages), 4),
        "len_ratio": round(title_length_ratio(proposed, reference), 4),
        "internal_digit_ratio": round(interior_digit_ratio(parsed_titles), 4),
        "max_token_containment": max_token_containment(proposed, reference),
        "empty_folded_ref_ratio": round(empty_folded_ratio(reference), 4),
    }
    record["title_fuzzy"] = len(fuzzy_matched)
    record["funnel"] = funnel
    record["pipeline"] = stats.get("pipeline")
    record["min_record_confidence"] = stats.get("min_record_confidence")
    record["record_origins"] = stats.get("record_origins") or {}
    record["pre_record_drops"] = stats.get("pre_record_drops") or {}

    drops = stats.get("drop_audit") or []
    by_origin: Counter[str] = Counter()
    origin_precision: dict[str, list[int]] = {}
    for origin in ("toc_matched", "toc_unmatched", "heading_only"):
        subset = [
            {"title": drop["title"], "page_number": drop["page_number"]}
            for drop in drops
            if drop["origin"] == origin
        ]
        by_origin[origin] = len(subset)
        matched_drops = match_entries(subset, reference, args.tolerance)
        origin_precision[origin] = [len(matched_drops), len(subset)]
    by_tier: Counter[str] = Counter()
    tier_drop_precision: dict[str, list[int]] = {}
    for tier in sorted({drop.get("provenance") or "none" for drop in drops}):
        subset = [
            {"title": drop["title"], "page_number": drop["page_number"]}
            for drop in drops
            if (drop.get("provenance") or "none") == tier
        ]
        by_tier[tier] = len(subset)
        matched_drops = match_entries(subset, reference, args.tolerance)
        tier_drop_precision[tier] = [len(matched_drops), len(subset)]
    record["drop_audit"] = {
        "total": len(drops),
        "reconciled": funnel["post_conf_count"],
        "by_reason": dict(Counter(drop["reason"] for drop in drops)),
        "by_origin": dict(by_origin),
        "origin_precision": origin_precision,
        "by_tier": dict(by_tier),
        "tier_precision": tier_drop_precision,
        "depth_clamped": sum(
            1
            for drop in drops
            if max(drop.get("toc_level") or 0, drop.get("heading_level") or 0)
            > args.max_depth
        ),
    }

    kept_tiers: Counter[str] = Counter()
    kept_tier_matched: Counter[str] = Counter()
    matched_proposed = {item[0] for item in matched}
    for index, entry in enumerate(proposed):
        tier = entry.get("provenance") or "none"
        kept_tiers[tier] += 1
        if index in matched_proposed:
            kept_tier_matched[tier] += 1
    record["tier_audit"] = {
        tier: [kept_tier_matched[tier], kept_tiers[tier]] for tier in kept_tiers
    }
    bands: dict[str, list[int]] = {"high": [0, 0], "medium": [0, 0], "low": [0, 0]}
    for proposed_index, reference_index, _, distance in matched:
        if distance > args.tolerance:
            continue
        value = proposed[proposed_index].get("level_confidence")
        if value is None:
            continue
        band = "high" if value >= 0.8 else "medium" if value >= 0.5 else "low"
        bands[band][1] += 1
        if _levels_align(
            proposed_index,
            reference_index,
            proposed,
            reference,
            {item[0] for item in matched},
            {item[1] for item in matched},
        ):
            bands[band][0] += 1
    record["level_confidence_audit"] = bands

    recovered = stats.get("recovered_audit") or []
    recovered_by_origin: Counter[str] = Counter()
    recovered_precision: dict[str, list[int]] = {}
    for origin in ("toc_matched", "toc_unmatched"):
        subset = [
            {"title": entry["title"], "page_number": entry["page_number"]}
            for entry in recovered
            if entry["origin"] == origin
        ]
        recovered_by_origin[origin] = len(subset)
        matched_recovered = match_entries(subset, reference, args.tolerance)
        recovered_precision[origin] = [len(matched_recovered), len(subset)]
    record["recovered_audit"] = {
        "total": len(recovered),
        "by_origin": dict(recovered_by_origin),
        "origin_precision": recovered_precision,
    }

    subtree = stats.get("subtree_induced") or {}
    subtree_added = [
        {"title": entry["title"], "page_number": entry["page_number"]}
        for entry in subtree.get("added") or []
    ]
    matched_subtree = match_entries(subtree_added, reference, args.tolerance)
    record["subtree_audit"] = {
        "total": len(subtree_added),
        "matched": len(matched_subtree),
        "parents": subtree.get("parents", 0),
        "chapters": subtree.get("chapters", 0),
        "tier": subtree.get("tier"),
    }

    if args.icdar_xml is None:
        matched_reference = {item[1] for item in matched}
        fuzzy_reference = {item[1] for item in fuzzy_matched}
        reference_depth = max((entry["level"] for entry in reference), default=0)
        parsed_depth = stats.get("parsed_depth", 0)
        buckets: Counter[int] = Counter()
        for reference_index in range(len(reference)):
            if reference_index in matched_reference:
                continue
            buckets[
                recall_bucket(
                    fuzzy_matched=reference_index in fuzzy_reference,
                    detected_toc=bool(result["toc_pages"]),
                    post_conf_count=funnel["post_conf_count"],
                    proposed_count=funnel["proposed_count"],
                    parsed_count=funnel["parsed_count"],
                    parsed_depth=parsed_depth,
                    reference_depth=reference_depth,
                )
            ] += 1
        record["recall_buckets"] = [buckets.get(key, 0) for key in (1, 2, 3, 4)]

        missed = [
            index for index in range(len(reference)) if index not in matched_reference
        ]
        drop_entries = [
            {"title": drop["title"], "page_number": drop["page_number"]}
            for drop in drops
        ]
        subset_reference = [reference[index] for index in missed]
        attributed = {
            missed[reference_index]
            for _, reference_index, _, _ in match_entries(
                drop_entries, subset_reference, args.tolerance
            )
        }
        detected = bool(result["toc_pages"])
        v2: Counter[str] = Counter()
        numbered = 0
        numbered_total = 0
        for reference_index in missed:
            entry = reference[reference_index]
            if reference_index in fuzzy_reference:
                key = "4"
            elif not detected:
                key = (
                    "1"
                    if funnel["post_conf_count"] > funnel["proposed_count"]
                    else "3_no_toc"
                )
            elif funnel["parsed_count"] == 0:
                key = "3_not_parsed"
            elif entry["level"] > parsed_depth:
                key = "2"
                numbered_total += 1
                if has_hierarchical_number(entry["title"]):
                    numbered += 1
            elif reference_index in attributed:
                key = "3_dropped"
            else:
                key = "3_other"
            v2[key] += 1
        record["recall_v2"] = {
            "1": v2["1"],
            "2": v2["2"],
            "3_no_toc": v2["3_no_toc"],
            "3_not_parsed": v2["3_not_parsed"],
            "3_dropped": v2["3_dropped"],
            "3_other": v2["3_other"],
            "4": v2["4"],
            "numbered": numbered,
            "numbered_total": numbered_total,
        }
    return record


def render_book(
    record: dict[str, Any], verbose: bool, diagnostics: bool = False
) -> list[str]:
    lines = [
        record["name"],
        (
            f"  proposed {record['proposed']}  reference {record['reference']}  "
            f"matched {record['title']}  toc {record['toc_pages']}  "
            f"mapping {record['mapping']}"
        ),
    ]
    for measure in ("title", "link", "level", "complete"):
        precision, recall, f1 = prf(
            record[measure], record["proposed"], record["reference"]
        )
        lines.append(f"  {measure:<9} P {precision:.3f}  R {recall:.3f}  F1 {f1:.3f}")
    if diagnostics:
        precision, recall, f1 = prf(
            record["title_fuzzy"], record["proposed"], record["reference"]
        )
        lines.append(
            f"  {'title_fuzzy':<9} P {precision:.3f}  R {recall:.3f}  F1 {f1:.3f}"
        )
        funnel = record["funnel"]
        lines.append(
            f"  funnel {record['bookid']} toc_pages={funnel['detected_toc_pages']} "
            f"parsed={funnel['parsed_count']} mapped={funnel['post_map_count']} "
            f"reconciled={funnel['post_conf_count']} "
            f"proposed={funnel['proposed_count']} "
            f"reference={funnel['reference_count']} "
            f"max_fuzzy={funnel['max_fuzzy_title_overlap']:.3f} "
            f"monotonic={funnel['monotonic_ratio']:.3f}"
        )
    if verbose and record["unmatched"]:
        lines.append("  unmatched proposed:")
        for title in record["unmatched"][:20]:
            lines.append(f"    - {title}")
    return lines


_ZERO_LABELS = {
    "a": "mapping or confidence cascade",
    "b": "likely false-positive ToC detection",
    "c": "OCR noise or prefix mismatch",
    "d": "column split or other",
}

_ZERO_V2_LABELS = {
    "0": "no ToC detected",
    "a": "mapping or reconciliation collapse",
    "b": "non-ToC list or non-monotonic raw parse",
    "c": "OCR noise or prefix mismatch",
    "d1": "non-Latin title erasure",
    "d2": "merged multi-column rows",
    "d3": "truncated or wrapped titles",
    "d4": "other",
}

_RECALL_LABELS = {
    1: "no printed ToC, heading proposals pruned",
    2: "printed ToC parsed shallower than reference",
    3: "no usable printed ToC (detection or parse)",
    4: "fuzzy match, strict title tier failed",
}

_RECALL_V2_KEYS = (
    ("1", "(1) no printed ToC, heading proposals pruned"),
    ("2", "(2) ref entry deeper than parsed depth"),
    ("3_no_toc", "(3) no ToC detected"),
    ("3_not_parsed", "(3) ToC detected but nothing parsed"),
    ("3_dropped", "(3) ToC parsed, entry matches a post-reconcile drop"),
    ("3_other", "(3) ToC parsed, residual"),
    ("4", "(4) fuzzy match, strict title tier failed"),
)


def _count_line(label: str, count: int) -> str:
    return f"  {label}: {count}"


def dispersion_lines(records: list[dict[str, Any]]) -> list[str]:
    """Render per-book dispersion next to the corpus aggregate.

    A book is counted as improved or regressed when its own title F1 sits
    above or below the corpus micro F1, so one outlier book is visible
    instead of being averaged away. The precision drop is measured from the
    corpus micro precision down to the worst book, clamped at zero, and
    macro book F1 is the unweighted mean of the per-book F1 values.
    """
    if not records:
        return []
    proposed = sum(record["proposed"] for record in records)
    reference = sum(record["reference"] for record in records)
    correct = sum(record["title"] for record in records)
    micro_precision, _, micro_f1 = prf(correct, proposed, reference)
    books = [
        (
            record["bookid"],
            *prf(record["title"], record["proposed"], record["reference"]),
        )
        for record in records
        if record["reference"] > 0
    ]
    improved = sum(1 for _, _, _, f1 in books if f1 > micro_f1)
    regressed = sum(1 for _, _, _, f1 in books if f1 < micro_f1)
    worst_drop = 0.0
    worst_book = "-"
    for bookid, precision, _, _ in books:
        drop = max(0.0, micro_precision - precision)
        if drop > worst_drop:
            worst_drop = drop
            worst_book = bookid
    macro_f1 = sum(f1 for _, _, _, f1 in books) / len(books) if books else 0.0
    return [
        "",
        "Per-book dispersion (title metric, books relative to the corpus micro F1)",
        f"  books improved  {improved}",
        f"  books regressed {regressed}",
        (
            f"  max single-book precision drop {worst_drop:.3f} "
            f"(worst book {worst_book})"
        ),
        f"  macro book F1   {macro_f1:.3f}",
    ]


def render_aggregate(
    records: list[dict[str, Any]], diagnostics: bool = False, icdar: bool = False
) -> list[str]:
    """Render micro-averaged metrics over every evaluated book."""
    proposed = sum(record["proposed"] for record in records)
    reference = sum(record["reference"] for record in records)
    lines = [
        "",
        f"Aggregate over {len(records)} books "
        f"({proposed} proposed entries, {reference} reference entries)",
        f"  {'metric':<9} {'P':>7} {'R':>7} {'F1':>7}",
    ]
    for measure in ("title", "link", "level", "complete"):
        correct = sum(record[measure] for record in records)
        precision, recall, f1 = prf(correct, proposed, reference)
        lines.append(f"  {measure:<9} {precision:>7.3f} {recall:>7.3f} {f1:>7.3f}")
    lines.extend(dispersion_lines(records))
    if not diagnostics:
        return lines

    fuzzy = sum(record["title_fuzzy"] for record in records)
    precision, recall, f1 = prf(fuzzy, proposed, reference)
    lines.append(f"  {'title_fuzzy':<9} {precision:>7.3f} {recall:>7.3f} {f1:>7.3f}")
    title = sum(record["title"] for record in records)
    link = sum(record["link"] for record in records)
    level = sum(record["level"] for record in records)
    lines.append("")
    lines.append("Conditional metrics (ratio of end-to-end counts)")
    lines.append(f"  link | title   {link / title if title else 0.0:.3f}")
    lines.append(f"  level | title  {level / title if title else 0.0:.3f}")

    zeros = [record for record in records if record["title"] == 0]
    buckets: dict[str, list[str]] = {key: [] for key in ("a", "b", "c", "d")}
    for record in zeros:
        buckets[zero_score_bucket(record["funnel"])].append(record["bookid"])
    lines.append("")
    lines.append(f"Zero-title books: {len(zeros)}")
    for key in ("a", "b", "c", "d"):
        ids = buckets[key]
        shown = f"  [{', '.join(ids[:5])}]" if ids else ""
        lines.append(f"  ({key}) {_ZERO_LABELS[key]}: {len(ids)}{shown}")

    v2_buckets: dict[str, list[dict[str, Any]]] = {}
    for record in zeros:
        v2_buckets.setdefault(zero_score_bucket_v2(record), []).append(record)
    lines.append("")
    lines.append("Zero-title partition v2 (no-ToC books split out first)")
    for key in ("0", "a", "b", "c", "d1", "d2", "d3", "d4"):
        count = len(v2_buckets.get(key, []))
        lines.append(f"  ({key}) {_ZERO_V2_LABELS[key]}: {count}")

    if not icdar and zeros:
        lines.append("")
        lines.append("Zero-title Calibre books")
        lines.append(
            "  book_id | toc | parsed | mapped | reconciled | proposed | ref | "
            "first_header"
        )
        for record in zeros:
            funnel = record["funnel"]
            header = funnel["first_toc_header"] or "-"
            lines.append(
                f"  {record['bookid']} | {funnel['detected_toc_pages']} | "
                f"{funnel['parsed_count']} | {funnel['post_map_count']} | "
                f"{funnel['post_conf_count']} | {funnel['proposed_count']} | "
                f"{funnel['reference_count']} | {header}"
            )

    if icdar:
        sample = [
            record for record in zeros if record["funnel"]["detected_toc_pages"] > 0
        ][:10]
        lines.append("")
        lines.append(f"ICDAR detected-but-zero sample ({len(sample)})")
        lines.append(
            "  book_id | bucket | toc | parsed | mapped | proposed | ref | "
            "raw_mono | len_ratio | int_digits | contain | empty_ref | fuzzy"
        )
        for record in sample:
            funnel = record["funnel"]
            lines.append(
                f"  {record['bookid']} | {zero_score_bucket_v2(record)} | "
                f"{funnel['detected_toc_pages']} | {funnel['parsed_count']} | "
                f"{funnel['post_map_count']} | {funnel['proposed_count']} | "
                f"{funnel['reference_count']} | "
                f"{funnel['raw_parsed_monotonic_ratio']:.3f} | "
                f"{funnel['len_ratio']:.2f} | {funnel['internal_digit_ratio']:.3f} | "
                f"{funnel['max_token_containment']:.3f} | "
                f"{funnel['empty_folded_ref_ratio']:.3f} | "
                f"{funnel['max_fuzzy_title_overlap']:.3f}"
            )

    decomposed = [record for record in records if record["recall_buckets"] is not None]
    if decomposed:
        totals = [
            sum(record["recall_buckets"][index] for record in decomposed)
            for index in range(4)
        ]
        lines.append("")
        lines.append(f"Recall decomposition (missed reference entries: {sum(totals)})")
        for index, total in enumerate(totals, start=1):
            lines.append(f"  ({index}) {_RECALL_LABELS[index]}: {total}")

    v2_records = [record for record in records if record.get("recall_v2") is not None]
    if v2_records:
        v2_totals = {
            key: sum(record["recall_v2"][key] for record in v2_records)
            for key, _ in _RECALL_V2_KEYS
        }
        lines.append("")
        lines.append(
            "Recall decomposition v2 (entry-level depth; missed reference "
            f"entries: {sum(v2_totals.values())})"
        )
        for key, label in _RECALL_V2_KEYS:
            lines.append(f"  {label}: {v2_totals[key]}")
        numbered = sum(record["recall_v2"]["numbered"] for record in v2_records)
        numbered_total = sum(
            record["recall_v2"]["numbered_total"] for record in v2_records
        )
        share = numbered / numbered_total if numbered_total else 0.0
        lines.append(
            f"  numbered-subsection share of (2): {share:.3f} "
            f"({numbered}/{numbered_total})"
        )

    audited = [record for record in records if record.get("drop_audit") is not None]
    if audited:
        total = sum(record["drop_audit"]["total"] for record in audited)
        reconciled = sum(record["drop_audit"]["reconciled"] for record in audited)
        reasons: Counter[str] = Counter()
        origins: Counter[str] = Counter()
        precision_matched: Counter[str] = Counter()
        precision_total: Counter[str] = Counter()
        for record in audited:
            audit = record["drop_audit"]
            reasons.update(audit["by_reason"])
            origins.update(audit["by_origin"])
            for origin, (matched_count, total_count) in audit[
                "origin_precision"
            ].items():
                precision_matched[origin] += matched_count
                precision_total[origin] += total_count
        depth_clamped = sum(record["drop_audit"]["depth_clamped"] for record in audited)
        lines.append("")
        lines.append(
            f"Drop audit (reconciled -> proposed): {total} of {reconciled} dropped"
        )
        lines.append(
            f"  by reason: min_confidence {reasons.get('min_confidence', 0)}  "
            f"max_depth {reasons.get('max_depth', 0)}"
        )
        lines.append(
            f"  by origin: toc_matched {origins.get('toc_matched', 0)}  "
            f"toc_unmatched {origins.get('toc_unmatched', 0)}  "
            f"heading_only {origins.get('heading_only', 0)}"
        )
        lines.append("  title precision of dropped records (strict tier):")
        for origin in ("toc_matched", "toc_unmatched", "heading_only"):
            count = precision_total[origin]
            matched_count = precision_matched[origin]
            precision = matched_count / count if count else 0.0
            lines.append(
                f"    {origin:<14} P {precision:.3f} ({matched_count}/{count})"
            )
        lines.append(f"  dropped records above max depth: {depth_clamped}")
        pre_drops: Counter[str] = Counter()
        for record in audited:
            pre_drops.update(record.get("pre_record_drops") or {})
        if pre_drops:
            shown_drops = "  ".join(
                f"{key} {pre_drops[key]}" for key in sorted(pre_drops)
            )
            lines.append(f"  losses before records: {shown_drops}")
        pipelines: Counter[str] = Counter(record.get("pipeline") for record in audited)
        shown = "  ".join(
            f"{key} {pipelines[key]}"
            for key in (
                "reconcile",
                "snap",
                "heading-fallback",
                "headings-only",
                "heading-only",
            )
            if pipelines[key]
        )
        lines.append(f"  books by pipeline: {shown}")
        confidences = [
            record["min_record_confidence"]
            for record in audited
            if record.get("min_record_confidence") is not None
        ]
        if confidences:
            lines.append(
                f"  lowest record confidence across books: {min(confidences):.3f}"
            )
        if total == 0:
            lines.append("  no records fell below the confidence threshold")

    tier_records = [record for record in records if record.get("tier_audit")]
    if tier_records:
        kept_tiers: Counter[str] = Counter()
        kept_matched: Counter[str] = Counter()
        for record in tier_records:
            for tier, (matched_count, total_count) in record["tier_audit"].items():
                kept_tiers[tier] += total_count
                kept_matched[tier] += matched_count
        lines.append("")
        lines.append("Provenance tiers (kept entries, strict title tier)")
        lines.append(f"  {'tier':<34} {'kept':>7} {'matched':>8} {'P':>7}")
        for tier in sorted(kept_tiers, key=lambda name: (-kept_tiers[name], name)):
            total = kept_tiers[tier]
            matched_count = kept_matched[tier]
            lines.append(
                f"  {tier:<34} {total:>7} {matched_count:>8} "
                f"{matched_count / total if total else 0.0:>7.3f}"
            )
        dropped_tiers: Counter[str] = Counter()
        dropped_matched: Counter[str] = Counter()
        for record in tier_records:
            audit = record["drop_audit"]
            for tier, (matched_count, total_count) in audit["tier_precision"].items():
                dropped_tiers[tier] += total_count
                dropped_matched[tier] += matched_count
        if dropped_tiers:
            lines.append("  dropped by the gate:")
            for tier in sorted(
                dropped_tiers, key=lambda name: (-dropped_tiers[name], name)
            ):
                total = dropped_tiers[tier]
                matched_count = dropped_matched[tier]
                lines.append(
                    f"  {tier:<34} {total:>7} {matched_count:>8} "
                    f"{matched_count / total if total else 0.0:>7.3f}"
                )

    level_bands = [record for record in records if record.get("level_confidence_audit")]
    if level_bands:
        band_totals: dict[str, list[int]] = {
            "high": [0, 0],
            "medium": [0, 0],
            "low": [0, 0],
        }
        for record in level_bands:
            for band, (correct, total) in record["level_confidence_audit"].items():
                band_totals[band][0] += correct
                band_totals[band][1] += total
        lines.append("")
        lines.append("Level confidence split (matched entries, level-aligned share)")
        for band in ("high", "medium", "low"):
            correct, total = band_totals[band]
            share = correct / total if total else 0.0
            lines.append(f"  {band:<7} {share:.3f} ({correct}/{total})")

    recovered = [
        record for record in records if record.get("recovered_audit") is not None
    ]
    if recovered:
        recovered_total = sum(
            record["recovered_audit"]["total"] for record in recovered
        )
    else:
        recovered_total = 0
    if recovered_total:
        recovered_origins: Counter[str] = Counter()
        recovered_matched: Counter[str] = Counter()
        recovered_count: Counter[str] = Counter()
        for record in recovered:
            audit = record["recovered_audit"]
            recovered_origins.update(audit["by_origin"])
            for origin, (matched_count, total_count) in audit[
                "origin_precision"
            ].items():
                recovered_matched[origin] += matched_count
                recovered_count[origin] += total_count
        lines.append("")
        lines.append(
            "Recovered audit (post-reconcile corroboration): "
            f"{recovered_total} recovered"
        )
        lines.append(
            f"  by origin: toc_matched {recovered_origins.get('toc_matched', 0)}  "
            f"toc_unmatched {recovered_origins.get('toc_unmatched', 0)}"
        )
        lines.append("  title precision of recovered records (strict tier):")
        for origin in ("toc_matched", "toc_unmatched"):
            count = recovered_count[origin]
            matched_count = recovered_matched[origin]
            precision = matched_count / count if count else 0.0
            lines.append(
                f"    {origin:<14} P {precision:.3f} ({matched_count}/{count})"
            )

    induced = [record for record in records if record.get("subtree_audit")]
    induced_total = sum(record["subtree_audit"]["total"] for record in induced)
    if induced_total:
        induced_matched = sum(record["subtree_audit"]["matched"] for record in induced)
        parents = sum(record["subtree_audit"]["parents"] for record in induced)
        tiers = Counter(
            tuple(record["subtree_audit"]["tier"])
            for record in induced
            if record["subtree_audit"]["tier"]
        )
        lines.append("")
        lines.append(
            "Subtree induction (chapter-bounded numbered sub-headings): "
            f"{induced_total} added"
        )
        books = sum(
            1 for record in induced if record["subtree_audit"]["tier"] is not None
        )
        lines.append(f"  books with a selected tier: {books}")
        lines.append(f"  parent entries considered: {parents}")
        if tiers:
            shown = "  ".join(
                f"(size {tier[0]}, bold {tier[1]}) x{count}"
                for tier, count in tiers.most_common()
            )
            lines.append(f"  tiers: {shown}")
        precision = induced_matched / induced_total if induced_total else 0.0
        lines.append(
            "  title precision of induced sub-entries (strict tier): "
            f"P {precision:.3f} ({induced_matched}/{induced_total})"
        )
    return lines


def evaluate_safe(
    item: tuple[Path, argparse.Namespace],
) -> tuple[dict[str, Any] | None, str | None]:
    """Evaluate one book, returning (record, error message) instead of raising."""
    path, args = item
    try:
        return evaluate_book(path, args), None
    except Exception as exc:  # keep going, one bad book must not stop the run
        return None, f"{path.name}: {exc}"


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        pdfs = collect_pdfs(args.paths)
    except AppError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if args.holdout is not None:
        try:
            corpus = "calibre" if args.icdar_xml is None else "icdar"
            pdfs = apply_split(pdfs, load_split(args.holdout), args.split_mode, corpus)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
    if args.limit:
        pdfs = pdfs[: args.limit]

    work = [(path, args) for path in pdfs]
    jobs = max(1, args.jobs)

    records: list[dict[str, Any]] = []
    errors = 0
    skipped = 0

    def consume(results: Iterable[Any]) -> None:
        """Print each finished book as soon as it is available, in input order."""
        nonlocal errors, skipped
        for _path, (record, error) in zip(pdfs, results, strict=False):
            if error is not None:
                errors += 1
                print(f"Error: {error}", file=sys.stderr)
                continue
            if record is None:
                skipped += 1
                continue
            records.append(record)
            for line in render_book(record, args.verbose, args.diagnostics):
                print(line)

    if jobs == 1:
        consume(evaluate_safe(item) for item in work)
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as pool:
            futures = [pool.submit(evaluate_safe, item) for item in work]
            consume(future.result() for future in futures)

    if not records:
        print("No PDFs were evaluated.", file=sys.stderr)
        return 1
    if args.dump_confidence is not None:
        with args.dump_confidence.open("w", encoding="utf-8") as handle:
            for record in records:
                for row in record.get("confidence_rows") or []:
                    handle.write(json.dumps(row, sort_keys=True) + "\n")
    for line in render_aggregate(records, args.diagnostics, args.icdar_xml is not None):
        print(line)
    if errors or skipped:
        print(
            f"\nSkipped {skipped} PDFs without enough outline entries, "
            f"{errors} unreadable.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
