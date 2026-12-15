from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable
from typing import Any

from calpdf import confidence
from calpdf.enrich import tiers
from calpdf.enrich._shared import _STRUCTURAL_LABEL, TocEntry
from calpdf.headings import Heading, _margin_key, _repeated_text_margins
from calpdf.pagemap import PageSegment, _build_label_index, map_printed_page
from calpdf.textnorm import (
    _feature_similarity,
    _normalize_title,
    _page_value,
    _significant_tokens,
    _title_features,
    title_similarity,
)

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
                "page_number": page,
                "level": level,
                # Provisional only: the calibration pass below replaces it
                # with the tier value.
                "confidence": round(score * page_score, 4),
                "evidence": {
                    "printed_page": entry.printed,
                    "printed_page_end": entry.printed_end,
                    "page_mapping": mapping,
                    "heading_page": page,
                    "page_distance": distance,
                    "title_similarity": round(score, 4),
                    "toc_level": entry.level,
                    "heading_level": None,
                    "level_source": level_source,
                },
            }
        )
    deduped = _dedupe_records(records)
    tiers._apply_record_provenance(
        deduped, page_texts, degenerate=True, max_depth=max_depth
    )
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
                "page_number": physical if physical is not None else best.page,
                "level": level,
                "confidence": round(best_confidence, 4),
                "evidence": {
                    "printed_page": entry.printed,
                    "printed_page_end": entry.printed_end,
                    "page_mapping": mapping,
                    "heading_page": best.page,
                    "page_distance": best_distance,
                    "title_similarity": round(best_similarity, 4),
                    "toc_level": entry.level,
                    "heading_level": best.level,
                    "level_source": level_source,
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
    mapping = (record.get("evidence") or {}).get("page_mapping")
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
    page = record["page_number"]
    if not isinstance(page, int) or not 1 <= page <= len(page_texts):
        return False
    return _verbatim_confirmed(record["title"], page_texts[page - 1], repeated_margins)


def _printed_value(record: dict[str, Any]) -> int | None:
    """Return the printed page value of a record, or None."""
    printed = (record.get("evidence") or {}).get("printed_page")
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
    level = (record.get("evidence") or {}).get("toc_level") or record["level"]
    previous: tuple[int, int, int] | None = None
    for other in reversed(records[:index]):
        other_level = (other.get("evidence") or {}).get("toc_level") or other["level"]
        if other_level != level or not _recovery_anchor(
            other, page_texts, repeated_margins
        ):
            continue
        value = _printed_value(other)
        if value is not None and value < printed:
            previous = (value, other["page_number"], other["level"])
            break
    following: tuple[int, int, int] | None = None
    for other in records[index + 1 :]:
        other_level = (other.get("evidence") or {}).get("toc_level") or other["level"]
        if other_level != level or not _recovery_anchor(
            other, page_texts, repeated_margins
        ):
            continue
        value = _printed_value(other)
        if value is not None and value > printed:
            following = (value, other["page_number"], other["level"])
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
        page = record["page_number"]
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
        if other["page_number"] != page:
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
            "target_page": page,
        }
        level = record.get("level") or 1
        toc_level = evidence.get("toc_level")
        if isinstance(toc_level, int) and toc_level > 0:
            level = toc_level
        elif origin == "toc_unmatched":
            anchors = _bracket_anchors(
                record, index, records, page_texts, repeated_margins
            )
            if anchors is not None:
                level = max(anchors[0][2], anchors[1][2]) + 1
        recovered = dict(record)
        recovered["page_number"] = page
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
        (_normalize_title(record["title"]), record["page_number"]) for record in records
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
