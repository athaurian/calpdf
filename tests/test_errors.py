"""Error codes and the JSON error envelope."""

import json
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from calpdf import errors
from calpdf.cli import app
from calpdf.common import ToolFailedError, ToolMissingError
from calpdf.errors import CalpdfError, ErrorCode

runner = CliRunner()


@pytest.fixture(autouse=True)
def _reset_error_mode(monkeypatch):
    """Keep the process-wide error mode from leaking between tests."""
    monkeypatch.delenv("CALPDF_JSON_ERRORS", raising=False)
    errors.configure(json_errors=None)
    yield
    monkeypatch.delenv("CALPDF_JSON_ERRORS", raising=False)
    errors.configure(json_errors=None)


@pytest.fixture
def json_mode():
    """Enable the JSON envelope for one test."""
    errors.configure(json_errors=True)
    yield
    errors.configure(json_errors=None)


def _envelope(capsys) -> dict:
    captured = capsys.readouterr()
    assert captured.out == ""
    return json.loads(captured.err)


class TestErrorCode:
    def test_documented_values(self):
        assert ErrorCode.INPUT == "CALPDF-E001"
        assert ErrorCode.ARGUMENT == "CALPDF-E002"
        assert ErrorCode.INVALID_PDF == "CALPDF-E003"
        assert ErrorCode.ENCRYPTED == "CALPDF-E004"
        assert ErrorCode.TOOL_MISSING == "CALPDF-E005"
        assert ErrorCode.TOOL_FAILED == "CALPDF-E006"
        assert ErrorCode.WRITE == "CALPDF-E007"
        assert ErrorCode.VALIDATION == "CALPDF-E008"
        assert ErrorCode.TIMEOUT == "CALPDF-E009"
        assert ErrorCode.UNKNOWN == "CALPDF-E000"

    def test_values_are_unique(self):
        values = [member.value for member in ErrorCode]
        assert len(values) == 10
        assert len(values) == len(set(values))

    def test_members_are_strings(self):
        assert isinstance(ErrorCode.INPUT, str)
        assert ErrorCode.INPUT == "CALPDF-E001"
        assert ErrorCode.INPUT.value == "CALPDF-E001"

    def test_envelope_code_is_plain_str(self):
        exc = CalpdfError("missing", code=ErrorCode.INPUT)
        assert type(exc.code) is str
        code = exc.to_dict()["error"]["code"]
        assert type(code) is str
        assert code == "CALPDF-E001"


class TestCalpdfError:
    def test_defaults(self):
        exc = CalpdfError("boom")
        assert exc.code == ErrorCode.UNKNOWN
        assert exc.detail == {}

    def test_to_dict(self):
        exc = CalpdfError("missing", code=ErrorCode.INPUT, detail={"path": "book.pdf"})
        assert exc.to_dict() == {
            "schema_version": 2,
            "error": {
                "code": "CALPDF-E001",
                "message": "missing",
                "detail": {"path": "book.pdf"},
            },
        }


class TestEmit:
    def test_human_by_default(self, capsys):
        errors.emit(CalpdfError("boom", code=ErrorCode.WRITE))
        captured = capsys.readouterr()
        assert "boom" in captured.err
        assert captured.err.strip().startswith("Error:")

    def test_json_when_configured(self, capsys):
        errors.configure(json_errors=True)
        errors.emit(CalpdfError("boom", code=ErrorCode.WRITE, detail={"path": "x"}))
        payload = _envelope(capsys)
        assert payload == {
            "schema_version": 2,
            "error": {
                "code": "CALPDF-E007",
                "message": "boom",
                "detail": {"path": "x"},
            },
        }

    def test_json_from_environment_without_configure(self, monkeypatch, capsys):
        monkeypatch.setenv("CALPDF_JSON_ERRORS", "1")
        errors.emit(CalpdfError("boom", code=ErrorCode.ARGUMENT))
        payload = _envelope(capsys)
        assert payload["error"]["code"] == "CALPDF-E002"

    def test_environment_is_ignored_when_unset(self, monkeypatch, capsys):
        monkeypatch.delenv("CALPDF_JSON_ERRORS", raising=False)
        errors.emit(CalpdfError("boom"))
        captured = capsys.readouterr()
        assert not captured.err.lstrip().startswith("{")

    def test_tool_missing_maps_to_e005(self, json_mode, capsys):
        errors.emit(ToolMissingError("ocrmypdf"))
        payload = _envelope(capsys)
        assert payload["error"]["code"] == ErrorCode.TOOL_MISSING
        assert payload["error"]["detail"] == {"tool": "ocrmypdf"}
        assert "ocrmypdf" in payload["error"]["message"]

    def test_tool_failed_maps_to_e006_with_exit_code(self, json_mode, capsys):
        errors.emit(ToolFailedError("qpdf", exit_code=8, stderr="damaged xref"))
        payload = _envelope(capsys)
        assert payload["error"]["code"] == ErrorCode.TOOL_FAILED
        assert payload["error"]["detail"]["exit_code"] == 8
        assert payload["error"]["detail"]["reason"] == "tool_failed"
        assert "8" in payload["error"]["message"]

    def test_tool_timeout_maps_to_e009(self, json_mode, capsys):
        errors.emit(ToolFailedError("ocrmypdf", timed_out=True))
        payload = _envelope(capsys)
        assert payload["error"]["code"] == ErrorCode.TIMEOUT
        assert payload["error"]["detail"] == {"reason": "timeout", "timed_out": True}

    def test_custom_code_attribute_wins(self, json_mode, capsys):
        exc = CalpdfError("custom", code="CALPDF-CUSTOM")
        errors.emit(exc)
        assert _envelope(capsys)["error"]["code"] == "CALPDF-CUSTOM"


