from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pikepdf

from calpdf import enrich, toc
from calpdf.common import AppError, validate_input_file
from calpdf.document import Span, _page_geometry, _spans_degenerate
from calpdf.headings import heading_candidates, text_heading_candidates
from calpdf.linkrefs import detect, position, resolve
from calpdf.linkrefs._shared import HeadingRef, Link, ResolveContext
from calpdf.pagemap import (
    PageSegment,
    infer_segments,
    page_label_map,
    page_labels_verified,
)
from calpdf.textnorm import _title_key

# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def _require_tools() -> None:
    """Raise a helpful error when a poppler tool is missing."""
    for name in ("pdftotext", "pdftohtml"):
        if shutil.which(name) is None:
            raise AppError(
                f"'{name}' was not found on PATH. link-refs needs poppler "
                "(pdftotext, pdftohtml)."
            )


def _flatten_outline(
    entries: list[dict[str, Any]],
) -> list[tuple[str, int]]:
    """Flatten a ToC tree into (title, page) pairs with a page target."""
    flat: list[tuple[str, int]] = []
    for entry in entries:
        page = entry.get("page_number")
        title = entry.get("title") or ""
        if isinstance(page, int) and page >= 1 and title:
            flat.append((title, page))
        flat.extend(_flatten_outline(entry.get("children") or []))
    return flat


def _outline_headings(entries: list[dict[str, Any]]) -> list[HeadingRef]:
    headings: list[HeadingRef] = []
    for title, page in _flatten_outline(entries):
        key = _title_key(title)
        if key is not None:
            headings.append(HeadingRef(title=title, page=page, key=key))
    return headings


def _candidate_headings(
    spans: list[Span],
    page_texts: list[str],
    toc_pages: set[int],
    max_depth: int = 3,
) -> list[HeadingRef]:
    """Detect heading candidates from spans, with the text fallback."""
    if _spans_degenerate(spans):
        found = text_heading_candidates(page_texts, toc_pages, max_depth)
    else:
        found = heading_candidates(spans, toc_pages, max_depth)
    headings: list[HeadingRef] = []
    for heading in found:
        key = _title_key(heading.title)
        if key is not None:
            headings.append(HeadingRef(title=heading.title, page=heading.page, key=key))
    return headings


def _mapping_source(
    links: list[Link], labels: dict[int, str], segments: list[PageSegment]
) -> str:
    """Summarize which page mapping was used."""
    sources = {link.resolution for link in links}
    if "page-labels" in sources:
        return "page-labels"
    if "printed-numbers" in sources:
        return "printed-numbers"
    if labels:
        return "page-labels"
    if segments:
        return "printed-numbers"
    return "none"


