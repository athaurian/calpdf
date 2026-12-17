"""Embedded image inventory and extraction with poppler's ``pdfimages``.

``pdfimages -list`` reports each embedded image's native width, height,
colour space, bits per component, encoding, and stored size. ``pdfimages``
alone writes the pixel data, so extraction runs it per contiguous page run
with a run-specific prefix and pairs the written files back to the list rows
by order.

The command is read-only for the input PDF. Extraction writes only into an
existing directory the caller names, and the plugin points that at its
scratch root.
"""

from __future__ import annotations

import json
import re
from enum import StrEnum
from pathlib import Path
from typing import Any

import pikepdf
import typer

from calpdf import output
from calpdf.common import (
    message,
    require_tool,
    run_tool,
    validate_input_file,
    warn_about_recovery,
)
from calpdf.errors import CalpdfError, ErrorCode
from calpdf.pagespec import format_page_range, parse_page_spec


class ImagesFormat(StrEnum):
    json = "json"
    text = "text"


class ImageEncoding(StrEnum):
    """Output encoding for extraction. Native keeps the stored codec."""

    png = "png"
    jpeg = "jpeg"
    native = "native"


_SIZE_UNITS = {"B": 1, "K": 1024, "M": 1024**2, "G": 1024**3}
_SIZE_PATTERN = re.compile(r"^([\d.]+)([BKMG])$", re.IGNORECASE)
_EXTRACT_FLAGS = {
    ImageEncoding.png: ["-png"],
    ImageEncoding.jpeg: ["-j"],
    ImageEncoding.native: ["-all"],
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


def _size_bytes(token: str) -> int | None:
    """Parse a pdfimages size such as ``617B`` or ``1.2M`` into bytes."""
    match = _SIZE_PATTERN.match(token.strip())
    if not match:
        return None
    return int(float(match.group(1)) * _SIZE_UNITS[match.group(2).upper()])


def _number(token: str, cast: type = int) -> Any:
    try:
        return cast(token)
    except ValueError:
        return None


def _parse_list_row(line: str) -> dict[str, Any] | None:
    """Turn one pdfimages -list row into a record, or None for a header."""
    parts = line.split()
    # page num type width height color comp bpc enc interp obj gen x-ppi y-ppi size ratio
    if len(parts) < 16 or not parts[0].isdigit():
        return None
    return {
        "page": int(parts[0]),
        "num": int(parts[1]),
        "type": parts[2],
        "width": _number(parts[3]),
        "height": _number(parts[4]),
        "color": parts[5],
        "components": _number(parts[6]),
        "bpc": _number(parts[7]),
        "encoding": parts[8],
        "interpolated": parts[9] == "yes",
        "object": f"{parts[10]} {parts[11]}",
        "x_ppi": _number(parts[12]),
        "y_ppi": _number(parts[13]),
        "size_bytes": _size_bytes(parts[14]),
    }


def _runs(page_numbers: list[int]) -> list[tuple[int, int]]:
    """Group sorted page numbers into inclusive contiguous runs."""
    runs: list[tuple[int, int]] = []
    for page in page_numbers:
        if runs and page == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], page)
        else:
            runs.append((page, page))
    return runs


def _pdfimages_args(input_pdf: Path, first: int, last: int) -> list[str]:
    return ["-f", str(first), "-l", str(last), str(input_pdf)]


