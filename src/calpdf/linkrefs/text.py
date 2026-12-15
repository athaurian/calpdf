from __future__ import annotations

import re

from calpdf.linkrefs._shared import _LABEL_NAMES
from calpdf.textnorm import _is_caps_line, _is_roman, _number_key

# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------


def _normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Lowercase and collapse whitespace, tracking each char's origin index."""
    chars: list[str] = []
    mapping: list[int] = []
    pending_space = False
    for index, char in enumerate(text):
        if char.isspace():
            pending_space = bool(chars)
            continue
        if pending_space:
            chars.append(" ")
            mapping.append(index)
            pending_space = False
        lowered = char.lower()
        chars.append(lowered if len(lowered) == 1 else char)
        mapping.append(index)
    return "".join(chars), mapping


def _label_name(label: str) -> str:
    """Canonical label for a matched token such as ``fig.`` or ``pp.``."""
    return _LABEL_NAMES.get(label.lower(), label.lower())


def _figure_key(number: str) -> tuple[int, ...] | None:
    """Turn a figure, plate or table number into a comparable tuple."""
    return _number_key(number)


def _page_token_valid(token: str) -> bool:
    """Reject roman-looking words such as ``Mix`` that are not page numbers."""
    if token.isdigit():
        return True
    if re.fullmatch(r"[A-Za-z]-\d{1,4}", token):
        return True
    if re.fullmatch(r"[ivxlcdm]+", token, re.IGNORECASE):
        return _is_roman(token)
    return False


def _reference_is_heading(line: str, match: re.Match[str]) -> bool:
    """True when the match is the label of a heading, not a cross-reference.

    A heading starts its line, is short, and either carries no trailing text,
    is all caps, or continues with a capitalised title. Prose that starts with
    the same label continues in lower case or ends a sentence.
    """
    if line[: match.start()].strip():
        return False
    rest = line[match.end() :].strip()
    if not rest:
        return True
    if _is_caps_line(line):
        return True
    if rest.endswith((".", "?", "!")):
        return False
    if rest[0].islower():
        return False
    words = rest.split()
    return len(words) <= 8 and len(line.strip()) <= 90
