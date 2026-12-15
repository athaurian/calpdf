import json
from pathlib import Path

from typer.testing import CliRunner

from calpdf.cli import app

runner = CliRunner()


class TestAuditTocCLI:
    def test_json_fields(self, sample_pdf_with_toc: Path):
        result = runner.invoke(
            app, ["audit-toc", str(sample_pdf_with_toc), "--format", "json"]
        )
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        record = data["files"][0]
        assert data["schema_version"] == 1
        assert data["summary"]["files"] == 1
        assert record["pages"] == 5
        assert record["outline"] == {"top_level": 2, "total": 3, "max_depth": 2}
        assert record["unique_targets"] == 3
        assert record["coverage"] == 0.6
        assert record["max_gap"] == 2
        assert record["below_threshold"] is False

    def test_no_bookmarks_is_worst_case(self, sample_pdf: Path):
        result = runner.invoke(app, ["audit-toc", str(sample_pdf), "--format", "json"])
        assert result.exit_code == 0, result.output
        record = json.loads(result.stdout)["files"][0]
        assert record["coverage"] == 0
        assert record["median_gap"] == 2
        assert record["below_threshold"] is True

    def test_threshold_flag(self, sample_pdf_with_toc: Path):
        result = runner.invoke(
            app,
            [
                "audit-toc",
                str(sample_pdf_with_toc),
                "--format",
                "json",
                "--min-coverage",
                "0.7",
            ],
        )
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["files"][0]["below_threshold"] is True

    def test_directory_is_searched(
        self, sample_pdf: Path, sample_pdf_with_toc: Path, tmp_path: Path
    ):
        result = runner.invoke(app, ["audit-toc", str(tmp_path), "--format", "json"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert data["summary"]["files"] == 2
        assert data["summary"]["below_threshold"] == 1

    def test_text_hides_covered_pdfs_by_default(
        self, sample_pdf: Path, sample_pdf_with_toc: Path, tmp_path: Path
    ):
        result = runner.invoke(app, ["audit-toc", str(tmp_path)])
        assert result.exit_code == 0, result.output
        assert str(sample_pdf) in result.output
        assert str(sample_pdf_with_toc) not in result.output

    def test_text_all_lists_everything(
        self, sample_pdf: Path, sample_pdf_with_toc: Path, tmp_path: Path
    ):
        result = runner.invoke(app, ["audit-toc", str(tmp_path), "--all"])
        assert result.exit_code == 0, result.output
        assert str(sample_pdf) in result.output
        assert str(sample_pdf_with_toc) in result.output

    def test_json_to_file(self, sample_pdf_with_toc: Path, tmp_path: Path):
        out = tmp_path / "audit.json"
        result = runner.invoke(
            app,
            [
                "audit-toc",
                str(sample_pdf_with_toc),
                "--format",
                "json",
                "-o",
                str(out),
            ],
        )
        assert result.exit_code == 0, result.output
        assert json.loads(out.read_text())["summary"]["files"] == 1

    def test_text_with_output_warns(self, sample_pdf_with_toc: Path, tmp_path: Path):
        out = tmp_path / "out.txt"
        result = runner.invoke(
            app,
            ["audit-toc", str(sample_pdf_with_toc), "--format", "text", "-o", str(out)],
        )
        assert result.exit_code == 0
        assert "ignored" in result.output.lower()
        assert not out.exists()

    def test_unreadable_pdf_is_reported_and_skipped(
        self, sample_pdf: Path, tmp_path: Path
    ):
        bad = tmp_path / "bad.pdf"
        bad.write_bytes(b"not a pdf")
        result = runner.invoke(app, ["audit-toc", str(tmp_path), "--format", "json"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert data["summary"]["files"] == 2
        assert data["summary"]["errors"] == 1

    def test_invalid_threshold_is_rejected(self, sample_pdf: Path):
        result = runner.invoke(
            app, ["audit-toc", str(sample_pdf), "--min-coverage", "1.5"]
        )
        assert result.exit_code == 1
        assert "error:" in result.output.lower()

    def test_missing_path_is_rejected(self, tmp_path: Path):
        result = runner.invoke(app, ["audit-toc", str(tmp_path / "absent.pdf")])
        assert result.exit_code == 1
        assert "error:" in result.output.lower()
