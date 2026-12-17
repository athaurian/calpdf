"""Capability discovery for front ends such as the pdf-tools plugin.

The command prints one JSON object with the contract version, available
commands, feature flags, and external tools. Front ends read it once per
process instead of guessing from a version number.
"""

from __future__ import annotations

import importlib.metadata
import json
import re
import shutil
import subprocess
from enum import StrEnum
from typing import Any

import typer

from calpdf import output
from calpdf.errors import SCHEMA_VERSION


def command_names() -> tuple[str, ...]:
    """Return every top-level command registered on the CLI, in order.

    The CLI is the single source of truth, so a newly registered command
    appears here without a second list to update. The ``library`` group and
    its subcommands are deliberately excluded. That boundary is part of the
    contract, so front ends must not infer library availability from this
    list.
    """
    from calpdf.cli import app

    names = {command.name for command in app.registered_commands if command.name}
    return tuple(sorted(names))


# Feature flags map contract names to the commands each feature requires. An
# empty tuple means the feature is not implemented yet, so the plugin sees
# ``false`` and degrades instead of invoking a missing command.
_FEATURE_COMMANDS: dict[str, tuple[str, ...]] = {
    "ocr": ("ocr",),
    "ocr_text_layer": ("ocr",),
    "search": ("search",),
    "annotations": ("annotations",),
    "pages": (
        "extract-pages",
        "merge-pages",
        "split-pages",
        "rotate-pages",
        "crop-pages",
    ),
    "forms": ("form-fields", "fill-form"),
    "model": ("model",),
    "layout": ("layout",),
    "images": ("images",),
    "cascade": ("cascade",),
    "correction": ("patch", "review"),
    "encryption": (),
}

# The external tools reported by ``capabilities``, with the argument that
# prints each version.
_EXTERNAL_TOOLS: dict[str, tuple[str, ...]] = {
    "ocrmypdf": ("--version",),
    "tesseract": ("--version",),
    "qpdf": ("--version",),
    "pdftotext": ("-v",),
    "pdftoppm": ("-v",),
    "pdftohtml": ("-v",),
    "pdfimages": ("-v",),
    "gs": ("--version",),
}

_VERSION_PATTERN = re.compile(r"\d+\.\d+(?:\.\d+)?")


class CapabilitiesFormat(StrEnum):
    json = "json"


def _calpdf_version() -> str:
    try:
        return importlib.metadata.version("calpdf")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _tool_version(name: str, args: tuple[str, ...]) -> str | None:
    """Return the version of *name*, or None when it is missing or unparsable."""
    path = shutil.which(name)
    if path is None:
        return None
    try:
        proc = subprocess.run(
            [path, *args],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = f"{proc.stdout}\n{proc.stderr}"
    match = _VERSION_PATTERN.search(text)
    return match.group(0) if match else None


def _features(commands: tuple[str, ...]) -> dict[str, bool]:
    available = set(commands)
    return {
        name: bool(required) and all(cmd in available for cmd in required)
        for name, required in _FEATURE_COMMANDS.items()
    }


def collect_capabilities() -> dict[str, Any]:
    """Build the capability object shared with front ends."""
    commands = command_names()
    return {
        "schema_version": SCHEMA_VERSION,
        "calpdf_version": _calpdf_version(),
        "commands": list(commands),
        "features": _features(commands),
        "external_tools": {
            name: _tool_version(name, args) for name, args in _EXTERNAL_TOOLS.items()
        },
    }


def main(
    fmt: CapabilitiesFormat = typer.Option(
        CapabilitiesFormat.json,
        "--format",
        "-f",
        help="Output format. The contract defines 'json' only.",
    ),
) -> None:
    """Report the contract version, commands, features, and external tools."""
    payload = collect_capabilities()
    output.raw(json.dumps(payload, indent=2, ensure_ascii=False))
