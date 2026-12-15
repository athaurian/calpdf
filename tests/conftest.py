import io
import os
from pathlib import Path
from typing import Any

import pikepdf
import pytest
from PIL import Image

from calpdf import errors as _errors_module
from calpdf import output as _output_module


@pytest.fixture(autouse=True)
def _wide_terminal(monkeypatch):
    """Pin the rendered width so error-message wrapping does not depend on the host."""
    monkeypatch.setenv("COLUMNS", "200")


@pytest.fixture(autouse=True)
def _reset_output():
    """Reset the output module to defaults before each test.

    Forces no-color so assertions don't have to deal with ANSI codes.
    Also resets quiet mode in case a previous test changed it.
    """
    _output_module.configure(quiet=False, no_color=True)
    yield
    _output_module.configure(quiet=False, no_color=True)


@pytest.fixture(autouse=True)
def _reset_error_mode():
    """Keep the process-wide JSON error mode from leaking between tests."""
    _errors_module.configure(json_errors=None)
    os.environ.pop("CALPDF_JSON_ERRORS", None)
    yield
    _errors_module.configure(json_errors=None)
    os.environ.pop("CALPDF_JSON_ERRORS", None)


@pytest.fixture(autouse=True)
def _lock_runtime_dir(tmp_path_factory, monkeypatch):
    """Keep lock files out of the document tree during tests."""
    runtime = tmp_path_factory.mktemp("runtime")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    yield


@pytest.fixture
def sample_pdf(tmp_path: Path) -> Path:
    pdf_path = tmp_path / "sample.pdf"
    pdf = pikepdf.Pdf.new()
    for i in range(3):
        page = pdf.add_blank_page(page_size=(612, 792))
        content = f"BT /F1 12 Tf 100 700 Td (Page {i + 1}) Tj ET"
        page.obj["/Contents"] = pdf.make_stream(content.encode())
    pdf.save(pdf_path)
    pdf.close()
    return pdf_path


@pytest.fixture
def sample_pdf_with_toc(tmp_path: Path) -> Path:
    pdf_path = tmp_path / "with_toc.pdf"
    pdf = pikepdf.Pdf.new()
    for _ in range(5):
        pdf.add_blank_page(page_size=(612, 792))

    with pdf.open_outline() as outline:
        outline.root.append(
            pikepdf.OutlineItem(
                "Chapter 1",
                pikepdf.Array([pdf.pages[0].obj, pikepdf.Name("/Fit")]),
            )
        )
        outline.root.append(
            pikepdf.OutlineItem(
                "Chapter 2",
                pikepdf.Array([pdf.pages[2].obj, pikepdf.Name("/Fit")]),
            )
        )
        child = pikepdf.OutlineItem(
            "Section 2.1",
            pikepdf.Array([pdf.pages[3].obj, pikepdf.Name("/Fit")]),
        )
        outline.root[1].children.append(child)

    pdf.save(pdf_path)
    pdf.close()
    return pdf_path


@pytest.fixture
def sample_jpeg(tmp_path: Path) -> Path:
    img_path = tmp_path / "cover.jpg"
    img = Image.new("RGB", (600, 800), color=(100, 150, 200))
    img.save(img_path, "JPEG", quality=85)
    return img_path


@pytest.fixture
def sample_png(tmp_path: Path) -> Path:
    img_path = tmp_path / "cover.png"
    img = Image.new("RGBA", (600, 800), color=(100, 150, 200, 128))
    img.save(img_path, "PNG")
    return img_path


@pytest.fixture
def tiny_jpeg_bytes() -> bytes:
    """Return raw bytes for a JPEG image that exceeds MIN_SIZE (1024 bytes)."""
    width, height = 64, 64
    random_pixels = os.urandom(width * height * 3)
    img = Image.frombytes("RGB", (width, height), random_pixels)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95)
    data = buf.getvalue()
    assert len(data) >= 1024, f"Test JPEG is only {len(data)} bytes; bump dimensions"
    return data


# ---------------------------------------------------------------------------
# Extended PDF fixtures
# ---------------------------------------------------------------------------
# Built deterministically in tmp_path so no binaries are stored in the repository.
# Each fixture is small, between two and six pages, except huge_outline_pdf,
# which is one page with a thousand outline entries.


