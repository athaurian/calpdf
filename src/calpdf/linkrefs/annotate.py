from __future__ import annotations

from pathlib import Path
from typing import Any

import pikepdf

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
from calpdf.document import _page_geometry, _visual_to_user, signature_names
from calpdf.linkrefs._shared import Link

# ---------------------------------------------------------------------------
# Annotation writing
# ---------------------------------------------------------------------------


def _destination_point(
    pdf: pikepdf.Pdf, page_number: int
) -> tuple[float, float] | None:
    """Return the visible top-left of a target page in user space."""
    geometry = _page_geometry(pdf.pages[page_number - 1].obj, "/CropBox")
    if geometry.rotate is None:
        return None
    _width, visual_height = geometry.visual_size()
    x, y = _visual_to_user(0.0, visual_height, geometry)
    return round(x, 2), round(y, 2)


def _existing_annotation(page_obj: Any, rect: tuple[float, ...], target: Any) -> bool:
    annots = page_obj.get("/Annots")
    if annots is None:
        return False
    for annot in annots:
        if not isinstance(annot, pikepdf.Dictionary):
            continue
        if str(annot.get("/Subtype", "")) != "/Link":
            continue
        existing = annot.get("/Rect")
        if existing is None or len(existing) != 4:
            continue
        try:
            if any(
                abs(float(existing[index]) - rect[index]) > 0.5 for index in range(4)
            ):
                continue
        except (TypeError, ValueError):
            continue
        dest = annot.get("/Dest")
        if not isinstance(dest, pikepdf.Array) or len(dest) == 0:
            continue
        try:
            if dest[0].objgen == target.objgen:
                return True
        except AttributeError:
            continue
    return False


def add_link_annotations(pdf: pikepdf.Pdf, links: list[Link]) -> int:
    """Add one internal link annotation per link, skipping duplicates.

    The destination is ``/XYZ`` at the top-left of the target page, so the
    reader lands at the top of the page rather than at a stale scroll offset.
    """
    written = 0
    for link in links:
        if link.rect is None:
            continue
        if not 1 <= link.target_page <= len(pdf.pages):
            continue
        page = pdf.pages[link.source_page - 1]
        target = pdf.pages[link.target_page - 1].obj
        rect = tuple(float(value) for value in link.rect)
        if _existing_annotation(page.obj, rect, target):
            continue
        destination_point = _destination_point(pdf, link.target_page)
        if destination_point is None:
            continue
        destination = pikepdf.Array(
            [
                target,
                pikepdf.Name("/XYZ"),
                destination_point[0],
                destination_point[1],
                None,
            ]
        )
        annotation = pdf.make_indirect(
            pikepdf.Dictionary(
                {
                    "/Type": pikepdf.Name("/Annot"),
                    "/Subtype": pikepdf.Name("/Link"),
                    "/Rect": pikepdf.Array(list(rect)),
                    "/Border": pikepdf.Array([0, 0, 0]),
                    "/F": 4,
                    "/Dest": destination,
                }
            )
        )
        if "/Annots" not in page.obj:
            page.obj["/Annots"] = pdf.make_indirect(pikepdf.Array())
        page.obj["/Annots"].append(annotation)
        written += 1
    return written


def write_links(
    input_pdf: Path,
    links: list[Link],
    output_pdf: Path | None = None,
    in_place: bool = False,
    *,
    invalidate_signatures: bool = False,
    overwrite: bool = False,
    from_backup: bool = False,
) -> tuple[Path, Path | None, int]:
    """Write the annotated PDF and return (output, backup, annotations added).

    A digitally signed input is refused unless *invalidate_signatures* is
    set, because adding annotations invalidates the signature.
    """
    validate_input_file(input_pdf, label="Input PDF")
    with pikepdf.open(input_pdf) as pdf:
        signed = signature_names(pdf)
    if signed and not invalidate_signatures:
        raise AppError(
            f"Input PDF is digitally signed ({', '.join(signed)}). Writing "
            "links invalidates the signature. Pass --invalidate-signatures "
            "to proceed anyway.",
            ErrorCode.WRITE,
            {"reason": "signed"},
        )

    if in_place or output_pdf is None or same_path(input_pdf, output_pdf):
        # Follow a symlink: the write must replace the real file, not the link.
        out_file, backup_file = normalize_paths(input_pdf.resolve())
        in_place = True
    else:
        out_file = output_pdf
        backup_file = None

    validate_output_dir(out_file)
    with locked_paths(out_file):
        require_absent_output(None if in_place else out_file, overwrite)
        if in_place:
            assert backup_file is not None  # guaranteed by normalize_paths
            ensure_backup(out_file, backup_file)
            if from_backup:
                warn_about_stale_backup(out_file, backup_file)
                source = backup_file
            else:
                source = out_file
        else:
            source = input_pdf

        expected = out_file.stat() if in_place else None
        with pikepdf.open(source) as pdf:
            written = add_link_annotations(pdf, links)
            atomic_replace(
                out_file, lambda path: pdf.save(path), expected_stat=expected
            )
    return out_file, backup_file, written
