import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import pikepdf
import typer

from calpdf.common import (
    AppError,
    atomic_replace,
    ensure_backup,
    locked_paths,
    message,
    normalize_paths,
    require_absent_output,
    same_path,
    validate_input_file,
    validate_output_dir,
    warn_about_recovery,
)
from calpdf import document, errors, output
from calpdf.errors import CalpdfError, ErrorCode


class TocFormat(str, Enum):
    json = "json"
    tree = "tree"


class ApplyFormat(str, Enum):
    text = "text"
    json = "json"


@dataclass(frozen=True)
class TocWriteResult:
    """What one ToC write changed."""

    pages: int
    bookmarks: int
    output_file: Path
    backup_file: Optional[Path]
    in_place: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_page_map(pdf: pikepdf.Pdf) -> dict[tuple[int, int], int]:
    return {page.obj.objgen: i for i, page in enumerate(pdf.pages)}


def _page_number_from_array(
    dest: pikepdf.Array, page_map: dict[tuple[int, int], int]
) -> Optional[int]:
    if len(dest) == 0:
        return None
    try:
        idx = page_map.get(dest[0].objgen)
        return idx + 1 if idx is not None else None
    except AttributeError:
        return None


def _collect_named_dests(node, into: dict[str, Any]) -> None:
    """Walk a name tree once, keeping the first value for each key."""
    if not isinstance(node, pikepdf.Dictionary):
        return

    if "/Names" in node:
        names = node["/Names"]
        for index in range(0, len(names) - 1, 2):
            key = str(names[index]).lstrip("/")
            into.setdefault(key, names[index + 1])

    if "/Kids" in node:
        for kid in node["/Kids"]:
            _collect_named_dests(kid, into)


