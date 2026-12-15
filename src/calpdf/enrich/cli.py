from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path

import typer

from calpdf import errors, output
from calpdf.common import AppError, guarded_output, validate_output_dir
from calpdf.enrich import pipeline
from calpdf.enrich.render import render_enrich_text
from calpdf.toc import count_toc_entries

# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class EnrichFormat(StrEnum):
    json = "json"
    text = "text"


def enrich_toc(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    output_file: Path | None = typer.Option(
        None, "--output", "-o", help="Output file (default: stdout)"
    ),
    fmt: EnrichFormat = typer.Option(
        EnrichFormat.json,
        "--format",
        "-f",
        help="Output format: 'json' (default, apply-toc compatible) or 'text'.",
    ),
    only_missing: bool = typer.Option(
        False,
        "--only-missing",
        help="Keep the existing outline and add only entries it does not cover.",
    ),
    merge_tolerance: int = typer.Option(
        2,
        "--merge-tolerance",
        help="Pages of slack when --only-missing decides an entry is covered.",
    ),
    headings_only: bool = typer.Option(
        False,
        "--headings-only",
        help="Build the ToC from validated typographic headings only.",
    ),
    min_confidence: float = typer.Option(
        0.8,
        "--min-confidence",
        help="Drop entries whose confidence is below this value (0-1).",
    ),
    max_depth: int = typer.Option(
        3, "--max-depth", help="Maximum nesting depth of the proposed ToC."
    ),
    pages: int = typer.Option(
        30, "--pages", help="How many leading pages to search for the printed ToC."
    ),
    no_cache: bool = typer.Option(
        False,
        "--no-cache",
        help="Disable the extraction cache for page text and spans.",
    ),
    cache_dir: Path | None = typer.Option(
        None,
        "--cache-dir",
        help="Directory for cached extraction results (default: user cache dir).",
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
) -> None:
    """Propose a table of contents for a PDF from its own content.

    The command reads the printed ToC pages, maps printed page numbers to
    physical pages, detects headings from the text layout, and reconciles the
    two into a confidence-scored ToC. The PDF is never modified. JSON output
    uses the same entry format as 'export-toc', plus 'confidence' and
    'evidence' keys, so it can be passed to 'apply-toc'.
    """
    try:
        result = pipeline.collect_enrich(
            input_pdf,
            pages=pages,
            max_depth=max_depth,
            min_confidence=min_confidence,
            only_missing=only_missing,
            merge_tolerance=merge_tolerance,
            headings_only=headings_only,
            use_cache=not no_cache,
            cache_dir=cache_dir,
        )
        if fmt is EnrichFormat.text:
            if output_file:
                output.warning(
                    "--output is ignored with --format text (text is always "
                    "printed to the terminal)."
                )
            output.raw(render_enrich_text(result))
        else:
            data = json.dumps(result["entries"], indent=2, ensure_ascii=False)
            if output_file:
                validate_output_dir(output_file)
                with guarded_output(output_file, overwrite) as target:
                    assert target is not None
                    target.write_text(data + "\n", encoding="utf-8")
                output.info(
                    f"Wrote {count_toc_entries(result['entries'])} proposed "
                    f"entries to '{output_file}'."
                )
            else:
                output.raw(data)
        for warning in result["warnings"]:
            output.warning(warning)

    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
