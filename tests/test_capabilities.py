"""Capability discovery output."""

import json
from types import SimpleNamespace

from calpdf import capabilities

FEATURE_KEYS = {
    "ocr",
    "ocr_text_layer",
    "search",
    "annotations",
    "pages",
    "forms",
    "model",
    "layout",
    "images",
    "cascade",
    "correction",
    "encryption",
}
TOOL_KEYS = {
    "ocrmypdf",
    "tesseract",
    "qpdf",
    "pdftotext",
    "pdftoppm",
    "pdftohtml",
    "pdfimages",
    "gs",
}


def test_contract_shape():
    data = capabilities.collect_capabilities()
    assert data["schema_version"] == 2
    assert isinstance(data["calpdf_version"], str) and data["calpdf_version"]
    assert isinstance(data["commands"], list)
    assert "capabilities" in data["commands"]
    assert set(data["features"]) == FEATURE_KEYS
    assert set(data["external_tools"]) == TOOL_KEYS


def test_command_list_matches_the_registered_cli():
    from calpdf.cli import app

    registered = {command.name for command in app.registered_commands}
    names = capabilities.command_names()
    assert len(names) == 31
    assert len(set(names)) == len(names)
    assert set(names) == registered
    assert list(names) == sorted(names)


def test_json_serializes():
    payload = json.loads(json.dumps(capabilities.collect_capabilities()))
    assert payload["schema_version"] == 2


def test_ocr_feature_is_available():
    data = capabilities.collect_capabilities()
    assert data["features"]["ocr"] is True


def test_missing_external_tool_is_null(monkeypatch):
    monkeypatch.setattr(capabilities.shutil, "which", lambda name: None)
    data = capabilities.collect_capabilities()
    assert data["external_tools"] == dict.fromkeys(TOOL_KEYS)


def test_missing_tool_skips_version_probe(monkeypatch):
    calls: list[object] = []
    monkeypatch.setattr(capabilities.shutil, "which", lambda name: None)
    monkeypatch.setattr(
        capabilities.subprocess, "run", lambda *args, **kwargs: calls.append(args)
    )
    capabilities.collect_capabilities()
    assert calls == []


def test_version_parsed_from_stdout(monkeypatch):
    monkeypatch.setattr(capabilities.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        capabilities.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            stdout="qpdf version 12.4.3\n", stderr="", returncode=0
        ),
    )
    data = capabilities.collect_capabilities()
    assert set(data["external_tools"].values()) == {"12.4.3"}


def test_version_parsed_from_stderr(monkeypatch):
    monkeypatch.setattr(capabilities.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        capabilities.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            stdout="", stderr="pdftotext version 26.11.0\n", returncode=0
        ),
    )
    data = capabilities.collect_capabilities()
    assert data["external_tools"]["pdftotext"] == "26.11.0"


def test_unparsable_version_is_null(monkeypatch):
    monkeypatch.setattr(capabilities.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        capabilities.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout="", stderr="", returncode=1),
    )
    data = capabilities.collect_capabilities()
    assert data["external_tools"] == dict.fromkeys(TOOL_KEYS)


def test_probe_failure_is_tolerated(monkeypatch):
    monkeypatch.setattr(capabilities.shutil, "which", lambda name: f"/usr/bin/{name}")

    def boom(*args, **kwargs):
        raise OSError("cannot execute")

    monkeypatch.setattr(capabilities.subprocess, "run", boom)
    data = capabilities.collect_capabilities()
    assert data["external_tools"] == dict.fromkeys(TOOL_KEYS)


def test_main_prints_json(monkeypatch, capsys):
    monkeypatch.setattr(capabilities.shutil, "which", lambda name: None)
    capabilities.main(fmt=capabilities.CapabilitiesFormat.json)
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["schema_version"] == 2
    assert set(payload["external_tools"]) == TOOL_KEYS


def test_format_enum_has_json_only():
    assert [member.value for member in capabilities.CapabilitiesFormat] == ["json"]
