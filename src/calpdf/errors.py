"""Structured error codes and the machine-readable error envelope.

The CLI defaults to human-readable errors. ``--json-errors`` (or the
``CALPDF_JSON_ERRORS`` environment variable) switches to one JSON object per
failure on stderr, which the OpenCode plugin consumes.

CLI wire codes E000-E009 and the envelope live here. Domain codes in the
specs map to wire codes through ``detail.reason``. ``calpdf.common``
re-exports the core names for internal callers, so command modules keep one
import site.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from enum import StrEnum
from typing import Any, NoReturn, TextIO, TypeVar

import click
import typer

# The calpdf JSON contract version, shared with capabilities and the plugin.
SCHEMA_VERSION = 2


class ErrorCode(StrEnum):
    """Stable error codes shared with front ends such as the pdf-tools plugin.

    Two-tier design. This ``StrEnum`` is the canonical tier holding the ten
    wire codes E000 to E009. Callers may also pass a plain ``str`` code. The
    library raises ``LIBRARY_*`` string codes that stay outside this table,
    and tests and embedders pass custom codes through the path in
    :func:`_code_for`. Those strings remain accepted and are stored as plain
    strings, so the JSON envelope is unchanged.
    """

    INPUT = "CALPDF-E001"
    ARGUMENT = "CALPDF-E002"
    INVALID_PDF = "CALPDF-E003"
    ENCRYPTED = "CALPDF-E004"
    TOOL_MISSING = "CALPDF-E005"
    TOOL_FAILED = "CALPDF-E006"
    WRITE = "CALPDF-E007"
    VALIDATION = "CALPDF-E008"
    TIMEOUT = "CALPDF-E009"
    UNKNOWN = "CALPDF-E000"


class AppError(Exception):
    """Base class for user-facing operation failures.

    Kept for existing callers. New code should raise :class:`CalpdfError`,
    which is the canonical coded error in this module. *code* is the stable
    error code reported by the JSON error envelope, and *detail* carries
    machine-readable context such as the offending path. The detail dict is
    copied at construction, so later mutation by the caller does not change
    the stored error.
    """

    def __init__(
        self,
        message_text: str,
        code: str | ErrorCode = ErrorCode.UNKNOWN,
        detail: dict[str, object] | None = None,
    ):
        super().__init__(message_text)
        self.code = str(code)
        self.detail = dict(detail) if isinstance(detail, dict) else {}

    def to_envelope(self) -> dict[str, Any]:
        """Return the envelope from :func:`to_envelope` for this error."""
        return to_envelope(self)

    def to_dict(self) -> dict[str, Any]:
        """Return the envelope. Kept as the migration alias for :func:`to_envelope`."""
        return to_envelope(self)


def message(exc: BaseException) -> str:
    text = str(exc).strip()
    return text if text else exc.__class__.__name__


class CalpdfError(AppError):
    """The canonical coded failure for new callers.

    Subclasses :class:`AppError`, so existing ``except AppError`` handlers
    keep working. Use this class for new raises. ``AppError`` remains as the
    deprecated alias base for existing callers. Both share one envelope
    builder, :func:`to_envelope`.
    """

    def __init__(
        self,
        message_text: str,
        code: str | ErrorCode = ErrorCode.UNKNOWN,
        detail: dict[str, Any] | None = None,
    ):
        super().__init__(message_text, code, detail)


_json_errors_override: bool | None = None


def configure(*, json_errors: bool | None = None) -> None:
    """Set the JSON error envelope mode for this process.

    ``True`` forces the envelope on and ``False`` forces it off. ``None``
    leaves the mode automatic. Automatic mode reads the
    ``CALPDF_JSON_ERRORS`` environment variable and ``--json-errors`` in argv.
    """
    global _json_errors_override
    _json_errors_override = json_errors


def json_errors_enabled(
    *,
    environ: dict[str, str] | None = None,
    argv: list[str] | None = None,
) -> bool:
    # The environment variable is read on every call in automatic mode, so
    # the JSON envelope works even when the CLI never calls configure().
    if _json_errors_override is not None:
        return _json_errors_override
    env = os.environ if environ is None else environ
    if env.get("CALPDF_JSON_ERRORS") == "1":
        return True
    tokens = sys.argv if argv is None else argv
    for token in tokens[1:]:
        if token == "--":
            return False
        if token == "--json-errors":
            return True
    return False


_USAGE_ERROR_NAMES = {"UsageError", "BadParameter", "MissingParameter", "NoSuchOption"}


def _is_usage_error(exc: BaseException) -> bool:
    # Typer vendors its own Click fork, so typer usage errors are not
    # instances of the standalone click exceptions. Match both.
    return isinstance(exc, click.UsageError) or type(exc).__name__ in _USAGE_ERROR_NAMES


def _code_for(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, str):
        return str(code)
    return str(ErrorCode.UNKNOWN)


def _detail_for(exc: BaseException) -> dict[str, Any]:
    detail = getattr(exc, "detail", None)
    merged = dict(detail) if isinstance(detail, dict) else {}
    exit_code = getattr(exc, "exit_code", None)
    if isinstance(exit_code, int) and not isinstance(exit_code, bool):
        merged.setdefault("exit_code", exit_code)
    tool = getattr(exc, "tool", None)
    if isinstance(tool, str):
        merged.setdefault("tool", tool)
    if getattr(exc, "timed_out", False):
        merged.setdefault("timed_out", True)
    return merged


def to_envelope(exc: BaseException) -> dict[str, Any]:
    """Build the one JSON error envelope for *exc*.

    Used by :func:`emit`, ``AppError.to_dict``, and ``AppError.to_envelope``
    so the three paths cannot diverge on empty messages or detail handling.
    The detail dict in the result is a copy.
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "error": {
            "code": _code_for(exc),
            "message": message(exc),
            "detail": _detail_for(exc),
        },
    }