def _fixture_fonts(pdf: pikepdf.Pdf) -> pikepdf.Dictionary:
    fonts: dict[str, Any] = {}
    for name, base in (
        ("F1", "Helvetica"),
        ("F2", "Helvetica-Bold"),
    ):
        fonts[name] = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name("/Font"),
                Subtype=pikepdf.Name("/Type1"),
                BaseFont=pikepdf.Name(f"/{base}"),
                Encoding=pikepdf.Name("/WinAnsiEncoding"),
            )
        )
    return pikepdf.Dictionary(**fonts)


def _fixture_text_block(font: str, size: int, x: int, y: int, text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"BT /{font} {size} Tf {x} {y} Td ({escaped}) Tj ET"


def _fixture_add_text_page(
    pdf: pikepdf.Pdf,
    resources: pikepdf.Dictionary,
    blocks: list[str],
) -> pikepdf.Object:
    page = pdf.add_blank_page(page_size=(612, 792))
    page.obj["/Resources"] = resources
    page.obj["/Contents"] = pdf.make_stream("\n".join(blocks).encode("latin-1"))
    return page.obj


def _fixture_image(
    pdf: pikepdf.Pdf, width: int = 64, height: int = 64
) -> pikepdf.Stream:
    data = bytes((x * 7 + y * 13) % 256 for y in range(height) for x in range(width))
    image = pdf.make_stream(data)
    image["/Type"] = pikepdf.Name("/XObject")
    image["/Subtype"] = pikepdf.Name("/Image")
    image["/Width"] = width
    image["/Height"] = height
    image["/ColorSpace"] = pikepdf.Name("/DeviceGray")
    image["/BitsPerComponent"] = 8
    return image


def _fixture_add_image_page(pdf: pikepdf.Pdf, image: pikepdf.Stream) -> None:
    page = pdf.add_blank_page(page_size=(612, 792))
    page.obj["/Resources"] = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=image))
    page.obj["/Contents"] = pdf.make_stream(b"q 612 0 0 792 0 0 cm /Im0 Do Q")


def _fixture_save(
    pdf: pikepdf.Pdf,
    path: Path,
    deterministic: bool = True,
    **kwargs: Any,
) -> Path:
    options: dict[str, Any] = {"deterministic_id": True} if deterministic else {}
    options.update(kwargs)
    pdf.save(path, **options)
    pdf.close()
    return path


def _fixture_widget(
    pdf: pikepdf.Pdf,
    page: pikepdf.Object,
    rect: list[int],
    **entries: Any,
) -> pikepdf.Object:
    annot = pikepdf.Dictionary(
        Type=pikepdf.Name("/Annot"),
        Subtype=pikepdf.Name("/Widget"),
        Rect=pikepdf.Array(rect),
        F=4,
        P=page,
        **entries,
    )
    return pdf.make_indirect(annot)


def _fixture_appearance(pdf: pikepdf.Pdf, rect: list[int]) -> pikepdf.Stream:
    x0, y0, x1, y1 = rect
    width, height = x1 - x0, y1 - y0
    stream = pdf.make_stream(f"q 1 0 0 RG 1 w 0 0 {width} {height} re S Q".encode())
    stream["/Type"] = pikepdf.Name("/XObject")
    stream["/Subtype"] = pikepdf.Name("/Form")
    stream["/BBox"] = pikepdf.Array([0, 0, width, height])
    return stream


def _fixture_annot(
    pdf: pikepdf.Pdf,
    page: pikepdf.Object,
    subtype: str,
    rect: list[int],
    **entries: Any,
) -> pikepdf.Object:
    annot = pikepdf.Dictionary(
        Type=pikepdf.Name("/Annot"),
        Subtype=pikepdf.Name(f"/{subtype}"),
        Rect=pikepdf.Array(rect),
        P=page,
        **entries,
    )
    return pdf.make_indirect(annot)


def _build_scanned_pdf(path: Path) -> Path:
    pdf = pikepdf.Pdf.new()
    image = _fixture_image(pdf)
    for _ in range(3):
        _fixture_add_image_page(pdf, image)
    return _fixture_save(pdf, path)


