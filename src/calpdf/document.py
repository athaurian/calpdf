"""Shared PDF document layer.

Poppler output parsing, span and line reconstruction, and page box and
rotation geometry for annotation placement. Cached extraction and poppler
subprocess calls stay in enrich.py, which link-refs reuses.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Optional

import pikepdf

from calpdf.textnorm import _normalize_space


def _has_signature_value(node: object) -> bool:
    """True when a signature field holds an actual signature dictionary.

    An empty field has no ``/V``, while a signed one carries ``/ByteRange``
    and ``/Contents``, which a write would invalidate.
    """
    if not isinstance(node, pikepdf.Dictionary):
        return False
    value = node.get("/V")
    if not isinstance(value, pikepdf.Dictionary):
        return False
    return "/ByteRange" in value or "/Contents" in value


def _collect_signature_fields(node: object, add: Callable[[str], None]) -> None:
    """Walk a field tree and record every signed signature field by name."""
    if not isinstance(node, pikepdf.Dictionary):
        return
    if str(node.get("/FT", "")) == "/Sig":
        if _has_signature_value(node):
            title = node.get("/T")
            add(str(title) if title is not None else "signature field")
        return
    kids = node.get("/Kids")
    if isinstance(kids, pikepdf.Array):
        for kid in kids:
            _collect_signature_fields(kid, add)


def signature_names(pdf: pikepdf.Pdf) -> list[str]:
    """Return the names of the document's signed signature fields.

    Empty signature fields, common in fillable forms, hold no signature and
    do not block a write.
    """
    names: list[str] = []
    seen: set[str] = set()

    def add(name: str) -> None:
        if name not in seen:
            seen.add(name)
            names.append(name)

    perms = pdf.Root.get("/Perms")
    if isinstance(perms, pikepdf.Dictionary) and (
        "/DocMDP" in perms or "/UR3" in perms
    ):
        add("document permissions signature")
    acroform = pdf.Root.get("/AcroForm")
    if isinstance(acroform, pikepdf.Dictionary):
        fields = acroform.get("/Fields")
        if isinstance(fields, pikepdf.Array):
            for field in fields:
                _collect_signature_fields(field, add)
    for page in pdf.pages:
        annots = page.obj.get("/Annots")
        if annots is None:
            continue
        for annot in annots:
            _collect_signature_fields(annot, add)
    return names


@dataclass
class Span:
    """One text run from ``pdftohtml -xml``."""

    page: int
    text: str
    size: float
    bold: bool
    top: float
    left: float
    width: float
    page_height: float


@dataclass
class Line:
    """Spans merged into one visual line.

    ``left`` and ``right`` are the horizontal extent in the same coordinate
    space as :attr:`Span.left`, and default to zero for text-only callers.
    """

    page: int
    text: str
    size: float
    bold: bool
    top: float
    page_height: float
    left: float = 0.0
    right: float = 0.0


def _decode(data: str | bytes) -> str:
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _is_bold(family: str) -> bool:
    """Guess weight from a poppler font family name."""
    lowered = family.lower()
    return any(
        word in lowered
        for word in ("bold", "black", "heavy", "semibold", "demibold", "demi")
    )


def _make_span(
    attrs: dict[str, str],
    text: str,
    page: int,
    page_height: float,
    fonts: dict[str, tuple[float, str]],
) -> Span:
    size, family = fonts.get(attrs.get("font", ""), (0.0, ""))
    return Span(
        page=page,
        text=text,
        size=size,
        bold=_is_bold(family),
        top=float(attrs.get("top", "0") or 0),
        left=float(attrs.get("left", "0") or 0),
        width=float(attrs.get("width", "0") or 0),
        page_height=page_height,
    )


def _parse_span_xml_strict(xml_text: str) -> list[Span]:
    root = ET.fromstring(xml_text)
    spans: list[Span] = []
    fonts: dict[str, tuple[float, str]] = {}
    for page in root.iter("page"):
        number = int(page.get("number", "0") or 0)
        height = float(page.get("height", "0") or 0)
        for spec in page.findall("fontspec"):
            fonts[spec.get("id", "")] = (
                float(spec.get("size", "0") or 0),
                spec.get("family", ""),
            )
        for node in page.findall("text"):
            text = _normalize_space("".join(node.itertext()))
            if not text:
                continue
            attrs = {key: node.get(key, "") for key in ("font", "top", "left", "width")}
            spans.append(_make_span(attrs, text, number, height, fonts))
    return spans


class _SpanXmlParser(HTMLParser):
    """Tolerant fallback for pdftohtml output with crossing tags."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.spans: list[Span] = []
        self._fonts: dict[str, tuple[float, str]] = {}
        self._page = 0
        self._page_height = 0.0
        self._attrs: Optional[dict[str, str]] = None
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "page":
            self._page = int(values.get("number", "0") or 0)
            self._page_height = float(values.get("height", "0") or 0)
        elif tag == "fontspec":
            self._fonts[values.get("id", "")] = (
                float(values.get("size", "0") or 0),
                values.get("family", ""),
            )
        elif tag == "text":
            self._flush()
            self._attrs = values
            self._buffer = []

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, Optional[str]]]
    ) -> None:
        self.handle_starttag(tag, attrs)
        if tag == "text":
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._attrs is not None:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "text":
            self._flush()

    def _flush(self) -> None:
        if self._attrs is None:
            return
        text = _normalize_space("".join(self._buffer))
        if text:
            self.spans.append(
                _make_span(
                    self._attrs, text, self._page, self._page_height, self._fonts
                )
            )
        self._attrs = None
        self._buffer = []


