import io
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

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
    "schemaVersion",
    "file",
    "pages",
    "backend",
    "backendVersion",
    "language",
    "mode",
    "dpi",
    "ocrPages",
    "skippedPages",
    "pageText",
    "output",
    "inPlace",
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
    assert result["schemaVersion"] == 1
    assert result["backend"] == "ocrmypdf"
    assert result["backendVersion"]
    assert len(result["pageText"]) == result["pages"]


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
    assert result["ocrPages"] == []
    assert result["skippedPages"] == [1, 2]
    assert all(entry["source"] == "text" for entry in result["pageText"])
    assert result["output"] is None
    assert result["inPlace"] is False
    assert result["backup"] is None
    assert path.read_bytes() == before
    assert not path.with_name(path.name + ".bak").exists()


@requires_ocr
def test_skip_mode_on_mixed_pdf(tmp_path: Path):
    path = _mixed_pdf(tmp_path)
    result = ocr.collect_ocr(path, jobs=1)
    _assert_contract(result)
    assert result["ocrPages"] == [2, 3]
    assert result["skippedPages"] == [1]
    sources = [entry["source"] for entry in result["pageText"]]
    assert sources == ["text", "ocr", "ocr"]
    assert result["pageText"][1]["text"].strip()


@requires_ocr
def test_force_mode_on_tiny_document(tmp_path: Path):
    path = _scanned_pdf(tmp_path, pages=1)
    result = ocr.collect_ocr(path, mode="force", jobs=1)
    _assert_contract(result)
    assert result["mode"] == "force"
    assert result["ocrPages"] == [1]
    assert result["pageText"][0]["source"] == "ocr"
    assert result["pageText"][0]["text"].strip()


@requires_ocr
def test_page_subset(tmp_path: Path):
    path = _scanned_pdf(tmp_path, pages=3)
    result = ocr.collect_ocr(path, pages="2-3", jobs=1)
    _assert_contract(result)
    assert result["ocrPages"] == [2, 3]
    assert result["skippedPages"] == [1]
    assert result["pageText"][0]["source"] == "text"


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
    assert result["imageOcrPages"] == [1]
    assert result["imageText"]
    entry = result["imageText"][0]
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
    assert "imageText" not in result
    assert "imageOcrPages" not in result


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
    assert kept["pageText"][0]["source"] == "text"
    forced = ocr.collect_ocr(path, min_text_chars=40, jobs=1)
    entry = forced["pageText"][0]
    assert entry["source"] == "ocr"
    assert entry["originalText"].strip()
    assert forced["ocrPages"] == [1]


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
    assert result["inPlace"] is True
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
    assert result["inPlace"] is False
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
        "schemaVersion": 1,
        "file": "x.pdf",
        "pages": 1,
        "backend": "ocrmypdf",
        "backendVersion": "17.15.1",
        "language": "eng",
        "lang": "eng",
        "mode": "skip",
        "dpi": 300,
        "ocrPages": [],
        "skippedPages": [1],
        "pageText": [{"page": 1, "source": "text", "text": "hi"}],
        "output": None,
        "inPlace": False,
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
        ocrPages=[1],
        skippedPages=[],
        pageText=[{"page": 1, "source": "ocr", "text": "hello"}],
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


@requires_ocr
def test_region_ocr_reads_one_page(tmp_path: Path):
    path = _text_pdf(tmp_path, text="Region OCR text", pages=2)
    result = ocr.collect_ocr(path, pages="1", bbox="60,50,400,100", dpi=150, jobs=1)
    assert set(result) >= CONTRACT_KEYS | {"bbox"}
    assert result["schemaVersion"] == 1
    assert result["backend"] == "tesseract"
    assert result["backendVersion"]
    assert len(result["pageText"]) == result["pages"]
    assert result["mode"] == "region"
    assert result["bbox"] == [60.0, 50.0, 400.0, 100.0]
    assert result["ocrPages"] == [1]
    assert result["skippedPages"] == [2]
    assert "region" in result["pageText"][0]["text"].lower()
    assert result["pageText"][1]["text"] == ""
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
            ocrPages=[1],
            skippedPages=[2, 3, 4, 5],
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