def _build_mixed_pdf(path: Path) -> Path:
    pdf = pikepdf.Pdf.new()
    resources = pikepdf.Dictionary(Font=_fixture_fonts(pdf))
    image = _fixture_image(pdf)
    for index, kind in enumerate(("text", "image", "text", "image"), start=1):
        if kind == "text":
            _fixture_add_text_page(
                pdf,
                resources,
                [
                    _fixture_text_block("F2", 16, 72, 720, f"Mixed Page {index}"),
                    _fixture_text_block("F1", 11, 72, 690, "This page has text."),
                ],
            )
        else:
            _fixture_add_image_page(pdf, image)
    return _fixture_save(pdf, path)


def _build_encrypted_pdf(path: Path, password: str) -> Path:
    pdf = pikepdf.Pdf.new()
    resources = pikepdf.Dictionary(Font=_fixture_fonts(pdf))
    for index in (1, 2):
        _fixture_add_text_page(
            pdf,
            resources,
            [
                _fixture_text_block("F2", 16, 72, 720, f"Encrypted Page {index}"),
                _fixture_text_block("F1", 11, 72, 690, f"Password: {password}"),
            ],
        )
    encryption = pikepdf.Encryption(owner="calpdf-tests", user=password, R=6)
    return _fixture_save(pdf, path, deterministic=False, encryption=encryption)


def _build_forms_pdf(path: Path) -> Path:
    pdf = pikepdf.Pdf.new()
    resources = pikepdf.Dictionary(Font=_fixture_fonts(pdf))
    page = pdf.add_blank_page(page_size=(612, 792))
    page.obj["/Resources"] = resources
    page.obj["/Contents"] = pdf.make_stream(
        _fixture_text_block("F2", 16, 72, 750, "Form Fields").encode("latin-1")
    )

    fields = pikepdf.Array()
    annots = pikepdf.Array()

    text_field = _fixture_widget(
        pdf,
        page.obj,
        [72, 700, 300, 720],
        FT=pikepdf.Name("/Tx"),
        T=pikepdf.String("Name"),
        V=pikepdf.String("Ada Lovelace"),
        DA=pikepdf.String("/F1 12 Tf 0 g"),
    )
    fields.append(text_field)
    annots.append(text_field)

    check_rect = [72, 660, 90, 678]
    check_appearance = _fixture_appearance(pdf, check_rect)
    check_field = _fixture_widget(
        pdf,
        page.obj,
        check_rect,
        FT=pikepdf.Name("/Btn"),
        T=pikepdf.String("Agree"),
        V=pikepdf.Name("/Yes"),
        AS=pikepdf.Name("/Yes"),
        AP=pikepdf.Dictionary(
            N=pikepdf.Dictionary(Yes=check_appearance, Off=check_appearance)
        ),
    )
    fields.append(check_field)
    annots.append(check_field)

    radio = pdf.make_indirect(
        pikepdf.Dictionary(
            FT=pikepdf.Name("/Btn"),
            T=pikepdf.String("Plan"),
            V=pikepdf.Name("/Pro"),
            Ff=(1 << 15) | (1 << 14),
            Kids=pikepdf.Array(),
        )
    )
    for rect, state in (
        ([120, 660, 138, 678], "/Pro"),
        ([150, 660, 168, 678], "/Off"),
    ):
        radio_appearance = _fixture_appearance(pdf, rect)
        kid = _fixture_widget(
            pdf,
            page.obj,
            rect,
            Parent=radio,
            AS=pikepdf.Name(state),
            AP=pikepdf.Dictionary(
                N=pikepdf.Dictionary(Pro=radio_appearance, Off=radio_appearance)
            ),
        )
        radio.Kids.append(kid)
        annots.append(kid)
    fields.append(radio)

    choice_field = _fixture_widget(
        pdf,
        page.obj,
        [72, 620, 300, 640],
        FT=pikepdf.Name("/Ch"),
        T=pikepdf.String("Country"),
        Opt=pikepdf.Array(
            [pikepdf.String("France"), pikepdf.String("Japan"), pikepdf.String("Peru")]
        ),
        V=pikepdf.String("Japan"),
        DA=pikepdf.String("/F1 12 Tf 0 g"),
    )
    fields.append(choice_field)
    annots.append(choice_field)

    readonly_field = _fixture_widget(
        pdf,
        page.obj,
        [72, 580, 300, 600],
        FT=pikepdf.Name("/Tx"),
        T=pikepdf.String("Locked"),
        V=pikepdf.String("Read only"),
        Ff=1,
        DA=pikepdf.String("/F1 12 Tf 0 g"),
    )
    fields.append(readonly_field)
    annots.append(readonly_field)

    signature_field = _fixture_widget(
        pdf,
        page.obj,
        [72, 520, 300, 560],
        FT=pikepdf.Name("/Sig"),
        T=pikepdf.String("Signature"),
    )
    fields.append(signature_field)
    annots.append(signature_field)

    page.obj["/Annots"] = annots
    pdf.Root["/AcroForm"] = pdf.make_indirect(
        pikepdf.Dictionary(
            Fields=fields,
            DA=pikepdf.String("/F1 0 Tf 0 g"),
            NeedAppearances=True,
            DR=pikepdf.Dictionary(Font=resources.Font),
        )
    )

    _fixture_add_text_page(
        pdf,
        resources,
        [
            _fixture_text_block("F2", 16, 72, 720, "Form Fields Page 2"),
            _fixture_text_block("F1", 11, 72, 690, "The fields live on page 1."),
        ],
    )
    return _fixture_save(pdf, path)


