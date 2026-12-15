"""Canonical typed intermediate representation (IR) for extracted documents.

Every extraction stage produces this model or a view of it, every serializer
consumes it, and corrections are patches over it. The contract is the
document-model specification in the ecosystem architecture record.

The model is JSON-serializable with stable keys. ``raw`` holds low-level
primitives (per-character boxes, rules, images, tagged structure) and is
excluded from ``document_hash``, so toggling it never changes a patch base.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from enum import StrEnum
from html import escape
from pathlib import Path
from typing import Any, Literal

import pikepdf
import typer

from calpdf import output
from calpdf.common import atomic_write, validate_input_file, warn_about_recovery
from calpdf.errors import AppError, CalpdfError, ErrorCode
from calpdf.layout import collect_layout
from calpdf.pagemap import _format_page_label, page_label_map
from calpdf.toc import read_toc_from_pdf

Box = tuple[float, float, float, float]


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class BlockKind(StrEnum):
    TITLE = "title"
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST = "list"
    TABLE = "table"
    FORMULA = "formula"
    CAPTION = "caption"
    HEADER = "header"
    FOOTER = "footer"
    FIGURE = "figure"
    OTHER = "other"


class Stage(StrEnum):
    TEXT_LAYER = "text-layer"
    OCR = "ocr"
    PARSE = "parse"
    VLM = "vlm"
    DERIVED = "derived"
    HUMAN = "human"


class DocumentState(StrEnum):
    EXTRACTED = "extracted"
    CORRECTED = "corrected"
    APPROVED = "approved"


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------


def _box_to_json(box: Box | None) -> list[float] | None:
    if box is None:
        return None
    return [float(box[0]), float(box[1]), float(box[2]), float(box[3])]


def _box_from_json(value: Any) -> Box:
    return (float(value[0]), float(value[1]), float(value[2]), float(value[3]))


def _opt_box_from_json(value: Any) -> Box | None:
    if value is None:
        return None
    return _box_from_json(value)


def _put(data: dict[str, Any], key: str, value: Any) -> None:
    """Write an optional field only when it is present."""
    if value is not None:
        data[key] = value


def _opt(data: dict[str, Any], key: str) -> Any:
    return data.get(key)


def canonical_json_value(value: Any) -> str:
    """Canonical JSON: sorted keys, no insignificant whitespace, UTF-8."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


# ---------------------------------------------------------------------------
# Model types
# ---------------------------------------------------------------------------


