"""Math OCR for one PDF region, backed by texify.

texify and its pinned transformers live in the optional ``math`` extra, so
both are imported lazily inside the command. The region is rendered with
pdftoppm, like region OCR, and recognized with greedy decoding.

Install the extra on CPU with ``uv tool install --torch-backend cpu
'calpdf[math]'`` so torch does not pull the CUDA wheels.
"""

from __future__ import annotations

import json
import math
import tempfile
from enum import StrEnum
from pathlib import Path
from typing import Any

import pikepdf
import typer
from PIL import Image

from calpdf import output
from calpdf.common import (
    AppError,
    atomic_write,
    locked_paths,
    message,
    require_absent_output,
    require_tool,
    run_tool,
)
from calpdf.errors import CalpdfError, ErrorCode, fail

_DEFAULT_DPI = 300
_INSTALL_HINT = "Install the optional math extra: pip install 'calpdf\\[math]'"


class MathOcrFormat(StrEnum):
    json = "json"
    text = "text"


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _validate_input(input_pdf: Path) -> None:
    if input_pdf.is_file():
        return
    backup = input_pdf.with_name(input_pdf.name + ".bak")
    hint = (
        f" A backup exists at '{backup}'. Restore it first with "
        f"`calpdf restore '{input_pdf}'`."
        if backup.is_file()
        else ""
    )
    raise CalpdfError(
        f"Input PDF '{input_pdf}' not found.{hint}",
        ErrorCode.INPUT,
        {"path": str(input_pdf), "reason": "missing"},
    )


def _open_pdf(input_pdf: Path) -> pikepdf.Pdf:
    """Open *input_pdf*, mapping encryption and damage to stable codes."""
    try:
        return pikepdf.open(input_pdf)
    except pikepdf.PasswordError as exc:
        raise CalpdfError(
            f"Input PDF '{input_pdf}' is encrypted. Decrypt it first, for "
            "example with 'qpdf --decrypt'.",
            ErrorCode.ENCRYPTED,
            {"path": str(input_pdf), "reason": "password_required"},
        ) from exc
    except pikepdf.PdfError as exc:
        raise CalpdfError(
            f"Input PDF '{input_pdf}' is invalid or unreadable: {message(exc)}",
            ErrorCode.INVALID_PDF,
            {"path": str(input_pdf)},
        ) from exc


def _parse_bbox(text: str) -> tuple[float, float, float, float]:
    """Parse ``x0,y0,x1,y1`` in PDF points with a top-left origin."""
    parts = [part.strip() for part in text.split(",")]
    if len(parts) != 4:
        raise CalpdfError(
            "--bbox must be four comma-separated numbers: x0,y0,x1,y1.",
            ErrorCode.ARGUMENT,
        )
    try:
        x0, y0, x1, y1 = (float(part) for part in parts)
    except ValueError as exc:
        raise CalpdfError(
            f"Invalid --bbox value '{text}'.", ErrorCode.ARGUMENT
        ) from exc
    if not all(math.isfinite(value) for value in (x0, y0, x1, y1)):
        raise CalpdfError("--bbox values must be finite numbers.", ErrorCode.ARGUMENT)
    if x0 < 0 or y0 < 0:
        raise CalpdfError("--bbox x0 and y0 must not be negative.", ErrorCode.ARGUMENT)
    if x1 <= x0 or y1 <= y0:
        raise CalpdfError("--bbox must have x1 > x0 and y1 > y0.", ErrorCode.ARGUMENT)
    return x0, y0, x1, y1