def _build_annots_pdf(path: Path) -> Path:
    pdf = pikepdf.Pdf.new()
    resources = pikepdf.Dictionary(Font=_fixture_fonts(pdf))
    page = _fixture_add_text_page(
        pdf,
        resources,
        [
            _fixture_text_block("F2", 16, 72, 750, "Annotations"),
            _fixture_text_block("F1", 11, 72, 690, "Every annotation lives here."),
        ],
    )

    annots = pikepdf.Array()
    sticky = _fixture_annot(
        pdf,
        page,
        "Text",
        [72, 700, 92, 720],
        F=4,
        Contents=pikepdf.String("Sticky note annotation"),
        T=pikepdf.String("Fixture Author"),
        Name=pikepdf.Name("/Comment"),
    )
    popup = _fixture_annot(
        pdf,
        page,
        "Popup",
        [100, 640, 320, 720],
        Open=False,
        Parent=sticky,
    )
    sticky["/Popup"] = popup
    annots.extend([sticky, popup])

    link = _fixture_annot(
        pdf,
        page,
        "Link",
        [72, 600, 300, 620],
        F=4,
        Border=pikepdf.Array([0, 0, 0]),
        A=pikepdf.Dictionary(
            S=pikepdf.Name("/URI"), URI=pikepdf.String("https://example.com/")
        ),
    )
    annots.append(link)

    highlight = _fixture_annot(
        pdf,
        page,
        "Highlight",
        [72, 560, 300, 580],
        F=4,
        QuadPoints=pikepdf.Array([72, 580, 300, 580, 72, 560, 300, 560]),
        C=pikepdf.Array([1, 1, 0]),
        Contents=pikepdf.String("Highlighted passage"),
    )
    annots.append(highlight)

    hidden = _fixture_annot(
        pdf,
        page,
        "Text",
        [72, 500, 92, 520],
        F=2,
        Contents=pikepdf.String("Hidden note"),
    )
    annots.append(hidden)

    page["/Annots"] = annots
    _fixture_add_text_page(
        pdf,
        resources,
        [
            _fixture_text_block("F2", 16, 72, 720, "Annotations Page 2"),
            _fixture_text_block("F1", 11, 72, 690, "A plain page."),
        ],
    )
    return _fixture_save(pdf, path)


def _build_huge_outline_pdf(path: Path) -> Path:
    pdf = pikepdf.Pdf.new()
    resources = pikepdf.Dictionary(Font=_fixture_fonts(pdf))
    page = _fixture_add_text_page(
        pdf,
        resources,
        [
            _fixture_text_block("F2", 16, 72, 720, "Huge Outline"),
            _fixture_text_block("F1", 11, 72, 690, "One thousand entries."),
        ],
    )
    with pdf.open_outline() as outline:
        for chapter in range(100):
            item = pikepdf.OutlineItem(
                f"Chapter {chapter:03d}",
                pikepdf.Array([page, pikepdf.Name("/Fit")]),
            )
            for section in range(9):
                item.children.append(
                    pikepdf.OutlineItem(
                        f"Section {chapter:03d}.{section}",
                        pikepdf.Array([page, pikepdf.Name("/Fit")]),
                    )
                )
            outline.root.append(item)
    return _fixture_save(pdf, path)


