"""Per-page layout geometry from pdfplumber.

The report gives the plugin what plain text extraction loses: character
boxes, drawn rules (fraction bars, radical overbars), image boxes, and
detected tables with their cell text. Every page carries its size after
rotation, and the character list is bounded by ``--max-chars`` so one dense
page cannot flood the caller.
"""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path
from typing import Any

import pikepdf
import typer

from calpdf import errors, output
from calpdf.common import AppError, message, validate_input_file, warn_about_recovery
from calpdf.errors import CalpdfError, ErrorCode
from calpdf.search import parse_page_selection

# Default character budget per page. A math page fits well below it, and
# --max-chars 0 reports every glyph.
DEFAULT_MAX_CHARS = 2000


class LayoutFormat(StrEnum):
    json = "json"
    text = "text"


# ---------------------------------------------------------------------------
# Record helpers
# ---------------------------------------------------------------------------


def _number(value: Any) -> float:
    """Return *value* as a rounded float, or 0.0 when it is not a number."""
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return 0.0


def _optional_number(value: Any) -> float | None:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _box(item: dict[str, Any]) -> dict[str, float]:
    """Return the top-left geometry of a pdfplumber object."""
    return {
        "x": _number(item.get("x0")),
        "y": _number(item.get("top")),
        "width": _number(item.get("width")),
        "height": _number(item.get("height")),
    }


def _char(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "text": item.get("text", ""),
        **_box(item),
        "size": _optional_number(item.get("size")),
        "font": item.get("fontname"),
    }


def _points(item: dict[str, Any]) -> list[list[float]]:
    """Return the element's own point list, empty when pdfplumber has none."""
    raw = item.get("pts")
    if not isinstance(raw, (list, tuple)):
        return []
    points: list[list[float]] = []
    for point in raw:
        if isinstance(point, (list, tuple)) and len(point) >= 2:
            points.append([_number(point[0]), _number(point[1])])
    return points


def _rule(item: dict[str, Any], kind: str) -> dict[str, Any]:
    return {
        "kind": kind,
        **_box(item),
        "points": _points(item),
        "line_width": _optional_number(item.get("linewidth")),
        "stroke": bool(item.get("stroke")),
        "fill": bool(item.get("fill")),
    }


def _image(item: dict[str, Any]) -> dict[str, Any]:
    source = item.get("srcsize") or ()
    source_width: int | None
    source_height: int | None
    try:
        source_width, source_height = (int(value) for value in source)
    except (TypeError, ValueError):
        source_width = source_height = None
    return {
        "name": item.get("name"),
        **_box(item),
        "src_width": source_width,
        "src_height": source_height,
    }


def _table(table: Any) -> dict[str, Any]:
    rows = table.extract()
    return {
        "x": _number(table.bbox[0]),
        "y": _number(table.bbox[1]),
        "width": _number(table.bbox[2] - table.bbox[0]),
        "height": _number(table.bbox[3] - table.bbox[1]),
        "row_count": len(rows),
        "column_count": max((len(row) for row in rows), default=0),
        "rows": [[None if cell is None else str(cell) for cell in row] for row in rows],
    }


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------


def _page_rules(page: Any) -> list[dict[str, Any]]:
    rules = [_rule(item, "line") for item in page.lines]
    rules += [_rule(item, "rect") for item in page.rects]
    rules += [_rule(item, "curve") for item in page.curves]
    rules.sort(key=lambda rule: (rule["y"], rule["x"], rule["kind"]))
    return rules


def _page_tables(page: Any, warnings: list[str]) -> list[dict[str, Any]]:
    try:
        return [_table(table) for table in page.find_tables()]
    except Exception as exc:
        warnings.append(
            f"Page {page.page_number}: table detection failed: {message(exc)}"
        )
        return []


def _collect_page(
    page: Any,
    *,
    tables: bool,
    max_chars: int,
    warnings: list[str],
) -> dict[str, Any]:
    chars = page.chars
    char_records = [_char(item) for item in chars]
    truncated = max_chars > 0 and len(char_records) > max_chars
    if truncated:
        char_records = char_records[:max_chars]
    return {
        "page": page.page_number,
        "width": _number(page.width),
        "height": _number(page.height),
        "rotation": int(page.rotation),
        "text": page.extract_text() or "",
        "char_count": len(chars),
        "chars": char_records,
        "chars_truncated": truncated,
        "rules": _page_rules(page),
        "images": [_image(item) for item in page.images],
        "tables": _page_tables(page, warnings) if tables else [],
    }


def _page_count(input_pdf: Path) -> int:
    """Validate *input_pdf* with pikepdf and return its page count."""
    try:
        with pikepdf.open(input_pdf) as pdf:
            warn_about_recovery(pdf)
            return len(pdf.pages)
    except pikepdf.PasswordError as exc:
        raise CalpdfError(
            f"'{input_pdf}' is encrypted. Decrypt it first or provide a password.",
            ErrorCode.ENCRYPTED,
            {"path": str(input_pdf), "reason": "password_required"},
        ) from exc
    except pikepdf.PdfError as exc:
        raise CalpdfError(
            f"Could not read '{input_pdf}': {message(exc)}",
            ErrorCode.INVALID_PDF,
            {"path": str(input_pdf)},
        ) from exc


