import contextlib
import fcntl
import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import Executor
from pathlib import Path
from typing import Optional, TypeVar

from calpdf import output
from calpdf.errors import AppError, ErrorCode, message
from calpdf.pagespec import format_page_range as format_page_range

T = TypeVar("T")
R = TypeVar("R")


def run_ordered(
    executor: Executor, func: Callable[[T], R], items: Iterable[T]
) -> list[R]:
    """Submit *items* to *executor* and return the results in input order.

    Futures complete out of order, so results are collected in submission
    order to keep the output deterministic.
    """
    futures = [executor.submit(func, item) for item in items]
    return [future.result() for future in futures]


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def same_path(a: Path, b: Path) -> bool:
    return a.expanduser().resolve() == b.expanduser().resolve()


def normalize_paths(input_path: Path) -> tuple[Path, Path]:
    """Return the ``(output_file, backup_file)`` pair for *input_path*.

    A ``.bak`` suffix marks the backup, otherwise the backup is ``<name>.bak``.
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

    The backup is a recovery copy: commands read the current PDF and only use
    ``--from-backup`` to read this file explicitly.
    """
    if backup_file.is_file():
        return backup_file
    return create_backup(output_file, backup_file)


def create_backup(output_file: Path, backup_file: Path) -> Path:
    """Create *backup_file* from *output_file* atomically when it is missing.

    The copy goes to a temporary file in the same directory, is fsynced, and
    is renamed into place, so a crash never leaves a truncated backup that a
    later run would keep as the permanent recovery copy.
    """
    if backup_file.is_file():
        return backup_file
    if not output_file.is_file():
        raise AppError(
            f"Neither '{output_file}' nor '{backup_file}' found.",
            ErrorCode.INPUT,
            {"path": str(output_file), "reason": "missing"},
        )
    try:
        atomic_copy(output_file, backup_file)
    except OSError as exc:
        raise AppError(
            f"Could not create backup '{backup_file}': {message(exc)}",
            ErrorCode.WRITE,
            {"path": str(backup_file), "reason": "io_error"},
        ) from exc
    return backup_file


def warn_about_stale_backup(output_file: Path, backup_file: Path) -> None:
    """Warn when *backup_file* is older than *output_file*.

    Only explicit ``--from-backup`` callers read the backup, so the warning
    fires when they asked for an older baseline than the current PDF.
    """
    try:
        stale = backup_file.stat().st_mtime < output_file.stat().st_mtime
    except OSError:
        return
    if not stale:
        return
    output.warning(
        f"'{backup_file}' is older than '{output_file}'. --from-backup reads "
        "the backup as the source, so anything newer in the PDF is discarded."
    )


def validate_input_file(path: Path, label: str = "File") -> None:
    if path.is_file():
        return
    if path.exists():
        raise AppError(
            f"{label} '{path}' is not a file.",
            ErrorCode.INPUT,
            {"path": str(path), "reason": "not_a_file"},
        )
    hint = ""
    if not path.name.endswith(".bak"):
        backup = path.with_name(path.name + ".bak")
        if backup.is_file():
            hint = (
                f" A backup exists at '{backup}'. Restore it first with "
                f"`calpdf restore '{path}'`."
            )
    raise AppError(
        f"{label} '{path}' not found.{hint}",
        ErrorCode.INPUT,
        {"path": str(path), "reason": "missing"},
    )


def validate_output_dir(path: Path) -> None:
    if not path.parent.exists():
        raise AppError(
            f"Directory '{path.parent}' does not exist.",
            ErrorCode.WRITE,
            {"path": str(path.parent)},
        )
    if path.exists() and path.is_dir():
        raise AppError(
            f"Output path '{path}' is a directory.",
            ErrorCode.WRITE,
            {"path": str(path)},
        )


def warn_about_recovery(pdf: object) -> None:
    """Warn when qpdf repaired a damaged PDF while opening it.

    pikepdf repairs a broken cross-reference table silently by default, so
    every command reports when the file it read was not intact.
    """
    get_warnings = getattr(pdf, "get_warnings", None)
    if get_warnings is None:
        return
    try:
        warnings = list(get_warnings())
    except Exception:
        return
    if not warnings:
        return
    first = warnings[0]
    rest = f" ({len(warnings) - 1} more)" if len(warnings) > 1 else ""
    output.warning(
        f"Input PDF is damaged and was repaired while opening: {first}{rest}. "
        "Run 'calpdf optimize' to rewrite a clean copy."
    )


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


