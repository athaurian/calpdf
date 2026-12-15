from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pikepdf

from calpdf import pagemap, toc
from calpdf.common import AppError, validate_input_file
from calpdf.document import Span, _spans_degenerate
from calpdf.enrich import _shared, geometric, reconcile, sources, subtree
from calpdf.enrich._shared import TocEntry
from calpdf.enrich.geometric import (
    _column_page_streams,
    _column_splits,
    _toc_line_metrics,
)
from calpdf.enrich.merge import _flatten_tree, merge_missing
from calpdf.enrich.reconcile import (
    _entry_centers,
    _nest_recovered_containers,
    _record_origin,
    reconcile_entries,
    recover_dropped_entries,
)
from calpdf.enrich.tiers import (
    _apply_record_provenance,
    _heading_records,
    build_entry_tree,
    prune_entries,
)
from calpdf.enrich.toc_detect import detect_toc_pages
from calpdf.headings import heading_candidates, text_heading_candidates
from calpdf.pagemap import (
    _build_label_index,
    check_page_labels,
    infer_segments,
    map_printed_page,
)
from calpdf.textnorm import _page_value
from calpdf.toc import count_toc_entries, validate_toc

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
            page = entry.get("page_number", "?")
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
    ``confidence`` and ``evidence`` keys), the detected ``toc_pages``,
    ``page_mapping`` summary, ``stats`` and ``warnings``. The PDF is never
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
    _shared._require("pdftotext")
    _shared._require("pdftohtml")

    with pikepdf.open(input_pdf) as pdf:
        total_pages = len(pdf.pages)
        labels = pagemap.page_label_map(pdf)
    if total_pages == 0:
        raise AppError("Input PDF has no pages.")

    page_texts = sources.read_page_text(
        input_pdf, total_pages, use_cache=use_cache, cache_dir=cache_dir
    )
    label_check = check_page_labels(labels, page_texts, total_pages) if labels else None
    if label_check is not None and not label_check.trusted:
        labels = {}
    spans = sources.read_spans(input_pdf, use_cache=use_cache, cache_dir=cache_dir)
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
                geometric_spans = sources.read_bbox_spans(
                    input_pdf, pages, use_cache=use_cache, cache_dir=cache_dir
                )
            except AppError:
                geometric_spans = []
        geom_pages, geom_parsed, _ = geometric._detect_geometric_toc(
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
            column_spans = sources.read_bbox_spans(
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
            else geometric.parse_toc_entries(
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
                records = reconcile.snap_entries_to_lines(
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
        _, subtree_info = subtree.induce_subtree(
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
    existing = toc.read_toc(input_pdf) if only_missing else []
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

    mapping_counts = Counter(record["evidence"]["page_mapping"] for record in records)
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
                "page_number": node["page_number"],
                "level": node.get("level"),
                "confidence": node.get("confidence"),
                "level_confidence": node.get("level_confidence"),
                "provenance": evidence.get("provenance"),
                "calibration_bucket": evidence.get("calibration_bucket"),
                "origin": _record_origin(node),
                "reason": "min_confidence",
                "toc_level": evidence.get("toc_level"),
                "heading_level": evidence.get("heading_level"),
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
                "page_number": record["page_number"],
                "confidence": record["confidence"],
                "origin": recovery["origin"],
                "reason": recovery["reason"],
                "level": record.get("level"),
                "toc_level": evidence.get("toc_level"),
                "title_similarity": evidence.get("title_similarity"),
                "page_distance": evidence.get("page_distance"),
                "heading_page": evidence.get("heading_page"),
                "printed_page": evidence.get("printed_page"),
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
        "toc_pages": toc_pages,
        "page_mapping": {
            "source": source,
            "labels_trusted": label_check is None or label_check.trusted,
            "labels_reason": label_check.reason if label_check else "absent",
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
            "parsed_entries": len(parsed),
            "parsed_depth": parsed_depth,
            "mapped_entries": mapped_entries,
            "headings": len(headings),
            "matched": len(records),
            "kept": count_toc_entries(final),
            "gate_filtered": len(dropped_nodes),
            "min_confidence": min_confidence,
            "min_record_confidence": confidences[0] if confidences else None,
            "median_confidence": (
                round(confidences[len(confidences) // 2], 4) if confidences else None
            ),
            "pipeline": pipeline,
            "snapped": snapped,
            "record_origins": dict(record_origins),
            "kept_origins": dict(kept_origins),
            "provenance": dict(provenance_counts),
            "kept_provenance": dict(kept_provenance),
            "drop_audit": drop_audit,
            "recovered_audit": recovered_audit,
            "recovered_origins": dict(recovered_origins),
            "pre_record_drops": dict(pre_drops + heading_skipped),
            "first_toc_header": first_toc_header,
            "raw_parsed": raw_parsed,
            "subtree_induced": subtree_info,
        },
        "warnings": warnings,
    }
