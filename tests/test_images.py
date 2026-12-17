"""Images command: native dimensions, page selection, and extraction."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from calpdf import images
from calpdf.cli import app
from calpdf.errors import CalpdfError, ErrorCode

runner = CliRunner()


def test_lists_native_dimensions(mixed_pdf: Path):
    report = images.collect_images(mixed_pdf)
    assert report["count"] == 2
    assert [entry["page"] for entry in report["images"]] == [2, 4]
    for entry in report["images"]:
        assert entry["width"] == 64
        assert entry["height"] == 64
        assert entry["color"] == "gray"
        assert entry["object"].split()[0].isdigit()


def test_page_selection_limits_the_list(mixed_pdf: Path):
    report = images.collect_images(mixed_pdf, pages="4")
    assert report["selection"] == "4"
    assert [entry["page"] for entry in report["images"]] == [4]


def test_extraction_writes_paired_files(mixed_pdf: Path, tmp_path: Path):
    target = tmp_path / "out"
    target.mkdir()
    report = images.collect_images(mixed_pdf, extract=target, prefix="shot")
    extracted = report["extracted"]
    assert len(extracted) == 2
    assert [entry["page"] for entry in extracted] == [2, 4]
    assert all(entry["paired"] for entry in extracted)
    assert report["warnings"] == []
    for entry in extracted:
        path = Path(entry["file"])
        assert path.is_file()
        assert path.suffix == ".png"
        assert path.name.startswith("shot-p")


def test_extraction_needs_an_existing_directory(mixed_pdf: Path, tmp_path: Path):
    with pytest.raises(CalpdfError) as excinfo:
        images.collect_images(mixed_pdf, extract=tmp_path / "missing")
    assert excinfo.value.code == ErrorCode.WRITE


def test_rejects_a_page_outside_the_document(mixed_pdf: Path):
    with pytest.raises(CalpdfError) as excinfo:
        images.collect_images(mixed_pdf, pages="99")
    assert excinfo.value.code == ErrorCode.ARGUMENT


def test_cli_prints_json(mixed_pdf: Path):
    result = runner.invoke(app, ["images", str(mixed_pdf)])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["count"] == 2


def test_cli_text_format(mixed_pdf: Path):
    result = runner.invoke(app, ["images", str(mixed_pdf), "--format", "text"])
    assert result.exit_code == 0, result.output
    assert "2 embedded image(s)" in result.output
    assert "64x64 gray" in result.output
