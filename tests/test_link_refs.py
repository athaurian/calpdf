import json
from pathlib import Path
from typing import Any

import pikepdf
import pytest
from typer.testing import CliRunner

from calpdf import enrich, linkrefs
from calpdf.cli import app
from calpdf.linkrefs import pipeline

runner = CliRunner()


def _envelope(text: str) -> dict:
    for line in reversed(text.strip().splitlines()):
        if line.strip().startswith("{"):
            return json.loads(line)
    raise AssertionError(f"no JSON envelope in output: {text!r}")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _span(
    page: int,
    text: str,
    top: float = 100.0,
    left: float = 50.0,
    width: float = 200.0,
    size: float = 10.0,
    page_height: float = 800.0,
) -> enrich.Span:
    return enrich.Span(
        page=page,
        text=text,
        size=size,
        bold=False,
        top=top,
        left=left,
        width=width,
        page_height=page_height,
    )


def _context(
    page_texts: list[str],
    labels: dict[int, str] | None = None,
    segments: list[enrich.PageSegment] | None = None,
    headings: list[linkrefs.HeadingRef] | None = None,
    candidates: list[linkrefs.HeadingRef] | None = None,
) -> linkrefs.ResolveContext:
    return linkrefs.ResolveContext(
        total_pages=len(page_texts),
        labels=labels or {},
        labels_verified=linkrefs.page_labels_verified(
            labels or {}, page_texts, len(page_texts)
        ),
        segments=segments or [],
        page_texts=page_texts,
        headings=headings or [],
        candidates=candidates or [],
        captions=linkrefs._caption_index(page_texts, set()),
    )


def _labeled_pages(count: int = 5) -> list[str]:
    """Pages that carry their own arabic page number in the margin."""
    return [f"Body text of page {page}\n{page}\n" for page in range(1, count + 1)]


def _reference(
    text: str, kind: str = "page", number: str = "1", page: int = 1
) -> linkrefs.Reference:
    return linkrefs.Reference(
        page=page, kind=kind, label=kind, text=text, number=number
    )


def _make_pdf(
    path: Path,
    pages: int = 5,
    outline: list[tuple[str, int]] | None = None,
) -> Path:
    pdf = pikepdf.Pdf.new()
    for _ in range(pages):
        pdf.add_blank_page(page_size=(612, 792))
    pdf.Root["/PageLabels"] = pikepdf.Dictionary(
        {"/Nums": pikepdf.Array([0, pikepdf.Dictionary({"/S": pikepdf.Name("/D")})])}
    )
    if outline:
        with pdf.open_outline() as tree:
            for title, page in outline:
                tree.root.append(
                    pikepdf.OutlineItem(
                        title,
                        pikepdf.Array([pdf.pages[page - 1].obj, pikepdf.Name("/Fit")]),
                    )
                )
    pdf.save(path)
    pdf.close()
    return path


def _make_signed_pdf(path: Path, pages: int = 5) -> Path:
    """A PDF with one signed signature field, which a write would invalidate."""
    pdf = pikepdf.Pdf.new()
    for _ in range(pages):
        pdf.add_blank_page(page_size=(612, 792))
    signature = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Annot"),
                "/Subtype": pikepdf.Name("/Widget"),
                "/FT": pikepdf.Name("/Sig"),
                "/T": pikepdf.String("Signature1"),
                "/Rect": pikepdf.Array([0, 0, 100, 50]),
                "/P": pdf.pages[0].obj,
                "/V": pdf.make_indirect(
                    pikepdf.Dictionary(
                        {
                            "/Type": pikepdf.Name("/Sig"),
                            "/ByteRange": pikepdf.Array([0, 100, 200, 300]),
                            "/Contents": pikepdf.String("signature"),
                        }
                    )
                ),
            }
        )
    )
    pdf.pages[0].obj["/Annots"] = pdf.make_indirect(pikepdf.Array([signature]))
    pdf.Root["/AcroForm"] = pikepdf.Dictionary({"/Fields": pikepdf.Array([signature])})
    pdf.save(path)
    pdf.close()
    return path


def _make_rotated_pdf(
    path: Path,
    rotations: list[int | None],
    crop: list[float] | None = None,
    inherited: int | None = None,
) -> Path:
    pdf = pikepdf.Pdf.new()
    for _ in rotations:
        pdf.add_blank_page(page_size=(612, 792))
    if inherited is not None:
        pdf.Root["/Pages"]["/Rotate"] = inherited
    if crop is not None:
        pdf.Root["/Pages"]["/CropBox"] = pikepdf.Array(crop)
    for page, rotation in zip(pdf.pages, rotations, strict=True):
        if rotation is not None:
            page.obj["/Rotate"] = rotation
    pdf.save(path)
    pdf.close()
    return path


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