def _build_rotated_pdf(path: Path) -> Path:
    pdf = pikepdf.Pdf.new()
    resources = pikepdf.Dictionary(Font=_fixture_fonts(pdf))
    for rotation in (90, 180, 270, 0):
        page = _fixture_add_text_page(
            pdf,
            resources,
            [_fixture_text_block("F2", 18, 72, 700, f"Rotation {rotation}")],
        )
        if rotation:
            page["/Rotate"] = rotation
    pdf.pages[3].obj["/CropBox"] = pikepdf.Array([36, 36, 576, 756])
    return _fixture_save(pdf, path)


def _build_two_column_pdf(path: Path) -> Path:
    pdf = pikepdf.Pdf.new()
    resources = pikepdf.Dictionary(Font=_fixture_fonts(pdf))
    for page_number in (1, 2):
        blocks = [_fixture_text_block("F2", 16, 72, 750, f"Two Column {page_number}")]
        for line in range(12):
            y = 700 - line * 16
            blocks.append(
                _fixture_text_block(
                    "F1", 10, 72, y, f"L{page_number}-{line:02d} left column"
                )
            )
            blocks.append(
                _fixture_text_block(
                    "F1", 10, 330, y, f"R{page_number}-{line:02d} right column"
                )
            )
        _fixture_add_text_page(pdf, resources, blocks)
    return _fixture_save(pdf, path)


def _build_empty_pages_pdf(path: Path) -> Path:
    pdf = pikepdf.Pdf.new()
    for _ in range(3):
        page = pdf.add_blank_page(page_size=(612, 792))
        if "/Contents" in page.obj:
            del page.obj["/Contents"]
    return _fixture_save(pdf, path)


@pytest.fixture
def scanned_pdf(tmp_path: Path) -> Path:
    """Three image-only pages with no text layer."""
    return _build_scanned_pdf(tmp_path / "scanned.pdf")


@pytest.fixture
def mixed_pdf(tmp_path: Path) -> Path:
    """Two text pages and two image-only pages."""
    return _build_mixed_pdf(tmp_path / "mixed.pdf")


@pytest.fixture
def encrypted_pdf(tmp_path: Path) -> Path:
    """Two text pages encrypted with the user password 'test'."""
    return _build_encrypted_pdf(tmp_path / "encrypted.pdf", password="test")


@pytest.fixture
def forms_pdf(tmp_path: Path) -> Path:
    """Text, checkbox, radio, choice, read-only and signature fields."""
    return _build_forms_pdf(tmp_path / "forms.pdf")


@pytest.fixture
def signed_pdf(tmp_path: Path) -> Path:
    """One page carrying a signed signature field."""
    path = tmp_path / "signed.pdf"
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page(page_size=(612, 792))
    signature = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Sig"),
                "/ByteRange": pikepdf.Array([0, 0, 0, 0]),
                "/Contents": pikepdf.String(b"0" * 16),
            }
        )
    )
    field = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/FT": pikepdf.Name("/Sig"),
                "/T": pikepdf.String("Signature1"),
                "/V": signature,
            }
        )
    )
    pdf.Root["/AcroForm"] = pikepdf.Dictionary({"/Fields": pikepdf.Array([field])})
    pdf.save(path)
    pdf.close()
    return path


@pytest.fixture
def annots_pdf(tmp_path: Path) -> Path:
    """Text, link, highlight, popup and hidden annotations."""
    return _build_annots_pdf(tmp_path / "annots.pdf")


@pytest.fixture
def huge_outline_pdf(tmp_path: Path) -> Path:
    """One page with 1000 nested and flat outline entries."""
    return _build_huge_outline_pdf(tmp_path / "huge-outline.pdf")


@pytest.fixture
def rotated_pdf(tmp_path: Path) -> Path:
    """Pages at /Rotate 90, 180 and 270, plus one with a smaller CropBox."""
    return _build_rotated_pdf(tmp_path / "rotated.pdf")


@pytest.fixture
def two_column_pdf(tmp_path: Path) -> Path:
    """Two text columns on each of two pages."""
    return _build_two_column_pdf(tmp_path / "two-column.pdf")


@pytest.fixture
def empty_pages_pdf(tmp_path: Path) -> Path:
    """Three pages with no content stream."""
    return _build_empty_pages_pdf(tmp_path / "empty-pages.pdf")
