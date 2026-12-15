"""Propose a table of contents for a PDF from its own content.

Every stage is deterministic, and the input PDF is only ever read.
"""

from __future__ import annotations

import contextlib as contextlib
import hashlib as hashlib
import json as json
import math as math
import os as os
import re as re
import shutil as shutil
import subprocess as subprocess
import tempfile as tempfile
from collections import (
    Counter as Counter,
)
from collections.abc import (
    Iterable as Iterable,
)
from collections.abc import (
    Sequence as Sequence,
)
from dataclasses import (
    dataclass as dataclass,
)
from enum import (
    StrEnum as StrEnum,
)
from functools import (
    lru_cache as lru_cache,
)
from pathlib import (
    Path as Path,
)
from typing import (
    Any as Any,
)

import pikepdf as pikepdf
import typer as typer

from calpdf import (
    confidence as confidence,
)
from calpdf import (
    errors as errors,
)
from calpdf import (
    output as output,
)
from calpdf.common import (
    AppError as AppError,
)
from calpdf.common import (
    guarded_output as guarded_output,
)
from calpdf.common import (
    validate_input_file as validate_input_file,
)
from calpdf.common import (
    validate_output_dir as validate_output_dir,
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
from calpdf.enrich._shared import (
    _CONTENTS_LINE as _CONTENTS_LINE,
)
from calpdf.enrich._shared import (
    _HEADING_NOISE as _HEADING_NOISE,
)
from calpdf.enrich._shared import (
    _STRUCTURAL_LABEL as _STRUCTURAL_LABEL,
)
from calpdf.enrich._shared import (
    _TRAILING_PAGE as _TRAILING_PAGE,
)
from calpdf.enrich._shared import (
    _WIDE_GAP as _WIDE_GAP,
)
from calpdf.enrich._shared import (
    TocEntry as TocEntry,
)
from calpdf.enrich._shared import (
    _require as _require,
)
from calpdf.enrich.cli import (
    EnrichFormat as EnrichFormat,
)
from calpdf.enrich.cli import (
    enrich_toc as enrich_toc,
)
from calpdf.enrich.geometric import (
    _COLUMN_MIN_CLUSTER as _COLUMN_MIN_CLUSTER,
)
from calpdf.enrich.geometric import (
    _COLUMN_MIN_LINES as _COLUMN_MIN_LINES,
)
from calpdf.enrich.geometric import (
    _COLUMN_MIN_SEPARATION as _COLUMN_MIN_SEPARATION,
)
from calpdf.enrich.geometric import (
    _COLUMN_RIVER_SHARE as _COLUMN_RIVER_SHARE,
)
from calpdf.enrich.geometric import (
    _MIN_MONOTONIC as _MIN_MONOTONIC,
)
from calpdf.enrich.geometric import (
    _MIN_SEQUENCE as _MIN_SEQUENCE,
)
from calpdf.enrich.geometric import (
    _NUMBER_COLUMN_TOLERANCE as _NUMBER_COLUMN_TOLERANCE,
)
from calpdf.enrich.geometric import (
    _ORDINAL_LINE as _ORDINAL_LINE,
)
from calpdf.enrich.geometric import (
    _TOC_COLUMN_WORDS as _TOC_COLUMN_WORDS,
)
from calpdf.enrich.geometric import (
    _aligned_value as _aligned_value,
)
from calpdf.enrich.geometric import (
    _assign_levels as _assign_levels,
)
from calpdf.enrich.geometric import (
    _bimodal_split_x as _bimodal_split_x,
)
from calpdf.enrich.geometric import (
    _clean_title as _clean_title,
)
from calpdf.enrich.geometric import (
    _cluster_by_right_edge as _cluster_by_right_edge,
)
from calpdf.enrich.geometric import (
    _column_page_streams as _column_page_streams,
)
from calpdf.enrich.geometric import (
    _column_splits as _column_splits,
)
from calpdf.enrich.geometric import (
    _ColumnSplit as _ColumnSplit,
)
from calpdf.enrich.geometric import (
    _continues_sequence as _continues_sequence,
)
from calpdf.enrich.geometric import (
    _detect_geometric_toc as _detect_geometric_toc,
)
from calpdf.enrich.geometric import (
    _geometric_page_entries as _geometric_page_entries,
)
from calpdf.enrich.geometric import (
    _geometric_page_signal as _geometric_page_signal,
)
from calpdf.enrich.geometric import (
    _GeometricSignal as _GeometricSignal,
)
from calpdf.enrich.geometric import (
    _group_spans_by_line as _group_spans_by_line,
)
from calpdf.enrich.geometric import (
    _has_wide_gap as _has_wide_gap,
)
from calpdf.enrich.geometric import (
    _line_from_group as _line_from_group,
)
from calpdf.enrich.geometric import (
    _line_metric as _line_metric,
)
from calpdf.enrich.geometric import (
    _lis_coverage as _lis_coverage,
)
from calpdf.enrich.geometric import (
    _lis_indices as _lis_indices,
)
from calpdf.enrich.geometric import (
    _merge_geometric_lines as _merge_geometric_lines,
)
from calpdf.enrich.geometric import (
    _number_column as _number_column,
)
from calpdf.enrich.geometric import (
    _number_column_centers as _number_column_centers,
)
from calpdf.enrich.geometric import (
    _ordinal_run as _ordinal_run,
)
from calpdf.enrich.geometric import (
    _page_number_summary as _page_number_summary,
)
from calpdf.enrich.geometric import (
    _parse_toc_stream as _parse_toc_stream,
)
from calpdf.enrich.geometric import (
    _PendingTitle as _PendingTitle,
)
from calpdf.enrich.geometric import (
    _prefixes_consistent as _prefixes_consistent,
)
from calpdf.enrich.geometric import (
    _river_x as _river_x,
)
from calpdf.enrich.geometric import (
    _sequence_stats as _sequence_stats,
)
from calpdf.enrich.geometric import (
    _split_geometric_line as _split_geometric_line,
)
from calpdf.enrich.geometric import (
    _split_two_column_page as _split_two_column_page,
)
from calpdf.enrich.geometric import (
    _stream_entry_counts as _stream_entry_counts,
)
from calpdf.enrich.geometric import (
    _stream_has_entries as _stream_has_entries,
)
from calpdf.enrich.geometric import (
    _stream_lines as _stream_lines,
)
from calpdf.enrich.geometric import (
    _toc_column_header as _toc_column_header,
)
from calpdf.enrich.geometric import (
    _toc_line_metrics as _toc_line_metrics,
)
from calpdf.enrich.geometric import (
    _token_coverage as _token_coverage,
)
from calpdf.enrich.geometric import (
    _trailing_page_number as _trailing_page_number,
)
from calpdf.enrich.geometric import (
    parse_toc_entries as parse_toc_entries,
)
from calpdf.enrich.merge import (
    _flatten_tree as _flatten_tree,
)
from calpdf.enrich.merge import (
    _tree_from_flat as _tree_from_flat,
)
from calpdf.enrich.merge import (
    merge_missing as merge_missing,
)
from calpdf.enrich.pipeline import (
    _fill_empty_titles as _fill_empty_titles,
)
from calpdf.enrich.pipeline import (
    collect_enrich as collect_enrich,
)
from calpdf.enrich.reconcile import (
    _CAPTION_LABEL as _CAPTION_LABEL,
)
from calpdf.enrich.reconcile import (
    _DATEISH as _DATEISH,
)
from calpdf.enrich.reconcile import (
    _INTERIOR_NUMBER as _INTERIOR_NUMBER,
)
from calpdf.enrich.reconcile import (
    _RECOVERY_CONFIDENCE as _RECOVERY_CONFIDENCE,
)
from calpdf.enrich.reconcile import (
    _RECOVERY_CONTAINER as _RECOVERY_CONTAINER,
)
from calpdf.enrich.reconcile import (
    _RECOVERY_CONTAINMENT as _RECOVERY_CONTAINMENT,
)
from calpdf.enrich.reconcile import (
    _RECOVERY_DUPLICATE_SIMILARITY as _RECOVERY_DUPLICATE_SIMILARITY,
)
from calpdf.enrich.reconcile import (
    _RECOVERY_MIN_TOKENS as _RECOVERY_MIN_TOKENS,
)
from calpdf.enrich.reconcile import (
    _SECTION_NUMBER as _SECTION_NUMBER,
)
from calpdf.enrich.reconcile import (
    _YEAR as _YEAR,
)
from calpdf.enrich.reconcile import (
    _block_token_sets as _block_token_sets,
)
from calpdf.enrich.reconcile import (
    _bracket_anchors as _bracket_anchors,
)
from calpdf.enrich.reconcile import (
    _combined_level as _combined_level,
)
from calpdf.enrich.reconcile import (
    _dedupe_records as _dedupe_records,
)
from calpdf.enrich.reconcile import (
    _duplicates_kept as _duplicates_kept,
)
from calpdf.enrich.reconcile import (
    _entry_centers as _entry_centers,
)
from calpdf.enrich.reconcile import (
    _is_recovery_container as _is_recovery_container,
)
from calpdf.enrich.reconcile import (
    _nest_recovered_containers as _nest_recovered_containers,
)
from calpdf.enrich.reconcile import (
    _page_candidates as _page_candidates,
)
from calpdf.enrich.reconcile import (
    _printed_value as _printed_value,
)
from calpdf.enrich.reconcile import (
    _record_origin as _record_origin,
)
from calpdf.enrich.reconcile import (
    _recovery_anchor as _recovery_anchor,
)
from calpdf.enrich.reconcile import (
    _recovery_target as _recovery_target,
)
from calpdf.enrich.reconcile import (
    _recovery_title_plausible as _recovery_title_plausible,
)
from calpdf.enrich.reconcile import (
    _snap_page_scores as _snap_page_scores,
)
from calpdf.enrich.reconcile import (
    _verbatim_confirmed as _verbatim_confirmed,
)
from calpdf.enrich.reconcile import (
    reconcile_entries as reconcile_entries,
)
from calpdf.enrich.reconcile import (
    recover_dropped_entries as recover_dropped_entries,
)
from calpdf.enrich.reconcile import (
    snap_entries_to_lines as snap_entries_to_lines,
)
from calpdf.enrich.render import (
    _format_ranges as _format_ranges,
)
from calpdf.enrich.render import (
    _render_tree_lines as _render_tree_lines,
)
from calpdf.enrich.render import (
    render_enrich_text as render_enrich_text,
)
from calpdf.enrich.sources import (
    _CACHE_DIR_ENV as _CACHE_DIR_ENV,
)
from calpdf.enrich.sources import (
    _CACHE_SCHEMA as _CACHE_SCHEMA,
)
from calpdf.enrich.sources import (
    _KEY_WINDOW as _KEY_WINDOW,
)
from calpdf.enrich.sources import (
    _cache_key as _cache_key,
)
from calpdf.enrich.sources import (
    _cache_path as _cache_path,
)
from calpdf.enrich.sources import (
    _cache_payload as _cache_payload,
)
from calpdf.enrich.sources import (
    _load_cache as _load_cache,
)
from calpdf.enrich.sources import (
    _pdf_digest as _pdf_digest,
)
from calpdf.enrich.sources import (
    _poppler_version as _poppler_version,
)
from calpdf.enrich.sources import (
    _save_cache as _save_cache,
)
from calpdf.enrich.sources import (
    _span_from_record as _span_from_record,
)
from calpdf.enrich.sources import (
    _span_record as _span_record,
)
from calpdf.enrich.sources import (
    default_cache_dir as default_cache_dir,
)
from calpdf.enrich.sources import (
    read_bbox_spans as read_bbox_spans,
)
from calpdf.enrich.sources import (
    read_page_text as read_page_text,
)
from calpdf.enrich.sources import (
    read_span_xml as read_span_xml,
)
from calpdf.enrich.sources import (
    read_spans as read_spans,
)
from calpdf.enrich.subtree import (
    _SUBTREE_CAPTION as _SUBTREE_CAPTION,
)
from calpdf.enrich.subtree import (
    _SUBTREE_LABEL as _SUBTREE_LABEL,
)
from calpdf.enrich.subtree import (
    _SUBTREE_MARKER as _SUBTREE_MARKER,
)
from calpdf.enrich.subtree import (
    _SUBTREE_MATH as _SUBTREE_MATH,
)
from calpdf.enrich.subtree import (
    _SUBTREE_MAX_LENGTH as _SUBTREE_MAX_LENGTH,
)
from calpdf.enrich.subtree import (
    _SUBTREE_MAX_TITLE as _SUBTREE_MAX_TITLE,
)
from calpdf.enrich.subtree import (
    _SUBTREE_MAX_WORDS as _SUBTREE_MAX_WORDS,
)
from calpdf.enrich.subtree import (
    _SUBTREE_MIN_CHAPTERS as _SUBTREE_MIN_CHAPTERS,
)
from calpdf.enrich.subtree import (
    _SUBTREE_MIN_ENTRIES as _SUBTREE_MIN_ENTRIES,
)
from calpdf.enrich.subtree import (
    _SUBTREE_NUMBER as _SUBTREE_NUMBER,
)
from calpdf.enrich.subtree import (
    _body_tier as _body_tier,
)
from calpdf.enrich.subtree import (
    _child_numbers as _child_numbers,
)
from calpdf.enrich.subtree import (
    _choose_subtree_tier as _choose_subtree_tier,
)
from calpdf.enrich.subtree import (
    _exercise_marker as _exercise_marker,
)
from calpdf.enrich.subtree import (
    _in_environment as _in_environment,
)
from calpdf.enrich.subtree import (
    _insert_child as _insert_child,
)
from calpdf.enrich.subtree import (
    _monotonic_candidates as _monotonic_candidates,
)
from calpdf.enrich.subtree import (
    _parent_font_tier as _parent_font_tier,
)
from calpdf.enrich.subtree import (
    _parent_number as _parent_number,
)
from calpdf.enrich.subtree import (
    _plan_subtree as _plan_subtree,
)
from calpdf.enrich.subtree import (
    _subtree_anchor as _subtree_anchor,
)
from calpdf.enrich.subtree import (
    _subtree_candidates as _subtree_candidates,
)
from calpdf.enrich.subtree import (
    _subtree_duplicate as _subtree_duplicate,
)
from calpdf.enrich.subtree import (
    _subtree_markers as _subtree_markers,
)
from calpdf.enrich.subtree import (
    _subtree_node as _subtree_node,
)
from calpdf.enrich.subtree import (
    _subtree_parents as _subtree_parents,
)
from calpdf.enrich.subtree import (
    _subtree_title_quality as _subtree_title_quality,
)
from calpdf.enrich.subtree import (
    _SubtreeCandidate as _SubtreeCandidate,
)
from calpdf.enrich.subtree import (
    _tier_between as _tier_between,
)
from calpdf.enrich.subtree import (
    _tier_rank as _tier_rank,
)
from calpdf.enrich.subtree import (
    induce_subtree as induce_subtree,
)
from calpdf.enrich.tiers import (
    _ARABIC_HEADING as _ARABIC_HEADING,
)
from calpdf.enrich.tiers import (
    _HEADING_LABEL as _HEADING_LABEL,
)
from calpdf.enrich.tiers import (
    _ROMAN_HEADING_PREFIX as _ROMAN_HEADING_PREFIX,
)
from calpdf.enrich.tiers import (
    _apply_record_provenance as _apply_record_provenance,
)
from calpdf.enrich.tiers import (
    _heading_number as _heading_number,
)
from calpdf.enrich.tiers import (
    _heading_records as _heading_records,
)
from calpdf.enrich.tiers import (
    _numbered_runs as _numbered_runs,
)
from calpdf.enrich.tiers import (
    _set_provenance as _set_provenance,
)
from calpdf.enrich.tiers import (
    build_entry_tree as build_entry_tree,
)
from calpdf.enrich.tiers import (
    prune_entries as prune_entries,
)
from calpdf.enrich.toc_detect import (
    _BARE_STRUCTURAL as _BARE_STRUCTURAL,
)
from calpdf.enrich.toc_detect import (
    _BODY_OPENER as _BODY_OPENER,
)
from calpdf.enrich.toc_detect import (
    _MULTI_PAGE_LIST as _MULTI_PAGE_LIST,
)
from calpdf.enrich.toc_detect import (
    _NON_TOC_LIST_WORDS as _NON_TOC_LIST_WORDS,
)
from calpdf.enrich.toc_detect import (
    _body_opener_header as _body_opener_header,
)
from calpdf.enrich.toc_detect import (
    _contents_running_header as _contents_running_header,
)
from calpdf.enrich.toc_detect import (
    _fuzzy_contents_header as _fuzzy_contents_header,
)
from calpdf.enrich.toc_detect import (
    _index_signature as _index_signature,
)
from calpdf.enrich.toc_detect import (
    _is_structural_label as _is_structural_label,
)
from calpdf.enrich.toc_detect import (
    _is_toc_noise as _is_toc_noise,
)
from calpdf.enrich.toc_detect import (
    _looks_like_title as _looks_like_title,
)
from calpdf.enrich.toc_detect import (
    _merged_column_line as _merged_column_line,
)
from calpdf.enrich.toc_detect import (
    _merged_column_page as _merged_column_page,
)
from calpdf.enrich.toc_detect import (
    _non_toc_list_header as _non_toc_list_header,
)
from calpdf.enrich.toc_detect import (
    _plausible_range_title as _plausible_range_title,
)
from calpdf.enrich.toc_detect import (
    _roman_token as _roman_token,
)
from calpdf.enrich.toc_detect import (
    _split_entry_line as _split_entry_line,
)
from calpdf.enrich.toc_detect import (
    _standalone_number as _standalone_number,
)
from calpdf.enrich.toc_detect import (
    _standalone_range as _standalone_range,
)
from calpdf.enrich.toc_detect import (
    _toc_continuation as _toc_continuation,
)
from calpdf.enrich.toc_detect import (
    _toc_page_qualifies as _toc_page_qualifies,
)
from calpdf.enrich.toc_detect import (
    _valid_page_range as _valid_page_range,
)
from calpdf.enrich.toc_detect import (
    _valid_page_token as _valid_page_token,
)
from calpdf.enrich.toc_detect import (
    detect_toc_pages as detect_toc_pages,
)
from calpdf.enrich.toc_detect import (
    score_toc_page as score_toc_page,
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
from calpdf.toc import (
    count_toc_entries as count_toc_entries,
)
from calpdf.toc import (
    read_toc as read_toc,
)
from calpdf.toc import (
    validate_toc as validate_toc,
)