def _page_box(page: pikepdf.Page) -> tuple[float, float, float, float]:
    """Return the CropBox (or MediaBox) of *page* as a normalized rectangle."""
    box = page.obj.get("/CropBox") or page.obj.get("/MediaBox")
    if box is None or len(box) < 4:
        return (0.0, 0.0, 612.0, 792.0)
    x0, y0, x1, y1 = (float(box[index]) for index in range(4))
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _clip_region(
    page: pikepdf.Page,
    page_number: int,
    bbox: tuple[float, float, float, float],
) -> tuple[tuple[float, float, float, float], list[str]]:
    """Clip *bbox* to the displayed page and return it with any warnings."""
    x0, y0, x1, y1 = _page_box(page)
    page_width = x1 - x0
    page_height = y1 - y0
    rotation = int(page.obj.get("/Rotate", 0)) % 360
    if rotation in (90, 270):
        page_width, page_height = page_height, page_width
    if page_width <= 0 or page_height <= 0:
        raise CalpdfError(
            f"Page {page_number} has no usable page box.", ErrorCode.INVALID_PDF
        )

    bx0, by0, bx1, by1 = bbox
    if bx0 >= page_width or by0 >= page_height:
        raise CalpdfError(
            f"--bbox {bx0:g},{by0:g},{bx1:g},{by1:g} does not intersect "
            f"page {page_number} ({page_width:g}x{page_height:g} points).",
            ErrorCode.ARGUMENT,
        )
    clipped = (bx0, by0, min(bx1, page_width), min(by1, page_height))
    warnings: list[str] = []
    if clipped != bbox:
        warnings.append(
            f"--bbox was clamped to page {page_number}: "
            f"{clipped[2] - clipped[0]:g}x{clipped[3] - clipped[1]:g} points "
            "were OCRed."
        )
    return clipped, warnings


# ---------------------------------------------------------------------------
# texify
# ---------------------------------------------------------------------------


def _load_texify() -> tuple[Any, Any, Any]:
    """Import texify lazily and return its inference callables.

    texify and transformers come from the ``math`` extra, so a base install
    without them must still run every other command.
    """
    try:
        from texify.inference import batch_inference
        from texify.model.model import load_model
        from texify.model.processor import load_processor
    except ImportError as exc:
        raise CalpdfError(
            f"Math OCR needs texify, which is not installed. {_INSTALL_HINT}",
            ErrorCode.TOOL_MISSING,
            {"tool": "texify", "extra": "math"},
        ) from exc
    return batch_inference, load_model, load_processor


def _render_region(
    input_pdf: Path,
    page_number: int,
    bbox: tuple[float, float, float, float],
    dpi: int,
    workdir: Path,
) -> Path:
    """Render *bbox* of *page_number* to a temporary PNG and return its path."""
    scale = dpi / 72.0
    x0, y0, x1, y1 = bbox
    prefix = workdir / f"p{page_number:05d}-math"
    run_tool(
        "pdftoppm",
        [
            "-png",
            "-r",
            str(dpi),
            "-cropbox",
            "-f",
            str(page_number),
            "-l",
            str(page_number),
            "-x",
            str(max(0, int(round(x0 * scale)))),
            "-y",
            str(max(0, int(round(y0 * scale)))),
            "-W",
            str(max(1, int(round((x1 - x0) * scale)))),
            "-H",
            str(max(1, int(round((y1 - y0) * scale)))),
            "-singlefile",
            str(input_pdf),
            str(prefix),
        ],
    )
    png = prefix.with_suffix(".png")
    if not png.is_file():
        raise CalpdfError(
            "pdftoppm produced no image for the requested region.",
            ErrorCode.TOOL_FAILED,
            {"tool": "pdftoppm"},
        )
    return png


def _recognize(
    png: Path,
    batch_inference: Any,
    load_model: Any,
    load_processor: Any,
) -> str:
    """Run texify on *png* with greedy decoding and return the LaTeX."""
    model = load_model()
    processor = load_processor()
    with Image.open(png) as opened:
        image = opened.convert("RGB")
    results = batch_inference([image], model, processor, temperature=0.0)
    return str(results[0]).strip() if results else ""


# ---------------------------------------------------------------------------
# The command pipeline
# ---------------------------------------------------------------------------


