"""Apply one finding with verification and result recording."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pikepdf
from PIL import Image

from apps.library.calibre import (
    _backup_file,
    _backup_metadata_db,
    _calibre_processes,
    _calibredb,
    _require_service_released,
    _restart_service,
    _scratch_root,
    _Service,
    _verified_backup,
)
from apps.library.planning import (
    _first_pdf,
    _links_from_proposed,
    _normalized,
    _toc_matches,
)
from apps.library.records import (
    LIBRARY_ROOT,
    PDF_MUTATING_ACTIONS,
    ApplyResult,
    BookFinding,
    BookRecord,
    LibraryError,
    LibrarySnapshot,
    Manifest,
    _hash_json,
    _sha256_file,
    save_manifest,
)
from apps.library.snapshot import (
    _open_metadata_db,
    _read_book,
    scan_library,
    snapshot_hash,
)
from calpdf import output
from calpdf.common import atomic_replace, lock_file_for, message
from calpdf.linkrefs import plan_links, signature_names, write_links
from calpdf.toc import read_toc_from_pdf, write_toc_result


def _read_book_by_id(root: Path, book_id: int) -> BookRecord:
    connection, _path = _open_metadata_db(root)
    try:
        row = connection.execute(
            "SELECT b.id, b.title, b.path, b.series_index, s.name AS series_name"
            " FROM books b"
            " LEFT JOIN books_series_link bsl ON bsl.book = b.id"
            " LEFT JOIN series s ON s.id = bsl.series"
            " WHERE b.id = ?",
            (book_id,),
        ).fetchone()
        if row is None:
            raise LibraryError(
                "LIBRARY_MANIFEST_STALE",
                f"book {book_id} is no longer in the library",
                {"book_id": book_id},
            )
        return _read_book(connection, root, row, None)
    finally:
        connection.close()


def _matches(proposed: dict[str, Any], book: BookRecord) -> bool:
    fields = book.metadata()
    return all(
        _normalized(fields.get(key)) == _normalized(value)
        for key, value in proposed.items()
    )


def _current_state(book: BookRecord, action: str) -> dict[str, Any]:
    """The book state that a finding's ``current`` value pins, by action."""
    pdf = _first_pdf(book)
    toc = book.toc
    if action == "set_metadata":
        return book.metadata()
    if action == "replace_cover":
        cover = book.cover
        return {
            "cover": None if cover is None else cover.path,
            "sha256": None if cover is None else cover.sha256,
        }
    if action in {"apply_toc", "link_refs"}:
        return {
            "sha256": pdf.sha256 if pdf is not None else None,
            "entries": toc.entries if toc is not None else 0,
            "unique_targets": toc.unique_targets if toc is not None else 0,
            "coverage": round(toc.coverage, 3) if toc is not None else 0.0,
        }
    return {}


def _require_current(finding: BookFinding, book: BookRecord) -> None:
    """Refuse when the book or file no longer matches the planned current."""
    current = finding.current
    if not isinstance(current, dict):
        return
    state = _current_state(book, finding.action)
    changed = {key: value for key, value in current.items() if state.get(key) != value}
    if changed:
        raise LibraryError(
            "LIBRARY_MANIFEST_STALE",
            f"book {finding.book_id} changed since {finding.id} was planned: {changed}",
            {"book_id": finding.book_id, "expected": current, "current": state},
        )


def _replace_with(
    source: Path, target: Path, expected: os.stat_result | None = None
) -> None:
    """Replace *target* atomically with *source*, even across filesystems.

    The temporary file sits in the target directory, so the rename never
    crosses a mount. Pass the *expected* stat taken before staging, so a
    concurrent change during the long write aborts with the target untouched.
    """
    if expected is None:
        expected = target.stat()

    def writer(temporary: Path) -> None:
        with source.open("rb") as src, temporary.open("wb") as dst:
            shutil.copyfileobj(src, dst)

    atomic_replace(target, writer, expected_stat=expected)