def plan_links(
    input_pdf: Path,
    pages: int = 30,
    max_links: int = 500,
    use_cache: bool = True,
    cache_dir: Path | None = None,
) -> tuple[dict[str, Any], list[Link]]:
    """Detect and resolve cross-references, returning the report and links."""
    validate_input_file(input_pdf, label="Input PDF")
    if pages <= 0:
        raise AppError("--pages must be positive.")
    if max_links < 0:
        raise AppError("--max-links must not be negative.")
    _require_tools()

    with pikepdf.open(input_pdf) as pdf:
        total_pages = len(pdf.pages)
        labels = page_label_map(pdf)
        outline = toc.read_toc_from_pdf(pdf)
        page_geometry = {
            index: _page_geometry(page.obj)
            for index, page in enumerate(pdf.pages, start=1)
        }
    if total_pages == 0:
        raise AppError("Input PDF has no pages.")

    page_texts = enrich.read_page_text(
        input_pdf, total_pages, use_cache=use_cache, cache_dir=cache_dir
    )
    toc_pages = enrich.detect_toc_pages(page_texts, pages)
    skip_pages = set(toc_pages)
    segments = infer_segments(page_texts, total_pages, skip_pages=skip_pages)
    spans = enrich.read_spans(input_pdf, use_cache=use_cache, cache_dir=cache_dir)

    outline_headings = _outline_headings(outline)
    context = ResolveContext(
        total_pages=total_pages,
        labels=labels,
        labels_verified=page_labels_verified(labels, page_texts, total_pages),
        segments=segments,
        page_texts=page_texts,
        headings=outline_headings,
        candidates=_candidate_headings(spans, page_texts, skip_pages),
        captions=resolve._caption_index(page_texts, skip_pages),
        chapter_starts=resolve._chapter_starts(outline_headings),
    )
    references = detect.detect_references(page_texts, skip_pages)
    links, dropped = resolve.resolve_references(references, context)
    positioned, position_drops = position.position_links(links, spans, page_geometry)
    dropped.update(position_drops)

    truncated = len(positioned) > max_links
    if truncated:
        dropped["max-links"] += len(positioned) - max_links
        positioned = positioned[:max_links]

    warnings: list[str] = []
    if not segments and not labels:
        warnings.append(
            "No page numbering was detected, so page references cannot be "
            "resolved. Add page labels or keep the printed page numbers in "
            "the margins."
        )
    if not outline and not context.candidates:
        warnings.append(
            "No outline or heading candidates were found, so chapter and "
            "section references cannot be resolved."
        )

    report = {
        "schema_version": 1,
        "file": str(input_pdf),
        "pages": total_pages,
        "toc_pages": toc_pages,
        "page_mapping": {
            "source": _mapping_source(positioned, labels, segments),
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
        },
        "stats": {
            "detected": len(references),
            "resolved": len(positioned),
            "dropped": len(references) - len(positioned),
            "dropped_by_reason": dict(sorted(dropped.items())),
            "written": 0,
            "max_links": max_links,
        },
        "links": [_link_record(link) for link in positioned],
        "truncated": truncated,
        "warnings": warnings,
    }
    return report, positioned


def collect_links(
    input_pdf: Path,
    pages: int = 30,
    max_links: int = 500,
    use_cache: bool = True,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Detect and resolve cross-references without writing to the PDF."""
    report, _links = plan_links(
        input_pdf,
        pages=pages,
        max_links=max_links,
        use_cache=use_cache,
        cache_dir=cache_dir,
    )
    return report


def _link_record(link: Link) -> dict[str, Any]:
    """Serialize one link for the JSON report."""
    record: dict[str, Any] = {
        "page": link.source_page,
        "target": link.target_page,
        "kind": link.kind,
        "label": link.label,
        "text": link.text,
        "printed_page": link.number,
        "resolution": link.resolution,
    }
    if link.number_end is not None:
        record["printed_page_end"] = link.number_end
    if link.anchor is not None:
        record["anchor"] = link.anchor
    if link.rect is not None:
        record["rect"] = list(link.rect)
    return record


def render_links_text(result: dict[str, Any]) -> str:
    """Render a ``collect_links`` result as a human-readable report."""
    lines = [f"{result['file']}: {result['pages']} pages"]
    if result["toc_pages"]:
        lines.append(
            "Skipped printed ToC pages: "
            + ", ".join(str(page) for page in result["toc_pages"])
            + "."
        )
    lines.append(
        f"Page mapping: {result['page_mapping']['source']} "
        f"({len(result['page_mapping']['segments'])} segment(s))."
    )
    stats = result["stats"]
    lines.append(
        f"Detected {stats['detected']} references, kept {stats['resolved']}, "
        f"dropped {stats['dropped']}."
    )
    for reason, count in stats["dropped_by_reason"].items():
        lines.append(f"  {reason}: {count}")
    for warning in result["warnings"]:
        lines.append(f"Warning: {warning}")
    if result["links"]:
        lines.append("")
        for link in result["links"]:
            suffix = (
                f" ({link['printed_page']}-{link['printed_page_end']})"
                if link.get("printed_page_end")
                else f" ({link['printed_page']})"
                if link["kind"] == "page"
                else ""
            )
            lines.append(
                f"  p. {link['page']} -> {link['target']}  "
                f"{link['kind']:<7} {link['text']}{suffix}"
            )
    return "\n".join(lines)