class TestDetectReferences:
    def test_page_references(self):
        text = "See page 42, p. 7, pp. 12-15 and page iv for details.\n"
        refs = linkrefs.detect_references([text])
        assert [(ref.label, ref.number, ref.number_end) for ref in refs] == [
            ("page", "42", None),
            ("page", "7", None),
            ("page", "12", "15"),
            ("page", "iv", None),
        ]

    def test_section_and_figure_references(self):
        text = "Chapter 3 and section 2.1 discuss fig. 7, plate IV and table 2.\n"
        refs = linkrefs.detect_references([text])
        assert [(ref.kind, ref.label, ref.number) for ref in refs] == [
            ("section", "chapter", "3"),
            ("section", "section", "2.1"),
            ("figure", "figure", "7"),
            ("figure", "plate", "IV"),
            ("figure", "table", "2"),
        ]

    def test_symbol_section_reference(self):
        refs = linkrefs.detect_references(["See \u00a7 2.1 for the proof.\n"])
        assert [(ref.kind, ref.number) for ref in refs] == [("section", "2.1")]

    def test_rejects_code_like_px(self):
        text = 'System.out.println("(" + p.x + ", " + p.y + ")");\n'
        assert linkrefs.detect_references([text]) == []

    def test_rejects_roman_words(self):
        assert linkrefs.detect_references(["see page Mix of them\n"]) == []

    def test_skips_toc_pages(self):
        text = "See page 42.\n"
        assert linkrefs.detect_references([text], skip_pages={1}) == []

    def test_skips_heading_lines_but_keeps_prose(self):
        text = "Chapter 3 Sorting\nChapter 3 discusses sorting.\n"
        refs = linkrefs.detect_references([text])
        assert [ref.text for ref in refs] == ["Chapter 3"]

    def test_skips_repeated_running_margins(self):
        pages = [
            f"12 Chapter 2 Vector Spaces\nbody text {page}\n" for page in range(1, 5)
        ]
        pages[2] += "Chapter 2 explains the idea.\n"
        refs = linkrefs.detect_references(pages)
        assert [ref.page for ref in refs] == [3]

    def test_does_not_match_bare_numbers(self):
        assert linkrefs.detect_references(["it happened in 42 and 1.2\n"]) == []

    def test_skips_bibliography_page_ranges(self):
        pages = [
            "Body text one.\n",
            "Body text two.\n",
            "References\n[1] A. Author. Journal 45, pages 1-4, 2016.\n",
            "[2] B. Author. In Proceedings, Part II. Springer, pp. 5-14.\n",
        ]
        assert linkrefs.detect_references(pages) == []

    def test_bibliography_ends_at_appendix(self):
        pages = [
            "Body text one.\n",
            "Body text two.\n",
            "References\n[1] A. Author. pages 1-4.\n",
            "Appendix A\nSee Section 3 for details.\n",
        ]
        refs = linkrefs.detect_references(pages)
        assert [(ref.kind, ref.text) for ref in refs] == [("section", "Section 3")]

    def test_bibliography_heading_in_first_half_is_ignored(self):
        pages = ["References\n", "See pages 1-4 for details.\n", "body\n", "body\n"]
        refs = linkrefs.detect_references(pages)
        assert [ref.kind for ref in refs] == ["page"]

    def test_skips_citation_bracket_components(self):
        text = "As shown in [2, Chapter 2] and [7, Section 4.2], it holds.\n"
        assert linkrefs.detect_references([text]) == []

    def test_skips_author_year_citation_components(self):
        text = (
            "See Etheridge (2000, Chapter 1) and Cloez and Thai (2016b, Section 3.1).\n"
        )
        assert linkrefs.detect_references([text]) == []

    def test_skips_citation_adjacent_to_reference(self):
        text = "[4] Section 2 proves it, and Chapter 3 in [18] covers the rest.\n"
        assert linkrefs.detect_references([text]) == []

    def test_keeps_internal_reference_in_parentheses(self):
        text = "The proof (see Section 3) is short.\n"
        refs = linkrefs.detect_references([text])
        assert [ref.text for ref in refs] == ["Section 3"]

    def test_skips_citation_split_across_lines(self):
        text = "as in [4,\nSection 4], which yields the bound.\n"
        assert linkrefs.detect_references([text]) == []

    def test_skips_bibliography_without_heading(self):
        pages = [
            "Body text one.\n",
            "Body text two.\n",
            "[1] A. Author. Journal 45, pages 1-4, 2016.\n"
            "[2] B. Author. pp. 5-14.\n"
            "[3] C. Author. pages 7-9.\n"
            "[4] D. Author. pages 11-12.\n",
        ]
        assert linkrefs.detect_references(pages) == []

    def test_bibliography_stops_when_entries_stop(self):
        pages = [
            "Body text one.\n",
            "Body text two.\n",
            "References\n[1] A. Author. pages 1-4.\n",
            "A Proofs\nSee Section 3 for details.\n",
        ]
        refs = linkrefs.detect_references(pages)
        assert [(ref.kind, ref.text) for ref in refs] == [("section", "Section 3")]

    def test_rejects_zero_padded_section_number(self):
        assert linkrefs.detect_references(["see section 02 for details\n"]) == []

    def test_rejects_proof_part_label(self):
        text = "Proof of Theorem 1.1, part 1. First we argue by concentration.\n"
        assert linkrefs.detect_references([text]) == []

    def test_rejects_page_grid_labels(self):
        text = "Figure 2: Page 1                        Page 2\n"
        assert linkrefs.detect_references([text]) == []


# ---------------------------------------------------------------------------
# Numbering keys
# ---------------------------------------------------------------------------


class TestNumberKeys:
    def test_title_keys(self):
        assert linkrefs._title_key("Chapter 3 Sorting") == (3,)
        assert linkrefs._title_key("2.1 Basics") == (2, 1)
        assert linkrefs._title_key("IV. Front Matter") == (4,)

    def test_letter_suffixed_label_is_not_a_number(self):
        assert linkrefs._title_key("2A Eigenvalues") is None

    def test_reference_keys(self):
        assert linkrefs._number_key("2.1") == (2, 1)
        assert linkrefs._number_key("iv") == (4,)
        assert linkrefs._number_key("x") == (10,)

    def test_letter_child_keys(self):
        assert linkrefs._number_key("C") == (100,)
        assert linkrefs._number_key("C.3") == (100, 3)
        assert linkrefs._title_key("C.3 Symmetric Noise") == (100, 3)
        assert linkrefs._title_key("C Proofs") == (100,)


