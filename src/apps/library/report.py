"""Report rendering and the library Typer commands."""

from __future__ import annotations

import json
import secrets
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import typer

from apps.library.apply import (
    _ApplySession,
    _lock_file,
    _require_manifest_current,
    apply_finding,
    is_verified_result,
)
from apps.library.calibre import (
    _backup_metadata_db,
    _calibredb,
    _require_service_released,
    _restart_service,
    _scratch_root,
    _Service,
)
from apps.library.planning import (
    plan_findings,
)
from apps.library.records import (
    LIBRARY_ROOT,
    PDF_MUTATING_ACTIONS,
    REPORT_SCHEMA_VERSION,
    SCHEMA_VERSION,
    BookFinding,
    BookRecord,
    CoverRecord,
    DbRecord,
    FormatRecord,
    LibraryError,
    LibrarySnapshot,
    Manifest,
    ReconcilePolicy,
    TocRecord,
    _write_json,
    load_manifest,
    save_manifest,
    save_snapshot,
)
from apps.library.snapshot import (
    scan_library,
    snapshot_hash,
)
from calpdf import output
from calpdf.common import message


def report_rows(manifest: Manifest) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for finding in sorted(
        manifest.findings, key=lambda entry: (entry.book_id, entry.id)
    ):
        rows.append(
            {
                "book": finding.book_id,
                "dimension": finding.dimension,
                "action": finding.action,
                "confidence": f"{finding.confidence:.2f}",
                "status": finding.status,
                "current": json.dumps(finding.current, ensure_ascii=False),
                "proposed": json.dumps(finding.proposed, ensure_ascii=False),
                "evidence": "; ".join(finding.evidence),
            }
        )
    return rows


def _clip(value: str, width: int = 84) -> str:
    return value if len(value) <= width else value[: width - 3] + "..."


def render_report_table(manifest: Manifest) -> str:
    """Narrow terminal table grouped by book, sorted by book and finding id.

    Lines are clipped to the terminal width (capped at 100 columns so the
    table stays narrow on wide terminals). When any line was clipped, a
    truncation footer states how many lines were truncated.
    """
    terminal_width = shutil.get_terminal_size((100, 20)).columns
    width = max(40, min(terminal_width, 100))
    value_width = max(20, min(84, width - 16))
    truncated_values = 0

    def clip_value(text: str) -> str:
        nonlocal truncated_values
        if len(text) > value_width:
            truncated_values += 1
        return _clip(text, value_width)

    lines = [
        f"manifest {manifest.run}  library {manifest.library}",
        f"findings {manifest.summary.findings}  filtered {manifest.summary.filtered}"
        f"  books {manifest.summary.books}",
    ]
    current_book = None
    for finding in sorted(
        manifest.findings, key=lambda entry: (entry.book_id, entry.id)
    ):
        if finding.book_id != current_book:
            current_book = finding.book_id
            lines.append("")
            lines.append(f"book {current_book}")
        lines.append(
            f"  {finding.dimension:<9} {finding.action:<15}"
            f" {finding.confidence:.2f}  {finding.status}"
        )
        current_text = json.dumps(finding.current, ensure_ascii=False)
        proposed_text = json.dumps(finding.proposed, ensure_ascii=False)
        lines.append(f"    current:  {clip_value(current_text)}")
        lines.append(f"    proposed: {clip_value(proposed_text)}")
        if finding.evidence:
            lines.append(f"    evidence: {clip_value('; '.join(finding.evidence))}")
        if finding.reason:
            lines.append(f"    reason:   {finding.reason}")
    truncated = truncated_values + sum(1 for line in lines if len(line) > width)
    rendered = [_clip(line, width) for line in lines]
    if truncated:
        rendered.append(
            _clip(
                f"... truncated {truncated} line(s) to fit terminal width {width}",
                width,
            )
        )
    return "\n".join(rendered)


library_app = typer.Typer(
    help="Scan, plan, apply and report Calibre library reconciliation.",
    no_args_is_help=True,
)


ROOT_OPTION = typer.Option(LIBRARY_ROOT, "--root", help="Calibre library root.")


