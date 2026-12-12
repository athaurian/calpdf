"""Provenance-tiered confidence for enriched ToC entries.

The old model mixed every entry on one linear score, ``0.6 * title +
0.3 * page + 0.1 * level``, and added path floors of ``0.8`` on the snap and
heading paths. Measured on the corpora, that score is not ordinal across
paths: snap entries below ``0.2`` were 57 percent correct while heading
entries at ``0.6`` to ``0.8`` were 0.5 to 1 percent correct. A single
threshold therefore cannot separate the two populations.

This module separates provenance first and calibrates inside each tier
second. The tier names describe where an entry's page evidence came from:

``reconciled_confirmed``
    Printed ToC line, mapped page, and the title is confirmed verbatim (or
    by a full token window) on that page.
``reconciled_mapped``
    Printed ToC line with a verified page-label or printed-number segment
    mapping, but no body-text confirmation.
``snapped_consistent``
    Printed ToC line snapped to a body line within two pages of the book's
    median ToC-to-body offset, or bracketed by consistent siblings.
``snapped_isolated``
    Snapped line with no consistent offset and no bracket.
``heading_cohort_digital``
    Born-digital typographic heading whose font-size tier sits at book
    cadence (roughly 0.02 to 0.5 headings per page).
``heading_fallback_structured``
    Degenerate (text-only) heading in a monotonic numbered run of at least
    three members.
``heading_fallback_unstructured``
    Isolated degenerate heading. Hard-capped below 0.5 so the default
    threshold prunes the near-zero-precision tail.

Within a tier only features that were measured monotone inside that tier are
scored, in three or four coarse buckets. Each bucket maps to an empirical
precision estimate, shrunk conservatively toward the tier prior and fitted
on the dev split by book (see ``tools/calibrate-confidence.py``). The table
below is the frozen result of that fit. Entries never fall back to a
cross-path blend.
"""

from __future__ import annotations

from typing import Optional, Sequence

from calpdf.textnorm import _prefix_depth

RECONCILED_CONFIRMED = "reconciled_confirmed"
RECONCILED_MAPPED = "reconciled_mapped"
SNAPPED_CONSISTENT = "snapped_consistent"
SNAPPED_ISOLATED = "snapped_isolated"
HEADING_COHORT_DIGITAL = "heading_cohort_digital"
HEADING_FALLBACK_STRUCTURED = "heading_fallback_structured"
HEADING_FALLBACK_UNSTRUCTURED = "heading_fallback_unstructured"

TIERS: tuple[str, ...] = (
    RECONCILED_CONFIRMED,
    RECONCILED_MAPPED,
    SNAPPED_CONSISTENT,
    SNAPPED_ISOLATED,
    HEADING_COHORT_DIGITAL,
    HEADING_FALLBACK_STRUCTURED,
    HEADING_FALLBACK_UNSTRUCTURED,
)

# Calibration table: tier -> one confidence per bucket. Values are empirical
# precision estimates shrunk toward the tier prior. ``tools/calibrate-confidence.py``
# fits them on the Calibre + ICDAR dev split with five-fold book-grouped
# cross-validation, and this module freezes the result.
CALIBRATION: dict[str, tuple[float, ...]] = {
    RECONCILED_CONFIRMED: (0.9898, 0.9076, 0.9720),
    RECONCILED_MAPPED: (0.9649, 0.6952, 0.6238),
    SNAPPED_CONSISTENT: (0.8260, 0.8240, 0.6041),
    SNAPPED_ISOLATED: (0.6993, 0.5611),
    HEADING_COHORT_DIGITAL: (0.3818, 0.3255),
    HEADING_FALLBACK_STRUCTURED: (0.0566, 0.0972),
    HEADING_FALLBACK_UNSTRUCTURED: (0.0759, 0.1012),
}

# Bucket labels for diagnostics and documentation.
BUCKET_LABELS: dict[str, tuple[str, ...]] = {
    RECONCILED_CONFIRMED: (
        "verbatim, similarity >= 0.9",
        "verbatim, similarity < 0.9",
        "subtree numbering",
    ),
    RECONCILED_MAPPED: (
        "mapped, similarity >= 0.9",
        "mapped, similarity < 0.9",
        "unmapped heading match",
    ),
    SNAPPED_CONSISTENT: (
        "bracketed, residual <= 2",
        "unbracketed, residual <= 2, snap score >= 0.8",
        "other",
    ),
    SNAPPED_ISOLATED: (
        "residual > 10 or unknown",
        "residual <= 10",
    ),
    HEADING_COHORT_DIGITAL: (
        "numbered",
        "unnumbered",
    ),
    HEADING_FALLBACK_STRUCTURED: (
        "run >= 5",
        "run 3-4",
    ),
    HEADING_FALLBACK_UNSTRUCTURED: ("isolated",),
}

