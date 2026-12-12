import shutil
from collections.abc import Callable, Iterable
from concurrent.futures import Executor
from pathlib import Path
from typing import Optional, TypeVar

from calpdf import output

T = TypeVar("T")
R = TypeVar("R")


def run_ordered(
    executor: Executor, func: Callable[[T], R], items: Iterable[T]
) -> list[R]:
    """Submit *items* to *executor* and return the results in input order.

    Futures complete out of order, but iterating them in submission order
    keeps the output deterministic.
    """
    futures = [executor.submit(func, item) for item in items]
    return [future.result() for future in futures]


class AppError(Exception):
    """Raised when a user-facing operation fails."""


def message(exc: BaseException) -> str:
    text = str(exc).strip()
    return text if text else exc.__class__.__name__


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def same_path(a: Path, b: Path) -> bool:
    return a.expanduser().resolve() == b.expanduser().resolve()


def normalize_paths(input_path: Path) -> tuple[Path, Path]:
    """Normalize to (output_file, backup_file) pair.

    If *input_path* ends with ``.bak`` it is treated as the backup and the
    output is derived by stripping the suffix.  Otherwise *input_path* is the
    output and the backup is ``<name>.bak``.
    """
    if input_path.name.endswith(".bak"):
        backup_file = input_path
        output_file = input_path.with_name(input_path.name[:-4])
    else:
        output_file = input_path
        backup_file = input_path.with_name(input_path.name + ".bak")
    return output_file, backup_file


def ensure_backup(output_file: Path, backup_file: Path) -> Path:
    """Make sure *backup_file* exists, creating it from *output_file* if needed.

    Most callers read the backup as their source. ``apply-toc`` is the exception:
    it keeps the backup as a recovery copy and always edits the current file.
    """
    if backup_file.is_file():
        _warn_about_stale_backup(output_file, backup_file)
        return backup_file
    if not output_file.is_file():
        raise AppError(f"Neither '{output_file}' nor '{backup_file}' found.")
    try:
        shutil.copy2(output_file, backup_file)
    except Exception as exc:
        raise AppError(
            f"Could not create backup '{backup_file}': {message(exc)}"
        ) from exc
    return backup_file


def _warn_about_stale_backup(output_file: Path, backup_file: Path) -> None:
    """Warn when *backup_file* is older than *output_file*.

    Commands read the backup as their source. A PDF that was rewritten after
    the backup was captured would otherwise be replaced by a version based on
    the backup, discarding the newer content without notice.
    """
    try:
        stale = backup_file.stat().st_mtime < output_file.stat().st_mtime
    except OSError:
        return
    if not stale:
        return
    output.warning(
        f"'{backup_file}' is older than '{output_file}'. The command reads "
        "the backup as its source, so anything newer in the PDF is discarded. "
        "To base the command on the current file, delete the backup first."
    )


def validate_input_file(path: Path, label: str = "File") -> None:
    if not path.is_file():
        raise AppError(f"{label} '{path}' not found.")


def validate_output_dir(path: Path) -> None:
    if not path.parent.exists():
        raise AppError(f"Directory '{path.parent}' does not exist.")
    if path.exists() and path.is_dir():
        raise AppError(f"Output path '{path}' is a directory.")


# ---------------------------------------------------------------------------
# Argument-swap detection
# ---------------------------------------------------------------------------


def detect_swap(input_pdf: Path, image_path: Path) -> Optional[str]:
    pdf_exts = {".pdf"}
    img_exts = {".png", ".jpg", ".jpeg"}
    in_ext = input_pdf.suffix.lower()
    img_ext = image_path.suffix.lower()
    if in_ext in img_exts and img_ext in pdf_exts:
        return (
            f"It looks like the arguments may be swapped: "
            f"got an image ('{input_pdf}') as INPUT_PDF "
            f"and a PDF ('{image_path}') as IMAGE_PATH. "
            f"Try reversing the argument order."
        )
    if in_ext not in pdf_exts and img_ext in pdf_exts:
        return (
            f"Expected INPUT_PDF to be a PDF, but got '{input_pdf}'. "
            f"If the arguments are swapped, try reversing them."
        )
    return None
