"""Restoration of PDFs from in-place backups."""

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pikepdf
import typer

from calpdf import errors, output
from calpdf.common import (
    AppError,
    ErrorCode,
    atomic_copy,
    locked_paths,
    message,
    normalize_paths,
)


@dataclass(frozen=True)
class BackupStatus:
    """What an inspection reports about one PDF and its backup."""

    output_file: Path
    backup_file: Path
    exists: bool
    size: Optional[int] = None
    age_seconds: Optional[float] = None
    stale: bool = False
    readable: Optional[bool] = None


def format_age(seconds: float) -> str:
    """Describe an age in seconds with one coarse unit."""
    if seconds < 60:
        return f"{max(0, int(seconds))} seconds"
    minutes = seconds / 60
    if minutes < 60:
        return f"{int(minutes)} minutes"
    hours = minutes / 60
    if hours < 24:
        return f"{int(hours)} hours"
    days = hours / 24
    return f"{int(days)} days"


def _backup_is_pdf(path: Path) -> bool:
    """True when *path* opens as a PDF, without raising."""
    try:
        with pikepdf.open(path):
            return True
    except (pikepdf.PdfError, OSError):
        return False


def _require_readable_backup(path: Path) -> None:
    """Refuse a backup that is not a readable PDF before overwriting the PDF."""
    try:
        with pikepdf.open(path):
            pass
    except pikepdf.PasswordError as exc:
        raise AppError(
            f"Backup '{path}' is encrypted and cannot be restored.",
            ErrorCode.INVALID_PDF,
            {"path": str(path)},
        ) from exc
    except pikepdf.PdfError as exc:
        raise AppError(
            f"Backup '{path}' is not a readable PDF: {message(exc)}",
            ErrorCode.INVALID_PDF,
            {"path": str(path)},
        ) from exc


def inspect_backup(input_pdf: Path) -> BackupStatus:
    """Report the backup of *input_pdf* without changing anything.

    *input_pdf* may be the PDF or its ``.bak`` file, exactly as for a real
    restore. A backup is stale when it is older than the current PDF, because
    restoring it would discard the newer content.
    """
    out_file, backup_file = normalize_paths(input_pdf.resolve())
    if not backup_file.is_file():
        return BackupStatus(out_file, backup_file, exists=False)
    backup_stat = backup_file.stat()
    stale = out_file.is_file() and backup_stat.st_mtime < out_file.stat().st_mtime
    return BackupStatus(
        output_file=out_file,
        backup_file=backup_file,
        exists=True,
        size=backup_stat.st_size,
        age_seconds=max(0.0, time.time() - backup_stat.st_mtime),
        stale=stale,
        readable=_backup_is_pdf(backup_file),
    )


def restore_backup(input_pdf: Path) -> tuple[Path, Path]:
    """Copy the backup over the PDF, delete it, and return both paths."""
    out_file, backup_file = normalize_paths(input_pdf.resolve())
    if not backup_file.is_file():
        raise AppError(
            f"No backup found at '{backup_file}'.",
            ErrorCode.INPUT,
            {"path": str(backup_file)},
        )
    _require_readable_backup(backup_file)
    with locked_paths(out_file):
        try:
            atomic_copy(backup_file, out_file)
        except Exception as exc:
            raise AppError(
                f"Could not restore '{out_file}' from '{backup_file}': {message(exc)}"
            ) from exc
        backup_file.unlink()
    return out_file, backup_file


def _warn_if_stale(status: BackupStatus) -> None:
    if status.stale:
        output.warning(
            f"'{status.backup_file}' is older than '{status.output_file}'. "
            "Restoring it discards the newer content of the PDF."
        )


def main(
    input_pdf: Path = typer.Argument(
        ...,
        help="Path to the PDF to restore, or to its '.bak' file",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Report the backup path, size and age without restoring it",
    ),
) -> None:
    """Restore a PDF from its backup, then delete the backup."""
    try:
        status = inspect_backup(input_pdf)
        _warn_if_stale(status)

        if dry_run:
            output.info("Dry run: no file was written.")
            output.info(f"Target: '{status.output_file}'")
            output.info(f"Backup: '{status.backup_file}'")
            output.info(f"Backup exists: {'yes' if status.exists else 'no'}")
            if status.size is not None:
                output.detail(f"Size: {output.format_size(status.size)}")
            if status.age_seconds is not None:
                output.detail(f"Age: {format_age(status.age_seconds)}")
            if not status.exists:
                raise AppError(
                    f"No backup found at '{status.backup_file}'.",
                    ErrorCode.INPUT,
                    {"path": str(status.backup_file)},
                )
            if status.readable is False:
                raise AppError(
                    f"Backup '{status.backup_file}' is not a readable PDF, so "
                    "restoring it would corrupt the PDF.",
                    ErrorCode.INVALID_PDF,
                    {"path": str(status.backup_file)},
                )
            return

        out_file, backup_file = restore_backup(input_pdf)
        output.success(f"Success: Restored '{out_file}' from '{backup_file}'.")
    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
