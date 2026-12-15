"""One page-spec grammar shared by page operations, OCR, and search.

A spec is a comma-separated list of 1-based page numbers and inclusive
ranges, such as ``3,1-2,5``. An open range (``4-``) runs to the last page.
``end`` as a range bound is accepted only where the caller allows it, because
ocrmypdf understands it and the page commands do not.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from calpdf.errors import CalpdfError, ErrorCode

_TOKEN = re.compile(r"^(\d+)(?:-(end|\d*))?$")


def _tokens(spec: str) -> list[str]:
    tokens = [token.strip() for token in spec.split(",")]
    if not spec.strip() or any(not token for token in tokens):
        raise CalpdfError(
            f"Invalid page spec '{spec}': empty element.",
            ErrorCode.ARGUMENT,
            {"pages": spec},
        )
    return tokens


def _parse_token(token: str, page_count: int, allow_end: bool) -> list[int]:
    cleaned = token.replace(" ", "")
    if cleaned == "end":
        if not allow_end:
            raise CalpdfError(
                f"Invalid page spec element '{token}': 'end' is not supported "
                "here, use an open range such as '4-'.",
                ErrorCode.ARGUMENT,
                {"pages": token},
            )
        return [page_count]

    match = _TOKEN.match(cleaned)
    if match is None:
        raise CalpdfError(
            f"Invalid page spec element '{token}'.",
            ErrorCode.ARGUMENT,
            {"pages": token},
        )

    start = int(match.group(1))
    end_text = match.group(2)
    if end_text is None:
        end = start
    elif end_text == "":
        end = page_count
    elif end_text == "end":
        if not allow_end:
            raise CalpdfError(
                f"Invalid page spec element '{token}': 'end' is not supported "
                "here, use an open range such as '4-'.",
                ErrorCode.ARGUMENT,
                {"pages": token},
            )
        end = page_count
    else:
        end = int(end_text)

    if start < 1:
        raise CalpdfError(
            f"Page numbers start at 1, got '{token}'.",
            ErrorCode.ARGUMENT,
            {"pages": token},
        )
    if end < start:
        raise CalpdfError(
            f"Range '{token}' ends before it starts.",
            ErrorCode.ARGUMENT,
            {"pages": token},
        )
    if end > page_count:
        raise CalpdfError(
            f"Page spec element '{token}' is outside the document "
            f"(page count {page_count}).",
            ErrorCode.ARGUMENT,
            {"pages": token, "page_count": page_count},
        )
    return list(range(start, end + 1))


def parse_page_spec(
    spec: str,
    page_count: int,
    *,
    allow_end: bool = False,
    allow_duplicates: bool = True,
    preserve_order: bool = True,
) -> list[int]:
    """Parse *spec* into 1-based page numbers.

    ``allow_end`` additionally accepts ``end`` and ``N-end``. Duplicates are
    kept and order is preserved unless the caller asks otherwise, which is
    what the page extraction commands need.
    """
    if page_count < 1:
        raise CalpdfError("Input PDF has no pages.", ErrorCode.INVALID_PDF)
    pages: list[int] = []
    for token in _tokens(spec):
        pages.extend(_parse_token(token, page_count, allow_end))
    if not allow_duplicates:
        pages = list(dict.fromkeys(pages))
    if not preserve_order:
        pages.sort()
    return pages


def parse_page_spec_groups(spec: str, page_count: int) -> list[list[int]]:
    """Parse *spec* into one page list per comma-separated element."""
    if page_count < 1:
        raise CalpdfError("Input PDF has no pages.", ErrorCode.INVALID_PDF)
    return [_parse_token(token, page_count, False) for token in _tokens(spec)]


def format_page_range(pages: Iterable[int], *, sort: bool = True) -> str:
    """Render page numbers compactly, merging consecutive runs into ranges.

    Sorting and deduplicating is the canonical form used for reports. A
    caller that wants the exact selection order passes ``sort=False``.
    """
    numbers = list(pages)
    if sort:
        numbers = sorted(set(numbers))
    if not numbers:
        return ""
    if min(numbers) < 1:
        raise CalpdfError("Page numbers start at 1.", ErrorCode.ARGUMENT)
    parts: list[str] = []
    start = previous = numbers[0]
    for number in numbers[1:]:
        if number == previous + 1:
            previous = number
            continue
        parts.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = number
    parts.append(str(start) if start == previous else f"{start}-{previous}")
    return ",".join(parts)