def _apply_metadata(
    finding: BookFinding,
    root: Path,
    backup_dir: Path,
    *,
    book: BookRecord | None = None,
) -> tuple[str | None, bool]:
    book = book if book is not None else _read_book_by_id(root, finding.book_id)
    _require_current(finding, book)
    proposed = dict(finding.proposed or {})
    if "identifiers" in proposed:
        merged = {**book.identifiers, **proposed["identifiers"]}
        proposed["identifiers"] = merged
    # calibredb parses --field values as key:value and identifiers as a
    # comma list, so a comma or colon in a key or value would corrupt the
    # write. Refuse before invoking calibredb.
    for key, value in proposed.items():
        if "," in str(key) or ":" in str(key):
            raise LibraryError(
                "LIBRARY_CHECK_FAILED",
                f"calibredb field name {key!r} contains a comma or colon.",
                {"field": str(key)},
            )
        values: list[Any] = []
        if isinstance(value, dict):
            for id_name, id_value in value.items():
                values.extend([id_name, id_value])
        elif isinstance(value, list):
            values.extend(value)
        else:
            values.append(value)
        for item in values:
            if isinstance(item, str) and ("," in item or ":" in item):
                raise LibraryError(
                    "LIBRARY_CHECK_FAILED",
                    f"calibredb field {key!r} value {item!r} contains a "
                    "comma or colon.",
                    {"field": str(key), "value": item},
                )
    args = ["set_metadata", str(finding.book_id), "--library-path", str(root)]
    for key, value in proposed.items():
        if key == "authors" and isinstance(value, list):
            value = " & ".join(value)
        elif key == "identifiers" and isinstance(value, dict):
            value = ",".join(f"{name}:{item}" for name, item in sorted(value.items()))
        args.extend(["--field", f"{key}:{value}"])
    _calibredb(*args)
    updated = _read_book_by_id(root, finding.book_id)
    return updated.record_hash, _matches(proposed, updated)


def _apply_cover(
    finding: BookFinding,
    root: Path,
    backup_dir: Path,
    *,
    book: BookRecord | None = None,
) -> tuple[str | None, bool]:
    book = book if book is not None else _read_book_by_id(root, finding.book_id)
    _require_current(finding, book)
    proposed = dict(finding.proposed or {})
    candidate = Path(str(proposed.get("path", "")))
    if not candidate.is_file():
        raise LibraryError(
            "LIBRARY_VERIFY_FAILED", f"staged cover {candidate} is missing"
        )
    if proposed.get("sha256") and _sha256_file(candidate) != proposed["sha256"]:
        raise LibraryError(
            "LIBRARY_VERIFY_FAILED",
            f"staged cover {candidate} does not match the reviewed hash",
        )
    if book.cover is not None and book.cover.path:
        _backup_file(Path(book.cover.path), backup_dir)
    _calibredb(
        "set_metadata",
        str(finding.book_id),
        "--library-path",
        str(root),
        "--field",
        f"cover:{candidate}",
    )
    updated = _read_book_by_id(root, finding.book_id)
    cover = updated.cover
    verified = False
    if cover is not None and cover.sha256:
        # Calibre stores the cover as a re-encoded JPEG, so the staged PNG
        # hash cannot match. Accept the write when the decoded pictures
        # match, not when only the dimensions do.
        verified = cover.sha256 == proposed.get("sha256")
        if not verified and cover.path:
            verified = _images_match(candidate, Path(cover.path))
    return updated.record_hash, verified


