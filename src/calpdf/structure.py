"""Structure tree text from tagged PDFs.

The command walks ``/StructTreeRoot`` and reports one entry per structure
element: its page number when ``/Pg`` resolves to a page, its role, and its
``/Alt`` or ``/ActualText`` text. Malformed entries are skipped with a warning
instead of failing the run, and an untagged PDF produces an empty entry list.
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

# Guard against a malformed tree that nests forever.
_MAX_DEPTH = 64


class StructureFormat(StrEnum):
    json = "json"
    text = "text"


# ---------------------------------------------------------------------------
# PDF helpers
# ---------------------------------------------------------------------------


def _resolve(pdf: pikepdf.Pdf, value: Any) -> Any:
    """Return the concrete object behind an indirect reference."""
    try:
        if value.is_indirect:
            return pdf.get_object(value.objgen)
    except (AttributeError, TypeError, ValueError):
        return value
    return value


def _name(value: Any) -> str | None:
    """Return a PDF name as plain text, without the leading slash."""
    if value is None:
        return None
    text = str(value)
    return text[1:] if text.startswith("/") else text


def _text(value: Any) -> str | None:
    """Return a PDF string as text, or None when it is missing or empty."""
    if value is None:
        return None
    return str(value) or None


def _identity(value: Any) -> Any:
    """Return a stable key for cycle detection."""
    try:
        objgen = value.objgen
    except AttributeError:
        return id(value)
    return objgen if objgen != (0, 0) else id(value)


def _page_map(pdf: pikepdf.Pdf) -> dict[tuple[int, int], int]:
    return {page.obj.objgen: index for index, page in enumerate(pdf.pages, start=1)}


def _page_number(
    pdf: pikepdf.Pdf,
    value: Any,
    page_map: dict[tuple[int, int], int],
) -> int | None:
    """Resolve a ``/Pg`` reference to a 1-based page number, or None."""
    page = _resolve(pdf, value)
    try:
        return page_map.get(page.objgen)
    except AttributeError:
        return None


# ---------------------------------------------------------------------------
# Structure tree walk
# ---------------------------------------------------------------------------


class _StructureWalker:
    """Collect structure elements in tree order with inherited page numbers."""

    def __init__(self, pdf: pikepdf.Pdf) -> None:
        self.pdf = pdf
        self.page_map = _page_map(pdf)
        self.entries: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self._seen: set[Any] = set()

    def walk(
        self,
        kids: Any,
        inherited_page: int | None,
        depth: int = 0,
    ) -> None:
        if kids is None:
            return
        if depth > _MAX_DEPTH:
            self.warnings.append(
                f"Structure tree is deeper than {_MAX_DEPTH} levels, truncated."
            )
            return
        items = list(kids) if isinstance(kids, pikepdf.Array) else [kids]
        for item in items:
            resolved = _resolve(self.pdf, item)
            if isinstance(resolved, int):
                # An MCID marks page content, not a structure element.
                continue
            if not isinstance(resolved, pikepdf.Dictionary):
                self.warnings.append(
                    f"Structure kid {resolved!r} is not a dictionary, skipped."
                )
                continue
            entry_type = resolved.get("/Type")
            if entry_type in (pikepdf.Name("/MCR"), pikepdf.Name("/OBJR")):
                continue
            if "/S" not in resolved:
                self.warnings.append("Structure kid without /S (role), skipped.")
                continue
            self.element(resolved, inherited_page, depth)

    def element(
        self,
        element: Any,
        inherited_page: int | None,
        depth: int,
    ) -> None:
        key = _identity(element)
        if key in self._seen:
            role = _name(element.get("/S")) or "?"
            self.warnings.append(f"Structure tree contains a cycle at {role}, skipped.")
            return
        self._seen.add(key)
        page = _page_number(self.pdf, element.get("/Pg"), self.page_map)
        if page is None:
            page = inherited_page
        self.entries.append(
            {
                "page": page,
                "role": _name(element.get("/S")),
                "alt": _text(element.get("/Alt")),
                "actual_text": _text(element.get("/ActualText")),
            }
        )
        self.walk(element.get("/K"), page, depth + 1)


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------


def collect_structure(input_pdf: Path) -> dict[str, Any]:
    """Walk the structure tree of *input_pdf* and return its text entries."""
    validate_input_file(input_pdf, label="Input PDF")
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
        root = _resolve(pdf, pdf.Root.get("/StructTreeRoot"))
        tagged = isinstance(root, pikepdf.Dictionary)
        warnings: list[str] = []
        entries: list[dict[str, Any]] = []
        if root is not None and not tagged:
            warnings.append("/StructTreeRoot is not a dictionary, skipped.")
        if tagged:
            walker = _StructureWalker(pdf)
            walker.walk(root.get("/K"), None)
            entries = walker.entries
            warnings.extend(walker.warnings)
    return {
        "schema_version": 1,
        "file": str(input_pdf),
        "pages": total_pages,
        "tagged": tagged,
        "entries": entries,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _render_text(result: dict[str, Any]) -> str:
    count = len(result["entries"])
    noun = "entry" if count == 1 else "entries"
    state = "tagged" if result["tagged"] else "not tagged"
    lines = [f"{count} structure {noun} in {result['file']} ({state})"]
    for entry in result["entries"]:
        page = f"p. {entry['page']}" if entry["page"] is not None else "p. ?"
        line = f"{page} {entry['role'] or '?'}"
        if entry["alt"]:
            line += f" alt: {entry['alt']}"
        if entry["actual_text"]:
            line += f" actual: {entry['actual_text']}"
        lines.append(line)
    for warning in result["warnings"]:
        lines.append(f"warning: {warning}")
    return "\n".join(lines)


def main(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    fmt: StructureFormat = typer.Option(
        StructureFormat.json,
        "--format",
        "-f",
        help="Output format: 'json' or 'text'",
    ),
) -> None:
    """Show the structure tree text of a tagged PDF.

    Each structure element reports its page number when it can be resolved,
    its role, and its /Alt and /ActualText entries. An untagged PDF produces
    an empty entry list with tagged set to false.
    """
    try:
        result = collect_structure(input_pdf)
        if fmt is StructureFormat.text:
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
