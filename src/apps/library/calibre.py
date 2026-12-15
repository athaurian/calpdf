"""calibredb invocation, process detection, service control, and backups."""

from __future__ import annotations

import contextlib
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import typer

from apps.library.records import (
    LibraryError,
    _sha256_file,
)
from apps.library.snapshot import (
    _calibre_env,
    _resolve_inside,
)
from calpdf import output


def _scratch_root() -> Path:
    override = os.environ.get("CALPDF_SCRATCH")
    if override:
        return Path(override)
    if Path("/data").is_dir():
        return Path("/data/scratch-backups")
    return Path.home() / "scratch-backups"


def _calibredb(*args: str) -> str:
    try:
        result = subprocess.run(
            ["calibredb", *args],
            capture_output=True,
            text=True,
            timeout=300,
            env=_calibre_env(),
        )
    except FileNotFoundError as exc:
        raise LibraryError(
            "LIBRARY_CALIBREDB_MISSING",
            "calibredb is not installed. Install Calibre or add it to PATH.",
            {"argv": list(args)},
        ) from exc
    except subprocess.SubprocessError as exc:
        raise LibraryError(
            "LIBRARY_CALIBREDB_FAILED",
            f"calibredb failed: {exc}",
            {"argv": list(args)},
        ) from exc
    if result.returncode != 0:
        code = (
            "LIBRARY_CHECK_FAILED"
            if args[:1] == ("check_library",)
            else "LIBRARY_CALIBREDB_FAILED"
        )
        raise LibraryError(
            code,
            f"calibredb {' '.join(args[:2])} failed: {result.stderr.strip()}",
            {"argv": list(args), "stderr": result.stderr.strip()},
        )
    return result.stdout


_SERVER_NAMES = {"calibre-server", "calibre_server"}


_GUI_NAMES = {"calibre", "calibre-gui", "calibre_gui"}


def _kind_for_token(token: str) -> str | None:
    """Classify one argv token (script path or module name) by Calibre names."""
    lowered_token = token.lower()
    dotted_parts = [
        piece
        for piece in Path(token).name.lower().removesuffix(".py").split(".")
        if piece
    ]
    if dotted_parts[:2] == ["calibre", "server"] or "calibre-server" in lowered_token:
        return "server"
    candidates: set[str] = set()
    for part in (token, Path(token).name):
        lowered = part.lower()
        candidates.add(lowered)
        if lowered.endswith(".py"):
            candidates.add(lowered[:-3])
        candidates.update(piece.lower() for piece in lowered.split(".") if piece)
    if candidates & _SERVER_NAMES:
        return "server"
    if candidates & _GUI_NAMES:
        return "gui"
    return None


def _calibre_kind(argv: list[str]) -> str | None:
    """Classify one process as calibre-server, GUI or neither.

    A calibre script may run directly or through a Python interpreter.
    Direct processes are classified by argv[0] only. For a Python
    interpreter, all non-flag arguments are scanned, so forms such as
    ``python3 -s /usr/bin/calibre-server`` are found. The ``-m`` option is
    handled explicitly: its value is a module name, not a script path, and
    is classified as a dotted module (``calibre.server`` is the server and
    a leading ``calibre`` module is the GUI) before scanning continues.
    """
    if not argv:
        return None
    executable = Path(argv[0]).name
    direct = _kind_for_token(executable)
    if direct is not None:
        return direct
    if not executable.lower().startswith("python"):
        return None
    kind: str | None = None
    index = 1
    while index < len(argv):
        arg = argv[index]
        if arg == "-m":
            if index + 1 < len(argv):
                module = argv[index + 1]
                module_kind = _kind_for_token(module)
                if module_kind == "server":
                    kind = "server"
                elif kind is None:
                    kind = module_kind
                index += 2
                continue
            break
        if arg.startswith("-m") and len(arg) > 2:
            module_kind = _kind_for_token(arg[2:])
            if module_kind == "server":
                kind = "server"
            elif kind is None:
                kind = module_kind
            index += 1
            continue
        if arg == "-c":
            index += 2
            continue
        if arg.startswith("-"):
            index += 1
            continue
        token_kind = _kind_for_token(arg)
        if token_kind == "server":
            kind = "server"
        elif kind is None:
            kind = token_kind
        index += 1
    return kind


