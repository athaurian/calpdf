"""Turn a snapshot into evidence-backed findings."""

from __future__ import annotations

import re
import secrets
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from apps.library.records import (
    ACTION_NAMES,
    DIMENSION_NAMES,
    BookFinding,
    BookRecord,
    FormatRecord,
    LibrarySnapshot,
    Manifest,
    ManifestSummary,
    ReconcilePolicy,
    _calpdf_version,
    _flatten_toc,
    _hash_json,
    _sha256_file,
)
from apps.library.snapshot import (
    _calibre_env,
    _pdf_metadata,
    _read_pdf,
    snapshot_hash,
)
from calpdf import output
from calpdf.common import AppError, message
from calpdf.enrich import collect_enrich
from calpdf.extract import extract_cover
from calpdf.linkrefs import Link, plan_links


def _first_pdf(book: BookRecord) -> FormatRecord | None:
    """Return the first PDF format record for a book, or None.

    Non-PDF records are never returned, because callers pass the result to
    PDF-only helpers for metadata, covers, outlines and PDF writes.
    """
    return next(
        (record for record in book.formats if record.format == "PDF"),
        None,
    )


def _title_from_stem(stem: str) -> str:
    return re.sub(r"[_\s]+", " ", stem).strip()


def _split_authors(value: str) -> list[str]:
    # A comma belongs to "Last, First", so split only on ampersands,
    # semicolons, and the word "and". Calibre joins a list with an ampersand.
    return [part.strip() for part in re.split(r"[;&]|\band\b", value) if part.strip()]


def _finding(
    book: BookRecord,
    dimension: str,
    action: str,
    current: Any,
    proposed: Any,
    confidence: float,
    evidence: list[str],
) -> BookFinding:
    return BookFinding(
        id=finding_id(book.id, dimension, action, current, proposed),
        book_id=book.id,
        dimension=dimension,
        action=action,
        current=current,
        proposed=proposed,
        confidence=confidence,
        evidence=evidence,
    )


def finding_id(
    book_id: int, dimension: str, action: str, current: Any, proposed: Any
) -> str:
    digest = _hash_json(
        {
            "book_id": book_id,
            "dimension": dimension,
            "action": action,
            "current": current,
            "proposed": proposed,
        }
    )
    return f"find-{digest[:8]}"


