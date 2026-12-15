"""OCR for PDF pages, backed by ocrmypdf.

The pipeline runs ocrmypdf into a temporary text-layer PDF with a sidecar,
then extracts per-page text from that temporary PDF with pdftotext. Reading
the final PDF keeps one text entry per page even when ocrmypdf skips pages,
and it avoids depending on sidecar page separators.

In text-only mode the temporary PDF is deleted. In write mode it is installed
atomically at the target, and an in-place write keeps the original as ``.bak``.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Iterable
from enum import StrEnum
from pathlib import Path
from typing import Any

import pdfplumber
import pikepdf
import typer
from PIL import Image

from calpdf import output
from calpdf.common import (
    AppError,
    atomic_replace,
    atomic_write,
    create_backup,
    locked_paths,
    message,
    require_absent_output,
    same_path,
)
from calpdf.errors import CalpdfError, ErrorCode, fail
from calpdf.pagespec import format_page_range, parse_page_spec

# Conservative ocrmypdf limits so one oversized page cannot exhaust memory.
_MAX_IMAGE_MPIXELS = 250.0
_MAX_OCR_IMAGE_MPIXELS = 25.0
_MIN_FREE_BYTES = 5 * 1024 * 1024
_DISK_SPACE_FACTOR = 3
_STDERR_TAIL = 1500
_SOURCE_TEXT = "text"
_SOURCE_OCR = "ocr"
_SOURCE_OCR_EMPTY = "ocr-empty"
_OCR_SOURCES = (_SOURCE_OCR, _SOURCE_OCR_EMPTY)


class OcrFormat(StrEnum):
    json = "json"
    text = "text"


class OcrMode(StrEnum):
    skip = "skip"
    redo = "redo"
    force = "force"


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


def _require_tool(name: str, hint: str) -> str:
    """Return the path of *name*, or raise E005 with an install hint."""
    path = shutil.which(name)
    if path is None:
        raise CalpdfError(
            f"'{name}' was not found on PATH. {hint}",
            ErrorCode.TOOL_MISSING,
            {"tool": name},
        )
    return path


def _parse_page_range(spec: str, page_count: int) -> list[int]:
    """Expand an ocrmypdf-style page range into sorted 1-based pages.

    Tokens are comma separated. Each token is ``N``, ``N-M``, ``N-``,
    ``N-end`` or ``end``. A zero page, a reversed range or a page past the
    document is rejected with E002.
    """
    return parse_page_spec(
        spec,
        page_count,
        allow_end=True,
        allow_duplicates=False,
        preserve_order=False,
    )


def _format_pages(pages: list[int]) -> str:
    """Collapse a page list into an ocrmypdf range string such as ``1-3,5``."""
    return format_page_range(pages)


def _available_languages(tesseract_bin: str) -> set[str]:
    proc = subprocess.run(
        [tesseract_bin, "--list-langs"],
        capture_output=True,
        text=True,
        check=False,
    )
    languages: set[str] = set()
    for line in (proc.stdout + "\n" + proc.stderr).splitlines():
        token = line.strip()
        if not token or " " in token or token.endswith(":"):
            continue
        languages.add(token)
    return languages


def _check_language(lang: str, tesseract_bin: str) -> None:
    requested = [part for part in lang.split("+") if part]
    if not requested:
        raise CalpdfError(
            "--lang must not be empty.", ErrorCode.ARGUMENT, {"lang": lang}
        )
    available = _available_languages(tesseract_bin)
    missing = [part for part in requested if part not in available]
    if missing:
        listing = ", ".join(sorted(available)) or "none"
        raise CalpdfError(
            "Tesseract language data for "
            f"{', '.join(missing)} is not installed. Available languages: "
            f"{listing}.",
            ErrorCode.TOOL_FAILED,
            {
                "missing": missing,
                "available": sorted(available),
                "reason": "missing_language",
            },
        )


def _field_has_signature(field: Any) -> bool:
    if not isinstance(field, pikepdf.Dictionary):
        return False
    if field.get("/FT") == pikepdf.Name("/Sig"):
        return True
    kids = field.get("/Kids")
    if kids is None:
        return False
    return any(_field_has_signature(kid) for kid in kids)


def _has_signature(pdf: pikepdf.Pdf) -> bool:
    """True when the document carries a digital signature dictionary."""
    acroform = pdf.Root.get("/AcroForm")
    if isinstance(acroform, pikepdf.Dictionary):
        fields = acroform.get("/Fields")
        if fields is not None and any(_field_has_signature(field) for field in fields):
            return True
    for obj in pdf.objects:
        if isinstance(obj, pikepdf.Dictionary) and "/ByteRange" in obj:
            return True
    return False


def _check_disk_space(directory: Path, input_size: int) -> None:
    needed = max(input_size * _DISK_SPACE_FACTOR, _MIN_FREE_BYTES)
    try:
        free = shutil.disk_usage(directory).free
    except OSError:
        return
    if free < needed:
        raise CalpdfError(
            f"Not enough free disk space in '{directory}': OCR needs about "
            f"{output.format_size(needed)}, only {output.format_size(free)} "
            "available.",
            ErrorCode.WRITE,
            {"directory": str(directory), "needed": needed, "free": free},
        )


# ---------------------------------------------------------------------------
# Subprocess helpers
# ---------------------------------------------------------------------------


def _kill_process_group(proc: subprocess.Popen[str]) -> None:
    """Kill *proc* and its children so timed out OCR leaves nothing behind."""
    if os.name == "posix":
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            return
        except (ProcessLookupError, PermissionError):
            pass
    proc.kill()


def _run_command(
    cmd: list[str], timeout: int | None = None
) -> subprocess.CompletedProcess[str]:
    """Run *cmd* and capture its output, killing the group on timeout.

    A timeout raises E009. A negative return code from a killed process is
    reported by the caller like any other non-zero exit.
    """
    kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
    }
    if os.name == "posix":
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_group(proc)
        proc.communicate()
        raise CalpdfError(
            f"OCR timed out after {timeout} seconds.",
            ErrorCode.TIMEOUT,
            {"timeout": timeout},
        ) from None
    except BaseException:
        _kill_process_group(proc)
        proc.communicate()
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode or 0, stdout, stderr)


def _stderr_tail(stderr: str) -> str:
    text = stderr.strip()
    return text[-_STDERR_TAIL:] if len(text) > _STDERR_TAIL else text


def _failure_message(tool: str, code: int, tail: str) -> str:
    text = f"{tool} failed (exit {code})."
    return f"{text}\n{tail}" if tail else text


def _raise_for_ocrmypdf(result: subprocess.CompletedProcess[str]) -> None:
    """Map an ocrmypdf exit code to a CalpdfError with the stderr tail."""
    code = result.returncode
    if code == 0:
        return
    tail = _stderr_tail(result.stderr)
    detail = {"exit_code": code, "stderr_tail": tail}
    if code == 8:
        raise CalpdfError(
            "Input PDF is encrypted. Decrypt it first, for example with "
            "'qpdf --decrypt'.",
            ErrorCode.ENCRYPTED,
            {**detail, "reason": "password_required"},
        )
    if code == 3:
        raise CalpdfError(
            _failure_message("ocrmypdf (missing dependency)", code, tail),
            ErrorCode.TOOL_MISSING,
            detail,
        )
    if code == 130:
        raise CalpdfError("OCR was cancelled.", ErrorCode.TIMEOUT, detail)
    if code == 2:
        raise CalpdfError(
            _failure_message("ocrmypdf (unreadable input)", code, tail),
            ErrorCode.INVALID_PDF,
            detail,
        )
    raise CalpdfError(
        _failure_message("ocrmypdf", code, tail),
        ErrorCode.TOOL_FAILED,
        detail,
    )


def _backend_version(ocrmypdf_bin: str) -> str:
    proc = subprocess.run(
        [ocrmypdf_bin, "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() or proc.stderr.strip() or "unknown"


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------


def read_page_text(input_pdf: Path) -> list[str]:
    """Return the existing text layer for every page, empty when there is none."""
    proc = subprocess.run(
        ["pdftotext", str(input_pdf), "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        tail = _stderr_tail(proc.stderr)
        raise CalpdfError(
            _failure_message("pdftotext", proc.returncode, tail),
            ErrorCode.TOOL_FAILED,
            {"exit_code": proc.returncode, "stderr_tail": tail},
        )
    with pikepdf.open(input_pdf) as pdf:
        count = len(pdf.pages)
    pages = proc.stdout.split("\f")[:count]
    pages.extend([""] * (count - len(pages)))
    return pages


# ---------------------------------------------------------------------------
# Single-page OCR
# ---------------------------------------------------------------------------


def ocr_page(
    input_pdf: Path,
    page: int,
    dpi: int,
    lang: str,
    workdir: Path,
    timeout: int = 0,
) -> str:
    """OCR one page with ocrmypdf and return the recognized text.

    The page is selected with ``--pages`` and forced through OCR. The
    temporary PDF and sidecar live in *workdir* and are left for the caller
    to clean up.
    """
    _validate_input(input_pdf)
    if dpi <= 0:
        raise CalpdfError("--dpi must be positive.", ErrorCode.ARGUMENT)
    if timeout < 0:
        raise CalpdfError("--timeout must not be negative.", ErrorCode.ARGUMENT)
    ocrmypdf_bin = _require_tool("ocrmypdf", "Install OCRmyPDF to run OCR.")
    tesseract_bin = _require_tool(
        "tesseract", "Install Tesseract with the language data you need."
    )
    _require_tool("pdftotext", "Install Poppler for text extraction.")
    _check_language(lang, tesseract_bin)
    with _open_pdf(input_pdf) as pdf:
        page_count = len(pdf.pages)
    if not 1 <= page <= page_count:
        raise CalpdfError(
            f"Page {page} is outside the 1-{page_count} range.",
            ErrorCode.ARGUMENT,
            {"page": page, "page_count": page_count},
        )
    workdir.mkdir(parents=True, exist_ok=True)
    out_pdf = workdir / f"page-{page:05d}-ocr.pdf"
    sidecar = workdir / f"page-{page:05d}.txt"
    cmd = _ocrmypdf_command(
        ocrmypdf_bin,
        input_pdf,
        out_pdf,
        sidecar,
        lang=lang,
        mode=OcrMode.force.value,
        dpi=dpi,
        jobs=1,
        pages=[page],
        deskew=False,
        rotate_pages=False,
        clean=False,
        remove_background=False,
        invalidate_signatures=False,
        timeout=timeout,
    )
    result = _run_command(cmd, timeout if timeout > 0 else None)
    _raise_for_ocrmypdf(result)
    texts = read_page_text(out_pdf)
    return texts[page - 1] if page - 1 < len(texts) else ""


# ---------------------------------------------------------------------------
# Embedded-image OCR
# ---------------------------------------------------------------------------

# Images smaller than this many points on a side are icons or rules, and a
# single image covering most of the page is a scan that the normal OCR handles.
_IMAGE_MIN_POINTS = 20.0
_IMAGE_PAGE_SHARE = 0.8


def _matrix_product(
    left: tuple[float, ...], right: tuple[float, ...]
) -> tuple[float, ...]:
    """Compose two PDF matrices, applying *right* first."""
    a1, b1, c1, d1, e1, f1 = left
    a2, b2, c2, d2, e2, f2 = right
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def _apply_matrix(matrix: tuple[float, ...], x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = matrix
    return (a * x + c * y + e, b * x + d * y + f)


def _image_boxes(page: pikepdf.Page) -> list[tuple[float, float, float, float]]:
    """Placement boxes of image XObjects, following q/Q/cm and form XObjects."""
    boxes: list[tuple[float, float, float, float]] = []

    def walk(
        stream: Any,
        resources: Any,
        ctm: tuple[float, ...],
        depth: int,
    ) -> None:
        stack: list[tuple[float, ...]] = []
        for instruction in pikepdf.parse_content_stream(stream):
            operator = str(instruction.operator)
            operands = instruction.operands
            if operator == "q":
                stack.append(ctm)
            elif operator == "Q":
                ctm = stack.pop() if stack else (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
            elif operator == "cm":
                matrix = tuple(float(value) for value in operands)
                # Some producers omit the trailing translation zeros.
                if len(matrix) == 4:
                    matrix += (0.0, 0.0)
                if len(matrix) != 6:
                    continue
                ctm = _matrix_product(matrix, ctm)
            elif operator == "Do" and operands:
                name = str(operands[0])
                xobjects = (
                    resources.get(pikepdf.Name("/XObject"), {}) if resources else {}
                )
                xobject = xobjects.get(name)
                if not isinstance(xobject, pikepdf.Stream):
                    continue
                subtype = xobject.get("/Subtype")
                if subtype == pikepdf.Name("/Image"):
                    corners = [
                        _apply_matrix(ctm, x, y) for x in (0.0, 1.0) for y in (0.0, 1.0)
                    ]
                    xs = [point[0] for point in corners]
                    ys = [point[1] for point in corners]
                    boxes.append((min(xs), min(ys), max(xs), max(ys)))
                elif subtype == pikepdf.Name("/Form") and depth < 4:
                    matrix = tuple(
                        float(value)
                        for value in xobject.get("/Matrix", (1, 0, 0, 1, 0, 0))
                    )
                    walk(
                        xobject,
                        xobject.get("/Resources", resources),
                        _matrix_product(matrix, ctm),
                        depth + 1,
                    )

    walk(
        page.obj,
        page.obj.get("/Resources", {}),
        (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
        0,
    )
    return boxes


def _embedded_image_text(
    input_pdf: Path,
    selected: list[int],
    lang: str,
    dpi: int,
    tesseract_bin: str,
    warnings: list[str],
    *,
    psm: int | None = None,
    oem: int | None = None,
) -> list[dict[str, Any]]:
    """OCR image regions embedded in the selected pages.

    The whole page is never rasterized: each image box is rendered from the
    original page and passed to Tesseract on its own. Rotated pages are
    skipped because Poppler renders them rotated while the boxes are in
    unrotated page coordinates.
    """
    entries: list[dict[str, Any]] = []
    scale = dpi / 72.0
    with (
        _open_pdf(input_pdf) as pdf,
        tempfile.TemporaryDirectory(prefix="calpdf-imgocr-") as tmp,
    ):
        workdir = Path(tmp)
        for page_number in selected:
            page = pdf.pages[page_number - 1]
            rotation = int(page.obj.get("/Rotate", 0)) % 360
            if rotation != 0:
                warnings.append(
                    f"Embedded-image OCR skipped page {page_number}: "
                    f"it is rotated {rotation} degrees."
                )
                continue
            box_array = page.obj.get("/CropBox") or page.obj.get("/MediaBox")
            if box_array is None:
                continue
            x0, y0, x1, y1 = (float(value) for value in box_array)
            page_area = max((x1 - x0) * (y1 - y0), 1.0)
            index = 0
            for bx0, by0, bx1, by1 in _image_boxes(page):
                width = bx1 - bx0
                height = by1 - by0
                if width < _IMAGE_MIN_POINTS or height < _IMAGE_MIN_POINTS:
                    continue
                if width * height >= _IMAGE_PAGE_SHARE * page_area:
                    continue
                index += 1
                prefix = workdir / f"p{page_number:05d}-i{index:02d}"
                left = max(0, int(round((bx0 - x0) * scale)))
                top = max(0, int(round((y1 - by1) * scale)))
                render = _run_command(
                    [
                        "pdftoppm",
                        "-png",
                        "-r",
                        str(dpi),
                        "-cropbox",
                        "-f",
                        str(page_number),
                        "-l",
                        str(page_number),
                        "-x",
                        str(left),
                        "-y",
                        str(top),
                        "-W",
                        str(max(1, int(round(width * scale)))),
                        "-H",
                        str(max(1, int(round(height * scale)))),
                        "-singlefile",
                        str(input_pdf),
                        str(prefix),
                    ]
                )
                png = prefix.with_suffix(".png")
                if render.returncode != 0 or not png.is_file():
                    warnings.append(
                        f"Embedded-image OCR could not render page "
                        f"{page_number} image {index}."
                    )
                    continue
                ocr = _run_command(
                    _tesseract_command(tesseract_bin, png, lang, psm=psm, oem=oem)
                )
                if ocr.returncode != 0:
                    warnings.append(
                        f"Embedded-image OCR failed on page "
                        f"{page_number} image {index}."
                    )
                    continue
                text = ocr.stdout.strip()
                if text:
                    entries.append(
                        {
                            "page": page_number,
                            "bbox": [
                                round(bx0, 2),
                                round(by0, 2),
                                round(width, 2),
                                round(height, 2),
                            ],
                            "text": text,
                        }
                    )
    return entries


# ---------------------------------------------------------------------------
# Region OCR
# ---------------------------------------------------------------------------


def _parse_bbox(text: str) -> tuple[float, float, float, float]:
    """Parse ``x,y,width,height`` in PDF points with a top-left origin."""
    parts = [part.strip() for part in text.split(",")]
    if len(parts) != 4:
        raise CalpdfError(
            "--bbox must be four comma-separated numbers: x,y,width,height.",
            ErrorCode.ARGUMENT,
        )
    try:
        x, y, width, height = (float(part) for part in parts)
    except ValueError as exc:
        raise CalpdfError(
            f"Invalid --bbox value '{text}'.", ErrorCode.ARGUMENT
        ) from exc
    if not all(math.isfinite(value) for value in (x, y, width, height)):
        raise CalpdfError("--bbox values must be finite numbers.", ErrorCode.ARGUMENT)
    if x < 0 or y < 0:
        raise CalpdfError("--bbox x and y must not be negative.", ErrorCode.ARGUMENT)
    if width <= 0 or height <= 0:
        raise CalpdfError(
            "--bbox must have a positive width and height.", ErrorCode.ARGUMENT
        )
    return x, y, width, height


def _page_box(page: pikepdf.Page) -> tuple[float, float, float, float]:
    """Return the CropBox (or MediaBox) of *page* as a normalized rectangle."""
    box = page.obj.get("/CropBox") or page.obj.get("/MediaBox")
    if box is None or len(box) < 4:
        return (0.0, 0.0, 612.0, 792.0)
    x0, y0, x1, y1 = (float(box[index]) for index in range(4))
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _collect_region_ocr(
    input_pdf: Path,
    pdf: pikepdf.Pdf,
    page_number: int,
    page_count: int,
    bbox: tuple[float, float, float, float],
    dpi: int,
    lang: str,
    timeout: int,
    *,
    psm: int | None = None,
    oem: int | None = None,
) -> dict[str, Any]:
    """OCR one region of one page and return the per-page report.

    The region is given in PDF points from the top-left corner of the
    displayed page. It is rendered with pdftoppm and recognized with
    Tesseract, the same pair used for embedded-image OCR.
    """
    # Geometry validation comes first: a bad bbox must report a bad argument
    # even on a machine where the OCR tools are not installed.
    page = pdf.pages[page_number - 1]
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

    x, y, width, height = bbox
    if x >= page_width or y >= page_height:
        raise CalpdfError(
            f"--bbox {x:g},{y:g},{width:g},{height:g} does not intersect "
            f"page {page_number} ({page_width:g}x{page_height:g} points).",
            ErrorCode.ARGUMENT,
        )
    warnings: list[str] = []
    clipped_width = min(width, page_width - x)
    clipped_height = min(height, page_height - y)
    if (clipped_width, clipped_height) != (width, height):
        warnings.append(
            f"--bbox was clamped to page {page_number}: "
            f"{clipped_width:g}x{clipped_height:g} points were OCRed."
        )

    tesseract_bin = _require_tool(
        "tesseract", "Install Tesseract with the language data you need."
    )
    pdftoppm_bin = _require_tool("pdftoppm", "Install Poppler for page rendering.")
    _check_language(lang, tesseract_bin)

    scale = dpi / 72.0
    limit = timeout if timeout > 0 else None
    with tempfile.TemporaryDirectory(prefix="calpdf-region-ocr-") as tmp:
        prefix = Path(tmp) / f"p{page_number:05d}-region"
        render = _run_command(
            [
                pdftoppm_bin,
                "-png",
                "-r",
                str(dpi),
                "-cropbox",
                "-f",
                str(page_number),
                "-l",
                str(page_number),
                "-x",
                str(max(0, int(round(x * scale)))),
                "-y",
                str(max(0, int(round(y * scale)))),
                "-W",
                str(max(1, int(round(clipped_width * scale)))),
                "-H",
                str(max(1, int(round(clipped_height * scale)))),
                "-singlefile",
                str(input_pdf),
                str(prefix),
            ],
            limit,
        )
        png = prefix.with_suffix(".png")
        if render.returncode != 0 or not png.is_file():
            raise CalpdfError(
                _failure_message(
                    "pdftoppm", render.returncode, _stderr_tail(render.stderr)
                ),
                ErrorCode.TOOL_FAILED,
                {"tool": "pdftoppm", "exit_code": render.returncode},
            )
        recognized = _run_command(
            _tesseract_command(tesseract_bin, png, lang, psm=psm, oem=oem),
            limit,
        )
        if recognized.returncode != 0:
            raise CalpdfError(
                _failure_message(
                    "tesseract",
                    recognized.returncode,
                    _stderr_tail(recognized.stderr),
                ),
                ErrorCode.TOOL_FAILED,
                {"tool": "tesseract", "exit_code": recognized.returncode},
            )
        text = recognized.stdout.strip()

    if not text:
        warnings.append(
            "Region OCR produced no text. Check the bbox, the dpi, and the language."
        )
    source = _SOURCE_OCR if text else _SOURCE_OCR_EMPTY
    page_text: list[dict[str, Any]] = []
    for index in range(1, page_count + 1):
        if index == page_number:
            page_text.append({"page": index, "source": source, "text": text})
        else:
            page_text.append({"page": index, "source": _SOURCE_TEXT, "text": ""})
    version_lines = _backend_version(tesseract_bin).splitlines()
    return {
        "schema_version": 1,
        "file": str(input_pdf),
        "pages": page_count,
        "backend": "tesseract",
        "backend_version": version_lines[0] if version_lines else "unknown",
        "language": lang,
        "lang": lang,
        "mode": "region",
        "dpi": dpi,
        "bbox": [x, y, width, height],
        "ocr_pages": [page_number],
        "skipped_pages": [
            index for index in range(1, page_count + 1) if index != page_number
        ],
        "rotated_pages": 0,
        "page_text": page_text,
        "output": None,
        "in_place": False,
        "backup": None,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Layout-aware OCR
# ---------------------------------------------------------------------------

# A gutter or block gap must be at least this many median text-line heights
# wide, and never narrower than the minimum in points, before the page is cut
# there. The padding widens a region crop so Tesseract keeps edge glyphs.
_LAYOUT_GAP_FACTOR = 2.5
_LAYOUT_MIN_GAP_POINTS = 6.0
_LAYOUT_PADDING_POINTS = 3.0
# Table cell crops are inset so the surrounding border lines are not read as
# glyph strokes, which makes Tesseract drop short cell text.
_LAYOUT_CELL_INSET_POINTS = 1.0
_LAYOUT_MAX_DEPTH = 12
_PSM_VALUES = frozenset(range(0, 14))
_OEM_VALUES = frozenset(range(0, 4))


def _validate_engine_options(psm: int | None, oem: int | None) -> None:
    """Reject a page segmentation mode or OCR engine mode Tesseract lacks."""
    if psm is not None and psm not in _PSM_VALUES:
        raise CalpdfError(
            f"--psm must be between 0 and 13, got {psm}.",
            ErrorCode.ARGUMENT,
            {"psm": psm},
        )
    if oem is not None and oem not in _OEM_VALUES:
        raise CalpdfError(
            f"--oem must be between 0 and 3, got {oem}.",
            ErrorCode.ARGUMENT,
            {"oem": oem},
        )


def _tesseract_command(
    tesseract_bin: str,
    image: Path,
    lang: str,
    *,
    psm: int | None = None,
    oem: int | None = None,
    tsv: bool = False,
) -> list[str]:
    """Build a Tesseract invocation for one image."""
    cmd = [tesseract_bin, str(image), "stdout", "-l", lang]
    if psm is not None:
        cmd += ["--psm", str(psm)]
    if oem is not None:
        cmd += ["--oem", str(oem)]
    if tsv:
        cmd.append("tsv")
    return cmd


def _tsv_records(data: str) -> list[dict[str, Any]]:
    """Parse Tesseract TSV output into records with pixel boxes."""
    records: list[dict[str, Any]] = []
    rows = data.splitlines()
    if not rows:
        return records
    header = rows[0].split("\t")
    for raw in rows[1:]:
        values = raw.split("\t")
        if len(values) < len(header):
            continue
        row = dict(zip(header, values, strict=False))
        try:
            records.append(
                {
                    "level": int(row["level"]),
                    "block": int(row["block_num"]),
                    "paragraph": int(row["par_num"]),
                    "line": int(row["line_num"]),
                    "word": int(row["word_num"]),
                    "x0": float(row["left"]),
                    "y0": float(row["top"]),
                    "x1": float(row["left"]) + float(row["width"]),
                    "y1": float(row["top"]) + float(row["height"]),
                    "confidence": float(row["conf"]),
                    "text": row["text"].strip(),
                }
            )
        except (KeyError, ValueError):
            continue
    return records


def _tsv_lines(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep line records with a usable box and their word text.

    Tesseract leaves the text of line records empty, so the text is rebuilt
    from the word records of the same block, paragraph and line.
    """
    words: dict[tuple[int, int, int], list[str]] = {}
    for record in records:
        if record["level"] == 5 and record["text"]:
            key = (record["block"], record["paragraph"], record["line"])
            words.setdefault(key, []).append(record["text"])
    lines: list[dict[str, Any]] = []
    for record in records:
        if record["level"] != 4 or record["x1"] <= record["x0"]:
            continue
        if record["y1"] <= record["y0"]:
            continue
        key = (record["block"], record["paragraph"], record["line"])
        lines.append({**record, "text": " ".join(words.get(key, []))})
    return lines


