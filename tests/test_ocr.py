import io
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pdfplumber
import pikepdf
import pytest
from PIL import Image
from typer.testing import CliRunner

from calpdf import ocr
from calpdf.cli import app
from calpdf.common import AppError
from calpdf.errors import CalpdfError, ErrorCode

runner = CliRunner()

HAS_OCRMYPDF = shutil.which("ocrmypdf") is not None
HAS_TESSERACT = shutil.which("tesseract") is not None
HAS_PDFTOTEXT = shutil.which("pdftotext") is not None
HAS_PDFTOPPM = shutil.which("pdftoppm") is not None

requires_ocr = pytest.mark.skipif(
    not (HAS_OCRMYPDF and HAS_TESSERACT and HAS_PDFTOTEXT and HAS_PDFTOPPM),
    reason="ocrmypdf, tesseract, pdftotext and pdftoppm are required",
)

CONTRACT_KEYS = {
    "schema_version",
    "file",
    "pages",
    "backend",
    "backend_version",
    "language",
    "mode",
    "dpi",
    "ocr_pages",
    "skipped_pages",
    "rotated_pages",
    "page_text",
    "output",
    "in_place",
    "backup",
    "warnings",
}


# ---------------------------------------------------------------------------
# Fixture builders
# ---------------------------------------------------------------------------


def _add_text_page(pdf: pikepdf.Pdf, text: str) -> None:
    page = pdf.add_blank_page(page_size=(612, 792))
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
            }
        )
    )
    page.obj["/Resources"] = pikepdf.Dictionary(
        {"/Font": pikepdf.Dictionary({"/F1": font})}
    )
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = f"BT /F1 24 Tf 72 700 Td ({escaped}) Tj ET".encode()
    page.obj["/Contents"] = pdf.make_stream(content)


def _add_image_page(pdf: pikepdf.Pdf, image_path: Path) -> None:
    image = Image.open(image_path).convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    stream = pdf.make_stream(buffer.getvalue())
    stream["/Type"] = pikepdf.Name("/XObject")
    stream["/Subtype"] = pikepdf.Name("/Image")
    stream["/Width"] = image.width
    stream["/Height"] = image.height
    stream["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
    stream["/BitsPerComponent"] = 8
    stream["/Filter"] = pikepdf.Name("/DCTDecode")
    page = pdf.add_blank_page(page_size=(612, 792))
    page.obj["/Resources"] = pikepdf.Dictionary(
        {"/XObject": pikepdf.Dictionary({"/Im0": stream})}
    )
    page.obj["/Contents"] = pdf.make_stream(b"q 612 0 0 792 0 0 cm /Im0 Do Q")


def _text_pdf(tmp_path: Path, text: str = "Hello OCR world", pages: int = 1) -> Path:
    path = tmp_path / f"text-{pages}.pdf"
    pdf = pikepdf.Pdf.new()
    for _ in range(pages):
        _add_text_page(pdf, text)
    pdf.save(path)
    pdf.close()
    return path


def _render_png(source: Path, prefix: Path, page: int = 1) -> Path:
    subprocess.run(
        [
            "pdftoppm",
            "-png",
            "-r",
            "150",
            "-f",
            str(page),
            "-l",
            str(page),
            "-singlefile",
            str(source),
            str(prefix),
        ],
        check=True,
        capture_output=True,
    )
    return prefix.with_suffix(".png")


def _scanned_pdf(
    tmp_path: Path, text: str = "Scanned page text", pages: int = 1
) -> Path:
    slug = text[:12].replace(" ", "-").lower()
    work = tmp_path / f"scan-{pages}-{slug}"
    work.mkdir()
    source = work / "source.pdf"
    pdf = pikepdf.Pdf.new()
    for _ in range(pages):
        _add_text_page(pdf, text)
    pdf.save(source)
    pdf.close()
    images = [
        _render_png(source, work / f"page-{item}", item) for item in range(1, pages + 1)
    ]
    out = work / "scanned.pdf"
    pdf = pikepdf.Pdf.new()
    for image_path in images:
        _add_image_page(pdf, image_path)
    pdf.save(out)
    pdf.close()
    return out


def _text_image(tmp_path: Path, text: str = "Embedded caption text") -> Path:
    """A PNG of rendered text, sized for embedding as a small image."""
    work = tmp_path / "image-source"
    work.mkdir(exist_ok=True)
    source = work / "source.pdf"
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(300, 80))
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
            }
        )
    )
    page.obj["/Resources"] = pikepdf.Dictionary(
        {"/Font": pikepdf.Dictionary({"/F1": font})}
    )
    content = f"BT /F1 28 Tf 10 25 Td ({text}) Tj ET".encode()
    page.obj["/Contents"] = pdf.make_stream(content)
    pdf.save(source)
    pdf.close()
    return _render_png(source, work / "text", 1)


