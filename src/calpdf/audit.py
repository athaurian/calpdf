"""Bookmark coverage auditing for PDFs."""

from __future__ import annotations

import concurrent.futures
import json
import statistics
from enum import StrEnum
from pathlib import Path
from typing import Any

import pikepdf
import typer

from calpdf import errors, output
from calpdf.common import (
    AppError,
    guarded_output,
    message,
    run_ordered,
    validate_input_file,
    validate_output_dir,
)
from calpdf.toc import read_toc_from_pdf


class AuditFormat(StrEnum):
    text = "text"
    json = "json"


def _flatten(entries: list[dict[str, Any]], depth: int = 1) -> list[tuple[Any, int]]:
    flat: list[tuple[Any, int]] = []
    for entry in entries:
        flat.append((entry.get("page_number"), depth))
        flat.extend(_flatten(entry.get("children") or [], depth + 1))
    return flat


def collect_audit(input_pdf: Path, min_coverage: float = 0.15) -> dict[str, Any]:
    """Collect bookmark coverage metrics for *input_pdf*."""
    validate_input_file(input_pdf, label="Input PDF")

    with pikepdf.open(input_pdf) as pdf:
        pages = len(pdf.pages)
        if pages == 0:
            raise AppError("Input PDF has no pages.")
        entries = read_toc_from_pdf(pdf)
    flat = _flatten(entries)
    targets = [page for page, _ in flat if page]
    unique = sorted(set(targets))

    sequence = [1, *unique, pages]
    gaps = [b - a for a, b in zip(sequence, sequence[1:], strict=False)]

    return {
        "file": str(input_pdf),
        "pages": pages,
        "size_bytes": input_pdf.stat().st_size,
        "outline": {
            "top_level": len(entries),
            "total": len(flat),
            "max_depth": max((depth for _, depth in flat), default=0),
        },
        "targets": len(targets),
        "unique_targets": len(unique),
        "coverage": round(len(unique) / pages, 4),
        "per100_pages": round(len(flat) / pages * 100, 2),
        "first_target": unique[0] if unique else None,
        "last_target": unique[-1] if unique else None,
        "max_gap": max(gaps) if gaps else pages,
        "median_gap": int(statistics.median(gaps)) if gaps else None,
        "below_threshold": len(unique) / pages < min_coverage,
    }


def _audit_safe(
    item: tuple[Path, float],
) -> tuple[Path, dict[str, Any] | None, str | None]:
    """Audit one PDF, returning (path, record, error message) instead of raising."""
    pdf_path, min_coverage = item
    try:
        return pdf_path, collect_audit(pdf_path, min_coverage), None
    except Exception as exc:
        return pdf_path, None, message(exc)


def _collect_paths(paths: list[Path]) -> list[Path]:
    found: dict[Path, None] = {}
    for path in paths:
        if path.is_dir():
            for candidate in sorted(path.rglob("*")):
                if candidate.is_file() and candidate.suffix.lower() == ".pdf":
                    found[candidate] = None
        elif path.is_file():
            found[path] = None
        else:
            raise AppError(f"Path '{path}' not found.")
    return sorted(found)


def _summary(
    records: list[dict[str, Any]], error_count: int, threshold: float
) -> dict[str, Any]:
    ok = [r for r in records if "error" not in r]
    return {
        "files": len(records),
        "below_threshold": sum(1 for r in ok if r["below_threshold"]),
        "errors": error_count,
        "median_coverage": round(statistics.median([r["coverage"] for r in ok]), 4)
        if ok
        else None,
        "median_per100_pages": round(
            statistics.median([r["per100_pages"] for r in ok]), 2
        )
        if ok
        else None,
        "threshold": threshold,
    }