# ---------------------------------------------------------------------------
# Page resolution
# ---------------------------------------------------------------------------


class TestResolvePages:
    def test_page_labels(self):
        context = _context(_labeled_pages(), labels={i: str(i) for i in range(1, 6)})
        link, reason = linkrefs._resolve_page(_reference("page 3", number="3"), context)
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 3
        assert link.resolution == "page-labels"

    def test_printed_number_segments(self):
        pages = ["header\n"] * 20
        for page in range(11, 21):
            pages[page - 1] = f"header\n{page - 10}\n"
        segments = [enrich.PageSegment(10, "arabic", 1, 10, 10, 11, 20)]
        context = _context(pages, segments=segments)
        link, reason = linkrefs._resolve_page(_reference("page 5", number="5"), context)
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 15
        assert link.resolution == "printed-numbers"

    def test_unmapped_page(self):
        context = _context(_labeled_pages(), labels={1: "i"})
        link, reason = linkrefs._resolve_page(
            _reference("page 99", number="99"), context
        )
        assert link is None
        assert reason == "unmapped-page"

    def test_unverified_page(self):
        pages = ["body only\n"] * 20
        segments = [enrich.PageSegment(10, "arabic", 1, 10, 10, 11, 20)]
        context = _context(pages, segments=segments)
        link, reason = linkrefs._resolve_page(_reference("page 5", number="5"), context)
        assert link is None
        assert reason == "unverified-page"

    def test_self_reference_dropped(self):
        context = _context(_labeled_pages(), labels={i: str(i) for i in range(1, 6)})
        reference = _reference("page 2", number="2", page=2)
        link, reason = linkrefs._resolve_page(reference, context)
        assert link is None
        assert reason == "self-reference"

    def test_page_labels_bypass_requires_verified_labels(self):
        context = _context(_labeled_pages(), labels={i: str(i) for i in range(1, 6)})
        context.labels_verified = False
        assert not linkrefs._page_confirms(3, "3", "page-labels", context)
        context.labels_verified = True
        assert linkrefs._page_confirms(3, "3", "page-labels", context)

    def test_shifted_identity_labels_are_not_trusted(self):
        pages = [f"body\n{max(1, page - 10)}\n" for page in range(1, 101)]
        context = _context(pages, labels={page: str(page) for page in range(1, 101)})
        assert not context.labels_verified
        link, reason = linkrefs._resolve_page(
            _reference("page 42", number="42"), context
        )
        assert link is None
        assert reason == "unverified-page"


# ---------------------------------------------------------------------------
# Section resolution
# ---------------------------------------------------------------------------


def _section_context(
    headings: list[linkrefs.HeadingRef],
    candidates: list[linkrefs.HeadingRef] | None = None,
) -> linkrefs.ResolveContext:
    pages = [
        "Chapter 3 Sorting\n",
        "2.1 Basics\n",
        "no heading here\n",
        "Chapter 3 Sorting\n",
    ]
    return _context(pages, headings=headings, candidates=candidates)


class TestResolveSections:
    def test_outline_heading(self):
        context = _section_context([linkrefs.HeadingRef("Chapter 3 Sorting", 1, (3,))])
        link, reason = linkrefs._resolve_section(
            _reference("chapter 3", kind="section", number="3", page=4), context
        )
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 1
        assert link.resolution == "outline"

    def test_section_number(self):
        context = _section_context([linkrefs.HeadingRef("2.1 Basics", 2, (2, 1))])
        link, reason = linkrefs._resolve_section(
            _reference("section 2.1", kind="section", number="2.1"), context
        )
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 2

    def test_candidate_fallback(self):
        context = _section_context(
            [],
            [linkrefs.HeadingRef("Chapter 3 Sorting", 1, (3,))],
        )
        link, reason = linkrefs._resolve_section(
            _reference("chapter 3", kind="section", number="3", page=4), context
        )
        assert reason == "resolved"
        assert link is not None
        assert link.resolution == "heading"

    def test_ambiguous_section(self):
        context = _section_context(
            [
                linkrefs.HeadingRef("Chapter 3 Sorting", 1, (3,)),
                linkrefs.HeadingRef("Chapter 3 Graphs", 4, (3,)),
            ]
        )
        link, reason = linkrefs._resolve_section(
            _reference("chapter 3", kind="section", number="3"), context
        )
        assert link is None
        assert reason == "ambiguous-section"

    def test_unmapped_section(self):
        context = _section_context([linkrefs.HeadingRef("Chapter 3 Sorting", 1, (3,))])
        link, reason = linkrefs._resolve_section(
            _reference("chapter 9", kind="section", number="9"), context
        )
        assert link is None
        assert reason == "unmapped-section"

    def test_unverified_section(self):
        context = _section_context([linkrefs.HeadingRef("Chapter 3 Sorting", 3, (3,))])
        link, reason = linkrefs._resolve_section(
            _reference("chapter 3", kind="section", number="3"), context
        )
        assert link is None
        assert reason == "unverified-section"

    def test_child_heading_does_not_satisfy_parent(self):
        pages = ["Intro\n", "C.3 Symmetric Noise Results\n"]
        context = _context(
            pages,
            headings=[linkrefs.HeadingRef("C.3 Symmetric Noise Results", 2, (100, 3))],
        )
        link, reason = linkrefs._resolve_section(
            _reference("appendix C", kind="section", number="C"), context
        )
        assert link is None
        assert reason == "unmapped-section"

    def test_child_number_does_not_satisfy_parent(self):
        pages = ["Intro\n", "3.2 Details\n"]
        context = _context(
            pages, headings=[linkrefs.HeadingRef("3.2 Details", 2, (3, 2))]
        )
        link, reason = linkrefs._resolve_section(
            _reference("section 3", kind="section", number="3"), context
        )
        assert link is None
        assert reason == "unmapped-section"

    def test_child_reference_resolves_to_child_heading(self):
        pages = ["Intro\n", "C.3 Symmetric Noise Results\n"]
        context = _context(
            pages,
            headings=[linkrefs.HeadingRef("C.3 Symmetric Noise Results", 2, (100, 3))],
        )
        link, reason = linkrefs._resolve_section(
            _reference("appendix C.3", kind="section", number="C.3"), context
        )
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 2


