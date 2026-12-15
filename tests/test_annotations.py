import json
from pathlib import Path

import pikepdf
import pytest
import typer
from typer.testing import CliRunner

from calpdf.annotations import collect_annotations
from calpdf.annotations import main as annotations_command
from calpdf.common import AppError

app = typer.Typer()
app.command("annotations")(annotations_command)
runner = CliRunner()


def make_blank_pdf(path: Path, pages: int = 1) -> Path:
    pdf = pikepdf.Pdf.new()
    for _ in range(pages):
        pdf.add_blank_page(page_size=(612, 792))
    pdf.save(path)
    pdf.close()
    return path


def make_annotated_pdf(path: Path) -> Path:
    """One page with a hidden text note, a popup, a link, a widget, and a reply."""
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(612, 792))

    text = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Annot"),
                "/Subtype": pikepdf.Name("/Text"),
                "/Rect": pikepdf.Array([10, 20, 30, 40]),
                "/Contents": pikepdf.String("A note"),
                "/T": pikepdf.String("Alice"),
                "/NM": pikepdf.String("note-1"),
                "/F": 2,
            }
        )
    )
    popup = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Annot"),
                "/Subtype": pikepdf.Name("/Popup"),
                "/Rect": pikepdf.Array([10, 20, 30, 40]),
                "/Parent": text,
            }
        )
    )
    text["/Popup"] = popup

    link = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Annot"),
                "/Subtype": pikepdf.Name("/Link"),
                "/Rect": pikepdf.Array([100, 100, 200, 120]),
                "/A": pikepdf.Dictionary(
                    {
                        "/S": pikepdf.Name("/URI"),
                        "/URI": pikepdf.String("https://example.com"),
                    }
                ),
            }
        )
    )
    widget = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Annot"),
                "/Subtype": pikepdf.Name("/Widget"),
                "/Rect": pikepdf.Array([50, 50, 150, 70]),
                "/FT": pikepdf.Name("/Tx"),
                "/T": pikepdf.String("field-1"),
            }
        )
    )
    reply = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Annot"),
                "/Subtype": pikepdf.Name("/Text"),
                "/Rect": pikepdf.Array([10, 20, 30, 40]),
                "/Contents": pikepdf.String("A reply"),
                "/IRT": text,
            }
        )
    )

    page.obj["/Annots"] = pdf.make_indirect(pikepdf.Array([text, link, widget, reply]))
    pdf.Root["/AcroForm"] = pdf.make_indirect(
        pikepdf.Dictionary({"/Fields": pikepdf.Array([widget])})
    )
    pdf.save(path)
    pdf.close()
    return path


def make_malformed_pdf(path: Path) -> Path:
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(612, 792))
    valid = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Subtype": pikepdf.Name("/Text"),
                "/Rect": pikepdf.Array([0, 0, 10, 10]),
            }
        )
    )
    page.obj["/Annots"] = pikepdf.Array(
        [
            pikepdf.String("junk"),
            5,
            valid,
            pikepdf.Dictionary({"/Rect": pikepdf.Array([0, 0, 10, 10])}),
        ]
    )
    broken = pdf.add_blank_page(page_size=(612, 792))
    broken.obj["/Annots"] = pikepdf.Dictionary({"/X": 1})
    pdf.save(path)
    pdf.close()
    return path