def emit(exc: BaseException, *, stream: TextIO | None = None) -> None:
    """Print *exc* as a human message or a JSON envelope.

    *stream* is the injectable output for tests and embedders. The default
    is ``sys.stderr`` in JSON mode and the shared output helper otherwise.
    """
    if json_errors_enabled():
        target = stream if stream is not None else sys.stderr
        payload = to_envelope(exc)
        target.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
        target.flush()
    elif stream is not None:
        stream.write(f"Error: {message(exc)}\n")
        stream.flush()
    else:
        from calpdf import output

        output.error(message(exc))


def fail(exc: BaseException, *, stream: TextIO | None = None) -> NoReturn:
    """Report *exc* and exit with the status from :func:`exit_code_for`."""
    emit(exc, stream=stream)
    raise typer.Exit(exit_code_for(exc))


_T = TypeVar("_T")


def guard(fn: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
    """Call *fn*, converting any failure into the standard error path.

    ``typer.Exit``, ``KeyboardInterrupt``, and ``SystemExit`` pass through so
    commands and the runtime keep their own control flow. Click usage errors
    report ``CALPDF-E002`` and exit with status 2.
    """
    try:
        return fn(*args, **kwargs)
    except (typer.Exit, KeyboardInterrupt, SystemExit):
        raise
    except Exception as exc:  # noqa: BLE001 - the CLI boundary reports failures
        if _is_usage_error(exc):
            emit(CalpdfError(message(exc), code=ErrorCode.ARGUMENT))
            raise typer.Exit(2) from None
        fail(exc)


def fail_with(
    message_text: str,
    code: str | ErrorCode = ErrorCode.UNKNOWN,
    detail: dict[str, Any] | None = None,
) -> NoReturn:
    """Report a coded failure and exit with status 1."""
    fail(CalpdfError(message_text, code=code, detail=detail))


def exit_code_for(exc: BaseException) -> int:
    """Map *exc* to the documented process exit code.

    ``typer.Exit`` keeps its own code. All Click and Typer usage errors
    return 2 with CALPDF-E002. Every other failure is 1.
    """
    if isinstance(exc, typer.Exit):
        return int(exc.exit_code or 0)
    if _is_usage_error(exc):
        return 2
    return 1
