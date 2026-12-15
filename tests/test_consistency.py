"""Cross-command consistency checks."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from calpdf.cli import app

runner = CliRunner()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_toc_file(path: Path, entries: int = 2) -> Path:
    data = [
        {"title": f"Chapter {i + 1}", "page_number": i + 1, "children": []}
        for i in range(entries)
    ]
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Backup (.bak) consistency
# ---------------------------------------------------------------------------


class TestBackupConsistency:
    """Every in-place command must create a .bak and not overwrite an existing one."""

    def test_apply_toc_creates_backup(self, sample_pdf: Path, tmp_path: Path):
        toc = _make_toc_file(tmp_path / "toc.json")
        result = runner.invoke(app, ["apply-toc", str(sample_pdf), str(toc)])
        assert result.exit_code == 0
        bak = sample_pdf.with_name(sample_pdf.name + ".bak")
        assert bak.exists()
        assert "backup" in result.output.lower()

    def test_optimize_creates_backup(self, sample_pdf: Path):
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stderr = ""

        def fake_run(cmd, **kwargs):
            shutil.copy2(sample_pdf, cmd[-1])
            return mock_result

        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch("calpdf.optimize.subprocess.run", side_effect=fake_run),
        ):
            result = runner.invoke(app, ["optimize", str(sample_pdf)])
            assert result.exit_code == 0
            bak = sample_pdf.with_name(sample_pdf.name + ".bak")
            assert bak.exists()
            assert "backup" in result.output.lower()

    def test_replace_cover_preserves_existing_backup(
        self, sample_pdf: Path, sample_jpeg: Path
    ):
        bak = sample_pdf.with_name(sample_pdf.name + ".bak")
        # Must be a valid PDF so replace-cover can read from it
        shutil.copy2(sample_pdf, bak)
        original_size = bak.stat().st_size

        result = runner.invoke(
            app, ["replace-cover", str(sample_pdf), str(sample_jpeg)]
        )
        assert result.exit_code == 0
        # Backup must not have been overwritten
        assert bak.stat().st_size == original_size

    def test_apply_toc_preserves_existing_backup(
        self, sample_pdf: Path, tmp_path: Path
    ):
        bak = sample_pdf.with_name(sample_pdf.name + ".bak")
        shutil.copy2(sample_pdf, bak)
        original_size = bak.stat().st_size

        toc = _make_toc_file(tmp_path / "toc.json")
        result = runner.invoke(app, ["apply-toc", str(sample_pdf), str(toc)])
        assert result.exit_code == 0
        assert bak.stat().st_size == original_size

    def test_no_backup_with_output_flag(
        self, sample_pdf: Path, sample_jpeg: Path, tmp_path: Path
    ):
        """When --output is a different path, no .bak should be created."""
        out = tmp_path / "output.pdf"
        result = runner.invoke(
            app,
            ["replace-cover", str(sample_pdf), str(sample_jpeg), "-o", str(out)],
        )
        assert result.exit_code == 0
        bak = sample_pdf.with_name(sample_pdf.name + ".bak")
        assert not bak.exists()
        # Check the success line specifically. Don't match against path
        # substrings that might contain "backup" in the tmp dir name.
        for line in result.output.splitlines():
            if line.lower().startswith("success:"):
                assert "(backup:" not in line.lower()


# ---------------------------------------------------------------------------
# Error handling consistency
# ---------------------------------------------------------------------------


class TestErrorHandlingConsistency:
    """All commands must print 'Error: ...' to output and exit 1 on failure."""

    def test_dl_cover_all_sources_fail(self, tmp_path: Path):
        mock_resp = MagicMock()
        mock_resp.status_code = 404
        with patch("calpdf.dlcover.requests.get", return_value=mock_resp):
            result = runner.invoke(
                app, ["dl-cover", "BADID", "-o", str(tmp_path / "c.jpg")]
            )
        assert result.exit_code == 1
        assert "error:" in result.output.lower()


# ---------------------------------------------------------------------------
# set-cover validates PDF before downloading
# ---------------------------------------------------------------------------


class TestSetCoverEarlyValidation:
    """set-cover must fail before attempting any download if the PDF is missing."""

    def test_missing_pdf_fails_without_download(self, tmp_path: Path):
        with patch("calpdf.dlcover.requests.get") as mock_get:
            result = runner.invoke(
                app,
                [
                    "set-cover",
                    str(tmp_path / "nonexistent.pdf"),
                    "B08X92NRKV",
                ],
            )
            assert result.exit_code == 1
            assert "error:" in result.output.lower()
            mock_get.assert_not_called()


# ---------------------------------------------------------------------------
# In-place detection consistency
# ---------------------------------------------------------------------------


class TestInPlaceConsistency:
    """--output pointing to the same file as input should behave like in-place."""

    def test_replace_cover_same_output_as_input(
        self, sample_pdf: Path, sample_jpeg: Path
    ):
        result = runner.invoke(
            app,
            [
                "replace-cover",
                str(sample_pdf),
                str(sample_jpeg),
                "-o",
                str(sample_pdf),
            ],
        )
        assert result.exit_code == 0
        bak = sample_pdf.with_name(sample_pdf.name + ".bak")
        assert bak.exists()

    def test_apply_toc_same_output_as_input(self, sample_pdf: Path, tmp_path: Path):
        toc = _make_toc_file(tmp_path / "toc.json")
        result = runner.invoke(
            app,
            [
                "apply-toc",
                str(sample_pdf),
                str(toc),
                "-o",
                str(sample_pdf),
            ],
        )
        assert result.exit_code == 0
        bak = sample_pdf.with_name(sample_pdf.name + ".bak")
        assert bak.exists()


# ---------------------------------------------------------------------------
# Documentation drift
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestDocumentationDrift:
    """The CLI registry, capabilities, and the command tables must agree."""

    def test_every_command_is_documented_in_readme_and_index(self):
        from calpdf.capabilities import command_names

        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        index = (REPO_ROOT / "docs" / "index.md").read_text(encoding="utf-8")
        assert [name for name in command_names() if f"`{name}`" not in readme] == []
        assert [name for name in command_names() if f"`{name}`" not in index] == []

    def test_capabilities_example_matches_the_cli(self):
        from calpdf.capabilities import command_names

        expected = list(command_names())
        cases = [
            ("docs/reference/json-contracts.md", "## Capabilities"),
            ("docs/commands/capabilities.md", "## Example"),
        ]
        for relative, marker in cases:
            text = (REPO_ROOT / relative).read_text(encoding="utf-8")
            section = text[text.index(marker) :]
            block = re.search(r"```json\n(.*?)```", section, re.DOTALL)
            assert block is not None, relative
            payload = json.loads(block.group(1))
            assert payload["commands"] == expected, relative

    def test_every_documented_object_payload_has_schema_version(self):
        text = (REPO_ROOT / "docs" / "reference" / "json-contracts.md").read_text(
            encoding="utf-8"
        )
        payloads = [
            json.loads(block)
            for block in re.findall(r"```json\n(.*?)```", text, re.DOTALL)
        ]
        objects = [payload for payload in payloads if isinstance(payload, dict)]
        assert objects

        # The handshake contract (capabilities and the error envelope) carries
        # the contract version, every data document carries schema_version 1.
        def is_contract(payload: dict) -> bool:
            return "error" in payload or "commands" in payload

        assert [
            payload
            for payload in objects
            if payload.get("schema_version") != (2 if is_contract(payload) else 1)
        ] == []

    def test_core_json_payloads_are_versioned(
        self,
        sample_pdf: Path,
        sample_pdf_with_toc: Path,
        forms_pdf: Path,
        tmp_path: Path,
    ):
        target = tmp_path / "book.pdf"
        shutil.copy2(sample_pdf, target)
        toc_file = _make_toc_file(tmp_path / "toc.json")
        commands = [
            ["capabilities"],
            ["info", str(sample_pdf_with_toc), "--format", "json"],
            ["audit-toc", str(sample_pdf_with_toc), "--format", "json"],
            ["annotations", str(sample_pdf)],
            ["form-fields", str(forms_pdf)],
            [
                "extract-pages",
                str(sample_pdf),
                "--pages",
                "1",
                "--output",
                str(tmp_path / "selected.pdf"),
                "--format",
                "json",
            ],
            [
                "rotate-pages",
                str(sample_pdf),
                "--degrees",
                "90",
                "--pages",
                "1",
                "--output",
                str(tmp_path / "rotated.pdf"),
                "--format",
                "json",
            ],
            ["apply-toc", str(target), str(toc_file), "--format", "json"],
        ]
        for args in commands:
            result = runner.invoke(app, args)
            assert result.exit_code == 0, (args, result.output)
            payload = json.loads(result.stdout)
            expected = 2 if args[0] == "capabilities" else 1
            assert payload.get("schema_version") == expected, args


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


class TestEntryPoint:
    """The console entry points must stay importable and runnable."""

    def test_python_m_calpdf_version(self):
        result = subprocess.run(
            [sys.executable, "-m", "calpdf", "--version"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0
        assert "calpdf" in result.stdout
