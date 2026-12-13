import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional, overload

import pikepdf
import typer

from calpdf.common import (
    AppError,
    ErrorCode,
    atomic_replace,
    ensure_backup,
    locked_paths,
    normalize_paths,
    require_absent_output,
    same_path,
    validate_input_file,
    validate_output_dir,
    warn_about_stale_backup,
)
from calpdf import document, errors, output


@overload
def find_binary(name: str, required: Literal[True]) -> str: ...
@overload
def find_binary(name: str, required: Literal[False]) -> Optional[str]: ...
def find_binary(name: str, required: bool = True) -> Optional[str]:
    path = shutil.which(name)
    if path is None and required:
        raise AppError(f"'{name}' is required but not found on PATH.")
    return path


def qpdf_optimize(
    qpdf_bin: str, source: Path, output_path: Path, keep_metadata: bool = False
) -> subprocess.CompletedProcess[str]:
    cmd = [
        qpdf_bin,
        "--linearize",
        "--remove-structure",
        "--remove-unreferenced-resources=yes",
        "--object-streams=generate",
        "--optimize-images",
        "--recompress-flate",
        "--compression-level=9",
        "--coalesce-contents",
    ]

    if not keep_metadata:
        cmd += ["--remove-info", "--remove-metadata"]

    cmd += [str(source), str(output_path)]

    result = subprocess.run(cmd, capture_output=True, text=True)
    return result


