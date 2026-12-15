from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _format_ranges(pages: list[int]) -> str:
    """Render sorted page numbers as ranges, such as ``9-11, 15``."""
    if not pages:
        return ""
    ranges: list[str] = []
    start = previous = pages[0]
    for page in pages[1:]:
        if page == previous + 1:
            previous = page
            continue
        ranges.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = page
    ranges.append(str(start) if start == previous else f"{start}-{previous}")
    return ", ".join(ranges)


def _render_tree_lines(
    entries: list[dict[str, Any]], lines: list[str], depth: int = 0
) -> None:
    """Append an indented tree with confidence values to *lines*."""
    for entry in entries:
        confidence = entry.get("confidence")
        page = entry["page_number"]
        if confidence is None:
            suffix = f"  (p. {page})"
        else:
            suffix = f"  (p. {page}, confidence {confidence:.2f})"
        lines.append(f"{'  ' * depth}{entry['title']}{suffix}")
        _render_tree_lines(entry.get("children") or [], lines, depth + 1)


def render_enrich_text(result: dict[str, Any]) -> str:
    """Render a ``collect_enrich`` result as a human-readable report."""
    lines = [f"{result['file']}: {result['pages']} pages"]
    if result["toc_pages"]:
        lines.append(f"Printed ToC on pages {_format_ranges(result['toc_pages'])}.")
    else:
        lines.append("No printed ToC detected.")
    mapping = result["page_mapping"]
    lines.append(
        f"Page mapping: {mapping['source']} ({len(mapping['segments'])} segment(s))."
    )
    stats = result["stats"]
    lines.append(
        f"Parsed {stats['parsed_entries']} entries, detected {stats['headings']} "
        f"headings, kept {stats['kept']} at confidence >= "
        f"{stats['min_confidence']:.2f}."
    )
    for warning in result["warnings"]:
        lines.append(f"Warning: {warning}")
    lines.append("")
    _render_tree_lines(result["entries"], lines)
    return "\n".join(lines)
