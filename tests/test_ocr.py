import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from calpdf import ocr
from calpdf.cli import app
from calpdf.common import AppError

runner = CliRunner()


def test_read_page_text_splits_pages(monkeypatch, sample_pdf_with_toc: Path):
    def fake_run(cmd, **kwargs):
        assert cmd[0] == "pdftotext"
        return SimpleNamespace(returncode=0, stdout="one\f\ftwo\f", stderr="")

    monkeypatch.setattr(ocr.subprocess, "run", fake_run)
    pages = ocr.read_page_text(sample_pdf_with_toc)
    assert pages == ["one", "", "two", "", ""]


def test_read_page_text_reports_failure(monkeypatch, sample_pdf_with_toc: Path):
    monkeypatch.setattr(
        ocr.subprocess,
        "run",
        lambda cmd, **kwargs: SimpleNamespace(returncode=1, stdout="", stderr="boom"),
    )
    with pytest.raises(AppError, match="pdftotext failed"):
        ocr.read_page_text(sample_pdf_with_toc)


def test_ocr_page_renders_recognizes_and_cleans_up(monkeypatch, tmp_path: Path):
    def fake_run(cmd, **kwargs):
        if cmd[0] == "pdftoppm":
            prefix = Path(cmd[-1])
            prefix.with_suffix(".png").write_bytes(b"image")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if cmd[0] == "tesseract":
            return SimpleNamespace(returncode=0, stdout="recognized", stderr="")
        raise AssertionError(cmd)

    monkeypatch.setattr(ocr.subprocess, "run", fake_run)
    text = ocr.ocr_page(Path("book.pdf"), 3, 300, "eng", tmp_path)
    assert text == "recognized"
    assert not (tmp_path / "page-00003.png").exists()


def test_ocr_page_reports_render_failure(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        ocr.subprocess,
        "run",
        lambda cmd, **kwargs: SimpleNamespace(returncode=1, stdout="", stderr="bad"),
    )
    with pytest.raises(AppError, match="pdftoppm failed"):
        ocr.ocr_page(Path("book.pdf"), 1, 300, "eng", tmp_path)


def test_collect_ocr_only_empty_pages(monkeypatch, sample_pdf_with_toc: Path):
    monkeypatch.setattr(ocr, "_require", lambda name: None)
    monkeypatch.setattr(ocr, "read_page_text", lambda path: ["a", "", "c", "", "e"])
    calls: list[int] = []

    def fake_ocr(input_pdf, page, dpi, lang, workdir):
        calls.append(page)
        return f"ocr-{page}"

    monkeypatch.setattr(ocr, "ocr_page", fake_ocr)
    result = ocr.collect_ocr(sample_pdf_with_toc)
    assert sorted(calls) == [2, 4]
    assert result["ocrPages"] == [2, 4]
    assert [p["source"] for p in result["pageText"]] == [
        "text",
        "ocr",
        "text",
        "ocr",
        "text",
    ]
    assert result["pageText"][1]["text"] == "ocr-2"


def test_collect_ocr_force(monkeypatch, sample_pdf_with_toc: Path):
    monkeypatch.setattr(ocr, "_require", lambda name: None)
    monkeypatch.setattr(ocr, "read_page_text", lambda path: ["a", "", "c"])
    monkeypatch.setattr(ocr, "ocr_page", lambda *args: "x")
    result = ocr.collect_ocr(sample_pdf_with_toc, force=True)
    assert result["ocrPages"] == [1, 2, 3]


def test_collect_ocr_rejects_bad_dpi(monkeypatch, sample_pdf_with_toc: Path):
    monkeypatch.setattr(ocr, "_require", lambda name: None)
    with pytest.raises(AppError, match="--dpi"):
        ocr.collect_ocr(sample_pdf_with_toc, dpi=0)


def test_collect_ocr_rejects_bad_jobs(monkeypatch, sample_pdf_with_toc: Path):
    monkeypatch.setattr(ocr, "_require", lambda name: None)
    with pytest.raises(AppError, match="--jobs"):
        ocr.collect_ocr(sample_pdf_with_toc, jobs=0)


def test_collect_ocr_requires_tools(monkeypatch, sample_pdf_with_toc: Path):
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    with pytest.raises(AppError, match="not found on PATH"):
        ocr.collect_ocr(sample_pdf_with_toc)


def test_cli_json_to_file(monkeypatch, sample_pdf_with_toc: Path, tmp_path: Path):
    payload = {
        "file": "x.pdf",
        "pages": 1,
        "dpi": 300,
        "lang": "eng",
        "ocrPages": [],
        "pageText": [{"page": 1, "source": "text", "text": "hi"}],
    }
    monkeypatch.setattr(ocr, "collect_ocr", lambda *args, **kwargs: payload)
    out = tmp_path / "pages.json"
    result = runner.invoke(app, ["ocr", str(sample_pdf_with_toc), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text())["pages"] == 1


def test_cli_text_output(monkeypatch, sample_pdf_with_toc: Path):
    payload = {
        "file": "x.pdf",
        "pages": 1,
        "dpi": 300,
        "lang": "eng",
        "ocrPages": [1],
        "pageText": [{"page": 1, "source": "ocr", "text": "hello"}],
    }
    monkeypatch.setattr(ocr, "collect_ocr", lambda *args, **kwargs: payload)
    result = runner.invoke(app, ["ocr", str(sample_pdf_with_toc), "--format", "text"])
    assert result.exit_code == 0, result.output
    assert "===== page 1 (ocr) =====" in result.output
    assert "hello" in result.output


def test_cli_error_exit(monkeypatch, sample_pdf_with_toc: Path):
    def boom(*args, **kwargs):
        raise AppError("no tesseract")

    monkeypatch.setattr(ocr, "collect_ocr", boom)
    result = runner.invoke(app, ["ocr", str(sample_pdf_with_toc)])
    assert result.exit_code == 1
    assert "no tesseract" in result.output