def _images_match(candidate: Path, stored: Path) -> bool:
    """True when two decoded images show the same picture.

    Aspect ratios must agree within two percent. Pixel content is compared
    on 32x32 thumbnails with a mean absolute difference of at most 12 per
    channel, which absorbs JPEG re-encoding but not a different picture.
    """
    try:
        with (
            Image.open(candidate) as candidate_image,
            Image.open(stored) as stored_image,
        ):
            left = candidate_image.convert("RGB")
            right = stored_image.convert("RGB")
            if 0 in left.size or 0 in right.size:
                return False
            left_ratio = left.size[0] / left.size[1]
            right_ratio = right.size[0] / right.size[1]
            if abs(left_ratio - right_ratio) / left_ratio > 0.02:
                return False
            left_small = left.resize((32, 32))
            right_small = right.resize((32, 32))
            left_pixels = list(left_small.getdata())
            right_pixels = list(right_small.getdata())
    except (OSError, ValueError):
        return False
    total = 0
    for left_pixel, right_pixel in zip(left_pixels, right_pixels, strict=True):
        total += sum(abs(a - b) for a, b in zip(left_pixel, right_pixel, strict=True))
    return total / (len(left_pixels) * 3) <= 12


def _apply_toc(
    finding: BookFinding,
    root: Path,
    backup_dir: Path,
    work_dir: Path,
    *,
    invalidate_signatures: bool = False,
    book: BookRecord | None = None,
) -> tuple[str | None, bool, bool]:
    book = book if book is not None else _read_book_by_id(root, finding.book_id)
    _require_current(finding, book)
    pdf = _first_pdf(book)
    if pdf is None or pdf.encrypted:
        return None, False, False
    source = Path(pdf.path)
    with pikepdf.open(source) as document:
        was_signed = bool(signature_names(document))
    entries = list((finding.proposed or {}).get("entries") or [])
    expected = source.stat()
    staged = work_dir / f"{finding.book_id}-{source.stem}-toc.pdf"
    work_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, staged)
    replaced = False
    try:
        write_toc_result(
            staged,
            entries,
            overwrite=True,
            invalidate_signatures=invalidate_signatures,
        )
        with pikepdf.open(staged) as document:
            written = read_toc_from_pdf(document)
        if not _toc_matches(entries, written):
            return None, False, False
        if was_signed and invalidate_signatures:
            _verified_backup(source, backup_dir)
        else:
            _backup_file(source, backup_dir)
        _replace_with(staged, source, expected)
        replaced = True
    finally:
        staged.unlink(missing_ok=True)
        Path(f"{staged}.bak").unlink(missing_ok=True)
    updated = _read_book_by_id(root, finding.book_id)
    with pikepdf.open(source) as document:
        final = read_toc_from_pdf(document)
    return updated.record_hash, _toc_matches(entries, final), was_signed and replaced


def _link_annotation_count(path: Path) -> int:
    with pikepdf.open(path) as pdf:
        count = 0
        for page in pdf.pages:
            annotations = page.obj.get("/Annots")
            if annotations is None:
                continue
            for annotation in annotations:
                if (
                    isinstance(annotation, pikepdf.Dictionary)
                    and str(annotation.get("/Subtype", "")) == "/Link"
                ):
                    count += 1
        return count


def _link_keys(path: Path) -> Counter[tuple[int, int | None]]:
    """Count link annotations by (source page, target page), 1-based."""
    keys: Counter[tuple[int, int | None]] = Counter()
    with pikepdf.open(path) as pdf:
        pages = {page.obj.objgen: index + 1 for index, page in enumerate(pdf.pages)}
        for index, page in enumerate(pdf.pages, start=1):
            annotations = page.obj.get("/Annots")
            if annotations is None:
                continue
            for annotation in annotations:
                if (
                    not isinstance(annotation, pikepdf.Dictionary)
                    or str(annotation.get("/Subtype", "")) != "/Link"
                ):
                    continue
                target: int | None = None
                dest = annotation.get("/Dest")
                if isinstance(dest, pikepdf.Array) and len(dest) > 0:
                    first = dest[0]
                    if isinstance(first, int):
                        target = first + 1
                    else:
                        objgen = getattr(first, "objgen", None)
                        target = (
                            pages.get(objgen) if isinstance(objgen, tuple) else None
                        )
                keys[(index, target)] += 1
    return keys


