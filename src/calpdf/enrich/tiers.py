from __future__ import annotations

import re
from collections import Counter
from typing import Any

from calpdf import confidence
from calpdf.enrich import reconcile
from calpdf.headings import (
    Heading,
    _heading_output_level,
    _heading_validated,
    _major_heading_levels,
    _repeated_text_margins,
)
from calpdf.textnorm import _normalize_title, _prefix_depth, _roman_to_int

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
    evidence["calibration_bucket"] = bucket
    record["confidence"] = confidence.confidence_for(tier, bucket)
    record["level_confidence"] = confidence.level_confidence(
        str(evidence.get("level_source") or "toc-indent"),
        int(record.get("level") or 1),
        max_depth,
        evidence.get("toc_level"),
        evidence.get("heading_level"),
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
            printed = reconcile._printed_value(record)
            page = record.get("page_number")
            if printed is not None and isinstance(page, int):
                offsets.append(page - printed)
        median = confidence.median_offset(offsets)
        residuals: list[int | None] = []
        for record in records:
            printed = reconcile._printed_value(record)
            page = record.get("page_number")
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
            if reconcile._record_origin(record) not in ("toc_matched", "toc_unmatched"):
                continue
            residual = residuals[index]
            score = float(evidence.get("title_similarity") or 0.0)
            evidence["book_median_offset"] = median
            evidence["offset_residual"] = residual
            evidence["offset_bracketed"] = bracketed[index]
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
        origin = reconcile._record_origin(record)
        if origin in ("heading_only", "subtree"):
            continue
        mapped = origin == "toc_matched"
        page = record.get("page_number")
        verbatim = (
            mapped
            and isinstance(page, int)
            and 1 <= page <= len(page_texts)
            and reconcile._verbatim_confirmed(
                record["title"], page_texts[page - 1], repeated
            )
        )
        similarity = float(evidence.get("title_similarity") or 0.0)
        evidence["body_confirmed"] = verbatim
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
            "page_number": heading.page,
            "level": level,
            "confidence": confidence.confidence_for(provenance, bucket),
            "evidence": {
                "printed_page": None,
                "printed_page_end": None,
                "page_mapping": "heading-only",
                "heading_page": heading.page,
                "page_distance": 0,
                "title_similarity": 1.0,
                "toc_level": None,
                "heading_level": heading.level,
                "level_source": "heading-only",
                "heading_cadence": round(cadence, 4) if cadence is not None else None,
                "numbered_run": run,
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
            "page_number": record["page_number"],
            "children": [],
            "confidence": record["confidence"],
            "level_confidence": record.get("level_confidence"),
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