def _parse_span_xml_tolerant(xml_text: str) -> list[Span]:
    parser = _SpanXmlParser()
    parser.feed(xml_text)
    parser.close()
    return parser.spans


def parse_span_xml(xml_text: str) -> list[Span]:
    """Parse ``pdftohtml -xml`` output into text spans.

    Poppler can emit crossing tags on some documents, so a tolerant parser is
    used when the strict XML parser fails.
    """
    if not xml_text.strip():
        return []
    try:
        return _parse_span_xml_strict(xml_text)
    except ET.ParseError:
        return _parse_span_xml_tolerant(xml_text)


def _bbox_span(
    attrs: dict[str, str], text: str, page: int, page_height: float
) -> Optional[Span]:
    try:
        left = float(attrs.get("xMin", "0") or 0)
        top = float(attrs.get("yMin", "0") or 0)
        right = float(attrs.get("xMax", "0") or 0)
        bottom = float(attrs.get("yMax", "0") or 0)
    except ValueError:
        return None
    text = _normalize_space(text)
    if not text:
        return None
    return Span(
        page=page,
        text=text,
        size=max(bottom - top, 0.0),
        bold=False,
        top=top,
        left=left,
        width=max(right - left, 0.0),
        page_height=page_height,
    )


def _parse_bbox_xml_strict(xml_text: str) -> list[Span]:
    root = ET.fromstring(xml_text)
    spans: list[Span] = []
    page = 0
    page_height = 0.0
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag == "page":
            page += 1
            try:
                page_height = float(node.get("height", "0") or 0)
            except ValueError:
                page_height = 0.0
        elif tag == "word":
            span = _bbox_span(node.attrib, node.text or "", page, page_height)
            if span is not None:
                spans.append(span)
    return spans


