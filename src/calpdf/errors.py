"""Structured error codes and the machine-readable error envelope.

The CLI defaults to human-readable errors. ``--json-errors`` (or the
``CALPDF_JSON_ERRORS`` environment variable) switches to one JSON object per
failure on stderr, which the OpenCode plugin consumes.

Every error type and code lives here. ``calpdf.common`` re-exports the core
names for internal callers, so command modules keep one import site.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, NoReturn, Optional

import typer


class ErrorCode:
    """Stable error codes shared with front ends such as the pdf-tools plugin."""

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
    """Raised when a user-facing operation fails.

    *code* is the stable error code reported by the JSON error envelope, and
    *detail* carries machine-readable context such as the offending path.
    """

    def __init__(
        self,
        message_text: str,
        code: str = ErrorCode.UNKNOWN,
        detail: Optional[dict[str, object]] = None,
    ):
        super().__init__(message_text)
        self.code = code
        self.detail = detail or {}


def message(exc: BaseException) -> str:
    text = str(exc).strip()
    return text if text else exc.__class__.__name__


class CalpdfError(AppError):
    """A failure that carries a stable machine-readable code."""

    def __init__(
        self,
        message_text: str,
        code: str = ErrorCode.UNKNOWN,
        detail: Optional[dict[str, Any]] = None,
    ):
        super().__init__(message_text, code, detail)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": 1,
            "error": {
                "code": self.code,
                "message": str(self),
                "detail": self.detail,
            },
        }


_json_errors = False


def configure(*, json_errors: bool = False) -> None:
    """Enable or disable the JSON error envelope for this process."""
    global _json_errors
    _json_errors = json_errors or os.environ.get("CALPDF_JSON_ERRORS") == "1"


def json_errors_enabled() -> bool:
    # The environment variable is read on every call, so the JSON envelope
    # works even when the CLI never calls configure(). The flag is also read
    # from argv because a usage error aborts before the global callback runs.
    return (
        _json_errors
        or os.environ.get("CALPDF_JSON_ERRORS") == "1"
        or "--json-errors" in sys.argv
    )


def _code_for(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, str):
        return code
    return ErrorCode.UNKNOWN


def _detail_for(exc: BaseException) -> dict[str, Any]:
    detail = getattr(exc, "detail", None)
    merged = dict(detail) if isinstance(detail, dict) else {}
    exit_code = getattr(exc, "exit_code", None)
    if isinstance(exit_code, int):
        merged.setdefault("exitCode", exit_code)
    tool = getattr(exc, "tool", None)
    if isinstance(tool, str):
        merged.setdefault("tool", tool)
    if getattr(exc, "timed_out", False):
        merged.setdefault("timedOut", True)
    return merged


def emit(exc: BaseException) -> None:
    """Print *exc* as a human message or a JSON envelope."""
    if json_errors_enabled():
        payload = {
            "schemaVersion": 1,
            "error": {
                "code": _code_for(exc),
                "message": message(exc),
                "detail": _detail_for(exc),
            },
        }
        sys.stderr.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stderr.flush()
    else:
        from calpdf import output

        output.error(message(exc))


def fail(exc: BaseException) -> NoReturn:
    """Report *exc* and exit with status 1."""
    emit(exc)
    raise typer.Exit(1)


def guard(fn, *args, **kwargs):
    """Call *fn*, converting any failure into the standard error path.

    ``typer.Exit`` passes through so commands keep their own control flow.
    """
    try:
        return fn(*args, **kwargs)
    except typer.Exit:
        raise
    except BaseException as exc:  # noqa: BLE001 - the CLI boundary reports everything
        fail(exc)


def fail_with(
    message_text: str,
    code: str = ErrorCode.UNKNOWN,
    detail: Optional[dict[str, Any]] = None,
) -> NoReturn:
    """Report a coded failure and exit with status 1."""
    fail(CalpdfError(message_text, code=code, detail=detail))


def exit_code_for(exc: BaseException) -> int:
    """Map *exc* to the documented process exit code.

    ``typer.Exit`` keeps its own code, a bad CLI parameter is a usage error
    (2), and every other failure is 1.
    """
    if isinstance(exc, typer.Exit):
        return int(exc.exit_code or 0)
    if isinstance(exc, typer.BadParameter):
        return 2
    return 1
