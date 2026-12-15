"""Turn textual cross-references into internal PDF link annotations.

The pipeline is detection over page text, resolution against the document's
own structure, optional positioning from text spans, and annotation writing.
Precision comes first: a reference is linked only when its target can be
verified, and anything ambiguous is dropped and counted by reason.
"""

from __future__ import annotations

import json as json
import re as re
import shutil as shutil
from collections import Counter as Counter
from dataclasses import dataclass as dataclass
from dataclasses import field as field
from enum import StrEnum as StrEnum
from pathlib import Path as Path
from typing import Any as Any

import pikepdf as pikepdf
import typer as typer

from calpdf import enrich as enrich
from calpdf import errors as errors
from calpdf import output as output
from calpdf import toc as toc
from calpdf.common import AppError as AppError
from calpdf.common import ErrorCode as ErrorCode
from calpdf.common import atomic_replace as atomic_replace
from calpdf.common import ensure_backup as ensure_backup
from calpdf.common import locked_paths as locked_paths
from calpdf.common import normalize_paths as normalize_paths
from calpdf.common import require_absent_output as require_absent_output
from calpdf.common import same_path as same_path
from calpdf.common import validate_input_file as validate_input_file
from calpdf.common import validate_output_dir as validate_output_dir
from calpdf.common import warn_about_stale_backup as warn_about_stale_backup
from calpdf.document import Span as Span
from calpdf.document import _as_float as _as_float
from calpdf.document import _inherited_value as _inherited_value
from calpdf.document import _page_box as _page_box
from calpdf.document import _page_geometry as _page_geometry
from calpdf.document import _PageGeometry as _PageGeometry
from calpdf.document import _rect_to_user as _rect_to_user
from calpdf.document import _spans_degenerate as _spans_degenerate
from calpdf.document import _visual_to_user as _visual_to_user
from calpdf.document import signature_names as signature_names
from calpdf.headings import _heading_validated as _heading_validated
from calpdf.headings import _margin_key as _margin_key
from calpdf.headings import _repeated_text_margins as _repeated_text_margins
from calpdf.headings import heading_candidates as heading_candidates
from calpdf.headings import text_heading_candidates as text_heading_candidates
from calpdf.linkrefs._shared import _CAPTION as _CAPTION
from calpdf.linkrefs._shared import _FIGURE_REF as _FIGURE_REF
from calpdf.linkrefs._shared import _LABEL_NAMES as _LABEL_NAMES
from calpdf.linkrefs._shared import _PAGE_REF as _PAGE_REF
from calpdf.linkrefs._shared import _PAGE_TOKEN as _PAGE_TOKEN
from calpdf.linkrefs._shared import _SECTION_REF as _SECTION_REF
from calpdf.linkrefs._shared import _SYMBOL_REF as _SYMBOL_REF
from calpdf.linkrefs._shared import HeadingRef as HeadingRef
from calpdf.linkrefs._shared import Link as Link
from calpdf.linkrefs._shared import Reference as Reference
from calpdf.linkrefs._shared import ResolveContext as ResolveContext
from calpdf.linkrefs._shared import _SpanLine as _SpanLine
from calpdf.linkrefs._shared import _SpanPiece as _SpanPiece
from calpdf.linkrefs.annotate import _destination_point as _destination_point
from calpdf.linkrefs.annotate import _existing_annotation as _existing_annotation
from calpdf.linkrefs.annotate import add_link_annotations as add_link_annotations
from calpdf.linkrefs.annotate import write_links as write_links
from calpdf.linkrefs.cli import LinkFormat as LinkFormat
from calpdf.linkrefs.cli import link_refs as link_refs
from calpdf.linkrefs.detect import _APPENDIX_HEADING as _APPENDIX_HEADING
from calpdf.linkrefs.detect import _BIBLIOGRAPHY_HEADING as _BIBLIOGRAPHY_HEADING
from calpdf.linkrefs.detect import _CITATION_ET_AL as _CITATION_ET_AL
from calpdf.linkrefs.detect import _CITATION_NUMBER_PREFIX as _CITATION_NUMBER_PREFIX
from calpdf.linkrefs.detect import _CITATION_YEAR as _CITATION_YEAR
from calpdf.linkrefs.detect import _ENTRY_LINE as _ENTRY_LINE
from calpdf.linkrefs.detect import _FOLLOWING_CITATION as _FOLLOWING_CITATION
from calpdf.linkrefs.detect import _GROUP_PATTERNS as _GROUP_PATTERNS
from calpdf.linkrefs.detect import _OPEN_CITATION as _OPEN_CITATION
from calpdf.linkrefs.detect import _PAGE_LABEL as _PAGE_LABEL
from calpdf.linkrefs.detect import _PRECEDING_CITATION as _PRECEDING_CITATION
from calpdf.linkrefs.detect import _PROOF as _PROOF
from calpdf.linkrefs.detect import _add_reference as _add_reference
from calpdf.linkrefs.detect import _bibliography_start as _bibliography_start
from calpdf.linkrefs.detect import _citation_context as _citation_context
from calpdf.linkrefs.detect import _citation_like as _citation_like
from calpdf.linkrefs.detect import _entry_pages as _entry_pages
from calpdf.linkrefs.detect import _is_appendix_heading as _is_appendix_heading
from calpdf.linkrefs.detect import _is_bibliography_heading as _is_bibliography_heading
from calpdf.linkrefs.detect import _is_proof_part as _is_proof_part
from calpdf.linkrefs.detect import _number_valid as _number_valid
from calpdf.linkrefs.detect import (
    _page_looks_bibliographic as _page_looks_bibliographic,
)
from calpdf.linkrefs.detect import _page_reference_ok as _page_reference_ok
from calpdf.linkrefs.detect import detect_references as detect_references
from calpdf.linkrefs.pipeline import _candidate_headings as _candidate_headings
from calpdf.linkrefs.pipeline import _flatten_outline as _flatten_outline
from calpdf.linkrefs.pipeline import _link_record as _link_record
from calpdf.linkrefs.pipeline import _mapping_source as _mapping_source
from calpdf.linkrefs.pipeline import _outline_headings as _outline_headings
from calpdf.linkrefs.pipeline import _require_tools as _require_tools
from calpdf.linkrefs.pipeline import collect_links as collect_links
from calpdf.linkrefs.pipeline import plan_links as plan_links
from calpdf.linkrefs.pipeline import render_links_text as render_links_text
from calpdf.linkrefs.position import _occurrence_is_whole as _occurrence_is_whole
from calpdf.linkrefs.position import _piece_bounds as _piece_bounds
from calpdf.linkrefs.position import _rect_for_text as _rect_for_text
from calpdf.linkrefs.position import _span_lines as _span_lines
from calpdf.linkrefs.position import position_links as position_links
from calpdf.linkrefs.resolve import _caption_index as _caption_index
from calpdf.linkrefs.resolve import _chapter_bounds as _chapter_bounds
from calpdf.linkrefs.resolve import _chapter_starts as _chapter_starts
from calpdf.linkrefs.resolve import _heading_confirms as _heading_confirms
from calpdf.linkrefs.resolve import _heading_index as _heading_index
from calpdf.linkrefs.resolve import _heading_on_page as _heading_on_page
from calpdf.linkrefs.resolve import _label_index as _label_index
from calpdf.linkrefs.resolve import _link_from as _link_from
from calpdf.linkrefs.resolve import _number_line_confirms as _number_line_confirms
from calpdf.linkrefs.resolve import _page_confirms as _page_confirms
from calpdf.linkrefs.resolve import _parse_caption as _parse_caption
from calpdf.linkrefs.resolve import _resolve_figure as _resolve_figure
from calpdf.linkrefs.resolve import _resolve_page as _resolve_page
from calpdf.linkrefs.resolve import _resolve_printed_page as _resolve_printed_page
from calpdf.linkrefs.resolve import _resolve_section as _resolve_section
from calpdf.linkrefs.resolve import _unwrapped_text as _unwrapped_text
from calpdf.linkrefs.resolve import resolve_references as resolve_references
from calpdf.linkrefs.text import _figure_key as _figure_key
from calpdf.linkrefs.text import _label_name as _label_name
from calpdf.linkrefs.text import _normalize_with_map as _normalize_with_map
from calpdf.linkrefs.text import _page_token_valid as _page_token_valid
from calpdf.linkrefs.text import _reference_is_heading as _reference_is_heading
from calpdf.pagemap import PageSegment as PageSegment
from calpdf.pagemap import _build_label_index as _build_label_index
from calpdf.pagemap import _page_number_tokens as _page_number_tokens
from calpdf.pagemap import infer_segments as infer_segments
from calpdf.pagemap import map_printed_page as map_printed_page
from calpdf.pagemap import page_label_map as page_label_map
from calpdf.pagemap import page_labels_verified as page_labels_verified
from calpdf.textnorm import _DOT_RUN as _DOT_RUN
from calpdf.textnorm import _is_caps_line as _is_caps_line
from calpdf.textnorm import _is_roman as _is_roman
from calpdf.textnorm import _normalize_space as _normalize_space
from calpdf.textnorm import _normalize_title as _normalize_title
from calpdf.textnorm import _number_key as _number_key
from calpdf.textnorm import _page_value as _page_value
from calpdf.textnorm import _significant_tokens as _significant_tokens
from calpdf.textnorm import _title_key as _title_key