def _render_text(
    summary: dict[str, Any], records: list[dict[str, Any]], show_all: bool
) -> str:
    threshold_pct = summary["threshold"] * 100
    lines = [
        f"Audited {summary['files']} PDFs: {summary['below_threshold']} below "
        f"{threshold_pct:.1f}% coverage, {summary['errors']} unreadable. "
        f"Median coverage {summary['median_coverage'] * 100:.1f}%, median "
        f"{summary['median_per100_pages']:.2f} bookmarks/100 pages."
    ]

    rows = [r for r in records if "error" in r or show_all or r["below_threshold"]]
    if rows:
        header = (
            f"{'pages':>5}  {'bm':>4}  {'top':>3}  {'dep':>3}  {'uniq':>4}  "
            f"{'cov%':>6}  {'/100p':>5}  {'max_gap':>6}  file"
        )
        lines.extend(["", header, "-" * len(header)])
        for record in rows:
            if "error" in record:
                lines.append(f"{'-':>5}  {record['error']}  {record['file']}")
                continue
            lines.append(
                f"{record['pages']:>5}  {record['outline']['total']:>4}  "
                f"{record['outline']['top_level']:>3}  "
                f"{record['outline']['max_depth']:>3}  "
                f"{record['unique_targets']:>4}  {record['coverage'] * 100:>6.1f}  "
                f"{record['per100_pages']:>5.2f}  {record['max_gap']:>6}  "
                f"{record['file']}"
            )
    if not show_all and summary["below_threshold"]:
        lines.extend(["", "Use --all to list every PDF."])
    return "\n".join(lines)


def main(
    paths: list[Path] = typer.Argument(
        ..., help="PDF files or directories (searched recursively) to audit"
    ),
    fmt: AuditFormat = typer.Option(
        AuditFormat.text,
        "--format",
        "-f",
        help="Output format: 'text' (ranked summary) or 'json' (machine-readable)",
    ),
    output_file: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Write output to this file instead of standard output (JSON only)",
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    min_coverage: float = typer.Option(
        0.15,
        "--min-coverage",
        help="Flag PDFs whose bookmarked pages cover less than this fraction (0-1)",
    ),
    show_all: bool = typer.Option(
        False,
        "--all",
        help="List every PDF in text output, not only those below the threshold",
    ),
    jobs: int = typer.Option(
        1,
        "--jobs",
        "-j",
        help="Audit this many PDFs in parallel processes.",
    ),
) -> None:
    """Rank PDFs by how well their bookmarks cover the document.

    For each PDF the command reports the bookmark counts, the number of
    distinct pages that bookmarks target, the page coverage fraction, the
    bookmarks per 100 pages, and the largest unbookmarked page span. Files
    below --min-coverage are flagged, so a whole library can be ranked in one
    run. Use --format json to produce machine-readable output.
    """
    try:
        if not 0 <= min_coverage <= 1:
            raise AppError("--min-coverage must be between 0 and 1.")

        pdf_paths = _collect_paths(paths)
        if not pdf_paths:
            raise AppError("No PDF files found in the given paths.")

        work = [(pdf_path, min_coverage) for pdf_path in pdf_paths]
        workers = max(1, jobs)
        if workers == 1:
            results = [_audit_safe(item) for item in work]
        else:
            with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:
                results = run_ordered(pool, _audit_safe, work)

        records: list[dict[str, Any]] = []
        error_count = 0
        for pdf_path, record, error in results:
            if error is not None:
                error_count += 1
                output.warning(f"Could not audit '{pdf_path}': {error}")
                records.append({"file": str(pdf_path), "error": error})
                continue
            assert record is not None
            records.append(record)

        records.sort(key=lambda r: (r.get("coverage", 2), r["file"]))
        summary = _summary(records, error_count, min_coverage)

        if fmt == AuditFormat.json:
            text = json.dumps(
                {"schema_version": 1, "summary": summary, "files": records},
                indent=2,
                ensure_ascii=False,
            )
            if output_file is not None:
                validate_output_dir(output_file)
                with guarded_output(output_file, overwrite) as target:
                    assert target is not None
                    target.write_text(text, encoding="utf-8")
                output.info(f"Wrote audit to '{output_file}'.")
            else:
                output.raw(text)
        else:
            if output_file is not None:
                output.warning(
                    "--output is ignored with --format text (text is always "
                    "printed to the terminal)."
                )
            output.info(_render_text(summary, records, show_all))

    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