def _largest_gap(
    intervals: list[tuple[float, float]], minimum: float
) -> tuple[float, float] | None:
    """Return the widest uncovered gap between *intervals*, if one is wide enough."""
    if not intervals:
        return None
    ordered = sorted(intervals)
    best: tuple[float, float] | None = None
    end = ordered[0][1]
    for start, stop in ordered[1:]:
        width = start - end
        if width >= minimum and (best is None or width > best[1] - best[0]):
            best = (end, start)
        end = max(end, stop)
    return best


def _xy_cut(
    boxes: list[dict[str, Any]], threshold: float, depth: int = 0
) -> list[list[dict[str, Any]]]:
    """Split *boxes* into reading-order groups with recursive XY cuts.

    A vertical cut separates columns (left group first), a horizontal cut
    separates stacked bands (top group first). The widest gap wins, and a
    vertical cut wins ties so column gutters are preferred.
    """
    if not boxes:
        return []
    if len(boxes) == 1 or depth >= _LAYOUT_MAX_DEPTH:
        return [sorted(boxes, key=lambda box: (box["y0"], box["x0"]))]
    vertical = _largest_gap([(box["x0"], box["x1"]) for box in boxes], threshold)
    horizontal = _largest_gap([(box["y0"], box["y1"]) for box in boxes], threshold)
    vertical_width = vertical[1] - vertical[0] if vertical else 0.0
    horizontal_width = horizontal[1] - horizontal[0] if horizontal else 0.0
    if vertical is not None and vertical_width >= horizontal_width:
        left = [box for box in boxes if box["x0"] < vertical[0]]
        right = [box for box in boxes if box["x0"] >= vertical[0]]
        return _xy_cut(left, threshold, depth + 1) + _xy_cut(
            right, threshold, depth + 1
        )
    if horizontal is not None:
        top = [box for box in boxes if box["y0"] < horizontal[0]]
        bottom = [box for box in boxes if box["y0"] >= horizontal[0]]
        return _xy_cut(top, threshold, depth + 1) + _xy_cut(
            bottom, threshold, depth + 1
        )
    return [sorted(boxes, key=lambda box: (box["y0"], box["x0"]))]


