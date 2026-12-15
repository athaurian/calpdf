"""Propose a table of contents for a PDF from its own content.

Every stage is deterministic, and the input PDF is only ever read.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass

from calpdf.common import AppError
from calpdf.textnorm import _PAGE_TOKEN

# ---------------------------------------------------------------------------
# Small data containers
# ---------------------------------------------------------------------------


@dataclass
class TocEntry:
    """One parsed entry from the printed table of contents."""

    title: str
    printed: str
    level: int
    indent: int
    level_source: str = "indent"
    printed_end: str | None = None
    x0: float | None = None
    font_size: float | None = None
    global_level: bool = False


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

_TRAILING_PAGE = re.compile(
    rf"(?P<sep>[\s.·…]+)(?P<num>{_PAGE_TOKEN})"
    rf"(?:\s*[-–—]\s*(?P<end>{_PAGE_TOKEN}))?\s*$",
    re.IGNORECASE,
)
_STRUCTURAL_LABEL = re.compile(
    r"\b(chapter|part|section|book|appendix|unit)\b", re.IGNORECASE
)
_HEADING_NOISE = re.compile(r"^(table of )?contents\b", re.IGNORECASE)
_CONTENTS_LINE = re.compile(
    r"^(?:[ivxlcdm\d]+\s+)?(?:table of )?contents(?:\s+[ivxlcdm\d]+)?$",
    re.IGNORECASE,
)
_WIDE_GAP = re.compile(r"\s{4,}")


def _require(name: str) -> None:
    """Raise a helpful error when a poppler tool is missing."""
    if shutil.which(name) is None:
        raise AppError(
            f"'{name}' was not found on PATH. ToC enrichment needs poppler "
            "(pdftotext, pdftohtml)."
        )
