import json
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from calpdf.cli import app
from calpdf.common import AppError
from calpdf.optimize import optimize

runner = CliRunner()


def _envelope(text: str) -> dict:
    for line in reversed(text.strip().splitlines()):
        if line.strip().startswith("{"):
            return json.loads(line)
    raise AssertionError(f"no JSON envelope in output: {text!r}")


def _fake_qpdf_write(
    source: Path | None = None,
    *,
    payload: bytes | None = None,
    returncode: int = 0,
    stderr: str = "",
):
    """Stand in for ``subprocess.run``, writing the output path.

    The output is a copy of *source*, or *payload* when given. qpdf writes
    the output before the command moves it into place, so tests fake the
    write through the command's last argument.
    """

    def run(cmd, **kwargs):
        if payload is not None:
            Path(cmd[-1]).write_bytes(payload)
        else:
            assert source is not None
            shutil.copy2(source, cmd[-1])
        result = MagicMock()
        result.returncode = returncode
        result.stderr = stderr
        return result

    return run


class TestOptimizeCLI:
    def test_qpdf_not_found(self, sample_pdf: Path, tmp_path: Path):
        with patch("calpdf.optimize.shutil.which", return_value=None):
            result = runner.invoke(
                app,
                ["optimize", str(sample_pdf), "-o", str(tmp_path / "out.pdf")],
            )
            assert result.exit_code == 1
            # Typer's CliRunner mixes stderr into result.output
            assert "qpdf" in result.output.lower()

    def test_success(self, sample_pdf: Path, tmp_path: Path):
        out = tmp_path / "out.pdf"
        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch(
                "calpdf.optimize.subprocess.run",
                side_effect=_fake_qpdf_write(sample_pdf),
            ),
        ):
            result = runner.invoke(app, ["optimize", str(sample_pdf), "-o", str(out)])
            assert result.exit_code == 0
            assert any(
                line.lower().startswith("success:")
                for line in result.output.splitlines()
            )

    def test_qpdf_failure_without_force(self, sample_pdf: Path, tmp_path: Path):
        out = tmp_path / "out.pdf"
        mock_result = MagicMock()
        mock_result.returncode = 2
        mock_result.stderr = "something broke"

        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch("calpdf.optimize.subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(app, ["optimize", str(sample_pdf), "-o", str(out)])
            assert result.exit_code == 1
            # The reason qpdf failed must reach the user.
            assert "something broke" in result.output

    def test_missing_input(self, tmp_path: Path):
        result = runner.invoke(
            app,
            ["optimize", str(tmp_path / "nope.pdf")],
        )
        assert result.exit_code == 1
        assert "error:" in result.output.lower()

    def test_force_fails_when_qpdf_produces_no_output(
        self, sample_pdf: Path, tmp_path: Path
    ):
        out = tmp_path / "out.pdf"
        mock_result = MagicMock()
        mock_result.returncode = 2
        mock_result.stderr = "something broke"
        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch("calpdf.optimize.subprocess.run", return_value=mock_result),
        ):
            result = runner.invoke(
                app,
                ["optimize", str(sample_pdf), "-o", str(out), "--force"],
            )
        assert result.exit_code == 1
        assert "no output" in result.output.lower()

    def test_force_succeeds_when_output_file_exists(
        self, sample_pdf: Path, tmp_path: Path
    ):
        out = tmp_path / "out.pdf"
        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch(
                "calpdf.optimize.subprocess.run",
                side_effect=_fake_qpdf_write(
                    sample_pdf, returncode=2, stderr="something broke"
                ),
            ),
        ):
            result = runner.invoke(
                app,
                ["optimize", str(sample_pdf), "-o", str(out), "--force"],
            )
        assert result.exit_code == 0
        assert "warning" in result.output.lower()
        # The reason qpdf failed must reach the user.
        assert "something broke" in result.output

    def test_qpdf_exit_3_warns_but_succeeds(self, sample_pdf: Path, tmp_path: Path):
        out = tmp_path / "out.pdf"
        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch(
                "calpdf.optimize.subprocess.run",
                side_effect=_fake_qpdf_write(sample_pdf, returncode=3),
            ),
        ):
            result = runner.invoke(app, ["optimize", str(sample_pdf), "-o", str(out)])
        assert result.exit_code == 0
        assert "warnings" in result.output.lower()

    def test_exit_3_relays_qpdf_warnings(self, sample_pdf: Path, tmp_path: Path):
        out = tmp_path / "out.pdf"
        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch(
                "calpdf.optimize.subprocess.run",
                side_effect=_fake_qpdf_write(
                    sample_pdf, returncode=3, stderr="WARNING: repaired input"
                ),
            ),
        ):
            result = runner.invoke(app, ["optimize", str(sample_pdf), "-o", str(out)])
        assert result.exit_code == 0
        assert "WARNING: repaired input" in result.output

    def test_keep_metadata_drops_strip_flags(self, sample_pdf: Path, tmp_path: Path):
        out = tmp_path / "out.pdf"
        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch(
                "calpdf.optimize.subprocess.run",
                side_effect=_fake_qpdf_write(sample_pdf),
            ) as mock_run,
        ):
            result = runner.invoke(
                app,
                ["optimize", str(sample_pdf), "-o", str(out), "--keep-metadata"],
            )
        assert result.exit_code == 0
        cmd = mock_run.call_args[0][0]
        assert "--remove-info" not in cmd
        assert "--remove-metadata" not in cmd

    def test_strip_color_profiles_runs_native_then_qpdf(
        self, sample_pdf: Path, tmp_path: Path
    ):
        out = tmp_path / "out.pdf"
        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch(
                "calpdf.optimize.subprocess.run",
                side_effect=_fake_qpdf_write(sample_pdf),
            ) as mock_run,
            patch("calpdf.optimize.strip_color_profiles") as mock_strip,
        ):
            result = runner.invoke(
                app,
                [
                    "optimize",
                    str(sample_pdf),
                    "-o",
                    str(out),
                    "--strip-color-profiles",
                ],
            )
        assert result.exit_code == 0, result.stdout
        mock_strip.assert_called_once()
        assert mock_run.call_count == 1
        qpdf_cmd = mock_run.call_args[0][0]
        assert "--linearize" in qpdf_cmd

    def test_strip_color_profiles_removes_output_intents(self, tmp_path: Path):
        import pikepdf

        src = tmp_path / "with_icc.pdf"
        pdf = pikepdf.Pdf.new()
        pdf.add_blank_page(page_size=(612, 792))
        icc = pdf.make_stream(b"dummy icc")
        icc["/N"] = 3
        icc["/Alternate"] = pikepdf.Name("/DeviceRGB")
        intent = pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/OutputIntent"),
                "/S": pikepdf.Name("/GTS_PDFX"),
                "/OutputConditionIdentifier": "s_r_g_b",
                "/DestOutputProfile": icc,
            }
        )
        pdf.Root["/OutputIntents"] = pikepdf.Array([intent])
        pdf.save(src)

        dst = tmp_path / "stripped.pdf"
        from calpdf.optimize import strip_color_profiles

        strip_color_profiles(src, dst)
        with pikepdf.open(dst) as out:
            assert "/OutputIntents" not in out.Root
        # Only the intent object is removed. Producer is preserved.
        with pikepdf.open(src) as a, pikepdf.open(dst) as b:
            assert len(list(b.objects)) == len(list(a.objects)) - 1