def collect_math_ocr(
    input_pdf: Path,
    page_number: int,
    bbox: str,
    *,
    dpi: int = _DEFAULT_DPI,
) -> dict[str, Any]:
    """OCR one formula region of one page and return the LaTeX report.

    The region is ``x0,y0,x1,y1`` in PDF points from the top-left corner of
    the displayed page. It is clipped to the page with a warning. Geometry is
    validated before the external tools are checked, so a bad bbox reports
    CALPDF-E002 even on a machine without pdftoppm or texify.
    """
    input_pdf = input_pdf.expanduser()
    _validate_input(input_pdf)
    if dpi <= 0:
        raise CalpdfError("--dpi must be positive.", ErrorCode.ARGUMENT)
    region = _parse_bbox(bbox)
    with _open_pdf(input_pdf) as pdf:
        page_count = len(pdf.pages)
        if page_count == 0:
            raise CalpdfError(
                "Input PDF has no pages.",
                ErrorCode.INVALID_PDF,
                {"path": str(input_pdf)},
            )
        if not 1 <= page_number <= page_count:
            raise CalpdfError(
                f"Page {page_number} is outside the 1-{page_count} range.",
                ErrorCode.ARGUMENT,
                {"page": page_number, "page_count": page_count},
            )
        clipped, warnings = _clip_region(
            pdf.pages[page_number - 1], page_number, region
        )

        require_tool("pdftoppm")
        batch_inference, load_model, load_processor = _load_texify()

        with tempfile.TemporaryDirectory(prefix="calpdf-math-ocr-") as tmp:
            png = _render_region(input_pdf, page_number, clipped, dpi, Path(tmp))
            try:
                latex = _recognize(png, batch_inference, load_model, load_processor)
            except CalpdfError:
                raise
            except Exception as exc:
                raise CalpdfError(
                    f"texify failed: {message(exc)}",
                    ErrorCode.TOOL_FAILED,
                    {"tool": "texify"},
                ) from exc

    if not latex:
        warnings.append(
            "Math OCR produced no LaTeX. Check the bbox, the dpi, and the page."
        )
    return {
        "schema_version": 1,
        "file": str(input_pdf),
        "page": page_number,
        "pages": page_count,
        "bbox": [clipped[0], clipped[1], clipped[2], clipped[3]],
        "dpi": dpi,
        "backend": "texify",
        "latex": latex,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def _write_output(path: Path, data: str, overwrite: bool) -> None:
    """Write *data* to *path*, refusing to replace it without --overwrite."""
    if not path.parent.is_dir():
        raise CalpdfError(
            f"Directory '{path.parent}' does not exist.",
            ErrorCode.WRITE,
            {"path": str(path)},
        )
    if path.is_dir():
        raise CalpdfError(
            f"Output path '{path}' is a directory.",
            ErrorCode.WRITE,
            {"path": str(path)},
        )
    with locked_paths(path):
        require_absent_output(path, overwrite)
        try:
            atomic_write(path, lambda temp: temp.write_text(data, encoding="utf-8"))
        except OSError as exc:
            raise CalpdfError(
                f"Could not write '{path}': {message(exc)}",
                ErrorCode.WRITE,
                {"path": str(path), "reason": "io_error"},
            ) from exc


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def math_ocr(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    page_number: int = typer.Option(
        ..., "--page", "-p", help="1-based page number that contains the formula."
    ),
    bbox: str = typer.Option(
        ...,
        "--bbox",
        help=(
            "Formula region as x0,y0,x1,y1 in PDF points, top-left origin. "
            "It is clipped to the page with a warning."
        ),
    ),
    dpi: int = typer.Option(
        _DEFAULT_DPI,
        "--dpi",
        help="Rendering resolution in dots per inch.",
    ),
    output_file: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Write the JSON report or the LaTeX here instead of stdout.",
    ),
    fmt: MathOcrFormat = typer.Option(
        MathOcrFormat.json,
        "--format",
        "-f",
        help="Output format: 'json' (default) or 'text' (the raw LaTeX).",
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing --output file"
    ),
) -> None:
    """OCR one formula region of a PDF page with texify and return LaTeX.

    The region is x0,y0,x1,y1 in PDF points from the top-left corner of the
    displayed page. It is rendered with pdftoppm and recognized by texify
    with greedy decoding. Requires the optional 'math' extra, which pins
    texify 0.2.1 and transformers 4.44.2.
    """
    try:
        result = collect_math_ocr(input_pdf, page_number, bbox, dpi=dpi)
        if fmt is MathOcrFormat.text:
            data = result["latex"] + "\n"
        else:
            data = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
        if output_file:
            _write_output(output_file, data, overwrite)
            output.info(f"Math OCR output written to '{output_file}'.")
        else:
            output.raw(data.rstrip("\n"))
        for warning in result["warnings"]:
            output.warning(warning)
    except typer.Exit:
        raise
    except AppError as exc:
        fail(exc)
    except Exception as exc:
        fail(AppError(message(exc)))