def _union_box(boxes: list[dict[str, Any]]) -> tuple[float, float, float, float]:
    return (
        min(box["x0"] for box in boxes),
        min(box["y0"] for box in boxes),
        max(box["x1"] for box in boxes),
        max(box["y1"] for box in boxes),
    )


def _crop(image: Image.Image, box: tuple[float, float, float, float]) -> Any:
    """Crop *box* from *image*, clipped to the image bounds."""
    left = max(0, int(round(box[0])))
    top = max(0, int(round(box[1])))
    right = min(image.width, int(round(box[2])))
    bottom = min(image.height, int(round(box[3])))
    if right <= left or bottom <= top:
        return None
    return image.crop((left, top, right, bottom))


def _ocr_crop(
    image: Image.Image,
    workdir: Path,
    name: str,
    box: tuple[float, float, float, float],
    tesseract_bin: str,
    lang: str,
    *,
    psm: int,
    oem: int | None,
    timeout: int,
    warnings: list[str],
    label: str,
) -> str:
    """Crop one region, OCR it with *psm*, and return its text."""
    crop = _crop(image, box)
    if crop is None:
        return ""
    path = workdir / f"{name}.png"
    crop.save(path)
    result = _run_command(
        _tesseract_command(tesseract_bin, path, lang, psm=psm, oem=oem),
        timeout if timeout > 0 else None,
    )
    if result.returncode != 0:
        warnings.append(f"Layout-aware OCR failed on {label}.")
        return ""
    return result.stdout.strip()


