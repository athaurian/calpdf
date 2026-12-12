import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from calpdf.common import (
    AppError,
    detect_swap,
    ensure_backup,
    message,
    normalize_paths,
    run_ordered,
    same_path,
    validate_input_file,
    validate_output_dir,
)


class TestMessage:
    def test_with_text(self):
        assert message(ValueError("boom")) == "boom"

    def test_empty_falls_back_to_class_name(self):
        assert message(ValueError()) == "ValueError"

    def test_whitespace_only_falls_back(self):
        assert message(ValueError("   ")) == "ValueError"


class TestRunOrdered:
    def test_preserves_input_order_when_futures_finish_out_of_order(self):
        def work(value: int) -> int:
            time.sleep((5 - value) * 0.01)
            return value * 2

        with ThreadPoolExecutor(max_workers=3) as pool:
            assert run_ordered(pool, work, [1, 2, 3, 4, 5]) == [2, 4, 6, 8, 10]


class TestSamePath:
    def test_different(self, tmp_path: Path):
        assert same_path(tmp_path / "a.pdf", tmp_path / "b.pdf") is False

    def test_resolves_relative(self, tmp_path: Path):
        a = tmp_path / "sub" / ".." / "a.pdf"
        b = tmp_path / "a.pdf"
        assert same_path(a, b) is True


class TestNormalizePaths:
    def test_normal_file(self):
        out, bak = normalize_paths(Path("book.pdf"))
        assert out == Path("book.pdf")
        assert bak == Path("book.pdf.bak")

    def test_bak_file(self):
        out, bak = normalize_paths(Path("book.pdf.bak"))
        assert out == Path("book.pdf")
        assert bak == Path("book.pdf.bak")


class TestEnsureBackup:
    def test_backup_already_exists(self, tmp_path: Path):
        bak = tmp_path / "f.pdf.bak"
        bak.write_text("original")
        result = ensure_backup(tmp_path / "f.pdf", bak)
        assert result == bak

    def test_creates_backup_from_output(self, tmp_path: Path):
        out = tmp_path / "f.pdf"
        bak = tmp_path / "f.pdf.bak"
        out.write_text("data")
        result = ensure_backup(out, bak)
        assert result == bak
        assert bak.read_text() == "data"

    def test_neither_exists(self, tmp_path: Path):
        with pytest.raises(AppError, match="Neither"):
            ensure_backup(tmp_path / "x.pdf", tmp_path / "x.pdf.bak")

    def test_stale_backup_warns(self, tmp_path: Path, capsys):
        out = tmp_path / "f.pdf"
        bak = tmp_path / "f.pdf.bak"
        bak.write_text("old")
        out.write_text("new")
        os.utime(bak, (1_000_000, 1_000_000))
        os.utime(out, (2_000_000, 2_000_000))
        ensure_backup(out, bak)
        captured = capsys.readouterr()
        assert "older than" in captured.err
        assert "delete the backup first" in captured.err

    def test_fresh_backup_does_not_warn(self, tmp_path: Path, capsys):
        out = tmp_path / "f.pdf"
        out.write_text("data")
        ensure_backup(out, out.with_name(out.name + ".bak"))
        captured = capsys.readouterr()
        assert "older than" not in captured.err


class TestValidateInputFile:
    def test_missing(self, tmp_path: Path):
        with pytest.raises(AppError, match="not found"):
            validate_input_file(tmp_path / "nope.pdf")

    def test_exists(self, tmp_path: Path):
        f = tmp_path / "yes.pdf"
        f.write_text("ok")
        validate_input_file(f)


class TestValidateOutputDir:
    def test_parent_missing(self, tmp_path: Path):
        with pytest.raises(AppError, match="does not exist"):
            validate_output_dir(tmp_path / "no_such_dir" / "out.pdf")

    def test_path_is_directory(self, tmp_path: Path):
        d = tmp_path / "somedir"
        d.mkdir()
        with pytest.raises(AppError, match="is a directory"):
            validate_output_dir(d)

    def test_valid(self, tmp_path: Path):
        validate_output_dir(tmp_path / "out.pdf")


class TestDetectSwap:
    def test_swapped(self):
        result = detect_swap(Path("cover.jpg"), Path("book.pdf"))
        assert result is not None
        assert "swapped" in result.lower()

    def test_correct_order(self):
        assert detect_swap(Path("book.pdf"), Path("cover.jpg")) is None

    def test_input_not_pdf_image_is_pdf(self):
        result = detect_swap(Path("notes.txt"), Path("cover.pdf"))
        assert result is not None
        assert "INPUT_PDF to be a PDF" in result

    def test_both_pdf(self):
        assert detect_swap(Path("a.pdf"), Path("b.pdf")) is None