def _planned_link_keys(links: list[Any]) -> Counter[tuple[int, int | None]]:
    """Count planned links as (source page, target page), writer semantics."""
    keys: Counter[tuple[int, int | None]] = Counter()
    for link in links:
        if getattr(link, "rect", None) is None:
            continue
        source = getattr(link, "source_page", None)
        target = getattr(link, "target_page", None)
        if isinstance(source, int) and isinstance(target, int):
            keys[(source, target)] += 1
    return keys


def _apply_links(
    finding: BookFinding,
    root: Path,
    backup_dir: Path,
    work_dir: Path,
    *,
    invalidate_signatures: bool = False,
    book: BookRecord | None = None,
) -> tuple[str | None, bool, bool]:
    book = book if book is not None else _read_book_by_id(root, finding.book_id)
    _require_current(finding, book)
    pdf = _first_pdf(book)
    if pdf is None or pdf.encrypted:
        return None, False, False
    source = Path(pdf.path)
    with pikepdf.open(source) as document:
        was_signed = bool(signature_names(document))
    expected = source.stat()
    # Apply exactly the links stored by an opt-in plan when present. Older
    # findings without stored links fall back to planning at apply time.
    stored_links = _links_from_proposed(finding.proposed)
    if stored_links is not None:
        links = stored_links
    else:
        _report, links = plan_links(source)
    if not links:
        raise LibraryError(
            "LIBRARY_VERIFY_FAILED",
            f"no cross-reference links were planned for book {finding.book_id}",
        )
    before = _link_annotation_count(source)
    work_dir.mkdir(parents=True, exist_ok=True)
    staged = work_dir / f"{finding.book_id}-{source.stem}-links.pdf"
    replaced = False
    try:
        _output, _backup, written = write_links(
            source,
            links,
            staged,
            False,
            overwrite=True,
            invalidate_signatures=invalidate_signatures,
        )
        planned_keys = _planned_link_keys(links)
        if written == 0:
            # Every planned link is already present, so no write is required.
            # Claim that only when the annotations already in the file match
            # the plan.
            updated = _read_book_by_id(root, finding.book_id)
            verified = bool(planned_keys) and planned_keys <= _link_keys(source)
            return updated.record_hash, verified, False
        if _link_annotation_count(staged) != before + written:
            return None, False, False
        if was_signed and invalidate_signatures:
            _verified_backup(source, backup_dir)
        else:
            _backup_file(source, backup_dir)
        _replace_with(staged, source, expected)
        replaced = True
    finally:
        staged.unlink(missing_ok=True)
    updated = _read_book_by_id(root, finding.book_id)
    verified = bool(planned_keys) and planned_keys <= _link_keys(source)
    return updated.record_hash, verified, was_signed and replaced