def _signed_pdf(path: Path) -> Path:
    import pikepdf

    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(612, 792))
    signature = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Annot"),
                "/Subtype": pikepdf.Name("/Widget"),
                "/FT": pikepdf.Name("/Sig"),
                "/T": pikepdf.String("Signature1"),
                "/Rect": pikepdf.Array([0, 0, 100, 50]),
                "/P": page.obj,
                "/V": pdf.make_indirect(
                    pikepdf.Dictionary(
                        {
                            "/Type": pikepdf.Name("/Sig"),
                            "/Filter": pikepdf.Name("/Adobe.PPKLite"),
                            "/ByteRange": pikepdf.Array([0, 100, 200, 300]),
                            "/Contents": pikepdf.String("signature-bytes"),
                        }
                    )
                ),
            }
        )
    )
    page.obj["/Annots"] = pdf.make_indirect(pikepdf.Array([signature]))
    pdf.Root["/AcroForm"] = pikepdf.Dictionary(
        {"/Fields": pikepdf.Array([signature]), "/SigFlags": 3}
    )
    pdf.save(path)
    pdf.close()
    return path


def _unsigned_signature_field_pdf(path: Path) -> Path:
    """A PDF with an empty /Sig field, which is not digitally signed."""
    import pikepdf

    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(612, 792))
    field = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Annot"),
                "/Subtype": pikepdf.Name("/Widget"),
                "/FT": pikepdf.Name("/Sig"),
                "/T": pikepdf.String("Signature1"),
                "/Rect": pikepdf.Array([0, 0, 100, 50]),
                "/P": page.obj,
            }
        )
    )
    page.obj["/Annots"] = pdf.make_indirect(pikepdf.Array([field]))
    pdf.Root["/AcroForm"] = pikepdf.Dictionary(
        {"/Fields": pikepdf.Array([field]), "/SigFlags": 3}
    )
    pdf.save(path)
    pdf.close()
    return path


