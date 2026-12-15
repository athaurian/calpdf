import json
from pathlib import Path

import pikepdf
import pytest
import typer
from typer.testing import CliRunner

from calpdf import search
from calpdf.common import AppError
from calpdf.search import collect_search
from calpdf.search import main as search_command

app = typer.Typer()
app.command("search")(search_command)
runner = CliRunner()


def make_text_pdf(path: Path, pages: list[str]) -> Path:
    """Write one page per string, each with a real Helvetica text layer."""
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
                "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
            }
        )
    )
    for text in pages:
        page = pdf.add_blank_page(page_size=(612, 792))
        page.obj["/Resources"] = pikepdf.Dictionary(
            {"/Font": pikepdf.Dictionary({"/F1": font})}
        )
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        content = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET"
        page.obj["/Contents"] = pdf.make_stream(content.encode("latin-1"))
    pdf.save(path)
    pdf.close()
    return path


def make_wrapped_text_pdf(path: Path, lines: int = 40, width: int = 90) -> Path:
    """Write many full-width lines of 'a' so the normalized text is one long run."""
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
                "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
            }
        )
    )
    page = pdf.add_blank_page(page_size=(612, 792))
    page.obj["/Resources"] = pikepdf.Dictionary(
        {"/Font": pikepdf.Dictionary({"/F1": font})}
    )
    parts = ["BT /F1 10 Tf 72 720 Td"]
    for index in range(lines):
        if index:
            parts.append("0 -14 Td")
        parts.append(f"({'a' * width}) Tj")
    parts.append("ET")
    page.obj["/Contents"] = pdf.make_stream(" ".join(parts).encode("latin-1"))
    pdf.save(path)
    pdf.close()
    return path


def make_blank_pdf(path: Path, pages: int) -> Path:
    pdf = pikepdf.Pdf.new()
    for _ in range(pages):
        pdf.add_blank_page(page_size=(612, 792))
    pdf.save(path)
    pdf.close()
    return path


class TestCollectSearch:
    def test_no_matches(self, tmp_path: Path):
        pdf = make_text_pdf(tmp_path / "doc.pdf", ["Hello world"])
        result = collect_search(pdf, "zebra")
        assert result["matches"] == []
        assert result["truncated"] is False
        assert result["warnings"] == []

    def test_plain_match(self, tmp_path: Path):
        pdf = make_text_pdf(tmp_path / "doc.pdf", ["Hello world"])
        result = collect_search(pdf, "world")
        [match] = result["matches"]
        assert match["page"] == 1
        assert match["text"] == "world"
        assert match["start"] == 6
        assert match["end"] == 11
        assert "Hello world" in match["context"]

    def test_regex_match(self, tmp_path: Path):
        pdf = make_text_pdf(tmp_path / "doc.pdf", ["Item 123 costs 45"])
        result = collect_search(pdf, r"\d+", use_regex=True)
        assert [match["text"] for match in result["matches"]] == ["123", "45"]

    def test_case_sensitivity(self, tmp_path: Path):
        pdf = make_text_pdf(tmp_path / "doc.pdf", ["Hello World"])
        assert len(collect_search(pdf, "hello")["matches"]) == 1
        assert collect_search(pdf, "hello", case_sensitive=True)["matches"] == []

    def test_page_range(self, tmp_path: Path):
        pdf = make_text_pdf(
            tmp_path / "doc.pdf", ["needle one", "needle two", "needle three"]
        )
        result = collect_search(pdf, "needle", pages="2")
        assert [match["page"] for match in result["matches"]] == [2]

    def test_page_range_out_of_bounds(self, tmp_path: Path):
        pdf = make_text_pdf(tmp_path / "doc.pdf", ["one"])
        with pytest.raises(AppError, match="outside the document"):
            collect_search(pdf, "one", pages="4")

    def test_max_results_truncates(self, tmp_path: Path):
        pdf = make_text_pdf(tmp_path / "doc.pdf", ["word word word word"])
        result = collect_search(pdf, "word", max_results=2)
        assert len(result["matches"]) == 2
        assert result["truncated"] is True
        assert [match["start"] for match in result["matches"]] == [0, 5]

    def test_max_results_exact_is_not_truncated(self, tmp_path: Path):
        pdf = make_text_pdf(tmp_path / "doc.pdf", ["word word"])
        result = collect_search(pdf, "word", max_results=2)
        assert len(result["matches"]) == 2
        assert result["truncated"] is False

    def test_invalid_regex(self, tmp_path: Path):
        pdf = make_text_pdf(tmp_path / "doc.pdf", ["text"])
        with pytest.raises(AppError, match="Invalid regular expression"):
            collect_search(pdf, "(", use_regex=True)

    def test_catastrophic_regex_times_out(self, tmp_path: Path, monkeypatch):
        pdf = make_wrapped_text_pdf(tmp_path / "doc.pdf")
        monkeypatch.setattr(search, "MATCH_TIMEOUT_SECONDS", 0.05)
        with pytest.raises(AppError, match="took longer"):
            collect_search(pdf, r"(a+)+$", use_regex=True)

    def test_no_text_layer(self, tmp_path: Path):
        pdf = make_blank_pdf(tmp_path / "blank.pdf", 2)
        result = collect_search(pdf, "anything")
        assert result["matches"] == []
        assert any("No text layer" in warning for warning in result["warnings"])

    def test_json_shape_and_ordering(self, tmp_path: Path):
        pdf = make_text_pdf(tmp_path / "doc.pdf", ["alpha beta", "alpha", "beta alpha"])
        result = collect_search(pdf, "alpha")
        assert result["schema_version"] == 1
        assert set(result) == {
            "schema_version",
            "file",
            "query",
            "options",
            "matches",
            "truncated",
            "warnings",
        }
        assert set(result["options"]) == {
            "regex",
            "case_sensitive",
            "pages",
            "context",
            "max_results",
        }
        assert set(result["matches"][0]) == {
            "page",
            "start",
            "end",
            "text",
            "context",
        }
        assert [(match["page"], match["start"]) for match in result["matches"]] == [
            (1, 0),
            (2, 0),
            (3, 5),
        ]


class TestSearchCLI:
    def test_json_output(self, tmp_path: Path):
        pdf = make_text_pdf(tmp_path / "doc.pdf", ["Hello world"])
        result = runner.invoke(app, [str(pdf), "--query", "world"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert data["matches"][0]["text"] == "world"

    def test_text_output(self, tmp_path: Path):
        pdf = make_text_pdf(tmp_path / "doc.pdf", ["Hello world"])
        result = runner.invoke(app, [str(pdf), "--query", "world", "--format", "text"])
        assert result.exit_code == 0, result.output
        assert "p. 1" in result.output
        assert "Hello world" in result.output

    def test_timeout_exits_with_error(self, tmp_path: Path, monkeypatch):
        pdf = make_wrapped_text_pdf(tmp_path / "doc.pdf")
        monkeypatch.setattr(search, "MATCH_TIMEOUT_SECONDS", 0.05)
        result = runner.invoke(app, [str(pdf), "--query", r"(a+)+$", "--regex"])
        assert result.exit_code == 1
        assert "took longer" in result.output

    def test_missing_pdf(self, tmp_path: Path):
        result = runner.invoke(app, [str(tmp_path / "nope.pdf"), "--query", "x"])
        assert result.exit_code == 1
        assert "not found" in result.output