def strip_color_profiles(input_path: Path, output_path: Path) -> None:
    """Strip ICC color profiles without re-distilling the PDF.

    Unlike ``gs -sDEVICE=pdfwrite``, which re-interprets the entire file
    through Ghostscript and rewrites fonts, content streams, and the catalog,
    this removes only document-level ``/OutputIntents`` (where publisher ICC
    profiles live) and image-level ``/ICCBased`` color spaces, replaced by
    ``/DeviceRGB``. Object counts, ``Producer``, ``StructTreeRoot``, and other
    objects are preserved.
    """
    with pikepdf.open(input_path) as pdf:
        # Document-level OutputIntents (for example sRGB IEC61966, PDF/X)
        if "/OutputIntents" in pdf.Root:
            del pdf.Root["/OutputIntents"]

        # Iterate over raw objects: cheaper than decoding images, preserves bytes.
        for obj in pdf.objects:
            try:
                if obj.get("/Subtype") != pikepdf.Name("/Image"):
                    continue
                cs = obj.get("/ColorSpace")
                if cs is None:
                    continue
                # Direct ICCBased stream: /ColorSpace is the ICC stream itself
                # or Array [ /ICCBased <stream> ]
                is_iccbased = False
                alternate: object | None = None
                if isinstance(cs, pikepdf.Array) and len(cs) > 0:
                    if str(cs[0]) == "/ICCBased":
                        is_iccbased = True
                        # ICC stream may have /Alternate → prefer it
                        try:
                            icc_stream = cs[1]
                            alternate = icc_stream.get("/Alternate")
                        except Exception:
                            pass
                elif isinstance(cs, pikepdf.Stream) and cs.get("/N") is not None:
                    # Producers that write the ICC stream directly also set /N
                    is_iccbased = True
                    alternate = cs.get("/Alternate")

                if is_iccbased:
                    if alternate is not None and str(alternate) in (
                        "/DeviceRGB",
                        "/DeviceGray",
                        "/DeviceCMYK",
                    ):
                        obj["/ColorSpace"] = alternate
                    else:
                        # Without a usable /Alternate, assume RGB. Do not
                        # re-encode pixel data, only drop the profile.
                        obj["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
            except Exception:
                continue

        pdf.save(output_path)


# ---------------------------------------------------------------------------
# Preflight inspection
# ---------------------------------------------------------------------------


def _is_tagged(pdf: pikepdf.Pdf) -> bool:
    """True when the document carries a structure tree or tagged markers."""
    if "/StructTreeRoot" in pdf.Root:
        return True
    mark_info = pdf.Root.get("/MarkInfo")
    if not isinstance(mark_info, pikepdf.Dictionary):
        return False
    return str(mark_info.get("/Marked", "")).lower() == "true"


def _has_conformance_intent(pdf: pikepdf.Pdf) -> bool:
    """True for PDF/A or PDF/X output intents, or PDF/A XMP metadata."""
    intents = pdf.Root.get("/OutputIntents")
    if isinstance(intents, pikepdf.Array):
        for intent in intents:
            if isinstance(intent, pikepdf.Dictionary) and str(
                intent.get("/S", "")
            ).startswith("/GTS_PDF"):
                return True
    metadata = pdf.Root.get("/Metadata")
    if isinstance(metadata, pikepdf.Stream):
        try:
            return b"pdfaid" in metadata.read_bytes()
        except Exception:
            return False
    return False


@dataclass(frozen=True)
class OptimizePreview:
    """What an optimize run would do, gathered without writing anything."""

    input_pdf: Path
    output_file: Path
    backup_file: Optional[Path]
    in_place: bool
    input_size: int
    signed: bool
    signature_names: tuple[str, ...]
    tagged: bool
    conformance: bool
    invalidate_signatures: bool
    keep_metadata: bool
    strip_color: bool

    def warnings(self) -> list[str]:
        """Return the risks of this run, in a stable order."""
        found: list[str] = []
        if self.signed and self.invalidate_signatures:
            found.append(
                "The input is digitally signed. Optimizing invalidates "
                f"its signatures ({', '.join(self.signature_names)})."
            )
        if self.tagged:
            found.append(
                "The input is tagged. Optimize removes the structure tree, "
                "so accessibility tags are lost."
            )
        if self.conformance:
            found.append(
                "The input declares PDF/A or PDF/X conformance. "
                "Optimizing may lose that conformance."
            )
        return found


def preview_optimize(
    input_pdf: Path,
    output_pdf: Optional[Path] = None,
    *,
    keep_metadata: bool = False,
    strip_color: bool = False,
    invalidate_signatures: bool = False,
    overwrite: bool = False,
) -> OptimizePreview:
    """Validate the target and report what :func:`optimize` would change.

    Refuses a digitally signed input unless *invalidate_signatures* is set.
    Nothing is written or backed up.
    """
    if output_pdf is None or same_path(input_pdf, output_pdf):
        # Follow a symlink: the write must replace the real file, not the link.
        output_file, backup_file = normalize_paths(input_pdf.resolve())
        in_place = True
    else:
        output_file = output_pdf
        backup_file = None
        in_place = False

    validate_input_file(input_pdf, label="Input PDF")
    validate_output_dir(output_file)
    require_absent_output(None if in_place else output_file, overwrite)

    try:
        with pikepdf.open(input_pdf) as pdf:
            signature_names = tuple(document.signature_names(pdf))
            tagged = _is_tagged(pdf)
            conformance = _has_conformance_intent(pdf)
    except pikepdf.PdfError:
        # qpdf repairs damaged files when it can, so an unreadable header is
        # reported by the real run, not refused here.
        signature_names = ()
        tagged = False
        conformance = False

    if signature_names and not invalidate_signatures:
        raise AppError(
            "Input PDF is digitally signed. Optimizing it invalidates the "
            "signature. Pass --invalidate-signatures to proceed anyway.",
            ErrorCode.WRITE,
            {"reason": "signed"},
        )

    return OptimizePreview(
        input_pdf=input_pdf,
        output_file=output_file,
        backup_file=backup_file,
        in_place=in_place,
        input_size=input_pdf.stat().st_size,
        signed=bool(signature_names),
        signature_names=signature_names,
        tagged=tagged,
        conformance=conformance,
        invalidate_signatures=invalidate_signatures,
        keep_metadata=keep_metadata,
        strip_color=strip_color,
    )


# ---------------------------------------------------------------------------
# Library API. The CLI and other front ends call these. They never print.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OptimizeResult:
    output_file: Path
    backup_file: Optional[Path]
    before: int
    after: int
    returncode: int
    stderr: str
    warnings: tuple[str, ...] = ()


def optimize(
    input_pdf: Path,
    output_pdf: Optional[Path] = None,
    *,
    force: bool = False,
    strip_color: bool = False,
    keep_metadata: bool = False,
    invalidate_signatures: bool = False,
    overwrite: bool = False,
    from_backup: bool = False,
    progress: Optional[Callable[[str], None]] = None,
) -> OptimizeResult:
    """Optimize *input_pdf* with qpdf.

    *progress* receives status lines as the work advances. Errors raise
    :class:`AppError`, and qpdf problems are reported in the result so the
    caller can decide how to phrase them. A digitally signed input is refused
    unless *invalidate_signatures* is set.
    """
    preview = preview_optimize(
        input_pdf,
        output_pdf,
        keep_metadata=keep_metadata,
        strip_color=strip_color,
        invalidate_signatures=invalidate_signatures,
        overwrite=overwrite,
    )
    output_file = preview.output_file
    backup_file = preview.backup_file
    in_place = preview.in_place
    input_size = preview.input_size
    qpdf_bin = find_binary("qpdf", required=True)

    with locked_paths(output_file):
        require_absent_output(None if in_place else output_file, overwrite)
        if in_place:
            assert backup_file is not None  # guaranteed by normalize_paths above
            ensure_backup(output_file, backup_file)
            if from_backup:
                warn_about_stale_backup(output_file, backup_file)
                source = backup_file
            else:
                source = output_file
        else:
            source = input_pdf

        with tempfile.TemporaryDirectory(dir=str(output_file.parent)) as tmp:
            workdir = Path(tmp)
            qpdf_source = source
            if strip_color:
                if progress:
                    progress("Stripping color profiles...")
                stripped = workdir / "pre_optimize.pdf"
                strip_color_profiles(source, stripped)
                if progress:
                    progress("Color profiles removed.")
                qpdf_source = stripped

            if progress:
                progress(f"Optimizing '{output_file}' with qpdf...")

            expected = output_file.stat() if in_place else None
            holder: dict[str, subprocess.CompletedProcess[str]] = {}

            def run_qpdf(temp_path: Path) -> None:
                result = qpdf_optimize(
                    qpdf_bin, qpdf_source, temp_path, keep_metadata=keep_metadata
                )
                holder["result"] = result
                if result.returncode not in (0, 3) and not force:
                    stderr = result.stderr.strip()
                    if stderr:
                        raise AppError(
                            f"qpdf failed (exit {result.returncode}).\n{stderr}"
                        )
                    raise AppError(f"qpdf failed (exit {result.returncode}).")
                if not temp_path.is_file() or temp_path.stat().st_size == 0:
                    raise AppError(
                        f"qpdf produced no output file at '{output_file}' "
                        f"(qpdf exit code: {result.returncode})."
                    )

            atomic_replace(output_file, run_qpdf, expected_stat=expected)
            qpdf_result = holder["result"]
            exit_code = qpdf_result.returncode
            qpdf_stderr = qpdf_result.stderr.strip()

    return OptimizeResult(
        output_file=output_file,
        backup_file=backup_file if in_place else None,
        before=input_size,
        after=output_file.stat().st_size,
        returncode=exit_code,
        stderr=qpdf_stderr,
        warnings=tuple(preview.warnings()),
    )


def main(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    force: bool = typer.Option(
        False,
        "--force",
        help="Continue even if qpdf reports warnings or errors",
    ),
    strip_color: bool = typer.Option(
        False,
        "--strip-color-profiles",
        help="Strip ICC color profiles (OutputIntents and ICCBased images)",
    ),
    keep_metadata: bool = typer.Option(
        False,
        "--keep-metadata",
        help="Preserve PDF metadata (title, author, etc.) instead of stripping it.",
    ),
    output_pdf: Optional[Path] = typer.Option(
        None,
        "--output",
        "-o",
        help="Write to this path instead of replacing the input file in place",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Validate the target and report the planned changes without writing",
    ),
    invalidate_signatures: bool = typer.Option(
        False,
        "--invalidate-signatures",
        help="Allow optimizing a digitally signed PDF, invalidating its signatures",
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    from_backup: bool = typer.Option(
        False,
        "--from-backup",
        help="Read the '.bak' backup as the source instead of the current PDF",
    ),
) -> None:
    """Optimize a PDF with qpdf (linearize, compress, strip metadata)."""
    try:
        if dry_run:
            preview = preview_optimize(
                input_pdf,
                output_pdf,
                keep_metadata=keep_metadata,
                strip_color=strip_color,
                invalidate_signatures=invalidate_signatures,
                overwrite=overwrite,
            )
            output.info("Dry run: no file was written.")
            output.info(
                f"Input: '{preview.input_pdf}' "
                f"({output.format_size(preview.input_size)})"
            )
            target = f"'{preview.output_file}'"
            if preview.in_place and preview.backup_file is not None:
                target += f" (backup: '{preview.backup_file}')"
            output.info(f"Target: {target}")
            output.detail("Linearize the PDF and write object streams.")
            output.detail("Optimize images and recompress streams at level 9.")
            if preview.keep_metadata:
                output.detail("Keep the document metadata.")
            else:
                output.detail("Remove the document info and XMP metadata.")
            if preview.strip_color:
                output.detail(
                    "Strip ICC color profiles (OutputIntents and ICCBased images)."
                )
            if preview.tagged:
                output.detail("Remove the structure tree.")
            for warning in preview.warnings():
                output.warning(warning)
            return

        result = optimize(
            input_pdf,
            output_pdf,
            force=force,
            strip_color=strip_color,
            keep_metadata=keep_metadata,
            invalidate_signatures=invalidate_signatures,
            overwrite=overwrite,
            from_backup=from_backup,
            progress=output.info,
        )

        for warning in result.warnings:
            output.warning(warning)

        if result.returncode == 3:
            if result.stderr:
                output.warning(f"qpdf completed with warnings:\n{result.stderr}")
            else:
                output.warning(
                    "qpdf completed with warnings. Inspect the output carefully."
                )
        elif result.returncode != 0 and force:
            if result.stderr:
                output.warning(
                    f"qpdf failed (exit {result.returncode}), "
                    f"--force set, continuing anyway:\n{result.stderr}"
                )
            else:
                output.warning(
                    f"qpdf failed (exit {result.returncode}), "
                    "--force set, continuing anyway."
                )

        backup_note = f" (backup: '{result.backup_file}')" if result.backup_file else ""
        output.success(f"Success: Optimized '{result.output_file}'{backup_note}.")
        output.detail(f"Size: {output.format_size_change(result.before, result.after)}")

    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
