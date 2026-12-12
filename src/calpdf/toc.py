import json
import tempfile
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import pikepdf
import typer

from calpdf.common import (
    AppError,
    ensure_backup,
    message,
    normalize_paths,
    same_path,
    validate_input_file,
    validate_output_dir,
)
from calpdf import output


class TocFormat(str, Enum):
    json = "json"
    tree = "tree"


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


def validate_toc(data: Any, total_pages: int, path: str = "root") -> list[str]:
    errors: list[str] = []

    if not isinstance(data, list):
        errors.append(f"{path}: expected a list, got {type(data).__name__}")
        return errors

    for i, entry in enumerate(data):
        prefix = f"{path}[{i}]"

        if not isinstance(entry, dict):
            errors.append(f"{prefix}: expected an object, got {type(entry).__name__}")
            continue

        if "title" not in entry:
            errors.append(f"{prefix}: missing 'title'")
        elif not isinstance(entry["title"], str):
            errors.append(
                f"{prefix}.title: expected a string, "
                f"got {type(entry['title']).__name__}"
            )
        elif not entry["title"].strip():
            errors.append(f"{prefix}.title: must not be empty")

        if "pageNumber" not in entry:
            errors.append(f"{prefix}: missing 'pageNumber'")
        elif not isinstance(entry["pageNumber"], int):
            errors.append(
                f"{prefix}.pageNumber: expected an integer, "
                f"got {type(entry['pageNumber']).__name__}"
            )
        elif entry["pageNumber"] < 1:
            errors.append(
                f"{prefix}.pageNumber: must be >= 1, got {entry['pageNumber']}"
            )
        elif entry["pageNumber"] > total_pages:
            errors.append(
                f"{prefix}.pageNumber: {entry['pageNumber']} exceeds "
                f"total pages ({total_pages})"
            )

        if "children" not in entry:
            errors.append(f"{prefix}: missing 'children'")
        elif not isinstance(entry["children"], list):
            errors.append(
                f"{prefix}.children: expected a list, "
                f"got {type(entry['children']).__name__}"
            )
        else:
            errors.extend(
                validate_toc(entry["children"], total_pages, f"{prefix}.children")
            )

    return errors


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


class TocValidationError(AppError):
    """Raised when a ToC fails validation, with one message per problem."""

    def __init__(self, errors: list[str]):
        super().__init__("\n".join(errors))
        self.errors = errors


def read_toc_from_pdf(pdf: pikepdf.Pdf) -> list[dict[str, Any]]:
    """Read the outline of an already open PDF as a list of ToC entries."""
    page_map = _build_page_map(pdf)
    with pdf.open_outline() as outline:
        return extract_outline(outline.root, pdf, page_map)


def read_toc(input_pdf: Path) -> list[dict[str, Any]]:
    """Read the PDF outline as a list of ToC entries."""
    validate_input_file(input_pdf, label="Input PDF")
    with pikepdf.open(input_pdf) as pdf:
        return read_toc_from_pdf(pdf)


def read_toc_file(toc_file: Path) -> Any:
    """Parse a ToC JSON file. Entry validation is a separate step."""
    validate_input_file(toc_file, label="ToC file")
    try:
        raw_text = toc_file.read_text(encoding="utf-8")
    except Exception as exc:
        raise AppError(f"Could not read '{toc_file}': {message(exc)}") from exc
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise AppError(f"Invalid JSON in '{toc_file}': {exc}") from exc


def write_toc(
    input_pdf: Path,
    entries: list[dict[str, Any]],
    output_pdf: Optional[Path] = None,
) -> int:
    """Replace the PDF outline with *entries* and return the bookmark count."""
    if output_pdf is None or same_path(input_pdf, output_pdf):
        out_file, backup_file = normalize_paths(input_pdf)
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
                f"`calpdf restore '{out_file}'`."
            )
    validate_input_file(input_pdf, label="Input PDF")
    validate_output_dir(out_file)

    # Always edit the current file. A leftover .bak is the pristine recovery
    # copy, never the source, or a second in-place run would discard the
    # first run's result.
    source = out_file if in_place else input_pdf

    with pikepdf.open(source) as pdf:
        total_pages = len(pdf.pages)
        if total_pages == 0:
            raise AppError("Input PDF has no pages.")
        errors = validate_toc(entries, total_pages)
        if errors:
            raise TocValidationError(errors)

        if in_place:
            assert backup_file is not None
            if not backup_file.is_file():
                ensure_backup(out_file, backup_file)

        with tempfile.TemporaryDirectory(dir=str(out_file.parent)) as tmp:
            temp_output = Path(tmp) / out_file.name
            with pdf.open_outline() as outline:
                outline.root.clear()
                for item in build_outline_items(pdf, entries):
                    outline.root.append(item)
            pdf.save(temp_output)
            temp_output.replace(out_file)

    return count_toc_entries(entries)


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
                output_file.write_text(json_str, encoding="utf-8")
                output.info(
                    f"Exported {len(toc)} top-level entries to '{output_file}'."
                )
            else:
                output.raw(json_str)

    except typer.Exit:
        raise
    except AppError as exc:
        output.error(str(exc))
        raise typer.Exit(1) from None
    except Exception as exc:
        output.error(message(exc))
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
) -> None:
    """Apply a JSON table of contents to the PDF, replacing any existing bookmarks.

    The PDF's page labels (e.g. roman numerals for front matter) are not modified.
    """
    try:
        entries = read_toc_file(toc_file)
        count = write_toc(input_pdf, entries, output_pdf)

        if output_pdf is None or same_path(input_pdf, output_pdf):
            out_file, backup_file = normalize_paths(input_pdf)
            backup_note = f" (backup: '{backup_file}')"
        else:
            out_file = output_pdf
            backup_note = ""

        output.success(f"Success: Applied ToC to '{out_file}'{backup_note}.")
        output.detail(f"{count} bookmarks ({len(entries)} top-level).")

    except typer.Exit:
        raise
    except TocValidationError as exc:
        for err in exc.errors:
            output.error(err)
        raise typer.Exit(1) from None
    except AppError as exc:
        output.error(str(exc))
        raise typer.Exit(1) from None
    except Exception as exc:
        output.error(message(exc))
        raise typer.Exit(1) from None