def _tagged_pdf(path: Path) -> Path:
    import pikepdf

    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page(page_size=(612, 792))
    pdf.Root["/MarkInfo"] = pikepdf.Dictionary({"/Marked": True})
    pdf.Root["/StructTreeRoot"] = pikepdf.Dictionary(
        {"/Type": pikepdf.Name("/StructTreeRoot")}
    )
    pdf.save(path)
    pdf.close()
    return path


class TestOptimizeDryRun:
    def test_reports_planned_changes_without_writing(
        self, sample_pdf: Path, tmp_path: Path
    ):
        out = tmp_path / "out.pdf"
        with patch("calpdf.optimize.subprocess.run") as mock_run:
            result = runner.invoke(
                app, ["optimize", str(sample_pdf), "-o", str(out), "--dry-run"]
            )

        assert result.exit_code == 0, result.output
        assert not out.exists()
        mock_run.assert_not_called()
        compact = " ".join(result.output.split())
        assert "Dry run: no file was written." in compact
        assert "Linearize the PDF" in compact
        assert "Remove the document info and XMP metadata." in compact

    def test_in_place_dry_run_creates_no_backup(self, sample_pdf: Path, tmp_path: Path):
        before = sample_pdf.read_bytes()

        result = runner.invoke(app, ["optimize", str(sample_pdf), "--dry-run"])

        assert result.exit_code == 0, result.output
        assert sample_pdf.read_bytes() == before
        assert not (tmp_path / "sample.pdf.bak").exists()

    def test_existing_output_is_refused(self, sample_pdf: Path, tmp_path: Path):
        out = tmp_path / "out.pdf"
        out.write_bytes(b"existing")

        result = runner.invoke(
            app, ["optimize", str(sample_pdf), "-o", str(out), "--dry-run"]
        )

        assert result.exit_code == 1
        assert "already exists" in result.output
        assert "--overwrite" in result.output
        assert out.read_bytes() == b"existing"

    def test_existing_output_with_overwrite_is_allowed(
        self, sample_pdf: Path, tmp_path: Path
    ):
        out = tmp_path / "out.pdf"
        out.write_bytes(b"existing")

        result = runner.invoke(
            app,
            [
                "optimize",
                str(sample_pdf),
                "-o",
                str(out),
                "--dry-run",
                "--overwrite",
            ],
        )

        assert result.exit_code == 0, result.output
        assert out.read_bytes() == b"existing"

    def test_signed_input_is_refused(self, tmp_path: Path):
        signed = _signed_pdf(tmp_path / "signed.pdf")
        out = tmp_path / "out.pdf"

        result = runner.invoke(
            app,
            ["--json-errors", "optimize", str(signed), "-o", str(out), "--dry-run"],
        )

        assert result.exit_code == 1
        payload = _envelope(result.output)
        assert payload["error"]["code"] == "CALPDF-E007"
        assert payload["error"]["detail"]["reason"] == "signed"
        assert "--invalidate-signatures" in payload["error"]["message"]
        assert not out.exists()

    def test_unsigned_signature_field_is_not_refused(self, tmp_path: Path):
        unsigned = _unsigned_signature_field_pdf(tmp_path / "unsigned.pdf")
        out = tmp_path / "out.pdf"

        result = runner.invoke(
            app, ["optimize", str(unsigned), "-o", str(out), "--dry-run"]
        )

        assert result.exit_code == 0, result.output
        assert "digitally signed" not in result.output

    def test_signed_input_is_refused_before_a_backup(self, tmp_path: Path):
        signed = _signed_pdf(tmp_path / "signed.pdf")

        result = runner.invoke(app, ["optimize", str(signed)])

        assert result.exit_code == 1
        assert not (tmp_path / "signed.pdf.bak").exists()

    def test_signed_input_allowed_with_invalidation(self, tmp_path: Path):
        signed = _signed_pdf(tmp_path / "signed.pdf")
        out = tmp_path / "out.pdf"
        with patch("calpdf.optimize.subprocess.run") as mock_run:
            result = runner.invoke(
                app,
                [
                    "optimize",
                    str(signed),
                    "-o",
                    str(out),
                    "--dry-run",
                    "--invalidate-signatures",
                ],
            )

        assert result.exit_code == 0, result.output
        assert "invalidates" in result.output.lower()
        mock_run.assert_not_called()

    def test_tagged_input_warns(self, tmp_path: Path):
        tagged = _tagged_pdf(tmp_path / "tagged.pdf")

        result = runner.invoke(app, ["optimize", str(tagged), "--dry-run"])

        assert result.exit_code == 0, result.output
        assert "structure tree" in result.output
        assert "accessibility tags" in result.output