# ---------------------------------------------------------------------------
# Figure resolution
# ---------------------------------------------------------------------------


class TestResolveFigures:
    def _figure_context(self) -> linkrefs.ResolveContext:
        pages = [
            "Figure 5: A unique plot\n",
            "Figure 8.2: A plot\n",
            "Plate IV. An engraving\n",
            "Table 2 Results\n",
            "Figure 8.2: Another plot\n",
        ]
        return _context(pages)

    def test_figure_caption(self):
        context = self._figure_context()
        reference = _reference("fig. 5", kind="figure", number="5", page=5)
        link, reason = linkrefs._resolve_figure(reference, context)
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 1
        assert link.resolution == "caption"

    def test_plate_roman(self):
        context = self._figure_context()
        reference = _reference("plate IV", kind="figure", number="IV")
        reference.label = "plate"
        link, reason = linkrefs._resolve_figure(reference, context)
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 3

    def test_table_caption(self):
        context = self._figure_context()
        reference = _reference("table 2", kind="figure", number="2")
        reference.label = "table"
        link, reason = linkrefs._resolve_figure(reference, context)
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 4

    def test_caption_not_found(self):
        context = self._figure_context()
        link, reason = linkrefs._resolve_figure(
            _reference("fig. 9", kind="figure", number="9"), context
        )
        assert link is None
        assert reason == "caption-not-found"

    def test_ambiguous_caption(self):
        context = self._figure_context()
        link, reason = linkrefs._resolve_figure(
            _reference("fig. 8.2", kind="figure", number="8.2"), context
        )
        assert link is None
        assert reason == "ambiguous-caption"

    def test_dotted_list_of_figures_is_not_a_caption(self):
        assert linkrefs._parse_caption("Figure 7.1 ........ 42") is None

    def test_bare_label_is_not_a_caption(self):
        assert linkrefs._parse_caption("Figure 7.1") is None


# ---------------------------------------------------------------------------
# Aggregate resolution counts
# ---------------------------------------------------------------------------


class TestResolveReferences:
    def test_counts_every_drop(self):
        context = _context(_labeled_pages(), labels={i: str(i) for i in range(1, 6)})
        references = [
            _reference("page 2", number="2", page=1),
            _reference("page 99", number="99", page=1),
            _reference("page 1", number="1", page=1),
        ]
        links, dropped = linkrefs.resolve_references(references, context)
        assert len(links) == 1
        assert dropped["unmapped-page"] == 1
        assert dropped["self-reference"] == 1


# ---------------------------------------------------------------------------
# Positioning
# ---------------------------------------------------------------------------


class TestPositioning:
    def test_rect_covers_the_reference(self):
        spans = [_span(1, "See page 42 for details", left=50, width=200)]
        links = [
            linkrefs.Link(1, 3, "page", "page", "page 42", "42", None, "page-labels")
        ]
        positioned, dropped = linkrefs.position_links(links, spans)
        assert not dropped
        assert len(positioned) == 1
        rect = positioned[0].rect
        assert rect is not None
        x0, y0, x1, y1 = rect
        assert 50 <= x0 < x1 <= 250
        assert y0 < y1 <= 800

    def test_no_position_when_text_is_missing(self):
        spans = [_span(1, "nothing relevant here")]
        links = [
            linkrefs.Link(1, 3, "page", "page", "page 42", "42", None, "page-labels")
        ]
        positioned, dropped = linkrefs.position_links(links, spans)
        assert positioned == []
        assert dropped["no-position"] == 1

    def test_duplicate_rect_and_target_is_dropped(self):
        spans = [_span(1, "page 42 page 42", left=50, width=200)]
        links = [
            linkrefs.Link(1, 3, "page", "page", "page 42", "42", None, "page-labels"),
            linkrefs.Link(1, 3, "page", "page", "page 42", "42", None, "page-labels"),
        ]
        positioned, dropped = linkrefs.position_links(links, spans)
        assert len(positioned) == 1
        assert dropped["duplicate"] == 1

    def test_rect_skips_prefix_of_longer_number(self):
        text = "See Section 3.2 and Section 3 for details"
        spans = [_span(1, text, left=50, width=400)]
        links = [
            linkrefs.Link(1, 2, "section", "section", "Section 3", "3", None, "outline")
        ]
        positioned, dropped = linkrefs.position_links(links, spans)
        assert not dropped
        assert len(positioned) == 1
        rect = positioned[0].rect
        assert rect is not None
        assert rect[0] > 200

    def test_rect_rejects_prefix_of_roman_numeral(self):
        spans = [_span(1, "Table III is linked", left=50, width=200)]
        links = [
            linkrefs.Link(1, 2, "figure", "table", "Table I", "I", None, "caption")
        ]
        positioned, dropped = linkrefs.position_links(links, spans)
        assert positioned == []
        assert dropped["no-position"] == 1