def _inside(point: tuple[float, float], box: tuple[float, float, float, float]) -> bool:
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def _layout_aware_page(
    input_pdf: Path,
    page_number: int,
    page: Any,
    *,
    dpi: int,
    lang: str,
    tesseract_bin: str,
    pdftoppm_bin: str,
    psm: int | None,
    oem: int | None,
    timeout: int,
    warnings: list[str],
) -> tuple[str, int]:
    """OCR one page region by region in reading order.

    The page is rendered once, Tesseract's TSV output gives the line boxes,
    and pdfplumber's tables are treated as atomic regions. Lines inside a
    table are dropped, the rest is grouped into blocks with XY cuts, and the
    blocks and tables are ordered together with the same algorithm. Every
    block and table cell is then OCRed from its own crop.
    """
    scale = dpi / 72.0
    origin_x = float(page.bbox[0])
    origin_y = float(page.bbox[1])
    limit = timeout if timeout > 0 else None

    def to_pixels(
        box: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        return (
            (box[0] - origin_x) * scale,
            (box[1] - origin_y) * scale,
            (box[2] - origin_x) * scale,
            (box[3] - origin_y) * scale,
        )

    with tempfile.TemporaryDirectory(prefix="calpdf-layout-ocr-") as tmp:
        workdir = Path(tmp)
        prefix = workdir / f"p{page_number:05d}"
        render = _run_command(
            [
                pdftoppm_bin,
                "-png",
                "-r",
                str(dpi),
                "-f",
                str(page_number),
                "-l",
                str(page_number),
                "-singlefile",
                str(input_pdf),
                str(prefix),
            ],
            limit,
        )
        png = prefix.with_suffix(".png")
        if render.returncode != 0 or not png.is_file():
            raise CalpdfError(
                _failure_message(
                    "pdftoppm", render.returncode, _stderr_tail(render.stderr)
                ),
                ErrorCode.TOOL_FAILED,
                {"tool": "pdftoppm", "exit_code": render.returncode},
            )
        with Image.open(png) as opened:
            image = opened.convert("RGB")

        recognized = _run_command(
            _tesseract_command(tesseract_bin, png, lang, psm=psm, oem=oem, tsv=True),
            limit,
        )
        if recognized.returncode != 0:
            raise CalpdfError(
                _failure_message(
                    "tesseract",
                    recognized.returncode,
                    _stderr_tail(recognized.stderr),
                ),
                ErrorCode.TOOL_FAILED,
                {"tool": "tesseract", "exit_code": recognized.returncode},
            )
        lines = _tsv_lines(_tsv_records(recognized.stdout))
        tables_probe: list[Any] = []
        try:
            tables_probe = list(page.find_tables())
        except Exception as exc:
            warnings.append(
                f"Page {page_number}: table detection failed: {message(exc)}"
            )
        if not lines and not tables_probe:
            # No line geometry to segment: keep the whole-page result instead
            # of dropping a page Tesseract can still read.
            fallback = _run_command(
                _tesseract_command(tesseract_bin, png, lang, psm=psm, oem=oem),
                limit,
            )
            fallback_text = fallback.stdout.strip() if fallback.returncode == 0 else ""
            if fallback_text:
                warnings.append(
                    f"Page {page_number}: layout segmentation found no lines. "
                    "Used whole-page OCR."
                )
                return fallback_text, 1
            return "", 0
        line_height = sorted(line["y1"] - line["y0"] for line in lines)
        median_height = (
            line_height[len(line_height) // 2] if line_height else 12.0 * scale
        )
        threshold = max(
            _LAYOUT_MIN_GAP_POINTS * scale, median_height * _LAYOUT_GAP_FACTOR
        )

        tables = tables_probe
        table_boxes = [to_pixels(tuple(table.bbox)) for table in tables]

        outside = [
            line
            for line in lines
            if not any(
                _inside(
                    ((line["x0"] + line["x1"]) / 2, (line["y0"] + line["y1"]) / 2),
                    box,
                )
                for box in table_boxes
            )
        ]
        blocks = _xy_cut(outside, threshold)
        atoms: list[dict[str, Any]] = [
            {
                "kind": "text",
                "x0": box[0],
                "y0": box[1],
                "x1": box[2],
                "y1": box[3],
                "lines": block,
            }
            for block in blocks
            for box in [_union_box(block)]
        ]
        atoms += [
            {
                "kind": "table",
                "x0": box[0],
                "y0": box[1],
                "x1": box[2],
                "y1": box[3],
                "table": table,
            }
            for table, box in zip(tables, table_boxes, strict=True)
        ]
        ordered = [atom for group in _xy_cut(atoms, threshold) for atom in group]

        padding = _LAYOUT_PADDING_POINTS * scale
        cell_inset = _LAYOUT_CELL_INSET_POINTS * scale
        region_texts: list[str] = []
        cell_text: dict[tuple[float, ...], str] = {}
        for index, atom in enumerate(ordered):
            if atom["kind"] == "table":
                rows: list[str] = []
                for row in atom["table"].rows:
                    cells: list[str] = []
                    for cell in row.cells:
                        if cell is None:
                            cells.append("")
                            continue
                        box = tuple(to_pixels(tuple(cell)))
                        key = tuple(round(value, 1) for value in box)
                        if key not in cell_text:
                            cell_text[key] = _ocr_crop(
                                image,
                                workdir,
                                f"p{page_number:05d}-t{index:02d}-c{len(cell_text):03d}",
                                (
                                    box[0] + cell_inset,
                                    box[1] + cell_inset,
                                    box[2] - cell_inset,
                                    box[3] - cell_inset,
                                ),
                                tesseract_bin,
                                lang,
                                psm=7 if box[3] - box[1] <= 2 * median_height else 6,
                                oem=oem,
                                timeout=timeout,
                                warnings=warnings,
                                label=f"page {page_number} table {index + 1}",
                            )
                        cells.append(cell_text[key])
                    if any(cells):
                        rows.append(" | ".join(cells))
                if rows:
                    region_texts.append("\n".join(rows))
                continue
            box = (atom["x0"], atom["y0"], atom["x1"], atom["y1"])
            block_text = _ocr_crop(
                image,
                workdir,
                f"p{page_number:05d}-b{index:03d}",
                (
                    box[0] - padding,
                    box[1] - padding,
                    box[2] + padding,
                    box[3] + padding,
                ),
                tesseract_bin,
                lang,
                psm=7 if len(atom["lines"]) == 1 else 6,
                oem=oem,
                timeout=timeout,
                warnings=warnings,
                label=f"page {page_number} block {index + 1}",
            )
            if not block_text:
                # Keep the first-pass words rather than dropping the block.
                block_text = "\n".join(
                    line["text"]
                    for line in sorted(
                        atom["lines"], key=lambda line: (line["y0"], line["x0"])
                    )
                    if line["text"]
                )
            region_texts.append(block_text)
    return "\n".join(text for text in region_texts if text), len(ordered)


def collect_layout_ocr(
    input_pdf: Path,
    *,
    dpi: int = 300,
    lang: str = "eng",
    mode: str = OcrMode.skip.value,
    pages: str | None = None,
    min_text_chars: int = 0,
    psm: int | None = None,
    oem: int | None = None,
    timeout: int = 0,
) -> dict[str, Any]:
    """OCR selected pages region by region and return the per-page report.

    Text-only: the input PDF is never modified. Pages that already have text
    are kept in skip mode unless they are shorter than *min_text_chars*.
    Redo and force modes re-OCR every selected page.
    """
    input_pdf = input_pdf.expanduser()
    _validate_input(input_pdf)
    if dpi <= 0:
        raise CalpdfError("--dpi must be positive.", ErrorCode.ARGUMENT)
    if timeout < 0:
        raise CalpdfError("--timeout must not be negative.", ErrorCode.ARGUMENT)
    if min_text_chars < 0:
        raise CalpdfError("--min-text-chars must not be negative.", ErrorCode.ARGUMENT)
    _validate_engine_options(psm, oem)
    if mode not in {item.value for item in OcrMode}:
        raise CalpdfError(
            f"Unknown OCR mode '{mode}'. Choose skip, redo or force.",
            ErrorCode.ARGUMENT,
            {"mode": mode},
        )

    tesseract_bin = _require_tool(
        "tesseract", "Install Tesseract with the language data you need."
    )
    pdftoppm_bin = _require_tool("pdftoppm", "Install Poppler for page rendering.")
    _require_tool("pdftotext", "Install Poppler for text extraction.")
    _check_language(lang, tesseract_bin)

    with _open_pdf(input_pdf) as pdf:
        page_count = len(pdf.pages)
    if page_count == 0:
        raise CalpdfError(
            "Input PDF has no pages.", ErrorCode.INVALID_PDF, {"path": str(input_pdf)}
        )
    selected = (
        list(range(1, page_count + 1))
        if pages is None
        else _parse_page_range(pages, page_count)
    )
    before = read_page_text(input_pdf)

    warnings: list[str] = []
    page_text: list[dict[str, Any]] = []
    ocr_pages: list[int] = []
    skipped_pages: list[int] = []
    document = pdfplumber.open(
        input_pdf,
        pages=sorted(selected) if pages is not None else None,
        raise_unicode_errors=False,
    )
    try:
        available = {page.page_number: page for page in document.pages}
        for number in range(1, page_count + 1):
            old = before[number - 1] if number - 1 < len(before) else ""
            must_ocr = number in selected and (
                mode != OcrMode.skip.value
                or not old.strip()
                or len(old.strip()) < min_text_chars
            )
            if not must_ocr:
                page_text.append({"page": number, "source": _SOURCE_TEXT, "text": old})
                skipped_pages.append(number)
                continue
            text, regions = _layout_aware_page(
                input_pdf,
                number,
                available[number],
                dpi=dpi,
                lang=lang,
                tesseract_bin=tesseract_bin,
                pdftoppm_bin=pdftoppm_bin,
                psm=psm,
                oem=oem,
                timeout=timeout,
                warnings=warnings,
            )
            source = _SOURCE_OCR if text.strip() else _SOURCE_OCR_EMPTY
            entry: dict[str, Any] = {
                "page": number,
                "source": source,
                "text": text,
                "region_count": regions,
            }
            if old.strip() and old != text:
                entry["original_text"] = old
            page_text.append(entry)
            ocr_pages.append(number)
    finally:
        document.close()

    if ocr_pages and all(not page_text[page - 1]["text"].strip() for page in ocr_pages):
        warnings.append(
            "OCR produced no text on any OCRed page. Check the scan quality "
            "and the language."
        )

    version_lines = _backend_version(tesseract_bin).splitlines()
    return {
        "schema_version": 1,
        "file": str(input_pdf),
        "pages": page_count,
        "backend": "tesseract",
        "backend_version": version_lines[0] if version_lines else "unknown",
        "language": lang,
        "lang": lang,
        "mode": mode,
        "dpi": dpi,
        "layout_aware": True,
        "psm": psm,
        "oem": oem,
        "ocr_pages": ocr_pages,
        "skipped_pages": skipped_pages,
        "rotated_pages": 0,
        "page_text": page_text,
        "output": None,
        "in_place": False,
        "backup": None,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# The OCR pipeline
# ---------------------------------------------------------------------------


def _ocrmypdf_command(
    ocrmypdf_bin: str,
    input_pdf: Path,
    output_pdf: Path,
    sidecar: Path,
    *,
    lang: str,
    mode: str,
    dpi: int,
    jobs: int,
    pages: list[int] | None,
    deskew: bool,
    rotate_pages: bool,
    clean: bool,
    remove_background: bool,
    invalidate_signatures: bool,
    timeout: int,
    psm: int | None = None,
    oem: int | None = None,
) -> list[str]:
    cmd = [
        ocrmypdf_bin,
        "--language",
        lang,
        "--mode",
        mode,
        "--output-type",
        "pdf",
        "--sidecar",
        str(sidecar),
        "--jobs",
        str(jobs),
        "--oversample",
        str(dpi),
        "--max-image-mpixels",
        str(_MAX_IMAGE_MPIXELS),
        "--max-ocr-image-mpixels",
        str(_MAX_OCR_IMAGE_MPIXELS),
    ]
    if pages:
        cmd += ["--pages", _format_pages(pages)]
    if psm is not None:
        cmd += ["--tesseract-pagesegmode", str(psm)]
    if oem is not None:
        cmd += ["--tesseract-oem", str(oem)]
    if deskew:
        cmd.append("--deskew")
    if rotate_pages:
        cmd.append("--rotate-pages")
    if clean:
        cmd.append("--clean")
    if remove_background:
        cmd.append("--remove-background")
    if invalidate_signatures:
        cmd.append("--invalidate-digital-signatures")
    if timeout > 0:
        cmd += ["--tesseract-timeout", str(timeout)]
    cmd += [str(input_pdf), str(output_pdf)]
    return cmd


def _page_source(
    page: int,
    selected: set[int],
    mode: str,
    before: str,
    after: str,
) -> str:
    """Classify one page as ``text``, ``ocr`` or ``ocr-empty``.

    Pages outside the requested range are never OCRed. Force mode rasterizes
    every selected page. Redo mode always reports the selected pages as OCRed,
    because it re-processes them even when the text is unchanged. In skip mode
    the before and after text decide: changed text means OCR ran, unchanged
    non-empty text means the existing layer was kept.
    """
    if page not in selected:
        return _SOURCE_TEXT
    if mode == OcrMode.force.value:
        return _SOURCE_OCR if after.strip() else _SOURCE_OCR_EMPTY
    if mode == OcrMode.redo.value:
        # Redo re-processes every selected page, even when the new text is
        # identical to the layer it replaced.
        return _SOURCE_OCR if after.strip() else _SOURCE_OCR_EMPTY
    if after.strip() and after != before:
        return _SOURCE_OCR
    if after.strip():
        return _SOURCE_TEXT
    if not before.strip():
        return _SOURCE_OCR_EMPTY
    return _SOURCE_TEXT


def _count_rotated(input_path: Path, output_path: Path, pages: Iterable[int]) -> int:
    """Count pages in *pages* whose output rotation differs from the input.

    A page that is missing from either file or cannot be read counts as not
    rotated. This keeps a damaged output page from failing the OCR run.
    """
    try:
        with pikepdf.open(input_path) as source, pikepdf.open(output_path) as output:
            count = 0
            for page_number in pages:
                try:
                    if not 1 <= page_number <= len(source.pages):
                        continue
                    if not 1 <= page_number <= len(output.pages):
                        continue
                    before = (
                        int(source.pages[page_number - 1].obj.get("/Rotate", 0)) % 360
                    )
                    after = (
                        int(output.pages[page_number - 1].obj.get("/Rotate", 0)) % 360
                    )
                except (
                    AttributeError,
                    IndexError,
                    KeyError,
                    TypeError,
                    ValueError,
                    pikepdf.PdfError,
                ):
                    continue
                if before != after:
                    count += 1
            return count
    except (OSError, TypeError, ValueError, pikepdf.PdfError):
        return 0


def collect_ocr(
    input_pdf: Path,
    dpi: int = 300,
    lang: str = "eng",
    force: bool = False,
    jobs: int = 2,
    *,
    mode: str = OcrMode.skip.value,
    pages: str | None = None,
    bbox: str | None = None,
    deskew: bool = False,
    rotate_pages: bool = False,
    clean: bool = False,
    remove_background: bool = False,
    invalidate_signatures: bool = False,
    pdf_output: Path | None = None,
    in_place: bool = False,
    overwrite: bool = False,
    timeout: int = 0,
    ocr_images: bool = False,
    min_text_chars: int = 0,
    layout_aware: bool = False,
    psm: int | None = None,
    oem: int | None = None,
) -> dict[str, Any]:
    """OCR *input_pdf* and return the per-page report.

    Text-only mode never modifies the input. ``pdf_output`` writes the OCRed
    PDF elsewhere, and ``in_place`` rewrites the input after keeping a ``.bak``
    copy. ``force`` is kept for backward compatibility as ``mode="force"``.

    ``bbox`` switches to region OCR: one rectangle of one page is rendered and
    recognized with Tesseract, the report echoes the bbox, and no PDF is
    written. ``layout_aware`` switches to layout-aware OCR, which segments each
    page with pdfplumber geometry and Tesseract line boxes and OCRs every
    region in reading order. It is text-only as well.
    """
    input_pdf = input_pdf.expanduser()
    _validate_input(input_pdf)
    if dpi <= 0:
        raise CalpdfError("--dpi must be positive.", ErrorCode.ARGUMENT)
    if jobs <= 0:
        raise CalpdfError("--jobs must be positive.", ErrorCode.ARGUMENT)
    if timeout < 0:
        raise CalpdfError("--timeout must not be negative.", ErrorCode.ARGUMENT)
    if min_text_chars < 0:
        raise CalpdfError("--min-text-chars must not be negative.", ErrorCode.ARGUMENT)
    _validate_engine_options(psm, oem)
    if force:
        mode = OcrMode.force.value
    if mode not in {item.value for item in OcrMode}:
        raise CalpdfError(
            f"Unknown OCR mode '{mode}'. Choose skip, redo or force.",
            ErrorCode.ARGUMENT,
            {"mode": mode},
        )

    if layout_aware:
        if bbox is not None:
            raise CalpdfError(
                "--layout-aware cannot be combined with --bbox.",
                ErrorCode.ARGUMENT,
            )
        if ocr_images:
            raise CalpdfError(
                "--layout-aware cannot be combined with --ocr-images.",
                ErrorCode.ARGUMENT,
            )
        if pdf_output is not None or in_place:
            raise CalpdfError(
                "--layout-aware is text-only and cannot be combined with "
                "--pdf-output or --in-place.",
                ErrorCode.ARGUMENT,
            )
        return collect_layout_ocr(
            input_pdf,
            dpi=dpi,
            lang=lang,
            mode=mode,
            pages=pages,
            min_text_chars=min_text_chars,
            psm=psm,
            oem=oem,
            timeout=timeout,
        )

    if bbox is not None:
        if pdf_output is not None or in_place:
            raise CalpdfError(
                "--bbox is text-only and cannot be combined with --pdf-output "
                "or --in-place.",
                ErrorCode.ARGUMENT,
            )
        region = _parse_bbox(bbox)
        with _open_pdf(input_pdf) as pdf:
            page_count = len(pdf.pages)
            if page_count == 0:
                raise CalpdfError(
                    "Input PDF has no pages.",
                    ErrorCode.INVALID_PDF,
                    {"path": str(input_pdf)},
                )
            region_pages = (
                list(range(1, page_count + 1))
                if pages is None
                else _parse_page_range(pages, page_count)
            )
            if len(region_pages) != 1:
                raise CalpdfError(
                    "--bbox OCRs one region of one page. Pass --pages with "
                    "exactly one page.",
                    ErrorCode.ARGUMENT,
                    {"pages": region_pages},
                )
            return _collect_region_ocr(
                input_pdf,
                pdf,
                region_pages[0],
                page_count,
                region,
                dpi,
                lang,
                timeout,
                psm=psm,
                oem=oem,
            )

    input_stat = input_pdf.stat()
    with _open_pdf(input_pdf) as pdf:
        page_count = len(pdf.pages)
        signed = _has_signature(pdf)
        tagged = "/StructTreeRoot" in pdf.Root or "/MarkInfo" in pdf.Root
    if page_count == 0:
        raise CalpdfError(
            "Input PDF has no pages.",
            ErrorCode.INVALID_PDF,
            {"path": str(input_pdf)},
        )
    if signed and not invalidate_signatures:
        raise CalpdfError(
            "Input PDF is digitally signed. OCR would invalidate the "
            "signature. Pass --invalidate-signatures to proceed.",
            ErrorCode.WRITE,
            {"path": str(input_pdf), "reason": "signed"},
        )

    selected = list(range(1, page_count + 1))
    if pages is not None:
        selected = _parse_page_range(pages, page_count)

    if pdf_output is not None and in_place:
        raise CalpdfError(
            "Use either '--pdf-output' or '--in-place', not both.",
            ErrorCode.ARGUMENT,
        )
    target: Path | None = None
    if in_place:
        # Follow a symlink: the write must replace the real file, not the link.
        target = input_pdf.resolve()
    elif pdf_output is not None:
        target = pdf_output.expanduser()
        if same_path(target, input_pdf):
            target = input_pdf.resolve()
            in_place = True
    if target is not None and not target.parent.is_dir():
        raise CalpdfError(
            f"Directory '{target.parent}' does not exist.",
            ErrorCode.WRITE,
            {"path": str(target)},
        )
    if target is not None and target.is_dir():
        raise CalpdfError(
            f"Output path '{target}' is a directory.",
            ErrorCode.WRITE,
            {"path": str(target)},
        )
    if target is not None and not in_place:
        require_absent_output(target, overwrite)

    ocrmypdf_bin = _require_tool("ocrmypdf", "Install OCRmyPDF to run OCR.")
    tesseract_bin = _require_tool(
        "tesseract", "Install Tesseract with the language data you need."
    )
    _require_tool("pdftotext", "Install Poppler for text extraction.")
    _check_language(lang, tesseract_bin)

    warnings: list[str] = []
    if tagged:
        warnings.append("Input PDF is tagged. OCR may change its structure tree.")
    if shutil.which("gs") is None:
        warnings.append(
            "Ghostscript was not found. OCR may fail if ocrmypdf needs it "
            "for rasterization."
        )

    cpu_count = os.cpu_count() or 1
    jobs = max(1, min(jobs, cpu_count))

    temp_parent = target.parent if target is not None else Path(tempfile.gettempdir())
    _check_disk_space(temp_parent, input_stat.st_size)

    temp_dir_arg = str(temp_parent) if target is not None else None
    with tempfile.TemporaryDirectory(prefix="calpdf-ocr-", dir=temp_dir_arg) as tmp:
        workdir = Path(tmp)
        temp_pdf = workdir / "ocr.pdf"
        sidecar = workdir / "sidecar.txt"
        version = _backend_version(ocrmypdf_bin)

        before = read_page_text(input_pdf)
        # Pages with only a caption or a stray word still count as "text" to
        # ocrmypdf skip mode. min_text_chars re-OCRs them with force in a
        # second pass over the first output.
        low_text: list[int] = []
        if min_text_chars > 0 and mode == OcrMode.skip.value:
            low_text = [
                page
                for page in selected
                if len(before[page - 1].strip()) < min_text_chars
            ]
        cmd = _ocrmypdf_command(
            ocrmypdf_bin,
            input_pdf,
            temp_pdf,
            sidecar,
            lang=lang,
            mode=mode,
            dpi=dpi,
            jobs=jobs,
            pages=selected if pages is not None else None,
            deskew=deskew,
            rotate_pages=rotate_pages,
            clean=clean,
            remove_background=remove_background,
            invalidate_signatures=invalidate_signatures,
            timeout=timeout,
            psm=psm,
            oem=oem,
        )
        result = _run_command(cmd, timeout if timeout > 0 else None)
        _raise_for_ocrmypdf(result)
        if not temp_pdf.is_file():
            raise CalpdfError(
                "ocrmypdf produced no output PDF.",
                ErrorCode.TOOL_FAILED,
                {"exit_code": result.returncode},
            )
        if low_text:
            refined = workdir / "ocr-refined.pdf"
            refined_cmd = _ocrmypdf_command(
                ocrmypdf_bin,
                temp_pdf,
                refined,
                workdir / "sidecar-refined.txt",
                lang=lang,
                mode=OcrMode.force.value,
                dpi=dpi,
                jobs=jobs,
                pages=low_text,
                deskew=deskew,
                rotate_pages=rotate_pages,
                clean=clean,
                remove_background=remove_background,
                invalidate_signatures=invalidate_signatures,
                timeout=timeout,
                psm=psm,
                oem=oem,
            )
            refined_result = _run_command(refined_cmd, timeout if timeout > 0 else None)
            _raise_for_ocrmypdf(refined_result)
            if refined.is_file():
                temp_pdf = refined
            else:
                warnings.append(
                    "The second OCR pass for low-text pages produced no output."
                )
        after = read_page_text(temp_pdf)

        selected_set = set(selected)
        page_text: list[dict[str, Any]] = []
        ocr_pages: list[int] = []
        skipped_pages: list[int] = []
        for index in range(1, page_count + 1):
            old = before[index - 1] if index - 1 < len(before) else ""
            new = after[index - 1] if index - 1 < len(after) else ""
            source = _page_source(index, selected_set, mode, old, new)
            entry: dict[str, Any] = {
                "page": index,
                "source": source,
                "text": new,
            }
            # force and the min-text second pass replace the old layer, so
            # keep the original text in the report instead of losing it.
            if old.strip() and old != new:
                entry["original_text"] = old
            page_text.append(entry)
            if source in _OCR_SOURCES:
                ocr_pages.append(index)
            else:
                skipped_pages.append(index)

        if ocr_pages and all(
            not page_text[page - 1]["text"].strip() for page in ocr_pages
        ):
            warnings.append(
                "OCR produced no text on any OCRed page. Check the scan "
                "quality and the language."
            )

        rotated_pages = (
            _count_rotated(input_pdf, temp_pdf, ocr_pages) if rotate_pages else 0
        )

        output_path: Path | None = None
        backup: Path | None = None
        if target is not None:
            with locked_paths(target):
                if in_place:
                    backup = target.with_name(target.name + ".bak")
                    if backup.is_file():
                        warnings.append(f"Existing backup '{backup}' was kept.")
                    else:
                        create_backup(target, backup)
                try:
                    atomic_replace(
                        target,
                        lambda path: shutil.copyfile(temp_pdf, path),
                        expected_stat=input_stat if in_place else None,
                    )
                except OSError as exc:
                    raise CalpdfError(
                        f"Could not write '{target}': {message(exc)}",
                        ErrorCode.WRITE,
                        {"path": str(target), "reason": "io_error"},
                    ) from exc
            output_path = target

    image_text: list[dict[str, Any]] = []
    if ocr_images:
        image_text = _embedded_image_text(
            input_pdf,
            selected,
            lang,
            dpi,
            tesseract_bin,
            warnings,
            psm=psm,
            oem=oem,
        )

    report: dict[str, Any] = {
        "schema_version": 1,
        "file": str(input_pdf),
        "pages": page_count,
        "backend": "ocrmypdf",
        "backend_version": version,
        "language": lang,
        "lang": lang,
        "mode": mode,
        "dpi": dpi,
        "ocr_pages": ocr_pages,
        "skipped_pages": skipped_pages,
        "rotated_pages": rotated_pages,
        "page_text": page_text,
        "output": str(output_path) if output_path is not None else None,
        "in_place": in_place,
        "backup": str(backup) if backup is not None else None,
        "warnings": warnings,
    }
    if ocr_images:
        report["image_text"] = image_text
        report["image_ocr_pages"] = sorted({entry["page"] for entry in image_text})
    return report


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


def render_text(result: dict[str, Any]) -> str:
    """Render the per-page text as the human-readable report."""
    lines: list[str] = []
    region = "bbox" in result
    if region:
        page = result["ocr_pages"][0] if result["ocr_pages"] else 0
        lines.append(f"===== page {page} region bbox={result['bbox']} =====")
    for entry in result["page_text"]:
        if region:
            if not entry["text"]:
                continue
        else:
            lines.append(f"===== page {entry['page']} ({entry['source']}) =====")
        lines.append(entry["text"].rstrip())
    return "\n".join(lines)


def _validate_output_file(path: Path) -> None:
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


def _atomic_write_text(path: Path, data: str) -> None:
    """Write *data* to *path* through the shared atomic replace."""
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


def ocr(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    output_file: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Write the JSON report or the text output here instead of stdout.",
    ),
    fmt: OcrFormat = typer.Option(
        OcrFormat.json,
        "--format",
        "-f",
        help="Output format: 'json' (default) or 'text'.",
    ),
    dpi: int = typer.Option(
        300,
        "--dpi",
        help="Oversampling resolution in dots per inch (ocrmypdf --oversample).",
    ),
    lang: str = typer.Option(
        "eng",
        "--lang",
        "--language",
        help="Tesseract language code, for example 'eng' or 'eng+deu'.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="OCR every page even where text exists (same as --mode force).",
    ),
    jobs: int = typer.Option(
        2, "--jobs", "-j", help="Parallel workers, clamped to the CPU count."
    ),
    mode: OcrMode = typer.Option(
        OcrMode.skip,
        "--mode",
        help="How to treat pages that already have text: skip, redo or force.",
    ),
    pages: str | None = typer.Option(
        None,
        "--pages",
        help="Page range to OCR, for example '1-3,7' or '4-'. Default: all.",
    ),
    bbox: str | None = typer.Option(
        None,
        "--bbox",
        help=(
            "OCR one region of one page: x,y,width,height in PDF points, "
            "top-left origin. Requires --pages with exactly one page. "
            "Text-only: no --pdf-output or --in-place."
        ),
    ),
    deskew: bool = typer.Option(False, "--deskew", help="Deskew pages before OCR."),
    rotate_pages: bool = typer.Option(
        False, "--rotate-pages", help="Detect and correct page orientation."
    ),
    clean: bool = typer.Option(
        False, "--clean", help="Clean scanning noise before OCR."
    ),
    remove_background: bool = typer.Option(
        False,
        "--remove-background",
        help="Remove gray or color backgrounds before OCR.",
    ),
    ocr_images: bool = typer.Option(
        False,
        "--ocr-images",
        help=(
            "OCR images embedded in the selected pages and report their text "
            "in image_text, without rasterizing the whole page."
        ),
    ),
    min_text_chars: int = typer.Option(
        0,
        "--min-text-chars",
        help=(
            "In skip mode, re-OCR pages whose existing text is shorter than "
            "this many characters, such as a caption over a scan."
        ),
    ),
    layout_aware: bool = typer.Option(
        False,
        "--layout-aware",
        help=(
            "Segment each page into columns, blocks and tables and OCR every "
            "region in reading order. Text-only: refuses --pdf-output, "
            "--in-place, --bbox and --ocr-images."
        ),
    ),
    psm: int | None = typer.Option(
        None,
        "--psm",
        help=(
            "Tesseract page segmentation mode, 0-13. Passed to ocrmypdf as "
            "--tesseract-pagesegmode and used directly by region and "
            "layout-aware OCR."
        ),
    ),
    oem: int | None = typer.Option(
        None,
        "--oem",
        help=(
            "Tesseract OCR engine mode, 0-3. Passed to ocrmypdf as "
            "--tesseract-oem and used directly by region and layout-aware OCR."
        ),
    ),
    invalidate_signatures: bool = typer.Option(
        False,
        "--invalidate-signatures",
        help="Allow OCR of a signed PDF, invalidating the signature.",
    ),
    pdf_output: Path | None = typer.Option(
        None, "--pdf-output", help="Write the OCRed PDF with its text layer here."
    ),
    in_place: bool = typer.Option(
        False,
        "--in-place",
        help="Rewrite the input PDF in place, keeping a '.bak' backup.",
    ),
    timeout: int = typer.Option(
        0,
        "--timeout",
        help=(
            "Time limit in seconds for the OCR run, 0 for no limit. Also "
            "passed to ocrmypdf as --tesseract-timeout."
        ),
    ),
    overwrite: bool = typer.Option(
        False,
        "--overwrite",
        help="Replace existing --output and --pdf-output files",
    ),
) -> None:
    """OCR pages and report per-page text, optionally writing a text-layer PDF.

    The default is text-only mode: the PDF is never modified and the report
    goes to stdout or '--output'. Use '--pdf-output' to write the OCRed PDF,
    or '--in-place' to rewrite the input after keeping a '.bak' copy. Pages
    are marked 'text' when their existing layer was kept, 'ocr' when OCR
    produced text, and 'ocr-empty' when OCR ran but found nothing.

    With '--bbox', one rectangle of one page is rendered with pdftoppm and
    recognized with Tesseract, and the report echoes the bbox. Region mode
    needs '--pages' with exactly one page and refuses '--pdf-output' and
    '--in-place'.

    With '--layout-aware', each page is segmented into columns, blocks and
    tables, and every region is OCRed in reading order. It is text-only and
    refuses '--pdf-output', '--in-place', '--bbox' and '--ocr-images'. Use
    '--psm' and '--oem' to tune the Tesseract engine.
    """
    try:
        result = collect_ocr(
            input_pdf,
            dpi=dpi,
            lang=lang,
            force=force,
            jobs=jobs,
            mode=mode.value,
            pages=pages,
            bbox=bbox,
            deskew=deskew,
            rotate_pages=rotate_pages,
            clean=clean,
            remove_background=remove_background,
            invalidate_signatures=invalidate_signatures,
            pdf_output=pdf_output,
            in_place=in_place,
            overwrite=overwrite,
            timeout=timeout,
            ocr_images=ocr_images,
            min_text_chars=min_text_chars,
            layout_aware=layout_aware,
            psm=psm,
            oem=oem,
        )
        if fmt is OcrFormat.text:
            data = render_text(result) + "\n"
        else:
            data = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
        if output_file:
            _validate_output_file(output_file)
            with locked_paths(output_file):
                require_absent_output(output_file, overwrite)
                _atomic_write_text(output_file, data)
            output.info(f"OCR output written to '{output_file}'.")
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
