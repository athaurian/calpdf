"""Full-text search across the pages of a PDF.

Page text comes from ``pdftotext``. Matching uses the ``regex`` module so a
catastrophic pattern stops at a timeout instead of hanging the command.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import pikepdf
import regex  # type: ignore[import-untyped]
import typer

from calpdf import errors, output
from calpdf.common import AppError, message, validate_input_file, warn_about_recovery
from calpdf.errors import CalpdfError, ErrorCode
from calpdf.pagespec import parse_page_spec
from calpdf.textnorm import _normalize_space

# Seconds allowed for matching on one page. A catastrophic pattern is
# stopped at this limit instead of hanging the command.
MATCH_TIMEOUT_SECONDS = 2.0


class SearchFormat(str, Enum):
    json = "json"
    text = "text"


def _require_pdftotext() -> None:
    if shutil.which("pdftotext") is None:
        raise CalpdfError(
            "'pdftotext' was not found on PATH. Search needs poppler to extract "
            "page text. Install the poppler utilities.",
            ErrorCode.TOOL_MISSING,
            {"tool": "pdftotext"},
        )


def read_page_text(input_pdf: Path, page_count: int) -> list[str]:
    """Return the extracted text of every page, padded to *page_count*.

    ``pdftotext`` separates pages with a form feed. The trailing separator
    produces one extra empty chunk, and documents with an incomplete text
    layer produce fewer chunks, so the list is truncated and padded to the
    real page count.
    """
    proc = subprocess.run(
        ["pdftotext", str(input_pdf), "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise CalpdfError(
            f"pdftotext failed: {proc.stderr.strip()[:200]}",
            ErrorCode.TOOL_FAILED,
            {"tool": "pdftotext", "exitCode": proc.returncode},
        )
    pages = proc.stdout.split("\f")[:page_count]
    pages.extend([""] * (page_count - len(pages)))
    return pages


def parse_page_selection(spec: Optional[str], total_pages: int) -> Optional[set[int]]:
    """Parse a page selection such as ``1,4-6,9-`` into page numbers.

    Returns ``None`` when *spec* is empty. Ranges are inclusive and 1-based,
    and the open form ``4-`` runs to the last page. Every page must exist in
    the document.
    """
    if spec is None or not spec.strip():
        return None
    return set(
        parse_page_spec(
            spec,
            total_pages,
            allow_duplicates=False,
            preserve_order=False,
        )
    )


def _build_pattern(query: str, use_regex: bool, case_sensitive: bool) -> Any:
    """Compile *query* into a pattern, escaping it for a literal search."""
    source = query if use_regex else regex.escape(query)
    flags = 0 if case_sensitive else regex.IGNORECASE
    try:
        return regex.compile(source, flags)
    except regex.error as exc:
        raise CalpdfError(
            f"Invalid regular expression: {message(exc)}", ErrorCode.ARGUMENT
        ) from None


def collect_search(
    input_pdf: Path,
    query: str,
    *,
    use_regex: bool = False,
    case_sensitive: bool = False,
    pages: Optional[str] = None,
    context: int = 80,
    max_results: int = 200,
) -> dict[str, Any]:
    """Find *query* in *input_pdf* and return the machine-readable result."""
    validate_input_file(input_pdf, label="Input PDF")
    if not query:
        raise CalpdfError("--query must not be empty.", ErrorCode.ARGUMENT)
    if context < 0:
        raise CalpdfError("--context must be zero or greater.", ErrorCode.ARGUMENT)
    if max_results < 1:
        raise CalpdfError("--max-results must be at least 1.", ErrorCode.ARGUMENT)
    _require_pdftotext()

    try:
        with pikepdf.open(input_pdf) as pdf:
            warn_about_recovery(pdf)
            total_pages = len(pdf.pages)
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
    if total_pages == 0:
        raise CalpdfError("Input PDF has no pages.", ErrorCode.INVALID_PDF)

    page_texts = read_page_text(input_pdf, total_pages)
    selected = parse_page_selection(pages, total_pages)
    pattern = _build_pattern(query, use_regex, case_sensitive)

    matches: list[dict[str, Any]] = []
    truncated = False
    for page_number, raw_text in enumerate(page_texts, start=1):
        if selected is not None and page_number not in selected:
            continue
        text = _normalize_space(raw_text)
        if not text:
            continue
        try:
            for found in pattern.finditer(text, timeout=MATCH_TIMEOUT_SECONDS):
                if len(matches) >= max_results:
                    truncated = True
                    break
                start, end = found.span()
                matches.append(
                    {
                        "page": page_number,
                        "start": start,
                        "end": end,
                        "text": found.group(0),
                        "context": text[
                            max(0, start - context) : min(len(text), end + context)
                        ],
                    }
                )
        except TimeoutError:
            raise CalpdfError(
                "The regular expression took longer than "
                f"{MATCH_TIMEOUT_SECONDS:g} seconds on page {page_number}. "
                "Simplify the pattern or narrow --pages.",
                ErrorCode.TIMEOUT,
                {"page": page_number},
            ) from None
        if truncated:
            break

    warnings: list[str] = []
    if not any(text.strip() for text in page_texts):
        warnings.append("No text layer found. Run 'calpdf ocr' first.")

    return {
        "schemaVersion": 1,
        "file": str(input_pdf),
        "query": query,
        "options": {
            "regex": use_regex,
            "caseSensitive": case_sensitive,
            "pages": pages,
            "context": context,
            "maxResults": max_results,
        },
        "matches": matches,
        "truncated": truncated,
        "warnings": warnings,
    }


def _render_text(result: dict[str, Any]) -> str:
    lines = [
        f"{len(result['matches'])} match(es) for {result['query']!r} "
        f"in {result['file']}"
    ]
    if result["truncated"]:
        lines.append("(truncated at --max-results)")
    for match in result["matches"]:
        lines.append(
            f"p. {match['page']} [{match['start']}-{match['end']}] {match['text']}"
        )
        lines.append(f"    {match['context']}")
    for warning in result["warnings"]:
        lines.append(f"warning: {warning}")
    return "\n".join(lines)


def main(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    query: str = typer.Option(
        ..., "--query", "-q", help="Text or regular expression to search for"
    ),
    use_regex: bool = typer.Option(
        False, "--regex", help="Treat --query as a regular expression"
    ),
    case_sensitive: bool = typer.Option(
        False, "--case-sensitive", help="Match letter case exactly"
    ),
    pages: Optional[str] = typer.Option(
        None, "--pages", help="Pages to search, for example '1,4-6'"
    ),
    context: int = typer.Option(
        80, "--context", help="Characters of context on each side of a match"
    ),
    max_results: int = typer.Option(
        200, "--max-results", help="Stop after this many matches"
    ),
    fmt: SearchFormat = typer.Option(
        SearchFormat.json,
        "--format",
        "-f",
        help="Output format: 'json' or 'text'",
    ),
) -> None:
    """Search the text of a PDF and report every match.

    The command extracts the text layer of each page and finds
    non-overlapping matches. A literal query is matched as plain text
    unless --regex is given, and matching ignores case unless
    --case-sensitive is set. Each match reports its page, character
    offsets, matched text, and a context snippet.

    Use --pages to limit the search and --max-results to cap the output.
    A regular expression that runs too long is stopped with an error
    instead of hanging.
    """
    try:
        result = collect_search(
            input_pdf,
            query,
            use_regex=use_regex,
            case_sensitive=case_sensitive,
            pages=pages,
            context=context,
            max_results=max_results,
        )
        if fmt is SearchFormat.text:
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
