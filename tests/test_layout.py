"""Per-page layout geometry: chars, rules, images and tables."""

import json
from pathlib import Path

import pikepdf
import pytest
from typer.testing import CliRunner

from calpdf.cli import app
from calpdf.common import AppError
from calpdf.errors import CalpdfError, ErrorCode
from calpdf.layout import collect_layout

runner = CliRunner()

PAGE_KEYS = {
    "page",
    "width",
    "height",
    "rotation",
    "text",
    "char_count",
    "chars",
    "chars_truncated",
    "rules",
    "images",
    "tables",
}


# ---------------------------------------------------------------------------
# Fixture builders
# ---------------------------------------------------------------------------


def _font(pdf: pikepdf.Pdf) -> pikepdf.Object:
    return pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name("/Font"),
            Subtype=pikepdf.Name("/Type1"),
            BaseFont=pikepdf.Name("/Helvetica"),
            Encoding=pikepdf.Name("/WinAnsiEncoding"),
        )
    )


def _image(pdf: pikepdf.Pdf) -> pikepdf.Stream:
    width = height = 8
    data = bytes((x * 7 + y * 13) % 256 for y in range(height) for x in range(width))
    image = pdf.make_stream(data)
    image["/Type"] = pikepdf.Name("/XObject")
    image["/Subtype"] = pikepdf.Name("/Image")
    image["/Width"] = width
    image["/Height"] = height
    image["/ColorSpace"] = pikepdf.Name("/DeviceGray")
    image["/BitsPerComponent"] = 8
    return image


def _geometry_pdf(path: Path) -> Path:
    """Two pages: text, a line, rects, a curve, an image and a table grid."""
    pdf = pikepdf.Pdf.new()
    font = _font(pdf)
    image = _image(pdf)

    page = pdf.add_blank_page(page_size=(300, 200))
    page.obj["/Resources"] = pikepdf.Dictionary(
        Font=pikepdf.Dictionary(F1=font),
        XObject=pikepdf.Dictionary(Im0=image),
    )
    page.obj["/Contents"] = pdf.make_stream(
        b"\n".join(
            [
                b"BT /F1 12 Tf 20 170 Td (Hello 2x + 1) Tj ET",
                b"0.5 w 20 160 m 120 160 l S",
                b"1 0 0 RG 2 w 20 140 100 10 re S",
                b"0 0 1 rg 20 120 100 1 re f",
                b"30 100 m 60 130 90 70 120 100 c S",
                b"q 80 0 0 40 200 20 cm /Im0 Do Q",
                b"BT /F1 10 Tf 20 60 Td (A) Tj ET",
                b"BT /F1 10 Tf 120 60 Td (B) Tj ET",
                b"BT /F1 10 Tf 20 40 Td (1) Tj ET",
                b"BT /F1 10 Tf 120 40 Td (2) Tj ET",
                b"0.5 w 15 65 m 180 65 l S 15 55 m 180 55 l S 15 35 m 180 35 l S",
                b"15 30 m 15 70 l S 75 30 m 75 70 l S 120 30 m 120 70 l S",
                b"180 30 m 180 70 l S",
            ]
        )
    )

    second = pdf.add_blank_page(page_size=(612, 792))
    second.obj["/Resources"] = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
    second.obj["/Contents"] = pdf.make_stream(
        b"BT /F1 12 Tf 72 720 Td (Second page) Tj ET"
    )

    pdf.save(path)
    pdf.close()
    return path


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------


