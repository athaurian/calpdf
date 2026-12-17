"""Math OCR command: bbox validation, dependency errors, and LaTeX output."""

import base64
import io
import json
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import CliRunner

from calpdf import math_ocr
from calpdf.cli import app
from calpdf.common import ToolMissingError
from calpdf.errors import CalpdfError, ErrorCode
from calpdf.nim import NimError

runner = CliRunner()

RAW_LATEX = "$$\\frac{a}{b}$$"
LATEX = "\\frac{a}{b}"


def _fake_render(input_pdf, page_number, bbox, dpi, workdir):
    """Stand in for pdftoppm: write a small PNG and return it."""
    path = workdir / "region.png"
    Image.new("RGB", (24, 12), "white").save(path)
    return path


class _FakeClient:
    """Stand in for the hosted client and record the chat call."""

    def __init__(
        self, calls: dict, reply: str = RAW_LATEX, error: Exception | None = None
    ):
        self.calls = calls
        self.reply = reply
        self.error = error

    def chat(self, model, messages, *, max_tokens=2048, temperature=0.0):
        self.calls["model"] = model
        self.calls["max_tokens"] = max_tokens
        self.calls["temperature"] = temperature
        content = messages[0]["content"]
        self.calls["prompt"] = content[1]["text"]
        data_url = content[0]["image_url"]["url"]
        raw = base64.b64decode(data_url.split(",", 1)[1])
        with Image.open(io.BytesIO(raw)) as image:
            self.calls["size"] = image.size
        if self.error is not None:
            raise self.error
        return self.reply


def _patch_success(monkeypatch, reply: str = RAW_LATEX, error=None) -> dict:
    """Replace the tools and the hosted client with fakes."""
    calls: dict = {}
    fake = _FakeClient(calls, reply=reply, error=error)
    monkeypatch.setattr(math_ocr, "require_tool", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(math_ocr, "_render_region", _fake_render)
    monkeypatch.setattr(math_ocr, "_default_client", lambda: fake)
    return calls


# ---------------------------------------------------------------------------
# bbox validation
# ---------------------------------------------------------------------------


def test_parse_bbox_accepts_four_corners():
    assert math_ocr._parse_bbox("10, 20.5, 30, 40") == (10.0, 20.5, 30.0, 40.0)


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
        "10,10,5,20",
    ],
)
def test_parse_bbox_rejects_invalid(value):
    with pytest.raises(CalpdfError) as excinfo:
        math_ocr._parse_bbox(value)
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_geometry_error_wins_over_missing_tools(monkeypatch, sample_pdf_with_toc: Path):
    # A bad bbox is an argument error even when the tools are absent, as on a
    # bare CI runner.
    def fail_tool(name):
        raise AssertionError("tools must not be checked before the geometry")

    monkeypatch.setattr(math_ocr, "require_tool", fail_tool)
    with pytest.raises(CalpdfError, match="does not intersect") as excinfo:
        math_ocr.collect_math_ocr(sample_pdf_with_toc, 1, "700,10,710,20")
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_page_must_be_in_range(sample_pdf_with_toc: Path):
    with pytest.raises(CalpdfError, match="outside") as excinfo:
        math_ocr.collect_math_ocr(sample_pdf_with_toc, 99, "10,10,100,50")
    assert excinfo.value.code == ErrorCode.ARGUMENT


# ---------------------------------------------------------------------------
# Missing dependencies
# ---------------------------------------------------------------------------


def test_missing_account_key_reports_the_env_var(
    monkeypatch, sample_pdf_with_toc: Path
):
    monkeypatch.setattr(math_ocr, "require_tool", lambda name: f"/usr/bin/{name}")
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    with pytest.raises(CalpdfError, match="NVIDIA_API_KEY") as excinfo:
        math_ocr.collect_math_ocr(sample_pdf_with_toc, 1, "10,10,100,50")
    assert excinfo.value.code == ErrorCode.TOOL_MISSING
    assert excinfo.value.detail == {"tool": "nim-client", "env": "NVIDIA_API_KEY"}


def test_missing_pdftoppm_reports_the_tool(monkeypatch, sample_pdf_with_toc: Path):
    def missing(name):
        raise ToolMissingError(name)

    monkeypatch.setattr(math_ocr, "require_tool", missing)
    with pytest.raises(ToolMissingError) as excinfo:
        math_ocr.collect_math_ocr(sample_pdf_with_toc, 1, "10,10,100,50")
    assert excinfo.value.code == ErrorCode.TOOL_MISSING
    assert excinfo.value.detail["tool"] == "pdftoppm"


# ---------------------------------------------------------------------------
# Mocked successful OCR
# ---------------------------------------------------------------------------