class TestFail:
    def test_exits_with_status_1(self, json_mode, capsys):
        with pytest.raises(typer.Exit) as excinfo:
            errors.fail(CalpdfError("boom"))
        assert excinfo.value.exit_code == 1
        assert _envelope(capsys)["error"]["message"] == "boom"

    def test_fail_with_carries_code(self, json_mode, capsys):
        with pytest.raises(typer.Exit):
            errors.fail_with("bad page", code=ErrorCode.ARGUMENT, detail={"page": 0})
        payload = _envelope(capsys)
        assert payload["error"]["code"] == ErrorCode.ARGUMENT
        assert payload["error"]["detail"] == {"page": 0}


class TestGuard:
    def test_returns_value(self):
        assert errors.guard(lambda x: x * 2, 3) == 6

    def test_passes_typer_exit_through(self):
        def stop():
            raise typer.Exit(3)

        with pytest.raises(typer.Exit) as excinfo:
            errors.guard(stop)
        assert excinfo.value.exit_code == 3

    def test_converts_failure(self, json_mode, capsys):
        def boom():
            raise ValueError("nope")

        with pytest.raises(typer.Exit) as excinfo:
            errors.guard(boom)
        assert excinfo.value.exit_code == 1
        assert _envelope(capsys)["error"]["message"] == "nope"


class TestExitCodeFor:
    def test_success_exit(self):
        assert errors.exit_code_for(typer.Exit()) == 0

    def test_keeps_explicit_exit_code(self):
        assert errors.exit_code_for(typer.Exit(2)) == 2

    def test_usage_error_is_2(self):
        assert errors.exit_code_for(typer.BadParameter("bad")) == 2

    def test_other_failure_is_1(self):
        assert errors.exit_code_for(CalpdfError("boom")) == 1


def _cli_envelope(text: str) -> dict:
    """Return the JSON envelope from mixed CLI output."""
    for line in reversed(text.strip().splitlines()):
        candidate = line.strip()
        if candidate.startswith("{"):
            return json.loads(candidate)
    raise AssertionError(f"no JSON envelope in output: {text!r}")