@dataclass
class Source:
    path: str
    sha256: str
    size_bytes: int
    mime: str
    page_count: int

    def to_json(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "mime": self.mime,
            "page_count": self.page_count,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Source:
        return cls(
            path=data["path"],
            sha256=data["sha256"],
            size_bytes=int(data["size_bytes"]),
            mime=data["mime"],
            page_count=int(data["page_count"]),
        )


@dataclass
class PageLabel:
    from_page: int
    to_page: int
    first: str
    last: str

    def to_json(self) -> dict[str, Any]:
        return {
            "from": self.from_page,
            "to": self.to_page,
            "first": self.first,
            "last": self.last,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> PageLabel:
        return cls(
            from_page=int(data["from"]),
            to_page=int(data["to"]),
            first=data["first"],
            last=data["last"],
        )


@dataclass
class OutlineEntry:
    title: str
    page: int | None = None
    children: list[OutlineEntry] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "page": self.page,
            "children": [child.to_json() for child in self.children],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> OutlineEntry:
        return cls(
            title=data["title"],
            page=None if data.get("page") is None else int(data["page"]),
            children=[
                OutlineEntry.from_json(child) for child in data.get("children", [])
            ],
        )


@dataclass
class DocumentMeta:
    title: str | None = None
    author: str | None = None
    subject: str | None = None
    keywords: str | None = None
    creator: str | None = None
    producer: str | None = None
    creation_date: str | None = None
    mod_date: str | None = None
    pdf_version: str | None = None
    encrypted: bool = False
    tagged: bool = False
    page_labels: list[PageLabel] | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "author": self.author,
            "subject": self.subject,
            "keywords": self.keywords,
            "creator": self.creator,
            "producer": self.producer,
            "creation_date": self.creation_date,
            "mod_date": self.mod_date,
            "pdf_version": self.pdf_version,
            "encrypted": self.encrypted,
            "tagged": self.tagged,
            "page_labels": (
                None
                if self.page_labels is None
                else [label.to_json() for label in self.page_labels]
            ),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> DocumentMeta:
        raw_labels = data.get("page_labels")
        return cls(
            title=_opt(data, "title"),
            author=_opt(data, "author"),
            subject=_opt(data, "subject"),
            keywords=_opt(data, "keywords"),
            creator=_opt(data, "creator"),
            producer=_opt(data, "producer"),
            creation_date=_opt(data, "creation_date"),
            mod_date=_opt(data, "mod_date"),
            pdf_version=_opt(data, "pdf_version"),
            encrypted=bool(data.get("encrypted", False)),
            tagged=bool(data.get("tagged", False)),
            page_labels=(
                None
                if raw_labels is None
                else [PageLabel.from_json(label) for label in raw_labels]
            ),
        )


@dataclass
class CharBox:
    text: str
    bbox: Box
    font: str
    size: float

    def to_json(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "bbox": _box_to_json(self.bbox),
            "font": self.font,
            "size": self.size,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CharBox:
        return cls(
            text=data["text"],
            bbox=_box_from_json(data["bbox"]),
            font=data["font"],
            size=float(data["size"]),
        )


@dataclass
class Rule:
    kind: Literal["line", "rect", "curve"]
    bbox: Box
    line_width: float | None
    stroke: bool
    fill: bool

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "bbox": _box_to_json(self.bbox),
            "line_width": self.line_width,
            "stroke": self.stroke,
            "fill": self.fill,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Rule:
        return cls(
            kind=data["kind"],
            bbox=_box_from_json(data["bbox"]),
            line_width=(
                None if data.get("line_width") is None else float(data["line_width"])
            ),
            stroke=bool(data["stroke"]),
            fill=bool(data["fill"]),
        )


@dataclass
class ImageElement:
    name: str
    bbox: Box
    src_width: int
    src_height: int

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "bbox": _box_to_json(self.bbox),
            "src_width": self.src_width,
            "src_height": self.src_height,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ImageElement:
        return cls(
            name=data["name"],
            bbox=_box_from_json(data["bbox"]),
            src_width=int(data["src_width"]),
            src_height=int(data["src_height"]),
        )


@dataclass
class StructureEntry:
    role: str
    alt: str | None = None
    actual_text: str | None = None
    block: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "alt": self.alt,
            "actual_text": self.actual_text,
            "block": self.block,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> StructureEntry:
        return cls(
            role=data["role"],
            alt=_opt(data, "alt"),
            actual_text=_opt(data, "actual_text"),
            block=_opt(data, "block"),
        )


@dataclass
class RawPage:
    chars: list[CharBox] | None = None
    rules: list[Rule] | None = None
    images: list[ImageElement] | None = None
    structure: list[StructureEntry] | None = None

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        _put(
            data,
            "chars",
            None if self.chars is None else [c.to_json() for c in self.chars],
        )
        _put(
            data,
            "rules",
            None if self.rules is None else [r.to_json() for r in self.rules],
        )
        _put(
            data,
            "images",
            None if self.images is None else [i.to_json() for i in self.images],
        )
        _put(
            data,
            "structure",
            None
            if self.structure is None
            else [entry.to_json() for entry in self.structure],
        )
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RawPage:
        chars = data.get("chars")
        rules = data.get("rules")
        images = data.get("images")
        structure = data.get("structure")
        return cls(
            chars=None if chars is None else [CharBox.from_json(c) for c in chars],
            rules=None if rules is None else [Rule.from_json(r) for r in rules],
            images=None
            if images is None
            else [ImageElement.from_json(i) for i in images],
            structure=(
                None
                if structure is None
                else [StructureEntry.from_json(entry) for entry in structure]
            ),
        )


@dataclass
class Font:
    name: str
    size: float
    weight: int | None = None

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "size": self.size, "weight": self.weight}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Font:
        return cls(
            name=data["name"],
            size=float(data["size"]),
            weight=None if data.get("weight") is None else int(data["weight"]),
        )


@dataclass
class SpanFlags:
    bold: bool = False
    italic: bool = False
    underline: bool = False
    monospace: bool = False
    superscript: bool = False
    subscript: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "bold": self.bold,
            "italic": self.italic,
            "underline": self.underline,
            "monospace": self.monospace,
            "superscript": self.superscript,
            "subscript": self.subscript,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> SpanFlags:
        return cls(
            bold=bool(data.get("bold", False)),
            italic=bool(data.get("italic", False)),
            underline=bool(data.get("underline", False)),
            monospace=bool(data.get("monospace", False)),
            superscript=bool(data.get("superscript", False)),
            subscript=bool(data.get("subscript", False)),
        )


@dataclass
class Span:
    text: str
    bbox: Box
    font: Font
    flags: SpanFlags

    def to_json(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "bbox": _box_to_json(self.bbox),
            "font": self.font.to_json(),
            "flags": self.flags.to_json(),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Span:
        return cls(
            text=data["text"],
            bbox=_box_from_json(data["bbox"]),
            font=Font.from_json(data["font"]),
            flags=SpanFlags.from_json(data["flags"]),
        )


@dataclass
class Line:
    text: str
    bbox: Box
    baseline_y: float
    span_start: int
    span_end: int

    def to_json(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "bbox": _box_to_json(self.bbox),
            "baseline_y": self.baseline_y,
            "span_start": self.span_start,
            "span_end": self.span_end,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Line:
        return cls(
            text=data["text"],
            bbox=_box_from_json(data["bbox"]),
            baseline_y=float(data["baseline_y"]),
            span_start=int(data["span_start"]),
            span_end=int(data["span_end"]),
        )


@dataclass
class TableCell:
    row: int
    col: int
    row_span: int
    col_span: int
    text: str
    header: bool
    bbox: Box | None = None

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "row": self.row,
            "col": self.col,
            "row_span": self.row_span,
            "col_span": self.col_span,
            "text": self.text,
            "header": self.header,
        }
        _put(data, "bbox", _box_to_json(self.bbox))
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TableCell:
        return cls(
            row=int(data["row"]),
            col=int(data["col"]),
            row_span=int(data.get("row_span", 1)),
            col_span=int(data.get("col_span", 1)),
            text=data["text"],
            header=bool(data.get("header", False)),
            bbox=_opt_box_from_json(data.get("bbox")),
        )


@dataclass
class Table:
    rows: int
    cols: int
    cells: list[TableCell] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "rows": self.rows,
            "cols": self.cols,
            "cells": [cell.to_json() for cell in self.cells],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Table:
        return cls(
            rows=int(data["rows"]),
            cols=int(data["cols"]),
            cells=[TableCell.from_json(cell) for cell in data.get("cells", [])],
        )


@dataclass
class Formula:
    latex: str
    display: bool
    confidence: float | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "latex": self.latex,
            "display": self.display,
            "confidence": self.confidence,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Formula:
        return cls(
            latex=data["latex"],
            display=bool(data["display"]),
            confidence=(
                None if data.get("confidence") is None else float(data["confidence"])
            ),
        )


@dataclass
class Figure:
    image_sha256: str | None = None
    caption_block: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "image_sha256": self.image_sha256,
            "caption_block": self.caption_block,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Figure:
        return cls(
            image_sha256=_opt(data, "image_sha256"),
            caption_block=_opt(data, "caption_block"),
        )


@dataclass
class Provenance:
    stage: Stage
    tool: str
    version: str | None = None
    model: str | None = None
    confidence: float | None = None
    derived_from: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "stage": str(self.stage),
            "tool": self.tool,
            "version": self.version,
            "model": self.model,
            "confidence": self.confidence,
            "derived_from": list(self.derived_from),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Provenance:
        return cls(
            stage=Stage(data["stage"]),
            tool=data["tool"],
            version=_opt(data, "version"),
            model=_opt(data, "model"),
            confidence=(
                None if data.get("confidence") is None else float(data["confidence"])
            ),
            derived_from=list(data.get("derived_from", [])),
        )


@dataclass
class Warning:
    code: str
    message: str
    severity: Severity
    page: int | None = None

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "severity": str(self.severity),
        }
        _put(data, "page", self.page)
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Warning:
        return cls(
            code=data["code"],
            message=data["message"],
            severity=Severity(data["severity"]),
            page=None if data.get("page") is None else int(data["page"]),
        )


@dataclass
class Block:
    id: str
    kind: BlockKind
    bbox: Box
    text: str
    provenance: Provenance
    lines: list[Line] | None = None
    spans: list[Span] | None = None
    table: Table | None = None
    formula: Formula | None = None
    figure: Figure | None = None

    def to_json(self, *, include_provenance: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "kind": str(self.kind),
            "bbox": _box_to_json(self.bbox),
            "text": self.text,
        }
        _put(
            data,
            "lines",
            None if self.lines is None else [line.to_json() for line in self.lines],
        )
        _put(
            data,
            "spans",
            None if self.spans is None else [s.to_json() for s in self.spans],
        )
        _put(data, "table", None if self.table is None else self.table.to_json())
        _put(data, "formula", None if self.formula is None else self.formula.to_json())
        _put(data, "figure", None if self.figure is None else self.figure.to_json())
        if include_provenance:
            data["provenance"] = self.provenance.to_json()
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Block:
        lines = data.get("lines")
        spans = data.get("spans")
        table = data.get("table")
        formula = data.get("formula")
        figure = data.get("figure")
        return cls(
            id=data["id"],
            kind=BlockKind(data["kind"]),
            bbox=_box_from_json(data["bbox"]),
            text=data["text"],
            provenance=Provenance.from_json(data["provenance"]),
            lines=None if lines is None else [Line.from_json(line) for line in lines],
            spans=None if spans is None else [Span.from_json(s) for s in spans],
            table=None if table is None else Table.from_json(table),
            formula=None if formula is None else Formula.from_json(formula),
            figure=None if figure is None else Figure.from_json(figure),
        )


@dataclass
class Page:
    id: str
    number: int
    width: float
    height: float
    rotation: Literal[0, 90, 180, 270]
    text: str
    blocks: list[Block]
    warnings: list[Warning]
    label: str | None = None
    crop_box: Box | None = None
    media_box: Box | None = None
    raw: RawPage | None = None

    def to_json(
        self,
        *,
        include_provenance: bool = True,
        include_raw: bool = False,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "number": self.number,
            "label": self.label,
            "width": self.width,
            "height": self.height,
            "rotation": self.rotation,
            "crop_box": _box_to_json(self.crop_box),
            "media_box": _box_to_json(self.media_box),
            "text": self.text,
            "blocks": [
                block.to_json(include_provenance=include_provenance)
                for block in self.blocks
            ],
            "warnings": [warning.to_json() for warning in self.warnings],
        }
        if include_raw and self.raw is not None:
            data["raw"] = self.raw.to_json()
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Page:
        raw = data.get("raw")
        return cls(
            id=data["id"],
            number=int(data["number"]),
            label=_opt(data, "label"),
            width=float(data["width"]),
            height=float(data["height"]),
            rotation=int(data["rotation"]),  # type: ignore[arg-type]
            crop_box=_opt_box_from_json(data.get("crop_box")),
            media_box=_opt_box_from_json(data.get("media_box")),
            text=data["text"],
            blocks=[Block.from_json(block) for block in data.get("blocks", [])],
            raw=None if raw is None else RawPage.from_json(raw),
            warnings=[Warning.from_json(w) for w in data.get("warnings", [])],
        )


@dataclass
class Document:
    id: str
    source: Source
    meta: DocumentMeta
    pages: list[Page]
    state: DocumentState = DocumentState.EXTRACTED
    revision: int = 0
    outline: list[OutlineEntry] = field(default_factory=list)
    warnings: list[Warning] = field(default_factory=list)
    schema_version: int = 1

    def to_json(
        self,
        *,
        include_provenance: bool = True,
        include_raw: bool = False,
        pages: list[int] | None = None,
    ) -> dict[str, Any]:
        selected = self.pages
        if pages is not None:
            wanted = set(pages)
            selected = [page for page in self.pages if page.number in wanted]
        return {
            "schema_version": self.schema_version,
            "id": self.id,
            "state": str(self.state),
            "revision": self.revision,
            "source": self.source.to_json(),
            "meta": self.meta.to_json(),
            "pages": [
                page.to_json(
                    include_provenance=include_provenance,
                    include_raw=include_raw,
                )
                for page in selected
            ],
            "outline": [entry.to_json() for entry in self.outline],
            "warnings": [warning.to_json() for warning in self.warnings],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Document:
        return cls(
            schema_version=int(data.get("schema_version", 1)),
            id=data["id"],
            state=DocumentState(data.get("state", "extracted")),
            revision=int(data.get("revision", 0)),
            source=Source.from_json(data["source"]),
            meta=DocumentMeta.from_json(data["meta"]),
            pages=[Page.from_json(page) for page in data.get("pages", [])],
            outline=[
                OutlineEntry.from_json(entry) for entry in data.get("outline", [])
            ],
            warnings=[Warning.from_json(w) for w in data.get("warnings", [])],
        )


def document_hash(document: Document) -> str:
    """SHA-256 of the canonical document with every ``raw`` key projected out.

    Toggling opt-in raw data never changes the hash, so patch bases and
    determinism checks stay stable.
    """
    payload = document.to_json(include_raw=False)
    for page in payload["pages"]:
        page.pop("raw", None)
    return hashlib.sha256(canonical_json_value(payload).encode("utf-8")).hexdigest()


def canonical_json(document: Document) -> str:
    """Canonical JSON of the full document, including raw when present."""
    payload = document.to_json(include_raw=True)
    return canonical_json_value(payload)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ValidationIssue:
    path: str
    code: str
    message: str

    def to_json(self) -> dict[str, Any]:
        return {"path": self.path, "code": self.code, "message": self.message}


def _valid_box(box: Box) -> bool:
    return box[0] <= box[2] and box[1] <= box[3]


def validate(document: Document) -> list[ValidationIssue]:
    """Check the invariants of the document model.

    Returns every issue found. An empty list means the document is valid.
    """
    issues: list[ValidationIssue] = []

    def add(path: str, code: str, message: str) -> None:
        issues.append(ValidationIssue(path=path, code=code, message=message))

    if document.schema_version != 1:
        add("/schema_version", "MODEL_VERSION", "only schema version 1 is supported")
    if document.revision < 0:
        add("/revision", "MODEL_REVISION", "revision must not be negative")
    expected_id = "doc-" + document.source.sha256[:16]
    if document.id != expected_id:
        add("/id", "MODEL_ID", f"expected {expected_id} from the source hash")

    page_numbers: set[int] = set()
    for index, page in enumerate(document.pages):
        base = f"/pages/{index}"
        if page.number in page_numbers:
            add(f"{base}/number", "MODEL_PAGE_DUPLICATE", "page number repeats")
        page_numbers.add(page.number)
        expected_page_id = f"{document.id}:p{page.number:04d}"
        if page.id != expected_page_id:
            add(f"{base}/id", "MODEL_ID", f"expected {expected_page_id}")
        if page.width <= 0 or page.height <= 0:
            add(f"{base}", "MODEL_GEOMETRY", "page width and height must be positive")
        if page.rotation not in (0, 90, 180, 270):
            add(
                f"{base}/rotation",
                "MODEL_GEOMETRY",
                "rotation must be 0, 90, 180 or 270",
            )

        block_ids: set[str] = set()
        for b_index, block in enumerate(page.blocks):
            b_base = f"{base}/blocks/{b_index}"
            if block.id in block_ids:
                add(f"{b_base}/id", "MODEL_BLOCK_ID", "block id repeats on the page")
            block_ids.add(block.id)
            if not _valid_box(block.bbox):
                add(
                    f"{b_base}/bbox",
                    "MODEL_BBOX",
                    "bbox must satisfy x0 <= x1 and y0 <= y1",
                )
            if block.kind == BlockKind.TABLE and block.table is None:
                add(f"{b_base}", "MODEL_KIND_PAYLOAD", "table block without a table")
            if block.kind == BlockKind.FORMULA:
                if block.formula is None:
                    add(
                        f"{b_base}",
                        "MODEL_KIND_PAYLOAD",
                        "formula block without a formula",
                    )
                elif block.formula.latex and not block.text:
                    add(
                        f"{b_base}/text",
                        "MODEL_FORMULA_TEXT",
                        "formula text must hold the transcription",
                    )
            if block.kind == BlockKind.FIGURE and block.figure is None:
                add(f"{b_base}", "MODEL_KIND_PAYLOAD", "figure block without a figure")
            if block.kind != BlockKind.TABLE and block.table is not None:
                add(
                    f"{b_base}/table",
                    "MODEL_KIND_PAYLOAD",
                    "table on a non-table block",
                )
            if block.kind != BlockKind.FORMULA and block.formula is not None:
                add(
                    f"{b_base}/formula",
                    "MODEL_KIND_PAYLOAD",
                    "formula on a non-formula block",
                )
            if block.kind != BlockKind.FIGURE and block.figure is not None:
                add(
                    f"{b_base}/figure",
                    "MODEL_KIND_PAYLOAD",
                    "figure on a non-figure block",
                )
            if block.lines is not None:
                joined = "\n".join(line.text for line in block.lines)
                if joined != block.text:
                    add(
                        f"{b_base}/text",
                        "MODEL_LINES_TEXT",
                        "block text must equal the joined line texts",
                    )
                for l_index, line in enumerate(block.lines):
                    if block.spans is not None and (
                        line.span_start < 0
                        or line.span_end > len(block.spans)
                        or line.span_start > line.span_end
                    ):
                        add(
                            f"{b_base}/lines/{l_index}",
                            "MODEL_SPAN_RANGE",
                            "line span range is outside the block spans",
                        )
            if block.table is not None:
                issues.extend(_validate_table(block.table, f"{b_base}/table"))

        expected_text = "\n\n".join(
            block.text
            for block in page.blocks
            if block.kind not in (BlockKind.HEADER, BlockKind.FOOTER)
        )
        if page.text != expected_text:
            add(
                f"{base}/text",
                "MODEL_PAGE_TEXT",
                "page text must equal the joined block texts in reading order",
            )
        for w_index, warning in enumerate(page.warnings):
            if warning.page is not None and warning.page != page.number:
                add(
                    f"{base}/warnings/{w_index}/page",
                    "MODEL_WARNING_PAGE",
                    "warning page must match its page",
                )

    return issues


def _validate_table(table: Table, path: str) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if table.rows < 1 or table.cols < 1:
        issues.append(
            ValidationIssue(
                path, "MODEL_TABLE_GRID", "table needs positive rows and cols"
            )
        )
        return issues
    occupied: dict[tuple[int, int], int] = {}
    for index, cell in enumerate(table.cells):
        c_path = f"{path}/cells/{index}"
        if cell.row < 0 or cell.col < 0:
            issues.append(
                ValidationIssue(c_path, "MODEL_TABLE_GRID", "cell position is negative")
            )
            continue
        if cell.row_span < 1 or cell.col_span < 1:
            issues.append(
                ValidationIssue(
                    c_path, "MODEL_TABLE_GRID", "cell span must be at least 1"
                )
            )
            continue
        if (
            cell.row + cell.row_span > table.rows
            or cell.col + cell.col_span > table.cols
        ):
            issues.append(
                ValidationIssue(c_path, "MODEL_TABLE_GRID", "cell exceeds the grid")
            )
            continue
        for row in range(cell.row, cell.row + cell.row_span):
            for col in range(cell.col, cell.col + cell.col_span):
                if (row, col) in occupied:
                    issues.append(
                        ValidationIssue(
                            c_path,
                            "MODEL_TABLE_OVERLAP",
                            f"cell overlaps cell {occupied[(row, col)]}",
                        )
                    )
                occupied[(row, col)] = index
    return issues


# ---------------------------------------------------------------------------
# Serialization views
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class View:
    name: Literal["json", "text", "markdown", "latex", "html"]

    @classmethod
    def json(cls) -> View:
        return cls("json")

    @classmethod
    def text(cls) -> View:
        return cls("text")

    @classmethod
    def markdown(cls) -> View:
        return cls("markdown")

    @classmethod
    def latex(cls) -> View:
        return cls("latex")

    @classmethod
    def html(cls) -> View:
        return cls("html")


@dataclass(frozen=True)
class PageSelection:
    """An explicit 1-based page list, or every page."""

    pages: tuple[int, ...] | None = None

    @classmethod
    def all(cls) -> PageSelection:
        return cls()

    def resolve(self, page_count: int) -> list[int]:
        if self.pages is None:
            return list(range(1, page_count + 1))
        for number in self.pages:
            if number < 1 or number > page_count:
                raise CalpdfError(
                    f"Page {number} is outside 1-{page_count}.",
                    ErrorCode.ARGUMENT,
                    {
                        "page": number,
                        "page_count": page_count,
                        "reason": "page_range",
                    },
                )
        return list(self.pages)


@dataclass
class SerializeOptions:
    pages: PageSelection | None = None
    include_provenance: bool = False
    include_raw: bool = False
    pretty: bool = False
    max_chars: int = 0


_DEFAULT_VIEW = View("json")


def _markdown_table(table: Table) -> str:
    grid = [["" for _ in range(table.cols)] for _ in range(table.rows)]
    for cell in table.cells:
        grid[cell.row][cell.col] = cell.text.replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(grid[0]) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(table.cols)) + " |")
    for row in grid[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _html_table(table: Table) -> str:
    grid: dict[tuple[int, int], TableCell] = {}
    for cell in table.cells:
        grid[(cell.row, cell.col)] = cell
    occupied: set[tuple[int, int]] = set()
    rows: list[str] = []
    for row in range(table.rows):
        cells: list[str] = []
        for col in range(table.cols):
            if (row, col) in occupied:
                continue
            found = grid.get((row, col))
            if found is None:
                cells.append("<td></td>")
                continue
            for r in range(found.row, found.row + found.row_span):
                for c in range(found.col, found.col + found.col_span):
                    occupied.add((r, c))
            attrs = ""
            if found.row_span > 1:
                attrs += f' rowspan="{found.row_span}"'
            if found.col_span > 1:
                attrs += f' colspan="{found.col_span}"'
            tag = "th" if found.header else "td"
            cells.append(f"<{tag}{attrs}>{escape(found.text)}</{tag}>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return "<table>" + "".join(rows) + "</table>"


def _block_markdown(block: Block) -> str | None:
    if block.kind in (BlockKind.HEADER, BlockKind.FOOTER):
        return None
    if block.kind == BlockKind.TITLE:
        return f"# {block.text}"
    if block.kind == BlockKind.HEADING:
        return f"## {block.text}"
    if block.kind == BlockKind.TABLE and block.table is not None:
        return _markdown_table(block.table)
    if block.kind == BlockKind.FORMULA and block.formula is not None:
        if block.formula.display:
            return f"$${block.formula.latex}$$"
        return block.text
    if block.kind == BlockKind.FIGURE:
        caption = ""
        if block.figure is not None and block.figure.caption_block:
            caption = f" (caption {block.figure.caption_block})"
        return f"![figure](figure://{block.id}){caption}"
    return block.text


def _block_html(block: Block) -> str:
    if block.kind == BlockKind.TABLE and block.table is not None:
        return _html_table(block.table)
    return f"<p>{escape(block.text)}</p>"


def _trim(text: str, max_chars: int, marker: str) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    if len(marker) >= max_chars:
        return marker[:max_chars]
    keep = max_chars - len(marker)
    return text[:keep] + marker


def serialize(
    document: Document,
    view: View = _DEFAULT_VIEW,
    *,
    options: SerializeOptions | None = None,
) -> str:
    """Render the document in one of the defined views.

    Pure: it never mutates the document.
    """
    options = options or SerializeOptions()
    page_numbers = (
        None if options.pages is None else options.pages.resolve(len(document.pages))
    )

    if view.name == "json":
        payload = document.to_json(
            include_provenance=options.include_provenance,
            include_raw=options.include_raw,
            pages=page_numbers,
        )
        text = (
            json.dumps(payload, indent=2, ensure_ascii=False)
            if options.pretty
            else canonical_json_value(payload)
        )
        if options.max_chars > 0 and len(text) > options.max_chars:
            payload["warnings"] = list(payload.get("warnings", [])) + [
                Warning(
                    code="SERIALIZE_TRUNCATED",
                    message=f"output cut at {options.max_chars} characters",
                    severity=Severity.WARNING,
                ).to_json()
            ]
            while (
                payload["pages"]
                and len(text := canonical_json_value(payload)) > options.max_chars
            ):
                payload["pages"].pop()
        return text

    pages = document.pages
    if page_numbers is not None:
        wanted = set(page_numbers)
        pages = [page for page in pages if page.number in wanted]

    if view.name == "text":
        return _trim(
            "\f".join(page.text for page in pages),
            options.max_chars,
            "\n[SERIALIZE_TRUNCATED]",
        )
    if view.name == "markdown":
        parts: list[str] = []
        for page in pages:
            for block in page.blocks:
                rendered = _block_markdown(block)
                if rendered:
                    parts.append(rendered)
        return _trim("\n\n".join(parts), options.max_chars, "\n\n> [truncated]")
    if view.name == "latex":
        parts = []
        for page in pages:
            for block in page.blocks:
                if (
                    block.kind == BlockKind.FORMULA
                    and block.formula is not None
                    and block.formula.display
                ):
                    parts.append(
                        "\\begin{equation}\n"
                        + block.formula.latex
                        + "\n\\end{equation}"
                    )
        return _trim("\n\n".join(parts), options.max_chars, "\n% truncated")
    if view.name == "html":
        parts = []
        for page in pages:
            parts.extend(_block_html(block) for block in page.blocks)
        return _trim("".join(parts), options.max_chars, "<!-- truncated -->")
    raise CalpdfError(
        f"Unknown view '{view.name}'.",
        ErrorCode.ARGUMENT,
        {"view": view.name},
    )


# ---------------------------------------------------------------------------
# Text-layer extraction
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _pdf_date(value: Any) -> str | None:
    """Convert a PDF date string (``D:YYYYMMDD...``) to ISO 8601."""
    if value is None:
        return None
    digits = re.sub(r"[^0-9]", "", str(value))[:14]
    if len(digits) < 4:
        return None
    padded = digits.ljust(14, "0")
    year = padded[0:4]
    month = padded[4:6] if padded[4:6] not in ("", "00") else "01"
    day = padded[6:8] if padded[6:8] not in ("", "00") else "01"
    hour = padded[8:10] or "00"
    minute = padded[10:12] or "00"
    second = padded[12:14] or "00"
    return f"{year}-{month}-{day}T{hour}:{minute}:{second}"


def _page_label_ranges(pdf: pikepdf.Pdf) -> list[PageLabel] | None:
    labels_obj = pdf.Root.get("/PageLabels")
    if not isinstance(labels_obj, pikepdf.Dictionary):
        return None
    nums = labels_obj.get("/Nums")
    if nums is None:
        return None
    pairs: list[tuple[int, Any]] = []
    for index in range(0, len(nums) - 1, 2):
        try:
            pairs.append((int(nums[index]), nums[index + 1]))
        except (TypeError, ValueError):
            continue
    pairs.sort()
    total = len(pdf.pages)
    ranges: list[PageLabel] = []
    for position, (start, spec) in enumerate(pairs):
        end = pairs[position + 1][0] if position + 1 < len(pairs) else total
        if not isinstance(spec, pikepdf.Dictionary) or end <= start:
            continue
        style = str(spec.get("/S", ""))
        prefix = str(spec.get("/P", ""))
        start_number = int(spec.get("/St", 1))
        count = min(end, total) - max(start, 0)
        if count <= 0:
            continue
        ranges.append(
            PageLabel(
                from_page=start + 1,
                to_page=start + count,
                first=_format_page_label(style, prefix, start_number),
                last=_format_page_label(style, prefix, start_number + count - 1),
            )
        )
    return ranges or None


def _document_meta(pdf: pikepdf.Pdf) -> DocumentMeta:
    info = pdf.docinfo

    def text(key: str) -> str | None:
        value = info.get(key)
        return None if value is None else str(value)

    version = getattr(pdf, "pdf_version", None)
    return DocumentMeta(
        title=text("/Title"),
        author=text("/Author"),
        subject=text("/Subject"),
        keywords=text("/Keywords"),
        creator=text("/Creator"),
        producer=text("/Producer"),
        creation_date=_pdf_date(info.get("/CreationDate")),
        mod_date=_pdf_date(info.get("/ModDate")),
        pdf_version=None if version is None else str(version),
        encrypted=bool(pdf.is_encrypted),
        tagged=pdf.Root.get("/StructTreeRoot") is not None,
        page_labels=_page_label_ranges(pdf),
    )


def _outline(pdf: pikepdf.Pdf) -> list[OutlineEntry]:
    def convert(entries: list[dict[str, Any]]) -> list[OutlineEntry]:
        return [
            OutlineEntry(
                title=str(entry.get("title", "")),
                page=entry.get("page_number"),
                children=convert(entry.get("children", [])),
            )
            for entry in entries
        ]

    return convert(read_toc_from_pdf(pdf))


def _display_box(box: Any, media: Any, rotation: int) -> Box:
    """Map a PDF box into displayed top-left coordinates."""
    x0, y0, x1, y1 = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
    mx0, my0, mx1, my1 = (
        float(media[0]),
        float(media[1]),
        float(media[2]),
        float(media[3]),
    )
    mapped: list[tuple[float, float]] = []
    for x, y in ((x0, y0), (x0, y1), (x1, y0), (x1, y1)):
        if rotation == 0:
            mapped.append((x - mx0, my1 - y))
        elif rotation == 90:
            mapped.append((y - my0, x - mx0))
        elif rotation == 180:
            mapped.append((mx1 - x, y - my0))
        else:
            mapped.append((my1 - y, mx1 - x))
    xs = [point[0] for point in mapped]
    ys = [point[1] for point in mapped]
    return (min(xs), min(ys), max(xs), max(ys))


def _page_boxes(page: pikepdf.Page, rotation: int) -> tuple[Box | None, Box | None]:
    media = page.mediabox
    media_box = _display_box(media, media, rotation)
    crop_box: Box | None = None
    if "/CropBox" in page.obj:
        crop_box = _display_box(page.cropbox, media, rotation)
    return crop_box, media_box


def _font_flags(name: str) -> SpanFlags:
    lower = name.lower()
    return SpanFlags(
        bold="bold" in lower,
        italic="italic" in lower or "oblique" in lower,
        monospace="mono" in lower or "courier" in lower,
    )


def _font_weight(name: str) -> int | None:
    return 700 if "bold" in name.lower() else None


def _span_from_run(run: list[dict[str, Any]]) -> Span:
    font = str(run[0].get("font") or "")
    size = float(run[0].get("size") or 0.0)
    return Span(
        text="".join(str(char.get("text", "")) for char in run),
        bbox=(
            min(float(char["x"]) for char in run),
            min(float(char["y"]) for char in run),
            max(float(char["x"]) + float(char["width"]) for char in run),
            max(float(char["y"]) + float(char["height"]) for char in run),
        ),
        font=Font(name=font, size=size, weight=_font_weight(font)),
        flags=_font_flags(font),
    )


def _lines_and_spans(
    chars: list[dict[str, Any]], *, line_tolerance: float | None = None
) -> tuple[list[Line], list[Span]]:
    if not chars:
        return [], []
    ordered = sorted(chars, key=lambda char: (float(char["y"]), float(char["x"])))
    groups: list[list[dict[str, Any]]] = []
    for char in ordered:
        center = float(char["y"]) + float(char["height"]) / 2
        height = max(1.0, float(char["height"]))
        for group in groups:
            group_center = sum(
                float(member["y"]) + float(member["height"]) / 2 for member in group
            ) / len(group)
            group_height = max(1.0, max(float(m["height"]) for m in group))
            tolerance = (
                line_tolerance
                if line_tolerance is not None
                else 0.5 * max(height, group_height)
            )
            if abs(center - group_center) <= tolerance:
                group.append(char)
                break
        else:
            groups.append([char])
    groups.sort(
        key=lambda group: (
            min(float(char["y"]) for char in group),
            min(float(char["x"]) for char in group),
        )
    )

    lines: list[Line] = []
    spans: list[Span] = []
    for group in groups:
        group.sort(key=lambda char: float(char["x"]))
        line_start = len(spans)
        run: list[dict[str, Any]] = []
        for char in group:
            font = str(char.get("font") or "")
            size = float(char.get("size") or 0.0)
            if run and (
                str(run[-1].get("font") or "") != font
                or float(run[-1].get("size") or 0.0) != size
            ):
                spans.append(_span_from_run(run))
                run = []
            run.append(char)
        if run:
            spans.append(_span_from_run(run))
        lines.append(
            Line(
                text="".join(str(char.get("text", "")) for char in group),
                bbox=(
                    min(float(char["x"]) for char in group),
                    min(float(char["y"]) for char in group),
                    max(float(char["x"]) + float(char["width"]) for char in group),
                    max(float(char["y"]) + float(char["height"]) for char in group),
                ),
                baseline_y=max(
                    float(char["y"]) + float(char["height"]) for char in group
                ),
                span_start=line_start,
                span_end=len(spans),
            )
        )
    return lines, spans


def _blocks_from_layout_page(entry: dict[str, Any]) -> tuple[list[Block], str]:
    blocks = segment(entry)
    text = "\n\n".join(
        block.text
        for block in blocks
        if block.kind not in (BlockKind.HEADER, BlockKind.FOOTER)
    )
    return blocks, text


_MATH_CHARS = set(
    "\u2211\u222b\u221a\u00b1\u00d7\u00f7\u2264\u2265\u2260\u221e\u03c0\u03b8"
    "\u03b1\u03b2\u03b3\u03b4\u03b5\u03b6\u03b7\u03b9\u03ba\u03bb\u03bc\u03bd"
    "\u03be\u03bf\u03c1\u03c3\u03c4\u03c5\u03c6\u03c7\u03c8\u03c9\u0393\u0394"
    "\u0398\u039b\u039e\u03a0\u03a3\u03a6\u03a8\u03a9\u2202\u2207\u2208\u2209"
    "\u2282\u2283\u222a\u2229\u2192\u2190\u2194\u21d2\u21d4\u2248\u2261\u221d"
    "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u2080\u2081"
    "\u2082\u2083\u2084\u2085\u2086\u2087\u2088\u2089"
)


@dataclass
class SegmentOptions:
    """Knobs for the heuristic segmenter."""

    line_tolerance: float | None = None
    column_gap: float | None = None
    table_rules: bool = True
    heading_ratio: float = 0.9


def _column_boundaries(lines: list[Line], gap: float) -> list[float]:
    ranges = sorted((line.bbox[0], line.bbox[2]) for line in lines)
    merged: list[list[float]] = []
    for x0, x1 in ranges:
        if merged and x0 <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], x1)
        else:
            merged.append([x0, x1])
    return [
        (merged[index][1] + merged[index + 1][0]) / 2
        for index in range(len(merged) - 1)
        if merged[index + 1][0] - merged[index][1] >= gap
    ]


def _column_index(line: Line, boundaries: list[float]) -> int:
    center = (line.bbox[0] + line.bbox[2]) / 2
    return sum(1 for boundary in boundaries if center > boundary)


def _line_size(line: Line, spans: list[Span]) -> float:
    sizes = sorted(span.font.size for span in spans[line.span_start : line.span_end])
    return sizes[len(sizes) // 2] if sizes else 0.0


def _math_share(text: str) -> float:
    visible = [char for char in text if not char.isspace()]
    if not visible:
        return 0.0
    return sum(1 for char in visible if char in _MATH_CHARS) / len(visible)


def _table_payload(raw: dict[str, Any]) -> Table:
    rows: list[list[str | None]] = raw.get("rows", [])
    cols = max((len(row) for row in rows), default=0)
    cells = [
        TableCell(
            row=row_index,
            col=col_index,
            row_span=1,
            col_span=1,
            text="" if value is None else str(value),
            header=False,
        )
        for row_index, row in enumerate(rows)
        for col_index, value in enumerate(row)
    ]
    return Table(rows=max(1, len(rows)), cols=max(1, cols), cells=cells)


def _matching_table(bbox: Box, tables: list[dict[str, Any]]) -> dict[str, Any] | None:
    center_x = (bbox[0] + bbox[2]) / 2
    center_y = (bbox[1] + bbox[3]) / 2
    for table in tables:
        x0, y0 = float(table["x"]), float(table["y"])
        x1 = x0 + float(table["width"])
        y1 = y0 + float(table["height"])
        if x0 <= center_x <= x1 and y0 <= center_y <= y1:
            return table
    return None


def segment(
    entry: dict[str, Any], options: SegmentOptions | None = None
) -> list[Block]:
    """Group a page's characters into ordered blocks.

    The heuristic is deterministic. Lines are grouped by baseline, ordered by
    column, merged into blocks by font size and vertical gap, and labeled by
    table geometry, math density and font size. Reading order is the block
    array order.
    """
    options = options or SegmentOptions()
    chars = entry.get("chars", [])
    if not chars:
        return []
    lines, page_spans = _lines_and_spans(chars, line_tolerance=options.line_tolerance)
    if not lines:
        return []

    widths = sorted(float(char["width"]) for char in chars if float(char["width"]) > 0)
    median_width = widths[len(widths) // 2] if widths else 1.0
    column_gap = (
        options.column_gap if options.column_gap is not None else 1.5 * median_width
    )
    boundaries = _column_boundaries(lines, column_gap)
    sizes = {index: _line_size(line, page_spans) for index, line in enumerate(lines)}
    max_size = max(sizes.values()) if sizes else 0.0

    order = sorted(
        range(len(lines)),
        key=lambda index: (
            _column_index(lines[index], boundaries),
            lines[index].bbox[1],
            lines[index].bbox[0],
        ),
    )

    groups: list[list[int]] = []
    for index in order:
        line = lines[index]
        if groups:
            previous = lines[groups[-1][-1]]
            height = max(1.0, previous.bbox[3] - previous.bbox[1])
            gap = line.bbox[1] - previous.bbox[3]
            if (
                _column_index(line, boundaries) == _column_index(previous, boundaries)
                and abs(sizes[index] - sizes[groups[-1][-1]]) <= 2.0
                and gap < 1.5 * height
            ):
                groups[-1].append(index)
                continue
        groups.append([index])

    tables = entry.get("tables", []) if options.table_rules else []
    blocks: list[Block] = []
    for number, group in enumerate(groups, start=1):
        group_lines = [lines[index] for index in group]
        text = "\n".join(line.text for line in group_lines)
        bbox: Box = (
            min(line.bbox[0] for line in group_lines),
            min(line.bbox[1] for line in group_lines),
            max(line.bbox[2] for line in group_lines),
            max(line.bbox[3] for line in group_lines),
        )
        sizes_in_group = sorted(sizes[index] for index in group)
        size = sizes_in_group[len(sizes_in_group) // 2]
        table_raw = _matching_table(bbox, tables)
        table: Table | None = None
        formula: Formula | None = None
        if table_raw is not None:
            kind = BlockKind.TABLE
            table = _table_payload(table_raw)
        elif _math_share(text) >= 0.3:
            kind = BlockKind.FORMULA
            formula = Formula(latex="", display=False)
        elif (
            max_size > 0
            and max_size - min(sizes.values()) > 2.0
            and size >= options.heading_ratio * max_size
        ):
            kind = BlockKind.TITLE if number == 1 else BlockKind.HEADING
        else:
            kind = BlockKind.PARAGRAPH

        block_spans: list[Span] = []
        block_lines: list[Line] = []
        for line in group_lines:
            start = len(block_spans)
            block_spans.extend(page_spans[line.span_start : line.span_end])
            block_lines.append(
                Line(
                    text=line.text,
                    bbox=line.bbox,
                    baseline_y=line.baseline_y,
                    span_start=start,
                    span_end=len(block_spans),
                )
            )
        blocks.append(
            Block(
                id=f"b{number}",
                kind=kind,
                bbox=bbox,
                text=text,
                lines=block_lines,
                spans=block_spans,
                table=table,
                formula=formula,
                provenance=Provenance(stage=Stage.DERIVED, tool="calpdf"),
            )
        )
    return blocks


def _raw_page(entry: dict[str, Any]) -> RawPage:
    chars = [
        CharBox(
            text=str(char.get("text", "")),
            bbox=(
                float(char["x"]),
                float(char["y"]),
                float(char["x"]) + float(char["width"]),
                float(char["y"]) + float(char["height"]),
            ),
            font=str(char.get("font") or ""),
            size=float(char.get("size") or 0.0),
        )
        for char in entry.get("chars", [])
    ]
    rules = [
        Rule(
            kind=rule["kind"],
            bbox=(
                float(rule["x"]),
                float(rule["y"]),
                float(rule["x"]) + float(rule["width"]),
                float(rule["y"]) + float(rule["height"]),
            ),
            line_width=rule.get("line_width"),
            stroke=bool(rule.get("stroke")),
            fill=bool(rule.get("fill")),
        )
        for rule in entry.get("rules", [])
    ]
    images = [
        ImageElement(
            name=str(image.get("name") or ""),
            bbox=(
                float(image["x"]),
                float(image["y"]),
                float(image["x"]) + float(image["width"]),
                float(image["y"]) + float(image["height"]),
            ),
            src_width=int(image.get("src_width") or 0),
            src_height=int(image.get("src_height") or 0),
        )
        for image in entry.get("images", [])
    ]
    return RawPage(
        chars=chars or None,
        rules=rules or None,
        images=images or None,
    )


def extract_text_layer(
    input_pdf: Path,
    *,
    pages: str | None = None,
    include_raw: bool = False,
) -> Document:
    """Build a Document from the PDF text layer.

    This is the first extraction stage only. Segmentation and model stages are
    defined in the extraction-cascade specification and land later.
    """
    try:
        validate_input_file(input_pdf, label="Input PDF")
    except AppError as exc:
        raise CalpdfError(
            str(exc),
            ErrorCode.INPUT,
            {**exc.detail, "reason": "source_unreadable"},
        ) from exc
    with input_pdf.open("rb") as handle:
        header = handle.read(8192)
    if b"%PDF-" not in header:
        raise CalpdfError(
            f"'{input_pdf}' is not a PDF file",
            ErrorCode.INVALID_PDF,
            {"path": str(input_pdf), "reason": "source_unsupported_mime"},
        )
    layout = collect_layout(input_pdf, pages=pages, tables=False, max_chars=0)
    source_sha = _sha256_file(input_pdf)
    document_id = "doc-" + source_sha[:16]

    with pikepdf.open(input_pdf) as pdf:
        warn_about_recovery(pdf)
        meta = _document_meta(pdf)
        outline = _outline(pdf)
        labels = page_label_map(pdf)
        model_pages: list[Page] = []
        for entry in layout["layout"]:
            number = int(entry["page"])
            rotation = int(entry["rotation"]) % 360
            crop_box, media_box = _page_boxes(pdf.pages[number - 1], rotation)
            blocks, text = _blocks_from_layout_page(entry)
            warnings: list[Warning] = []
            if entry.get("chars_truncated"):
                warnings.append(
                    Warning(
                        code="CHARS_TRUNCATED",
                        message="character cap hit, some glyphs are omitted from raw",
                        severity=Severity.WARNING,
                        page=number,
                    )
                )
            model_pages.append(
                Page(
                    id=f"{document_id}:p{number:04d}",
                    number=number,
                    label=labels.get(number),
                    width=float(entry["width"]),
                    height=float(entry["height"]),
                    rotation=rotation,  # type: ignore[arg-type]
                    crop_box=crop_box,
                    media_box=media_box,
                    text=text,
                    blocks=blocks,
                    raw=_raw_page(entry) if include_raw else None,
                    warnings=warnings,
                )
            )

    return Document(
        id=document_id,
        source=Source(
            path=str(input_pdf.resolve()),
            sha256=source_sha,
            size_bytes=input_pdf.stat().st_size,
            mime="application/pdf",
            page_count=layout["pages"],
        ),
        meta=meta,
        pages=model_pages,
        outline=outline,
        warnings=[
            Warning(
                code="GENERIC",
                message=str(item),
                severity=Severity.WARNING,
            )
            for item in layout.get("warnings", [])
        ],
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    pages: str | None = typer.Option(
        None, "--pages", help="Pages to model, for example '1,4-6'. Default: all."
    ),
    view: str = typer.Option(
        "json",
        "--view",
        help="Output view: json, text, markdown, latex or html.",
    ),
    out: str | None = typer.Option(
        None, "--out", help="Output path, or '-' for stdout. Default: stdout."
    ),
    include_provenance: bool = typer.Option(
        False, "--include-provenance", help="Include block provenance in JSON."
    ),
    include_raw: bool = typer.Option(
        False,
        "--include-raw",
        help="Include raw primitives (characters, rules, images) in JSON.",
    ),
    max_chars: int = typer.Option(
        0, "--max-chars", help="Output cap in characters, 0 for no limit."
    ),
) -> None:
    """Build the canonical document model of a PDF.

    The model carries text, lines, spans, tables, formulas, figures, reading
    order and provenance. Every page gets blocks in reading order. Raw
    primitives are available with --include-raw, and they never affect the
    document hash.
    """
    try:
        document = extract_text_layer(input_pdf, pages=pages, include_raw=include_raw)
        if view not in ("json", "text", "markdown", "latex", "html"):
            raise CalpdfError(
                f"Unknown view '{view}'.",
                ErrorCode.ARGUMENT,
                {"view": view, "valid": ["json", "text", "markdown", "latex", "html"]},
            )
        text = serialize(
            document,
            View(view),  # type: ignore[arg-type]
            options=SerializeOptions(
                include_provenance=include_provenance,
                include_raw=include_raw,
                pretty=True,
                max_chars=max_chars,
            ),
        )
        if out is None or out == "-":
            output.raw(text)
        else:
            target = Path(out)
            atomic_write(
                target,
                lambda temp: temp.write_text(text + "\n", encoding="utf-8"),
            )
            output.info(f"Wrote {target}")
    except typer.Exit:
        raise
    except CalpdfError as exc:
        from calpdf import errors

        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        from calpdf import errors

        errors.emit(exc)
        raise typer.Exit(1) from None