def _calibre_processes() -> list[tuple[int, list[str]]]:
    """Running calibre-server or Calibre GUI processes, read from /proc.

    /proc is used instead of pgrep because pgrep is not installed everywhere.
    The exact argv is kept so a restart preserves arguments containing spaces.
    """
    found: list[tuple[int, list[str]]] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        argv = [part.decode(errors="replace") for part in raw.split(b"\0") if part]
        if _calibre_kind(argv) is not None:
            found.append((int(entry.name), argv))
    return found


def _pid_alive(pid: int) -> bool:
    return Path(f"/proc/{pid}").exists()


def _signal(pid: int, sig: int) -> None:
    # The process may exit between the /proc read and the signal.
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, sig)


def _service_is_systemd_managed(pid: int) -> bool:
    """True when *pid* runs under the calibre-server user unit."""
    try:
        cgroup = Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8")
    except OSError:
        return False
    return "calibre-server.service" in cgroup


class _Service:
    """Stop calibre-server for a run and always restart it.

    Only constructed after interactive consent. The original argv is captured
    before stopping, so a manually started server restarts exactly as it was,
    including arguments with spaces. A server that systemd manages is
    restarted through its user unit instead. Every calibre-server process is
    stopped, and only those pids are waited on, so a running GUI does not
    stall the wait.

    Stop semantics: ``stop`` sends SIGTERM to the captured server pids
    only and waits up to 30 seconds for them to exit, then sends SIGKILL
    and waits up to 5 more seconds. It does not run ``systemctl stop``:
    the pids are signalled directly even for a systemd-managed server.
    ``start`` is where the systemctl fix applies, restarting a
    systemd-managed server with ``systemctl --user restart
    calibre-server.service`` and waiting up to 30 seconds for the unit to
    report active. Repeated ``start`` calls are no-ops.
    """

    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.systemd = False

    def stop(self) -> None:
        servers = [
            (pid, argv)
            for pid, argv in _calibre_processes()
            if _calibre_kind(argv) == "server"
        ]
        if not servers:
            return
        self.commands = [list(argv) for _, argv in servers]
        self.systemd = any(_service_is_systemd_managed(pid) for pid, _ in servers)
        pids = {pid for pid, _ in servers}
        for pid in pids:
            _signal(pid, 15)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if not any(_pid_alive(pid) for pid in pids):
                return
            time.sleep(0.1)
        for pid in pids:
            _signal(pid, 9)
        kill_deadline = time.monotonic() + 5
        while time.monotonic() < kill_deadline:
            if not any(_pid_alive(pid) for pid in pids):
                return
            time.sleep(0.1)

    def start(self) -> bool:
        """Restart every captured server once and health-check the result.

        Repeated calls are no-ops and return False. Returns True when the
        server is active again: the user unit reports active, or a spawned
        process is still running after a short grace period.
        """
        commands, self.commands = self.commands, []
        if not commands:
            return False
        if self.systemd:
            try:
                subprocess.run(
                    ["systemctl", "--user", "restart", "calibre-server.service"],
                    check=False,
                    capture_output=True,
                    timeout=60,
                )
            except (OSError, subprocess.SubprocessError):
                return False
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                try:
                    result = subprocess.run(
                        [
                            "systemctl",
                            "--user",
                            "is-active",
                            "--quiet",
                            "calibre-server.service",
                        ],
                        check=False,
                        capture_output=True,
                        timeout=10,
                    )
                except (OSError, subprocess.SubprocessError):
                    result = None
                if result is not None and result.returncode == 0:
                    return True
                time.sleep(0.25)
            return False
        try:
            processes = [
                subprocess.Popen(  # noqa: S603 - the captured original service
                    command,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                for command in commands
            ]
        except OSError:
            return False
        time.sleep(0.25)
        return any(
            process is not None and process.poll() is None for process in processes
        )


def _stdin_is_tty() -> bool:
    """True when consent can be read interactively from stdin."""
    stream = getattr(sys, "stdin", None)
    if stream is None:
        return False
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def _restart_service(service: _Service) -> bool:
    """Restart a stopped service, warning when a captured server stays down.

    Returns True when nothing was captured or the restart succeeded. A
    service with no captured commands is a successful no-op, not a failure.
    """
    had_commands = bool(service.commands)
    started = service.start()
    if had_commands and not started:
        output.warning(
            "LIBRARY_CHECK_FAILED: calibre-server was stopped for this run "
            "but did not restart successfully. Restart it manually."
        )
        return False
    return True


def _require_service_released(manage_service: bool, service: _Service) -> None:
    """Refuse while Calibre holds the library, stopping servers if allowed.

    The Calibre GUI is never stopped, even with *manage_service*, because the
    consent prompt covers calibre-server only.
    """
    processes = _calibre_processes()
    gui = [argv for _, argv in processes if _calibre_kind(argv) == "gui"]
    if gui:
        raise LibraryError(
            "LIBRARY_DB_LOCKED",
            "the Calibre GUI holds the library: "
            + "; ".join(" ".join(argv) for argv in gui)
            + ". Close it first.",
            {"processes": [" ".join(argv) for argv in gui]},
        )
    servers = [argv for _, argv in processes if _calibre_kind(argv) == "server"]
    if not servers:
        return
    if not manage_service:
        raise LibraryError(
            "LIBRARY_DB_LOCKED",
            "Calibre holds the library: "
            + "; ".join(" ".join(argv) for argv in servers)
            + ". Stop it, or pass --manage-service.",
            {"processes": [" ".join(argv) for argv in servers]},
        )
    if not _stdin_is_tty():
        raise LibraryError(
            "LIBRARY_DB_LOCKED",
            "calibre-server is running and stopping it requires interactive "
            "consent, but stdin is not a terminal. Stop it first, or run "
            "from an interactive terminal with --manage-service.",
            {"processes": [" ".join(argv) for argv in servers]},
        )
    try:
        consented = typer.confirm(
            "calibre-server is running. Stop it for this run and restart it after?",
            default=False,
        )
    except typer.Abort as exc:
        raise LibraryError(
            "LIBRARY_DB_LOCKED", "Consent to stop calibre-server was aborted."
        ) from exc
    except EOFError as exc:
        raise LibraryError(
            "LIBRARY_DB_LOCKED", "Consent to stop calibre-server was aborted."
        ) from exc
    if not consented:
        raise LibraryError(
            "LIBRARY_DB_LOCKED", "Consent to stop calibre-server was not given."
        )
    service.stop()


def _backup_metadata_db(root: Path, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "metadata.db"
    resolved = _resolve_inside(root, root / "metadata.db")
    source = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
        check = destination.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        destination.close()
        source.close()
    if check != "ok":
        raise LibraryError(
            "LIBRARY_CHECK_FAILED",
            f"metadata backup failed its integrity check: {check}",
            {"backup": str(target)},
        )
    return target


def _backup_file(path: Path, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{path.name}.bak"
    counter = 1
    while target.exists():
        target = directory / f"{path.name}.{counter}.bak"
        counter += 1
    shutil.copy2(path, target)
    return target


def _verified_backup(source: Path, directory: Path) -> Path:
    """Copy *source* and verify the copy hashes to the original bytes.

    Used before a signed PDF is replaced. Invalidating a signature is
    irreversible in the library file, so the signed original must exist as
    a hash-verified backup copy before any replacement happens.
    """
    expected = _sha256_file(source)
    backup = _backup_file(source, directory)
    if _sha256_file(backup) != expected:
        raise LibraryError(
            "LIBRARY_CHECK_FAILED",
            f"verified backup copy for {source} does not match the original "
            "bytes, so a signed PDF replacement was refused.",
            {"source": str(source), "backup": str(backup)},
        )
    output.warning(
        "A digitally signed PDF will be replaced and its signature "
        f"irreversibly invalidated. Verified backup copy: {backup}"
    )
    return backup
