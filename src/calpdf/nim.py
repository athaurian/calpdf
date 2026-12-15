"""Compatibility shim for the shared NIM client.

The client moved to the sibling ``nim-client`` package under ecosystem
ADR 0017. This module re-exports the public names so existing
``calpdf.nim`` importers keep working. The shim stays until the next
calpdf contract major version.
"""

from __future__ import annotations

import time

from nimclient import (
    DEFAULT_PARSE_URL,
    DocumentClient,
    NimClient,
    NimError,
    ParseOutcome,
    image_part,
    image_part_data,
    parse_json_reply,
    parse_json_reply_detailed,
    text_part,
)

__all__ = [
    "DEFAULT_PARSE_URL",
    "DocumentClient",
    "NimClient",
    "NimError",
    "ParseOutcome",
    "image_part",
    "image_part_data",
    "parse_json_reply",
    "parse_json_reply_detailed",
    "text_part",
    "time",
]
