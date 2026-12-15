import json
from pathlib import Path

import pikepdf
import pytest
from typer.testing import CliRunner

from calpdf.cli import app
from calpdf.common import AppError
from calpdf.structure import collect_structure

runner = CliRunner()


# ---------------------------------------------------------------------------
# Fixture builders
# ---------------------------------------------------------------------------


def _blank_pdf(path: Path, pages: int = 1) -> Path:
    pdf = pikepdf.Pdf.new()
    for _ in range(pages):
        pdf.add_blank_page(page_size=(612, 792))
    pdf.save(path)
    pdf.close()
    return path


def _tagged_pdf(path: Path) -> Path:
    """Two pages with a Document root, an H1 on page 1, and a P inheriting page 2."""
    pdf = pikepdf.Pdf.new()
    page1 = pdf.add_blank_page(page_size=(612, 792))
    page2 = pdf.add_blank_page(page_size=(612, 792))

    heading = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/StructElem"),
                "/S": pikepdf.Name("/H1"),
                "/Pg": page1.obj,
                "/Alt": pikepdf.String("Heading alt"),
                "/ActualText": pikepdf.String("Heading actual"),
                "/K": pikepdf.Array([0]),
            }
        )
    )
    paragraph = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/StructElem"),
                "/S": pikepdf.Name("/P"),
                "/Alt": pikepdf.String(""),
                "/K": pikepdf.Array(
                    [
                        1,
                        pikepdf.Dictionary(
                            {
                                "/Type": pikepdf.Name("/MCR"),
                                "/Pg": page2.obj,
                                "/MCID": 0,
                            }
                        ),
                    ]
                ),
            }
        )
    )
    document = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/StructElem"),
                "/S": pikepdf.Name("/Document"),
                "/Pg": page2.obj,
                "/K": pikepdf.Array([heading, paragraph]),
            }
        )
    )
    pdf.Root["/StructTreeRoot"] = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/StructTreeRoot"),
                "/K": pikepdf.Array([document]),
            }
        )
    )
    pdf.Root["/MarkInfo"] = pikepdf.Dictionary({"/Marked": True})
    pdf.save(path)
    pdf.close()
    return path


def _malformed_pdf(path: Path, root: object) -> Path:
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page(page_size=(612, 792))
    pdf.Root["/StructTreeRoot"] = root
    pdf.save(path)
    pdf.close()
    return path


# ---------------------------------------------------------------------------
# Collection
# ---------------------------------------------------------------------------


class TestCollectStructure:
    def test_entries_are_ordered_with_pages_and_text(self, tmp_path: Path):
        result = collect_structure(_tagged_pdf(tmp_path / "tagged.pdf"))
        assert result["tagged"] is True
        assert result["pages"] == 2
        assert [entry["role"] for entry in result["entries"]] == [
            "Document",
            "H1",
            "P",
        ]
        # H1 overrides the inherited page, P inherits page 2 from Document.
        assert [entry["page"] for entry in result["entries"]] == [2, 1, 2]
        heading = result["entries"][1]
        assert heading["alt"] == "Heading alt"
        assert heading["actual_text"] == "Heading actual"
        assert result["entries"][2]["alt"] is None
        assert result["entries"][2]["actual_text"] is None
        assert result["warnings"] == []

    def test_untagged_pdf_reports_empty(self, tmp_path: Path):
        pdf = _blank_pdf(tmp_path / "plain.pdf")
        result = collect_structure(pdf)
        assert result["tagged"] is False
        assert result["entries"] == []
        assert result["warnings"] == []

    def test_malformed_root_warns(self, tmp_path: Path):
        pdf = _malformed_pdf(tmp_path / "bad-root.pdf", pikepdf.String("junk"))
        result = collect_structure(pdf)
        assert result["tagged"] is False
        assert result["entries"] == []
        assert result["warnings"] == ["/StructTreeRoot is not a dictionary, skipped."]

    def test_malformed_kids_warn_and_skip(self, tmp_path: Path):
        root = pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/StructTreeRoot"),
                "/K": pikepdf.Array(
                    [
                        pikepdf.String("junk"),
                        7,
                        pikepdf.Dictionary({"/Type": pikepdf.Name("/StructElem")}),
                    ]
                ),
            }
        )
        pdf = _malformed_pdf(tmp_path / "bad-kids.pdf", root)
        result = collect_structure(pdf)
        assert result["entries"] == []
        assert len(result["warnings"]) == 2
        assert any("not a dictionary" in warning for warning in result["warnings"])
        assert any("without /S" in warning for warning in result["warnings"])

    def test_cycle_is_reported(self, tmp_path: Path):
        pdf = pikepdf.Pdf.new()
        pdf.add_blank_page(page_size=(612, 792))
        element = pdf.make_indirect(
            pikepdf.Dictionary(
                {
                    "/Type": pikepdf.Name("/StructElem"),
                    "/S": pikepdf.Name("/Document"),
                }
            )
        )
        element["/K"] = pikepdf.Array([element])
        pdf.Root["/StructTreeRoot"] = pikepdf.Dictionary(
            {"/K": pikepdf.Array([element])}
        )
        path = tmp_path / "cycle.pdf"
        pdf.save(path)
        pdf.close()

        result = collect_structure(path)
        assert len(result["entries"]) == 1
        assert any("cycle" in warning for warning in result["warnings"])

    def test_unresolvable_page_is_null(self, tmp_path: Path):
        root = pikepdf.Dictionary(
            {
                "/K": pikepdf.Array(
                    [
                        pikepdf.Dictionary(
                            {
                                "/Type": pikepdf.Name("/StructElem"),
                                "/S": pikepdf.Name("/P"),
                                "/Pg": pikepdf.String("not a page"),
                            }
                        )
                    ]
                )
            }
        )
        pdf = _malformed_pdf(tmp_path / "bad-page.pdf", root)
        result = collect_structure(pdf)
        assert result["entries"][0]["page"] is None

    def test_json_shape(self, tmp_path: Path):
        result = collect_structure(_tagged_pdf(tmp_path / "tagged.pdf"))
        assert result["schema_version"] == 1
        assert set(result) == {
            "schema_version",
            "file",
            "pages",
            "tagged",
            "entries",
            "warnings",
        }
        assert set(result["entries"][0]) == {"page", "role", "alt", "actual_text"}

    def test_missing_file_raises(self, tmp_path: Path):
        with pytest.raises(AppError, match="not found"):
            collect_structure(tmp_path / "missing.pdf")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class TestStructureCLI:
    def test_json_output(self, tmp_path: Path):
        pdf = _tagged_pdf(tmp_path / "tagged.pdf")
        result = runner.invoke(app, ["structure", str(pdf)])
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert data["schema_version"] == 1
        assert data["tagged"] is True
        assert data["entries"][1]["role"] == "H1"

    def test_text_output(self, tmp_path: Path):
        pdf = _tagged_pdf(tmp_path / "tagged.pdf")
        result = runner.invoke(app, ["structure", str(pdf), "--format", "text"])
        assert result.exit_code == 0, result.output
        assert "3 structure entries" in result.output
        assert "H1" in result.output
        assert "alt: Heading alt" in result.output

    def test_missing_pdf(self, tmp_path: Path):
        result = runner.invoke(app, ["structure", str(tmp_path / "nope.pdf")])
        assert result.exit_code == 1
        assert "not found" in result.output