def collect_images(
    input_pdf: Path,
    *,
    pages: str | None = None,
    extract: Path | None = None,
    encoding: ImageEncoding = ImageEncoding.png,
    prefix: str = "image",
) -> dict[str, Any]:
    """List embedded images in *input_pdf* and optionally extract them.

    *pages* accepts the shared page grammar. *extract* must be an existing
    directory. Extracted files carry the run's page range in their prefix so
    a file name maps back to its list row without collisions between runs.
    """
    validate_input_file(input_pdf, label="Input PDF")
    total_pages = _page_count(input_pdf)
    if total_pages == 0:
        raise CalpdfError("Input PDF has no pages.", ErrorCode.INVALID_PDF)
    selected = (
        parse_page_spec(pages, total_pages, allow_duplicates=False)
        if pages is not None and pages.strip()
        else list(range(1, total_pages + 1))
    )
    if extract is not None:
        if not extract.is_dir():
            raise CalpdfError(
                f"Extraction directory '{extract}' does not exist.",
                ErrorCode.WRITE,
                {"path": str(extract)},
            )
    require_tool("pdfimages")

    records: list[dict[str, Any]] = []
    for first, last in _runs(sorted(set(selected))):
        stdout, _ = run_tool(
            "pdfimages", ["-list", *_pdfimages_args(input_pdf, first, last)]
        )
        for line in stdout.splitlines():
            record = _parse_list_row(line)
            if record is not None:
                records.append(record)

    report: dict[str, Any] = {
        "schema_version": 1,
        "file": str(input_pdf),
        "pages": total_pages,
        "selection": (
            format_page_range(selected) if pages is not None and pages.strip() else None
        ),
        "count": len(records),
        "images": records,
        "warnings": [],
    }
    if extract is not None:
        extracted = _extract(
            input_pdf,
            records,
            extract,
            encoding,
            prefix,
            report["warnings"],
        )
        report["extracted"] = extracted
    return report


def _extract(
    input_pdf: Path,
    records: list[dict[str, Any]],
    directory: Path,
    encoding: ImageEncoding,
    prefix: str,
    warnings: list[str],
) -> list[dict[str, Any]]:
    """Write the selected images and pair each file with its list row."""
    by_page: dict[int, list[dict[str, Any]]] = {}
    for record in records:
        by_page.setdefault(record["page"], []).append(record)
    extracted: list[dict[str, Any]] = []
    runs = _runs(sorted(by_page))
    for first, last in runs:
        run_prefix = directory / f"{prefix}-p{first}"
        run_tool(
            "pdfimages",
            [
                *_EXTRACT_FLAGS[encoding],
                *_pdfimages_args(input_pdf, first, last),
                str(run_prefix),
            ],
        )
        files = sorted(
            entry
            for entry in directory.iterdir()
            if entry.is_file() and entry.name.startswith(run_prefix.name + "-")
        )
        rows = [
            record
            for page in range(first, last + 1)
            for record in by_page.get(page, [])
        ]
        if len(files) != len(rows):
            warnings.append(
                f"Pages {first}-{last}: pdfimages wrote {len(files)} files for "
                f"{len(rows)} listed images, so files are reported unpaired."
            )
            extracted.extend(
                {"file": str(entry), "paired": False} for entry in files
            )
            continue
        for entry, row in zip(files, rows):
            extracted.append(
                {
                    "file": str(entry),
                    "paired": True,
                    "page": row["page"],
                    "num": row["num"],
                    "width": row["width"],
                    "height": row["height"],
                    "encoding": row["encoding"],
                }
            )
    return extracted


def _summary(report: dict[str, Any]) -> str:
    lines = [
        f"{report['count']} embedded image(s) in {report['file']}",
    ]
    for record in report["images"]:
        lines.append(
            f"  page {record['page']}: {record['width']}x{record['height']} "
            f"{record['color']} {record['encoding']} ({record['size_bytes']} bytes)"
        )
    for entry in report.get("extracted", []):
        lines.append(f"  wrote {entry['file']}")
    for warning in report["warnings"]:
        lines.append(f"warning: {warning}")
    return "\n".join(lines)


def main(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    pages: str | None = typer.Option(
        None,
        "--pages",
        "-P",
        help="Page selection such as '1,4-6'. Defaults to every page.",
    ),
    extract: Path | None = typer.Option(
        None,
        "--extract",
        "-e",
        help="Existing directory to write extracted images into.",
    ),
    encoding: ImageEncoding = typer.Option(
        ImageEncoding.png,
        "--encoding",
        help="Extraction encoding: png, jpeg, or native.",
    ),
    prefix: str = typer.Option(
        "image",
        "--prefix",
        help="File-name prefix for extracted images.",
    ),
    fmt: ImagesFormat = typer.Option(
        ImagesFormat.json,
        "--format",
        "-f",
        help="Output format: json or text.",
    ),
) -> None:
    """List embedded images with native dimensions, and optionally extract them."""
    report = collect_images(
        input_pdf,
        pages=pages,
        extract=extract,
        encoding=encoding,
        prefix=prefix,
    )
    if fmt is ImagesFormat.text:
        output.raw(_summary(report))
        return
    output.raw(json.dumps(report, indent=2, ensure_ascii=False))
