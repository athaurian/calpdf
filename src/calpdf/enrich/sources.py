from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

import pikepdf

from calpdf.common import AppError
from calpdf.document import Span, _decode, parse_bbox_xml, parse_span_xml

# ---------------------------------------------------------------------------
# Extraction cache
# ---------------------------------------------------------------------------

_CACHE_SCHEMA = 1
_CACHE_DIR_ENV = "CALPDF_CACHE_DIR"
_KEY_WINDOW = 64 * 1024


def default_cache_dir() -> Path:
    """Return the cache root, honoring CALPDF_CACHE_DIR and XDG_CACHE_HOME."""
    override = os.environ.get(_CACHE_DIR_ENV)
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_CACHE_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".cache"
    return root / "calpdf"


@lru_cache(maxsize=8)
def _poppler_version() -> str:
    """Return the installed poppler version, or ``unknown``."""
    try:
        proc = subprocess.run(["pdftotext", "-v"], capture_output=True, check=False)
    except OSError:
        return "unknown"
    text = _decode(proc.stderr or proc.stdout)
    match = re.search(r"version\s+([0-9][0-9.]*)", text)
    return match.group(1) if match else "unknown"


def _pdf_digest(input_pdf: Path) -> str:
    """Return a content digest of *input_pdf*.

    The digest is the SHA-256 of the first and last 64 KiB plus one 64 KiB
    slice at the middle, so it ignores the path and the file timestamps. A
    moved or restored copy keeps its cache entries, while a changed header,
    trailer or interior slice misses.
    """
    size = input_pdf.stat().st_size
    digest = hashlib.sha256()
    with open(input_pdf, "rb") as handle:
        digest.update(handle.read(_KEY_WINDOW))
        if size > _KEY_WINDOW:
            handle.seek(max(_KEY_WINDOW, size - _KEY_WINDOW))
            digest.update(handle.read(_KEY_WINDOW))
        if size > 2 * _KEY_WINDOW:
            handle.seek(size // 2)
            digest.update(handle.read(_KEY_WINDOW))
    return digest.hexdigest()


def _cache_key(input_pdf: Path) -> str:
    """Return the cache key for one PDF's extracted artifacts."""
    size = input_pdf.stat().st_size
    key_material = (
        f"{size}\0{_pdf_digest(input_pdf)}\0{_poppler_version()}\0{_CACHE_SCHEMA}"
    )
    return hashlib.sha256(key_material.encode("utf-8")).hexdigest()


def _cache_path(input_pdf: Path, kind: str, cache_dir: Path | None = None) -> Path:
    """Return the content-addressed cache file for one extraction artifact."""
    key = _cache_key(input_pdf)
    root = default_cache_dir() if cache_dir is None else Path(cache_dir)
    return root / "extract" / key[:2] / f"{key}.{kind}.json"


def _cache_payload(input_pdf: Path, kind: str) -> dict[str, Any]:
    """Return the fields every cache entry carries for validation."""
    return {
        "schema": _CACHE_SCHEMA,
        "kind": kind,
        "sha256": _pdf_digest(input_pdf),
        "poppler": _poppler_version(),
    }


def _load_cache(
    path: Path, kind: str, input_pdf: Path | None = None
) -> dict[str, Any] | None:
    """Read one cache entry, returning None when it is missing or invalid."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("schema") != _CACHE_SCHEMA or data.get("kind") != kind:
        return None
    if input_pdf is not None and data.get("sha256") != _pdf_digest(input_pdf):
        return None
    return data


def _save_cache(path: Path, payload: dict[str, Any]) -> None:
    """Write *payload* atomically, treating the cache as best effort."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            os.replace(temp_name, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temp_name)
            raise
    except OSError:
        return


def _span_record(span: Span) -> list[Any]:
    """Serialize a span into a JSON-safe list."""
    return [
        span.page,
        span.text,
        span.size,
        span.bold,
        span.top,
        span.left,
        span.width,
        span.page_height,
    ]


def _span_from_record(record: list[Any]) -> Span:
    """Rebuild a span from its serialized list."""
    page, text, size, bold, top, left, width, page_height = record
    return Span(
        int(page),
        str(text),
        float(size),
        bool(bold),
        float(top),
        float(left),
        float(width),
        float(page_height),
    )


def read_page_text(
    input_pdf: Path,
    total_pages: int | None = None,
    use_cache: bool = False,
    cache_dir: Path | None = None,
) -> list[str]:
    """Return the layout-preserving text of every page.

    When *total_pages* is known the PDF is not reopened just to count pages.
    With *use_cache* the result is stored under the cache directory and reused
    on later runs.
    """
    if total_pages is None:
        with pikepdf.open(input_pdf) as pdf:
            count = len(pdf.pages)
    else:
        count = total_pages
    cached_path = _cache_path(input_pdf, "text", cache_dir) if use_cache else None
    if cached_path is not None:
        data = _load_cache(cached_path, "text", input_pdf)
        if data is not None and isinstance(data.get("pages"), list):
            cached = [str(page) for page in data["pages"]]
            cached = cached[:count]
            cached.extend([""] * (count - len(cached)))
            return cached
    proc = subprocess.run(
        ["pdftotext", "-layout", str(input_pdf), "-"],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AppError(f"pdftotext failed: {_decode(proc.stderr).strip()[:200]}")
    pages = _decode(proc.stdout).split("\f")[:count]
    pages.extend([""] * (count - len(pages)))
    if cached_path is not None:
        payload = _cache_payload(input_pdf, "text")
        payload["pages"] = pages
        _save_cache(cached_path, payload)
    return pages


def read_span_xml(input_pdf: Path) -> str:
    """Return the ``pdftohtml -xml`` document for every page."""
    proc = subprocess.run(
        ["pdftohtml", "-xml", "-stdout", "-i", "-q", str(input_pdf)],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AppError(f"pdftohtml failed: {_decode(proc.stderr).strip()[:200]}")
    return _decode(proc.stdout)


def read_spans(
    input_pdf: Path,
    use_cache: bool = False,
    cache_dir: Path | None = None,
) -> list[Span]:
    """Return parsed text spans, reusing the extraction cache when enabled."""
    cached_path = _cache_path(input_pdf, "spans", cache_dir) if use_cache else None
    if cached_path is not None:
        data = _load_cache(cached_path, "spans", input_pdf)
        if data is not None and isinstance(data.get("spans"), list):
            try:
                return [_span_from_record(record) for record in data["spans"]]
            except (TypeError, ValueError):
                pass
    spans = parse_span_xml(read_span_xml(input_pdf))
    if cached_path is not None:
        payload = _cache_payload(input_pdf, "spans")
        payload["spans"] = [_span_record(span) for span in spans]
        _save_cache(cached_path, payload)
    return spans


def read_bbox_spans(
    input_pdf: Path,
    window: int = 30,
    use_cache: bool = False,
    cache_dir: Path | None = None,
) -> list[Span]:
    """Return word spans with coordinates for the first *window* pages.

    ``pdftohtml`` drops the invisible text layer that many scanned books
    carry, so a degenerate book can have page text but no spans. ``pdftotext
    -bbox`` reads the same text layer and keeps word positions, which is all
    the geometric ToC analysis needs. The result is cached under its own
    artifact kind, together with the page window it covers.
    """
    cached_path = _cache_path(input_pdf, "bbox", cache_dir) if use_cache else None
    if cached_path is not None:
        data = _load_cache(cached_path, "bbox", input_pdf)
        if data is not None and isinstance(data.get("spans"), list):
            cached_window = int(data.get("window", 0) or 0)
            if cached_window >= window:
                try:
                    cached = [_span_from_record(record) for record in data["spans"]]
                except (TypeError, ValueError):
                    cached = []
                if cached:
                    return [span for span in cached if span.page <= window]
    proc = subprocess.run(
        [
            "pdftotext",
            "-bbox",
            "-f",
            "1",
            "-l",
            str(window),
            str(input_pdf),
            "-",
        ],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AppError(f"pdftotext failed: {_decode(proc.stderr).strip()[:200]}")
    spans = parse_bbox_xml(_decode(proc.stdout))
    if cached_path is not None:
        payload = _cache_payload(input_pdf, "bbox")
        payload["window"] = window
        payload["spans"] = [_span_record(span) for span in spans]
        _save_cache(cached_path, payload)
    return spans