def _add_image_region(
    pdf: pikepdf.Pdf,
    image_path: Path,
    rect: tuple[float, float, float, float],
) -> None:
    """Add a page with a text line and one embedded image at *rect*."""
    _add_text_page(pdf, "Already has a text layer")
    page = pdf.pages[-1]
    image = Image.open(image_path).convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=95)
    stream = pdf.make_stream(buffer.getvalue())
    stream["/Type"] = pikepdf.Name("/XObject")
    stream["/Subtype"] = pikepdf.Name("/Image")
    stream["/Width"] = image.width
    stream["/Height"] = image.height
    stream["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
    stream["/BitsPerComponent"] = 8
    stream["/Filter"] = pikepdf.Name("/DCTDecode")
    x, y, width, height = rect
    resources = page.obj.get("/Resources", pikepdf.Dictionary())
    resources[pikepdf.Name("/XObject")] = pikepdf.Dictionary({"/Im0": stream})
    page.obj["/Resources"] = resources
    image_content = pdf.make_stream(
        f"q {width} 0 0 {height} {x} {y} cm /Im0 Do Q".encode()
    )
    existing = page.obj.get("/Contents")
    page.obj["/Contents"] = pdf.make_indirect(pikepdf.Array([existing, image_content]))


def _mixed_pdf(tmp_path: Path) -> Path:
    """One born-digital page followed by two scanned pages."""
    work = tmp_path / "mixed"
    work.mkdir()
    source = work / "source.pdf"
    pdf = pikepdf.Pdf.new()
    _add_text_page(pdf, "Already has a text layer")
    pdf.save(source)
    pdf.close()
    image = _render_png(source, work / "page-1")
    out = work / "mixed.pdf"
    pdf = pikepdf.Pdf.new()
    _add_text_page(pdf, "Already has a text layer")
    _add_image_page(pdf, image)
    _add_image_page(pdf, image)
    pdf.save(out)
    pdf.close()
    return out


def _assert_contract(result: dict) -> None:
    assert set(result) >= CONTRACT_KEYS
    assert result["schema_version"] == 1
    assert result["backend"] == "ocrmypdf"
    assert result["backend_version"]
    assert len(result["page_text"]) == result["pages"]


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Page ranges
# ---------------------------------------------------------------------------


def test_parse_page_range_expands_tokens():
    assert ocr._parse_page_range("1-3,5", 10) == [1, 2, 3, 5]
    assert ocr._parse_page_range("4-", 6) == [4, 5, 6]
    assert ocr._parse_page_range("end", 4) == [4]
    assert ocr._parse_page_range("2-end", 4) == [2, 3, 4]
    assert ocr._parse_page_range("7", 7) == [7]


@pytest.mark.parametrize("spec", ["0", "6-4", "5-", "1,,3", "", "a"])
def test_parse_page_range_rejects_invalid(spec):
    with pytest.raises(CalpdfError) as excinfo:
        ocr._parse_page_range(spec, 3)
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_format_pages_collapses_runs():
    assert ocr._format_pages([1, 2, 3, 5]) == "1-3,5"
    assert ocr._format_pages([4]) == "4"


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------


def test_collect_ocr_rejects_bad_dpi(sample_pdf_with_toc: Path):
    with pytest.raises(CalpdfError, match="--dpi") as excinfo:
        ocr.collect_ocr(sample_pdf_with_toc, dpi=0)
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_collect_ocr_rejects_bad_jobs(sample_pdf_with_toc: Path):
    with pytest.raises(CalpdfError, match="--jobs"):
        ocr.collect_ocr(sample_pdf_with_toc, jobs=0)


def test_collect_ocr_rejects_negative_timeout(sample_pdf_with_toc: Path):
    with pytest.raises(CalpdfError, match="--timeout"):
        ocr.collect_ocr(sample_pdf_with_toc, timeout=-1)


def test_collect_ocr_rejects_missing_input(tmp_path: Path):
    with pytest.raises(CalpdfError) as excinfo:
        ocr.collect_ocr(tmp_path / "missing.pdf")
    assert excinfo.value.code == ErrorCode.INPUT


def test_collect_ocr_rejects_invalid_page_range(sample_pdf_with_toc: Path):
    with pytest.raises(CalpdfError) as excinfo:
        ocr.collect_ocr(sample_pdf_with_toc, pages="9-2")
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_collect_ocr_rejects_encrypted_input(tmp_path: Path):
    path = tmp_path / "encrypted.pdf"
    pdf = pikepdf.Pdf.new()
    _add_text_page(pdf, "secret")
    pdf.save(
        path,
        encryption=pikepdf.Encryption(user="user", owner="owner", R=6),
    )
    pdf.close()
    with pytest.raises(CalpdfError) as excinfo:
        ocr.collect_ocr(path)
    assert excinfo.value.code == ErrorCode.ENCRYPTED


def test_collect_ocr_rejects_signed_input(tmp_path: Path):
    path = tmp_path / "signed.pdf"
    pdf = pikepdf.Pdf.new()
    _add_text_page(pdf, "signed")
    signature = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Sig"),
                "/Filter": pikepdf.Name("/Adobe.PPKLite"),
                "/ByteRange": pikepdf.Array([0, 100, 200, 100]),
                "/Contents": pikepdf.String("0" * 64),
            }
        )
    )
    field = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Annot"),
                "/Subtype": pikepdf.Name("/Widget"),
                "/FT": pikepdf.Name("/Sig"),
                "/T": pikepdf.String("Signature1"),
                "/V": signature,
                "/Rect": pikepdf.Array([0, 0, 0, 0]),
            }
        )
    )
    pdf.Root["/AcroForm"] = pdf.make_indirect(
        pikepdf.Dictionary({"/Fields": pikepdf.Array([field])})
    )
    pdf.save(path)
    pdf.close()
    with pytest.raises(CalpdfError) as excinfo:
        ocr.collect_ocr(path)
    assert excinfo.value.code == ErrorCode.WRITE
    assert "--invalidate-signatures" in str(excinfo.value)


def test_collect_ocr_rejects_both_write_targets(
    sample_pdf_with_toc: Path, tmp_path: Path
):
    with pytest.raises(CalpdfError, match="not both") as excinfo:
        ocr.collect_ocr(
            sample_pdf_with_toc,
            pdf_output=tmp_path / "out.pdf",
            in_place=True,
        )
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_collect_ocr_requires_tools(monkeypatch, sample_pdf_with_toc: Path):
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    with pytest.raises(CalpdfError, match="not found on PATH") as excinfo:
        ocr.collect_ocr(sample_pdf_with_toc)
    assert excinfo.value.code == ErrorCode.TOOL_MISSING


