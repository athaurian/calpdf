from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path

import typer

from calpdf import errors, output
from calpdf.common import AppError
from calpdf.linkrefs import annotate, pipeline

# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class LinkFormat(StrEnum):
    json = "json"
    text = "text"


def link_refs(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    output_pdf: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Write the annotated PDF here (required unless --in-place or --dry-run)",
    ),
    in_place: bool = typer.Option(
        False,
        "--in-place",
        help="Annotate the input PDF in place, keeping a '.bak' backup",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Report the links without writing anything"
    ),
    fmt: LinkFormat = typer.Option(
        LinkFormat.json,
        "--format",
        "-f",
        help="Report format: 'json' (default) or 'text'.",
    ),
    max_links: int = typer.Option(
        500, "--max-links", help="Maximum number of link annotations to keep."
    ),
    pages: int = typer.Option(
        30,
        "--pages",
        help="How many leading pages to search for ToC-like front matter.",
    ),
    no_cache: bool = typer.Option(
        False, "--no-cache", help="Disable the extraction cache for text and spans."
    ),
    cache_dir: Path | None = typer.Option(
        None,
        "--cache-dir",
        help="Directory for cached extraction results (default: user cache dir).",
    ),
    invalidate_signatures: bool = typer.Option(
        False,
        "--invalidate-signatures",
        help="Allow writing to a digitally signed PDF, invalidating its signatures.",
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    from_backup: bool = typer.Option(
        False,
        "--from-backup",
        help="Read the '.bak' backup as the source instead of the current PDF",
    ),
) -> None:
    """Add internal links for page, chapter, section and figure cross-references.

    References such as 'page 42', 'pp. 12-15', 'chapter 3', 'section 2.1' or
    'fig. 7' are detected in the text. Printed page numbers are mapped to
    physical pages with the same mapping as 'enrich-toc', sections are matched
    against the outline or detected headings, and figures only link when a
    matching caption line exists. Ambiguous references are dropped, never
    guessed. The annotated PDF is written to '--output', or in place with
    '--in-place'. The JSON report on stdout lists every link and every drop
    reason.
    """
    try:
        if not dry_run and not in_place and output_pdf is None:
            raise AppError(
                "Choose a destination: '--output PATH', '--in-place', or '--dry-run'."
            )
        result, links = pipeline.plan_links(
            input_pdf,
            pages=pages,
            max_links=max_links,
            use_cache=not no_cache,
            cache_dir=cache_dir,
        )
        if not dry_run:
            if links:
                out_file, _backup, written = annotate.write_links(
                    input_pdf,
                    links,
                    output_pdf,
                    in_place,
                    invalidate_signatures=invalidate_signatures,
                    overwrite=overwrite,
                    from_backup=from_backup,
                )
                result["output_file"] = str(out_file)
                result["stats"]["written"] = written
            else:
                result["stats"]["written"] = 0

        if fmt is LinkFormat.text:
            output.raw(pipeline.render_links_text(result))
        else:
            output.raw(json.dumps(result, indent=2, ensure_ascii=False))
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