# ---------------------------------------------------------------------------
# External tools
# ---------------------------------------------------------------------------


class ToolMissingError(AppError):
    """An external tool is not available on PATH."""

    def __init__(self, tool: str):
        self.tool = tool
        super().__init__(
            f"External tool '{tool}' was not found on PATH. Install it or add "
            "its directory to PATH.",
            ErrorCode.TOOL_MISSING,
            {"tool": tool},
        )


class ToolFailedError(AppError):
    """An external tool exited non-zero or exceeded its timeout."""

    def __init__(
        self,
        command: str,
        *,
        exit_code: Optional[int] = None,
        stderr: str = "",
        timed_out: bool = False,
    ):
        self.command = command
        self.exit_code = exit_code
        self.stderr = stderr
        self.timed_out = timed_out
        tail = stderr.strip()
        if len(tail) > 400:
            tail = tail[-400:]
        if timed_out:
            reason = f"'{command}' timed out"
        else:
            reason = f"'{command}' exited with status {exit_code}"
        code = ErrorCode.TIMEOUT if timed_out else ErrorCode.TOOL_FAILED
        super().__init__(
            f"{reason}: {tail}" if tail else f"{reason}.",
            code,
            {"reason": "timeout" if timed_out else "tool_failed"},
        )


def require_tool(name: str) -> str:
    """Return the path to *name* on PATH, or raise :class:`ToolMissingError`."""
    path = shutil.which(name)
    if path is None:
        raise ToolMissingError(name)
    return path


