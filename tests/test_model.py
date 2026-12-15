"""Tests for the document model: JSON round trip, hash, validation, views."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from calpdf.cli import app
from calpdf.errors import CalpdfError
from calpdf.model import (
    Block,
    BlockKind,
    CharBox,
    Document,
    DocumentMeta,
    Font,
    Formula,
    Line,
    Page,
    PageSelection,
    Provenance,
    RawPage,
    SerializeOptions,
    Severity,
    Source,
    Span,
    SpanFlags,
    Stage,
    Table,
    TableCell,
    View,
    Warning,
    _display_box,
    _pdf_date,
    canonical_json,
    document_hash,
    extract_text_layer,
    serialize,
    validate,
)

runner = CliRunner()

SHA = "a" * 64
DOC_ID = "doc-" + "a" * 16


def make_document(
    *, text: str = "Hello world", blocks: list[Block] | None = None
) -> Document:
    if blocks is None:
        blocks = [
            Block(
                id="b1",
                kind=BlockKind.PARAGRAPH,
                bbox=(0.0, 0.0, 100.0, 20.0),
                text=text,
                provenance=Provenance(stage=Stage.TEXT_LAYER, tool="pdftotext"),
            )
        ]
    page = Page(
        id=f"{DOC_ID}:p0001",
        number=1,
        width=612.0,
        height=792.0,
        rotation=0,
        text="\n\n".join(
            block.text
            for block in blocks
            if block.kind not in (BlockKind.HEADER, BlockKind.FOOTER)
        ),
        blocks=blocks,
        warnings=[],
    )
    return Document(
        id=DOC_ID,
        source=Source(
            path="/tmp/a.pdf",
            sha256=SHA,
            size_bytes=10,
            mime="application/pdf",
            page_count=1,
        ),
        meta=DocumentMeta(),
        pages=[page],
    )


def codes(document: Document) -> set[str]:
    return {issue.code for issue in validate(document)}


# ---------------------------------------------------------------------------
# JSON round trip
# ---------------------------------------------------------------------------


def test_round_trip_is_byte_identical() -> None:
    document = make_document()
    payload = document.to_json()
    again = Document.from_json(json.loads(json.dumps(payload))).to_json()
    assert again == payload


def test_schema_version_key_is_snake_case() -> None:
    payload = make_document().to_json()
    assert payload["schema_version"] == 1
    assert "schemaVersion" not in payload


def test_warning_page_is_omitted_when_absent() -> None:
    document = make_document()
    document.pages[0].warnings.append(
        Warning(code="TEXT_LAYER_MISSING", message="no text", severity=Severity.INFO)
    )
    payload = document.pages[0].to_json()
    assert "page" not in payload["warnings"][0]


def test_optional_fields_are_omitted() -> None:
    payload = make_document().to_json()
    page = payload["pages"][0]
    assert "raw" not in page
    block = page["blocks"][0]
    assert "table" not in block
    assert "lines" not in block


def test_required_nullable_fields_are_present() -> None:
    payload = make_document().to_json()
    assert payload["meta"]["page_labels"] is None
    assert payload["pages"][0]["label"] is None
    assert payload["pages"][0]["crop_box"] is None


def test_raw_round_trips() -> None:
    document = make_document()
    document.pages[0].raw = RawPage(
        chars=[CharBox(text="H", bbox=(0.0, 0.0, 5.0, 5.0), font="F", size=10.0)]
    )
    payload = document.to_json(include_raw=True)
    assert "raw" in payload["pages"][0]
    loaded = Document.from_json(payload)
    assert loaded.pages[0].raw is not None
    assert loaded.pages[0].raw.chars is not None
    assert loaded.pages[0].raw.chars[0].text == "H"


def test_provenance_can_be_omitted_from_output() -> None:
    payload = make_document().to_json(include_provenance=False)
    assert "provenance" not in payload["pages"][0]["blocks"][0]


# ---------------------------------------------------------------------------
# Hash
# ---------------------------------------------------------------------------


def test_document_hash_ignores_raw() -> None:
    document = make_document()
    without_raw = document_hash(document)
    document.pages[0].raw = RawPage(
        chars=[CharBox(text="H", bbox=(0.0, 0.0, 5.0, 5.0), font="F", size=10.0)]
    )
    assert document_hash(document) == without_raw


def test_document_hash_changes_with_content() -> None:
    assert document_hash(make_document(text="one")) != document_hash(
        make_document(text="two")
    )


def test_canonical_json_includes_raw_and_is_deterministic() -> None:
    document = make_document()
    assert canonical_json(document) == canonical_json(document)
    document.pages[0].raw = RawPage(rules=[])
    assert '"raw"' in canonical_json(document)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_valid_document_has_no_issues() -> None:
    assert validate(make_document()) == []


def test_bad_document_id() -> None:
    document = make_document()
    document.id = "doc-ffffffffffffffff"
    assert "MODEL_ID" in codes(document)


def test_duplicate_block_id() -> None:
    block = Block(
        id="b1",
        kind=BlockKind.PARAGRAPH,
        bbox=(0.0, 0.0, 10.0, 10.0),
        text="x",
        provenance=Provenance(stage=Stage.TEXT_LAYER, tool="t"),
    )
    document = make_document(blocks=[block, Block(**{**block.__dict__})])
    assert "MODEL_BLOCK_ID" in codes(document)


def test_page_text_mismatch() -> None:
    document = make_document()
    document.pages[0].text = "wrong"
    assert "MODEL_PAGE_TEXT" in codes(document)


def test_invalid_bbox() -> None:
    document = make_document()
    document.pages[0].blocks[0].bbox = (10.0, 0.0, 0.0, 10.0)
    assert "MODEL_BBOX" in codes(document)


def test_lines_must_join_to_text() -> None:
    document = make_document()
    block = document.pages[0].blocks[0]
    block.lines = [
        Line(
            text="Hello",
            bbox=(0.0, 0.0, 10.0, 10.0),
            baseline_y=5.0,
            span_start=0,
            span_end=0,
        )
    ]
    assert "MODEL_LINES_TEXT" in codes(document)


def test_formula_block_requires_text() -> None:
    block = Block(
        id="b1",
        kind=BlockKind.FORMULA,
        bbox=(0.0, 0.0, 10.0, 10.0),
        text="",
        formula=Formula(latex="x^2", display=True),
        provenance=Provenance(stage=Stage.VLM, tool="texify"),
    )
    assert "MODEL_FORMULA_TEXT" in codes(make_document(blocks=[block]))


def test_table_block_requires_table() -> None:
    block = Block(
        id="b1",
        kind=BlockKind.TABLE,
        bbox=(0.0, 0.0, 10.0, 10.0),
        text="",
        provenance=Provenance(stage=Stage.DERIVED, tool="calpdf"),
    )
    assert "MODEL_KIND_PAYLOAD" in codes(make_document(blocks=[block]))


def test_overlapping_table_cells() -> None:
    table = Table(
        rows=1,
        cols=1,
        cells=[
            TableCell(row=0, col=0, row_span=1, col_span=1, text="a", header=False),
            TableCell(row=0, col=0, row_span=1, col_span=1, text="b", header=False),
        ],
    )
    block = Block(
        id="b1",
        kind=BlockKind.TABLE,
        bbox=(0.0, 0.0, 10.0, 10.0),
        text="a b",
        table=table,
        provenance=Provenance(stage=Stage.DERIVED, tool="calpdf"),
    )
    assert "MODEL_TABLE_OVERLAP" in codes(make_document(blocks=[block]))


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


def test_json_view_is_canonical() -> None:
    document = make_document()
    text = serialize(
        document, View.json(), options=SerializeOptions(include_provenance=True)
    )
    assert text == canonical_json(document)


def test_pretty_json_view() -> None:
    text = serialize(
        make_document(), View.json(), options=SerializeOptions(pretty=True)
    )
    assert text.startswith("{\n")
    assert json.loads(text)["id"] == DOC_ID


def test_text_view_joins_pages_with_form_feed() -> None:
    document = make_document()
    document.pages.append(
        Page(
            id=f"{DOC_ID}:p0002",
            number=2,
            width=612.0,
            height=792.0,
            rotation=0,
            text="second",
            blocks=[],
            warnings=[],
        )
    )
    assert serialize(document, View.text()) == "Hello world\fsecond"


def test_markdown_view_maps_kinds() -> None:
    blocks = [
        Block(
            id="b1",
            kind=BlockKind.TITLE,
            bbox=(0.0, 0.0, 10.0, 10.0),
            text="Title",
            provenance=Provenance(stage=Stage.DERIVED, tool="calpdf"),
        ),
        Block(
            id="b2",
            kind=BlockKind.HEADER,
            bbox=(0.0, 0.0, 10.0, 10.0),
            text="head",
            provenance=Provenance(stage=Stage.DERIVED, tool="calpdf"),
        ),
    ]
    text = serialize(make_document(blocks=blocks), View.markdown())
    assert text == "# Title"


def test_latex_view_only_display_formulas() -> None:
    blocks = [
        Block(
            id="b1",
            kind=BlockKind.FORMULA,
            bbox=(0.0, 0.0, 10.0, 10.0),
            text="x",
            formula=Formula(latex="x^2", display=True),
            provenance=Provenance(stage=Stage.VLM, tool="texify"),
        ),
        Block(
            id="b2",
            kind=BlockKind.FORMULA,
            bbox=(0.0, 0.0, 10.0, 10.0),
            text="y",
            formula=Formula(latex="y", display=False),
            provenance=Provenance(stage=Stage.VLM, tool="texify"),
        ),
    ]
    text = serialize(make_document(blocks=blocks), View.latex())
    assert text.count("\\begin{equation}") == 1
    assert "x^2" in text


def test_html_view_renders_tables():
    table = Table(
        rows=2,
        cols=1,
        cells=[
            TableCell(row=0, col=0, row_span=1, col_span=1, text="h", header=True),
            TableCell(row=1, col=0, row_span=1, col_span=1, text="v", header=False),
        ],
    )
    block = Block(
        id="b1",
        kind=BlockKind.TABLE,
        bbox=(0.0, 0.0, 10.0, 10.0),
        text="h v",
        table=table,
        provenance=Provenance(stage=Stage.DERIVED, tool="calpdf"),
    )
    html = serialize(make_document(blocks=[block]), View.html())
    assert html == "<table><tr><th>h</th></tr><tr><td>v</td></tr></table>"


def test_page_selection_filters_and_validates() -> None:
    document = make_document()
    text = serialize(
        document, View.text(), options=SerializeOptions(pages=PageSelection((1,)))
    )
    assert text == "Hello world"
    with pytest.raises(CalpdfError):
        serialize(
            document, View.text(), options=SerializeOptions(pages=PageSelection((2,)))
        )


def test_max_chars_trims_text_view() -> None:
    text = serialize(
        make_document(text="x" * 100),
        View.text(),
        options=SerializeOptions(max_chars=20),
    )
    assert len(text) == 20
    assert text.startswith("\n[SERIALIZE")


def test_max_chars_keeps_json_valid() -> None:
    document = make_document(text="x" * 200)
    document.pages.append(
        Page(
            id=f"{DOC_ID}:p0002",
            number=2,
            width=612.0,
            height=792.0,
            rotation=0,
            text="y" * 200,
            blocks=[
                Block(
                    id="b1",
                    kind=BlockKind.PARAGRAPH,
                    bbox=(0.0, 0.0, 10.0, 10.0),
                    text="y" * 200,
                    provenance=Provenance(stage=Stage.TEXT_LAYER, tool="pdftotext"),
                )
            ],
            warnings=[],
        )
    )
    text = serialize(document, View.json(), options=SerializeOptions(max_chars=400))
    payload = json.loads(text)
    assert len(payload["pages"]) == 1
    assert payload["warnings"][-1]["code"] == "SERIALIZE_TRUNCATED"


def test_spans_round_trip() -> None:
    document = make_document()
    block = document.pages[0].blocks[0]
    block.spans = [
        Span(
            text="Hello",
            bbox=(0.0, 0.0, 10.0, 10.0),
            font=Font(name="F", size=10.0),
            flags=SpanFlags(bold=True),
        )
    ]
    payload = document.to_json()
    loaded = Document.from_json(json.loads(json.dumps(payload)))
    assert loaded.pages[0].blocks[0].spans is not None
    assert loaded.pages[0].blocks[0].spans[0].flags.bold is True


# ---------------------------------------------------------------------------
# Text-layer extraction and CLI
# ---------------------------------------------------------------------------


def test_extract_text_layer(sample_pdf: Path) -> None:
    document = extract_text_layer(sample_pdf)
    assert len(document.pages) == 3
    assert all(page.blocks for page in document.pages)
    assert validate(document) == []
    assert document.source.page_count == 3


def test_extract_missing_source_is_source_unreadable(tmp_path: Path) -> None:
    with pytest.raises(CalpdfError) as caught:
        extract_text_layer(tmp_path / "missing.pdf")
    assert caught.value.code == "CALPDF-E001"
    assert caught.value.detail["reason"] == "source_unreadable"
    assert caught.value.detail["path"] == str(tmp_path / "missing.pdf")


def test_extract_non_pdf_is_source_unsupported_mime(tmp_path: Path) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("plain text, not a pdf", encoding="utf-8")
    with pytest.raises(CalpdfError) as caught:
        extract_text_layer(source)
    assert caught.value.code == "CALPDF-E003"
    assert caught.value.detail["reason"] == "source_unsupported_mime"
    assert caught.value.detail["path"] == str(source)


def test_patch_error_reason_override() -> None:
    from calpdf.patch import PatchError

    exc = PatchError("PATCH_INVALID", "invalid", reason="model_invalid")
    assert exc.detail["reason"] == "model_invalid"
    versioned = PatchError(
        "PATCH_INVALID", "invalid", reason="model_version_unsupported"
    )
    assert versioned.detail["reason"] == "model_version_unsupported"


def test_patch_domain_codes_carry_detail_reason() -> None:
    from calpdf.patch import PatchError

    for domain_code, reason in [
        ("MODEL_BASE_MISMATCH", "model_base_mismatch"),
        ("MODEL_STATE_INVALID", "model_state_invalid"),
    ]:
        exc = PatchError(domain_code, "blocked")
        assert exc.code == "CALPDF-E008"
        assert exc.detail["reason"] == reason


def test_extract_page_selection(sample_pdf: Path) -> None:
    document = extract_text_layer(sample_pdf, pages="2")
    assert [page.number for page in document.pages] == [2]
    assert document.source.page_count == 3


def test_extract_raw_is_unhashed(sample_pdf: Path) -> None:
    plain = extract_text_layer(sample_pdf)
    with_raw = extract_text_layer(sample_pdf, include_raw=True)
    assert with_raw.pages[0].raw is not None
    assert with_raw.pages[0].raw.chars
    assert document_hash(with_raw) == document_hash(plain)


def test_model_command_writes_file(sample_pdf: Path, tmp_path: Path) -> None:
    target = tmp_path / "model.json"
    result = runner.invoke(app, ["model", str(sample_pdf), "--out", str(target)])
    assert result.exit_code == 0, result.output
    payload = json.loads(target.read_text())
    assert payload["schema_version"] == 1
    assert len(payload["pages"]) == 3


def test_model_command_text_view(sample_pdf: Path) -> None:
    result = runner.invoke(app, ["model", str(sample_pdf), "--view", "text"])
    assert result.exit_code == 0, result.output
    assert "Page 1" in result.output


def test_model_command_rejects_unknown_view(sample_pdf: Path) -> None:
    result = runner.invoke(app, ["model", str(sample_pdf), "--view", "nope"])
    assert result.exit_code == 1


def test_display_box_rotation() -> None:
    media = (0, 0, 100, 200)
    assert _display_box((0, 0, 100, 200), media, 0) == (0, 0, 100, 200)
    assert _display_box((0, 0, 100, 200), media, 90) == (0, 0, 200, 100)


def test_pdf_date_conversion() -> None:
    assert _pdf_date("D:20240102030405Z") == "2024-01-02T03:04:05"
    assert _pdf_date("D:2024") == "2024-01-01T00:00:00"
    assert _pdf_date(None) is None