class TestCollectLayout:
    def test_json_shape(self, tmp_path: Path):
        result = collect_layout(_geometry_pdf(tmp_path / "layout.pdf"))

        assert result["schema_version"] == 1
        assert result["file"].endswith("layout.pdf")
        assert result["pages"] == 2
        assert set(result) == {
            "schema_version",
            "file",
            "pages",
            "options",
            "layout",
            "warnings",
        }
        assert result["options"] == {
            "pages": None,
            "tables": True,
            "max_chars": 2000,
        }
        assert [entry["page"] for entry in result["layout"]] == [1, 2]
        assert all(set(entry) == PAGE_KEYS for entry in result["layout"])

    def test_chars_carry_geometry_and_font(self, tmp_path: Path):
        result = collect_layout(_geometry_pdf(tmp_path / "layout.pdf"))
        page = result["layout"][0]

        assert page["width"] == 300.0
        assert page["height"] == 200.0
        assert page["rotation"] == 0
        assert "Hello 2x + 1" in page["text"]
        assert page["char_count"] == len(page["chars"])
        first = page["chars"][0]
        assert set(first) == {"text", "x", "y", "width", "height", "size", "font"}
        assert first["text"] == "H"
        assert first["x"] == 20.0
        assert first["y"] > 0
        assert first["width"] > 0
        assert first["size"] == 12.0
        assert first["font"] == "Helvetica"

    def test_drawn_rules_cover_lines_rects_and_curves(self, tmp_path: Path):
        result = collect_layout(_geometry_pdf(tmp_path / "layout.pdf"))
        rules = result["layout"][0]["rules"]

        assert {rule["kind"] for rule in rules} == {"line", "rect", "curve"}
        keys = {
            "kind",
            "x",
            "y",
            "width",
            "height",
            "points",
            "line_width",
            "stroke",
            "fill",
        }
        assert all(set(rule) == keys for rule in rules)

        horizontal = [
            rule for rule in rules if rule["kind"] == "line" and rule["width"] == 100.0
        ]
        assert horizontal and horizontal[0]["height"] == 0.0
        assert horizontal[0]["points"] == [
            [horizontal[0]["x"], horizontal[0]["y"]],
            [horizontal[0]["x"] + 100.0, horizontal[0]["y"]],
        ]

        bar = [
            rule
            for rule in rules
            if rule["kind"] == "rect" and rule["height"] == 1.0 and rule["fill"]
        ]
        assert len(bar) == 1

        assert [(rule["y"], rule["x"]) for rule in rules] == sorted(
            (rule["y"], rule["x"]) for rule in rules
        )

    def test_image_boxes(self, tmp_path: Path):
        result = collect_layout(_geometry_pdf(tmp_path / "layout.pdf"))
        [image] = result["layout"][0]["images"]

        assert set(image) == {
            "name",
            "x",
            "y",
            "width",
            "height",
            "src_width",
            "src_height",
        }
        assert image["name"] == "Im0"
        assert image["width"] == 80.0
        assert image["height"] == 40.0
        assert image["src_width"] == 8
        assert image["src_height"] == 8

    def test_table_cells(self, tmp_path: Path):
        result = collect_layout(_geometry_pdf(tmp_path / "layout.pdf"))
        [table] = result["layout"][0]["tables"]

        assert set(table) == {
            "x",
            "y",
            "width",
            "height",
            "row_count",
            "column_count",
            "rows",
        }
        assert table["row_count"] == 2
        assert table["column_count"] == 3
        assert table["rows"] == [["A", "", "B"], ["1", "", "2"]]

    def test_no_tables_skips_detection(self, tmp_path: Path, monkeypatch):
        calls: list[int] = []

        def fake_find_tables(page, *args, **kwargs):
            calls.append(page.page_number)
            return []

        monkeypatch.setattr("pdfplumber.page.Page.find_tables", fake_find_tables)
        result = collect_layout(_geometry_pdf(tmp_path / "layout.pdf"), tables=False)

        assert calls == []
        assert all(entry["tables"] == [] for entry in result["layout"])
        assert result["options"]["tables"] is False

    def test_page_selection(self, tmp_path: Path):
        result = collect_layout(_geometry_pdf(tmp_path / "layout.pdf"), pages="2")

        assert [entry["page"] for entry in result["layout"]] == [2]
        assert result["options"]["pages"] == "2"

    def test_page_selection_out_of_range(self, tmp_path: Path):
        pdf = _geometry_pdf(tmp_path / "layout.pdf")
        with pytest.raises(CalpdfError) as caught:
            collect_layout(pdf, pages="3")
        assert caught.value.code == ErrorCode.ARGUMENT

    def test_max_chars_truncates(self, tmp_path: Path):
        result = collect_layout(_geometry_pdf(tmp_path / "layout.pdf"), max_chars=3)

        for entry in result["layout"]:
            assert len(entry["chars"]) == 3
            assert entry["chars_truncated"] is True
            assert entry["char_count"] > 3

    def test_max_chars_zero_keeps_every_char(self, tmp_path: Path):
        result = collect_layout(_geometry_pdf(tmp_path / "layout.pdf"), max_chars=0)

        for entry in result["layout"]:
            assert len(entry["chars"]) == entry["char_count"]
            assert entry["chars_truncated"] is False

    def test_max_chars_negative_is_an_error(self, tmp_path: Path):
        pdf = _geometry_pdf(tmp_path / "layout.pdf")
        with pytest.raises(CalpdfError, match="max-chars"):
            collect_layout(pdf, max_chars=-1)

    def test_rotation_is_reported(self, rotated_pdf: Path):
        result = collect_layout(rotated_pdf, pages="1")
        entry = result["layout"][0]

        assert entry["rotation"] == 90
        assert entry["width"] == 792.0
        assert entry["height"] == 612.0

    def test_untagged_pdf_without_content(self, empty_pages_pdf: Path):
        result = collect_layout(empty_pages_pdf)

        assert len(result["layout"]) == 3
        for entry in result["layout"]:
            assert entry["text"] == ""
            assert entry["chars"] == []
            assert entry["rules"] == []
            assert entry["images"] == []
        assert any("No text layer" in warning for warning in result["warnings"])

    def test_scanned_pages_report_images(self, scanned_pdf: Path):
        result = collect_layout(scanned_pdf)

        assert len(result["layout"]) == 3
        for entry in result["layout"]:
            assert entry["char_count"] == 0
            assert len(entry["images"]) == 1
        assert any("No text layer" in warning for warning in result["warnings"])

    def test_missing_file(self, tmp_path: Path):
        with pytest.raises(AppError, match="not found"):
            collect_layout(tmp_path / "missing.pdf")

    def test_zero_pages_is_an_error(self, tmp_path: Path):
        path = tmp_path / "empty.pdf"
        pdf = pikepdf.Pdf.new()
        pdf.save(path)
        pdf.close()

        with pytest.raises(CalpdfError, match="no pages") as caught:
            collect_layout(path)
        assert caught.value.code == ErrorCode.INVALID_PDF

    def test_encrypted_pdf(self, encrypted_pdf: Path):
        with pytest.raises(CalpdfError) as caught:
            collect_layout(encrypted_pdf)
        assert caught.value.code == ErrorCode.ENCRYPTED

    def test_malformed_pdf(self, tmp_path: Path):
        path = tmp_path / "broken.pdf"
        path.write_bytes(b"%PDF-1.4\nthis is not a PDF")

        with pytest.raises(CalpdfError) as caught:
            collect_layout(path)
        assert caught.value.code == ErrorCode.INVALID_PDF


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class TestLayoutCLI:
    def test_json_output(self, tmp_path: Path):
        pdf = _geometry_pdf(tmp_path / "layout.pdf")
        result = runner.invoke(app, ["layout", str(pdf)])

        assert result.exit_code == 0, result.output
        payload = json.loads(result.stdout)
        assert payload["schema_version"] == 1
        assert payload["layout"][0]["tables"][0]["rows"][0] == ["A", "", "B"]

    def test_pages_and_no_tables_options(self, tmp_path: Path):
        pdf = _geometry_pdf(tmp_path / "layout.pdf")
        result = runner.invoke(app, ["layout", str(pdf), "--pages", "2", "--no-tables"])

        assert result.exit_code == 0, result.output
        payload = json.loads(result.stdout)
        assert [entry["page"] for entry in payload["layout"]] == [2]
        assert payload["layout"][0]["tables"] == []
        assert payload["options"]["tables"] is False

    def test_text_output(self, tmp_path: Path):
        pdf = _geometry_pdf(tmp_path / "layout.pdf")
        result = runner.invoke(app, ["layout", str(pdf), "--format", "text"])

        assert result.exit_code == 0, result.output
        assert "2 page(s)" in result.output
        assert "page 1: 300x200 pt" in result.output
        assert "table 1: A |  | B" in result.output

    def test_json_error_envelope(self, tmp_path: Path):
        result = runner.invoke(
            app, ["--json-errors", "layout", str(tmp_path / "missing.pdf")]
        )

        assert result.exit_code == 1
        payload = json.loads(result.output)
        assert payload["error"]["code"] == ErrorCode.INPUT

    def test_missing_pdf(self, tmp_path: Path):
        result = runner.invoke(app, ["layout", str(tmp_path / "nope.pdf")])

        assert result.exit_code == 1
        assert "not found" in result.output