def _open_pdfplumber(input_pdf: Path, page_numbers: list[int] | None) -> Any:
    """Open with pdfplumber, reporting a missing optional dependency clearly."""
    try:
        import pdfplumber
    except ImportError as exc:
        raise CalpdfError(
            "pdfplumber is not installed. Install it with 'uv add pdfplumber' "
            "or your system package manager to use the layout command.",
            ErrorCode.TOOL_FAILED,
            {"dependency": "pdfplumber"},
        ) from exc
    return pdfplumber.open(input_pdf, pages=page_numbers, raise_unicode_errors=False)


def collect_layout(
    input_pdf: Path,
    *,
    pages: str | None = None,
    tables: bool = True,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> dict[str, Any]:
    """Collect the per-page layout report of *input_pdf*."""
    validate_input_file(input_pdf, label="Input PDF")
    if max_chars < 0:
        raise CalpdfError("--max-chars must not be negative.", ErrorCode.ARGUMENT)

    total_pages = _page_count(input_pdf)
    if total_pages == 0:
        raise CalpdfError("Input PDF has no pages.", ErrorCode.INVALID_PDF)
    selected = parse_page_selection(pages, total_pages)
    page_numbers = sorted(selected) if selected is not None else None

    warnings: list[str] = []
    entries: list[dict[str, Any]] = []
    try:
        document = _open_pdfplumber(input_pdf, page_numbers)
    except CalpdfError:
        raise
    except Exception as exc:
        if "password" in str(exc).lower():
            raise CalpdfError(
                f"'{input_pdf}' is encrypted. Decrypt it first or provide a password.",
                ErrorCode.ENCRYPTED,
                {"path": str(input_pdf), "reason": "password_required"},
            ) from exc
        raise CalpdfError(
            f"Could not read '{input_pdf}': {message(exc)}",
            ErrorCode.INVALID_PDF,
            {"path": str(input_pdf)},
        ) from exc
    with document:
        for page in document.pages:
            try:
                entries.append(
                    _collect_page(
                        page,
                        tables=tables,
                        max_chars=max_chars,
                        warnings=warnings,
                    )
                )
            except Exception as exc:
                warnings.append(
                    f"Page {page.page_number}: layout extraction failed: {message(exc)}"
                )

    if entries and not any(entry["char_count"] for entry in entries):
        warnings.append("No text layer found. Run 'calpdf ocr' first.")

    return {
        "schema_version": 1,
        "file": str(input_pdf),
        "pages": total_pages,
        "options": {
            "pages": pages,
            "tables": tables,
            "max_chars": max_chars,
        },
        "layout": entries,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def _render_text(result: dict[str, Any]) -> str:
    lines = [f"{len(result['layout'])} page(s) in {result['file']}"]
    for entry in result["layout"]:
        lines.append(
            f"page {entry['page']}: {entry['width']:g}x{entry['height']:g} pt"
            f", rotation {entry['rotation']}"
            f", {entry['char_count']} chars"
            f", {len(entry['rules'])} rules"
            f", {len(entry['images'])} images"
            f", {len(entry['tables'])} tables"
        )
        for index, table in enumerate(entry["tables"], start=1):
            rows = " / ".join(
                " | ".join(cell or "" for cell in row) for row in table["rows"]
            )
            lines.append(f"  table {index}: {rows}")
    for warning in result["warnings"]:
        lines.append(f"warning: {warning}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    pages: str | None = typer.Option(
        None, "--pages", help="Pages to inspect, for example '1,4-6'. Default: all."
    ),
    tables: bool = typer.Option(
        True,
        "--tables/--no-tables",
        help="Detect tables and report their cells. Detection can be slow.",
    ),
    max_chars: int = typer.Option(
        DEFAULT_MAX_CHARS,
        "--max-chars",
        help="Maximum characters to report per page, 0 for no limit.",
    ),
    fmt: LayoutFormat = typer.Option(
        LayoutFormat.json,
        "--format",
        "-f",
        help="Output format: 'json' or 'text'",
    ),
) -> None:
    """Report per-page layout geometry: chars, rules, images and tables.

    Each selected page reports its size after rotation, its text, character
    boxes with font and size, drawn lines, rectangles and curves, image
    boxes, and detected tables with their cell text. Use --pages to limit
    the report and --no-tables to skip table detection on large documents.
    Coordinates are PDF points with a top-left origin.
    """
    try:
        result = collect_layout(
            input_pdf, pages=pages, tables=tables, max_chars=max_chars
        )
        if fmt is LayoutFormat.text:
            output.raw(_render_text(result))
        else:
            output.raw(json.dumps(result, indent=2, ensure_ascii=False))
    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
