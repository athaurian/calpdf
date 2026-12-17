import importlib.metadata

import typer

from calpdf import (
    annotations,
    audit,
    capabilities,
    cascade,
    dlcover,
    enrich,
    errors,
    extract,
    forms,
    images,
    info,
    layout,
    library,
    linkrefs,
    math_ocr,
    model,
    ocr,
    optimize,
    pages,
    patch,
    replace,
    restore,
    search,
    structure,
    toc,
)
from calpdf.output import configure

# Help text shared by every command that reads or writes a ToC JSON file.
TOC_JSON_FORMAT = """\
The JSON file is a list of entries, and each entry has three fields:

- 'title': the bookmark text, a non-empty string.
- 'page_number': the physical page the bookmark points to, counting from 1.
- 'children': a list of nested entries. An empty list means no children.

'page_number' must be between 1 and the total number of pages. Page numbers are
1-indexed physical page positions, so page 1 is the first page of the file,
not the number printed on the page.

'export-toc' writes null for a bookmark without a page target. 'apply-toc'
rejects null values, so edit or remove those entries before applying the file."""

# Backup behavior shared by every command that can modify a PDF in place.
BACKUP_BEHAVIOR = """\
Commands that modify a PDF in place keep the original file. This applies to
'replace-cover', 'set-cover', 'apply-toc', 'optimize' without the '--output'
option, and 'link-refs', 'ocr', 'rotate-pages', 'crop-pages' or 'fill-form'
with '--in-place' (or an output path that names the input). On the first run
calpdf copies the current file to a file with the same name and a '.bak'
suffix, such as 'book.pdf.bak', and never overwrites an existing backup.
Every command reads the current PDF, and 'replace-cover', 'set-cover',
'optimize' and 'link-refs' accept '--from-backup' to read the backup
explicitly. To restore the original, run 'calpdf restore' on the PDF."""

app = typer.Typer(
    name="calpdf",
    help="A simple PDF toolkit.",
    no_args_is_help=True,
    epilog=BACKUP_BEHAVIOR,
)


@app.callback(invoke_without_command=True)
def main(
    version: bool | None = typer.Option(
        None,
        "--version",
        "-v",
        is_eager=True,
        help="Show version and exit.",
    ),
    quiet: bool = typer.Option(
        False,
        "--quiet",
        "-q",
        is_eager=True,
        help="Suppress informational output except errors and warnings.",
    ),
    no_color: bool = typer.Option(
        False,
        "--no-color",
        is_eager=True,
        help="Disable colored output.",
    ),
    json_errors: bool | None = typer.Option(
        None,
        "--json-errors",
        is_eager=True,
        help="Print one JSON error object on stderr when a command fails.",
    ),
) -> None:
    configure(quiet=quiet, no_color=no_color)
    errors.configure(json_errors=json_errors)
    if version:
        try:
            pkg_version = importlib.metadata.version("calpdf")
        except importlib.metadata.PackageNotFoundError:
            pkg_version = "unknown"
        typer.echo(f"calpdf {pkg_version}")
        raise typer.Exit()


# ---------------------------------------------------------------------------
# Command registration
#
# cli.py is the only place commands are attached to the app. Command modules
# only define functions, so importing them has no side effects. Command help
# text is read from each function's docstring.
# ---------------------------------------------------------------------------

app.command("dl-cover")(dlcover.main)
app.command("optimize")(optimize.main)
app.command("replace-cover")(replace.main)
app.command("set-cover")(replace.set_cover)
app.command("extract-cover")(extract.main)
app.command("info")(info.main)
app.command("audit-toc")(audit.main)
app.command("ocr")(ocr.ocr)
app.command("math-ocr")(math_ocr.math_ocr)
app.command("enrich-toc")(enrich.enrich_toc)
app.command("link-refs")(linkrefs.link_refs)
app.command("export-toc", epilog=TOC_JSON_FORMAT)(toc.export_toc)
app.command("apply-toc", epilog=TOC_JSON_FORMAT)(toc.apply_toc)
app.command("restore")(restore.main)
app.command("capabilities")(capabilities.main)
app.command("search")(search.main)
app.command("model")(model.main)
app.command("cascade")(cascade.main)
app.command("patch")(patch.patch_main)
app.command("review")(patch.review_main)
app.command("layout")(layout.main)
app.command("structure")(structure.main)
app.command("annotations")(annotations.main)
app.add_typer(library.library_app, name="library")
app.command("extract-pages")(pages.extract_pages)
app.command("merge-pages")(pages.merge_pages)
app.command("split-pages")(pages.split_pages)
app.command("rotate-pages")(pages.rotate_pages)
app.command("crop-pages")(pages.crop_pages)
app.command("images")(images.main)
app.command("form-fields")(forms.form_fields)
app.command("fill-form")(forms.fill_form)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _json_errors_requested() -> bool:
    """True when the flag or the environment variable asks for JSON errors."""
    return errors.json_errors_enabled()


def _show_usage_error(exc: BaseException) -> None:
    try:
        from typer import rich_utils

        rich_utils.rich_format_error(exc)  # type: ignore[arg-type]
    except Exception:
        show = getattr(exc, "show", None)
        if show is not None:
            show()


def run() -> None:
    """Console entry point that keeps stderr machine-readable on every failure.

    Typer usage errors (exit code 2) and unexpected exceptions are converted
    to the JSON error envelope when ``--json-errors`` or ``CALPDF_JSON_ERRORS``
    is active, so a front end can always parse stderr.
    """
    try:
        exit_code = app(standalone_mode=False)
    except typer.Abort:
        raise SystemExit(1) from None
    except typer.Exit as exc:
        raise SystemExit(errors.exit_code_for(exc)) from None
    except SystemExit:
        raise
    except BaseException as exc:
        usage_code = getattr(exc, "exit_code", None)
        if usage_code is not None and hasattr(exc, "format_message"):
            if _json_errors_requested():
                errors.emit(
                    errors.CalpdfError(
                        exc.format_message(),
                        errors.ErrorCode.ARGUMENT,
                        {"usage": True},
                    )
                )
            else:
                _show_usage_error(exc)
            raise SystemExit(usage_code) from None
        errors.emit(exc)
        raise SystemExit(errors.exit_code_for(exc)) from None
    raise SystemExit(int(exit_code or 0))
