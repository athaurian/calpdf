"""Restore command behavior."""

import io
import os
import time
from pathlib import Path

import pikepdf
import pytest
from typer.testing import CliRunner

from calpdf.cli import app
from calpdf.common import AppError
from calpdf.restore import restore_backup

runner = CliRunner()


def _pdf_bytes(pages: int = 1, title: str = "") -> bytes:
    """Return a small valid PDF as bytes."""
    pdf = pikepdf.Pdf.new()
    for _ in range(pages):
        pdf.add_blank_page(page_size=(200, 200))
    if title:
        pdf.docinfo["/Title"] = title
    buffer = io.BytesIO()
    pdf.save(buffer)
    pdf.close()
    return buffer.getvalue()


class TestRestoreAPI:
    def test_returns_the_restored_paths(self, tmp_path: Path):
        pdf = tmp_path / "book.pdf"
        bak = tmp_path / "book.pdf.bak"
        original = _pdf_bytes(1, "original")
        pdf.write_bytes(_pdf_bytes(2, "modified"))
        bak.write_bytes(original)

        out_file, backup_file = restore_backup(pdf)

        assert out_file == pdf
        assert backup_file == bak
        assert pdf.read_bytes() == original
        assert not bak.exists()

    def test_refuses_a_backup_that_is_not_a_pdf(self, tmp_path: Path):
        pdf = tmp_path / "book.pdf"
        bak = tmp_path / "book.pdf.bak"
        before = _pdf_bytes(2, "current")
        pdf.write_bytes(before)
        bak.write_bytes(b"not a pdf")

        with pytest.raises(AppError, match="not a readable PDF"):
            restore_backup(pdf)

        assert pdf.read_bytes() == before
        assert bak.read_bytes() == b"not a pdf"


class TestRestoreCLI:
    def test_restores_pdf_and_removes_backup(self, tmp_path: Path):
        pdf = tmp_path / "book.pdf"
        bak = tmp_path / "book.pdf.bak"
        original = _pdf_bytes(1, "original")
        pdf.write_bytes(_pdf_bytes(2, "modified"))
        bak.write_bytes(original)

        result = runner.invoke(app, ["restore", str(pdf)])

        assert result.exit_code == 0, result.output
        assert pdf.read_bytes() == original
        assert not bak.exists()
        compact = " ".join(result.output.split())
        assert "Success: Restored" in compact

    def test_takes_bak_path(self, tmp_path: Path):
        pdf = tmp_path / "book.pdf"
        bak = tmp_path / "book.pdf.bak"
        original = _pdf_bytes(1, "original")
        pdf.write_bytes(_pdf_bytes(2, "modified"))
        bak.write_bytes(original)

        result = runner.invoke(app, ["restore", str(bak)])

        assert result.exit_code == 0, result.output
        assert pdf.read_bytes() == original
        assert not bak.exists()

    def test_missing_backup(self, tmp_path: Path):
        result = runner.invoke(app, ["restore", str(tmp_path / "book.pdf")])
        assert result.exit_code == 1
        assert "error:" in result.output.lower()
        assert "backup" in result.output.lower()

    def test_garbage_backup_is_refused(self, tmp_path: Path):
        pdf = tmp_path / "book.pdf"
        bak = tmp_path / "book.pdf.bak"
        before = _pdf_bytes(2, "current")
        pdf.write_bytes(before)
        bak.write_bytes(b"garbage")

        result = runner.invoke(app, ["restore", str(pdf)])

        assert result.exit_code == 1
        assert "not a readable PDF" in result.output
        assert pdf.read_bytes() == before
        assert bak.exists()

    def test_quiet_suppresses_output(self, tmp_path: Path):
        pdf = tmp_path / "book.pdf"
        pdf.write_bytes(_pdf_bytes(2, "modified"))
        pdf.with_name("book.pdf.bak").write_bytes(_pdf_bytes(1, "original"))

        result = runner.invoke(app, ["--quiet", "restore", str(pdf)])

        assert result.exit_code == 0
        assert "Success" not in result.output


class TestRestoreDryRun:
    def test_reports_the_backup_without_restoring(self, tmp_path: Path):
        pdf = tmp_path / "book.pdf"
        bak = tmp_path / "book.pdf.bak"
        modified = _pdf_bytes(2, "modified")
        original = _pdf_bytes(1, "original")
        pdf.write_bytes(modified)
        bak.write_bytes(original)
        old = time.time() - 7200
        os.utime(bak, (old, old))

        result = runner.invoke(app, ["restore", str(pdf), "--dry-run"])

        assert result.exit_code == 0, result.output
        assert pdf.read_bytes() == modified
        assert bak.read_bytes() == original
        compact = " ".join(result.output.split())
        assert "Dry run: no file was written." in compact
        assert str(bak) in compact
        assert "Backup exists: yes" in compact
        assert f"Size: {len(original)} bytes" in compact
        assert "hours" in compact
        # The backup is older than the PDF, so restoring it would lose content.
        assert "older than" in compact

    def test_missing_backup_is_reported(self, tmp_path: Path):
        pdf = tmp_path / "book.pdf"
        before = _pdf_bytes(2, "modified")
        pdf.write_bytes(before)

        result = runner.invoke(app, ["restore", str(pdf), "--dry-run"])

        assert result.exit_code == 1
        compact = " ".join(result.output.split())
        assert "Backup exists: no" in compact
        assert "No backup found" in compact
        assert pdf.read_bytes() == before

    def test_unreadable_backup_is_reported(self, tmp_path: Path):
        pdf = tmp_path / "book.pdf"
        bak = tmp_path / "book.pdf.bak"
        pdf.write_bytes(_pdf_bytes(2, "current"))
        bak.write_bytes(b"garbage")

        result = runner.invoke(app, ["restore", str(pdf), "--dry-run"])

        assert result.exit_code == 1
        assert "not a readable PDF" in result.output
        assert bak.exists()
