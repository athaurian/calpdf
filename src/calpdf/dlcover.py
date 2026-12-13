import re
from pathlib import Path
from typing import Optional

import requests
import typer

from calpdf.common import (
    AppError,
    locked_paths,
    require_absent_output,
    validate_output_dir,
)
from calpdf import errors, output

URL_CHAIN: list[tuple[str, str]] = [
    ("Amazon SCRM", "https://m.media-amazon.com/images/P/{id}.01.MAIN._SCRM_.jpg"),
    ("Amazon SCLZZ", "https://m.media-amazon.com/images/P/{id}.01._SCLZZZZZZZ_.jpg"),
    ("OL ISBN", "https://covers.openlibrary.org/b/isbn/{id}-L.jpg?default=false"),
    ("OL OLID", "https://covers.openlibrary.org/b/olid/{id}-L.jpg?default=false"),
]

MIN_SIZE = 1024  # bytes, anything smaller is treated as a placeholder

_IMAGE_SIGNATURES: list[tuple[str, bytes]] = [
    ("JPEG", b"\xff\xd8\xff"),
    ("PNG", b"\x89PNG"),
]

# ASINs, ISBNs, and OLIDs contain only letters, digits, and dashes. Restrict to
# that charset so the id cannot mangle URLs or escape the default output path.
_BOOK_ID_PATTERN = re.compile(r"^[A-Za-z0-9-]+$")


def validate_book_id(book_id: str) -> None:
    """Reject ids that are not plausible ASIN, ISBN, or OLID values."""
    if not _BOOK_ID_PATTERN.match(book_id):
        raise AppError(
            f"Invalid BOOK_ID '{book_id}': only letters, digits and '-' are "
            "allowed (an ASIN, ISBN, or OLID is expected)."
        )


def _looks_like_image(data: bytes) -> bool:
    """Return True if *data* starts with a known image file signature."""
    return any(data.startswith(sig) for _, sig in _IMAGE_SIGNATURES)


def _detected_format(data: bytes) -> Optional[str]:
    """Return the format name if *data* starts with a known signature."""
    for name, sig in _IMAGE_SIGNATURES:
        if data.startswith(sig):
            return name
    return None


def download_cover(
    book_id: str,
    output_path: Path,
    use_detected_extension: bool = False,
    overwrite: bool = False,
) -> Path:
    """Download a cover image for *book_id*, trying each source in order.

    Returns the output path on success.  Raises :class:`AppError` if no source
    yields a valid cover.  When *use_detected_extension* is true, the suffix is
    set from the detected image format.
    """
    for label, url_template in URL_CHAIN:
        url = url_template.format(id=book_id)
        output.detail(f"Trying {label}: {url}")
        try:
            response = requests.get(url, timeout=15, allow_redirects=True)
        except requests.RequestException as exc:
            output.detail(f"  [-] Request failed: {exc}")
            continue

        if response.status_code != 200:
            output.detail(f"  [-] Not found (HTTP {response.status_code}).")
            continue

        content = response.content
        content_length = len(content)
        if content_length < MIN_SIZE:
            output.detail(
                f"  [-] Response too small ({content_length} bytes). "
                "Likely a placeholder. Skipping..."
            )
            continue

        if not _looks_like_image(content):
            detected = _detected_format(content)
            preview = content[:80].decode("utf-8", errors="replace")
            output.detail(
                "  [-] Response does not look like an image"
                f" (format: {detected or 'unknown'}, "
                f"starts with: {preview!r}). Skipping..."
            )
            continue

        fmt = _detected_format(content) or "unknown"
        if use_detected_extension:
            if fmt == "JPEG":
                output_path = output_path.with_suffix(".jpg")
            elif fmt == "PNG":
                output_path = output_path.with_suffix(".png")
        with locked_paths(output_path):
            require_absent_output(output_path, overwrite, label="Cover output")
            output_path.write_bytes(content)
        output.success(f"Downloaded {fmt} cover ({content_length:,} bytes).")
        output.detail(f"Saved as: {output_path}")
        return output_path

    raise AppError(f"Failed to find a valid cover for '{book_id}' across all sources.")


def main(
    book_id: str = typer.Argument(
        ...,
        help="Amazon ASIN, ISBN, or OLID (e.g. B08X92NRKV, 9780387967875, OL123W)",
    ),
    output_file: Optional[Path] = typer.Option(
        None,
        "--output",
        "-o",
        help="Output file path (default: <BOOK_ID>_cover.jpg or .png)",
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
) -> None:
    """Download a cover image for a book by ASIN, ISBN, or Open Library ID."""
    try:
        validate_book_id(book_id)
        target = output_file or Path(f"{book_id}_cover.jpg")
        validate_output_dir(target)
        download_cover(
            book_id,
            target,
            use_detected_extension=output_file is None,
            overwrite=overwrite,
        )
    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