class TestCollectAnnotations:
    def test_no_annotations(self, tmp_path: Path):
        pdf = make_blank_pdf(tmp_path / "plain.pdf")
        result = collect_annotations(pdf)
        assert result["annotations"] == []
        assert result["warnings"] == []
        assert result["pages"] == 1

    def test_text_annotation(self, tmp_path: Path):
        pdf = make_annotated_pdf(tmp_path / "annots.pdf")
        result = collect_annotations(pdf)
        note = result["annotations"][0]
        assert note["subtype"] == "Text"
        assert note["page"] == 1
        assert note["rect"] == [10.0, 20.0, 30.0, 40.0]
        assert note["contents"] == "A note"
        assert note["author"] == "Alice"
        assert note["name"] == "note-1"
        assert note["flags"] == 2
        assert note["is_widget"] is False
        assert note["relation"]["type"] == "popup"
        assert note["relation"]["subtype"] == "Popup"
        assert note["relation"]["object"].endswith(" R")

    def test_link_annotation(self, tmp_path: Path):
        pdf = make_annotated_pdf(tmp_path / "annots.pdf")
        link = collect_annotations(pdf)["annotations"][1]
        assert link["subtype"] == "Link"
        assert link["contents"] is None
        assert link["relation"] is None

    def test_widget_excluded_by_default(self, tmp_path: Path):
        pdf = make_annotated_pdf(tmp_path / "annots.pdf")
        result = collect_annotations(pdf)
        assert [annot["subtype"] for annot in result["annotations"]] == [
            "Text",
            "Link",
            "Text",
        ]

    def test_widget_included_on_request(self, tmp_path: Path):
        pdf = make_annotated_pdf(tmp_path / "annots.pdf")
        result = collect_annotations(pdf, include_widgets=True)
        assert [annot["subtype"] for annot in result["annotations"]] == [
            "Text",
            "Link",
            "Widget",
            "Text",
        ]
        widget = result["annotations"][2]
        assert widget["is_widget"] is True
        assert widget["author"] == "field-1"

    def test_hidden_flag_reported(self, tmp_path: Path):
        pdf = make_annotated_pdf(tmp_path / "annots.pdf")
        note = collect_annotations(pdf)["annotations"][0]
        assert note["flags"] == 2

    def test_irt_relation(self, tmp_path: Path):
        pdf = make_annotated_pdf(tmp_path / "annots.pdf")
        reply = collect_annotations(pdf)["annotations"][-1]
        assert reply["relation"]["type"] == "irt"
        assert reply["relation"]["subtype"] == "Text"
        assert reply["relation"]["name"] == "note-1"

    def test_malformed_entries_warn_and_skip(self, tmp_path: Path):
        pdf = make_malformed_pdf(tmp_path / "broken.pdf")
        result = collect_annotations(pdf)
        assert [annot["subtype"] for annot in result["annotations"]] == ["Text"]
        assert len(result["warnings"]) == 3
        assert any("not a dictionary" in warning for warning in result["warnings"])
        assert any("no /Subtype" in warning for warning in result["warnings"])

    def test_page_filter(self, tmp_path: Path):
        pdf = pikepdf.Pdf.new()
        for _ in range(2):
            page = pdf.add_blank_page(page_size=(612, 792))
            page.obj["/Annots"] = pikepdf.Array(
                [
                    pdf.make_indirect(
                        pikepdf.Dictionary(
                            {
                                "/Subtype": pikepdf.Name("/Text"),
                                "/Rect": pikepdf.Array([0, 0, 10, 10]),
                            }
                        )
                    )
                ]
            )
        pdf.save(tmp_path / "two.pdf")
        pdf.close()

        result = collect_annotations(tmp_path / "two.pdf", pages="2")
        assert [annot["page"] for annot in result["annotations"]] == [2]

    def test_page_filter_out_of_bounds(self, tmp_path: Path):
        pdf = make_blank_pdf(tmp_path / "plain.pdf")
        with pytest.raises(AppError, match="outside the document"):
            collect_annotations(pdf, pages="3")

    def test_json_shape(self, tmp_path: Path):
        pdf = make_annotated_pdf(tmp_path / "annots.pdf")
        result = collect_annotations(pdf)
        assert result["schema_version"] == 1
        assert set(result) == {
            "schema_version",
            "file",
            "pages",
            "annotations",
            "warnings",
        }
        assert set(result["annotations"][0]) == {
            "subtype",
            "page",
            "rect",
            "contents",
            "author",
            "name",
            "flags",
            "is_widget",
            "relation",
        }


class TestAnnotationsCLI:
    def test_json_output(self, tmp_path: Path):
        pdf = make_annotated_pdf(tmp_path / "annots.pdf")
        result = runner.invoke(app, [str(pdf)])
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert data["schema_version"] == 1
        assert data["annotations"][0]["subtype"] == "Text"

    def test_text_output(self, tmp_path: Path):
        pdf = make_annotated_pdf(tmp_path / "annots.pdf")
        result = runner.invoke(app, [str(pdf), "--format", "text"])
        assert result.exit_code == 0, result.output
        assert "Text:" in result.output
        assert "A note" in result.output

    def test_missing_pdf(self, tmp_path: Path):
        result = runner.invoke(app, [str(tmp_path / "nope.pdf")])
        assert result.exit_code == 1
        assert "not found" in result.output