SNAPSHOT_OPTION = typer.Option(
    Path("library-snapshot.json"), "--snapshot", help="Snapshot JSON file."
)


MANIFEST_OPTION = typer.Option(
    Path("library-manifest.json"), "--manifest", help="Manifest JSON file."
)


@library_app.command("scan")
def scan_command(
    root: Path = ROOT_OPTION,
    out: Path = typer.Option(
        Path("library-snapshot.json"), "--out", help="Snapshot output file."
    ),
    formats: str = typer.Option(
        "",
        "--formats",
        help=(
            "Comma list such as PDF,EPUB. Output-only filtering: every "
            "stored format is still read and hashed for the record hash."
        ),
    ),
) -> None:
    """Read the library into a snapshot. Read-only."""
    selected = {part.strip().upper() for part in formats.split(",") if part.strip()}
    snapshot = scan_library(root, formats=selected or None)
    save_snapshot(snapshot, out)
    output.info(
        f"Scanned {len(snapshot.books)} books from {snapshot.root} "
        f"(hash {snapshot_hash(snapshot)[:12]})."
    )
    output.info(f"Wrote snapshot to '{out}'.")


@library_app.command("plan")
def plan_command(
    snapshot_path: Path = SNAPSHOT_OPTION,
    out: Path = typer.Option(
        Path("library-manifest.json"), "--out", help="Manifest output file."
    ),
    min_confidence: float = typer.Option(0.5, "--min-confidence"),
    fetch_covers: bool = typer.Option(
        False, "--fetch-covers", help="Fetch online cover candidates (network)."
    ),
    plan_links_flag: bool = typer.Option(
        False,
        "--plan-links",
        help=(
            "Run expensive text link detection during plan and store the "
            "exact links for apply. Default link findings store only "
            "outline counts and targets from the snapshot."
        ),
    ),
) -> None:
    """Turn a snapshot into a manifest.

    Planning reads the snapshot and the PDFs it names. Staging cover
    candidates writes into the cover directory beside the output manifest.
    With --fetch-covers, cover fetching also uses the network.
    """
    try:
        data = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise LibraryError(
            "LIBRARY_NOT_FOUND",
            f"cannot read snapshot {snapshot_path}: {exc}",
            {"path": str(snapshot_path)},
        ) from exc
    except json.JSONDecodeError as exc:
        raise LibraryError(
            "LIBRARY_INVALID_INPUT",
            f"invalid snapshot {snapshot_path}: {exc}",
            {"path": str(snapshot_path)},
        ) from exc
    snapshot = _snapshot_from_json(data)
    policy = ReconcilePolicy(min_confidence=min_confidence, plan_links=plan_links_flag)
    manifest = plan_findings(
        snapshot,
        policy,
        cover_dir=out.parent / "covers",
        fetch_covers=fetch_covers,
    )
    save_manifest(manifest, out)
    output.info(
        f"{manifest.summary.findings} findings for {manifest.summary.books} books "
        f"({manifest.summary.filtered} filtered). Wrote '{out}'."
    )


def _format_record_from_json(entry: dict[str, Any]) -> FormatRecord:
    data = dict(entry)
    data["pdf_metadata"] = dict(data.get("pdf_metadata") or {})
    return FormatRecord(**data)