# The unstructured degenerate fallback must never reach the default gate.
HEADING_FALLBACK_CAP = 0.49

_OFFSET_CONSISTENT = 2
_SNAP_NEAR = 10
_CADENCE_LOW = 0.02
_CADENCE_HIGH = 0.5
_SEQUENCE_MIN = 3
_SEQUENCE_STRONG = 5


def bucket_count(tier: str) -> int:
    """Return the number of buckets declared for *tier*."""
    return len(CALIBRATION[tier])


def confidence_for(tier: str, bucket: int) -> float:
    """Return the calibrated confidence for one tier and bucket.

    The unstructured degenerate fallback is hard-capped below 0.5 regardless
    of the fitted value, and every value stays inside (0, 1).
    """
    values = CALIBRATION[tier]
    value = values[bucket] if 0 <= bucket < len(values) else values[-1]
    if tier == HEADING_FALLBACK_UNSTRUCTURED:
        value = min(value, HEADING_FALLBACK_CAP)
    return round(min(0.99, max(0.01, value)), 4)


def reconciled_bucket(
    confirmed: bool, mapped: bool, similarity: float, subtree: bool = False
) -> int:
    """Bucket a reconciled record by confirmation and title similarity.

    Verbatim confirmation and title similarity are the only features that
    were monotone inside this tier. A subtree-induced entry has its own
    bucket because it carries monotonic numbering evidence instead.
    """
    if subtree:
        return 2
    if confirmed:
        return 0 if similarity >= 0.9 else 1
    if mapped:
        return 0 if similarity >= 0.9 else 1
    return 2


def snapped_bucket(residual: Optional[int], bracketed: bool, snap_score: float) -> int:
    """Bucket a snapped record by offset residual and bracket status.

    ``residual`` is the distance from the book's median ToC-to-body offset,
    or None when the printed value could not be read. The measured monotone
    order is a bracketed near offset first, then an unbracketed near offset
    with a strong snap score. Everything else falls in the pruned bucket.
    """
    near = residual is not None and residual <= _OFFSET_CONSISTENT
    if bracketed and near:
        return 0
    if near and snap_score >= 0.8:
        return 1
    return 2


def snapped_isolated_bucket(residual: Optional[int]) -> int:
    """Bucket an isolated snap by how far it sits from the median offset."""
    if residual is not None and residual <= _SNAP_NEAR:
        return 1
    return 0


def heading_bucket(
    digital: bool, cadence: Optional[float], sequence_run: int, numbered: bool
) -> int:
    """Bucket a heading record by cohort cadence and sequence regularity."""
    if digital:
        return 0 if numbered else 1
    return 0 if sequence_run >= _SEQUENCE_STRONG else 1


def heading_tier(digital: bool, cadence: Optional[float], sequence_run: int) -> str:
    """Assign one of the three heading tiers."""
    if digital and cadence is not None and _CADENCE_LOW <= cadence <= _CADENCE_HIGH:
        return HEADING_COHORT_DIGITAL
    if not digital and sequence_run >= _SEQUENCE_MIN:
        return HEADING_FALLBACK_STRUCTURED
    return HEADING_FALLBACK_UNSTRUCTURED


def level_confidence(
    level_source: str,
    level: int,
    max_depth: int,
    toc_level: Optional[int] = None,
    heading_level: Optional[int] = None,
    title: str = "",
) -> float:
    """Return how reliable the assigned depth is, independent of existence.

    This is reported for review and never used to prune entries. Explicit
    numbering or a global ToC skeleton is high, a clean indent or font tier
    is medium, and a fallback or a clamped level is low.
    """
    if level_source == "toc-global":
        base = 0.90
    elif level_source == "toc-prefix":
        base = 0.95
    elif level_source == "toc-indent":
        base = 0.55
    elif level_source == "heading-tier":
        base = 0.35
    elif level_source == "heading-only":
        base = 0.80 if _prefix_depth(title) is not None else 0.35
    elif level_source == "subtree-numbering":
        base = 0.90
    else:
        base = 0.30
    declared = max(toc_level or 0, heading_level or 0)
    if level >= max_depth and declared > max_depth:
        base *= 0.5
    return round(min(1.0, max(0.05, base)), 4)


def median_offset(offsets: Sequence[int]) -> Optional[float]:
    """Return the median ToC-to-body offset, or None when there is none."""
    values = sorted(offsets)
    if not values:
        return None
    middle = len(values) // 2
    if len(values) % 2:
        return float(values[middle])
    return (values[middle - 1] + values[middle]) / 2.0


def offset_residual(offset: Optional[int], median: Optional[float]) -> Optional[int]:
    """Return the absolute residual of one offset from the book median."""
    if offset is None or median is None:
        return None
    return int(round(abs(offset - median)))