def test_collect_math_ocr_returns_latex(monkeypatch, sample_pdf_with_toc: Path):
    calls = _patch_success(monkeypatch)
    result = math_ocr.collect_math_ocr(sample_pdf_with_toc, 1, "60,50,400,100", dpi=150)
    assert result == {
        "schema_version": 1,
        "file": str(sample_pdf_with_toc),
        "page": 1,
        "pages": 5,
        "bbox": [60.0, 50.0, 400.0, 100.0],
        "dpi": 150,
        "backend": "nvidia-nim-chat",
        "model": math_ocr._MODEL,
        "latex": LATEX,
        "warnings": [],
    }
    assert calls["temperature"] == 0.0
    assert calls["size"] == (24, 12)
    assert calls["model"] == math_ocr._MODEL
    assert calls["max_tokens"] == 32768
    assert "Transcribe the mathematical formula" in calls["prompt"]


def test_collect_math_ocr_clamps_to_the_page(monkeypatch, sample_pdf_with_toc: Path):
    _patch_success(monkeypatch)
    result = math_ocr.collect_math_ocr(sample_pdf_with_toc, 1, "60,50,1000,1000")
    assert result["bbox"] == [60.0, 50.0, 612.0, 792.0]
    assert any("clamped" in warning for warning in result["warnings"])


def test_collect_math_ocr_reports_model_and_usage(
    monkeypatch, sample_pdf_with_toc: Path
):
    calls = _patch_success(monkeypatch)

    class _DetailedClient(_FakeClient):
        def chat_reply(self, model, messages, *, max_tokens=2048, temperature=0.0):
            self.chat(model, messages, max_tokens=max_tokens, temperature=temperature)
            from types import SimpleNamespace

            return SimpleNamespace(
                content=self.reply,
                model="vendor/reported-model",
                usage={"prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12},
            )

    monkeypatch.setattr(math_ocr, "_default_client", lambda: _DetailedClient(calls))
    result = math_ocr.collect_math_ocr(sample_pdf_with_toc, 1, "60,50,400,100")
    assert result["model"] == "vendor/reported-model"
    assert result["usage"] == {
        "prompt_tokens": 9,
        "completion_tokens": 3,
        "total_tokens": 12,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_math_ocr_prints_json(monkeypatch, sample_pdf_with_toc: Path):
    _patch_success(monkeypatch)
    result = runner.invoke(
        app,
        [
            "math-ocr",
            str(sample_pdf_with_toc),
            "--page",
            "1",
            "--bbox",
            "60,50,400,100",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["backend"] == "nvidia-nim-chat"
    assert payload["latex"] == LATEX


def test_cli_math_ocr_text_format(monkeypatch, sample_pdf_with_toc: Path):
    _patch_success(monkeypatch)
    result = runner.invoke(
        app,
        [
            "math-ocr",
            str(sample_pdf_with_toc),
            "--page",
            "1",
            "--bbox",
            "60,50,400,100",
            "--format",
            "text",
        ],
    )
    assert result.exit_code == 0, result.output
    assert result.output.strip() == LATEX


def test_cli_math_ocr_reports_the_missing_key(monkeypatch, sample_pdf_with_toc: Path):
    monkeypatch.setattr(math_ocr, "require_tool", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(math_ocr, "_render_region", _fake_render)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    result = runner.invoke(
        app,
        ["math-ocr", str(sample_pdf_with_toc), "--page", "1", "--bbox", "10,10,100,50"],
    )
    assert result.exit_code == 1
    assert "NVIDIA_API_KEY" in result.output


def test_hosted_failure_maps_to_tool_failed(monkeypatch, sample_pdf_with_toc: Path):
    _patch_success(monkeypatch, error=NimError("hosted route down"))
    with pytest.raises(
        CalpdfError, match="Hosted formula transcription failed"
    ) as excinfo:
        math_ocr.collect_math_ocr(sample_pdf_with_toc, 1, "60,50,400,100")
    assert excinfo.value.code == ErrorCode.TOOL_FAILED
    assert excinfo.value.detail == {"tool": "nvidia-nim-chat"}


def test_cli_math_ocr_writes_output_file(
    monkeypatch, sample_pdf_with_toc: Path, tmp_path: Path
):
    _patch_success(monkeypatch)
    target = tmp_path / "formula.json"
    args = [
        "math-ocr",
        str(sample_pdf_with_toc),
        "--page",
        "1",
        "--bbox",
        "60,50,400,100",
        "--output",
        str(target),
    ]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert json.loads(target.read_text(encoding="utf-8"))["latex"] == LATEX

    again = runner.invoke(app, args)
    assert again.exit_code == 1
    assert "already exists" in again.output