def _series_index(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return float(value.strip())
    except ValueError:
        return None


def _isbn_valid(value: str) -> bool:
    """Check an ISBN-10 or ISBN-13 check digit."""
    digits = value.replace("-", "").upper()
    if len(digits) == 13 and digits.isdigit():
        total = sum(
            int(char) * (1 if index % 2 == 0 else 3)
            for index, char in enumerate(digits)
        )
        return total % 10 == 0
    if (
        len(digits) == 10
        and digits[:9].isdigit()
        and (digits[9].isdigit() or digits[9] == "X")
    ):
        total = sum(
            (10 - index) * (10 if char == "X" else int(char))
            for index, char in enumerate(digits)
        )
        return total % 11 == 0
    return False


def _isbn_signal(metadata: dict[str, str]) -> str | None:
    """A checksum-valid ISBN from XMP identifiers, keywords or subject."""
    for value in (
        metadata.get("isbn", ""),
        metadata.get("keywords", ""),
        metadata.get("subject", ""),
    ):
        for match in re.finditer(r"\b(97[89][\d-]{10,16}|\d{9}[\dXx])\b", value):
            digits = match.group(1).replace("-", "")
            if _isbn_valid(digits):
                return digits
    return None


def _live_pdf_matches_snapshot(pdf: FormatRecord) -> bool:
    """True when a live plan read may use the named file.

    Plan reads a live PDF only when its sha256 still matches the scan
    snapshot. Snapshot-captured fields (signed state, embedded metadata on
    the format record) need no live read. A missing file-input or a hash
    mismatch warns once per caller and returns False.
    """
    path = Path(pdf.path)
    if not path.is_file():
        output.warning(
            f"skipping live PDF reads for {path}: the file is missing "
            "since the scan snapshot."
        )
        return False
    if not pdf.sha256:
        output.warning(
            f"skipping live PDF reads for {path}: the scan snapshot "
            "recorded no sha256 for this file."
        )
        return False
    if _sha256_file(path) != pdf.sha256:
        output.warning(
            f"skipping live PDF reads for {path}: its sha256 changed "
            "since the scan snapshot."
        )
        return False
    return True


def _metadata_findings(book: BookRecord, policy: ReconcilePolicy) -> list[BookFinding]:
    pdf = _first_pdf(book)
    if pdf is None or pdf.encrypted:
        return []
    # Prefer metadata captured in the scan snapshot. Only an older snapshot
    # without captured metadata falls back to a live read, and then only
    # after the sha256 check above.
    metadata = dict(pdf.pdf_metadata or {})
    if not metadata and _live_pdf_matches_snapshot(pdf):
        metadata = _pdf_metadata(Path(pdf.path))
    stem = Path(pdf.path).stem
    enabled = set(policy.metadata_fields)
    signed_evidence = ["PDF is digitally signed"] if pdf.signed else []
    findings: list[BookFinding] = []
    # Fill only an empty title. A stem-shaped non-empty title is still a
    # curated Calibre value and is never overwritten.
    if "title" in enabled and not book.title.strip():
        proposed = metadata.get("title") or _title_from_stem(stem)
        if proposed and proposed != book.title:
            findings.append(
                _finding(
                    book,
                    "metadata",
                    "set_metadata",
                    {"title": book.title},
                    {"title": proposed},
                    0.9,
                    [f"title {book.title!r}", f"file stem {stem!r}", *signed_evidence],
                )
            )
    if "authors" in enabled and not book.authors:
        authors = _split_authors(metadata.get("author", ""))
        if authors:
            findings.append(
                _finding(
                    book,
                    "metadata",
                    "set_metadata",
                    {"authors": book.authors},
                    {"authors": authors},
                    0.8,
                    [
                        "author list is empty",
                        f"PDF author {metadata['author']!r}",
                        *signed_evidence,
                    ],
                )
            )
    if "series" in enabled:
        if book.series is None and metadata.get("series"):
            series_fields: dict[str, Any] = {"series": metadata["series"]}
            index = _series_index(metadata.get("series_index"))
            if index is not None:
                series_fields["series_index"] = index
            findings.append(
                _finding(
                    book,
                    "metadata",
                    "set_metadata",
                    {"series": None},
                    series_fields,
                    0.6,
                    [
                        "Calibre series is empty",
                        "series found in the PDF metadata",
                        *signed_evidence,
                    ],
                )
            )
        elif book.series is not None and book.series_index is None:
            findings.append(
                _finding(
                    book,
                    "metadata",
                    "set_metadata",
                    {"series_index": None},
                    {"series_index": 1.0},
                    0.5,
                    [
                        f"series {book.series!r} has no index",
                        "default to 1.0 with low confidence",
                        *signed_evidence,
                    ],
                )
            )
    if "identifiers" in enabled and "isbn" not in book.identifiers:
        isbn = _isbn_signal(metadata)
        if isbn:
            findings.append(
                _finding(
                    book,
                    "metadata",
                    "set_metadata",
                    {"identifiers": book.identifiers},
                    {"identifiers": {"isbn": isbn}},
                    0.6,
                    [
                        "Calibre has no ISBN",
                        f"ISBN {isbn} found in the PDF metadata",
                        *signed_evidence,
                    ],
                )
            )
    return findings


def _fetch_online_cover(book: BookRecord, cover_dir: Path) -> dict[str, Any] | None:
    """Fetch a cover through Calibre's metadata plugin layer.

    Returns the cached candidate, or None after a warning that names the
    failure. The caller falls back to the local page-1 candidate.
    """
    executable = shutil.which("fetch-ebook-metadata")
    if executable is None:
        output.warning(
            "--fetch-covers: fetch-ebook-metadata is not installed, "
            "so only the local page-1 candidate is available."
        )
        return None
    target = cover_dir / f"book-{book.id}-online.jpg"
    args = [executable, "--cover", str(target), "--timeout", "30"]
    if book.title:
        args.extend(["--title", book.title])
    if book.authors:
        args.extend(["--authors", " & ".join(book.authors)])
    isbn = book.identifiers.get("isbn")
    if isbn:
        args.extend(["--isbn", isbn])
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=120,
            env=_calibre_env(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        output.warning(f"--fetch-covers failed for book {book.id}: {message(exc)}")
        return None
    if result.returncode != 0 or not target.is_file():
        reason = result.stderr.strip() or f"exit {result.returncode}, no cover file"
        output.warning(f"--fetch-covers failed for book {book.id}: {reason}")
        return None
    try:
        with Image.open(target) as image:
            width, height = image.size
    except OSError as exc:
        output.warning(f"--fetch-covers produced an unreadable cover: {message(exc)}")
        return None
    return {
        "path": str(target),
        "sha256": _sha256_file(target),
        "width": width,
        "height": height,
        "source": "online",
    }


def _cover_candidate(
    book: BookRecord,
    pdf: FormatRecord,
    cover_dir: Path,
    fetch_covers: bool = False,
) -> dict[str, Any] | None:
    cover_dir.mkdir(parents=True, exist_ok=True)
    if fetch_covers:
        fetched = _fetch_online_cover(book, cover_dir)
        if fetched is not None:
            return fetched
    target = cover_dir / f"book-{book.id}-cover.png"
    try:
        extract_cover(Path(pdf.path), target, 1, False, overwrite=True)
    except AppError as exc:
        output.warning(
            f"cover extraction failed for book {book.id}: {message(exc)}. "
            "Rendering page 1 instead."
        )
        rendered = _render_first_page(Path(pdf.path), cover_dir, book.id)
        if rendered is None:
            output.warning(
                f"could not render page 1 for book {book.id}, so no cover "
                "candidate was proposed."
            )
            return None
        target = rendered
    try:
        with Image.open(target) as image:
            width, height = image.size
    except OSError as exc:
        output.warning(f"cover candidate {target} is unreadable: {message(exc)}")
        return None
    return {
        "path": str(target),
        "sha256": _sha256_file(target),
        "width": width,
        "height": height,
        "source": "pdf-page-1",
    }


def _render_first_page(pdf: Path, directory: Path, book_id: int) -> Path | None:
    prefix = directory / f"book-{book_id}-page"
    try:
        result = subprocess.run(
            [
                "pdftoppm",
                "-f",
                "1",
                "-l",
                "1",
                "-png",
                "-r",
                "150",
                str(pdf),
                str(prefix),
            ],
            capture_output=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        output.warning(f"pdftoppm could not run: {message(exc)}")
        return None
    if result.returncode != 0:
        output.warning(
            f"pdftoppm failed for book {book_id}: "
            f"{result.stderr.decode(errors='replace').strip()}"
        )
        return None
    matches = sorted(directory.glob(f"{prefix.name}-*.png"))
    return matches[0] if matches else None


def _cover_findings(
    book: BookRecord,
    policy: ReconcilePolicy,
    cover_dir: Path,
    fetch_covers: bool = False,
) -> list[BookFinding]:
    pdf = _first_pdf(book)
    if pdf is None or pdf.encrypted:
        return []
    cover = book.cover
    if (
        cover is not None
        and cover.width
        and cover.height
        and min(cover.width, cover.height) >= policy.cover_min_pixels
    ):
        return []
    if not _live_pdf_matches_snapshot(pdf):
        return []
    candidate = _cover_candidate(book, pdf, cover_dir, fetch_covers)
    if candidate is None:
        return []
    if cover is not None:
        # Suppress re-proposals after apply. A candidate is proposed only
        # when it meets the minimum size or strictly improves the existing
        # min-side, and its hash differs from the stored cover.
        if candidate.get("sha256") and candidate["sha256"] == cover.sha256:
            return []
        candidate_min = min(int(candidate["width"]), int(candidate["height"]))
        existing_min = (
            min(cover.width, cover.height) if cover.width and cover.height else 0
        )
        meets_minimum = candidate_min >= policy.cover_min_pixels
        strictly_improves = candidate_min > existing_min
        if not (meets_minimum or strictly_improves):
            return []
        if (
            cover.width
            and cover.height
            and candidate["width"] < cover.width
            and candidate["height"] < cover.height
        ):
            # The existing cover takes precedence over a smaller candidate.
            return []
    return [
        _finding(
            book,
            "cover",
            "replace_cover",
            {
                "cover": None if cover is None else cover.path,
                "sha256": None if cover is None else cover.sha256,
            },
            candidate,
            0.9 if cover is None else 0.7,
            [
                "cover.jpg is missing"
                if cover is None
                else "cover is below the minimum size",
                f"candidate {candidate['width']}x{candidate['height']} "
                f"from {candidate['source']}",
                *(["PDF is digitally signed"] if pdf.signed else []),
            ],
        )
    ]


def _proposed_toc(path: Path, min_confidence: float = 0.5) -> list[dict[str, Any]]:
    try:
        result = collect_enrich(path, min_confidence=min_confidence)
    except Exception as exc:
        output.warning(f"enrich-toc failed for {path}: {message(exc)}")
        return []
    entries = result.get("entries") or []
    if not isinstance(entries, list):
        output.warning(f"enrich-toc returned no entry list for {path}")
        return []
    return entries


def _count_entries(entries: list[dict[str, Any]]) -> int:
    total = 0
    for entry in entries:
        total += 1 + _count_entries(entry.get("children") or [])
    return total


def _link_record_dict(link: Any) -> dict[str, Any]:
    """Serialize one planned Link for storage in a finding."""
    rect = getattr(link, "rect", None)
    return {
        "source_page": int(link.source_page),
        "target_page": int(link.target_page),
        "kind": str(link.kind),
        "label": str(link.label),
        "text": str(link.text),
        "number": str(link.number),
        "number_end": link.number_end,
        "resolution": str(link.resolution),
        "rect": [float(value) for value in rect] if rect is not None else None,
        "anchor": getattr(link, "anchor", None),
    }


def _links_from_proposed(proposed: Any) -> list[Link] | None:
    """Rebuild planned Links stored in a finding, or None for legacy findings."""
    if not isinstance(proposed, dict):
        return None
    raw = proposed.get("links")
    if not isinstance(raw, list) or not raw:
        return None
    links: list[Link] = []
    for entry in raw:
        if not isinstance(entry, dict):
            return None
        rect_raw = entry.get("rect")
        rect: tuple[float, float, float, float] | None = None
        if rect_raw is not None and (
            not isinstance(rect_raw, (list, tuple)) or len(rect_raw) != 4
        ):
            return None
        try:
            if rect_raw is not None:
                rect = tuple(float(value) for value in rect_raw)  # type: ignore[assignment]
            links.append(
                Link(
                    source_page=int(entry["source_page"]),
                    target_page=int(entry["target_page"]),
                    kind=str(entry.get("kind") or "reference"),
                    label=str(entry.get("label") or ""),
                    text=str(entry.get("text") or ""),
                    number=str(entry.get("number") or ""),
                    number_end=entry.get("number_end"),
                    resolution=str(entry.get("resolution") or "planned"),
                    rect=rect,
                    anchor=entry.get("anchor"),
                )
            )
        except (KeyError, TypeError, ValueError):
            return None
    return links


def _toc_findings(book: BookRecord, policy: ReconcilePolicy) -> list[BookFinding]:
    pdf = _first_pdf(book)
    if pdf is None or pdf.encrypted or pdf.pages == 0:
        return []
    findings: list[BookFinding] = []
    signed_evidence = (
        ["PDF is digitally signed and a write needs --invalidate-signatures"]
        if pdf.signed
        else []
    )
    toc = book.toc
    if toc is None and pdf.pages > 1:
        entries = (
            _proposed_toc(Path(pdf.path)) if _live_pdf_matches_snapshot(pdf) else []
        )
        if entries:
            findings.append(
                _finding(
                    book,
                    "toc",
                    "apply_toc",
                    {"entries": 0, "sha256": pdf.sha256},
                    {"entries": entries, "count": _count_entries(entries)},
                    0.7,
                    [
                        "no outline",
                        f"{pdf.pages} pages",
                        f"{_count_entries(entries)} proposed entries",
                        *signed_evidence,
                    ],
                )
            )
    elif toc is not None and (
        toc.coverage < policy.toc_min_coverage or toc.entries < policy.toc_min_entries
    ):
        entries = (
            _proposed_toc(Path(pdf.path)) if _live_pdf_matches_snapshot(pdf) else []
        )
        if entries:
            current_entries = _read_pdf(Path(pdf.path))[2]
            if _toc_matches(entries, current_entries):
                output.info(
                    f"Skipping ToC finding for book {book.id}: "
                    "the proposed outline matches the current outline."
                )
                entries = []
            else:
                flat = _flatten_toc(entries)
                proposed_unique = {
                    page for page, _depth in flat if isinstance(page, int) and page > 0
                }
                proposed_count = len(flat)
                strict_improvement = len(proposed_unique) > toc.unique_targets or (
                    len(proposed_unique) == toc.unique_targets
                    and proposed_count > toc.entries
                )
                if not strict_improvement:
                    output.info(
                        f"Skipping ToC finding for book {book.id}: "
                        "the proposed outline is not a strict improvement "
                        f"({proposed_count} entries, {len(proposed_unique)} unique "
                        f"targets against {toc.entries} entries, "
                        f"{toc.unique_targets} unique targets)."
                    )
                    entries = []
        if entries:
            findings.append(
                _finding(
                    book,
                    "toc",
                    "apply_toc",
                    {
                        "entries": toc.entries,
                        "coverage": round(toc.coverage, 3),
                        "sha256": pdf.sha256,
                    },
                    {"entries": entries, "count": _count_entries(entries)},
                    0.5,
                    [
                        f"{toc.entries} outline entries",
                        f"coverage {toc.coverage:.2f}",
                        f"{_count_entries(entries)} proposed entries",
                        *signed_evidence,
                    ],
                )
            )
    if toc is not None and toc.unique_targets > 0:
        # Default link planning is snapshot-only: store the outline target
        # count and pages captured during scan. Full text link detection is
        # expensive, so it runs in plan only when policy.plan_links is set,
        # and then the exact resolved links are stored for apply.
        proposed_links: dict[str, Any] = {
            "action": "link cross references",
            "count": toc.unique_targets,
            "targets": list(toc.targets),
        }
        evidence = [f"{toc.unique_targets} outline targets", *signed_evidence]
        if policy.plan_links:
            if not _live_pdf_matches_snapshot(pdf):
                return findings
            try:
                _report, planned = plan_links(Path(pdf.path))
            except Exception as exc:
                output.warning(
                    f"link planning failed for book {book.id}: {message(exc)}"
                )
                return findings
            if not planned:
                return findings
            records = [_link_record_dict(link) for link in planned]
            proposed_links = {
                "action": "link cross references",
                "count": len(records),
                "targets": sorted({int(item["target_page"]) for item in records}),
                "links": records,
            }
            evidence = [
                f"{len(records)} planned links",
                f"{len(proposed_links['targets'])} outline targets",
                *signed_evidence,
            ]
        findings.append(
            _finding(
                book,
                "toc",
                "link_refs",
                {"unique_targets": toc.unique_targets, "sha256": pdf.sha256},
                proposed_links,
                0.4,
                evidence,
            )
        )
    return findings


def _duplicate_hashes(books: list[BookRecord]) -> dict[str, set[int]]:
    owners: dict[str, set[int]] = {}
    for book in books:
        for record in book.formats:
            if record.sha256:
                owners.setdefault(record.sha256, set()).add(book.id)
    return {sha: ids for sha, ids in owners.items() if len(ids) > 1}


def _integrity_findings(
    book: BookRecord, duplicates: dict[str, set[int]]
) -> list[BookFinding]:
    findings: list[BookFinding] = []
    for record in book.formats:
        path = Path(record.path)
        if not path.is_file():
            findings.append(
                _finding(
                    book,
                    "integrity",
                    "flag_missing",
                    {"format": record.format},
                    {"expected": record.path},
                    1.0,
                    [f"{record.format} file is missing", record.path],
                )
            )
            continue
        if record.sha256 in duplicates:
            findings.append(
                _finding(
                    book,
                    "integrity",
                    "flag_duplicate",
                    {
                        "format": record.format,
                        "sha256": record.sha256,
                        "path": record.path,
                    },
                    {"books": sorted(duplicates[record.sha256])},
                    1.0,
                    [
                        f"{record.format} sha256 shared by books "
                        f"{sorted(duplicates[record.sha256])}"
                    ],
                )
            )
        if record.encrypted or (record.format == "PDF" and record.pages == 0):
            findings.append(
                _finding(
                    book,
                    "integrity",
                    "flag_unreadable",
                    {"format": record.format, "path": record.path},
                    {
                        "encrypted": record.encrypted,
                        "pages": record.pages,
                    },
                    1.0,
                    [
                        "encrypted PDF"
                        if record.encrypted
                        else f"corrupt PDF: {record.read_error}"
                        if record.read_error
                        else "zero-page PDF",
                        record.path,
                    ],
                )
            )
    return findings


def plan_findings(
    snapshot: LibrarySnapshot,
    policy: ReconcilePolicy | None = None,
    *,
    cover_dir: Path | None = None,
    fetch_covers: bool = False,
) -> Manifest:
    """Turn a snapshot into a manifest of findings, pinned to its hash."""
    policy = policy or ReconcilePolicy()
    # Resolve the cover directory so a manifest stores absolute staged paths
    # and apply works from any working directory.
    covers = (cover_dir or Path("library-covers")).resolve()
    duplicates = _duplicate_hashes(snapshot.books) if policy.duplicate_check else {}
    findings: list[BookFinding] = []
    filtered = 0
    for book in snapshot.books:
        candidates = [
            *_metadata_findings(book, policy),
            *_cover_findings(book, policy, covers, fetch_covers),
            *_toc_findings(book, policy),
            *_integrity_findings(book, duplicates),
        ]
        for finding in candidates:
            if finding.confidence < policy.min_confidence:
                filtered += 1
            else:
                findings.append(finding)
    by_action = {name: 0 for name in ACTION_NAMES}
    by_dimension = {name: 0 for name in DIMENSION_NAMES}
    for finding in findings:
        by_action[finding.action] = by_action.get(finding.action, 0) + 1
        by_dimension[finding.dimension] = by_dimension.get(finding.dimension, 0) + 1
    run = f"lib-{datetime.now(UTC):%Y%m%dT%H%M%S}-{secrets.token_hex(2)}"
    return Manifest(
        run=run,
        library=snapshot.root,
        snapshot_hash=snapshot_hash(snapshot),
        calibre_version=snapshot.calibre_version,
        calpdf_version=getattr(snapshot, "calpdf_version", None) or _calpdf_version(),
        policy=policy,
        findings=findings,
        summary=ManifestSummary(
            # Every scanned book counts, including books with no findings.
            books=len(snapshot.books),
            findings=len(findings),
            filtered=filtered,
            by_action=by_action,
            by_dimension=by_dimension,
        ),
    )


def _normalized(value: Any) -> Any:
    if isinstance(value, str):
        return re.sub(r"\s+", " ", value).strip().casefold()
    if isinstance(value, list):
        return sorted(_normalized(item) for item in value)
    if isinstance(value, dict):
        return {key: _normalized(item) for key, item in sorted(value.items())}
    return value


def _toc_matches(entries: list[dict[str, Any]], written: list[dict[str, Any]]) -> bool:
    def key(items: list[dict[str, Any]]) -> list[tuple[Any, Any, list[Any]]]:
        return [
            (
                _normalized(entry.get("title") or ""),
                entry.get("page_number"),
                key(entry.get("children") or []),
            )
            for entry in items
        ]

    return key(entries) == key(written)
