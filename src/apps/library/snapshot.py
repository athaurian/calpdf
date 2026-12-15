"""Read-only library scan into a snapshot."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pikepdf
from PIL import Image

from apps.library.records import (
    BookRecord,
    CoverRecord,
    DbRecord,
    FormatRecord,
    LibraryError,
    LibrarySnapshot,
    TocRecord,
    _calpdf_version,
    _flatten_toc,
    _hash_json,
    _now_iso,
    _sha256_file,
)
from calpdf.linkrefs import signature_names
from calpdf.toc import read_toc_from_pdf


def _resolve_inside(root: Path, target: Path) -> Path:
    """Resolve a path and refuse anything outside the library root."""
    resolved_root = root.resolve()
    resolved = target.resolve()
    if resolved != resolved_root and not resolved.is_relative_to(resolved_root):
        raise LibraryError(
            "LIBRARY_OUTSIDE_ROOT",
            f"path resolves outside the library root: {target} -> {resolved}",
            {
                "path": str(target),
                "resolved": str(resolved),
                "root": str(resolved_root),
            },
        )
    return resolved


def _open_metadata_db(root: Path) -> tuple[sqlite3.Connection, Path]:
    """Open metadata.db read-only without hashing it."""
    if not root.is_dir():
        raise LibraryError(
            "LIBRARY_NOT_FOUND",
            f"no Calibre library at {root}: the directory is missing",
            {"path": str(root)},
        )
    # Refuse a symlink escape here too, because metadata.db is hashed and
    # opened just like the book files.
    path = _resolve_inside(root, root / "metadata.db")
    if not path.is_file():
        raise LibraryError(
            "LIBRARY_NOT_FOUND",
            f"no Calibre library at {root}: metadata.db is missing",
            {"path": str(path)},
        )
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection, path


def _read_metadata_db(root: Path) -> tuple[sqlite3.Connection, DbRecord]:
    connection, path = _open_metadata_db(root)
    stat = path.stat()
    record = DbRecord(
        path=str(path),
        sha256=_sha256_file(path),
        size_bytes=stat.st_size,
        mtime=datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(timespec="seconds"),
    )
    return connection, record


def _calibre_env() -> dict[str, str]:
    """Environment for Calibre's launchers.

    They start with ``#!/usr/bin/env python3``. Inside this project's venv
    that resolves to the venv interpreter, which can be older than the Python
    Calibre targets, so the venv's bin directory is removed from PATH.
    """
    env = dict(os.environ)
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = os.pathsep.join(
        part
        for part in env.get("PATH", "").split(os.pathsep)
        if part and part != venv_bin
    )
    return env


def _calibre_version() -> str | None:
    try:
        result = subprocess.run(
            ["calibre", "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            env=_calibre_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    match = re.search(r"(\d+\.\d+(?:\.\d+)?)", result.stdout)
    return match.group(1) if match else None


def _read_pdf_full(
    path: Path,
) -> tuple[int, bool, list[dict[str, Any]], bool, str | None]:
    """Pages, encryption, outline, signed state and read error for a PDF.

    Never raises on damage. A corrupt PDF records ``read_error`` so it is not
    conflated with a valid PDF that happens to have zero pages.
    """
    try:
        with pikepdf.open(path) as pdf:
            try:
                signed = bool(signature_names(pdf))
            except (AttributeError, OSError, pikepdf.PdfError, ValueError):
                signed = False
            return (
                len(pdf.pages),
                bool(pdf.is_encrypted),
                read_toc_from_pdf(pdf),
                signed,
                None,
            )
    except pikepdf.PasswordError:
        return 0, True, [], False, "encrypted PDF could not be opened"
    except (pikepdf.PdfError, OSError) as exc:
        return 0, False, [], False, f"{type(exc).__name__}: {exc}"[:300]


def _read_pdf(path: Path) -> tuple[int, bool, list[dict[str, Any]]]:
    """Pages, encryption state and outline for a PDF, never raising on damage."""
    pages, encrypted, entries, _signed, _read_error = _read_pdf_full(path)
    return pages, encrypted, entries


def _xmp_value(xml: str, names: tuple[str, ...]) -> str | None:
    """First non-empty text of the named XMP elements, matched by local name.

    Matching ignores namespace prefixes, so an equivalent prefix bound to the
    same namespace still matches. Unparseable packets fall back to the older
    prefix-literal regex.
    """
    wanted = [name.rsplit(":", 1)[-1] for name in names]
    try:
        root = ET.fromstring(xml)
    except (ET.ParseError, ValueError):
        root = None
    if root is not None:
        for local in wanted:
            for element in root.iter():
                if element.tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1] != local:
                    continue
                value = re.sub(r"\s+", " ", "".join(element.itertext())).strip()
                if value:
                    return value
        return None
    for name in names:
        match = re.search(
            rf"<{re.escape(name)}(?:\s[^>]*)?>(.*?)</{re.escape(name)}>",
            xml,
            re.DOTALL | re.IGNORECASE,
        )
        if match is None:
            continue
        value = re.sub(r"<[^>]+>", " ", match.group(1))
        value = re.sub(r"\s+", " ", value).strip()
        if value:
            return value
    return None


def _xmp_metadata(pdf: pikepdf.Pdf) -> dict[str, str]:
    """Metadata from the XMP packet, where Calibre stores series fields."""
    try:
        metadata = pdf.Root.get("/Metadata")
        if metadata is None:
            return {}
        xml = metadata.read_bytes().decode("utf-8", errors="replace")
    except (AttributeError, OSError, pikepdf.PdfError):
        return {}
    fields: dict[str, str] = {}
    for name, keys in (
        ("title", ("dc:title",)),
        ("author", ("dc:creator",)),
        ("subject", ("dc:subject",)),
        ("keywords", ("pdf:Keywords",)),
        ("series", ("calibre:series",)),
        ("series_index", ("calibre:series_index",)),
        ("isbn", ("prism:isbn", "dc:identifier")),
    ):
        value = _xmp_value(xml, keys)
        if value:
            fields[name] = value
    return fields


def _metadata_from_open_pdf(pdf: pikepdf.Pdf) -> dict[str, str]:
    """Embedded metadata from an already open PDF, docinfo first then XMP."""
    fields: dict[str, str] = {}
    info: Any = pdf.docinfo or {}
    for key, name in (
        ("/Title", "title"),
        ("/Author", "author"),
        ("/Subject", "subject"),
        ("/Keywords", "keywords"),
    ):
        value = str(info.get(key) or "").strip()
        if value:
            fields[name] = value
    for name, value in _xmp_metadata(pdf).items():
        fields.setdefault(name, value)
    return fields


def _pdf_metadata(path: Path) -> dict[str, str]:
    """Embedded PDF metadata as a signal, never an override of Calibre."""
    try:
        with pikepdf.open(path) as pdf:
            return _metadata_from_open_pdf(pdf)
    except (pikepdf.PasswordError, pikepdf.PdfError, OSError):
        return {}


def _read_pdf_parse(
    path: Path,
) -> tuple[int, bool, list[dict[str, Any]], bool, str | None, dict[str, str]]:
    """One open of a PDF: pages, encryption, outline, signed, error, metadata.

    Scan uses this single parse for a format record and reuses its outline
    entries for the ToC record, so a PDF is not parsed twice per scan.
    Never raises on damage.
    """
    try:
        with pikepdf.open(path) as pdf:
            try:
                signed = bool(signature_names(pdf))
            except (AttributeError, OSError, pikepdf.PdfError, ValueError):
                signed = False
            try:
                metadata = _metadata_from_open_pdf(pdf)
            except (AttributeError, OSError, pikepdf.PdfError, ValueError):
                metadata = {}
            return (
                len(pdf.pages),
                bool(pdf.is_encrypted),
                read_toc_from_pdf(pdf),
                signed,
                None,
                metadata,
            )
    except pikepdf.PasswordError:
        return 0, True, [], False, "encrypted PDF could not be opened", {}
    except (pikepdf.PdfError, OSError) as exc:
        return 0, False, [], False, f"{type(exc).__name__}: {exc}"[:300], {}


def _toc_record(entries: list[dict[str, Any]], pages: int) -> TocRecord | None:
    if not entries:
        return None
    flat = _flatten_toc(entries)
    targets = {page for page, _ in flat if isinstance(page, int) and page > 0}
    return TocRecord(
        entries=len(flat),
        top_level=len(entries),
        max_depth=max((depth for _, depth in flat), default=0),
        unique_targets=len(targets),
        coverage=len(targets) / pages if pages else 0.0,
        targets=sorted(targets),
    )


def _cover_record(book_dir: Path, root: Path) -> CoverRecord | None:
    # Refuse a cover.jpg symlink that points outside the library, just like a
    # format escape, because the file is hashed, backed up and read by Calibre.
    path = _resolve_inside(root, book_dir / "cover.jpg")
    if not path.is_file():
        return None
    try:
        with Image.open(path) as image:
            width, height = image.size
    except OSError:
        width, height = None, None
    return CoverRecord(
        path=str(path),
        sha256=_sha256_file(path),
        width=width,
        height=height,
    )


def _record_hash(book: BookRecord) -> str:
    """Hash every field of a book record, including its files.

    The format, cover and ToC records carry their own hashes and sizes, so a
    replaced PDF or cover changes the record hash even when metadata.db is
    untouched. That is what lets a manifest pin book-file content.
    """
    return _hash_json(
        {
            "id": book.id,
            "title": book.title,
            "authors": book.authors,
            "series": book.series,
            "series_index": book.series_index,
            "identifiers": book.identifiers,
            "formats": [asdict(record) for record in book.formats],
            "cover": asdict(book.cover) if book.cover else None,
            "toc": asdict(book.toc) if book.toc else None,
        }
    )


def _read_book(
    connection: sqlite3.Connection,
    root: Path,
    row: sqlite3.Row,
    formats: set[str] | None,
) -> BookRecord:
    book_id = int(row["id"])
    book_dir = _resolve_inside(root, root / str(row["path"]))
    authors = [
        str(entry["name"])
        for entry in connection.execute(
            "SELECT a.name FROM authors a"
            " JOIN books_authors_link l ON l.author = a.id"
            " WHERE l.book = ? ORDER BY l.id",
            (book_id,),
        )
    ]
    identifiers = {
        str(entry["type"]): str(entry["val"])
        for entry in connection.execute(
            "SELECT type, val FROM identifiers WHERE book = ? ORDER BY type",
            (book_id,),
        )
    }
    format_records: list[FormatRecord] = []
    first_pdf_entries: list[dict[str, Any]] = []
    first_pdf_seen = False
    for entry in connection.execute(
        "SELECT format, name FROM data WHERE book = ? ORDER BY format",
        (book_id,),
    ):
        name = str(entry["format"]).upper()
        path = _resolve_inside(root, book_dir / f"{entry['name']}.{name.lower()}")
        if path.is_file():
            sha = _sha256_file(path)
            size = path.stat().st_size
        else:
            sha = ""
            size = 0
        pages, encrypted, signed, read_error = 0, False, False, None
        pdf_metadata: dict[str, str] = {}
        if path.is_file():
            if name == "PDF":
                pages, encrypted, entries, signed, read_error, pdf_metadata = (
                    _read_pdf_parse(path)
                )
                if not first_pdf_seen:
                    first_pdf_seen = True
                    first_pdf_entries = entries
        else:
            read_error = "file missing"
            if name == "PDF" and not first_pdf_seen:
                first_pdf_seen = True
        format_records.append(
            FormatRecord(
                format=name,
                path=str(path),
                sha256=sha,
                size_bytes=size,
                pages=pages,
                encrypted=encrypted,
                signed=signed,
                read_error=read_error,
                pdf_metadata=pdf_metadata,
            )
        )
    toc_source = next(
        (record for record in format_records if record.format == "PDF"), None
    )
    toc = None
    if (
        toc_source is not None
        and not toc_source.encrypted
        and Path(toc_source.path).is_file()
    ):
        toc = _toc_record(first_pdf_entries, toc_source.pages)
    series_index = row["series_index"]
    book = BookRecord(
        id=book_id,
        title=str(row["title"] or ""),
        authors=authors,
        series=str(row["series_name"]) if row["series_name"] else None,
        series_index=float(series_index) if series_index is not None else None,
        identifiers=identifiers,
        formats=format_records,
        cover=_cover_record(book_dir, root),
        toc=toc,
        record_hash="",
    )
    book.record_hash = _record_hash(book)
    # The record hash covers every format and the PDF ToC, so a scan filtered
    # with --formats still produces the hash that apply re-verifies against a
    # full scan. Only the stored records are filtered.
    if formats is not None:
        book.formats = [record for record in format_records if record.format in formats]
        if not any(record.format == "PDF" for record in book.formats):
            book.toc = None
    return book


def scan_library(root: Path, *, formats: set[str] | None = None) -> LibrarySnapshot:
    """Read the library read-only into a snapshot. Raises LIBRARY_* errors."""
    connection, db_record = _read_metadata_db(root)
    try:
        rows = connection.execute(
            "SELECT b.id, b.title, b.path, b.series_index, s.name AS series_name"
            " FROM books b"
            " LEFT JOIN books_series_link bsl ON bsl.book = b.id"
            " LEFT JOIN series s ON s.id = bsl.series"
            " ORDER BY b.id"
        ).fetchall()
        books = [_read_book(connection, root, row, formats) for row in rows]
    finally:
        connection.close()
    return LibrarySnapshot(
        root=str(root.resolve()),
        generated_at=_now_iso(),
        calibre_version=_calibre_version(),
        metadata_db=db_record,
        books=books,
        calpdf_version=_calpdf_version(),
    )


def snapshot_hash(snapshot: LibrarySnapshot) -> str:
    """Pin a snapshot: database hash plus every book record hash."""
    parts = [snapshot.metadata_db.sha256]
    parts.extend(
        book.record_hash for book in sorted(snapshot.books, key=lambda b: b.id)
    )
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()
