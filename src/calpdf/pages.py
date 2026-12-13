"""Page-level PDF operations: extract, merge, split, rotate, and crop.

Every command shares one page-spec grammar: a comma-separated list of
1-based page numbers and ranges, evaluated against the document page count.
Order is preserved and duplicates are allowed.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Optional
from warnings import catch_warnings, simplefilter

import pikepdf
import typer

from calpdf import errors, output
from calpdf import document
from calpdf.common import (
    AppError,
    atomic_replace,
    create_backup,
    locked_paths,
    message,
    normalize_paths,
    require_absent_output,
    same_path,
    warn_about_recovery,
)
from calpdf.errors import CalpdfError, ErrorCode
from calpdf.pagespec import (
    format_page_range,
    parse_page_spec as _parse_page_spec,
    parse_page_spec_groups as _parse_page_spec_groups,
)

_MAX_OUTLINE_DEPTH = 10


class PageFormat(str, Enum):
    text = "text"
    json = "json"


# ---------------------------------------------------------------------------
# Page specs
# ---------------------------------------------------------------------------


def parse_page_spec(spec: str, page_count: int) -> list[int]:
    """Parse *spec* into an ordered list of 1-based page numbers.

    Supports single pages (``4``), closed ranges (``4-6``), open ranges
    (``4-``) and comma-separated combinations (``3,1-2,5``). Duplicates are
    kept. Every page must fall between 1 and *page_count*.
    """
    return _parse_page_spec(spec, page_count)


def parse_page_spec_groups(spec: str, page_count: int) -> list[list[int]]:
    """Parse *spec* into one page list per comma-separated element.

    This is the split variant: ``1-3,5`` produces two groups, ``[1, 2, 3]``
    and ``[5]``, so every element becomes its own output file.
    """
    return _parse_page_spec_groups(spec, page_count)


def format_page_numbers(numbers: tuple[int, ...]) -> str:
    """Render page numbers compactly, preserving the given order."""
    return format_page_range(numbers, sort=False)


# ---------------------------------------------------------------------------
# Input and write helpers
# ---------------------------------------------------------------------------


def _require_file(path: Path) -> None:
    if path.is_file():
        return
    backup = path.with_name(path.name + ".bak")
    hint = (
        f" A backup exists at '{backup}'. Restore it first with "
        f"`calpdf restore '{path}'`."
        if backup.is_file()
        else ""
    )
    raise CalpdfError(
        f"File '{path}' not found.{hint}",
        ErrorCode.INPUT,
        {"path": str(path), "reason": "missing"},
    )


def _require_output(path: Path, overwrite: bool = False) -> None:
    if not path.parent.exists():
        raise CalpdfError(
            f"Directory '{path.parent}' does not exist.",
            ErrorCode.WRITE,
            {"path": str(path.parent)},
        )
    if path.exists() and path.is_dir():
        raise CalpdfError(
            f"Output path '{path}' is a directory.",
            ErrorCode.WRITE,
            {"path": str(path)},
        )
    require_absent_output(path, overwrite)


def _open_pdf(path: Path) -> pikepdf.Pdf:
    """Open *path* or raise a coded error for missing, encrypted, or bad files."""
    _require_file(path)
    try:
        pdf = pikepdf.open(path)
    except pikepdf.PasswordError as exc:
        raise CalpdfError(
            f"'{path}' is encrypted. Decrypt it or open it with a password "
            "before running a page command.",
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
    if len(pdf.pages) == 0:
        pdf.close()
        raise CalpdfError(f"'{path}' has no pages.", ErrorCode.INVALID_PDF)
    return pdf


def _atomic_save(
    pdf: pikepdf.Pdf,
    target: Path,
    *,
    expected: Optional[os.stat_result] = None,
) -> None:
    """Save *pdf* to *target* through the shared fsynced atomic replace.

    When *expected* is given (in-place writes), the target must still match
    that stat result, otherwise another writer changed it and the operation
    aborts with the backup intact.
    """
    atomic_replace(target, lambda path: pdf.save(path), expected_stat=expected)


def _copy_document_info(source: pikepdf.Pdf, target: pikepdf.Pdf) -> None:
    """Copy the document info and XMP metadata into a new document."""
    info = source.trailer.get("/Info")
    if info is not None:
        target.trailer["/Info"] = target.copy_foreign(info)
    metadata = source.Root.get("/Metadata")
    if metadata is not None:
        target.Root["/Metadata"] = target.copy_foreign(metadata)


def _resolve_target(
    input_pdf: Path,
    output_pdf: Optional[Path],
    in_place: bool,
    overwrite: bool = False,
) -> tuple[Path, Optional[Path], Optional[os.stat_result]]:
    """Resolve the write target for commands that support in-place edits.

    Returns ``(target, backup, expected_stat)``. The backup is kept as a
    recovery copy and is never overwritten.
    """
    if in_place and output_pdf is not None:
        raise CalpdfError(
            "Use either --output or --in-place, not both.", ErrorCode.ARGUMENT
        )
    if not in_place and output_pdf is None:
        raise CalpdfError(
            "One of --output or --in-place is required.", ErrorCode.ARGUMENT
        )
    if output_pdf is not None and same_path(input_pdf, output_pdf):
        in_place = True
    if in_place:
        # Follow a symlink: the write must replace the real file, not the link.
        target, backup = normalize_paths(input_pdf.resolve())
        if not target.is_file():
            hint = (
                f" A backup exists at '{backup}'. Restore it first with "
                f"`calpdf restore '{target}'`."
                if backup.is_file()
                else ""
            )
            raise CalpdfError(
                f"File '{target}' not found.{hint}",
                ErrorCode.INPUT,
                {"path": str(target), "reason": "missing"},
            )
        create_backup(target, backup)
        return target, backup, target.stat()
    assert output_pdf is not None
    _require_output(output_pdf, overwrite)
    return output_pdf, None, None


# ---------------------------------------------------------------------------
# Page geometry helpers
# ---------------------------------------------------------------------------


def _inherited_value(node: Any, key: str) -> Any:
    """Read an inheritable page attribute, walking up the page tree."""
    for _ in range(32):
        if node is None:
            return None
        value = node.get(key)
        if value is not None:
            return value
        node = node.get("/Parent")
    return None


def _media_box(page: Any) -> tuple[float, float, float, float]:
    value = _inherited_value(page.obj, "/MediaBox")
    if value is None or len(value) < 4:
        return (0.0, 0.0, 612.0, 792.0)
    x0, y0, x1, y1 = (float(value[index]) for index in range(4))
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _page_rotation(page: Any) -> int:
    value = _inherited_value(page.obj, "/Rotate")
    if value is None:
        return 0
    try:
        rotate = int(value) % 360
    except (TypeError, ValueError):
        return 0
    return rotate if rotate % 90 == 0 else 0


def _parse_box(text: str) -> tuple[float, float, float, float]:
    parts = [part.strip() for part in text.split(",")]
    if len(parts) != 4:
        raise CalpdfError(
            "--box must be four comma-separated numbers: x0,y0,x1,y1.",
            ErrorCode.ARGUMENT,
        )
    try:
        x0, y0, x1, y1 = (float(part) for part in parts)
    except ValueError as exc:
        raise CalpdfError(f"Invalid --box value '{text}'.", ErrorCode.ARGUMENT) from exc
    if x1 <= x0 or y1 <= y0:
        raise CalpdfError(
            "--box must have a positive width and height.", ErrorCode.ARGUMENT
        )
    return x0, y0, x1, y1


# ---------------------------------------------------------------------------
# Outlines and page labels
# ---------------------------------------------------------------------------


def _page_index_map(pdf: pikepdf.Pdf) -> dict[tuple[int, int], int]:
    return {page.obj.objgen: index for index, page in enumerate(pdf.pages)}


def _page_index(dest_page: Any, page_map: dict[tuple[int, int], int]) -> Optional[int]:
    try:
        return page_map.get(dest_page.objgen)
    except AttributeError:
        return None


def _lookup_name_tree(node: Any, name: str) -> Any:
    if not isinstance(node, pikepdf.Dictionary):
        return None
    if "/Names" in node:
        values = node["/Names"]
        for index in range(0, len(values) - 1, 2):
            if str(values[index]) == name:
                return values[index + 1]
    if "/Kids" in node:
        for kid in node["/Kids"]:
            found = _lookup_name_tree(kid, name)
            if found is not None:
                return found
    return None


def _named_destination(pdf: pikepdf.Pdf, name: str) -> Any:
    root = pdf.Root
    if "/Names" in root and "/Dests" in root["/Names"]:
        found = _lookup_name_tree(root["/Names"]["/Dests"], name)
        if found is not None:
            return found
    if "/Dests" in root and isinstance(root["/Dests"], pikepdf.Dictionary):
        legacy = root["/Dests"]
        for key in legacy:
            text = str(key)
            if text.lstrip("/") == name:
                return legacy[text]
    return None


def _resolve_destination(
    pdf: pikepdf.Pdf,
    page_map: dict[tuple[int, int], int],
    dest: Any,
) -> Optional[int]:
    if isinstance(dest, pikepdf.Array) and len(dest) > 0:
        return _page_index(dest[0], page_map)
    if isinstance(dest, pikepdf.Dictionary) and "/D" in dest:
        return _resolve_destination(pdf, page_map, dest["/D"])
    name = str(dest).lstrip("/") if dest is not None else ""
    if name:
        return _resolve_destination(pdf, page_map, _named_destination(pdf, name))
    return None


def _item_destination(item: Any) -> Any:
    dest = item.destination
    if dest is not None:
        return dest
    raw = getattr(item, "obj", None)
    if isinstance(raw, pikepdf.Dictionary):
        action = raw.get("/A")
        if (
            isinstance(action, pikepdf.Dictionary)
            and str(action.get("/S", "")) == "/GoTo"
        ):
            return action.get("/D")
    return None


def _outline_entries(
    items: Any,
    pdf: pikepdf.Pdf,
    page_map: dict[tuple[int, int], int],
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for item in items:
        entries.append(
            {
                "title": item.title,
                "pageIndex": _resolve_destination(
                    pdf, page_map, _item_destination(item)
                ),
                "children": _outline_entries(item.children, pdf, page_map),
            }
        )
    return entries


def _read_outline(pdf: pikepdf.Pdf) -> list[dict[str, Any]]:
    page_map = _page_index_map(pdf)
    with pdf.open_outline() as outline:
        return _outline_entries(outline.root, pdf, page_map)


def _outline_items(
    pdf: pikepdf.Pdf,
    entries: list[dict[str, Any]],
    offset: int,
    warnings: list[str],
    depth: int = 0,
) -> list[pikepdf.OutlineItem]:
    items: list[pikepdf.OutlineItem] = []
    for entry in entries:
        if depth >= _MAX_OUTLINE_DEPTH:
            warnings.append(
                f"Outline entry '{entry['title']}' dropped: depth limit of "
                f"{_MAX_OUTLINE_DEPTH} reached."
            )
            continue
        page_index = entry.get("pageIndex")
        destination = None
        if page_index is not None:
            target = offset + page_index
            if 0 <= target < len(pdf.pages):
                destination = pikepdf.Array(
                    [pdf.pages[target].obj, pikepdf.Name("/Fit")]
                )
        item = pikepdf.OutlineItem(entry["title"], destination)
        for child in _outline_items(
            pdf, entry.get("children", []), offset, warnings, depth + 1
        ):
            item.children.append(child)
        items.append(item)
    return items


def _rebuild_outline(
    pdf: pikepdf.Pdf,
    documents: list[list[dict[str, Any]]],
    offsets: list[int],
    warnings: list[str],
) -> None:
    with pdf.open_outline() as outline:
        outline.root.clear()
        for index, entries in enumerate(documents):
            for item in _outline_items(pdf, entries, offsets[index], warnings):
                outline.root.append(item)


@dataclass(frozen=True)
class PageLabel:
    """One effective page label: style, prefix, and the number for the page."""

    style: Optional[str]
    prefix: str
    number: int


def _collect_label_entries(node: Any, into: dict[int, Any]) -> None:
    if not isinstance(node, pikepdf.Dictionary):
        return
    if "/Nums" in node:
        values = node["/Nums"]
        for index in range(0, len(values) - 1, 2):
            try:
                page_index = int(values[index])
            except (TypeError, ValueError):
                continue
            entry = values[index + 1]
            if isinstance(entry, pikepdf.Dictionary):
                into.setdefault(page_index, entry)
    if "/Kids" in node:
        for kid in node["/Kids"]:
            _collect_label_entries(kid, into)


def effective_page_labels(pdf: pikepdf.Pdf) -> list[PageLabel]:
    """Return the label that applies to every page of *pdf*.

    A missing or partial ``/PageLabels`` tree is filled with the default
    decimal style, so the result always has one entry per page.
    """
    page_count = len(pdf.pages)
    entries: dict[int, Any] = {}
    labels_root = pdf.Root.get("/PageLabels")
    if labels_root is not None:
        _collect_label_entries(labels_root, entries)
    if not entries:
        return [PageLabel("/D", "", index + 1) for index in range(page_count)]
    keys = sorted(entries)
    labels: list[PageLabel] = []
    for index in range(page_count):
        key = max((value for value in keys if value <= index), default=None)
        if key is None:
            labels.append(PageLabel("/D", "", index + 1))
            continue
        entry = entries[key]
        style_value = entry.get("/S")
        style = str(style_value) if style_value is not None else None
        prefix = str(entry.get("/P", ""))
        try:
            start = int(entry.get("/St", 1))
        except (TypeError, ValueError):
            start = 1
        labels.append(PageLabel(style, prefix, start + index - key))
    return labels


def _label_continues(previous: PageLabel, label: PageLabel) -> bool:
    if previous.style != label.style or previous.prefix != label.prefix:
        return False
    if label.style is None:
        return True
    return label.number == previous.number + 1


def _labels_to_nums(labels: list[PageLabel]) -> pikepdf.Array:
    nums = pikepdf.Array()
    previous: Optional[PageLabel] = None
    for index, label in enumerate(labels):
        if previous is not None and _label_continues(previous, label):
            previous = label
            continue
        entry = pikepdf.Dictionary()
        if label.style is not None:
            entry["/S"] = pikepdf.Name(label.style)
        if label.prefix:
            entry["/P"] = pikepdf.String(label.prefix)
        entry["/St"] = label.number
        nums.append(index)
        nums.append(entry)
        previous = label
    return nums


def _warn_mixed_page_sizes(docs: list[pikepdf.Pdf], warnings: list[str]) -> None:
    sizes = set()
    for doc in docs:
        for page in doc.pages:
            x0, y0, x1, y1 = _media_box(page)
            sizes.add((round(x1 - x0, 1), round(y1 - y0, 1)))
    if len(sizes) > 1:
        warnings.append(
            "Input PDFs use different page sizes. Each page keeps its original size."
        )


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SplitOutput:
    file: Path
    pages: tuple[int, ...]


@dataclass(frozen=True)
class PageResult:
    command: str
    inputs: tuple[Path, ...]
    output: Path
    pages: int
    warnings: tuple[str, ...] = ()
    page_numbers: tuple[int, ...] = ()
    outputs: tuple[SplitOutput, ...] = ()
    in_place: bool = False
    backup: Optional[Path] = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schemaVersion": 1,
            "command": self.command,
            "input": (
                str(self.inputs[0])
                if len(self.inputs) == 1
                else [str(path) for path in self.inputs]
            ),
            "output": str(self.output),
            "pages": self.pages,
            "warnings": list(self.warnings),
        }
        if self.page_numbers:
            payload["pageNumbers"] = list(self.page_numbers)
        if self.outputs:
            payload["outputs"] = [
                {"file": str(item.file), "pages": list(item.pages)}
                for item in self.outputs
            ]
        if self.in_place:
            payload["inPlace"] = True
            payload["backup"] = str(self.backup) if self.backup is not None else None
        payload.update(self.details)
        return payload


# ---------------------------------------------------------------------------
# Library API. The CLI and other front ends call these. They never print.
# ---------------------------------------------------------------------------


def run_extract_pages(
    input_pdf: Path, spec: str, output_pdf: Path, *, overwrite: bool = False
) -> PageResult:
    """Write the pages selected by *spec* to *output_pdf*."""
    if same_path(input_pdf, output_pdf):
        raise CalpdfError(
            "Output must differ from the input for extract-pages.",
            ErrorCode.WRITE,
        )
    _require_output(output_pdf, overwrite)
    with locked_paths(input_pdf, output_pdf):
        require_absent_output(output_pdf, overwrite)
        with _open_pdf(input_pdf) as pdf:
            pages = parse_page_spec(spec, len(pdf.pages))
            destination = pikepdf.Pdf.new()
            try:
                destination.pages.extend([pdf.pages[number - 1] for number in pages])
                _copy_document_info(pdf, destination)
                _atomic_save(destination, output_pdf)
            finally:
                destination.close()
    return PageResult(
        command="extract-pages",
        inputs=(input_pdf,),
        output=output_pdf,
        pages=len(pages),
        page_numbers=tuple(pages),
    )


def _drop_widget_annotations(pdf: pikepdf.Pdf) -> None:
    """Remove form widget annotations while keeping ordinary annotations.

    Used when a merge drops the interactive forms: the widgets would otherwise
    stay on the pages without an ``/AcroForm`` that reaches them.
    """
    for page in pdf.pages:
        annots = page.obj.get("/Annots")
        if not isinstance(annots, pikepdf.Array):
            continue
        kept = pikepdf.Array(
            [
                annot
                for annot in annots
                if not (
                    isinstance(annot, pikepdf.Dictionary)
                    and annot.get("/Subtype") == pikepdf.Name("/Widget")
                )
            ]
        )
        if kept:
            page.obj["/Annots"] = kept
        else:
            del page.obj["/Annots"]


def run_merge_pages(
    input_pdfs: list[Path], output_pdf: Path, *, overwrite: bool = False
) -> PageResult:
    """Concatenate *input_pdfs* into *output_pdf*.

    The first document's metadata and page boxes are preserved, outlines and
    page labels are concatenated with page offsets, and interactive forms are
    dropped with a warning because merged field names would otherwise collide.
    """
    if not input_pdfs:
        raise CalpdfError("At least one input PDF is required.", ErrorCode.ARGUMENT)
    for path in input_pdfs:
        if same_path(path, output_pdf):
            raise CalpdfError(
                f"Output '{output_pdf}' is also an input. Choose another output path.",
                ErrorCode.WRITE,
            )
    docs: list[pikepdf.Pdf] = []
    try:
        _require_output(output_pdf, overwrite)
        with locked_paths(*input_pdfs, output_pdf):
            require_absent_output(output_pdf, overwrite)
            for path in input_pdfs:
                docs.append(_open_pdf(path))
            page_counts = [len(doc.pages) for doc in docs]
            offsets: list[int] = []
            total = 0
            for count in page_counts:
                offsets.append(total)
                total += count
            outline_entries = [_read_outline(doc) for doc in docs]
            had_labels = any("/PageLabels" in doc.Root for doc in docs)
            label_lists = [
                effective_page_labels(doc) if "/PageLabels" in doc.Root else []
                for doc in docs
            ]
            warnings: list[str] = []
            _warn_mixed_page_sizes(docs, warnings)

            destination = docs[0]
            with catch_warnings():
                # Forms are dropped below, so pikepdf's warning about copied
                # widgets that the destination AcroForm does not reach is noise.
                simplefilter("ignore", pikepdf.PageCopyWarning)
                for doc in docs[1:]:
                    destination.pages.extend(doc.pages)

            _rebuild_outline(destination, outline_entries, offsets, warnings)

            if had_labels:
                labels: list[PageLabel] = []
                for index in range(len(docs)):
                    if label_lists[index]:
                        labels.extend(label_lists[index])
                    else:
                        labels.extend(
                            PageLabel("/D", "", offsets[index] + page + 1)
                            for page in range(page_counts[index])
                        )
                destination.Root["/PageLabels"] = pikepdf.Dictionary(
                    {"/Nums": _labels_to_nums(labels)}
                )

            if any("/AcroForm" in doc.Root for doc in docs):
                if "/AcroForm" in destination.Root:
                    del destination.Root["/AcroForm"]
                _drop_widget_annotations(destination)
                warnings.append("Interactive forms were dropped during merge.")

            _atomic_save(destination, output_pdf)
            return PageResult(
                command="merge-pages",
                inputs=tuple(input_pdfs),
                output=output_pdf,
                pages=total,
                warnings=tuple(warnings),
            )
    finally:
        for doc in docs:
            doc.close()


def run_split_pages(
    input_pdf: Path,
    output_dir: Path,
    *,
    every: Optional[int] = None,
    ranges: Optional[str] = None,
    overwrite: bool = False,
) -> PageResult:
    """Split *input_pdf* into one PDF per chunk or range in *output_dir*.

    Every part is written into a staging directory first, and the staging
    directory is renamed into place only when all parts succeed. An existing
    destination is refused unless *overwrite* is set.
    """
    if (every is None) == (ranges is None):
        raise CalpdfError("Use exactly one of --every or --ranges.", ErrorCode.ARGUMENT)
    if output_dir.is_symlink():
        raise CalpdfError(
            f"Output path '{output_dir}' is a symbolic link. Use the target "
            "directory or remove the link.",
            ErrorCode.WRITE,
            {"path": str(output_dir)},
        )
    if output_dir.exists() and not output_dir.is_dir():
        raise CalpdfError(
            f"Output path '{output_dir}' is not a directory.", ErrorCode.WRITE
        )
    if output_dir.exists() and not overwrite:
        raise CalpdfError(
            f"Output directory '{output_dir}' already exists. Use "
            "--overwrite to replace it.",
            ErrorCode.WRITE,
        )
    if not output_dir.parent.exists():
        raise CalpdfError(
            f"Directory '{output_dir.parent}' does not exist.", ErrorCode.WRITE
        )
    with locked_paths(input_pdf, output_dir), _open_pdf(input_pdf) as pdf:
        page_count = len(pdf.pages)
        if every is not None:
            if every < 1:
                raise CalpdfError("--every must be at least 1.", ErrorCode.ARGUMENT)
            groups = [
                list(range(start, min(start + every - 1, page_count) + 1))
                for start in range(1, page_count + 1, every)
            ]
        else:
            assert ranges is not None
            groups = parse_page_spec_groups(ranges, page_count)
        staging = Path(
            tempfile.mkdtemp(prefix=".calpdf-split-", dir=str(output_dir.parent))
        )
        try:
            parts: list[SplitOutput] = []
            for index, group in enumerate(groups, start=1):
                part = staging / f"{input_pdf.stem}-part-{index:03d}.pdf"
                destination = pikepdf.Pdf.new()
                try:
                    destination.pages.extend(
                        [pdf.pages[number - 1] for number in group]
                    )
                    _copy_document_info(pdf, destination)
                    destination.save(part)
                finally:
                    destination.close()
                parts.append(SplitOutput(part, tuple(group)))
            # Keep the old output until the new one is in place. A failed
            # rename restores it instead of leaving the user with nothing.
            aside: Optional[Path] = None
            if output_dir.exists():
                aside = Path(
                    tempfile.mkdtemp(
                        prefix=".calpdf-split-old-", dir=str(output_dir.parent)
                    )
                )
                aside.rmdir()
                output_dir.rename(aside)
            try:
                staging.rename(output_dir)
            except BaseException:
                if aside is not None:
                    aside.rename(output_dir)
                raise
            if aside is not None:
                shutil.rmtree(aside, ignore_errors=True)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        outputs = tuple(
            SplitOutput(output_dir / part.file.name, part.pages) for part in parts
        )
        return PageResult(
            command="split-pages",
            inputs=(input_pdf,),
            output=output_dir,
            pages=sum(len(part.pages) for part in parts),
            outputs=outputs,
        )


def _refuse_signed(pdf: pikepdf.Pdf, path: Path, invalidate_signatures: bool) -> None:
    """Refuse to modify a signed PDF unless the caller opted in."""
    names = document.signature_names(pdf)
    if not names or invalidate_signatures:
        return
    raise CalpdfError(
        f"'{path}' is digitally signed ({', '.join(names)}). Modifying pages "
        "invalidates the signature. Pass --invalidate-signatures to proceed "
        "anyway.",
        ErrorCode.WRITE,
        {"path": str(path), "reason": "signed", "signatures": names},
    )


def run_rotate_pages(
    input_pdf: Path,
    spec: str,
    degrees: int,
    *,
    output_pdf: Optional[Path] = None,
    in_place: bool = False,
    overwrite: bool = False,
    invalidate_signatures: bool = False,
) -> PageResult:
    """Rotate the pages selected by *spec* by a right angle.

    The rotation is added to the page's current ``/Rotate`` value, so two
    90-degree runs equal one 180-degree run.
    """
    if degrees not in (90, 180, 270):
        raise CalpdfError("--degrees must be 90, 180, or 270.", ErrorCode.ARGUMENT)
    target_in_place = in_place or (
        output_pdf is not None and same_path(input_pdf, output_pdf)
    )
    if not target_in_place and output_pdf is not None:
        _require_output(output_pdf, overwrite)
    with (
        locked_paths(input_pdf if target_in_place else output_pdf),
        _open_pdf(input_pdf) as pdf,
    ):
        _refuse_signed(pdf, input_pdf, invalidate_signatures)
        pages = parse_page_spec(spec, len(pdf.pages))
        target, backup, expected = _resolve_target(
            input_pdf, output_pdf, in_place, overwrite
        )
        for number in pages:
            page = pdf.pages[number - 1]
            page.obj["/Rotate"] = (_page_rotation(page) + degrees) % 360
        _atomic_save(pdf, target, expected=expected)
        total = len(pdf.pages)
    return PageResult(
        command="rotate-pages",
        inputs=(input_pdf,),
        output=target,
        pages=total,
        page_numbers=tuple(pages),
        in_place=backup is not None,
        backup=backup,
        details={"degrees": degrees},
    )


def run_crop_pages(
    input_pdf: Path,
    spec: str,
    box: str,
    *,
    output_pdf: Optional[Path] = None,
    in_place: bool = False,
    overwrite: bool = False,
    invalidate_signatures: bool = False,
) -> PageResult:
    """Set the CropBox of the pages selected by *spec*.

    A box that extends past the MediaBox is clamped to it with a warning.
    A box that does not intersect the MediaBox is an error.
    """
    requested = _parse_box(box)
    warnings: list[str] = []
    target_in_place = in_place or (
        output_pdf is not None and same_path(input_pdf, output_pdf)
    )
    if not target_in_place and output_pdf is not None:
        _require_output(output_pdf, overwrite)
    with (
        locked_paths(input_pdf if target_in_place else output_pdf),
        _open_pdf(input_pdf) as pdf,
    ):
        _refuse_signed(pdf, input_pdf, invalidate_signatures)
        pages = parse_page_spec(spec, len(pdf.pages))
        target, backup, expected = _resolve_target(
            input_pdf, output_pdf, in_place, overwrite
        )
        clamped: list[int] = []
        for number in pages:
            page = pdf.pages[number - 1]
            x0_media, y0_media, x1_media, y1_media = _media_box(page)
            x0 = max(requested[0], x0_media)
            y0 = max(requested[1], y0_media)
            x1 = min(requested[2], x1_media)
            y1 = min(requested[3], y1_media)
            if x1 <= x0 or y1 <= y0:
                raise CalpdfError(
                    f"Box '{box}' does not intersect the MediaBox of page {number}.",
                    ErrorCode.ARGUMENT,
                )
            if (x0, y0, x1, y1) != requested:
                clamped.append(number)
            page.obj["/CropBox"] = pikepdf.Array([x0, y0, x1, y1])
        if clamped:
            warnings.append(
                "Box was clamped to the MediaBox on page(s) "
                f"{format_page_numbers(tuple(clamped))}."
            )
        _atomic_save(pdf, target, expected=expected)
        total = len(pdf.pages)
    return PageResult(
        command="crop-pages",
        inputs=(input_pdf,),
        output=target,
        pages=total,
        page_numbers=tuple(pages),
        warnings=tuple(warnings),
        in_place=backup is not None,
        backup=backup,
        details={"box": list(requested)},
    )


# ---------------------------------------------------------------------------
# CLI commands
# ---------------------------------------------------------------------------


def _report(result: PageResult, fmt: PageFormat) -> None:
    if fmt is PageFormat.json:
        output.raw(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
        return
    for warning in result.warnings:
        output.warning(warning)
    if result.outputs:
        output.success(
            f"Success: Split '{result.inputs[0]}' into "
            f"{len(result.outputs)} file(s) in '{result.output}'."
        )
        for item in result.outputs:
            output.detail(
                f"  {item.file.name}: pages {format_page_numbers(item.pages)}"
            )
        return
    backup_note = f" (backup: '{result.backup}')" if result.backup else ""
    output.success(f"Success: Wrote '{result.output}'{backup_note}.")
    output.detail(f"{result.pages} page(s) in the output.")
    if result.page_numbers:
        output.detail(f"Affected pages: {format_page_numbers(result.page_numbers)}")


@contextmanager
def _cli_errors() -> Iterator[None]:
    try:
        yield
    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None


def extract_pages(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    pages_spec: str = typer.Option(
        ...,
        "--pages",
        help="Pages to extract, for example '3,1,2', '1-3,5', or '4-'",
    ),
    output_pdf: Path = typer.Option(
        ..., "--output", "-o", help="Path of the PDF to write"
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    fmt: PageFormat = typer.Option(
        PageFormat.text,
        "--format",
        "-f",
        help="Output format: 'text' (human-readable) or 'json'",
    ),
) -> None:
    """Extract pages into a new PDF.

    The page spec is a comma-separated list of 1-based numbers and ranges.
    Order is preserved and duplicates are allowed, so '3,1,1' writes page 3
    followed by page 1 twice.
    """
    with _cli_errors():
        _report(
            run_extract_pages(input_pdf, pages_spec, output_pdf, overwrite=overwrite),
            fmt,
        )


def merge_pages(
    input_pdfs: list[Path] = typer.Argument(
        ..., help="Input PDFs, in the order they should be merged"
    ),
    output_pdf: Path = typer.Option(
        ..., "--output", "-o", help="Path of the merged PDF to write"
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    fmt: PageFormat = typer.Option(
        PageFormat.text,
        "--format",
        "-f",
        help="Output format: 'text' (human-readable) or 'json'",
    ),
) -> None:
    """Merge several PDFs into one.

    Pages are concatenated in input order. The first document's metadata and
    page boxes are preserved, outlines and page labels are concatenated with
    page offsets, and interactive forms are dropped with a warning.
    """
    with _cli_errors():
        _report(
            run_merge_pages(list(input_pdfs), output_pdf, overwrite=overwrite),
            fmt,
        )


def split_pages(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    every: Optional[int] = typer.Option(
        None, "--every", help="Split into chunks of this many pages"
    ),
    ranges: Optional[str] = typer.Option(
        None,
        "--ranges",
        help="Split by page spec, one output file per comma-separated element",
    ),
    output_dir: Path = typer.Option(
        ..., "--output-dir", help="Directory that receives the split PDFs"
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output directory"
    ),
    fmt: PageFormat = typer.Option(
        PageFormat.text,
        "--format",
        "-f",
        help="Output format: 'text' (human-readable) or 'json'",
    ),
) -> None:
    """Split a PDF into several files.

    Use --every N for fixed-size chunks or --ranges SPEC for one file per
    comma-separated page spec element. Files are staged first and the
    directory is renamed into place, so a failure leaves no partial output.
    """
    with _cli_errors():
        _report(
            run_split_pages(
                input_pdf,
                output_dir,
                every=every,
                ranges=ranges,
                overwrite=overwrite,
            ),
            fmt,
        )


def rotate_pages(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    degrees: int = typer.Option(
        ..., "--degrees", help="Rotation to add: 90, 180, or 270"
    ),
    pages_spec: str = typer.Option(
        ..., "--pages", help="Pages to rotate, for example '1-3' or '4-'"
    ),
    output_pdf: Optional[Path] = typer.Option(
        None, "--output", "-o", help="Path of the PDF to write"
    ),
    in_place: bool = typer.Option(
        False,
        "--in-place",
        help="Rotate the input file itself, keeping a '.bak' backup",
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    invalidate_signatures: bool = typer.Option(
        False,
        "--invalidate-signatures",
        help="Allow writing to a digitally signed PDF, invalidating its signatures.",
    ),
    fmt: PageFormat = typer.Option(
        PageFormat.text,
        "--format",
        "-f",
        help="Output format: 'text' (human-readable) or 'json'",
    ),
) -> None:
    """Rotate pages by a right angle.

    Pass either --output or --in-place. In-place writes keep the original as
    a '.bak' file. The rotation is added to the page's current rotation.
    """
    with _cli_errors():
        _report(
            run_rotate_pages(
                input_pdf,
                pages_spec,
                degrees,
                output_pdf=output_pdf,
                in_place=in_place,
                overwrite=overwrite,
                invalidate_signatures=invalidate_signatures,
            ),
            fmt,
        )


def crop_pages(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    box: str = typer.Option(..., "--box", help="Crop box as x0,y0,x1,y1 in PDF points"),
    pages_spec: str = typer.Option(
        ..., "--pages", help="Pages to crop, for example '1-3' or '4-'"
    ),
    output_pdf: Optional[Path] = typer.Option(
        None, "--output", "-o", help="Path of the PDF to write"
    ),
    in_place: bool = typer.Option(
        False,
        "--in-place",
        help="Crop the input file itself, keeping a '.bak' backup",
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    invalidate_signatures: bool = typer.Option(
        False,
        "--invalidate-signatures",
        help="Allow writing to a digitally signed PDF, invalidating its signatures.",
    ),
    fmt: PageFormat = typer.Option(
        PageFormat.text,
        "--format",
        "-f",
        help="Output format: 'text' (human-readable) or 'json'",
    ),
) -> None:
    """Crop pages by setting their CropBox.

    Pass either --output or --in-place. A box that extends past the MediaBox
    is clamped to it with a warning. The MediaBox itself is not changed.
    """
    with _cli_errors():
        _report(
            run_crop_pages(
                input_pdf,
                pages_spec,
                box,
                output_pdf=output_pdf,
                in_place=in_place,
                overwrite=overwrite,
                invalidate_signatures=invalidate_signatures,
            ),
            fmt,
        )
