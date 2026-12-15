from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from calpdf import confidence
from calpdf.document import Line, Span, _merge_lines
from calpdf.enrich._shared import TocEntry
from calpdf.enrich.merge import _flatten_tree
from calpdf.enrich.reconcile import _record_origin, _recovery_title_plausible
from calpdf.headings import (
    Heading,
    _heading_validated,
    _looks_like_heading_text,
    _repeated_margin_text,
)
from calpdf.textnorm import _DOT_RUN, _normalize_title, title_similarity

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
    page = evidence.get("heading_page")
    level = evidence.get("heading_level")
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
    parents.sort(key=lambda item: (item[0]["page_number"], item[1]))
    unique: list[tuple[dict[str, Any], int]] = []
    seen_pages: set[int] = set()
    for entry, level in parents:
        page = entry["page_number"]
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
        start = entry["page_number"]
        end = (
            parents[index + 1][0]["page_number"]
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
        start = entry["page_number"]
        end = (
            parents[index + 1][0]["page_number"]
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
        "page_number": candidate.page,
        "children": [],
        "confidence": confidence.confidence_for(provenance, bucket),
        "level_confidence": confidence.level_confidence(
            "subtree-numbering", level, max_depth
        ),
        "evidence": {
            "printed_page": None,
            "printed_page_end": None,
            "page_mapping": "subtree-induction",
            "heading_page": candidate.page,
            "page_distance": 0,
            "title_similarity": 1.0,
            "toc_level": None,
            "heading_level": None,
            "level_source": "subtree-numbering",
            "provenance": provenance,
            "calibration_bucket": bucket,
            "subtree": {
                "parent_title": parent["title"],
                "parent_page": parent["page_number"],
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
        if child["page_number"] > node["page_number"]:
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
            entry["page_number"]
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
            "page_number": node["page_number"],
            "level": node["evidence"]["subtree"]["level"],
            "parent_title": node["evidence"]["subtree"]["parent_title"],
            "parent_page": node["evidence"]["subtree"]["parent_page"],
            "number": node["evidence"]["subtree"]["number"],
            "tier": node["evidence"]["subtree"]["tier"],
        }
        for node in added
    ]
    return added, summary