def _snapshot_from_json(data: dict[str, Any]) -> LibrarySnapshot:
    if not isinstance(data, dict):
        raise LibraryError(
            "LIBRARY_INVALID_INPUT",
            f"invalid snapshot: expected a JSON object, got {type(data).__name__}",
        )
    snapshot_schema = data.get("schema_version", SCHEMA_VERSION)
    if snapshot_schema != SCHEMA_VERSION:
        raise LibraryError(
            "LIBRARY_INVALID_INPUT",
            f"invalid snapshot: unsupported schema_version "
            f"{snapshot_schema!r}, expected {SCHEMA_VERSION}",
            {"schema_version": snapshot_schema},
        )
    try:
        return LibrarySnapshot(
            root=str(data["root"]),
            generated_at=str(data["generated_at"]),
            calibre_version=data.get("calibre_version"),
            metadata_db=DbRecord(**data["metadata_db"]),
            books=[
                BookRecord(
                    id=int(book["id"]),
                    title=str(book["title"]),
                    authors=[str(author) for author in book["authors"]],
                    series=book.get("series"),
                    series_index=book.get("series_index"),
                    identifiers=dict(book.get("identifiers") or {}),
                    formats=[
                        _format_record_from_json(entry) for entry in book["formats"]
                    ],
                    cover=(CoverRecord(**book["cover"]) if book.get("cover") else None),
                    toc=TocRecord(**book["toc"]) if book.get("toc") else None,
                    record_hash=str(book["record_hash"]),
                )
                for book in data["books"]
            ],
            schema_version=int(data.get("schema_version", SCHEMA_VERSION)),
            calpdf_version=data.get("calpdf_version"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise LibraryError(
            "LIBRARY_INVALID_INPUT", f"invalid snapshot: {exc}", {}
        ) from exc


def select_findings(manifest: Manifest, ids: list[str]) -> list[BookFinding]:
    """Findings selected by finding id or book id. An empty list means all."""
    if not ids:
        return list(manifest.findings)
    wanted = {str(value) for value in ids}
    return [
        finding
        for finding in manifest.findings
        if finding.id in wanted or str(finding.book_id) in wanted
    ]


@library_app.command("apply")
def apply_command(
    manifest_path: Path = MANIFEST_OPTION,
    ids: list[str] = typer.Option(
        [], "--id", help="Finding id or book id to apply. Repeatable."
    ),
    all_findings: bool = typer.Option(False, "--all", help="Apply every finding."),
    yes: bool = typer.Option(False, "--yes", help="Confirm --all."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Check without writing."),
    manage_service: bool = typer.Option(
        False, "--manage-service", help="Stop and restart calibre-server with consent."
    ),
    invalidate_signatures: bool = typer.Option(
        False,
        "--invalidate-signatures",
        help=(
            "Allow ToC and link writes to digitally signed PDFs, "
            "irreversibly invalidating their signatures in the library "
            "file. Requires explicit find-* --id selection, never --all. "
            "Verify an originals copy exists first. A hash-verified "
            "backup copy is checked before replacement."
        ),
    ),
) -> None:
    """Apply selected findings from a manifest. The only writer."""
    if all_findings and ids:
        raise LibraryError(
            "LIBRARY_INVALID_ARGS",
            "--all cannot be combined with --id. Use --all --yes for every "
            "finding or explicit --id values for a selection.",
        )
    if not ids and not (all_findings and yes):
        raise LibraryError(
            "LIBRARY_INVALID_ARGS",
            "Writes require an explicit --id or --all --yes.",
        )
    if invalidate_signatures and not ids:
        raise LibraryError(
            "LIBRARY_INVALID_ARGS",
            "--invalidate-signatures requires explicit --id selection and "
            "cannot be combined with --all.",
        )
    if invalidate_signatures and any(not value.startswith("find-") for value in ids):
        raise LibraryError(
            "LIBRARY_INVALID_ARGS",
            "--invalidate-signatures requires find-* finding IDs. "
            "Book IDs are not specific enough for a signed PDF write.",
        )
    manifest = load_manifest(manifest_path)
    selected = select_findings(manifest, ids)
    if not selected:
        output.warning("No findings matched the selection.")
        return
    if all_findings:
        kept: list[BookFinding] = []
        for finding in selected:
            if finding.action.startswith("flag_"):
                output.warning(
                    f"Skipping {finding.id} ({finding.action}) in bulk --all. "
                    "Flag findings are integrity reports and need an "
                    "explicit --id selection."
                )
            else:
                kept.append(finding)
        selected = kept
    if not dry_run:
        kept_pdf: list[BookFinding] = []
        pdf_books: set[int] = set()
        for finding in selected:
            if finding.action in PDF_MUTATING_ACTIONS:
                if finding.book_id in pdf_books:
                    output.warning(
                        f"Skipping {finding.id} book {finding.book_id} in this "
                        "pass. Only one PDF-mutating finding per book is "
                        "applied per pass. Re-plan to apply the rest."
                    )
                    continue
                pdf_books.add(finding.book_id)
            kept_pdf.append(finding)
        selected = kept_pdf
    if not selected:
        output.warning("No findings remained after filtering the selection.")
        return
    library_root = Path(manifest.library)
    session: _ApplySession | None = None
    lock = None
    service: _Service | None = None
    restart_failed = False
    restart_done = False
    failures = 0
    try:
        if dry_run:
            session = _ApplySession.from_snapshot(scan_library(library_root))
        else:
            # One scan and one lock for the whole bulk run. The scan happens
            # under the lock, so the pin it carries cannot age while waiting.
            lock = _lock_file(library_root)
            session = _ApplySession.from_snapshot(
                scan_library(library_root), lock_held=True
            )
            if any(not finding.action.startswith("flag_") for finding in selected):
                service = _Service()
                session.batch_service = service
                _require_manifest_current(manifest, library_root, session)
                _require_service_released(manage_service, service)
                if shutil.which("calibredb") or any(
                    finding.action in {"set_metadata", "replace_cover"}
                    for finding in selected
                ):
                    _calibredb("check_library", "--library-path", str(library_root))
                else:
                    output.warning(
                        "calibredb is not installed, so check_library was skipped. "
                        "The ToC or link staging write can still proceed."
                    )
                stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
                batch_backup_dir = (
                    _scratch_root() / f"library-{stamp}-{secrets.token_hex(4)}-batch"
                )
                session.batch_backup_dir = batch_backup_dir
                try:
                    batch_backup_dir.mkdir(parents=True, exist_ok=True)
                    session.batch_before_db = _backup_metadata_db(
                        library_root, batch_backup_dir
                    )
                except LibraryError:
                    raise
                except (sqlite3.Error, OSError) as exc:
                    raise LibraryError(
                        "LIBRARY_CHECK_FAILED",
                        f"metadata backup failed: {message(exc)}",
                        {"backup": str(batch_backup_dir)},
                    ) from exc
                session.batch_preflight_done = True
        for finding in selected:
            result = apply_finding(
                finding,
                dry_run=dry_run,
                manifest=manifest,
                manifest_path=manifest_path,
                manage_service=manage_service,
                session=session,
                invalidate_signatures=invalidate_signatures,
            )
            if result.error:
                failures += 1
                output.warning(f"{finding.id}: {result.error}")
            else:
                state = (
                    "dry-run"
                    if result.dry_run
                    else ("verified" if is_verified_result(result) else "unverified")
                )
                output.info(f"{finding.id} book {finding.book_id}: {state}")
    finally:
        if service is not None and not restart_done:
            restart_done = True
            had_commands = bool(service.commands)
            try:
                restarted = _restart_service(service)
            except Exception as exc:
                output.warning(
                    "LIBRARY_CHECK_FAILED: calibre-server restart failed: "
                    f"{message(exc)}"
                )
                restarted = False
            if had_commands and not restarted:
                restart_failed = True
        if lock is not None:
            lock.close()
    if restart_failed:
        failures += 1
    if failures:
        detail = (
            "calibre-server restart failed after the run." if restart_failed else ""
        )
        raise LibraryError(
            "LIBRARY_BATCH_FAILED",
            f"{failures} findings failed to apply. {detail}".strip(),
        )


@library_app.command("report")
def report_command(
    manifest_path: Path = MANIFEST_OPTION,
    json_flag: bool = typer.Option(False, "--json", help="Emit JSON."),
    out: Path | None = typer.Option(
        None, "--out", help="Write the JSON document atomically to this file."
    ),
) -> None:
    """Print a manifest as a terminal table or JSON.

    ``--out`` forces JSON output to the named file. ``--json`` without
    ``--out`` prints the same JSON document to stdout. Neither flag
    prints the terminal table.
    """
    manifest = load_manifest(manifest_path)
    if json_flag or out is not None:
        payload = manifest.to_json()
        payload["report_schema_version"] = REPORT_SCHEMA_VERSION
        text = json.dumps(payload, indent=2, ensure_ascii=False)
        if out is not None:
            _write_json(out, payload)
            output.info(f"Wrote report to '{out}'.")
        else:
            output.raw(text)
    else:
        output.raw(render_report_table(manifest))
