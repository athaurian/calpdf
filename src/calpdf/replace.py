import io
import os
import tempfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Optional

import pikepdf
import typer
from PIL import Image, ImageOps, UnidentifiedImageError

from calpdf.common import (
    atomic_replace,
    locked_paths,
    require_absent_output,
    AppError,
    ErrorCode,
    detect_swap,
    ensure_backup,
    normalize_paths,
    same_path,
    validate_input_file,
    validate_output_dir,
    warn_about_stale_backup,
)
from calpdf.prune import remove_targets_that_would_dangle
from calpdf import document, errors, output


class Mode(str, Enum):
    replace = "replace"  # type: ignore[assignment]  # shadows str.replace
    insert = "insert"


class FitMode(str, Enum):
    match_width = "match-width"
    fill = "fill"
    fit = "fit"


@dataclass(frozen=True)
class Job:
    input_pdf: Path
    image_path: Path
    output_pdf: Optional[Path]
    mode: Mode
    pages: int
    dpi: int
    fit_mode: FitMode
    overwrite: bool = False
    invalidate_signatures: bool = False

    @property
    def in_place(self) -> bool:
        return self.output_pdf is None or same_path(self.input_pdf, self.output_pdf)

    @property
    def target_pdf(self) -> Path:
        if self.in_place:
            return self.input_pdf
        assert self.output_pdf is not None  # guaranteed by in_place's definition
        return self.output_pdf


@dataclass(frozen=True)
class PageGeometry:
    width: float
    height: float
    user_unit: float


def validate(job: Job) -> None:
    validate_input_file(job.input_pdf, label="Input PDF")
    validate_input_file(job.image_path, label="Image file")

    if job.mode == Mode.replace and job.pages < 1:
        raise AppError("--pages must be at least 1 in replace mode.")

    if job.dpi < 72 or job.dpi > 1200:
        raise AppError("--dpi must be between 72 and 1200.")

    validate_output_dir(job.target_pdf)
    if not job.in_place:
        require_absent_output(job.target_pdf, job.overwrite)


def _get_inheritable_page_value(page_obj, key: str):
    current = page_obj
    seen: set[tuple[int, int]] = set()

    while isinstance(current, pikepdf.Dictionary):
        objgen = getattr(current, "objgen", None)
        if objgen is not None:
            if objgen in seen:
                break
            seen.add(objgen)

        if key in current:
            return current[key]

        current = current.get("/Parent")

    return None


def load_image_rgb(image_path: Path) -> Image.Image:
    try:
        with Image.open(image_path) as opened:
            fmt = (opened.format or "").upper()
            if fmt not in {"PNG", "JPEG"}:
                raise AppError(
                    f"Unsupported image format '{fmt or 'unknown'}'. "
                    "Only PNG and JPEG are supported."
                )
            img = ImageOps.exif_transpose(opened)

            has_alpha = "A" in img.getbands() or "transparency" in img.info
            if has_alpha:
                rgba = img.convert("RGBA")
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.getchannel("A"))
                return background

            return img.convert("RGB")

    except UnidentifiedImageError as exc:
        raise AppError(f"Could not read image '{image_path}': {exc}") from exc
    except OSError as exc:
        raise AppError(f"Could not read image '{image_path}': {exc}") from exc


def target_page_geometry(pdf: pikepdf.Pdf, mode: Mode, pages: int) -> PageGeometry:
    if len(pdf.pages) == 0:
        raise AppError("Input PDF has no pages.")

    # Sample the first page that remains after the replacement so the cover
    # matches the body page size. When every page is replaced, fall back to the
    # last existing page instead of failing.
    idx = min(pages, len(pdf.pages) - 1) if mode == Mode.replace else 0

    page = pdf.pages[idx]
    crop_box = _get_inheritable_page_value(page.obj, "/CropBox")
    media_box = _get_inheritable_page_value(page.obj, "/MediaBox")
    rotate = int(_get_inheritable_page_value(page.obj, "/Rotate") or 0) % 360
    user_unit = float(_get_inheritable_page_value(page.obj, "/UserUnit") or 1.0)
    box = crop_box if crop_box is not None else media_box
    if box is None:
        raise AppError("Could not determine page box from target page.")
    width = float(box[2]) - float(box[0])
    height = float(box[3]) - float(box[1])
    if width <= 0 or height <= 0:
        raise AppError("Could not determine a valid page size from the target page.")
    if rotate in (90, 270):
        width, height = height, width
    return PageGeometry(width=width, height=height, user_unit=user_unit)


