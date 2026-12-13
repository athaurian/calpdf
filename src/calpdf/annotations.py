"""Inventory of the annotations attached to PDF pages.

Every entry of a page's ``/Annots`` array is recorded with its subtype,
geometry, contents, author, name, flags, and popup or in-reply-to relation.
Malformed entries are skipped with a warning instead of failing the run.
"""

from __future__ import annotations

import json
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import pikepdf
import typer

from calpdf import errors, output
from calpdf.common import AppError, message, validate_input_file, warn_about_recovery
from calpdf.errors import CalpdfError, ErrorCode
from calpdf.search import parse_page_selection


class AnnotationFormat(str, Enum):
    json = "json"
    text = "text"


def _resolve(pdf: Any, value: Any) -> Any:
    """Return the concrete object behind an indirect reference."""
    try:
        if value.is_indirect:
            return pdf.get_object(value.objgen)
    except (AttributeError, TypeError, ValueError):
        return value
    return value


def _name(value: Any) -> Optional[str]:
    """Return a PDF name as plain text, without the leading slash."""
    if value is None:
        return None
    text = str(value)
    return text[1:] if text.startswith("/") else text


def _text(value: Any) -> Optional[str]:
    """Return a PDF string as text, or None when it is missing or empty."""
    if value is None:
        return None
    return str(value) or None


def _object_id(value: Any) -> Optional[str]:
    """Return ``N G R`` for an indirect object, or None for a direct one."""
    try:
        number, generation = value.objgen
        number, generation = int(number), int(generation)
    except (AttributeError, TypeError, ValueError):
        return None
    if (number, generation) == (0, 0):
        return None
    return f"{number} {generation} R"


def _rect(value: Any) -> Optional[list[float]]:
    """Return a normalized rectangle, or None when it is malformed."""
    if value is None:
        return None
    try:
        numbers = [float(item) for item in value]
    except (TypeError, ValueError):
        return None
    if len(numbers) != 4:
        return None
    return [round(number, 2) for number in numbers]


def _flags(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _relation(annot: Any) -> Optional[dict[str, Any]]:
    """Describe the popup or in-reply-to target of *annot*."""
    for key, kind in (("/Popup", "popup"), ("/IRT", "irt")):
        target = annot.get(key)
        if target is None:
            continue
        record: dict[str, Any] = {"type": kind, "object": _object_id(target)}
        if isinstance(target, pikepdf.Dictionary):
            record["subtype"] = _name(target.get("/Subtype"))
            record["name"] = _text(target.get("/NM"))
        return record
    return None


def collect_annotations(
    input_pdf: Path,
    *,
    pages: Optional[str] = None,
    include_widgets: bool = False,
) -> dict[str, Any]:
    """Collect every annotation of *input_pdf* in page and array order."""
    validate_input_file(input_pdf, label="Input PDF")

    annotations: list[dict[str, Any]] = []
    warnings: list[str] = []
    try:
        pdf_context = pikepdf.open(input_pdf)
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
    with pdf_context as pdf:
        warn_about_recovery(pdf)
        total_pages = len(pdf.pages)
        if total_pages == 0:
            raise CalpdfError("Input PDF has no pages.", ErrorCode.INVALID_PDF)
        selected = parse_page_selection(pages, total_pages)

        for page_number, page in enumerate(pdf.pages, start=1):
            if selected is not None and page_number not in selected:
                continue
            raw_annots = page.obj.get("/Annots")
            if raw_annots is None:
                continue
            annots = _resolve(pdf, raw_annots)
            if not isinstance(annots, pikepdf.Array):
                warnings.append(
                    f"Page {page_number}: /Annots is not an array, skipped."
                )
                continue
            for position, raw_entry in enumerate(annots):
                entry = _resolve(pdf, raw_entry)
                if not isinstance(entry, pikepdf.Dictionary):
                    warnings.append(
                        f"Page {page_number}: /Annots entry {position} is not a "
                        "dictionary, skipped."
                    )
                    continue
                subtype = _name(entry.get("/Subtype"))
                if subtype is None:
                    warnings.append(
                        f"Page {page_number}: /Annots entry {position} has no "
                        "/Subtype, skipped."
                    )
                    continue
                is_widget = subtype == "Widget"
                if is_widget and not include_widgets:
                    continue
                annotations.append(
                    {
                        "subtype": subtype,
                        "page": page_number,
                        "rect": _rect(entry.get("/Rect")),
                        "contents": _text(entry.get("/Contents")),
                        "author": _text(entry.get("/T")),
                        "name": _text(entry.get("/NM")),
                        "flags": _flags(entry.get("/F")),
                        "isWidget": is_widget,
                        "relation": _relation(entry),
                    }
                )

    return {
        "schemaVersion": 1,
        "file": str(input_pdf),
        "pages": total_pages,
        "annotations": annotations,
        "warnings": warnings,
    }


def _render_text(result: dict[str, Any]) -> str:
    lines = [
        f"{len(result['annotations'])} annotation(s) in {result['file']} "
        f"({result['pages']} pages)"
    ]
    for annot in result["annotations"]:
        label = annot["subtype"] + (" (widget)" if annot["isWidget"] else "")
        details = [f"p. {annot['page']}"]
        if annot["contents"]:
            details.append(annot["contents"])
        if annot["author"]:
            details.append(f"by {annot['author']}")
        if annot["name"]:
            details.append(f"name {annot['name']}")
        if annot["flags"]:
            details.append(f"flags {annot['flags']}")
        if annot["relation"]:
            relation = annot["relation"]
            details.append(f"{relation['type']} {relation.get('object') or '?'}")
        lines.append(f"{label}: " + ", ".join(details))
    for warning in result["warnings"]:
        lines.append(f"warning: {warning}")
    return "\n".join(lines)


def main(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    pages: Optional[str] = typer.Option(
        None, "--pages", help="Pages to inspect, for example '1,4-6'"
    ),
    include_widgets: bool = typer.Option(
        False, "--include-widgets", help="Include form widget annotations"
    ),
    fmt: AnnotationFormat = typer.Option(
        AnnotationFormat.json,
        "--format",
        "-f",
        help="Output format: 'json' or 'text'",
    ),
) -> None:
    """List the annotations of a PDF.

    Each annotation reports its subtype, page, rectangle, contents,
    author, name, flags, whether it is a form widget, and the popup or
    in-reply-to annotation it points at. Widget annotations are excluded
    unless --include-widgets is given. Malformed entries are skipped and
    reported in warnings.
    """
    try:
        result = collect_annotations(
            input_pdf, pages=pages, include_widgets=include_widgets
        )
        if fmt is AnnotationFormat.text:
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