def _as_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def run_tool(
    command: str,
    args: Sequence[str] = (),
    timeout: Optional[float] = None,
) -> tuple[str, str]:
    """Run *command* with *args* and return ``(stdout, stderr)``.

    Raises :class:`ToolMissingError` when the executable is not on PATH and
    :class:`ToolFailedError` when it exits non-zero or exceeds *timeout*
    seconds.
    """
    executable = require_tool(command)
    try:
        proc = subprocess.run(
            [executable, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ToolFailedError(
            command, timed_out=True, stderr=_as_text(exc.stderr)
        ) from exc
    except OSError as exc:
        raise ToolFailedError(command, stderr=message(exc)) from exc
    if proc.returncode != 0:
        raise ToolFailedError(command, exit_code=proc.returncode, stderr=proc.stderr)
    return proc.stdout, proc.stderr


# ---------------------------------------------------------------------------
# Atomic writes and locking
# ---------------------------------------------------------------------------


def fsync_directory(path: Path) -> None:
    """Fsync *path* so a completed rename survives a power loss."""
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def require_unchanged(path: Path, expected: os.stat_result) -> None:
    """Refuse to write when *path* no longer matches *expected*.

    The device and inode are compared in addition to the modification time and
    size, so a same-size replacement inside one timestamp tick is detected.
    """
    try:
        current = path.stat()
    except OSError as exc:
        raise AppError(
            f"Could not re-read '{path}': {message(exc)}",
            ErrorCode.WRITE,
            {"path": str(path), "reason": "io_error"},
        ) from exc
    if (current.st_mtime_ns, current.st_size, current.st_ino) != (
        expected.st_mtime_ns,
        expected.st_size,
        expected.st_ino,
    ):
        raise AppError(
            f"'{path}' changed during the operation, so nothing was written. "
            "Any backup is unchanged.",
            ErrorCode.WRITE,
            {"path": str(path), "reason": "concurrent_modification"},
        )


def atomic_replace(
    target: Path,
    writer: Callable[[Path], object],
    *,
    expected_stat: Optional[os.stat_result] = None,
    mode: Optional[int] = None,
) -> None:
    """Replace *target* atomically with the output of *writer*.

    *writer* fills a temporary file in the destination directory, so the final
    ``os.replace`` stays on one filesystem, and must write the complete content
    to it. The temporary file is fsynced before the rename and the parent
    directory is fsynced afterwards, so the result survives a crash.

    When *expected_stat* is given, the target must still match it, otherwise
    another writer changed the file and the operation aborts with the target
    untouched. The target's permission bits are preserved unless *mode* is
    given, and a new target gets ``0600``.
    """
    target = Path(target)
    if expected_stat is not None:
        require_unchanged(target, expected_stat)
    descriptor, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    os.close(descriptor)
    tmp_path = Path(tmp_name)
    try:
        if mode is None:
            try:
                mode = stat.S_IMODE(target.stat().st_mode)
            except OSError:
                mode = 0o600
        os.chmod(tmp_path, mode)
        writer(tmp_path)
        with tmp_path.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        fsync_directory(target.parent)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def atomic_copy(source: Path, target: Path) -> None:
    """Copy *source* over *target* atomically, preserving metadata."""

    def writer(temp: Path) -> None:
        shutil.copy2(source, temp)

    atomic_replace(target, writer)


def atomic_write(
    path: Path,
    writer: Callable[[Path], object],
    *,
    expected_stat: Optional[os.stat_result] = None,
) -> None:
    """Write *path* atomically through *writer*.

    *writer* fills a temporary file in the destination directory, so the final
    ``os.replace`` stays on one filesystem, and must write the complete content
    to it. If it raises, the temporary file is removed and the target is left
    untouched.
    """
    atomic_replace(path, writer, expected_stat=expected_stat)


def lock_file_for(path: Path) -> Path:
    """Return the lock file used for *path*, outside the document tree.

    Locks live under a per-user runtime directory and are named by the SHA-256
    of the resolved path, so a lock never sits beside the PDF or syncs with it.
    ``XDG_RUNTIME_DIR`` is used when set, otherwise a per-user directory in the
    system temp directory. Per-user lock directories are acceptable because
    file permissions already govern cross-user writes.
    """
    resolved = str(Path(path).resolve())
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        root = Path(runtime) / "calpdf-locks"
    else:
        root = Path(tempfile.gettempdir()) / f"calpdf-locks-{os.getuid()}"
    return root / f"{digest}.lock"


@contextlib.contextmanager
def locked_path(path: Path) -> Iterator[Path]:
    """Hold an exclusive advisory lock for *path* while the block runs.

    ``fcntl.flock`` excludes other processes and other descriptors in this
    process. The lock file is created when missing and left in place, and is
    yielded to the caller.
    """
    lock_file = lock_file_for(path)
    root = lock_file.parent
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.stat()
    if info.st_uid != os.getuid():
        raise AppError(
            f"Lock directory '{root}' is owned by another user.",
            ErrorCode.WRITE,
            {"path": str(root), "reason": "io_error"},
        )
    if stat.S_IMODE(info.st_mode) & 0o077:
        os.chmod(root, 0o700)
    descriptor = os.open(lock_file, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield lock_file
    finally:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)


@contextlib.contextmanager
def locked_paths(*paths: Optional[Path]) -> Iterator[tuple[Path, ...]]:
    """Hold exclusive locks for every path, in a deterministic order.

    Paths are resolved, deduplicated, and sorted before locking, so two
    processes that need the same set in a different order cannot deadlock.
    Yields the locked paths in acquisition order.
    """
    unique = sorted({Path(path).resolve() for path in paths if path is not None})
    with contextlib.ExitStack() as stack:
        for path in unique:
            stack.enter_context(locked_path(path))
        yield tuple(unique)


def require_absent_output(
    path: Optional[Path], overwrite: bool, *, label: str = "Output"
) -> None:
    """Refuse to replace an existing file unless *overwrite* is set."""
    if path is None or overwrite:
        return
    path = Path(path)
    if not path.exists():
        return
    raise AppError(
        f"{label} '{path}' already exists. Choose another path or pass --overwrite.",
        ErrorCode.WRITE,
        {"path": str(path), "overwrite": False, "reason": "exists"},
    )


@contextlib.contextmanager
def guarded_output(
    path: Optional[Path], overwrite: bool, *, label: str = "Output"
) -> Iterator[Optional[Path]]:
    """Lock *path* and refuse to replace it unless *overwrite* is set.

    Yields the path, or None when there is no output file. The lock is held
    for the whole write, and the existence check runs under it.
    """
    if path is None:
        yield None
        return
    with locked_paths(path):
        require_absent_output(path, overwrite, label=label)
        yield path


# ---------------------------------------------------------------------------
# Page ranges
# ---------------------------------------------------------------------------

# format_page_range is re-exported from calpdf.pagespec so every command
# shares one grammar and one formatter.