def _crop_to_fill(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    img_w, img_h = img.size
    scale = max(target_w / img_w, target_h / img_h)
    new_w, new_h = int(round(img_w * scale)), int(round(img_h * scale))
    resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left, top = (new_w - target_w) // 2, (new_h - target_h) // 2
    return resized.crop((left, top, left + target_w, top + target_h))


def _fit_within(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    img_w, img_h = img.size
    scale = min(target_w / img_w, target_h / img_h)
    new_w, new_h = int(round(img_w * scale)), int(round(img_h * scale))
    resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    result = Image.new("RGB", (target_w, target_h), (255, 255, 255))
    left, top = (target_w - new_w) // 2, (target_h - new_h) // 2
    result.paste(resized, (left, top))
    return result


def _jpeg_bytes(img: Image.Image) -> bytes:
    buffer = io.BytesIO()
    img.save(buffer, "JPEG", quality=95, optimize=True)
    return buffer.getvalue()


def _try_passthrough_jpeg(
    image_path: Path, pixel_w: int, pixel_h: int
) -> Optional[bytes]:
    """Return the original JPEG bytes when they can be embedded unchanged.

    Avoids a lossy decode/resize/encode round trip when the source is already
    an RGB JPEG with no EXIF rotation and exactly the computed pixel size.
    Returns None whenever any conversion would be required.
    """
    try:
        with Image.open(image_path) as img:
            if (img.format or "").upper() != "JPEG":
                return None
            if img.mode != "RGB":
                return None  # grayscale or CMYK requires conversion
            if img.size != (pixel_w, pixel_h):
                return None
            orientation = img.getexif().get(0x0112)
            if orientation not in (None, 0, 1):
                return None  # exif_transpose would alter the pixels
            if "transparency" in img.info:
                return None
        return image_path.read_bytes()
    except (OSError, UnidentifiedImageError):
        return None


def _cover_page_size(
    geometry: PageGeometry,
    img_w: int,
    img_h: int,
    fit_mode: FitMode,
) -> tuple[float, float]:
    body_w = geometry.width * geometry.user_unit
    body_h = geometry.height * geometry.user_unit

    if fit_mode == FitMode.match_width:
        page_w = body_w
        page_h = body_w * (img_h / img_w)
        return page_w, page_h

    return body_w, body_h


def build_cover_pdf(
    image_path: Path,
    geometry: PageGeometry,
    workdir: Path,
    dpi: int,
    fit_mode: FitMode,
) -> Path:
    img_rgb = load_image_rgb(image_path)
    img_w, img_h = img_rgb.size

    page_w, page_h = _cover_page_size(geometry, img_w, img_h, fit_mode)

    pixel_w = int(round(page_w * dpi / 72.0))
    pixel_h = int(round(page_h * dpi / 72.0))

    if pixel_w < 1 or pixel_h < 1:
        raise AppError(
            f"Computed invalid raster size {pixel_w}x{pixel_h} from "
            f"page size {(page_w, page_h)} and dpi {dpi}."
        )

    jpeg_data = _try_passthrough_jpeg(image_path, pixel_w, pixel_h)
    if jpeg_data is None:
        if fit_mode == FitMode.match_width:
            final_img = img_rgb.resize((pixel_w, pixel_h), Image.Resampling.LANCZOS)
        elif fit_mode == FitMode.fill:
            final_img = _crop_to_fill(img_rgb, pixel_w, pixel_h)
        else:
            final_img = _fit_within(img_rgb, pixel_w, pixel_h)
        jpeg_data = _jpeg_bytes(final_img)

    cover_pdf = workdir / "cover.pdf"
    pdf = pikepdf.Pdf.new()

    page = pdf.add_blank_page(page_size=(page_w, page_h))

    media_box = pikepdf.Array([0, 0, page_w, page_h])
    page.obj["/MediaBox"] = media_box
    page.obj["/CropBox"] = pikepdf.Array(media_box)
    page.obj["/Rotate"] = 0

    if geometry.user_unit != 1.0:
        page.obj["/UserUnit"] = geometry.user_unit

    image_xobj = pdf.make_stream(jpeg_data)
    image_xobj["/Type"] = pikepdf.Name("/XObject")
    image_xobj["/Subtype"] = pikepdf.Name("/Image")
    image_xobj["/Width"] = pixel_w
    image_xobj["/Height"] = pixel_h
    image_xobj["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
    image_xobj["/BitsPerComponent"] = 8
    image_xobj["/Filter"] = pikepdf.Name("/DCTDecode")

    xobjects = pikepdf.Dictionary()
    xobjects["/Im0"] = image_xobj

    resources = pikepdf.Dictionary()
    resources["/XObject"] = xobjects
    resources["/ProcSet"] = pikepdf.Array(
        [pikepdf.Name("/PDF"), pikepdf.Name("/ImageC")]
    )

    content = f"q\n{page_w:.6f} 0 0 {page_h:.6f} 0 0 cm\n/Im0 Do\nQ\n"
    content_stream = pdf.make_stream(content.encode("ascii"))

    page.obj["/Resources"] = resources
    page.obj["/Contents"] = content_stream

    pdf.save(cover_pdf)
    pdf.close()
    return cover_pdf


def apply_cover(pdf: pikepdf.Pdf, cover_pdf: Path, mode: Mode, pages: int) -> None:
    total_pages = len(pdf.pages)
    if total_pages == 0:
        raise AppError("Input PDF has no pages.")

    if mode == Mode.replace:
        if pages > total_pages:
            raise AppError(
                f"PDF only has {total_pages} page(s), can't replace {pages}."
            )
        remove_targets_that_would_dangle(pdf, pages)
        for _ in range(pages):
            del pdf.pages[0]

    with pikepdf.open(cover_pdf) as cover:
        pdf.pages.insert(0, cover.pages[0])

    cover_page = pdf.pages[0]
    media_box = pikepdf.Array(cover_page.MediaBox)
    cover_page.obj["/MediaBox"] = media_box
    cover_page.obj["/CropBox"] = pikepdf.Array(media_box)
    cover_page.obj["/Rotate"] = 0


def rewrite_pdf(
    source_pdf: Path,
    image_path: Path,
    target_pdf: Path,
    mode: Mode,
    pages: int,
    dpi: int,
    fit_mode: FitMode,
    invalidate_signatures: bool = False,
    expected_stat: Optional[os.stat_result] = None,
) -> None:
    with tempfile.TemporaryDirectory(dir=str(target_pdf.parent)) as tmp:
        workdir = Path(tmp)

        with pikepdf.open(source_pdf) as pdf:
            signed = document.signature_names(pdf)
            if signed and not invalidate_signatures:
                raise AppError(
                    f"'{source_pdf}' is digitally signed ({', '.join(signed)}). "
                    "Writing a cover invalidates the signature. Pass "
                    "--invalidate-signatures to proceed anyway.",
                    ErrorCode.WRITE,
                    {"path": str(source_pdf), "reason": "signed"},
                )
            geometry = target_page_geometry(pdf, mode, pages)
            cover_pdf = build_cover_pdf(
                image_path=image_path,
                geometry=geometry,
                workdir=workdir,
                dpi=dpi,
                fit_mode=fit_mode,
            )
            apply_cover(pdf, cover_pdf, mode, pages)
            atomic_replace(
                target_pdf, lambda path: pdf.save(path), expected_stat=expected_stat
            )

        with pikepdf.open(target_pdf) as verify:
            if len(verify.pages) == 0:
                raise AppError(f"Verification failed: '{target_pdf}' has no pages.")


def _refuse_signed_pdf(path: Path, invalidate_signatures: bool) -> None:
    """Refuse a signed source before any backup is created."""
    with pikepdf.open(path) as pdf:
        signed = document.signature_names(pdf)
    if signed and not invalidate_signatures:
        raise AppError(
            f"'{path}' is digitally signed ({', '.join(signed)}). "
            "Writing a cover invalidates the signature. Pass "
            "--invalidate-signatures to proceed anyway.",
            ErrorCode.WRITE,
            {"path": str(path), "reason": "signed"},
        )


def rewrite_in_place(job: Job, *, from_backup: bool = False) -> Path:
    # Follow a symlink: the write must replace the real file, not the link.
    output_file, backup_file = normalize_paths(job.input_pdf.resolve())
    precheck = backup_file if from_backup and backup_file.is_file() else output_file
    if precheck.is_file():
        _refuse_signed_pdf(precheck, job.invalidate_signatures)
    ensure_backup(output_file, backup_file)
    expected = output_file.stat()
    source = backup_file
    if from_backup:
        warn_about_stale_backup(output_file, backup_file)
    else:
        source = output_file
    rewrite_pdf(
        source,
        job.image_path,
        output_file,
        job.mode,
        job.pages,
        job.dpi,
        job.fit_mode,
        invalidate_signatures=job.invalidate_signatures,
        expected_stat=expected,
    )
    return backup_file


def rewrite_to_output(job: Job) -> None:
    rewrite_pdf(
        job.input_pdf,
        job.image_path,
        job.target_pdf,
        job.mode,
        job.pages,
        job.dpi,
        job.fit_mode,
        invalidate_signatures=job.invalidate_signatures,
    )


def success_text(job: Job, backup_file: Optional[Path] = None) -> str:
    action = (
        "inserted image as new first page"
        if job.mode == Mode.insert
        else f"replaced {job.pages} page(s) with image"
    )
    if job.in_place:
        output_file, _ = normalize_paths(job.input_pdf.resolve())
        verb, target = "Updated", output_file
    else:
        verb, target = "Created", job.target_pdf
    text = f"Success: {verb} '{target}' - {action}"
    if backup_file is not None:
        text += f" (backup: '{backup_file}')"
    return text


def run(job: Job, *, from_backup: bool = False) -> None:
    validate(job)
    with locked_paths(job.target_pdf):
        if job.in_place:
            backup_file = rewrite_in_place(job, from_backup=from_backup)
            output.success(success_text(job, backup_file))
        else:
            rewrite_to_output(job)
            output.success(success_text(job))


def main(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    image_path: Path = typer.Argument(
        ..., help="Path to the replacement image (PNG or JPEG)"
    ),
    output_pdf: Optional[Path] = typer.Option(
        None,
        "--output",
        "-o",
        help="Write to this path instead of replacing the input file in place",
    ),
    n_pages: int = typer.Option(
        1,
        "--pages",
        "-n",
        help="Number of pages to replace (only used in replace mode)",
    ),
    mode: Mode = typer.Option(
        Mode.replace,
        "--mode",
        "-m",
        help="'replace' removes first N pages; 'insert' keeps all pages",
    ),
    dpi: int = typer.Option(
        300,
        "--dpi",
        "-d",
        help="DPI for the cover image resolution (default: 300)",
    ),
    fit_mode: FitMode = typer.Option(
        FitMode.match_width,
        "--fit",
        help=(
            "'match-width' (default) scales to body page width, sets page "
            "height from image aspect ratio; full image, no crop, no bars. "
            "'fill' crops to fill the exact body page size. "
            "'fit' letterboxes to fit within the exact body page size."
        ),
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    from_backup: bool = typer.Option(
        False,
        "--from-backup",
        help="Read the '.bak' backup as the source instead of the current PDF",
    ),
    invalidate_signatures: bool = typer.Option(
        False,
        "--invalidate-signatures",
        help="Allow writing to a digitally signed PDF, invalidating its signatures.",
    ),
) -> None:
    """Replace or prepend a cover image in a PDF."""
    swap_msg = detect_swap(input_pdf, image_path)
    if swap_msg:
        output.error(swap_msg)
        raise typer.Exit(1)
    job = Job(
        input_pdf=input_pdf,
        image_path=image_path,
        output_pdf=output_pdf,
        mode=mode,
        pages=n_pages,
        dpi=dpi,
        fit_mode=fit_mode,
        overwrite=overwrite,
        invalidate_signatures=invalidate_signatures,
    )
    try:
        run(job, from_backup=from_backup)
    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None


def set_cover(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    book_id: str = typer.Argument(
        ...,
        help="ASIN, ISBN, or OLID to download (e.g. B08X92NRKV, 9780387967875, OL123W)",
    ),
    output_pdf: Optional[Path] = typer.Option(
        None,
        "--output",
        "-o",
        help="Write to this path instead of replacing the input file in place",
    ),
    n_pages: int = typer.Option(
        1,
        "--pages",
        "-n",
        help="Number of pages to replace (only used in replace mode)",
    ),
    mode: Mode = typer.Option(
        Mode.replace,
        "--mode",
        "-m",
        help="'replace' removes first N pages; 'insert' keeps all pages",
    ),
    dpi: int = typer.Option(
        300,
        "--dpi",
        "-d",
        help="DPI for the cover image resolution (default: 300)",
    ),
    fit_mode: FitMode = typer.Option(
        FitMode.match_width,
        "--fit",
        help=(
            "'match-width' (default) scales to body page width, sets page "
            "height from image aspect ratio; full image, no crop, no bars. "
            "'fill' crops to fill the exact body page size. "
            "'fit' letterboxes to fit within the exact body page size."
        ),
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    from_backup: bool = typer.Option(
        False,
        "--from-backup",
        help="Read the '.bak' backup as the source instead of the current PDF",
    ),
    invalidate_signatures: bool = typer.Option(
        False,
        "--invalidate-signatures",
        help="Allow writing to a digitally signed PDF, invalidating its signatures.",
    ),
) -> None:
    """Download a cover and apply it to a PDF in one step."""
    from calpdf.dlcover import download_cover, validate_book_id

    try:
        validate_book_id(book_id)
        validate_input_file(input_pdf, label="Input PDF")
        if output_pdf is not None and not same_path(input_pdf, output_pdf):
            validate_output_dir(output_pdf)

        with tempfile.TemporaryDirectory() as tmp:
            cover_image = Path(tmp) / f"{book_id}_cover.jpg"
            download_cover(book_id, cover_image)
            job = Job(
                input_pdf=input_pdf,
                image_path=cover_image,
                output_pdf=output_pdf,
                mode=mode,
                pages=n_pages,
                dpi=dpi,
                fit_mode=fit_mode,
                overwrite=overwrite,
                invalidate_signatures=invalidate_signatures,
            )
            run(job, from_backup=from_backup)
    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