def _sqldiff(before: Path, after: Path) -> str | None:
    try:
        result = subprocess.run(
            ["sqldiff", str(before), str(after)],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired as exc:
        output.warning(f"sqldiff timed out after 120 seconds: {message(exc)}")
        return None
    except OSError as exc:
        output.warning(f"sqldiff could not run: {message(exc)}")
        return None
    stdout = getattr(result, "stdout", "") or ""
    returncode = getattr(result, "returncode", 0)
    if returncode != 0:
        stderr = (getattr(result, "stderr", "") or "").strip()
        output.warning(
            f"sqldiff failed with exit {returncode}: {stderr or 'no stderr'}"
        )
    return stdout.strip() or None


def _error_text(exc: BaseException) -> str:
    """Keep a LIBRARY_* code in the result's error string."""
    code = getattr(exc, "code", None)
    text = message(exc)
    if isinstance(code, str) and code not in text:
        return f"{code}: {text}"
    return text


def _flag_error(finding: BookFinding) -> str:
    codes = {
        "flag_missing": "LIBRARY_FORMAT_MISSING",
        "flag_duplicate": "LIBRARY_DUPLICATE",
        "flag_unreadable": "LIBRARY_CHECK_FAILED",
    }
    code = codes.get(finding.action, "LIBRARY_CHECK_FAILED")
    return f"{code}: {finding.action} is an integrity report and cannot be applied"


@dataclass
class _ApplySession:
    """One bulk apply run, carrying the snapshot pin between findings.

    The pin starts from a single full scan. After a verified write it moves
    by replacing one book record hash and re-hashing ``metadata.db``, so a
    bulk run scans the library once instead of once per finding. Per-book
    current checks still run for every finding.
    """

    root: Path
    db_sha256: str
    record_hashes: dict[int, str]
    lock_held: bool = False
    batch_preflight_done: bool = False
    batch_before_db: Path | None = None
    batch_backup_dir: Path | None = None
    batch_service: _Service | None = None
    pdf_mutated_books: set[int] = field(default_factory=set)

    @classmethod
    def from_snapshot(
        cls, snapshot: LibrarySnapshot, *, lock_held: bool = False
    ) -> _ApplySession:
        return cls(
            root=Path(snapshot.root),
            db_sha256=snapshot.metadata_db.sha256,
            record_hashes={book.id: book.record_hash for book in snapshot.books},
            lock_held=lock_held,
        )

    def pin(self) -> str:
        parts = [self.db_sha256]
        parts.extend(
            self.record_hashes[book_id] for book_id in sorted(self.record_hashes)
        )
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()

    def repin(self, book_id: int, record_hash: str) -> None:
        self.record_hashes[book_id] = record_hash
        self.db_sha256 = _sha256_file(self.root / "metadata.db")


def _verify_session_before_write(
    session: _ApplySession, library_root: Path, book: BookRecord
) -> None:
    """Refuse when the live database or target book diverged from the session.

    The session pin only moves through a verified write in this run, so any
    external change between findings is a stale manifest rather than a new
    pin to adopt silently.
    """
    live_db_sha = _sha256_file(library_root / "metadata.db")
    if live_db_sha != session.db_sha256:
        raise LibraryError(
            "LIBRARY_MANIFEST_STALE",
            "the metadata database changed outside this apply run: "
            f"expected db hash {session.db_sha256}, found {live_db_sha}",
            {
                "book_id": book.id,
                "expected_db_sha256": session.db_sha256,
                "current_db_sha256": live_db_sha,
            },
        )
    expected_record = session.record_hashes.get(book.id)
    if expected_record is not None and book.record_hash != expected_record:
        raise LibraryError(
            "LIBRARY_MANIFEST_STALE",
            f"book {book.id} changed outside this apply run: "
            f"expected record hash {expected_record}, found {book.record_hash}",
            {
                "book_id": book.id,
                "expected_record_hash": expected_record,
                "current_record_hash": book.record_hash,
            },
        )


def _require_manifest_current(
    manifest: Manifest, library_root: Path, session: _ApplySession | None
) -> None:
    """Refuse when the library no longer matches the manifest pin."""
    fresh = (
        session.pin()
        if session is not None
        else snapshot_hash(scan_library(library_root))
    )
    if fresh != manifest.snapshot_hash:
        raise LibraryError(
            "LIBRARY_MANIFEST_STALE",
            "the library changed since the manifest was planned: "
            f"{manifest.snapshot_hash} != {fresh}",
            {"manifest": manifest.snapshot_hash, "current": fresh},
        )


def _finish_finding(
    finding: BookFinding,
    result: ApplyResult,
    manifest: Manifest | None,
    manifest_path: Path | None,
    library_root: Path,
    session: _ApplySession | None = None,
    *,
    lock_held: bool = False,
) -> None:
    """Record the outcome, update the finding and re-pin a written manifest.

    Manifest and audit writes happen only while the caller holds the
    library lock. On a re-pin failure the old pin is kept and a structured
    warning records why the next finding will refuse.
    """
    if result.dry_run:
        return
    if result.verified and result.error is None:
        finding.status = "applied"
        finding.reason = None
    else:
        finding.status = "failed"
        finding.reason = result.error
    writes_allowed = lock_held or (session is not None and session.lock_held)
    if manifest_path is not None and not writes_allowed:
        output.warning(
            "LIBRARY_DB_LOCKED: skipping manifest and audit writes for "
            f"{finding.id} because the library lock is not held."
        )
        return
    if manifest_path is not None:
        _append_result(manifest_path, result)
    if manifest is not None and result.verified and result.error is None:
        # The write was ours, so the manifest pin moves with the library.
        # Without this, the second finding of a bulk run sees a stale hash.
        # If the library cannot be re-read, keep the old pin so the next
        # finding refuses instead of guessing.
        try:
            if session is not None and result.after_hash is not None:
                session.repin(finding.book_id, result.after_hash)
                manifest.snapshot_hash = session.pin()
            else:
                manifest.snapshot_hash = snapshot_hash(scan_library(library_root))
        except Exception as exc:
            output.warning(
                "LIBRARY_MANIFEST_STALE: could not re-pin the manifest after "
                f"{finding.id} for book {finding.book_id}. Keeping the previous "
                f"pin so the next finding refuses. Detail: {message(exc)}"
            )
    if manifest is not None and manifest_path is not None:
        save_manifest(manifest, manifest_path)


def apply_finding(
    finding: BookFinding,
    *,
    dry_run: bool = True,
    manifest: Manifest | None = None,
    manifest_path: Path | None = None,
    manage_service: bool = False,
    root: Path | None = None,
    session: _ApplySession | None = None,
    invalidate_signatures: bool = False,
) -> ApplyResult:
    """Apply one finding through the librarian write protocol.

    Preconditions for a non-dry run are a manifest and a manifest path, a
    manifest pin that still matches under the library lock, and for a
    session the live database hash and target record hash. Manifest and
    audit writes happen only under the lock. Stopping calibre-server needs
    an interactive stdin terminal and explicit consent.

    Skipped checks are explicit. A dry run takes no lock, stops no service
    and does not invoke calibredb. It runs read-only preflight for the
    manifest pin, the per-book current state, a staged cover hash, a signed
    or encrypted PDF, and calibredb availability as a warning only. A
    direct non-batch run stops the service, runs check_library when
    calibredb is available, and backs up the database per finding. A ToC
    or link write without calibredb warns that check_library was skipped.
    A batch run with preflight done skips those per-finding steps because
    apply_command already did them once for the whole run. Flag actions
    are integrity reports and never write.

    Only one PDF-mutating finding per book is applied per session or batch
    pass. Further PDF writes for the same book need a re-plan.
    """
    library_root = (
        root
        if root is not None
        else (Path(manifest.library) if manifest is not None else Path(LIBRARY_ROOT))
    )
    result = ApplyResult(
        finding=finding.id,
        book_id=finding.book_id,
        action=finding.action,
        dry_run=dry_run,
        backup=None,
        before_hash=_hash_json(finding.current),
        after_hash=None,
        verified=False,
    )
    if not dry_run and (manifest is None or manifest_path is None):
        raise LibraryError(
            "LIBRARY_INVALID_ARGS",
            "Non-dry apply requires a manifest and a manifest path "
            "so the pin and audit trail are recorded.",
            {
                "finding": finding.id,
                "manifest": manifest is not None,
                "manifest_path": manifest_path is not None,
            },
        )
    if finding.action.startswith("flag_"):
        result.error = _flag_error(finding)
        if dry_run:
            _finish_finding(
                finding,
                result,
                manifest,
                manifest_path,
                library_root,
                session=session,
                lock_held=False,
            )
            return result
        flag_lock = (
            None
            if session is not None and session.lock_held
            else _lock_file(library_root)
        )
        try:
            _finish_finding(
                finding,
                result,
                manifest,
                manifest_path,
                library_root,
                session=session,
                lock_held=True,
            )
        finally:
            if flag_lock is not None:
                flag_lock.close()
        return result
    if dry_run:
        # Read-only preflight. No lock, no service stop and no calibredb
        # invocation happen in a dry run.
        if manifest is not None:
            _require_manifest_current(manifest, library_root, session)
        try:
            processes = _calibre_processes()
        except Exception:
            processes = []
        if processes:
            output.warning(
                "Dry run: Calibre is running. It will not be stopped "
                "and no consent prompt is shown."
            )
        try:
            book = _read_book_by_id(library_root, finding.book_id)
            if session is not None:
                _verify_session_before_write(session, library_root, book)
            _require_current(finding, book)
            if finding.action == "replace_cover":
                proposed_cover = finding.proposed or {}
                candidate = Path(str(proposed_cover.get("path", "")))
                if not candidate.is_file():
                    raise LibraryError(
                        "LIBRARY_VERIFY_FAILED",
                        f"staged cover {candidate} is missing",
                    )
                if proposed_cover.get("sha256") and (
                    _sha256_file(candidate) != proposed_cover["sha256"]
                ):
                    raise LibraryError(
                        "LIBRARY_VERIFY_FAILED",
                        f"staged cover {candidate} does not match the reviewed hash",
                    )
            if finding.action in PDF_MUTATING_ACTIONS:
                pdf = _first_pdf(book)
                if pdf is None or pdf.encrypted:
                    raise LibraryError(
                        "LIBRARY_CHECK_FAILED",
                        f"book {finding.book_id} has no readable PDF for "
                        f"{finding.action}",
                    )
                if pdf.signed and not invalidate_signatures:
                    raise LibraryError(
                        "LIBRARY_CHECK_FAILED",
                        f"book {finding.book_id} PDF is digitally signed. "
                        "A write needs --invalidate-signatures with an "
                        "explicit find-* finding ID.",
                    )
                if pdf.signed and invalidate_signatures:
                    output.warning(
                        "Dry run: a non-dry run would irreversibly "
                        "invalidate the signature of book "
                        f"{finding.book_id}. A hash-verified backup copy "
                        "of the signed file is checked before replacement."
                    )
            if finding.action in {"set_metadata", "replace_cover"} and (
                not shutil.which("calibredb")
            ):
                output.warning(
                    "Dry run: calibredb is not installed, so a non-dry "
                    "run would fail for this action."
                )
        except Exception as exc:
            result.error = _error_text(exc)
        return result
    lock = (
        None if session is not None and session.lock_held else _lock_file(library_root)
    )
    batch = session is not None and session.batch_preflight_done
    service: _Service | None = None if batch else _Service()
    restart_attempted = False
    try:
        if manifest is not None:
            _require_manifest_current(manifest, library_root, session)
        if (
            session is not None
            and finding.action in PDF_MUTATING_ACTIONS
            and finding.book_id in session.pdf_mutated_books
        ):
            result.error = (
                "LIBRARY_MANIFEST_STALE: a PDF-mutating finding for "
                f"book {finding.book_id} was already applied in this pass. "
                f"Re-plan before applying {finding.id}."
            )
            _finish_finding(
                finding,
                result,
                manifest,
                manifest_path,
                library_root,
                session=session,
                lock_held=True,
            )
            return result
        try:
            pre_book = _read_book_by_id(library_root, finding.book_id)
        except Exception as exc:
            result.error = _error_text(exc)
            _finish_finding(
                finding,
                result,
                manifest,
                manifest_path,
                library_root,
                session=session,
                lock_held=True,
            )
            return result
        if session is not None:
            _verify_session_before_write(session, library_root, pre_book)
        if not batch:
            assert service is not None
            try:
                _require_service_released(manage_service, service)
            except BaseException:
                restart_attempted = True
                _restart_service(service)
                raise
            # check_library requires calibredb. A ToC or link write can
            # proceed without it.
            if shutil.which("calibredb") or finding.action in {
                "set_metadata",
                "replace_cover",
            }:
                _calibredb("check_library", "--library-path", str(library_root))
            else:
                output.warning(
                    "calibredb is not installed, so check_library was skipped. "
                    "The ToC or link staging write can still proceed."
                )
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        backup_dir = (
            _scratch_root()
            / f"library-{stamp}-{secrets.token_hex(4)}-{finding.id}"
            / str(finding.book_id)
        )
        result.backup = str(backup_dir)
        work_dir = backup_dir / "work"
        try:
            backup_dir.mkdir(parents=True, exist_ok=True)
            if batch and session is not None and session.batch_before_db is not None:
                before_db = session.batch_before_db
            else:
                try:
                    before_db = _backup_metadata_db(library_root, backup_dir)
                except LibraryError:
                    raise
                except (sqlite3.Error, OSError) as exc:
                    raise LibraryError(
                        "LIBRARY_CHECK_FAILED",
                        f"metadata backup failed: {message(exc)}",
                        {"backup": str(backup_dir)},
                    ) from exc
            result.before_hash = pre_book.record_hash
            signature_invalidated = False
            if finding.action == "set_metadata":
                after_hash, verified = _apply_metadata(
                    finding, library_root, backup_dir, book=pre_book
                )
            elif finding.action == "replace_cover":
                after_hash, verified = _apply_cover(
                    finding, library_root, backup_dir, book=pre_book
                )
            elif finding.action == "apply_toc":
                after_hash, verified, signature_invalidated = _apply_toc(
                    finding,
                    library_root,
                    backup_dir,
                    work_dir,
                    invalidate_signatures=invalidate_signatures,
                    book=pre_book,
                )
            elif finding.action == "link_refs":
                after_hash, verified, signature_invalidated = _apply_links(
                    finding,
                    library_root,
                    backup_dir,
                    work_dir,
                    invalidate_signatures=invalidate_signatures,
                    book=pre_book,
                )
            else:
                raise LibraryError(
                    "LIBRARY_INVALID_INPUT", f"unknown action {finding.action}"
                )
        except Exception as exc:
            result.error = _error_text(exc)
            result.after_hash = None
        else:
            result.after_hash = after_hash
            result.verified = verified
            result.signature_invalidated = signature_invalidated
            result.db_diff = _sqldiff(before_db, library_root / "metadata.db")
            if not verified:
                result.error = (
                    "LIBRARY_VERIFY_FAILED: the record after apply does not match "
                    f"the proposal. Backup: {result.backup}"
                )
            elif session is not None and finding.action in PDF_MUTATING_ACTIONS:
                session.pdf_mutated_books.add(finding.book_id)
        if service is not None and not restart_attempted:
            restart_attempted = True
            if not _restart_service(service):
                result.verified = False
                restart_error = (
                    "LIBRARY_CHECK_FAILED: calibre-server restart failed after apply."
                )
                result.error = (
                    f"{result.error}. {restart_error}"
                    if result.error
                    else restart_error
                )
        _finish_finding(
            finding,
            result,
            manifest,
            manifest_path,
            library_root,
            session=session,
            lock_held=True,
        )
        return result
    finally:
        if service is not None and not restart_attempted:
            try:
                _restart_service(service)
            except Exception as exc:
                output.warning(
                    f"LIBRARY_CHECK_FAILED: calibre-server restart failed: "
                    f"{message(exc)}"
                )
        if lock is not None:
            lock.close()


def _lock_file(target: Path) -> Any:
    """Take an exclusive lock, waiting for another run to finish.

    The lock file lives in the per-user runtime directory, keyed by the
    target path. Callers pass the library root, so runs serialize per
    library regardless of which manifest each run loaded.
    """
    path = lock_file_for(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
    except OSError:
        handle.close()
        raise
    return handle


def _append_result(manifest_path: Path, result: ApplyResult) -> None:
    path = manifest_path.parent / "applied.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(result.to_json(), ensure_ascii=False) + "\n")


def is_verified_result(result: ApplyResult) -> bool:
    """Check an ApplyResult for a verified, error-free write.

    This checks the recorded result only. It does not re-read the library
    or re-verify the book files.
    """
    return result.verified and result.error is None and result.after_hash is not None


verify_finding = is_verified_result
