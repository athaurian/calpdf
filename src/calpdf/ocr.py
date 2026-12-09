"""OCR for PDF pages that have no text layer."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import pikepdf
import typer

from calpdf import output
from calpdf.common import AppError, message, validate_input_file, validate_output_dir


class OcrFormat(str, Enum):
    json = "json"
    text = "text"


def _require(name: str) -> None:
    """Raise a helpful error when an external OCR tool is missing."""
    if shutil.which(name) is None:
        raise AppError(
            f"'{name}' was not found on PATH. OCR needs poppler (pdftotext, pdftoppm) "
            "and tesseract."
        )


def read_page_text(input_pdf: Path) -> list[str]:
    """Return the existing text layer for every page, empty when there is none."""
    proc = subprocess.run(
        ["pdftotext", str(input_pdf), "-"], capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise AppError(f"pdftotext failed: {proc.stderr.strip()[:200]}")
    with pikepdf.open(input_pdf) as pdf:
        count = len(pdf.pages)
    pages = proc.stdout.split("\f")[:count]
    pages.extend([""] * (count - len(pages)))
    return pages


def ocr_page(input_pdf: Path, page: int, dpi: int, lang: str, workdir: Path) -> str:
    """Render one page and OCR it, returning the recognized text."""
    prefix = workdir / f"page-{page:05d}"
    render = subprocess.run(
        [
            "pdftoppm",
            "-f",
            str(page),
            "-l",
            str(page),
            "-r",
            str(dpi),
            "-png",
            "-singlefile",
            str(input_pdf),
            str(prefix),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    image = prefix.with_suffix(".png")
    if render.returncode != 0 or not image.exists():
        raise AppError(f"pdftoppm failed on page {page}: {render.stderr.strip()[:150]}")
    try:
        proc = subprocess.run(
            ["tesseract", str(image), "stdout", "-l", lang],
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        image.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise AppError(f"tesseract failed on page {page}: {proc.stderr.strip()[:150]}")
    return proc.stdout


def collect_ocr(
    input_pdf: Path,
    dpi: int = 300,
    lang: str = "eng",
    force: bool = False,
    jobs: int = 2,
) -> dict[str, Any]:
    """OCR every page of *input_pdf* that has no text layer."""
    validate_input_file(input_pdf, label="Input PDF")
    if dpi <= 0:
        raise AppError("--dpi must be positive.")
    if jobs <= 0:
        raise AppError("--jobs must be positive.")
    for tool in ("pdftotext", "pdftoppm", "tesseract"):
        _require(tool)

    existing = read_page_text(input_pdf)
    targets = [
        index + 1 for index, text in enumerate(existing) if force or not text.strip()
    ]
    recognized: dict[int, str] = {}
    if targets:
        with (
            tempfile.TemporaryDirectory(prefix="calpdf-ocr-") as tmp,
            ThreadPoolExecutor(max_workers=jobs) as pool,
        ):
            futures = {
                pool.submit(ocr_page, input_pdf, page, dpi, lang, Path(tmp)): page
                for page in targets
            }
            for future in as_completed(futures):
                recognized[futures[future]] = future.result()

    pages = []
    for index, text in enumerate(existing, start=1):
        if index in recognized:
            pages.append({"page": index, "source": "ocr", "text": recognized[index]})
        else:
            pages.append({"page": index, "source": "text", "text": text})
    return {
        "file": str(input_pdf),
        "pages": len(existing),
        "dpi": dpi,
        "lang": lang,
        "ocrPages": targets,
        "pageText": pages,
    }


def ocr(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    output_file: Optional[Path] = typer.Option(
        None, "--output", "-o", help="Output file (default: stdout)"
    ),
    fmt: OcrFormat = typer.Option(
        OcrFormat.json,
        "--format",
        "-f",
        help="Output format: 'json' (default) or 'text'.",
    ),
    dpi: int = typer.Option(300, "--dpi", help="Render resolution in dots per inch."),
    lang: str = typer.Option("eng", "--lang", help="Tesseract language code."),
    force: bool = typer.Option(
        False, "--force", help="OCR every page, even pages that already have text."
    ),
    jobs: int = typer.Option(2, "--jobs", "-j", help="Pages to OCR in parallel."),
) -> None:
    """OCR pages without a text layer and write the text elsewhere.

    The PDF is never modified. Use the output as text input for other tools,
    such as ToC auditing or printed-contents matching.
    """
    try:
        result = collect_ocr(input_pdf, dpi=dpi, lang=lang, force=force, jobs=jobs)
        if fmt is OcrFormat.text:
            if output_file:
                output.warning(
                    "--output is ignored with --format text (text is always printed "
                    "to the terminal)."
                )
            for entry in result["pageText"]:
                output.raw(f"===== page {entry['page']} ({entry['source']}) =====")
                output.raw(entry["text"].rstrip())
        else:
            data = json.dumps(result, indent=2, ensure_ascii=False)
            if output_file:
                validate_output_dir(output_file)
                output_file.write_text(data + "\n", encoding="utf-8")
                output.info(
                    f"OCR text for {len(result['ocrPages'])} pages written to "
                    f"'{output_file}'."
                )
            else:
                output.raw(data)

    except typer.Exit:
        raise
    except AppError as exc:
        output.error(str(exc))
        raise typer.Exit(1) from None
    except Exception as exc:
        output.error(message(exc))
        raise typer.Exit(1) from None