def test_collect_ocr_timeout(monkeypatch, sample_pdf_with_toc: Path):
    monkeypatch.setattr(ocr.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(ocr, "_check_language", lambda lang, binary: None)
    monkeypatch.setattr(ocr, "_backend_version", lambda binary: "17.15.1")
    monkeypatch.setattr(ocr, "read_page_text", lambda path: ["text"] * 5)
    killed: list[object] = []

    class FakeProcess:
        pid = 424242
        returncode = -9

        def communicate(self, timeout=None):
            if timeout is not None:
                raise subprocess.TimeoutExpired(cmd="ocrmypdf", timeout=timeout)
            return ("", "killed")

    monkeypatch.setattr(ocr.subprocess, "Popen", lambda cmd, **kwargs: FakeProcess())
    monkeypatch.setattr(ocr, "_kill_process_group", lambda proc: killed.append(proc))
    with pytest.raises(CalpdfError) as excinfo:
        ocr.collect_ocr(sample_pdf_with_toc, timeout=5)
    assert excinfo.value.code == ErrorCode.TIMEOUT
    assert killed


# ---------------------------------------------------------------------------
# OCR pipeline (requires the real tools)
# ---------------------------------------------------------------------------


@requires_ocr
def test_text_only_run_on_born_digital_pdf(tmp_path: Path):
    path = _text_pdf(tmp_path, pages=2)
    before = path.read_bytes()
    result = ocr.collect_ocr(path, jobs=1)
    _assert_contract(result)
    assert result["mode"] == "skip"
    assert result["ocr_pages"] == []
    assert result["skipped_pages"] == [1, 2]
    assert all(entry["source"] == "text" for entry in result["page_text"])
    assert result["output"] is None
    assert result["in_place"] is False
    assert result["backup"] is None
    assert path.read_bytes() == before
    assert not path.with_name(path.name + ".bak").exists()


@requires_ocr
def test_skip_mode_on_mixed_pdf(tmp_path: Path):
    path = _mixed_pdf(tmp_path)
    result = ocr.collect_ocr(path, jobs=1)
    _assert_contract(result)
    assert result["ocr_pages"] == [2, 3]
    assert result["skipped_pages"] == [1]
    sources = [entry["source"] for entry in result["page_text"]]
    assert sources == ["text", "ocr", "ocr"]
    assert result["page_text"][1]["text"].strip()


@requires_ocr
def test_force_mode_on_tiny_document(tmp_path: Path):
    path = _scanned_pdf(tmp_path, pages=1)
    result = ocr.collect_ocr(path, mode="force", jobs=1)
    _assert_contract(result)
    assert result["mode"] == "force"
    assert result["ocr_pages"] == [1]
    assert result["page_text"][0]["source"] == "ocr"
    assert result["page_text"][0]["text"].strip()


@requires_ocr
def test_page_subset(tmp_path: Path):
    path = _scanned_pdf(tmp_path, pages=3)
    result = ocr.collect_ocr(path, pages="2-3", jobs=1)
    _assert_contract(result)
    assert result["ocr_pages"] == [2, 3]
    assert result["skipped_pages"] == [1]
    assert result["page_text"][0]["source"] == "text"


@requires_ocr
def test_ocr_images_reads_embedded_image_text(tmp_path: Path):
    image = _text_image(tmp_path)
    path = tmp_path / "with-image.pdf"
    pdf = pikepdf.Pdf.new()
    _add_image_region(pdf, image, (72, 500, 300, 80))
    pdf.save(path)
    pdf.close()
    result = ocr.collect_ocr(path, ocr_images=True, jobs=1)
    _assert_contract(result)
    assert result["image_ocr_pages"] == [1]
    assert result["image_text"]
    entry = result["image_text"][0]
    assert entry["page"] == 1
    assert entry["bbox"][2] > 200
    assert "caption" in entry["text"].lower()


@requires_ocr
def test_ocr_images_is_opt_in(tmp_path: Path):
    image = _text_image(tmp_path)
    path = tmp_path / "with-image.pdf"
    pdf = pikepdf.Pdf.new()
    _add_image_region(pdf, image, (72, 500, 300, 80))
    pdf.save(path)
    pdf.close()
    result = ocr.collect_ocr(path, jobs=1)
    assert "image_text" not in result
    assert "image_ocr_pages" not in result


@requires_ocr
def test_image_boxes_tolerate_a_short_cm(tmp_path: Path):
    image = _text_image(tmp_path)
    path = tmp_path / "short-cm.pdf"
    pdf = pikepdf.Pdf.new()
    _add_image_region(pdf, image, (72, 500, 300, 80))
    # Some producers omit the trailing translation zeros of cm.
    pdf.pages[0].obj["/Contents"] = pdf.make_stream(b"q 300 80 72 500 cm /Im0 Do Q")
    pdf.save(path)
    pdf.close()
    with pikepdf.open(path) as opened:
        boxes = ocr._image_boxes(opened.pages[0])
    assert len(boxes) == 1
    assert boxes[0][2] > boxes[0][0]
    assert boxes[0][3] > boxes[0][1]


@requires_ocr
def test_min_text_chars_ocrs_caption_only_pages(tmp_path: Path):
    image = _text_image(tmp_path)
    path = tmp_path / "caption.pdf"
    pdf = pikepdf.Pdf.new()
    _add_image_region(pdf, image, (72, 500, 300, 80))
    pdf.save(path)
    pdf.close()
    kept = ocr.collect_ocr(path, jobs=1)
    assert kept["page_text"][0]["source"] == "text"
    forced = ocr.collect_ocr(path, min_text_chars=40, jobs=1)
    entry = forced["page_text"][0]
    assert entry["source"] == "ocr"
    assert entry["original_text"].strip()
    assert forced["ocr_pages"] == [1]


@requires_ocr
def test_missing_language_error(tmp_path: Path):
    path = _scanned_pdf(tmp_path, pages=1)
    with pytest.raises(CalpdfError) as excinfo:
        ocr.collect_ocr(path, lang="zzz", jobs=1)
    assert excinfo.value.code == ErrorCode.TOOL_FAILED
    assert excinfo.value.detail["reason"] == "missing_language"
    assert "Available languages" in str(excinfo.value)


@requires_ocr
def test_in_place_write_keeps_backup(tmp_path: Path):
    path = _scanned_pdf(tmp_path, pages=1)
    original = path.read_bytes()
    result = ocr.collect_ocr(path, mode="force", in_place=True, jobs=1)
    _assert_contract(result)
    backup = path.with_name(path.name + ".bak")
    assert result["in_place"] is True
    assert result["output"] == str(path)
    assert result["backup"] == str(backup)
    assert backup.read_bytes() == original
    assert path.read_bytes() != original
    assert any(text.strip() for text in ocr.read_page_text(path))


@requires_ocr
def test_pdf_output_writes_new_file(tmp_path: Path):
    path = _scanned_pdf(tmp_path, pages=1)
    original = path.read_bytes()
    out = tmp_path / "searchable.pdf"
    result = ocr.collect_ocr(path, mode="force", pdf_output=out, jobs=1)
    _assert_contract(result)
    assert result["output"] == str(out)
    assert result["in_place"] is False
    assert result["backup"] is None
    assert path.read_bytes() == original
    assert out.is_file()
    assert any(text.strip() for text in ocr.read_page_text(out))


@requires_ocr
def test_ocr_page_returns_recognized_text(tmp_path: Path):
    path = _scanned_pdf(tmp_path, pages=2)
    work = tmp_path / "work"
    text = ocr.ocr_page(path, 2, 150, "eng", work)
    assert text.strip()
    assert (work / "page-00002-ocr.pdf").is_file()


def test_ocr_page_rejects_out_of_range(
    monkeypatch, sample_pdf_with_toc: Path, tmp_path: Path
):
    monkeypatch.setattr(ocr.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(ocr, "_check_language", lambda lang, binary: None)
    with pytest.raises(CalpdfError) as excinfo:
        ocr.ocr_page(sample_pdf_with_toc, 99, 300, "eng", tmp_path)
    assert excinfo.value.code == ErrorCode.ARGUMENT


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _payload(**overrides) -> dict:
    payload = {
        "schema_version": 1,
        "file": "x.pdf",
        "pages": 1,
        "backend": "ocrmypdf",
        "backend_version": "17.15.1",
        "language": "eng",
        "lang": "eng",
        "mode": "skip",
        "dpi": 300,
        "ocr_pages": [],
        "skipped_pages": [1],
        "rotated_pages": 0,
        "page_text": [{"page": 1, "source": "text", "text": "hi"}],
        "output": None,
        "in_place": False,
        "backup": None,
        "warnings": [],
    }
    payload.update(overrides)
    return payload


def test_cli_json_to_file(monkeypatch, sample_pdf_with_toc: Path, tmp_path: Path):
    monkeypatch.setattr(ocr, "collect_ocr", lambda *args, **kwargs: _payload())
    out = tmp_path / "pages.json"
    result = runner.invoke(app, ["ocr", str(sample_pdf_with_toc), "-o", str(out)])
    assert result.exit_code == 0, result.output
    data = json.loads(out.read_text())
    assert data["pages"] == 1
    assert set(data) >= CONTRACT_KEYS


def test_cli_text_output(monkeypatch, sample_pdf_with_toc: Path, tmp_path: Path):
    payload = _payload(
        ocr_pages=[1],
        skipped_pages=[],
        page_text=[{"page": 1, "source": "ocr", "text": "hello"}],
    )
    monkeypatch.setattr(ocr, "collect_ocr", lambda *args, **kwargs: payload)
    result = runner.invoke(app, ["ocr", str(sample_pdf_with_toc), "--format", "text"])
    assert result.exit_code == 0, result.output
    assert "===== page 1 (ocr) =====" in result.output
    assert "hello" in result.output


def test_cli_text_output_to_file(
    monkeypatch, sample_pdf_with_toc: Path, tmp_path: Path
):
    monkeypatch.setattr(ocr, "collect_ocr", lambda *args, **kwargs: _payload())
    out = tmp_path / "pages.txt"
    result = runner.invoke(
        app,
        ["ocr", str(sample_pdf_with_toc), "--format", "text", "-o", str(out)],
    )
    assert result.exit_code == 0, result.output
    assert "===== page 1 (text) =====" in out.read_text()


def test_cli_output_refuses_to_overwrite(
    monkeypatch, sample_pdf_with_toc: Path, tmp_path: Path
):
    monkeypatch.setattr(ocr, "collect_ocr", lambda *args, **kwargs: _payload())
    out = tmp_path / "pages.json"
    out.write_text("existing")

    result = runner.invoke(app, ["ocr", str(sample_pdf_with_toc), "-o", str(out)])

    assert result.exit_code == 1
    assert "already exists" in result.output
    assert "--overwrite" in result.output
    assert out.read_text() == "existing"


def test_cli_output_overwrites_with_the_flag(
    monkeypatch, sample_pdf_with_toc: Path, tmp_path: Path
):
    monkeypatch.setattr(ocr, "collect_ocr", lambda *args, **kwargs: _payload())
    out = tmp_path / "pages.json"
    out.write_text("existing")

    result = runner.invoke(
        app, ["ocr", str(sample_pdf_with_toc), "-o", str(out), "--overwrite"]
    )

    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text())["pages"] == 1


def test_cli_error_exit(monkeypatch, sample_pdf_with_toc: Path):
    def boom(*args, **kwargs):
        raise AppError("no tesseract")

    monkeypatch.setattr(ocr, "collect_ocr", boom)
    result = runner.invoke(app, ["ocr", str(sample_pdf_with_toc)])
    assert result.exit_code == 1
    assert "no tesseract" in result.output


def test_cli_rejects_pdf_output_and_in_place(sample_pdf_with_toc: Path, tmp_path: Path):
    result = runner.invoke(
        app,
        [
            "ocr",
            str(sample_pdf_with_toc),
            "--pdf-output",
            str(tmp_path / "out.pdf"),
            "--in-place",
        ],
    )
    assert result.exit_code == 1
    assert "not both" in result.output


# ---------------------------------------------------------------------------
# Region OCR
# ---------------------------------------------------------------------------


def test_parse_bbox_accepts_four_numbers():
    assert ocr._parse_bbox("10, 20.5, 30, 40") == (10.0, 20.5, 30.0, 40.0)


@pytest.mark.parametrize(
    "value",
    [
        "1,2,3",
        "a,b,c,d",
        "0,0,0,10",
        "0,0,10,-1",
        "-1,0,10,10",
        "nan,0,10,10",
        "0,0,inf,10",
    ],
)
def test_parse_bbox_rejects_invalid(value):
    with pytest.raises(CalpdfError) as excinfo:
        ocr._parse_bbox(value)
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_collect_ocr_region_requires_one_page(sample_pdf_with_toc: Path):
    with pytest.raises(CalpdfError, match="exactly one page") as excinfo:
        ocr.collect_ocr(sample_pdf_with_toc, bbox="10,10,100,50")
    assert excinfo.value.code == ErrorCode.ARGUMENT
    with pytest.raises(CalpdfError, match="exactly one page"):
        ocr.collect_ocr(sample_pdf_with_toc, pages="1-2", bbox="10,10,100,50")


@pytest.mark.parametrize("target", ["pdf_output", "in_place"])
def test_collect_ocr_region_refuses_write_targets(
    sample_pdf_with_toc: Path, tmp_path: Path, target: str
):
    options = (
        {"pdf_output": tmp_path / "out.pdf"}
        if target == "pdf_output"
        else {"in_place": True}
    )
    with pytest.raises(CalpdfError, match="text-only") as excinfo:
        ocr.collect_ocr(sample_pdf_with_toc, pages="1", bbox="10,10,100,50", **options)
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_collect_ocr_region_rejects_bbox_outside_the_page(sample_pdf_with_toc: Path):
    with pytest.raises(CalpdfError, match="does not intersect") as excinfo:
        ocr.collect_ocr(sample_pdf_with_toc, pages="1", bbox="700,10,10,10")
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_region_geometry_error_wins_over_missing_tools(
    monkeypatch, sample_pdf_with_toc: Path
):
    # A bad bbox is an argument error even when the OCR tools are absent,
    # as on a bare CI runner.
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    with pytest.raises(CalpdfError, match="does not intersect") as excinfo:
        ocr.collect_ocr(sample_pdf_with_toc, pages="1", bbox="700,10,10,10")
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_region_requires_tools_after_validating_the_bbox(
    monkeypatch, sample_pdf_with_toc: Path
):
    monkeypatch.setattr(ocr.shutil, "which", lambda name: None)
    with pytest.raises(CalpdfError, match="not found on PATH") as excinfo:
        ocr.collect_ocr(sample_pdf_with_toc, pages="1", bbox="10,10,100,50")
    assert excinfo.value.code == ErrorCode.TOOL_MISSING


@requires_ocr
def test_region_ocr_reads_one_page(tmp_path: Path):
    path = _text_pdf(tmp_path, text="Region OCR text", pages=2)
    result = ocr.collect_ocr(path, pages="1", bbox="60,50,400,100", dpi=150, jobs=1)
    assert set(result) >= CONTRACT_KEYS | {"bbox"}
    assert result["schema_version"] == 1
    assert result["backend"] == "tesseract"
    assert result["backend_version"]
    assert len(result["page_text"]) == result["pages"]
    assert result["mode"] == "region"
    assert result["bbox"] == [60.0, 50.0, 400.0, 100.0]
    assert result["ocr_pages"] == [1]
    assert result["skipped_pages"] == [2]
    assert "region" in result["page_text"][0]["text"].lower()
    assert result["page_text"][1]["text"] == ""
    assert result["output"] is None


@requires_ocr
def test_region_ocr_clamps_to_the_page(tmp_path: Path):
    path = _text_pdf(tmp_path, text="Clamped region text")
    result = ocr.collect_ocr(path, pages="1", bbox="60,50,1000,1000", dpi=150, jobs=1)
    assert result["bbox"] == [60.0, 50.0, 1000.0, 1000.0]
    assert any("clamped" in warning for warning in result["warnings"])


def test_cli_region_passes_bbox(monkeypatch, sample_pdf_with_toc: Path):
    captured: dict = {}

    def fake_collect(input_pdf, **kwargs):
        captured.update(kwargs)
        return _payload(
            mode="region",
            bbox=[1, 2, 3, 4],
            ocr_pages=[1],
            skipped_pages=[2, 3, 4, 5],
        )

    monkeypatch.setattr(ocr, "collect_ocr", fake_collect)
    result = runner.invoke(
        app,
        [
            "ocr",
            str(sample_pdf_with_toc),
            "--pages",
            "1",
            "--bbox",
            "1,2,3,4",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured["bbox"] == "1,2,3,4"
    assert json.loads(result.output)["bbox"] == [1, 2, 3, 4]


def test_cli_region_refuses_pdf_output(sample_pdf_with_toc: Path, tmp_path: Path):
    result = runner.invoke(
        app,
        [
            "ocr",
            str(sample_pdf_with_toc),
            "--pages",
            "1",
            "--bbox",
            "1,2,3,4",
            "--pdf-output",
            str(tmp_path / "out.pdf"),
        ],
    )
    assert result.exit_code == 1
    assert "text-only" in result.output


def test_page_source_marks_redo_pages_as_ocr():
    selected = {1}
    # Redo re-processes the page even when the text is unchanged.
    assert ocr._page_source(1, selected, "redo", "same", "same") == "ocr"
    assert ocr._page_source(1, selected, "redo", "", "") == "ocr-empty"
    assert ocr._page_source(1, selected, "skip", "same", "same") == "text"
    assert ocr._page_source(2, selected, "redo", "same", "same") == "text"


def _pdf_with_rotations(path: Path, rotations: list[int]) -> Path:
    pdf = pikepdf.Pdf.new()
    for rotation in rotations:
        page = pdf.add_blank_page(page_size=(612, 792))
        if rotation:
            page.obj["/Rotate"] = rotation
    pdf.save(path)
    pdf.close()
    return path


def test_count_rotated_counts_only_listed_pages(tmp_path: Path):
    source = _pdf_with_rotations(tmp_path / "before.pdf", [90, 0, 180])
    output = _pdf_with_rotations(tmp_path / "after.pdf", [0, 0, 90])
    assert ocr._count_rotated(source, output, [1, 2, 3]) == 2
    assert ocr._count_rotated(source, output, [1]) == 1
    assert ocr._count_rotated(source, output, [2]) == 0
    assert ocr._count_rotated(source, output, []) == 0


def test_count_rotated_missing_or_unreadable_output_is_not_rotated(tmp_path: Path):
    source = _pdf_with_rotations(tmp_path / "before.pdf", [90])
    output = _pdf_with_rotations(tmp_path / "after.pdf", [0])
    assert ocr._count_rotated(source, output, [99]) == 0
    assert ocr._count_rotated(source, tmp_path / "missing.pdf", [1]) == 0


@requires_ocr
def test_collect_ocr_reports_rotated_pages(tmp_path: Path):
    path = tmp_path / "sideways.pdf"
    pdf = pikepdf.Pdf.new()
    _add_text_page(pdf, "Rotated OCR heading text for detection")
    pdf.pages[0].obj["/Rotate"] = 90
    pdf.save(path)
    pdf.close()
    plain = ocr.collect_ocr(path, mode="force", dpi=300, jobs=1)
    assert plain["rotated_pages"] == 0
    rotated = ocr.collect_ocr(path, mode="force", rotate_pages=True, dpi=300, jobs=1)
    assert rotated["ocr_pages"] == [1]
    assert rotated["rotated_pages"] == 1


# ---------------------------------------------------------------------------
# Engine options
# ---------------------------------------------------------------------------


def _engine_command(**overrides) -> list[str]:
    options: dict[str, Any] = {
        "lang": "eng",
        "mode": "skip",
        "dpi": 300,
        "jobs": 1,
        "pages": None,
        "deskew": False,
        "rotate_pages": False,
        "clean": False,
        "remove_background": False,
        "invalidate_signatures": False,
        "timeout": 0,
    }
    options.update(overrides)
    return ocr._ocrmypdf_command(
        "ocrmypdf",
        Path("in.pdf"),
        Path("out.pdf"),
        Path("sidecar.txt"),
        **options,
    )


def test_ocrmypdf_command_passes_psm_and_oem():
    cmd = _engine_command(psm=6, oem=1)
    assert cmd[cmd.index("--tesseract-pagesegmode") + 1] == "6"
    assert cmd[cmd.index("--tesseract-oem") + 1] == "1"


def test_ocrmypdf_command_leaves_engine_defaults_alone():
    cmd = _engine_command()
    assert "--tesseract-pagesegmode" not in cmd
    assert "--tesseract-oem" not in cmd
    assert cmd[cmd.index("--oversample") + 1] == "300"


def test_tesseract_command_engine_options(tmp_path: Path):
    image = tmp_path / "page.png"
    cmd = ocr._tesseract_command("tesseract", image, "eng", psm=6, oem=1, tsv=True)
    assert cmd == [
        "tesseract",
        str(image),
        "stdout",
        "-l",
        "eng",
        "--psm",
        "6",
        "--oem",
        "1",
        "tsv",
    ]
    assert ocr._tesseract_command("tesseract", image, "eng") == [
        "tesseract",
        str(image),
        "stdout",
        "-l",
        "eng",
    ]


@pytest.mark.parametrize(
    ("option", "value"),
    [("psm", -1), ("psm", 14), ("oem", -1), ("oem", 4)],
)
def test_collect_ocr_rejects_invalid_engine_options(
    sample_pdf_with_toc: Path, option: str, value: int
):
    with pytest.raises(CalpdfError) as excinfo:
        options: dict[str, Any] = {option: value}
        ocr.collect_ocr(sample_pdf_with_toc, **options)
    assert excinfo.value.code == ErrorCode.ARGUMENT
    assert option in str(excinfo.value)


def test_cli_passes_engine_options(monkeypatch, sample_pdf_with_toc: Path):
    captured: dict = {}

    def fake_collect(input_pdf, **kwargs):
        captured.update(kwargs)
        return _payload()

    monkeypatch.setattr(ocr, "collect_ocr", fake_collect)
    result = runner.invoke(
        app,
        ["ocr", str(sample_pdf_with_toc), "--psm", "6", "--oem", "1"],
    )
    assert result.exit_code == 0, result.output
    assert captured["psm"] == 6
    assert captured["oem"] == 1


# ---------------------------------------------------------------------------
# Layout-aware OCR
# ---------------------------------------------------------------------------


def _box(x0: float, y0: float, x1: float, y1: float) -> dict:
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1}


def test_xy_cut_reads_columns_left_to_right():
    heading = _box(100, 0, 900, 40)
    left = [_box(100, 100, 400, 130), _box(100, 150, 400, 180)]
    right = [_box(600, 100, 900, 130), _box(600, 150, 900, 180)]

    groups = ocr._xy_cut([heading, *right, *left], threshold=50)

    assert [len(group) for group in groups] == [1, 2, 2]
    assert groups[0] == [heading]
    assert groups[1] == left
    assert groups[2] == right


def test_xy_cut_handles_empty_input():
    assert ocr._xy_cut([], threshold=10) == []


def test_largest_gap():
    assert ocr._largest_gap([(0, 10), (80, 100), (20, 30)], minimum=20) == (30, 80)
    assert ocr._largest_gap([(0, 10), (20, 30)], minimum=20) is None
    assert ocr._largest_gap([], minimum=20) is None


def _tsv(records: list[dict]) -> str:
    header = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
        "left\ttop\twidth\theight\tconf\ttext"
    )
    rows = [header]
    for record in records:
        rows.append(
            "\t".join(
                str(record.get(key, ""))
                for key in (
                    "level",
                    "page",
                    "block",
                    "paragraph",
                    "line",
                    "word",
                    "left",
                    "top",
                    "width",
                    "height",
                    "confidence",
                    "text",
                )
            )
        )
    return "\n".join(rows)


def _line(left: int, top: int, width: int, height: int = 20) -> dict:
    return {
        "level": 4,
        "page": 1,
        "block": 1,
        "paragraph": 1,
        "line": 1,
        "word": 0,
        "left": left,
        "top": top,
        "width": width,
        "height": height,
        "confidence": -1,
        "text": "",
    }


def test_tsv_records_parse_lines_and_words():
    data = _tsv(
        [
            _line(10, 20, 100),
            {
                **_line(10, 20, 40),
                "level": 5,
                "word": 1,
                "confidence": 91.5,
                "text": "hello",
            },
        ]
    )
    records = ocr._tsv_records(data)
    assert len(records) == 2
    assert records[0]["level"] == 4
    assert (records[0]["x0"], records[0]["y0"], records[0]["x1"]) == (10, 20, 110)
    assert records[1]["text"] == "hello"
    assert records[1]["confidence"] == 91.5
    assert [line["level"] for line in ocr._tsv_lines(records)] == [4]


def _table_pdf(path: Path) -> Path:
    """One page with a 3x3 text grid and a heading above it."""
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
    page.obj["/Contents"] = pdf.make_stream(
        b"\n".join(
            [
                b"BT /F1 12 Tf 72 700 Td (Heading text) Tj ET",
                b"BT /F1 11 Tf 82 650 Td (x) Tj ET",
                b"BT /F1 11 Tf 202 650 Td (f) Tj ET",
                b"BT /F1 11 Tf 82 630 Td (1) Tj ET",
                b"BT /F1 11 Tf 202 630 Td (4) Tj ET",
                b"0.5 w 75 660 m 420 660 l S 75 640 m 420 640 l S",
                b"75 620 m 420 620 l S 75 600 m 420 600 l S",
                b"75 600 m 75 660 l S 195 600 m 195 660 l S",
                b"315 600 m 315 660 l S 420 600 m 420 660 l S",
            ]
        )
    )
    pdf.save(path)
    pdf.close()
    return path


def test_layout_aware_page_orders_columns_and_table(monkeypatch, tmp_path: Path):
    from calpdf.layout import collect_layout

    path = _table_pdf(tmp_path / "table.pdf")
    table = collect_layout(path)["layout"][0]["tables"][0]
    table_top = table["y"]

    calls: list[str] = []

    def fake_run(cmd, timeout=None):
        calls.append(cmd[0])
        if cmd[0].endswith("pdftoppm"):
            prefix = Path(cmd[-1])
            Image.new("RGB", (1224, 1584), "white").save(prefix.with_suffix(".png"))
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[-1] == "tsv":
            # Two columns at the same heights, plus one line inside the table.
            scale = 2.0
            lines = [
                _line(100, 100, 300),
                _line(100, 150, 300),
                _line(700, 100, 300),
                _line(700, 150, 300),
                _line(
                    200,
                    int(table_top * scale) + 10,
                    500,
                ),
            ]
            return subprocess.CompletedProcess(cmd, 0, _tsv(lines), "")
        name = Path(cmd[1]).stem
        if "-t" in name:
            return subprocess.CompletedProcess(cmd, 0, "cell", "")
        return subprocess.CompletedProcess(cmd, 0, f"block-{name}", "")

    monkeypatch.setattr(ocr, "_run_command", fake_run)
    with pdfplumber.open(path) as document:
        text, regions = ocr._layout_aware_page(
            path,
            1,
            document.pages[0],
            dpi=144,
            lang="eng",
            tesseract_bin="tesseract",
            pdftoppm_bin="pdftoppm",
            psm=None,
            oem=None,
            timeout=0,
            warnings=[],
        )

    assert regions >= 3
    parts = text.splitlines()
    assert parts[0].startswith("block-")
    assert " | " in text
    # Three rows of three cells.
    assert text.count("cell") == 9


def test_collect_layout_ocr_skips_pages_with_text(
    monkeypatch, sample_pdf_with_toc: Path
):
    monkeypatch.setattr(ocr, "_require_tool", lambda name, hint: f"/usr/bin/{name}")
    monkeypatch.setattr(ocr, "_check_language", lambda lang, binary: None)
    monkeypatch.setattr(ocr, "_backend_version", lambda binary: "5.5.5")
    monkeypatch.setattr(ocr, "read_page_text", lambda path: ["existing"] * 5)

    def unexpected(*args, **kwargs):
        raise AssertionError("layout OCR must not run on a page with text")

    monkeypatch.setattr(ocr, "_layout_aware_page", unexpected)
    result = ocr.collect_layout_ocr(sample_pdf_with_toc)

    assert result["layout_aware"] is True
    assert result["backend"] == "tesseract"
    assert result["ocr_pages"] == []
    assert result["skipped_pages"] == [1, 2, 3, 4, 5]
    assert all(entry["source"] == "text" for entry in result["page_text"])
    assert result["output"] is None
    assert result["in_place"] is False


def test_collect_layout_ocr_force_runs_every_page(
    monkeypatch, sample_pdf_with_toc: Path
):
    monkeypatch.setattr(ocr, "_require_tool", lambda name, hint: f"/usr/bin/{name}")
    monkeypatch.setattr(ocr, "_check_language", lambda lang, binary: None)
    monkeypatch.setattr(ocr, "_backend_version", lambda binary: "5.5.5")
    monkeypatch.setattr(ocr, "read_page_text", lambda path: ["old"] * 5)
    monkeypatch.setattr(
        ocr, "_layout_aware_page", lambda *args, **kwargs: ("new text", 3)
    )
    result = ocr.collect_layout_ocr(sample_pdf_with_toc, mode="force", psm=6, oem=1)

    assert result["ocr_pages"] == [1, 2, 3, 4, 5]
    assert result["skipped_pages"] == []
    assert result["psm"] == 6
    assert result["oem"] == 1
    entry = result["page_text"][0]
    assert entry["source"] == "ocr"
    assert entry["region_count"] == 3
    assert entry["original_text"] == "old"


def test_collect_layout_ocr_min_text_chars_reprocesses_short_pages(
    monkeypatch, sample_pdf_with_toc: Path
):
    monkeypatch.setattr(ocr, "_require_tool", lambda name, hint: f"/usr/bin/{name}")
    monkeypatch.setattr(ocr, "_check_language", lambda lang, binary: None)
    monkeypatch.setattr(ocr, "_backend_version", lambda binary: "5.5.5")
    monkeypatch.setattr(ocr, "read_page_text", lambda path: ["cap"] * 5)
    seen: list[int] = []

    def fake_page(input_pdf, number, *args, **kwargs):
        seen.append(number)
        return ("", 2)

    monkeypatch.setattr(ocr, "_layout_aware_page", fake_page)
    result = ocr.collect_layout_ocr(sample_pdf_with_toc, min_text_chars=10, pages="1-2")

    assert seen == [1, 2]
    assert result["ocr_pages"] == [1, 2]
    assert result["page_text"][0]["source"] == "ocr-empty"


@pytest.mark.parametrize("target", ["pdf_output", "in_place"])
def test_layout_aware_refuses_write_targets(
    sample_pdf_with_toc: Path, tmp_path: Path, target: str
):
    options = (
        {"pdf_output": tmp_path / "out.pdf"}
        if target == "pdf_output"
        else {"in_place": True}
    )
    with pytest.raises(CalpdfError, match="text-only") as excinfo:
        ocr.collect_ocr(sample_pdf_with_toc, layout_aware=True, **options)
    assert excinfo.value.code == ErrorCode.ARGUMENT


@pytest.mark.parametrize(
    "extra",
    [{"bbox": "1,2,3,4"}, {"ocr_images": True}],
)
def test_layout_aware_refuses_incompatible_options(
    sample_pdf_with_toc: Path, extra: dict
):
    with pytest.raises(CalpdfError, match="cannot be combined") as excinfo:
        ocr.collect_ocr(sample_pdf_with_toc, layout_aware=True, **extra)
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_cli_passes_layout_aware(monkeypatch, sample_pdf_with_toc: Path):
    captured: dict = {}

    def fake_collect(input_pdf, **kwargs):
        captured.update(kwargs)
        return _payload(layoutAware=True)

    monkeypatch.setattr(ocr, "collect_ocr", fake_collect)
    result = runner.invoke(app, ["ocr", str(sample_pdf_with_toc), "--layout-aware"])
    assert result.exit_code == 0, result.output
    assert captured["layout_aware"] is True


@requires_ocr
def test_layout_aware_reads_a_scanned_page(tmp_path: Path):
    path = _scanned_pdf(tmp_path, pages=1)
    result = ocr.collect_ocr(path, mode="force", layout_aware=True, dpi=150, jobs=1)
    assert result["layout_aware"] is True
    assert result["backend"] == "tesseract"
    assert result["ocr_pages"] == [1]
    entry = result["page_text"][0]
    assert entry["source"] == "ocr"
    assert entry["text"].strip()
    assert entry["region_count"] >= 1
    assert result["output"] is None