class TestCliEnvelope:
    """The --json-errors flag must reach every command, not just errors.emit."""

    def test_missing_input_is_e001(self, tmp_path: Path):
        result = runner.invoke(
            app,
            ["--json-errors", "search", str(tmp_path / "missing.pdf"), "-q", "x"],
        )

        assert result.exit_code == 1
        payload = _cli_envelope(result.output)
        assert payload["schema_version"] == 2
        assert payload["error"]["code"] == ErrorCode.INPUT
        assert payload["error"]["detail"]["path"].endswith("missing.pdf")

    def test_environment_variable_enables_the_envelope(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setenv("CALPDF_JSON_ERRORS", "1")

        result = runner.invoke(app, ["annotations", str(tmp_path / "missing.pdf")])

        assert result.exit_code == 1
        assert _cli_envelope(result.output)["error"]["code"] == ErrorCode.INPUT

    def test_page_command_keeps_its_code(self, tmp_path: Path):
        result = runner.invoke(
            app,
            [
                "--json-errors",
                "extract-pages",
                str(tmp_path / "missing.pdf"),
                "--pages",
                "1",
                "--output",
                str(tmp_path / "out.pdf"),
            ],
        )

        assert result.exit_code == 1
        payload = _cli_envelope(result.output)
        assert payload["error"]["code"] == ErrorCode.INPUT
        assert "missing.pdf" in payload["error"]["message"]

    def test_encrypted_merge_is_e004(self, encrypted_pdf: Path, tmp_path: Path):
        result = runner.invoke(
            app,
            [
                "--json-errors",
                "merge-pages",
                str(encrypted_pdf),
                "--output",
                str(tmp_path / "out.pdf"),
            ],
        )

        assert result.exit_code == 1
        payload = _cli_envelope(result.output)
        assert payload["error"]["code"] == ErrorCode.ENCRYPTED
        assert payload["error"]["detail"]["path"] == str(encrypted_pdf)

    def test_ocr_missing_input_is_json(self, tmp_path: Path):
        result = runner.invoke(
            app, ["--json-errors", "ocr", str(tmp_path / "missing.pdf")]
        )

        assert result.exit_code == 1
        assert _cli_envelope(result.output)["error"]["code"] == ErrorCode.INPUT

    def test_json_is_not_printed_without_the_flag(self, tmp_path: Path):
        result = runner.invoke(
            app, ["search", str(tmp_path / "missing.pdf"), "-q", "x"]
        )

        assert result.exit_code == 1
        assert not result.output.lstrip().startswith("{")
        assert "Error:" in result.output


class TestRunEntryPoint:
    """run() must make stderr machine-readable for every failure kind."""

    def _install(self, monkeypatch, behaviour):
        import calpdf.cli as cli

        monkeypatch.setattr(cli, "app", behaviour)
        return cli

    def test_success_exits_zero(self, monkeypatch):
        cli = self._install(monkeypatch, lambda **kwargs: None)
        with pytest.raises(SystemExit) as excinfo:
            cli.run()
        assert excinfo.value.code == 0

    def test_usage_error_is_json_with_exit_code_2(self, monkeypatch, capsys):
        def usage(**kwargs):
            raise typer.BadParameter("bad value")

        cli = self._install(monkeypatch, usage)
        monkeypatch.setenv("CALPDF_JSON_ERRORS", "1")
        with pytest.raises(SystemExit) as excinfo:
            cli.run()
        assert excinfo.value.code == 2
        payload = _envelope(capsys)
        assert payload["error"]["code"] == ErrorCode.ARGUMENT
        assert payload["error"]["detail"] == {"usage": True}

    def test_usage_error_flag_alone_is_enough(self, monkeypatch, capsys):
        import sys

        def usage(**kwargs):
            raise typer.BadParameter("bad value")

        cli = self._install(monkeypatch, usage)
        monkeypatch.delenv("CALPDF_JSON_ERRORS", raising=False)
        monkeypatch.setattr(sys, "argv", ["calpdf", "--json-errors"])
        with pytest.raises(SystemExit) as excinfo:
            cli.run()
        assert excinfo.value.code == 2
        assert _envelope(capsys)["error"]["code"] == ErrorCode.ARGUMENT

    def test_unexpected_exception_is_e000(self, monkeypatch, capsys):
        def boom(**kwargs):
            raise RuntimeError("kaboom")

        cli = self._install(monkeypatch, boom)
        monkeypatch.setenv("CALPDF_JSON_ERRORS", "1")
        with pytest.raises(SystemExit) as excinfo:
            cli.run()
        assert excinfo.value.code == 1
        payload = _envelope(capsys)
        assert payload["error"]["code"] == ErrorCode.UNKNOWN
        assert payload["error"]["message"] == "kaboom"

    def test_typer_exit_keeps_its_code(self, monkeypatch):
        def stop(**kwargs):
            raise typer.Exit(3)

        cli = self._install(monkeypatch, stop)
        with pytest.raises(SystemExit) as excinfo:
            cli.run()
        assert excinfo.value.code == 3


class TestEnvelopeUnification:
    def test_to_dict_and_emit_share_one_envelope(self, json_mode, capsys):
        exc = CalpdfError("")  # empty message falls back to the class name
        expected = errors.to_envelope(exc)
        assert exc.to_dict() == expected
        assert exc.to_envelope() == expected
        assert expected["error"]["message"] == "CalpdfError"
        errors.emit(exc)
        assert _envelope(capsys) == expected

    def test_detail_is_copied_at_construction_and_in_envelope(self):
        detail = {"path": "book.pdf"}
        exc = CalpdfError("missing", code=ErrorCode.INPUT, detail=detail)
        detail["path"] = "other.pdf"
        assert exc.detail == {"path": "book.pdf"}
        envelope = exc.to_dict()
        envelope["error"]["detail"]["path"] = "changed.pdf"
        assert exc.detail == {"path": "book.pdf"}

    def test_emit_uses_injected_stream(self, json_mode):
        import io

        stream = io.StringIO()
        errors.emit(CalpdfError("boom", code=ErrorCode.WRITE), stream=stream)
        payload = json.loads(stream.getvalue())
        assert payload["error"]["code"] == "CALPDF-E007"

    def test_emit_human_mode_uses_injected_stream(self):
        import io

        stream = io.StringIO()
        errors.emit(CalpdfError("boom"), stream=stream)
        assert stream.getvalue() == "Error: boom\n"