# ---------------------------------------------------------------------------
# Annotation writing
# ---------------------------------------------------------------------------


def _annotation_pages(pdf_path: Path) -> list[list[Any]]:
    with pikepdf.open(pdf_path) as pdf:
        page_map = {page.obj.objgen: index for index, page in enumerate(pdf.pages)}
        result: list[list[Any]] = []
        for page in pdf.pages:
            annots = page.obj.get("/Annots")
            if annots is None:
                result.append([])
                continue
            result.append(
                [
                    page_map.get(annot["/Dest"][0].objgen)
                    for annot in annots
                    if str(annot.get("/Subtype", "")) == "/Link"
                ]
            )
        return result


class TestAnnotate:
    def test_adds_one_annotation_per_link(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf")
        links = [
            linkrefs.Link(
                1,
                3,
                "page",
                "page",
                "page 3",
                "3",
                None,
                "page-labels",
                (10, 10, 40, 20),
            ),
            linkrefs.Link(
                1,
                4,
                "section",
                "chapter",
                "chapter 2",
                "2",
                None,
                "outline",
                (10, 30, 60, 40),
            ),
        ]
        with pikepdf.open(source) as pdf:
            written = linkrefs.add_link_annotations(pdf, links)
            pdf.save(tmp_path / "out.pdf")
        assert written == 2
        targets = _annotation_pages(tmp_path / "out.pdf")
        assert targets[0] == [2, 3]

    def test_skips_existing_annotations(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf")
        link = linkrefs.Link(
            1, 3, "page", "page", "page 3", "3", None, "page-labels", (10, 10, 40, 20)
        )
        with pikepdf.open(source) as pdf:
            assert linkrefs.add_link_annotations(pdf, [link]) == 1
            assert linkrefs.add_link_annotations(pdf, [link]) == 0
            pdf.save(tmp_path / "out.pdf")
        assert _annotation_pages(tmp_path / "out.pdf")[0] == [2]

    def test_destination_uses_top_of_target_page(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf")
        link = linkrefs.Link(
            1, 2, "page", "page", "page 2", "2", None, "page-labels", (10, 10, 40, 20)
        )
        with pikepdf.open(source) as pdf:
            linkrefs.add_link_annotations(pdf, [link])
            pdf.save(tmp_path / "out.pdf")
        with pikepdf.open(tmp_path / "out.pdf") as pdf:
            annot = pdf.pages[0].obj["/Annots"][0]
            dest = annot["/Dest"]
            assert dest[1] == pikepdf.Name("/XYZ")
            assert float(dest[3]) == 792.0


# ---------------------------------------------------------------------------
# Rotation-aware geometry
# ---------------------------------------------------------------------------


class TestPageGeometry:
    def test_inherited_rotation_is_normalized(self, tmp_path: Path):
        source = _make_rotated_pdf(tmp_path / "book.pdf", [None], inherited=-90)
        with pikepdf.open(source) as pdf:
            geometry = linkrefs._page_geometry(pdf.pages[0].obj)
        assert geometry.rotate == 270

    def test_malformed_rotation_is_not_right_angled(self, tmp_path: Path):
        source = _make_rotated_pdf(tmp_path / "book.pdf", [45])
        with pikepdf.open(source) as pdf:
            geometry = linkrefs._page_geometry(pdf.pages[0].obj)
        assert geometry.rotate is None

    def test_cropbox_is_inherited(self, tmp_path: Path):
        source = _make_rotated_pdf(tmp_path / "book.pdf", [0], crop=[10, 20, 410, 620])
        with pikepdf.open(source) as pdf:
            geometry = linkrefs._page_geometry(pdf.pages[0].obj, "/CropBox")
        assert (geometry.left, geometry.bottom) == (10.0, 20.0)
        assert (geometry.right, geometry.top) == (410.0, 620.0)


class TestRectToUser:
    @pytest.mark.parametrize(
        ("rotate", "expected"),
        [
            (0, (100.0, 50.0, 200.0, 70.0)),
            (90, (542.0, 100.0, 562.0, 200.0)),
            (180, (412.0, 722.0, 512.0, 742.0)),
            (270, (50.0, 592.0, 70.0, 692.0)),
        ],
    )
    def test_quarter_turns(self, rotate: int, expected: tuple[float, ...]):
        geometry = linkrefs._PageGeometry(0, 0, 612, 792, rotate)
        rect = linkrefs._rect_to_user((100, 50, 200, 70), geometry, 1.0)
        assert rect == expected

    def test_scale_matches_pdftohtml_zoom(self):
        geometry = linkrefs._PageGeometry(0, 0, 612, 792, 0)
        rect = linkrefs._rect_to_user((150, 75, 300, 105), geometry, 1.5)
        assert rect == (100.0, 50.0, 200.0, 70.0)

    def test_positioning_applies_rotation_and_scale(self):
        spans = [
            _span(
                1,
                "page 42",
                top=125,
                left=150,
                width=100,
                size=10,
                page_height=1188,
            )
        ]
        links = [
            linkrefs.Link(1, 3, "page", "page", "page 42", "42", None, "page-labels")
        ]
        geometry = {1: linkrefs._PageGeometry(0, 0, 612, 792, 0)}
        positioned, dropped = linkrefs.position_links(links, spans, geometry)
        assert not dropped
        assert positioned[0].rect == (99.67, 701.67, 167.0, 709.0)

    def test_malformed_rotation_drops_the_link(self):
        spans = [_span(1, "page 42")]
        links = [
            linkrefs.Link(1, 3, "page", "page", "page 42", "42", None, "page-labels")
        ]
        geometry = {1: linkrefs._PageGeometry(0, 0, 612, 792, None)}
        positioned, dropped = linkrefs.position_links(links, spans, geometry)
        assert not positioned
        assert dropped["malformed-rotation"] == 1


class TestRotatedAnnotations:
    @pytest.mark.parametrize(
        ("rotate", "expected"),
        [
            (0, (0.0, 792.0)),
            (90, (0.0, 0.0)),
            (180, (612.0, 0.0)),
            (270, (612.0, 792.0)),
        ],
    )
    def test_destination_follows_rotation(
        self, tmp_path: Path, rotate: int, expected: tuple[float, float]
    ):
        source = _make_rotated_pdf(tmp_path / "book.pdf", [0, rotate])
        link = linkrefs.Link(
            1, 2, "page", "page", "page 2", "2", None, "page-labels", (10, 10, 40, 20)
        )
        with pikepdf.open(source) as pdf:
            assert linkrefs.add_link_annotations(pdf, [link]) == 1
            destination = pdf.pages[0].obj["/Annots"][0]["/Dest"]
            assert (float(destination[2]), float(destination[3])) == expected

    def test_inherited_rotation_on_the_target(self, tmp_path: Path):
        source = _make_rotated_pdf(tmp_path / "book.pdf", [0, None], inherited=90)
        link = linkrefs.Link(
            1, 2, "page", "page", "page 2", "2", None, "page-labels", (10, 10, 40, 20)
        )
        with pikepdf.open(source) as pdf:
            assert linkrefs.add_link_annotations(pdf, [link]) == 1
            destination = pdf.pages[0].obj["/Annots"][0]["/Dest"]
            assert (float(destination[2]), float(destination[3])) == (0.0, 0.0)

    def test_malformed_target_rotation_is_skipped(self, tmp_path: Path):
        source = _make_rotated_pdf(tmp_path / "book.pdf", [0, 45])
        link = linkrefs.Link(
            1, 2, "page", "page", "page 2", "2", None, "page-labels", (10, 10, 40, 20)
        )
        with pikepdf.open(source) as pdf:
            assert linkrefs.add_link_annotations(pdf, [link]) == 0

    def test_destination_respects_cropbox(self, tmp_path: Path):
        source = _make_rotated_pdf(
            tmp_path / "book.pdf", [0, 0], crop=[10, 20, 410, 620]
        )
        link = linkrefs.Link(
            1, 2, "page", "page", "page 2", "2", None, "page-labels", (10, 10, 40, 20)
        )
        with pikepdf.open(source) as pdf:
            assert linkrefs.add_link_annotations(pdf, [link]) == 1
            destination = pdf.pages[0].obj["/Annots"][0]["/Dest"]
            assert (float(destination[2]), float(destination[3])) == (10.0, 620.0)


# ---------------------------------------------------------------------------
# Precision-preserving confirmation
# ---------------------------------------------------------------------------


class TestSectionConfirmation:
    def test_number_assisted_confirmation(self):
        pages = ["intro\n", "3.2\nAlgorithms for Sorting\n"]
        context = _context(
            pages,
            headings=[linkrefs.HeadingRef("3.2 Sorting Algorithms", 2, (3, 2))],
        )
        reference = _reference("section 3.2", kind="section", number="3.2", page=1)
        link, reason = linkrefs._resolve_section(reference, context)
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 2

    def test_number_without_title_token_is_unverified(self):
        pages = ["intro\n", "3.2\nUnrelated words here\n"]
        context = _context(
            pages,
            headings=[linkrefs.HeadingRef("3.2 Sorting Algorithms", 2, (3, 2))],
        )
        reference = _reference("section 3.2", kind="section", number="3.2", page=1)
        link, reason = linkrefs._resolve_section(reference, context)
        assert link is None
        assert reason == "unverified-section"

    def test_number_must_start_a_line(self):
        pages = ["intro\n", "see 3.2\nAlgorithms for Sorting\n"]
        context = _context(
            pages,
            headings=[linkrefs.HeadingRef("3.2 Sorting Algorithms", 2, (3, 2))],
        )
        reference = _reference("section 3.2", kind="section", number="3.2", page=1)
        link, reason = linkrefs._resolve_section(reference, context)
        assert link is None
        assert reason == "unverified-section"

    def test_wrapped_hyphenated_title_confirms(self):
        pages = ["intro\n", "2.1 Basic Count-\ning\n"]
        context = _context(
            pages, headings=[linkrefs.HeadingRef("2.1 Basic Counting", 2, (2, 1))]
        )
        reference = _reference("section 2.1", kind="section", number="2.1", page=1)
        link, reason = linkrefs._resolve_section(reference, context)
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 2

    def test_ligature_and_typographic_punctuation_confirm(self):
        assert linkrefs._heading_confirms("Finance Markets", "ﬁnance – “Markets”")

    def test_number_notations_confirm(self):
        assert linkrefs._heading_confirms("Chapter 3", "CHAPTER III\n")
        assert linkrefs._heading_confirms("Chapter 3", "Chapter Three\n")
        assert linkrefs._heading_confirms("Part 4", "PART IV\n")


class TestChapterScopedCaptions:
    def _pages(self) -> list[str]:
        return [
            "Chapter 1\n",
            "Figure 1: First plot\n",
            "See figure 1.\n",
            "Chapter 2\n",
            "Figure 1: Second plot\n",
        ]

    def _reference(self) -> linkrefs.Reference:
        return _reference("fig. 1", kind="figure", number="1", page=3)

    def test_resolves_inside_its_chapter(self):
        context = _context(self._pages())
        context.chapter_starts = [1, 4]
        link, reason = linkrefs._resolve_figure(self._reference(), context)
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 2

    def test_outline_headings_supply_the_partition(self):
        context = _context(
            self._pages(),
            headings=[
                linkrefs.HeadingRef("Chapter 1", 1, (1,)),
                linkrefs.HeadingRef("Chapter 2", 4, (2,)),
            ],
        )
        link, reason = linkrefs._resolve_figure(self._reference(), context)
        assert reason == "resolved"
        assert link is not None
        assert link.target_page == 2

    def test_without_partition_stays_ambiguous(self):
        context = _context(self._pages())
        link, reason = linkrefs._resolve_figure(self._reference(), context)
        assert link is None
        assert reason == "ambiguous-caption"

    def test_two_captions_in_the_same_chapter_stay_ambiguous(self):
        pages = self._pages()
        pages.insert(2, "Figure 1: Duplicate plot\n")
        context = _context(pages)
        context.chapter_starts = [1, 10]
        link, reason = linkrefs._resolve_figure(self._reference(), context)
        assert link is None
        assert reason == "ambiguous-caption"

    def test_source_before_the_partition_stays_ambiguous(self):
        context = _context(self._pages())
        context.chapter_starts = [4, 10]
        link, reason = linkrefs._resolve_figure(self._reference(), context)
        assert link is None
        assert reason == "ambiguous-caption"


# ---------------------------------------------------------------------------
# End to end through the CLI
# ---------------------------------------------------------------------------


PAGE_TEXTS = [
    "See page 3 and chapter 2 for more.\n1\n",
    "Nothing to link here.\n2\n",
    "The target page body.\n3\n",
    "More body text.\n4\n",
    "Chapter 2 Sorting\n5\n",
]


def _patch_extraction(monkeypatch) -> None:
    monkeypatch.setattr(pipeline, "_require_tools", lambda: None)
    monkeypatch.setattr(
        enrich, "read_page_text", lambda path, *args, **kwargs: list(PAGE_TEXTS)
    )
    monkeypatch.setattr(
        enrich,
        "read_spans",
        lambda path, *args, **kwargs: [
            _span(index + 1, text) for index, text in enumerate(PAGE_TEXTS)
        ],
    )


class TestLinkRefsCLI:
    def test_writes_annotations(self, monkeypatch, tmp_path: Path):
        _patch_extraction(monkeypatch)
        source = _make_pdf(tmp_path / "book.pdf", pages=5, outline=[("2 Sorting", 5)])
        out = tmp_path / "linked.pdf"
        result = runner.invoke(app, ["link-refs", str(source), "-o", str(out)])
        assert result.exit_code == 0, result.output
        targets = _annotation_pages(out)
        assert targets[0] == [2, 4]

    def test_refuses_an_existing_output(self, monkeypatch, tmp_path: Path):
        _patch_extraction(monkeypatch)
        source = _make_pdf(tmp_path / "book.pdf", pages=5, outline=[("2 Sorting", 5)])
        out = tmp_path / "linked.pdf"
        out.write_bytes(b"existing")

        result = runner.invoke(app, ["link-refs", str(source), "-o", str(out)])

        assert result.exit_code == 1
        assert "already exists" in result.output
        assert "--overwrite" in result.output
        assert out.read_bytes() == b"existing"

    def test_overwrites_with_the_flag(self, monkeypatch, tmp_path: Path):
        _patch_extraction(monkeypatch)
        source = _make_pdf(tmp_path / "book.pdf", pages=5, outline=[("2 Sorting", 5)])
        out = tmp_path / "linked.pdf"
        out.write_bytes(b"existing")

        result = runner.invoke(
            app, ["link-refs", str(source), "-o", str(out), "--overwrite"]
        )

        assert result.exit_code == 0, result.output
        assert _annotation_pages(out)[0] == [2, 4]

    def test_dry_run_writes_nothing(self, monkeypatch, tmp_path: Path):
        _patch_extraction(monkeypatch)
        source = _make_pdf(tmp_path / "book.pdf", pages=5, outline=[("2 Sorting", 5)])
        before = source.read_bytes()
        result = runner.invoke(
            app, ["link-refs", str(source), "--dry-run", "--format", "text"]
        )
        assert result.exit_code == 0, result.output
        assert source.read_bytes() == before
        assert not list(tmp_path.glob("*.bak"))
        assert "Detected" in result.output

    def test_in_place_keeps_a_backup(self, monkeypatch, tmp_path: Path):
        _patch_extraction(monkeypatch)
        source = _make_pdf(tmp_path / "book.pdf", pages=5, outline=[("2 Sorting", 5)])
        result = runner.invoke(app, ["link-refs", str(source), "--in-place"])
        assert result.exit_code == 0, result.output
        assert (tmp_path / "book.pdf.bak").is_file()
        assert _annotation_pages(source)[0] == [2, 4]

    def test_signed_input_is_refused(self, monkeypatch, tmp_path: Path):
        _patch_extraction(monkeypatch)
        source = _make_signed_pdf(tmp_path / "signed.pdf")
        out = tmp_path / "linked.pdf"

        result = runner.invoke(
            app,
            ["--json-errors", "link-refs", str(source), "-o", str(out)],
        )

        assert result.exit_code == 1
        payload = _envelope(result.output)
        assert payload["error"]["code"] == "CALPDF-E007"
        assert payload["error"]["detail"]["reason"] == "signed"
        assert not out.exists()

    def test_signed_input_allowed_with_invalidation(self, monkeypatch, tmp_path: Path):
        _patch_extraction(monkeypatch)
        source = _make_signed_pdf(tmp_path / "signed.pdf")
        out = tmp_path / "linked.pdf"

        result = runner.invoke(
            app,
            [
                "link-refs",
                str(source),
                "-o",
                str(out),
                "--invalidate-signatures",
            ],
        )

        assert result.exit_code == 0, result.output
        assert out.is_file()

    def test_requires_a_destination(self, monkeypatch, tmp_path: Path):
        _patch_extraction(monkeypatch)
        source = _make_pdf(tmp_path / "book.pdf", pages=5)
        result = runner.invoke(app, ["link-refs", str(source)])
        assert result.exit_code == 1
        assert "destination" in result.output.lower()

    def test_json_report(self, monkeypatch, tmp_path: Path):
        _patch_extraction(monkeypatch)
        source = _make_pdf(tmp_path / "book.pdf", pages=5, outline=[("2 Sorting", 5)])
        out = tmp_path / "linked.pdf"
        result = runner.invoke(app, ["link-refs", str(source), "-o", str(out)])
        assert result.exit_code == 0, result.output
        report = json.loads(result.stdout)
        assert report["schema_version"] == 1
        assert report["stats"]["detected"] == 2
        assert report["stats"]["resolved"] == 2
        assert report["stats"]["written"] == 2
        assert [link["target"] for link in report["links"]] == [3, 5]

    def test_missing_tools_is_reported(self, monkeypatch, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", pages=5)
        monkeypatch.setattr(pipeline.shutil, "which", lambda name: None)
        result = runner.invoke(app, ["link-refs", str(source), "--dry-run"])
        assert result.exit_code == 1
        assert "not found on PATH" in result.output

    def test_flags_reach_the_planner(self, monkeypatch, sample_pdf: Path, tmp_path):
        calls: list[dict[str, Any]] = []

        def fake_plan_links(
            input_pdf,
            pages=30,
            max_links=500,
            use_cache=True,
            cache_dir=None,
        ):
            calls.append(
                {
                    "input_pdf": input_pdf,
                    "pages": pages,
                    "max_links": max_links,
                    "use_cache": use_cache,
                    "cache_dir": cache_dir,
                }
            )
            return (
                {
                    "file": str(input_pdf),
                    "pages": 3,
                    "toc_pages": [],
                    "page_mapping": {"source": "none", "segments": []},
                    "stats": {
                        "detected": 0,
                        "resolved": 0,
                        "dropped": 0,
                        "dropped_by_reason": {},
                        "written": 0,
                        "max_links": max_links,
                    },
                    "links": [],
                    "warnings": [],
                },
                [],
            )

        monkeypatch.setattr(pipeline, "plan_links", fake_plan_links)
        cache = tmp_path / "cache"

        result = runner.invoke(
            app,
            [
                "link-refs",
                str(sample_pdf),
                "--dry-run",
                "--max-links",
                "7",
                "--pages",
                "4",
                "--no-cache",
                "--cache-dir",
                str(cache),
            ],
        )

        assert result.exit_code == 0, result.output
        assert calls == [
            {
                "input_pdf": sample_pdf,
                "pages": 4,
                "max_links": 7,
                "use_cache": False,
                "cache_dir": cache,
            }
        ]

    def test_negative_max_links_is_rejected(self, sample_pdf: Path):
        result = runner.invoke(
            app, ["link-refs", str(sample_pdf), "--dry-run", "--max-links=-1"]
        )
        assert result.exit_code == 1
        assert "max-links" in result.output.lower()

    def test_zero_max_links_keeps_none(self, monkeypatch, tmp_path: Path):
        _patch_extraction(monkeypatch)
        source = _make_pdf(tmp_path / "book.pdf", pages=5, outline=[("2 Sorting", 5)])

        result = runner.invoke(
            app, ["link-refs", str(source), "--dry-run", "--max-links", "0"]
        )

        assert result.exit_code == 0, result.output
        report = json.loads(result.stdout)
        assert report["stats"]["max_links"] == 0
        assert report["stats"]["resolved"] == 0
        assert report["stats"]["dropped_by_reason"]["max-links"] == 2
        assert report["truncated"] is True
        assert report["links"] == []

    def test_non_positive_pages_is_rejected(self, sample_pdf: Path):
        result = runner.invoke(
            app, ["link-refs", str(sample_pdf), "--dry-run", "--pages", "0"]
        )
        assert result.exit_code == 1
        assert "pages" in result.output.lower()