class TestOptimizeSizeReport:
    """The command reports how the file size changed."""

    def _invoke(self, args: list[str], written_size: int):
        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch(
                "calpdf.optimize.subprocess.run",
                side_effect=_fake_qpdf_write(payload=b"x" * written_size),
            ),
        ):
            return runner.invoke(app, args)

    def test_reports_a_smaller_file(self, tmp_path: Path):
        src = tmp_path / "big.pdf"
        src.write_bytes(b"y" * 4096)
        out = tmp_path / "out.pdf"

        result = self._invoke(["optimize", str(src), "-o", str(out)], 1024)

        assert result.exit_code == 0
        assert "Size: 4.0 KB to 1.0 KB, 75% smaller." in result.output

    def test_in_place_compares_against_the_input_file(self, tmp_path: Path):
        src = tmp_path / "book.pdf"
        src.write_bytes(b"y" * 2048)
        # qpdf reads the leftover backup, but the report describes the input
        # file, which is the one the user sees change.
        src.with_name(src.name + ".bak").write_bytes(b"y" * 4096)

        result = self._invoke(["optimize", str(src)], 1024)

        assert result.exit_code == 0
        assert "Size: 2.0 KB to 1.0 KB, 50% smaller." in result.output

    def test_quiet_suppresses_the_report(self, tmp_path: Path):
        src = tmp_path / "big.pdf"
        src.write_bytes(b"y" * 4096)
        out = tmp_path / "out.pdf"

        result = self._invoke(["--quiet", "optimize", str(src), "-o", str(out)], 1024)

        assert result.exit_code == 0
        assert "Size:" not in result.output


class TestOptimizeAPI:
    def test_returns_sizes_and_status(self, sample_pdf: Path, tmp_path: Path):
        out = tmp_path / "out.pdf"
        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch(
                "calpdf.optimize.subprocess.run",
                side_effect=_fake_qpdf_write(sample_pdf),
            ),
        ):
            result = optimize(sample_pdf, out)

        assert result.output_file == out
        assert result.backup_file is None
        assert result.before == sample_pdf.stat().st_size
        assert result.after == out.stat().st_size
        assert result.returncode == 0
        assert result.stderr == ""

    def test_in_place_reports_the_backup(self, sample_pdf: Path, tmp_path: Path):
        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch(
                "calpdf.optimize.subprocess.run",
                side_effect=_fake_qpdf_write(sample_pdf),
            ),
        ):
            result = optimize(sample_pdf)

        assert result.backup_file == sample_pdf.with_name("sample.pdf.bak")
        assert result.backup_file.is_file()

    def test_reports_progress_lines(self, sample_pdf: Path, tmp_path: Path):
        lines: list[str] = []
        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch(
                "calpdf.optimize.subprocess.run",
                side_effect=_fake_qpdf_write(sample_pdf),
            ),
        ):
            optimize(sample_pdf, tmp_path / "out.pdf", progress=lines.append)

        assert any("Optimizing" in line for line in lines)

    def test_raises_on_qpdf_failure(self, sample_pdf: Path, tmp_path: Path):
        failed = MagicMock()
        failed.returncode = 2
        failed.stderr = "something broke"

        with (
            patch("calpdf.optimize.shutil.which", return_value="/usr/bin/qpdf"),
            patch("calpdf.optimize.subprocess.run", return_value=failed),
            pytest.raises(AppError, match="something broke"),
        ):
            optimize(sample_pdf, tmp_path / "out.pdf")