def _named_dest_maps(pdf: pikepdf.Pdf) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the modern name-tree map and the legacy /Dests map once."""
    modern: dict[str, Any] = {}
    legacy: dict[str, Any] = {}
    root = pdf.Root
    if "/Names" in root and "/Dests" in root["/Names"]:
        _collect_named_dests(root["/Names"]["/Dests"], modern)
    if "/Dests" in root and isinstance(root["/Dests"], pikepdf.Dictionary):
        dests = root["/Dests"]
        for key in dests:
            text = str(key)
            legacy.setdefault(text.lstrip("/"), dests[text])
    return modern, legacy


def _resolve_dest_value(dest, page_map: dict[tuple[int, int], int]) -> Optional[int]:
    if isinstance(dest, pikepdf.Array):
        return _page_number_from_array(dest, page_map)

    if isinstance(dest, pikepdf.Dictionary) and "/D" in dest:
        inner = dest["/D"]
        if isinstance(inner, pikepdf.Array):
            return _page_number_from_array(inner, page_map)

    return None


def _resolve_named_destination(
    name: str,
    pdf: pikepdf.Pdf,
    page_map: dict[tuple[int, int], int],
    maps: Optional[tuple[dict[str, Any], dict[str, Any]]] = None,
) -> Optional[int]:
    modern, legacy = maps if maps is not None else _named_dest_maps(pdf)

    found = modern.get(name)
    if found is not None:
        result = _resolve_dest_value(found, page_map)
        if result is not None:
            return result

    found = legacy.get(name)
    if found is not None:
        return _resolve_dest_value(found, page_map)

    return None


def resolve_page_number(
    item,
    pdf: pikepdf.Pdf,
    page_map: dict[tuple[int, int], int],
    maps: Optional[tuple[dict[str, Any], dict[str, Any]]] = None,
) -> Optional[int]:
    dest = item.destination
    if dest is not None:
        if isinstance(dest, pikepdf.Array):
            result = _page_number_from_array(dest, page_map)
            if result is not None:
                return result

        name = str(dest).lstrip("/")
        if name:
            return _resolve_named_destination(name, pdf, page_map, maps)

    raw = getattr(item, "obj", None)
    if not isinstance(raw, pikepdf.Dictionary):
        return None

    action = raw.get("/A")
    if not isinstance(action, pikepdf.Dictionary):
        return None

    if str(action.get("/S", "")) != "/GoTo":
        return None

    action_dest = action.get("/D")
    if action_dest is None:
        return None

    if isinstance(action_dest, pikepdf.Array):
        result = _page_number_from_array(action_dest, page_map)
        if result is not None:
            return result

    name = str(action_dest).lstrip("/")
    if name:
        return _resolve_named_destination(name, pdf, page_map, maps)

    return None


def _extract_outline(
    items,
    pdf: pikepdf.Pdf,
    page_map: dict[tuple[int, int], int],
    maps: tuple[dict[str, Any], dict[str, Any]],
) -> list[dict[str, Any]]:
    result = []
    for item in items:
        page_num = resolve_page_number(item, pdf, page_map, maps)
        entry = {
            "title": item.title,
            "pageNumber": page_num,
            "children": _extract_outline(item.children, pdf, page_map, maps),
        }
        result.append(entry)
    return result


def extract_outline(
    items, pdf: pikepdf.Pdf, page_map: dict[tuple[int, int], int]
) -> list[dict[str, Any]]:
    return _extract_outline(items, pdf, page_map, _named_dest_maps(pdf))


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

# Readers and PDF writers degrade badly on a bookmark tree far deeper than
# this, and a real ToC never nests that far.
MAX_TOC_DEPTH = 10


def validate_toc_issues(
    data: Any, total_pages: int, path: str = "root", depth: int = 1
) -> list[dict[str, str]]:
    """Return one record per ToC problem, with the entry path and message.

    *depth* is the nesting level of the entries in *data*: top-level entries
    are depth 1, and a child of a depth-10 entry would be depth 11 and is
    rejected against :data:`MAX_TOC_DEPTH`.
    """
    issues: list[dict[str, str]] = []

    def add(entry_path: str, text: str) -> None:
        issues.append({"path": entry_path, "message": f"{entry_path}: {text}"})

    if not isinstance(data, list):
        add(path, f"expected a list, got {type(data).__name__}")
        return issues

    for i, entry in enumerate(data):
        prefix = f"{path}[{i}]"

        if not isinstance(entry, dict):
            add(prefix, f"expected an object, got {type(entry).__name__}")
            continue

        if depth > MAX_TOC_DEPTH:
            add(
                prefix,
                f"nesting depth {depth} exceeds the maximum of {MAX_TOC_DEPTH}",
            )
            continue

        if "title" not in entry:
            add(prefix, "missing 'title'")
        elif not isinstance(entry["title"], str):
            add(
                f"{prefix}.title",
                f"expected a string, got {type(entry['title']).__name__}",
            )
        elif not entry["title"].strip():
            add(f"{prefix}.title", "must not be empty")

        if "pageNumber" not in entry:
            add(prefix, "missing 'pageNumber'")
        elif not isinstance(entry["pageNumber"], int):
            add(
                f"{prefix}.pageNumber",
                f"expected an integer, got {type(entry['pageNumber']).__name__}",
            )
        elif entry["pageNumber"] < 1:
            add(
                f"{prefix}.pageNumber",
                f"must be >= 1, got {entry['pageNumber']}",
            )
        elif entry["pageNumber"] > total_pages:
            add(
                f"{prefix}.pageNumber",
                f"{entry['pageNumber']} exceeds total pages ({total_pages})",
            )

        if "children" not in entry:
            add(prefix, "missing 'children'")
        elif not isinstance(entry["children"], list):
            add(
                f"{prefix}.children",
                f"expected a list, got {type(entry['children']).__name__}",
            )
        else:
            issues.extend(
                validate_toc_issues(
                    entry["children"],
                    total_pages,
                    f"{prefix}.children",
                    depth + 1,
                )
            )

    return issues


def validate_toc(
    data: Any, total_pages: int, path: str = "root", depth: int = 1
) -> list[str]:
    """Return one message per ToC problem."""
    return [
        issue["message"]
        for issue in validate_toc_issues(data, total_pages, path, depth)
    ]


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------


def build_outline_items(
    pdf: pikepdf.Pdf, entries: list[dict[str, Any]]
) -> list[pikepdf.OutlineItem]:
    items = []
    for entry in entries:
        page_idx = entry["pageNumber"] - 1
        page = pdf.pages[page_idx]
        dest = pikepdf.Array([page.obj, pikepdf.Name("/Fit")])
        item = pikepdf.OutlineItem(entry["title"], dest)
        for child in build_outline_items(pdf, entry.get("children", [])):
            item.children.append(child)
        items.append(item)
    return items


def count_toc_entries(entries: list[dict]) -> int:
    total = 0
    for entry in entries:
        total += 1 + count_toc_entries(entry.get("children", []))
    return total


# ---------------------------------------------------------------------------
# Library API. The CLI and other front ends call these. They never print.
# ---------------------------------------------------------------------------


class TocValidationError(CalpdfError):
    """Raised when a ToC fails validation, with one message per problem."""

    def __init__(self, issues: list[dict[str, str]]):
        self.issues = issues
        self.errors = [issue["message"] for issue in issues]
        detail: dict[str, Any] = {"errors": self.errors}
        if issues:
            detail["path"] = issues[0]["path"]
        super().__init__("\n".join(self.errors), ErrorCode.VALIDATION, detail)


def read_toc_from_pdf(pdf: pikepdf.Pdf) -> list[dict[str, Any]]:
    """Read the outline of an already open PDF as a list of ToC entries."""
    page_map = _build_page_map(pdf)
    with pdf.open_outline() as outline:
        return extract_outline(outline.root, pdf, page_map)


def _refuse_signed(pdf: pikepdf.Pdf, path: Path, invalidate_signatures: bool) -> None:
    """Refuse to modify a signed PDF unless the caller opted in."""
    names = document.signature_names(pdf)
    if not names or invalidate_signatures:
        return
    raise CalpdfError(
        f"'{path}' is digitally signed ({', '.join(names)}). Applying a ToC "
        "invalidates the signature. Pass --invalidate-signatures to proceed "
        "anyway.",
        ErrorCode.WRITE,
        {"path": str(path), "reason": "signed", "signatures": names},
    )


def _open_pdf(path: Path) -> pikepdf.Pdf:
    """Open *path*, mapping encryption and parse failures to coded errors."""
    try:
        pdf = pikepdf.open(path)
    except pikepdf.PasswordError as exc:
        raise CalpdfError(
            f"'{path}' is encrypted. Decrypt it before reading its bookmarks.",
            ErrorCode.ENCRYPTED,
            {"path": str(path), "reason": "password_required"},
        ) from exc
    except pikepdf.PdfError as exc:
        raise CalpdfError(
            f"Could not read '{path}': {message(exc)}",
            ErrorCode.INVALID_PDF,
            {"path": str(path)},
        ) from exc
    warn_about_recovery(pdf)
    return pdf


def read_toc(input_pdf: Path) -> list[dict[str, Any]]:
    """Read the PDF outline as a list of ToC entries."""
    validate_input_file(input_pdf, label="Input PDF")
    with _open_pdf(input_pdf) as pdf:
        return read_toc_from_pdf(pdf)


def read_toc_file(toc_file: Path) -> Any:
    """Parse a ToC JSON file. Entry validation is a separate step."""
    validate_input_file(toc_file, label="ToC file")
    try:
        raw_text = toc_file.read_text(encoding="utf-8")
    except Exception as exc:
        raise AppError(
            f"Could not read '{toc_file}': {message(exc)}",
            ErrorCode.INPUT,
            {"path": str(toc_file)},
        ) from exc
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise AppError(
            f"Invalid JSON in '{toc_file}': {exc}",
            ErrorCode.VALIDATION,
            {"path": str(toc_file)},
        ) from exc


def _toc_target(
    input_pdf: Path, output_pdf: Optional[Path], overwrite: bool = False
) -> tuple[Path, Optional[Path], Path, bool]:
    """Resolve and validate the output, backup and source paths for a ToC.

    Returns ``(output_file, backup_file, source_file, in_place)``. The source
    is the current file for an in-place write, never a leftover ``.bak``: the
    backup is the pristine recovery copy, or a second in-place run would
    discard the first run's result.
    """
    if output_pdf is None or same_path(input_pdf, output_pdf):
        # Follow a symlink: the write must replace the real file, not the link.
        out_file, backup_file = normalize_paths(input_pdf.resolve())
        in_place = True
    else:
        out_file = output_pdf
        backup_file = None
        in_place = False

    if in_place:
        assert backup_file is not None  # guaranteed by normalize_paths
        if not out_file.is_file() and backup_file.is_file():
            raise AppError(
                f"Input PDF '{out_file}' not found. A backup exists at "
                f"'{backup_file}'. Restore it first with "
                f"`calpdf restore '{out_file}'`.",
                ErrorCode.INPUT,
                {"path": str(out_file), "reason": "missing"},
            )
    validate_input_file(input_pdf, label="Input PDF")
    validate_output_dir(out_file)
    require_absent_output(None if in_place else out_file, overwrite)

    source = out_file if in_place else input_pdf
    return out_file, backup_file, source, in_place


def plan_toc(
    input_pdf: Path,
    entries: list[dict[str, Any]],
    output_pdf: Optional[Path] = None,
    *,
    overwrite: bool = False,
    invalidate_signatures: bool = False,
) -> tuple[int, int, Path, Optional[Path], bool]:
    """Validate *entries* against the target document without writing.

    Returns ``(total_pages, bookmark_count, output_file, backup_file,
    in_place)``. An empty *entries* list is valid and plans an outline clear.
    Raises :class:`TocValidationError` for invalid entries and
    :class:`AppError` for an unusable input or output path.
    """
    out_file, backup_file, source, in_place = _toc_target(
        input_pdf, output_pdf, overwrite
    )
    with _open_pdf(source) as pdf:
        _refuse_signed(pdf, source, invalidate_signatures)
        total_pages = len(pdf.pages)
        if total_pages == 0:
            raise AppError("Input PDF has no pages.")
        issues = validate_toc_issues(entries, total_pages)
        if issues:
            raise TocValidationError(issues)
    return total_pages, count_toc_entries(entries), out_file, backup_file, in_place


def write_toc_result(
    input_pdf: Path,
    entries: list[dict[str, Any]],
    output_pdf: Optional[Path] = None,
    *,
    overwrite: bool = False,
    invalidate_signatures: bool = False,
) -> TocWriteResult:
    """Replace the PDF outline with *entries* and report what was written.

    An empty *entries* list clears the outline.
    """
    out_file, backup_file, source, in_place = _toc_target(
        input_pdf, output_pdf, overwrite
    )

    with locked_paths(source, None if in_place else out_file), _open_pdf(source) as pdf:
        _refuse_signed(pdf, source, invalidate_signatures)
        expected = out_file.stat() if in_place else None
        total_pages = len(pdf.pages)
        if total_pages == 0:
            raise AppError("Input PDF has no pages.")
        issues = validate_toc_issues(entries, total_pages)
        if issues:
            raise TocValidationError(issues)

        if in_place:
            assert backup_file is not None
            if not backup_file.is_file():
                ensure_backup(out_file, backup_file)

        with pdf.open_outline() as outline:
            outline.root.clear()
            for item in build_outline_items(pdf, entries):
                outline.root.append(item)
        atomic_replace(out_file, lambda path: pdf.save(path), expected_stat=expected)

    return TocWriteResult(
        pages=total_pages,
        bookmarks=count_toc_entries(entries),
        output_file=out_file,
        backup_file=backup_file if in_place else None,
        in_place=in_place,
    )


def write_toc(
    input_pdf: Path,
    entries: list[dict[str, Any]],
    output_pdf: Optional[Path] = None,
    *,
    overwrite: bool = False,
    invalidate_signatures: bool = False,
) -> int:
    """Replace the PDF outline with *entries* and return the bookmark count."""
    return write_toc_result(
        input_pdf,
        entries,
        output_pdf,
        overwrite=overwrite,
        invalidate_signatures=invalidate_signatures,
    ).bookmarks


# ---------------------------------------------------------------------------
# CLI commands
# ---------------------------------------------------------------------------


def export_toc(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    output_file: Optional[Path] = typer.Option(
        None,
        "--output",
        "-o",
        help="Output JSON file (default: stdout)",
    ),
    fmt: TocFormat = typer.Option(
        TocFormat.json,
        "--format",
        "-f",
        help=(
            "Output format: 'json' (default, machine-readable) or "
            "'tree' (human-readable)."
        ),
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
) -> None:
    """Export the PDF's table of contents (bookmarks) to JSON or a tree view."""
    try:
        toc = read_toc(input_pdf)

        if fmt == TocFormat.tree:
            if output_file:
                output.warning(
                    "--output is ignored with --format tree (tree is always "
                    "printed to the terminal)."
                )
            output.render_toc_tree(toc, root_label=input_pdf.name)
        else:
            json_str = json.dumps(toc, indent=2, ensure_ascii=False)
            if output_file:
                validate_output_dir(output_file)
                with locked_paths(output_file):
                    require_absent_output(output_file, overwrite)
                    output_file.write_text(json_str, encoding="utf-8")
                output.info(
                    f"Exported {len(toc)} top-level entries to '{output_file}'."
                )
            else:
                output.raw(json_str)

    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None