class _BboxXmlParser(HTMLParser):
    """Tolerant fallback for ``pdftotext -bbox`` output with bad markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.spans: list[Span] = []
        self._page = 0
        self._page_height = 0.0
        self._attrs: Optional[dict[str, str]] = None
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "page":
            self._page += 1
            self._page_height = float(values.get("height", "0") or 0)
        elif tag == "word":
            self._flush()
            self._attrs = values
            self._buffer = []

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, Optional[str]]]
    ) -> None:
        self.handle_starttag(tag, attrs)
        if tag == "word":
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._attrs is not None:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "word":
            self._flush()

    def _flush(self) -> None:
        if self._attrs is None:
            return
        span = _bbox_span(
            self._attrs, "".join(self._buffer), self._page, self._page_height
        )
        if span is not None:
            self.spans.append(span)
        self._attrs = None
        self._buffer = []


def parse_bbox_xml(xml_text: str) -> list[Span]:
    """Parse ``pdftotext -bbox`` output into word spans.

    This is the geometric source for text layers that ``pdftohtml`` drops as
    hidden text, common in scanned books. Word boxes keep their position, so
    layout analysis still works without font size or weight.
    """
    if not xml_text.strip():
        return []
    try:
        return _parse_bbox_xml_strict(xml_text)
    except ET.ParseError:
        parser = _BboxXmlParser()
        parser.feed(xml_text)
        parser.close()
        return parser.spans


def _merge_lines(spans: list[Span]) -> list[Line]:
    """Group spans that sit on the same visual line."""
    groups: dict[tuple[int, int], list[Span]] = {}
    for span in spans:
        key = (span.page, round(span.top / 2))
        groups.setdefault(key, []).append(span)
    lines: list[Line] = []
    for key in sorted(groups):
        group = sorted(groups[key], key=lambda span: span.left)
        text = _normalize_space(" ".join(span.text for span in group))
        if not text:
            continue
        lines.append(
            Line(
                page=key[0],
                text=text,
                size=max(span.size for span in group),
                bold=any(span.bold for span in group),
                top=group[0].top,
                page_height=group[0].page_height,
                left=min(span.left for span in group),
                right=max(span.left + span.width for span in group),
            )
        )
    return lines


_BOLD_SPREAD_PAGES = 3
_SIZE_JITTER_POINTS = 2.0
_SIZE_JITTER_FRACTION = 0.2
_TOP3_SIZE_CONCENTRATION = 0.8


def _spans_degenerate(spans: list[Span]) -> bool:
    """True when span typography carries no usable heading signal.

    Scanned books with an OCR text layer often produce one span per word with
    a different size, a single family, and no bold runs, so font size cannot
    distinguish headings and the caller falls back to line text. The test is
    scale-invariant, a bold spread across three or more pages marks
    born-digital typography, and otherwise the size distribution decides:
    OCR layers are diffuse and jitter within a line, while born-digital
    layouts concentrate on a handful of sizes.
    """
    if not spans:
        return True
    first_page = min(span.page for span in spans)
    bold_pages = {span.page for span in spans if span.bold and span.page != first_page}
    if len(bold_pages) >= _BOLD_SPREAD_PAGES:
        return False
    sizes = Counter(round(span.size, 1) for span in spans if span.size > 0)
    total = sum(sizes.values())
    if total == 0:
        return True
    top3 = sum(count for _, count in sizes.most_common(3)) / total
    lines: dict[tuple[int, int], list[Span]] = {}
    for span in spans:
        lines.setdefault((span.page, round(span.top / 2)), []).append(span)
    multi = 0
    jittery = 0
    for group in lines.values():
        if len(group) < 3:
            continue
        multi += 1
        values = [span.size for span in group if span.size > 0]
        if values and max(values) - min(values) > _SIZE_JITTER_POINTS:
            jittery += 1
    jitter = jittery / multi if multi else 0.0
    return jitter >= _SIZE_JITTER_FRACTION and top3 <= _TOP3_SIZE_CONCENTRATION


@dataclass(frozen=True)
class _PageGeometry:
    """Effective page box and rotation, used to invert pdftohtml coordinates.

    ``rotate`` is a right angle in ``(0, 90, 180, 270)``, or ``None`` for a
    malformed rotation. The box is in unrotated PDF user space.
    """

    left: float
    bottom: float
    right: float
    top: float
    rotate: Optional[int]

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.top - self.bottom

    def visual_size(self) -> tuple[float, float]:
        """Return the width and height of the page as it is displayed."""
        if self.rotate in (90, 270):
            return self.height, self.width
        return self.width, self.height


def _as_float(value: Any) -> Optional[float]:
    """Coerce a PDF numeric object (including numeric strings) to float."""
    try:
        return float(value)
    except (TypeError, ValueError):
        try:
            return float(str(value))
        except (TypeError, ValueError):
            return None


def _inherited_value(page_obj: Any, key: str) -> Any:
    """Read an inheritable page attribute, walking up the page tree."""
    node = page_obj
    for _ in range(32):
        if node is None:
            break
        try:
            value = node.get(key)
        except (AttributeError, TypeError):
            break
        if value is not None:
            return value
        try:
            node = node.get("/Parent")
        except (AttributeError, TypeError):
            break
    return None


def _page_box(page_obj: Any, key: str) -> Optional[tuple[float, float, float, float]]:
    """Return one normalized page box, inherited and with a MediaBox fallback."""
    value = _inherited_value(page_obj, key)
    if value is None and key == "/CropBox":
        value = _inherited_value(page_obj, "/MediaBox")
    if value is None or len(value) < 4:
        return None
    numbers = [_as_float(value[index]) for index in range(4)]
    if any(number is None for number in numbers):
        return None
    x0, y0, x1, y1 = (number or 0.0 for number in numbers)
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _page_geometry(page_obj: Any, box_key: str = "/MediaBox") -> _PageGeometry:
    """Return the effective box and normalized rotation of one page.

    ``/Rotate`` and the page boxes are inheritable. The returned ``rotate`` is
    ``None`` when the value is not a right angle.
    """
    left, bottom, right, top = _page_box(page_obj, box_key) or (
        0.0,
        0.0,
        612.0,
        792.0,
    )
    raw = _inherited_value(page_obj, "/Rotate")
    rotate: Optional[int] = 0
    if raw is not None:
        value = _as_float(raw)
        rotate = None if value is None or value % 90 != 0 else int(value) % 360
    return _PageGeometry(left, bottom, right, top, rotate)


def _visual_to_user(x: float, y: float, geometry: _PageGeometry) -> tuple[float, float]:
    """Map an upright visual point (bottom-left origin, y up) to user space."""
    rotate = geometry.rotate or 0
    if rotate == 90:
        return geometry.right - y, geometry.bottom + x
    if rotate == 180:
        return geometry.right - x, geometry.top - y
    if rotate == 270:
        return geometry.left + y, geometry.top - x
    return geometry.left + x, geometry.bottom + y


def _rect_to_user(
    rect: tuple[float, float, float, float],
    geometry: _PageGeometry,
    scale: float,
) -> tuple[float, float, float, float]:
    """Map a visual rectangle to user space with normalized corners."""
    if scale <= 0:
        scale = 1.0
    xs: list[float] = []
    ys: list[float] = []
    for x, y in ((rect[0], rect[1]), (rect[2], rect[3])):
        user_x, user_y = _visual_to_user(x / scale, y / scale, geometry)
        xs.append(user_x)
        ys.append(user_y)
    return (
        round(min(xs), 2),
        round(min(ys), 2),
        round(max(xs), 2),
        round(max(ys), 2),
    )