def apply_toc(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    toc_file: Path = typer.Argument(..., help="Path to the JSON ToC file"),
    output_pdf: Optional[Path] = typer.Option(
        None,
        "--output",
        "-o",
        help="Write to this path instead of replacing the input file in place",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help=(
            "Validate the ToC against the document and report what would "
            "change without writing the PDF"
        ),
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    invalidate_signatures: bool = typer.Option(
        False,
        "--invalidate-signatures",
        help="Allow writing to a digitally signed PDF, invalidating its signatures.",
    ),
    fmt: ApplyFormat = typer.Option(
        ApplyFormat.text,
        "--format",
        "-f",
        help="Output format: 'text' (default) or 'json'.",
    ),
) -> None:
    """Apply a JSON table of contents to the PDF, replacing any existing bookmarks.

    An empty JSON list clears the outline. The PDF's page labels (e.g. roman
    numerals for front matter) are not modified.
    """
    try:
        entries = read_toc_file(toc_file)

        if dry_run:
            total_pages, count, out_file, backup_file, in_place = plan_toc(
                input_pdf,
                entries,
                output_pdf,
                overwrite=overwrite,
                invalidate_signatures=invalidate_signatures,
            )
            payload = {
                "schemaVersion": 1,
                "file": str(input_pdf),
                "output": str(out_file),
                "inPlace": in_place,
                "backup": str(backup_file) if in_place and backup_file else None,
                "pages": total_pages,
                "bookmarks": count,
                "cleared": count == 0,
                "dryRun": True,
                "warnings": [],
            }
            if fmt == ApplyFormat.json:
                output.raw(json.dumps(payload, indent=2, ensure_ascii=False))
                return
            output.info("Dry run: no file was written.")
            target = f"'{out_file}'"
            if in_place and backup_file is not None:
                target += f" (backup: '{backup_file}')"
            output.info(f"Target: {target}, {total_pages} pages.")
            if count:
                output.detail(
                    f"Validated {count} bookmarks ({len(entries)} top-level), "
                    f"all within pages 1-{total_pages}."
                )
            else:
                output.detail(
                    "The ToC is empty: applying it would clear the outline "
                    "(remove all bookmarks)."
                )
            return

        result = write_toc_result(
            input_pdf,
            entries,
            output_pdf,
            overwrite=overwrite,
            invalidate_signatures=invalidate_signatures,
        )
        payload = {
            "schemaVersion": 1,
            "file": str(input_pdf),
            "output": str(result.output_file),
            "inPlace": result.in_place,
            "backup": str(result.backup_file) if result.backup_file else None,
            "pages": result.pages,
            "bookmarks": result.bookmarks,
            "cleared": result.bookmarks == 0,
            "dryRun": False,
            "warnings": [],
        }
        if fmt == ApplyFormat.json:
            output.raw(json.dumps(payload, indent=2, ensure_ascii=False))
            return

        backup_note = f" (backup: '{result.backup_file}')" if result.backup_file else ""
        if result.bookmarks:
            output.success(
                f"Success: Applied ToC to '{result.output_file}'{backup_note}."
            )
            output.detail(f"{result.bookmarks} bookmarks ({len(entries)} top-level).")
        else:
            output.success(
                f"Success: Cleared the outline of '{result.output_file}'{backup_note}."
            )

    except typer.Exit:
        raise
    except TocValidationError as exc:
        if errors.json_errors_enabled():
            errors.emit(exc)
        else:
            for err in exc.errors:
                output.error(err)
        raise typer.Exit(1) from None
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
