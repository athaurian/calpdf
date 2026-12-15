import json
import os
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pikepdf
import pytest
from typer.testing import CliRunner

from calpdf import confidence, enrich, pagemap, toc
from calpdf.cli import app
from calpdf.common import AppError
from calpdf.enrich import _shared, geometric, pipeline, reconcile, sources, subtree
from calpdf.toc import validate_toc

runner = CliRunner()

TOC_TEXT = """\
CONTENTS
Preface . . . . . . . . . . . . . . . viii
1 Fundamentals . . . . . . . . . . . 3
   1.1 Basic Programming Model      8
   1.2 Data Abstraction           64
2 Sorting . . . . . . . . . . . . 243
   2.1 Elementary Sorts          244
"""

PROSE_TEXT = """\
The quick brown fox jumps over the lazy dog.
It keeps running for several lines without any numbers.
Nothing on this page looks like a table of contents at all.
"""


def _span_xml(pages: list[str]) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<pdf2xml producer="poppler" version="test">\n'
        + "\n".join(pages)
        + "\n</pdf2xml>\n"
    )


def _page(number: int, body: str, height: int = 800) -> str:
    return (
        f'<page number="{number}" position="absolute" top="0" left="0" '
        f'height="{height}" width="600">\n{body}\n</page>'
    )


def _labels_pdf(tmp_path: Path) -> Path:
    path = tmp_path / "labels.pdf"
    pdf = pikepdf.Pdf.new()
    for _ in range(6):
        pdf.add_blank_page(page_size=(612, 792))
    numbers = pikepdf.Array(
        [
            0,
            pikepdf.Dictionary({"/S": pikepdf.Name("/r")}),
            2,
            pikepdf.Dictionary({"/S": pikepdf.Name("/D"), "/St": 1}),
        ]
    )
    pdf.Root["/PageLabels"] = pikepdf.Dictionary({"/Nums": numbers})
    pdf.save(path)
    pdf.close()
    return path


# ---------------------------------------------------------------------------
# ToC page detection
# ---------------------------------------------------------------------------


def test_score_toc_page_detects_entries():
    score = enrich.score_toc_page(TOC_TEXT)
    assert score["entries"] == 6
    assert score["density"] > 0.8
    assert enrich._toc_page_qualifies(score)


def test_score_toc_page_ignores_prose():
    score = enrich.score_toc_page(PROSE_TEXT)
    assert score["entries"] == 0
    assert not enrich._toc_page_qualifies(score)


def test_detect_toc_pages_picks_the_run():
    pages = [PROSE_TEXT, TOC_TEXT, TOC_TEXT, PROSE_TEXT]
    assert enrich.detect_toc_pages(pages) == [2, 3]


def test_detect_toc_pages_respects_window():
    pages = [PROSE_TEXT, PROSE_TEXT, PROSE_TEXT, TOC_TEXT]
    assert enrich.detect_toc_pages(pages, window=3) == []


def test_detect_toc_pages_accepts_unaligned_dense_page():
    text = "\n".join(f"Some section title here {index}" for index in range(1, 12))
    assert enrich.detect_toc_pages([text]) == [1]


def _toc_run() -> str:
    return (
        "CONTENTS\n"
        "Chapter One . . . . . . . 10\n"
        "Chapter Two . . . . . . . 20\n"
        "Chapter Three . . . . . . 30\n"
    )


def test_detect_toc_pages_includes_continuation():
    pages = [_toc_run(), _toc_run(), "Contents\nChapter Four . . . . 40\n", PROSE_TEXT]
    assert enrich.detect_toc_pages(pages) == [1, 2, 3]


def test_detect_toc_pages_skips_a_gap_before_continuation():
    pages = [_toc_run(), _toc_run(), PROSE_TEXT, "Contents\nChapter Four . . . 40\n"]
    assert enrich.detect_toc_pages(pages) == [1, 2, 4]


def test_detect_toc_pages_stops_at_prose():
    pages = [_toc_run(), _toc_run(), PROSE_TEXT, PROSE_TEXT]
    assert enrich.detect_toc_pages(pages) == [1, 2]


def test_detect_toc_pages_rejects_chapter_contents_list():
    chapter = (
        "CHAPTER CONTENTS\n"
        "1.1 Introduction 2\n"
        "1.2 Basics 5\n"
        "1.3 More 9\n"
        "1.4 Even More 12\n"
    )
    pages = [_toc_run(), _toc_run(), PROSE_TEXT, PROSE_TEXT, PROSE_TEXT, chapter]
    assert enrich.detect_toc_pages(pages) == [1, 2]


def _continuation_page(values: list[int], header: str = "") -> tuple[str, dict]:
    lines = [
        f"Chapter {index} . . . . {value}" for index, value in enumerate(values, 1)
    ]
    if header:
        lines.insert(0, header)
    text = "\n".join(lines)
    return text, enrich.score_toc_page(text)


def test_toc_continuation_allows_one_roman_to_arabic_reset():
    text, score = _continuation_page([1, 2, 3])
    continues, reset = enrich._toc_continuation(text, score, 6, last_token="vi")
    assert continues
    assert reset
    continues, reset = enrich._toc_continuation(
        text, score, 6, last_token="vi", reset_used=True
    )
    assert not continues
    assert reset


def test_toc_continuation_stops_when_numbers_drop():
    text, score = _continuation_page([1, 2, 3])
    continues, reset = enrich._toc_continuation(text, score, 20, last_token="20")
    assert not continues
    assert not reset


def test_toc_continuation_stops_on_index_multi_page_lists():
    text = "Alpha 12, 45\nBeta 3, 19\nGamma 8, 22, 31"
    score = enrich.score_toc_page(text)
    continues, _ = enrich._toc_continuation(text, score, 5)
    assert not continues


def test_toc_continuation_stops_on_alphabetical_index():
    text = "Apple 40\nBanana 30\nCherry 20\nDate 10"
    score = enrich.score_toc_page(text)
    assert score["increasing"] == 0.0
    continues, _ = enrich._toc_continuation(text, score, 50)
    assert not continues


def test_toc_continuation_stops_at_body_opener():
    text = "Index\nAlpha . . . 10\nBeta . . . 20\nGamma . . . 30"
    score = enrich.score_toc_page(text)
    continues, _ = enrich._toc_continuation(text, score, 5)
    assert not continues


def test_toc_continuation_keeps_bare_chapter_label():
    text = "Chapter 1\nThe Beginning . . . 10\nSecond Part . . . 20\nThird . . . 30"
    score = enrich.score_toc_page(text)
    continues, _ = enrich._toc_continuation(text, score, 5)
    assert continues


def test_toc_continuation_keeps_contents_running_header():
    text = "Contents\nChapter Four . . . 40"
    score = enrich.score_toc_page(text)
    continues, _ = enrich._toc_continuation(text, score, 30)
    assert continues


def test_detect_toc_pages_stops_at_index_continuation():
    index = "INDEX\nApple 40\nBanana 30\nCherry 20\nDate 10"
    pages = [_toc_run(), _toc_run(), index, PROSE_TEXT]
    assert enrich.detect_toc_pages(pages) == [1, 2]


# ---------------------------------------------------------------------------
# Geometric ToC detection
# ---------------------------------------------------------------------------


def _geom_line(
    text: str,
    left: float,
    right: float,
    top: float = 0.0,
    page: int = 1,
) -> enrich.Line:
    return enrich.Line(
        page=page,
        text=text,
        size=10.0,
        bold=False,
        top=top,
        page_height=800.0,
        left=left,
        right=right,
    )


def _word(page: int, text: str, left: float, top: float, width: float) -> enrich.Span:
    return enrich.Span(
        page=page,
        text=text,
        size=10.0,
        bold=False,
        top=top,
        left=left,
        width=width,
        page_height=800.0,
    )


def _number_lines(count: int, start: int = 1) -> list[enrich.Line]:
    return [
        _geom_line(f"Topic {index} {start + index}", 50, 300, top=100 + index * 20)
        for index in range(count)
    ]


def test_cluster_by_right_edge_separates_columns():
    groups = enrich._cluster_by_right_edge(
        [(1, 300.0), (2, 300.5), (3, 301.0), (4, 150.0), (5, 150.4)]
    )
    assert sorted(len(group) for group in groups) == [2, 3]


def test_sequence_stats_reports_monotonic_ratio():
    stats = enrich._sequence_stats([(1, 300.0), (3, 300.0), (2, 300.0), (9, 300.0)])
    assert stats == (4, 0.6666666666666666, 1, 9, 4)


def test_geometric_page_signal_accepts_monotonic_margin_numbers():
    signal = enrich._geometric_page_signal(_number_lines(6))
    assert signal is not None
    assert signal.column == pytest.approx(300.0)
    assert signal.ratio == 1.0
    assert signal.first == 1
    assert signal.last == 6


def test_geometric_page_signal_rejects_scattered_numbers():
    lines = [
        _geom_line("one 5", 40, 120, top=100),
        _geom_line("two 2", 40, 200, top=120),
        _geom_line("three 9", 40, 130, top=140),
        _geom_line("four 1", 40, 180, top=160),
    ]
    assert enrich._geometric_page_signal(lines) is None


def test_geometric_page_signal_rejects_illustration_list():
    lines = [_geom_line("LIST OF ILLUSTRATIONS", 50, 200, top=80), *_number_lines(6)]
    assert enrich._geometric_page_signal(lines) is None


def test_non_toc_list_header_names_lists():
    assert enrich._non_toc_list_header("LIST OF ILLUSTRATIONS.") == "illustration"
    assert enrich._non_toc_list_header("INDEX.") == "index"
    assert enrich._non_toc_list_header("Table of Contents") is None
    assert enrich._non_toc_list_header("CONTENTS") is None


def test_toc_page_qualifies_rejects_list_header():
    text = "LIST OF PLATES\n" + "\n".join(
        f"Plate {index} . . . . . . {index * 10}" for index in range(1, 8)
    )
    score = enrich.score_toc_page(text)
    assert score["list_header"] == "plate"
    assert enrich._toc_page_qualifies(score)
    assert not enrich._toc_page_qualifies(score, reject_lists=True)


def test_fuzzy_contents_header_tolerates_ocr_and_spacing():
    assert enrich._fuzzy_contents_header("C O N T E N T S")
    assert enrich._fuzzy_contents_header("COKTENTS")
    assert enrich._fuzzy_contents_header("CONTENTS OF VOLUME IV")
    assert not enrich._fuzzy_contents_header("CHAPTER ONE")


def test_geometric_page_entries_groups_wrapped_lines():
    lines = [
        _geom_line("Chapter One", 50, 120, top=100),
        _geom_line("and Some More", 70, 160, top=112),
        _geom_line("3", 294, 300, top=124),
        _geom_line("Chapter Two", 50, 130, top=140),
        _geom_line("5", 294, 300, top=152),
    ]
    entries = enrich._geometric_page_entries(lines, 300)
    assert [(entry.title, entry.printed) for entry in entries] == [
        ("Chapter One and Some More", "3"),
        ("Chapter Two", "5"),
    ]


def test_geometric_page_entries_skips_description_after_entry():
    lines = [
        _geom_line("CHAPTER PAGE", 19, 242, top=50),
        _geom_line("XXXVIII. OUR CATHOLIC PALLADIUM . 212", 19, 242, top=60),
        _geom_line("The Catholic School, the Hope of", 80, 225, top=74),
        _geom_line("Christianity", 90, 134, top=82),
        _geom_line("XXXIX. HOME AND PARENTHOOD . . 217", 27, 243, top=102),
    ]
    entries = enrich._geometric_page_entries(lines, 242)
    assert [(entry.title, entry.printed) for entry in entries] == [
        ("XXXVIII. OUR CATHOLIC PALLADIUM", "212"),
        ("XXXIX. HOME AND PARENTHOOD", "217"),
    ]


def test_geometric_page_entries_breaks_on_large_gap():
    lines = [
        _geom_line("Chapter One", 50, 120, top=100),
        _geom_line("continued", 70, 160, top=112),
        _geom_line("Chapter Two", 50, 130, top=200),
        _geom_line("5", 294, 300, top=212),
    ]
    entries = enrich._geometric_page_entries(lines, 300)
    assert [(entry.title, entry.printed) for entry in entries] == [("Chapter Two", "5")]


def _toc_spans(page: int, values: list[int], top_start: int = 100) -> list[enrich.Span]:
    spans: list[enrich.Span] = []
    for index, value in enumerate(values):
        top = top_start + index * 20
        spans.append(_word(page, f"Topic{index}", 50, top, 40))
        spans.append(_word(page, str(value), 290, top, 10))
    return spans


def test_detect_geometric_toc_continues_monotonic_pages():
    spans = [
        _word(1, "CONTENTS", 50, 60, 60),
        *_toc_spans(1, [5, 10, 15, 20, 25]),
        *_toc_spans(2, [30, 35, 40, 45, 50], top_start=80),
    ]
    pages, entries, columns = enrich._detect_geometric_toc(
        spans, window=5, total_pages=100
    )
    assert pages == [1, 2]
    assert len(entries) == 10
    assert columns[1] == pytest.approx(300.0)


def test_detect_geometric_toc_extends_onto_weak_page():
    spans = [
        *_toc_spans(1, [5, 10, 15, 20, 25]),
        *_toc_spans(2, [30, 35, 40], top_start=80),
    ]
    pages, entries, _ = enrich._detect_geometric_toc(spans, window=5, total_pages=100)
    assert pages == [1, 2]
    assert len(entries) == 8


def test_detect_geometric_toc_stops_when_sequence_restarts():
    spans = [
        *_toc_spans(1, [20, 25, 30, 35, 40]),
        *_toc_spans(2, [3, 6, 9, 12, 15]),
    ]
    pages, _, _ = enrich._detect_geometric_toc(spans, window=5, total_pages=100)
    assert pages == [1]


def test_detect_geometric_toc_rejects_non_toc_list():
    spans = [
        _word(1, "LIST", 50, 60, 30),
        _word(1, "OF", 85, 60, 15),
        _word(1, "PLATES", 105, 60, 50),
        *_toc_spans(1, [1, 2, 3, 4, 5], top_start=100),
    ]
    pages, entries, _ = enrich._detect_geometric_toc(spans, window=5, total_pages=100)
    assert pages == []
    assert entries == []


def _two_column_spans(page: int = 1, rows: int = 5) -> list[enrich.Span]:
    spans: list[enrich.Span] = []
    for index in range(rows):
        top = 100 + index * 20
        spans.append(_word(page, f"Left{index}", 50, top, 70))
        spans.append(_word(page, str(10 + index), 290, top, 16))
        spans.append(_word(page, f"Right{index}", 520, top + 6, 80))
        spans.append(_word(page, str(50 + index), 700, top + 6, 16))
    return spans


def test_split_two_column_page_detects_river():
    split = enrich._split_two_column_page(_two_column_spans())
    assert split is not None
    assert 306 < split.x < 520


def test_split_two_column_page_rejects_number_only_right_half():
    spans: list[enrich.Span] = []
    for index in range(6):
        top = 100 + index * 20
        spans.append(_word(1, f"Topic{index}", 50, top, 120))
        spans.append(_word(1, str(index + 1), 700, top, 16))
    assert enrich._split_two_column_page(spans) is None


def test_column_page_streams_reads_left_column_first():
    spans = _two_column_spans()
    splits = enrich._column_splits(spans, [1])
    page_text = "\n".join(line.text for line in enrich._merge_geometric_lines(spans)[1])
    streams = enrich._column_page_streams([page_text], splits)
    assert streams[1][0].splitlines()[0] == "Left0 10"
    assert streams[1][1].splitlines()[0] == "Right0 50"
    assert streams[1][0].splitlines()[-1] == "Left4 14"


def test_column_page_streams_keeps_page_when_spans_lose_words():
    spans = _two_column_spans()
    splits = enrich._column_splits(spans, [1])
    page_text = "Left0 10\n" + "missing line of prose\n" * 20
    assert enrich._column_page_streams([page_text], splits) == {}


def test_lis_indices_masks_one_outlier():
    assert enrich._lis_indices([8, 12, 15, 72, 18, 21]) == [0, 1, 2, 4, 5]


def test_lis_indices_allows_one_reset():
    kinds = ["roman", "roman", "arabic", "arabic", "arabic"]
    assert enrich._lis_indices([4, 5, 1, 2, 3], kinds) == [0, 1, 2, 3, 4]
    assert enrich._lis_indices([8, 12, 15, 72, 18, 21]) == [0, 1, 2, 4, 5]


def test_lis_coverage_counts_the_kept_subsequence():
    assert enrich._lis_coverage([1, 2, 3, 4, 5]) == (5, 1.0)
    length, coverage = enrich._lis_coverage([1, 2, 3, 100, 101, 102, 4, 5])
    assert length == 6
    assert coverage == pytest.approx(0.75)


def test_lis_coverage_rejects_what_adjacent_ratio_accepts():
    values = [1, 2, 3, 100, 101, 102, 4, 5]
    _, ratio, _, _, _ = enrich._sequence_stats([(value, 300.0) for value in values])
    assert ratio >= 0.85
    _, coverage = enrich._lis_coverage(values)
    assert coverage < 0.85


def test_geometric_page_entries_masks_number_outlier():
    values = [10, 20, 30, 90, 50, 60]
    lines = [
        _geom_line(f"Topic {index} {value}", 50, 300, top=100 + index * 20)
        for index, value in enumerate(values)
    ]
    entries = enrich._geometric_page_entries(lines, 300)
    assert [entry.printed for entry in entries] == ["10", "20", "30", "50", "60"]


def test_geometric_page_signal_accepts_single_outlier():
    lines = _number_lines(8)
    lines[3] = _geom_line("Topic 3 99", 50, 300, top=160)
    signal = enrich._geometric_page_signal(lines)
    assert signal is not None
    assert signal.lis == 7
    assert signal.coverage == pytest.approx(7 / 8)


def test_parse_bbox_xml_reads_word_boxes():
    xml = (
        '<html><body><doc><page width="600" height="800">'
        '<word xMin="10" yMin="20" xMax="40" yMax="32">Hello</word>'
        '<word xMin="45" yMin="20" xMax="70" yMax="32">there</word>'
        "</page></doc></body></html>"
    )
    spans = enrich.parse_bbox_xml(xml)
    assert [(span.text, span.left, span.top, span.width) for span in spans] == [
        ("Hello", 10.0, 20.0, 30.0),
        ("there", 45.0, 20.0, 25.0),
    ]
    assert spans[0].page == 1
    assert spans[0].page_height == 800.0


# ---------------------------------------------------------------------------
# Entry parsing
# ---------------------------------------------------------------------------


def test_parse_toc_entries_multiline_and_number_on_own_line():
    text = (
        "CONTENTS\n"
        "Chapter 1\n"
        "Introduction to Algorithms\n"
        "1\n"
        "   1.1 Getting Started\n"
        "   5\n"
    )
    entries = enrich.parse_toc_entries([text], [1])
    assert [(entry.title, entry.printed, entry.level) for entry in entries] == [
        ("Chapter 1 Introduction to Algorithms", "1", 1),
        ("1.1 Getting Started", "5", 2),
    ]


def test_parse_toc_entries_uses_indentation_levels():
    text = (
        "Introductory Material        1\n"
        "   Linear Systems            5\n"
        "      Matrix Methods         9\n"
    )
    entries = enrich.parse_toc_entries([text], [1])
    assert [entry.level for entry in entries] == [1, 2, 3]
    assert [entry.title for entry in entries] == [
        "Introductory Material",
        "Linear Systems",
        "Matrix Methods",
    ]


def test_parse_toc_entries_parses_column_streams_separately():
    streams = {1: ["Alpha One 3\nBeta Two 5", "Gamma Three 7\nDelta Four 9"]}
    entries = enrich.parse_toc_entries(
        ["interleaved text\n"], [1], page_streams=streams
    )
    assert [(entry.title, entry.printed) for entry in entries] == [
        ("Alpha One", "3"),
        ("Beta Two", "5"),
        ("Gamma Three", "7"),
        ("Delta Four", "9"),
    ]


def test_parse_toc_entries_carries_unfinished_title_across_pages():
    entries = enrich.parse_toc_entries(["Chapter One\n", "3\n"], [1, 2])
    assert [(entry.title, entry.printed) for entry in entries] == [("Chapter One", "3")]


def test_split_entry_line_rejects_roman_looking_words():
    assert enrich._split_entry_line("Some Mix") is None
    assert enrich._split_entry_line("Some Civil") is None
    assert enrich._split_entry_line("Some xii") is not None
    assert enrich._split_entry_line("Some XII") is not None


def test_split_entry_line_parses_page_range_forms():
    for line in (
        "Chapter One .... 1-33",
        "Chapter One .... 1–33",
        "Chapter One .... 1 - 33",
    ):
        split = enrich._split_entry_line(line)
        assert split is not None
        assert split[0] == "Chapter One"
        assert split[1] == "1"
        assert split[4] == "33"


def test_split_entry_line_parses_roman_page_range():
    split = enrich._split_entry_line("Preface .... iv-viii")
    assert split is not None
    assert split[1] == "iv"
    assert split[4] == "viii"


def test_split_entry_line_keeps_single_page_behavior():
    split = enrich._split_entry_line("Some title 12")
    assert split is not None
    assert split[1] == "12"
    assert split[4] is None


def test_split_entry_line_rejects_bad_ranges():
    assert enrich._split_entry_line("Some title 33-1") is None
    assert enrich._split_entry_line("Some title 4-I") is None
    assert enrich._split_entry_line("The Great War 1914-1918") is None
    assert enrich._split_entry_line("A 1-33") is None
    assert (
        enrich._split_entry_line(
            "UNIT 1 Music Fundamentals UNIT 6 Eighth Rest .... 64-73"
        )
        is None
    )


def test_standalone_range_forms():
    assert enrich._standalone_range("1-33") == ("1", "33")
    assert enrich._standalone_range(". 1–33 .") == ("1", "33")
    assert enrich._standalone_range("iv - viii") == ("iv", "viii")
    assert enrich._standalone_range("Beetles 92-94") is None
    assert enrich._standalone_range("33-1") is None
    assert enrich._standalone_range("1914-1918") is None


def test_parse_toc_entries_records_trailing_ranges():
    text = "CONTENTS\nChapter One . . . 1-33\nChapter Two . . . 34-73\n"
    entries = enrich.parse_toc_entries([text], [1], allow_ranges=True)
    assert [(entry.title, entry.printed, entry.printed_end) for entry in entries] == [
        ("Chapter One", "1", "33"),
        ("Chapter Two", "34", "73"),
    ]


def test_parse_toc_entries_attaches_standalone_range():
    text = "CHAPTER I.\nEARLY YEARS.\n1-33\n"
    entries = enrich.parse_toc_entries([text], [1], allow_ranges=True)
    assert entries[0].title == "CHAPTER I. EARLY YEARS"
    assert (entries[0].printed, entries[0].printed_end) == ("1", "33")


def test_parse_toc_entries_ignores_ranges_by_default():
    text = "CONTENTS\nChapter One . . . 1-33\n"
    entries = enrich.parse_toc_entries([text], [1])
    assert all(entry.printed_end is None for entry in entries)


def test_parse_toc_entries_skips_running_headers():
    text = "Contents xi\nxii Contents\n1 Fundamentals 3\n"
    entries = enrich.parse_toc_entries([text], [1])
    assert [entry.title for entry in entries] == ["1 Fundamentals"]


def test_parse_toc_entries_keeps_structural_labels_as_title_fragments():
    text = "Chapter 1\nBasic Ideas\n7\n"
    entries = enrich.parse_toc_entries([text], [1])
    assert entries[0].title == "Chapter 1 Basic Ideas"
    assert entries[0].printed == "7"


def test_assign_levels_trusts_consistent_prefixes():
    entries = [
        enrich.TocEntry("1 Introduction", "1", 1, 0),
        enrich.TocEntry("1.1 Basics", "2", 1, 4),
        enrich.TocEntry("1.2 More", "5", 1, 4),
        enrich.TocEntry("2 Next", "9", 1, 0),
    ]
    result = enrich._assign_levels(entries)
    assert [entry.level for entry in result] == [1, 2, 2, 1]
    assert all(entry.level_source == "prefix" for entry in result)


def test_assign_levels_ignores_inconsistent_prefixes():
    entries = [
        enrich.TocEntry("10.4 Markov Chains", "5", 1, 0),
        enrich.TocEntry("10.5 Graph Theory", "9", 1, 0),
        enrich.TocEntry("10.6 Games", "12", 1, 0),
    ]
    result = enrich._assign_levels(entries)
    assert [entry.level for entry in result] == [1, 1, 1]
    assert all(entry.level_source == "indent" for entry in result)


def test_assign_levels_recognizes_letter_spaced_chapter():
    result = enrich._assign_levels(
        [enrich.TocEntry("C HA PT E R 1 Systems", "1", 1, 0)]
    )
    assert result[0].level == 1
    assert result[0].level_source == "prefix"


# ---------------------------------------------------------------------------
# Page mapping
# ---------------------------------------------------------------------------


def test_page_label_map_reads_page_labels(tmp_path: Path):
    path = _labels_pdf(tmp_path)
    with pikepdf.open(path) as pdf:
        labels = enrich.page_label_map(pdf)
    assert labels[1] == "i"
    assert labels[2] == "ii"
    assert labels[3] == "1"
    assert labels[6] == "4"


def test_infer_segments_from_repeating_headers():
    pages = [""] * 20
    for page in range(11, 21):
        pages[page - 1] = f"Header text\n\n{page - 10}\n"
    segments = enrich.infer_segments(pages, total_pages=20)
    assert len(segments) == 1
    assert segments[0].offset == 10
    assert segments[0].first == 1
    assert segments[0].last == 10
    assert segments[0].pages == 10


def test_infer_segments_splits_per_chapter():
    pages = [""] * 20
    for page in range(11, 16):
        pages[page - 1] = f"{page - 10}\n"
    for page in range(16, 21):
        pages[page - 1] = f"{page - 15}\n"
    segments = enrich.infer_segments(pages, total_pages=20)
    assert sorted(segment.offset for segment in segments) == [10, 15]


def test_infer_segments_bridges_missing_page_numbers():
    pages = [""] * 30
    for page in range(11, 31):
        if page in (21, 22):
            continue
        pages[page - 1] = f"Header text\n\n{page - 10}\n"
    segments = enrich.infer_segments(pages, total_pages=30)
    assert len(segments) == 1
    assert segments[0].offset == 10
    assert segments[0].pages == 18


def test_infer_segments_drops_an_overlapping_spurious_offset():
    pages = [""] * 250
    for page in range(11, 211):
        value = page - 10
        if 50 <= page <= 52:
            pages[page - 1] = f"{value}\n{page}\n"
        else:
            pages[page - 1] = f"{value}\n"
    segments = enrich.infer_segments(pages, total_pages=250)
    assert [segment.offset for segment in segments] == [10]


def test_infer_segments_allows_one_roman_to_arabic_transition():
    roman = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"]
    pages = [f"{token}\n" for token in roman] + [
        f"{page - 10}\n" for page in range(11, 21)
    ]
    segments = enrich.infer_segments(pages, total_pages=20)
    assert [segment.kind for segment in segments] == ["roman", "arabic"]
    assert [segment.offset for segment in segments] == [0, 10]


def test_map_printed_page_prefers_labels():
    labels = {1: "i", 2: "ii", 3: "1", 4: "2"}
    segments = [enrich.PageSegment(10, "arabic", 1, 10, 10, 11, 20)]
    assert enrich.map_printed_page("1", labels, segments) == (3, "page-labels")
    assert enrich.map_printed_page("2", labels, segments) == (4, "page-labels")


def test_map_printed_page_uses_segments():
    segments = [enrich.PageSegment(10, "arabic", 1, 10, 10, 11, 20)]
    assert enrich.map_printed_page("5", {}, segments) == (15, "printed-numbers")


def test_map_printed_page_unknown():
    assert enrich.map_printed_page("5", {}, []) == (None, "none")


def test_map_printed_page_label_index_matches_direct():
    labels = {1: "i", 2: "ii", 3: "1", 4: "2", 5: "2", 6: "appendix 7"}
    index = enrich._build_label_index(labels)
    for printed in ("i", "ii", "1", "2", "7", "x", ""):
        assert enrich.map_printed_page(printed, labels, []) == enrich.map_printed_page(
            printed, labels, [], index
        )


def _margin_pages(total: int, offset: int = 0) -> list[str]:
    return [f"body text\n{max(1, page - offset)}\n" for page in range(1, total + 1)]


def test_page_labels_verified_accepts_matching_identity_map():
    labels = {page: str(page) for page in range(1, 101)}
    assert enrich.page_labels_verified(labels, _margin_pages(100), 100)


def test_page_labels_verified_rejects_shifted_identity_map():
    labels = {page: str(page) for page in range(1, 101)}
    assert not enrich.page_labels_verified(labels, _margin_pages(100, 10), 100)


def test_page_labels_verified_accepts_non_identity_map():
    labels = {page: str(page + 10) for page in range(1, 101)}
    assert enrich.page_labels_verified(labels, _margin_pages(100, -10), 100)


def test_page_labels_verified_trusts_labels_without_margin_evidence():
    labels = {page: str(page) for page in range(1, 101)}
    assert enrich.page_labels_verified(labels, ["body only\n"] * 100, 100)


# ---------------------------------------------------------------------------
# Heading candidates
# ---------------------------------------------------------------------------


def test_read_page_text_decodes_non_utf8(monkeypatch, sample_pdf_with_toc: Path):
    def fake_run(cmd, **kwargs):
        return SimpleNamespace(returncode=0, stdout=b"one\xad\ftwo\f", stderr=b"")

    monkeypatch.setattr(enrich.subprocess, "run", fake_run)
    pages = enrich.read_page_text(sample_pdf_with_toc)
    assert pages[0].startswith("one")
    assert pages[1] == "two"
    assert pages[2:] == ["", "", ""]


def test_parse_span_xml_tolerates_crossing_tags():
    xml = _span_xml(
        [
            _page(
                1,
                '<fontspec id="0" size="12" family="Body"/>'
                '<text top="10" left="5" width="50" font="0">'
                "Hello <b>world</i></text>",
            )
        ]
    )
    spans = enrich.parse_span_xml(xml)
    assert len(spans) == 1
    assert spans[0].text == "Hello world"


def test_parse_span_xml_resolves_fonts_across_pages():
    xml = _span_xml(
        [
            _page(1, '<fontspec id="0" size="10" family="Body"/>'),
            _page(2, '<text top="10" left="5" width="50" font="0">Hello</text>'),
        ]
    )
    spans = enrich.parse_span_xml(xml)
    assert len(spans) == 1
    assert spans[0].size == 10
    assert spans[0].page == 2


def test_heading_candidates_ranks_sizes():
    body = "\n".join(
        f'<text top="{200 + index * 12}" left="10" width="100" font="0">'
        f"body line number {index}</text>"
        for index in range(20)
    )
    xml = _span_xml(
        [
            _page(
                1,
                '<fontspec id="0" size="10" family="Body"/>'
                '<fontspec id="1" size="20" family="Body"/>'
                '<fontspec id="2" size="14" family="Body"/>'
                '<text top="50" left="10" width="100" font="1">Chapter 1</text>'
                '<text top="80" left="10" width="100" font="2">1.1 Basics</text>'
                + body,
            )
        ]
    )
    spans = enrich.parse_span_xml(xml)
    headings = enrich.heading_candidates(spans, set(), max_depth=3)
    by_title = {heading.title: heading for heading in headings}
    assert by_title["Chapter 1"].level == 1
    assert by_title["1.1 Basics"].level == 2
    assert "body line number 3" not in by_title


def test_heading_candidates_skips_toc_pages():
    xml = _span_xml(
        [
            _page(
                1,
                '<fontspec id="0" size="10" family="Body"/>'
                '<fontspec id="1" size="20" family="Body"/>'
                '<text top="50" left="10" width="100" font="1">Big Title</text>'
                '<text top="100" left="10" width="100" font="0">body text</text>',
            )
        ]
    )
    spans = enrich.parse_span_xml(xml)
    assert enrich.heading_candidates(spans, {1}) == []


def test_heading_candidates_skips_repeated_margins():
    pages = []
    for number in range(1, 5):
        pages.append(
            _page(
                number,
                '<fontspec id="0" size="10" family="Body"/>'
                '<fontspec id="1" size="18" family="Body"/>'
                '<text top="5" left="10" width="100" font="1">Running Header</text>'
                '<text top="400" left="10" width="100" font="0">body text</text>',
            )
        )
    spans = enrich.parse_span_xml(_span_xml(pages))
    headings = enrich.heading_candidates(spans, set())
    assert all(heading.title != "Running Header" for heading in headings)


# ---------------------------------------------------------------------------
# Text heading fallback
# ---------------------------------------------------------------------------


def _ocr_spans(count: int = 40) -> list[enrich.Span]:
    """Word spans shaped like an OCR text layer: many sizes, jitter per line."""
    return [
        enrich.Span(
            page=index // 20 + 1,
            text=f"word {index}",
            size=float(5 + index),
            bold=False,
            top=float((index // 4) * 12),
            left=float((index % 4) * 100),
            width=100.0,
            page_height=800.0,
        )
        for index in range(count)
    ]


def test_spans_degenerate_flags_ocr_typography():
    assert enrich._spans_degenerate(_ocr_spans())


def test_spans_degenerate_flags_missing_spans():
    assert enrich._spans_degenerate([])


def test_spans_degenerate_rejects_normal_typography():
    spans = [
        enrich.Span(1, "body", 10.0, False, 100.0, 0.0, 100.0, 800.0),
        enrich.Span(1, "Heading", 20.0, True, 10.0, 0.0, 100.0, 800.0),
    ]
    spans.extend(
        enrich.Span(2, f"line {index}", 10.0, False, 100.0 + index, 0.0, 100.0, 800.0)
        for index in range(50)
    )
    assert not enrich._spans_degenerate(spans)


def _normal_spans(pages: int = 40) -> list[enrich.Span]:
    spans = []
    for page in range(1, pages + 1):
        for line in range(8):
            top = 100.0 + line * 14
            spans.append(enrich.Span(page, "word", 10.0, False, top, 0.0, 300.0, 800.0))
            spans.append(
                enrich.Span(page, "word", 10.0, False, top, 310.0, 300.0, 800.0)
            )
            spans.append(
                enrich.Span(page, "word", 10.0, False, top, 620.0, 200.0, 800.0)
            )
    return spans


def test_spans_degenerate_single_bold_span_is_not_enough():
    spans = _normal_spans()
    spans[100].bold = True
    assert not enrich._spans_degenerate(spans)


def test_spans_degenerate_bold_on_cover_does_not_count():
    spans = _ocr_spans(400)
    for span in spans:
        if span.page == 1:
            span.bold = True
    assert enrich._spans_degenerate(spans)


def test_spans_degenerate_bold_spread_marks_born_digital():
    spans = _ocr_spans(400)
    for page in (3, 5, 7):
        for span in spans:
            if span.page == page:
                span.bold = True
    assert not enrich._spans_degenerate(spans)


def test_spans_degenerate_is_scale_invariant():
    short = _ocr_spans(400)
    long = _ocr_spans(4000)
    assert enrich._spans_degenerate(short)
    assert enrich._spans_degenerate(long)


def test_spans_degenerate_requires_both_diffuse_sizes_and_jitter():
    concentrated = [
        enrich.Span(
            page=index // 20 + 1,
            text="word",
            size=10.0 if index % 4 else 12.0,
            bold=False,
            top=float((index // 4) * 12),
            left=float((index % 4) * 100),
            width=100.0,
            page_height=800.0,
        )
        for index in range(400)
    ]
    # Jittery lines but > 80% of spans in two sizes.
    assert not enrich._spans_degenerate(concentrated)
    # Diffuse sizes but no intra-line jitter.
    flat = [
        enrich.Span(
            page=index // 20 + 1,
            text="word",
            size=float(5 + index),
            bold=False,
            top=float(index * 12),
            left=0.0,
            width=100.0,
            page_height=800.0,
        )
        for index in range(400)
    ]
    assert not enrich._spans_degenerate(flat)


def test_text_heading_candidates_finds_chapter_and_joins_lines():
    pages = [
        "CHAPTER I.\nEARLY YEARS.\n\nbody text starts here\n",
        "body text continues\n",
        "CHAPTER II.\nTHE NEXT PART.\n\nmore body\n",
    ]
    headings = enrich.text_heading_candidates(pages, set())
    assert [(heading.page, heading.title, heading.level) for heading in headings] == [
        (1, "CHAPTER I. EARLY YEARS.", 1),
        (3, "CHAPTER II. THE NEXT PART.", 1),
    ]


def test_text_heading_candidates_joins_across_a_blank_line():
    pages = ["CHAPTER I.\n\nEARLY YEARS.\n\nbody\n"]
    headings = enrich.text_heading_candidates(pages, set())
    assert headings[0].title == "CHAPTER I. EARLY YEARS."


def test_text_heading_candidates_stops_joining_at_a_standalone_page_number():
    pages = ["CHAPTER I.\n42\nEARLY YEARS.\n\nbody\n"]
    headings = enrich.text_heading_candidates(pages, set())
    assert [heading.title for heading in headings] == ["CHAPTER I."]


def test_text_heading_candidates_stops_joining_at_a_structural_prefix():
    pages = ["PART ONE.\nCHAPTER I.\nEARLY YEARS.\n\nbody\n"]
    headings = enrich.text_heading_candidates(pages, set())
    assert headings[0].title == "PART ONE."
    assert headings[1].title == "CHAPTER I. EARLY YEARS."


def test_text_heading_candidates_skips_running_margins():
    pages = [
        f"{page} CHRISTOPHER COLUMBUS.\n\nbody text {page}\n" for page in range(1, 6)
    ]
    pages[2] += "\nCHAPTER I.\nTHE VOYAGE.\n\nmore body\n"
    headings = enrich.text_heading_candidates(pages, set())
    assert [heading.title for heading in headings] == ["CHAPTER I. THE VOYAGE."]


def test_text_heading_candidates_skips_toc_pages():
    pages = ["CHAPTER I.\nEARLY YEARS.\n\nbody\n"]
    assert enrich.text_heading_candidates(pages, {1}) == []


def test_text_heading_candidates_skips_dotted_toc_lines():
    pages = ["CHAPTER I. Early years . . . . . . . . 3\n"]
    assert enrich.text_heading_candidates(pages, set()) == []


def test_text_heading_candidates_assigns_section_depth():
    pages = ["1.2 Methods\n\nbody\n"]
    headings = enrich.text_heading_candidates(pages, set())
    assert headings[0].level == 2


# ---------------------------------------------------------------------------
# Line-based entry snapping
# ---------------------------------------------------------------------------


def _printed_pages(count: int, toc: dict[int, str]) -> list[str]:
    pages = [""] * count
    for page, text in toc.items():
        pages[page - 1] = text
    return pages


def test_snap_entries_to_lines_snaps_to_title_page():
    pages = _printed_pages(20, {13: "The Old Mill\n\nbody text\n"})
    segments = [enrich.PageSegment(10, "arabic", 1, 20, 20, 11, 30)]
    entries = [enrich.TocEntry("The Old Mill", "3", 1, 0)]
    records = enrich.snap_entries_to_lines(entries, pages, {}, segments, 20, 3)
    assert [record["page_number"] for record in records] == [13]
    assert records[0]["evidence"]["page_mapping"] == "printed-numbers"


def test_snap_entries_to_lines_drops_without_evidence():
    pages = ["nothing relevant here\n"] * 20
    segments = [enrich.PageSegment(10, "arabic", 1, 20, 20, 11, 30)]
    entries = [enrich.TocEntry("The Old Mill", "3", 1, 0)]
    assert enrich.snap_entries_to_lines(entries, pages, {}, segments, 20, 3) == []


def test_snap_entries_to_lines_prefers_page_near_center():
    pages = _printed_pages(
        20,
        {
            10: "The Old Mill\n",
            17: "The Old Mill\n",
        },
    )
    segments = [enrich.PageSegment(10, "arabic", 1, 20, 20, 11, 30)]
    entries = [enrich.TocEntry("The Old Mill", "3", 1, 0)]
    records = enrich.snap_entries_to_lines(entries, pages, {}, segments, 20, 3)
    assert [record["page_number"] for record in records] == [10]


def test_snap_entries_to_lines_uses_segment_second_opinion():
    pages = _printed_pages(30, {25: "A lonely buggy ride\n"})
    labels = {page: str(page) for page in range(1, 31)}
    segments = [enrich.PageSegment(24, "arabic", 1, 20, 20, 25, 44)]
    entries = [enrich.TocEntry("A lonely buggy ride", "1", 1, 0)]
    records = enrich.snap_entries_to_lines(entries, pages, labels, segments, 30, 3)
    assert [record["page_number"] for record in records] == [25]


# ---------------------------------------------------------------------------
# Extraction cache
# ---------------------------------------------------------------------------


def _fake_poppler(monkeypatch, calls: list[list[str]], stdout: bytes = b"one\ftwo\f"):
    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout=stdout, stderr=b"")

    monkeypatch.setattr(enrich.subprocess, "run", fake_run)
    monkeypatch.setattr(sources, "_poppler_version", lambda: "test-1")


def test_extraction_cache_reuses_page_text(monkeypatch, tmp_path: Path):
    calls: list[list[str]] = []
    _fake_poppler(monkeypatch, calls)
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4 first")
    cache = tmp_path / "cache"

    first = enrich.read_page_text(pdf, 2, use_cache=True, cache_dir=cache)
    second = enrich.read_page_text(pdf, 2, use_cache=True, cache_dir=cache)

    assert first == second == ["one", "two"]
    assert len(calls) == 1


def test_extraction_cache_reuses_bbox_spans(monkeypatch, tmp_path: Path):
    xml = (
        b'<html><body><doc><page width="600" height="800">'
        b'<word xMin="10" yMin="20" xMax="40" yMax="32">Hello</word>'
        b"</page></doc></body></html>"
    )
    calls: list[list[str]] = []
    _fake_poppler(monkeypatch, calls, stdout=xml)
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4 first")
    cache = tmp_path / "cache"

    first = enrich.read_bbox_spans(pdf, 5, use_cache=True, cache_dir=cache)
    second = enrich.read_bbox_spans(pdf, 5, use_cache=True, cache_dir=cache)
    assert [span.text for span in first] == ["Hello"]
    assert first == second
    assert len(calls) == 1

    # A smaller window is served from the cached spans, a larger one is not.
    enrich.read_bbox_spans(pdf, 3, use_cache=True, cache_dir=cache)
    assert len(calls) == 1
    enrich.read_bbox_spans(pdf, 10, use_cache=True, cache_dir=cache)
    assert len(calls) == 2


def test_extraction_cache_invalidates_on_content_and_poppler(
    monkeypatch, tmp_path: Path
):
    calls: list[list[str]] = []
    _fake_poppler(monkeypatch, calls)
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4 first")
    cache = tmp_path / "cache"

    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    pdf.write_bytes(b"%PDF-1.4 second")
    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    assert len(calls) == 2

    monkeypatch.setattr(sources, "_poppler_version", lambda: "test-2")
    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    assert len(calls) == 3


def test_extraction_cache_reuses_parsed_spans(monkeypatch, tmp_path: Path):
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    calls = []

    def fake_read(path):
        calls.append(path)
        return _span_xml(
            [
                _page(
                    1,
                    '<fontspec id="0" size="10" family="Body"/>'
                    '<text top="10" left="5" width="50" font="0">Hello</text>',
                )
            ]
        )

    monkeypatch.setattr(sources, "read_span_xml", fake_read)
    monkeypatch.setattr(sources, "_poppler_version", lambda: "test-1")
    cache = tmp_path / "cache"

    first = enrich.read_spans(pdf, use_cache=True, cache_dir=cache)
    second = enrich.read_spans(pdf, use_cache=True, cache_dir=cache)

    assert [(span.page, span.text) for span in second] == [
        (span.page, span.text) for span in first
    ]
    assert len(calls) == 1


def test_extraction_cache_can_be_disabled(monkeypatch, tmp_path: Path):
    calls: list[list[str]] = []
    _fake_poppler(monkeypatch, calls)
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    cache = tmp_path / "cache"

    enrich.read_page_text(pdf, 1, use_cache=False, cache_dir=cache)
    enrich.read_page_text(pdf, 1, use_cache=False, cache_dir=cache)

    assert len(calls) == 2
    assert not cache.exists()


def test_extraction_cache_ignores_corrupt_entries(monkeypatch, tmp_path: Path):
    calls: list[list[str]] = []
    _fake_poppler(monkeypatch, calls)
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    cache = tmp_path / "cache"
    path = enrich._cache_path(pdf, "text", cache)
    path.parent.mkdir(parents=True)
    path.write_text("not json", encoding="utf-8")

    pages = enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)

    assert pages == ["one"]
    assert len(calls) == 1


def test_extraction_cache_key_ignores_path_and_mtime(monkeypatch, tmp_path: Path):
    calls: list[list[str]] = []
    _fake_poppler(monkeypatch, calls)
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4 first")
    cache = tmp_path / "cache"

    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    moved = tmp_path / "restored.pdf"
    pdf.rename(moved)
    os.utime(moved, (1, 1))
    enrich.read_page_text(moved, 1, use_cache=True, cache_dir=cache)

    assert len(calls) == 1


def test_extraction_cache_key_misses_on_head_and_tail_change(
    monkeypatch, tmp_path: Path
):
    calls: list[list[str]] = []
    _fake_poppler(monkeypatch, calls)
    pdf = tmp_path / "book.pdf"
    # Larger than two key windows, so the head and the tail are disjoint.
    original = b"%PDF-1.4 head" + b"middle" * (40 * 1024) + b"tail"
    pdf.write_bytes(original)
    cache = tmp_path / "cache"

    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    assert len(calls) == 1

    changed_head = bytearray(original)
    changed_head[0] = ord("X")
    pdf.write_bytes(changed_head)
    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    assert len(calls) == 2

    changed_tail = bytearray(original)
    changed_tail[-1] = ord("Y")
    pdf.write_bytes(changed_tail)
    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    assert len(calls) == 3

    pdf.write_bytes(original)
    os.utime(pdf, (1, 1))
    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    assert len(calls) == 3


def test_extraction_cache_key_misses_on_middle_change(monkeypatch, tmp_path: Path):
    calls: list[list[str]] = []
    _fake_poppler(monkeypatch, calls)
    pdf = tmp_path / "book.pdf"
    # Six key windows, so the middle slice sits clear of the head and tail.
    original = b"%PDF-1.4 head" + b"middle" * (60 * 1024) + b"tail"
    pdf.write_bytes(original)
    cache = tmp_path / "cache"

    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    assert len(calls) == 1

    changed_middle = bytearray(original)
    changed_middle[len(original) // 2] = ord("Z")
    pdf.write_bytes(changed_middle)
    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    assert len(calls) == 2

    pdf.write_bytes(original)
    os.utime(pdf, (1, 1))
    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    assert len(calls) == 2


def test_extraction_cache_ignores_stale_digest(monkeypatch, tmp_path: Path):
    calls: list[list[str]] = []
    _fake_poppler(monkeypatch, calls)
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4 first")
    cache = tmp_path / "cache"

    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)
    path = enrich._cache_path(pdf, "text", cache)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["sha256"] = "0" * 64
    path.write_text(json.dumps(data), encoding="utf-8")
    enrich.read_page_text(pdf, 1, use_cache=True, cache_dir=cache)

    assert len(calls) == 2


def test_heading_records_validates_page_text():
    headings = [
        enrich.Heading("Real Heading", 1, 1, 20.0, False, 1.0),
        enrich.Heading("Ghost Heading", 2, 1, 20.0, False, 1.0),
    ]
    records = enrich._heading_records(headings, ["Real Heading\nbody", "body only"], 3)
    assert [record["title"] for record in records] == ["Real Heading"]


def test_heading_records_validates_letter_spaced_title():
    headings = [enrich.Heading("C HA PT E R 1 Systems", 1, 1, 20.0, False, 1.0)]
    records = enrich._heading_records(headings, ["Chapter 1 Systems of Equations"], 3)
    assert len(records) == 1
    assert records[0]["level"] == 1


def test_heading_records_hierarchy_from_tiers_and_prefixes():
    headings = [
        enrich.Heading("1 Fundamentals", 1, 1, 30.0, False, 1.0),
        enrich.Heading("1.1 Basics", 2, 2, 20.0, False, 1.0),
        enrich.Heading("Details", 3, 2, 20.0, False, 1.0),
    ]
    records = enrich._heading_records(
        headings, ["1 Fundamentals", "1.1 Basics", "Details"], 3
    )
    assert [record["level"] for record in records] == [1, 2, 2]


# ---------------------------------------------------------------------------
# Similarity and reconciliation
# ---------------------------------------------------------------------------


def test_title_similarity_handles_numbering_and_spacing():
    assert enrich.title_similarity("1 Fundamentals", "CHAPTER 1 Fundamentals") > 0.8
    assert enrich.title_similarity("C HA PT E R 1 Sorting", "Chapter 1 Sorting") > 0.8
    assert enrich.title_similarity("1 Fundamentals", "Index") < 0.2


def test_title_similarity_token_overlap_requires_three_tokens():
    assert enrich.title_similarity("Cat Dog", "Dog Cat") < 0.8
    assert enrich.title_similarity("Alpha Beta Gamma", "Gamma Beta Alpha") == 1.0


def test_title_similarity_token_overlap_tolerates_one_garbled_word():
    left = "Alpha Beta Gamma Delta Epsilon"
    right = "Alpha Beta Gamma Delta Zeta"
    assert enrich.title_similarity(left, right) >= 0.8


def test_reconcile_entries_scores_matches():
    entries = [enrich.TocEntry("1 Fundamentals", "3", 1, 0)]
    headings = [
        enrich.Heading("CHAPTER 1 Fundamentals", 12, 1, 20.0, False, 1.0),
        enrich.Heading("Index", 300, 1, 20.0, False, 1.0),
    ]
    segments = [enrich.PageSegment(9, "arabic", 1, 10, 10, 11, 20)]
    records = enrich.reconcile_entries(entries, headings, {}, segments, 400, 3)
    assert len(records) == 1
    assert records[0]["page_number"] == 12
    assert records[0]["confidence"] > 0.8
    assert records[0]["evidence"]["page_distance"] == 0


def test_reconcile_entries_keeps_unmapped_below_gate():
    entries = [enrich.TocEntry("1 Fundamentals", "3", 1, 0)]
    headings = [enrich.Heading("Fundamentals", 12, 1, 20.0, False, 1.0)]
    records = enrich.reconcile_entries(entries, headings, {}, [], 400, 3)
    # The mapped tier's unmapped bucket is calibrated from measured precision,
    # which is below the default gate but no longer a hard 0.5 cap.
    assert records[0]["confidence"] < 0.8
    assert records[0]["evidence"]["page_mapping"] == "none"


def _segment() -> enrich.PageSegment:
    return enrich.PageSegment(9, "arabic", 1, 10, 10, 11, 20)


def test_reconcile_plain_offset_is_not_capped_by_target_confirmation():
    # Offset corroboration was removed after the firing audit: across
    # Calibre (1893 evaluations) and ICDAR (0) it never altered a decision.
    # The monotonic 3-page segment is the remaining guard.
    entries = [enrich.TocEntry("Fundamentals", "3", 1, 0)]
    headings = [_heading("Fundamentals", 12, 1)]
    records = enrich.reconcile_entries(entries, headings, {}, [_segment()], 100, 3)
    assert records[0]["confidence"] > 0.5
    assert "offset_confirmed" not in records[0]["evidence"]


def test_reconcile_does_not_cap_page_label_mapping():
    entries = [enrich.TocEntry("Fundamentals", "3", 1, 0)]
    headings = [_heading("Fundamentals", 12, 1)]
    records = enrich.reconcile_entries(entries, headings, {12: "3"}, [], 100, 3)
    assert records[0]["confidence"] > 0.5


def test_heading_validation_anchors_number_words_to_line_starts():
    # "Chapter One" at a line start confirms "Chapter 1".
    assert enrich._heading_validated("Chapter 1", "Chapter One\nIntro")
    # The same word inside prose must not confirm a numbered heading.
    assert not enrich._heading_validated("Chapter One", "in one case the result holds")
    assert not enrich._heading_validated("Chapter 1", "see page 1 for one case")


def _heading(title: str, page: int, level: int) -> enrich.Heading:
    return enrich.Heading(title, page, level, 20.0, False, 1.0)


def test_reconcile_prefers_toc_prefix_over_heading_tier():
    entries = [enrich.TocEntry("3.1 Details", "3", 2, 4, level_source="prefix")]
    headings = [_heading("3.1 Details", 12, 3)]
    records = enrich.reconcile_entries(entries, headings, {}, [_segment()], 100, 3)
    assert records[0]["level"] == 2
    evidence = records[0]["evidence"]
    assert evidence["level_source"] == "toc-prefix"
    assert evidence["toc_level"] == 2
    assert evidence["heading_level"] == 3


def test_reconcile_uses_heading_tier_for_indented_entries():
    entries = [enrich.TocEntry("Details", "3", 1, 0, level_source="indent")]
    headings = [_heading("Details", 12, 2)]
    records = enrich.reconcile_entries(entries, headings, {}, [_segment()], 100, 3)
    assert records[0]["level"] == 2
    assert records[0]["evidence"]["level_source"] == "heading-tier"


def test_reconcile_keeps_varied_indent_levels():
    entries = [
        enrich.TocEntry("First", "3", 1, 0, level_source="indent"),
        enrich.TocEntry("Second", "4", 2, 4, level_source="indent"),
    ]
    headings = [_heading("First", 12, 3), _heading("Second", 13, 3)]
    records = enrich.reconcile_entries(entries, headings, {}, [_segment()], 100, 3)
    assert [record["level"] for record in records] == [1, 2]
    assert all(record["evidence"]["level_source"] == "toc-indent" for record in records)


def test_title_feature_cache_matches_direct_similarity():
    titles = [
        "1 Fundamentals",
        "CHAPTER 1 Fundamentals",
        "C HA PT E R 1 Sorting",
        "Index",
        "",
    ]
    for left in titles:
        for right in titles:
            assert enrich._feature_similarity(
                enrich._title_features(left), enrich._title_features(right)
            ) == enrich.title_similarity(left, right)


def test_reconcile_page_window_matches_full_scan(monkeypatch):
    entries = [
        enrich.TocEntry("Alpha", "10", 1, 0),
        enrich.TocEntry("Beta", "20", 1, 0),
        enrich.TocEntry("Gamma", "x", 1, 0),
    ]
    headings = [
        _heading("Alpha", 11, 1),
        _heading("Alpha", 80, 1),
        _heading("Beta", 21, 2),
        _heading("Beta", 200, 1),
        _heading("Gamma", 16, 1),
    ]
    labels = {10: "10", 20: "20"}
    segments = [enrich.PageSegment(5, "arabic", 1, 100, 100, 1, 100)]
    windowed = enrich.reconcile_entries(entries, headings, labels, segments, 200, 3)

    monkeypatch.setattr(
        reconcile, "_page_candidates", lambda physical, total, buckets: range(total)
    )
    full = enrich.reconcile_entries(entries, headings, labels, segments, 200, 3)

    assert full == windowed


def _node(title: str, confidence: float, children: list[dict] | None = None) -> dict:
    return {
        "title": title,
        "page_number": 1,
        "confidence": confidence,
        "evidence": {},
        "children": children or [],
    }


def test_prune_entries_reattaches_children_to_kept_ancestor():
    tree = [
        _node(
            "Part",
            0.4,
            [
                _node(
                    "Chapter",
                    0.9,
                    [_node("Section", 0.95)],
                )
            ],
        )
    ]
    pruned = enrich.prune_entries(tree, 0.8)
    assert [entry["title"] for entry in pruned] == ["Chapter"]
    assert pruned[0]["children"][0]["title"] == "Section"


def test_prune_entries_keeps_grandparent_and_skips_middle():
    tree = [
        _node(
            "Part",
            0.9,
            [
                _node(
                    "Chapter",
                    0.4,
                    [_node("Section", 0.95)],
                )
            ],
        )
    ]
    pruned = enrich.prune_entries(tree, 0.8)
    assert [entry["title"] for entry in pruned] == ["Part"]
    assert pruned[0]["children"][0]["title"] == "Section"


def test_build_entry_tree_nests_by_level():
    records = [
        {"title": "A", "page_number": 1, "level": 1, "confidence": 1.0, "evidence": {}},
        {
            "title": "A.1",
            "page_number": 2,
            "level": 2,
            "confidence": 1.0,
            "evidence": {},
        },
        {"title": "B", "page_number": 3, "level": 1, "confidence": 1.0, "evidence": {}},
    ]
    tree = enrich.build_entry_tree(records, max_depth=3)
    assert [node["title"] for node in tree] == ["A", "B"]
    assert tree[0]["children"][0]["title"] == "A.1"


def test_merge_missing_keeps_existing_entries():
    existing = [
        {"title": "Chapter 1", "page_number": 1, "children": []},
        {"title": "Chapter 2", "page_number": 10, "children": []},
    ]
    proposed = [
        {"title": "Chapter 1", "page_number": 1, "children": []},
        {"title": "Chapter 1.5", "page_number": 5, "children": []},
        {"title": "Chapter 3", "page_number": 15, "children": []},
    ]
    merged = enrich.merge_missing(existing, proposed)
    assert [entry["page_number"] for entry in merged] == [1, 5, 10, 15]
    assert merged[0]["title"] == "Chapter 1"


def test_merge_missing_tolerance():
    existing = [{"title": "Chapter 1", "page_number": 1, "children": []}]
    proposed = [{"title": "Chapter 1.5", "page_number": 3, "children": []}]
    assert [
        entry["page_number"] for entry in enrich.merge_missing(existing, proposed)
    ] == [1]
    assert [
        entry["page_number"]
        for entry in enrich.merge_missing(existing, proposed, tolerance=1)
    ] == [1, 3]
    assert [
        entry["page_number"]
        for entry in enrich.merge_missing(existing, proposed, tolerance=0)
    ] == [1, 3]


# ---------------------------------------------------------------------------
# collect_enrich
# ---------------------------------------------------------------------------


def _patch_pipeline(monkeypatch, page_texts, xml):
    monkeypatch.setattr(_shared, "_require", lambda name: None)
    monkeypatch.setattr(
        sources, "read_page_text", lambda path, *args, **kwargs: page_texts
    )
    monkeypatch.setattr(sources, "read_span_xml", lambda path: xml)
    monkeypatch.setattr(
        sources, "read_spans", lambda path, *args, **kwargs: enrich.parse_span_xml(xml)
    )
    # Degenerate spans trigger a bbox extraction. Keep the tests hermetic:
    # poppler may be absent, and the callers that need geometry patch it.
    monkeypatch.setattr(sources, "read_bbox_spans", lambda *args, **kwargs: [])


def _simple_page_texts() -> list[str]:
    return [
        (
            "CONTENTS\nPreface . . . . . . . . 1\n"
            "Chapter One . . . . . . . . 3\nChapter Two . . . . . . . . 5\n"
        ),
        "2\n",
        "Chapter One 3\n",
        "4\n",
        "Chapter Two 5\n",
    ]


def _simple_xml() -> str:
    pages = []
    for number in range(1, 6):
        body = '<fontspec id="0" size="10" family="Body"/>'
        if number == 3:
            body += '<fontspec id="1" size="20" family="Body"/>'
            body += '<text top="50" left="10" width="100" font="1">Chapter One</text>'
        if number == 5:
            body += '<fontspec id="1" size="20" family="Body"/>'
            body += '<text top="50" left="10" width="100" font="1">Chapter Two</text>'
        for offset in range(4):
            top = 400 + offset * 20
            body += (
                f'<text top="{top}" left="10" width="100" font="0">'
                f"body text {offset}</text>"
            )
        pages.append(_page(number, body))
    return _span_xml(pages)


def test_collect_enrich_end_to_end(monkeypatch, sample_pdf_with_toc: Path):
    _patch_pipeline(monkeypatch, _simple_page_texts(), _simple_xml())
    before = sample_pdf_with_toc.read_bytes()
    result = enrich.collect_enrich(sample_pdf_with_toc)
    after = sample_pdf_with_toc.read_bytes()
    assert before == after
    assert result["toc_pages"] == [1]
    assert result["pages"] == 5
    entries = result["entries"]
    assert [entry["title"] for entry in entries] == ["Chapter One", "Chapter Two"]
    assert [entry["page_number"] for entry in entries] == [3, 5]
    assert all("confidence" in entry and "evidence" in entry for entry in entries)
    assert validate_toc(entries, 5) == []


def test_collect_enrich_ignores_contradicted_identity_page_labels(
    monkeypatch, sample_pdf_with_toc: Path
):
    page_texts = [
        "CONTENTS\nPreface . . . . . . . . 1\n",
        "body\n11\n",
        "body\n12\n",
        "body\n13\n",
        "body\n14\n",
    ]
    _patch_pipeline(monkeypatch, page_texts, _simple_xml())
    monkeypatch.setattr(
        pagemap, "page_label_map", lambda pdf: {page: str(page) for page in range(1, 6)}
    )
    result = enrich.collect_enrich(sample_pdf_with_toc)
    mapping = result["page_mapping"]
    assert mapping["labels_trusted"] is False
    assert mapping["labels_reason"] == "identity-shift"
    assert any("Page labels were ignored" in warning for warning in result["warnings"])


def test_collect_enrich_keeps_confirmed_identity_page_labels(
    monkeypatch, sample_pdf_with_toc: Path
):
    page_texts = [
        "CONTENTS\nPreface . . . . . . . . 1\n",
        "body\n2\n",
        "body\n3\n",
        "body\n4\n",
        "body\n5\n",
    ]
    _patch_pipeline(monkeypatch, page_texts, _simple_xml())
    monkeypatch.setattr(
        pagemap, "page_label_map", lambda pdf: {page: str(page) for page in range(1, 6)}
    )
    result = enrich.collect_enrich(sample_pdf_with_toc)
    mapping = result["page_mapping"]
    assert mapping["labels_trusted"] is True
    assert mapping["labels_reason"] == "trusted"


def test_collect_enrich_only_missing(monkeypatch, sample_pdf_with_toc: Path):
    _patch_pipeline(monkeypatch, _simple_page_texts(), _simple_xml())
    monkeypatch.setattr(
        toc,
        "read_toc",
        lambda path: [{"title": "Chapter 1", "page_number": 1, "children": []}],
    )
    result = enrich.collect_enrich(sample_pdf_with_toc, only_missing=True)
    pages = [entry["page_number"] for entry in result["entries"]]
    assert pages[0] == 1
    assert 5 in pages


def test_collect_enrich_headings_only(monkeypatch, sample_pdf_with_toc: Path):
    _patch_pipeline(monkeypatch, _simple_page_texts(), _simple_xml())
    result = enrich.collect_enrich(
        sample_pdf_with_toc, headings_only=True, min_confidence=0.0
    )
    assert result["toc_pages"] == [1]
    assert [entry["title"] for entry in result["entries"]] == [
        "Chapter One",
        "Chapter Two",
    ]
    assert result["page_mapping"]["source"] == "heading-only"
    assert result["stats"]["parsed_entries"] == 0
    # The provenance model caps heading-only entries, so the default gate
    # prunes them: typographic headings alone are a near-zero-precision tail.
    gated = enrich.collect_enrich(sample_pdf_with_toc, headings_only=True)
    assert gated["entries"] == []


def test_collect_enrich_gate_filtered_counts_dropped_candidates(
    monkeypatch, sample_pdf_with_toc: Path
):
    _patch_pipeline(monkeypatch, _simple_page_texts(), _simple_xml())
    result = enrich.collect_enrich(sample_pdf_with_toc, headings_only=True)
    assert result["entries"] == []
    assert result["stats"]["matched"] == 2
    assert result["stats"]["gate_filtered"] == 2
    assert result["stats"]["kept"] == 0
    ungated = enrich.collect_enrich(
        sample_pdf_with_toc, headings_only=True, min_confidence=0.0
    )
    assert ungated["stats"]["gate_filtered"] == 0
    assert ungated["stats"]["kept"] == 2


def test_collect_enrich_falls_back_to_headings(monkeypatch, sample_pdf_with_toc: Path):
    page_texts = ["", "2", "Chapter One 3", "4", "Chapter Two 5"]
    _patch_pipeline(monkeypatch, page_texts, _simple_xml())
    result = enrich.collect_enrich(sample_pdf_with_toc, min_confidence=0.0)
    assert result["toc_pages"] == []
    assert [entry["title"] for entry in result["entries"]] == [
        "Chapter One",
        "Chapter Two",
    ]
    assert result["warnings"]
    gated = enrich.collect_enrich(sample_pdf_with_toc)
    assert gated["entries"] == []


def test_collect_enrich_degenerate_spans_use_text_headings(
    monkeypatch, sample_pdf_with_toc: Path
):
    page_texts = [
        "CHAPTER I.\nEARLY YEARS.\n\nbody text here\n",
        "body text continues\n",
        "CHAPTER II.\nTHE NEXT PART.\n\nmore body\n",
    ]
    xml = _span_xml([_page(index, "") for index in range(1, 4)])
    _patch_pipeline(monkeypatch, page_texts, xml)
    result = enrich.collect_enrich(sample_pdf_with_toc, min_confidence=0.0)
    assert [entry["title"] for entry in result["entries"]] == [
        "CHAPTER I. EARLY YEARS.",
        "CHAPTER II. THE NEXT PART.",
    ]
    # A two-member roman run is below the three-member structural minimum.
    for entry in result["entries"]:
        assert entry["evidence"]["provenance"] == (
            confidence.HEADING_FALLBACK_UNSTRUCTURED
        )
        assert entry["confidence"] < 0.5


def test_collect_enrich_skips_geometric_spans_when_born_digital(
    monkeypatch, sample_pdf_with_toc: Path
):
    _patch_pipeline(monkeypatch, _simple_page_texts(), _simple_xml())
    calls: list[Path] = []

    def fake_bbox(path, *args, **kwargs):
        calls.append(path)
        return []

    monkeypatch.setattr(sources, "read_bbox_spans", fake_bbox)
    enrich.collect_enrich(sample_pdf_with_toc)
    assert calls == []


def test_collect_enrich_uses_geometric_toc_for_degenerate_spans(
    monkeypatch, sample_pdf_with_toc: Path
):
    _patch_pipeline(
        monkeypatch,
        ["", "1", "Chapter One 3", "4", "Chapter Two 5"],
        _span_xml([_page(index, "") for index in range(1, 6)]),
    )
    calls: list[Path] = []

    def fake_bbox(path, *args, **kwargs):
        calls.append(path)
        return [_word(1, "Chapter", 50, 100, 40)]

    monkeypatch.setattr(sources, "read_bbox_spans", fake_bbox)
    monkeypatch.setattr(
        geometric,
        "_detect_geometric_toc",
        lambda spans, window, total: (
            [1],
            [enrich.TocEntry("Chapter One", "3", 1, 10)],
            {1: 300.0},
        ),
    )
    monkeypatch.setattr(
        reconcile,
        "snap_entries_to_lines",
        lambda *args, **kwargs: [
            {
                "title": "Chapter One",
                "page_number": 3,
                "level": 1,
                "confidence": 0.9,
                "evidence": {
                    "page_mapping": "printed-numbers",
                    "toc_level": 1,
                    "heading_level": None,
                },
            }
        ],
    )
    result = enrich.collect_enrich(sample_pdf_with_toc)
    assert calls == [sample_pdf_with_toc]
    assert result["toc_pages"] == [1]
    assert result["stats"]["pipeline"] == "snap"
    assert [entry["title"] for entry in result["entries"]] == ["Chapter One"]


def _capture_range_option(monkeypatch) -> dict:
    captured: dict = {}

    def fake_parse(
        page_texts,
        toc_pages,
        allow_ranges=False,
        line_metrics=None,
        max_depth=None,
        page_streams=None,
    ):
        captured["allow_ranges"] = allow_ranges
        return []

    monkeypatch.setattr(geometric, "parse_toc_entries", fake_parse)
    return captured


def test_collect_enrich_enables_ranges_for_degenerate_spans(
    monkeypatch, sample_pdf_with_toc: Path
):
    captured = _capture_range_option(monkeypatch)
    _patch_pipeline(monkeypatch, _simple_page_texts(), _span_xml([_page(1, "")]))
    enrich.collect_enrich(sample_pdf_with_toc)
    assert captured["allow_ranges"] is True


def test_collect_enrich_disables_ranges_for_normal_spans(
    monkeypatch, sample_pdf_with_toc: Path
):
    captured = _capture_range_option(monkeypatch)
    _patch_pipeline(monkeypatch, _simple_page_texts(), _simple_xml())
    enrich.collect_enrich(sample_pdf_with_toc)
    assert captured["allow_ranges"] is False


def test_collect_enrich_merge_tolerance(monkeypatch, sample_pdf_with_toc: Path):
    _patch_pipeline(monkeypatch, _simple_page_texts(), _simple_xml())
    monkeypatch.setattr(
        toc,
        "read_toc",
        lambda path: [{"title": "Chapter 1", "page_number": 1, "children": []}],
    )
    tight = enrich.collect_enrich(
        sample_pdf_with_toc, only_missing=True, merge_tolerance=0
    )
    loose = enrich.collect_enrich(sample_pdf_with_toc, only_missing=True)
    assert 3 in [entry["page_number"] for entry in tight["entries"]]
    assert 3 not in [entry["page_number"] for entry in loose["entries"]]


def test_collect_enrich_rejects_bad_options(monkeypatch, sample_pdf_with_toc: Path):
    _patch_pipeline(monkeypatch, _simple_page_texts(), _simple_xml())
    with pytest.raises(AppError, match="--pages"):
        enrich.collect_enrich(sample_pdf_with_toc, pages=0)
    with pytest.raises(AppError, match="--max-depth"):
        enrich.collect_enrich(sample_pdf_with_toc, max_depth=0)
    with pytest.raises(AppError, match="--min-confidence"):
        enrich.collect_enrich(sample_pdf_with_toc, min_confidence=1.5)
    with pytest.raises(AppError, match="--merge-tolerance"):
        enrich.collect_enrich(sample_pdf_with_toc, merge_tolerance=-1)


def test_collect_enrich_requires_tools(monkeypatch, sample_pdf_with_toc: Path):
    monkeypatch.setattr(enrich.shutil, "which", lambda name: None)
    with pytest.raises(AppError, match="not found on PATH"):
        enrich.collect_enrich(sample_pdf_with_toc)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _cli_payload() -> dict:
    return {
        "file": "x.pdf",
        "pages": 5,
        "toc_pages": [1],
        "page_mapping": {"source": "printed-numbers", "segments": [], "used": {}},
        "entries": [
            {
                "title": "Chapter One",
                "page_number": 3,
                "children": [],
                "confidence": 0.95,
                "evidence": {"printed_page": "3"},
            }
        ],
        "stats": {
            "parsed_entries": 1,
            "headings": 1,
            "matched": 1,
            "kept": 1,
            "min_confidence": 0.8,
            "median_confidence": 0.95,
        },
        "warnings": [],
    }


def test_cli_help():
    result = runner.invoke(app, ["enrich-toc", "--help"])
    assert result.exit_code == 0
    # Rich styles option names as separate ANSI segments when color is forced,
    # so match against the plain text.
    output = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "--min-confidence" in output
    assert "--only-missing" in output
    assert "--headings-only" in output
    assert "--merge-tolerance" in output


def test_cli_forwards_generation_options(
    monkeypatch, sample_pdf_with_toc: Path, tmp_path: Path
):
    captured: dict = {}

    def fake_collect(path, **kwargs):
        captured.update(kwargs)
        return _cli_payload()

    monkeypatch.setattr(pipeline, "collect_enrich", fake_collect)
    cache = tmp_path / "cache"
    result = runner.invoke(
        app,
        [
            "enrich-toc",
            str(sample_pdf_with_toc),
            "--headings-only",
            "--merge-tolerance",
            "0",
            "--no-cache",
            "--cache-dir",
            str(cache),
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured["headings_only"] is True
    assert captured["merge_tolerance"] == 0
    assert captured["use_cache"] is False
    assert captured["cache_dir"] == cache


def test_cli_rejects_negative_merge_tolerance(sample_pdf_with_toc: Path):
    result = runner.invoke(
        app,
        ["enrich-toc", str(sample_pdf_with_toc), "--merge-tolerance=-1"],
    )
    assert result.exit_code == 1
    assert "merge-tolerance" in result.output.lower()


def test_cli_json_to_file(monkeypatch, sample_pdf_with_toc: Path, tmp_path: Path):
    monkeypatch.setattr(
        pipeline, "collect_enrich", lambda *args, **kwargs: _cli_payload()
    )
    out = tmp_path / "toc.json"
    result = runner.invoke(
        app, ["enrich-toc", str(sample_pdf_with_toc), "-o", str(out)]
    )
    assert result.exit_code == 0, result.output
    entries = json.loads(out.read_text())
    assert entries[0]["title"] == "Chapter One"
    assert entries[0]["confidence"] == 0.95


def test_cli_text_output(monkeypatch, sample_pdf_with_toc: Path):
    monkeypatch.setattr(
        pipeline, "collect_enrich", lambda *args, **kwargs: _cli_payload()
    )
    result = runner.invoke(
        app, ["enrich-toc", str(sample_pdf_with_toc), "--format", "text"]
    )
    assert result.exit_code == 0, result.output
    assert "Chapter One" in result.output
    assert "confidence 0.95" in result.output


def test_cli_text_with_output_warns(
    monkeypatch, sample_pdf_with_toc: Path, tmp_path: Path
):
    monkeypatch.setattr(
        pipeline, "collect_enrich", lambda *args, **kwargs: _cli_payload()
    )
    out = tmp_path / "toc.txt"
    result = runner.invoke(
        app,
        ["enrich-toc", str(sample_pdf_with_toc), "--format", "text", "-o", str(out)],
    )
    assert result.exit_code == 0
    assert "ignored" in result.output.lower()
    assert not out.exists()


def test_cli_error_exit(monkeypatch, sample_pdf_with_toc: Path):
    def boom(*args, **kwargs):
        raise AppError("no poppler")

    monkeypatch.setattr(pipeline, "collect_enrich", boom)
    result = runner.invoke(app, ["enrich-toc", str(sample_pdf_with_toc)])
    assert result.exit_code == 1
    assert "no poppler" in result.output


def test_cli_missing_path(tmp_path: Path):
    result = runner.invoke(app, ["enrich-toc", str(tmp_path / "absent.pdf")])
    assert result.exit_code == 1
    assert "error:" in result.output.lower()


def test_prune_entries_records_dropped_nodes():
    tree = [
        {
            "title": "Part",
            "page_number": 1,
            "confidence": 0.9,
            "evidence": {"page_mapping": "printed-numbers"},
            "children": [
                {
                    "title": "Low",
                    "page_number": 2,
                    "confidence": 0.4,
                    "evidence": {"page_mapping": "none"},
                    "children": [],
                },
                {
                    "title": "Keep",
                    "page_number": 3,
                    "confidence": 0.95,
                    "evidence": {"page_mapping": "heading-only"},
                    "children": [],
                },
            ],
        }
    ]
    dropped: list[dict] = []
    pruned = enrich.prune_entries(tree, 0.8, dropped)
    assert [node["title"] for node in dropped] == ["Low"]
    assert pruned[0]["children"][0]["title"] == "Keep"


def test_record_origin_classifies_page_evidence():
    assert (
        enrich._record_origin({"evidence": {"page_mapping": "page-labels"}})
        == "toc_matched"
    )
    assert (
        enrich._record_origin({"evidence": {"page_mapping": "none"}}) == "toc_unmatched"
    )
    assert (
        enrich._record_origin({"evidence": {"page_mapping": "heading-only"}})
        == "heading_only"
    )
    assert (
        enrich._record_origin({"evidence": {"page_mapping": "subtree-induction"}})
        == "subtree"
    )


# ---------------------------------------------------------------------------
# Corroborated recovery of post-reconciliation drops
# ---------------------------------------------------------------------------


def _record(
    title: str,
    page: int,
    confidence: float,
    *,
    mapping: str = "page-labels",
    printed: str | None = None,
    level: int = 2,
    toc_level: int | None = None,
    similarity: float = 0.5,
) -> dict:
    return {
        "title": title,
        "page_number": page,
        "level": level,
        "confidence": confidence,
        "evidence": {
            "printed_page": printed,
            "printed_page_end": None,
            "page_mapping": mapping,
            "heading_page": page,
            "page_distance": 0,
            "title_similarity": similarity,
            "toc_level": level if toc_level is None else toc_level,
            "heading_level": level,
            "level_source": "toc-prefix",
        },
    }


def _page_texts(count: int = 30) -> list[str]:
    return [
        f"unrelated filler line {index}\nsecond filler line\n"
        for index in range(1, count + 1)
    ]


def test_verbatim_confirmed_accepts_exact_heading_line():
    assert enrich._verbatim_confirmed(
        "Chapter One Introduction", "chapter one introduction\nbody text"
    )


def test_verbatim_confirmed_accepts_contained_tokens():
    assert enrich._verbatim_confirmed(
        "Sorting Algorithms Overview", "1 Sorting Algorithms Overview\nbody"
    )


def test_verbatim_confirmed_rejects_too_few_tokens():
    assert not enrich._verbatim_confirmed("Index", "Index\nbody")


def test_verbatim_confirmed_rejects_low_containment():
    assert not enrich._verbatim_confirmed(
        "Sorting Algorithms Overview", "Sorting Algorithms\nbody text"
    )


def test_verbatim_confirmed_rejects_scattered_tokens():
    page = "Sorting Methods\nbody text\nmore body\nAlgorithms and Overview\n"
    assert not enrich._verbatim_confirmed("Sorting Algorithms Overview", page)


def test_verbatim_confirmed_ignores_repeated_margins():
    margins = frozenset({enrich._margin_key("Running Header Title")})
    assert not enrich._verbatim_confirmed(
        "Running Header Title", "Running Header Title\nbody text", margins
    )


def test_recovery_title_plausible_rejects_merged_rows():
    assert not enrich._recovery_title_plausible(
        "2.5 Linkers and Loaders 75 2.10 Operating-System Debugging"
    )
    assert not enrich._recovery_title_plausible(
        "Sorting Algorithms 52; Data Structures"
    )
    assert not enrich._recovery_title_plausible(
        "Chapter 8 Deadlocks 8.1 System Model 8.6 Avoidance"
    )


def test_recovery_title_plausible_rejects_captions_and_metadata():
    assert not enrich._recovery_title_plausible("Table 1.2 Frequency Response")
    assert not enrich._recovery_title_plausible("Figure 3.1 Block Diagram")
    assert not enrich._recovery_title_plausible("“00-Lathi-Prelims” 2017/9/28 page x")
    assert not enrich._recovery_title_plausible("Operator Theory 1998 Edition")


def test_recovery_title_plausible_accepts_regular_titles():
    assert enrich._recovery_title_plausible("Chapter 1 Introduction")
    assert enrich._recovery_title_plausible("1.2 Sorting Algorithms")
    assert enrich._recovery_title_plausible("The Definite Integral")


def test_recovery_target_uses_mapped_page():
    record = _record("Alpha", 7, 0.5, printed="3")
    assert enrich._recovery_target(record, 0, [record], _page_texts(), frozenset()) == (
        7,
        "mapped-page",
    )


def _bracketed_records(
    *, previous_offset: int = 10, following_offset: int = 10
) -> tuple[list[dict], list[str]]:
    pages = _page_texts(40)
    pages[10] = "Alpha Section Introduction\nbody\n"  # page 11
    pages[20] = "Gamma Section Conclusion\nbody\n"  # page 21
    pages[14] = "Beta Section Overview\nbody\n"  # page 15
    records = [
        _record(
            "Alpha Section Introduction",
            11,
            0.9,
            printed=str(11 - previous_offset),
        ),
        _record(
            "Beta Section Overview",
            15,
            0.5,
            mapping="none",
            printed="5",
        ),
        _record(
            "Gamma Section Conclusion",
            21,
            0.9,
            printed=str(21 - following_offset),
        ),
    ]
    return records, pages


def test_recovery_target_interpolates_unique_bracket():
    records, pages = _bracketed_records()
    target = enrich._recovery_target(records[1], 1, records, pages, frozenset())
    assert target == (15, "bracket-interpolation")


def test_recovery_target_rejects_ambiguous_interpolation():
    records, pages = _bracketed_records(previous_offset=10, following_offset=6)
    assert enrich._recovery_target(records[1], 1, records, pages, frozenset()) is None


def test_recovery_target_rejects_missing_bracket():
    records, pages = _bracketed_records()
    assert (
        enrich._recovery_target(records[1], 1, records[:2], pages, frozenset()) is None
    )
    assert (
        enrich._recovery_target(records[1], 1, records[1:], pages, frozenset()) is None
    )


def test_recovery_target_rejects_unconfirmed_anchor():
    records, pages = _bracketed_records()
    pages[10] = "nothing relevant here\n"
    assert enrich._recovery_target(records[1], 1, records, pages, frozenset()) is None


def test_duplicates_kept_matches_title_and_page():
    kept = [_record("Sorting Algorithms Overview", 12, 0.9)]
    assert enrich._duplicates_kept("Sorting Algorithms Overview", 12, kept)
    assert enrich._duplicates_kept("Sorting Algorithms Overviews", 12, kept)
    assert not enrich._duplicates_kept("Sorting Algorithms Overview", 13, kept)
    assert not enrich._duplicates_kept("Unrelated Heading", 12, kept)


def test_recover_dropped_entries_recovers_confirmed_record():
    records, pages = _bracketed_records()
    recovered = enrich.recover_dropped_entries(records, pages, 0.8)
    entry = recovered[1]
    assert entry["confidence"] >= 0.8
    assert entry["page_number"] == 15
    assert entry["evidence"]["recovery"] == {
        "origin": "toc_unmatched",
        "reason": "bracket-interpolation",
        "target_page": 15,
    }
    assert recovered[0] is records[0]
    assert recovered[2] is records[2]


def test_recover_dropped_entries_uses_parsed_toc_level():
    records, pages = _bracketed_records()
    records[1]["level"] = 1
    records[1]["evidence"]["toc_level"] = 2
    recovered = enrich.recover_dropped_entries(records, pages, 0.8)
    assert recovered[1]["level"] == 2


def test_recover_dropped_entries_inherits_level_from_bracket():
    records, pages = _bracketed_records()
    records[1]["evidence"]["toc_level"] = 0
    recovered = enrich.recover_dropped_entries(records, pages, 0.8)
    assert recovered[1]["level"] == 3


def test_recover_dropped_entries_keeps_unconfirmed_record():
    records, pages = _bracketed_records()
    pages[14] = "nothing relevant here\n"
    recovered = enrich.recover_dropped_entries(records, pages, 0.8)
    assert recovered[1] is records[1]
    assert recovered[1]["confidence"] == 0.5
    assert "recovery" not in recovered[1]["evidence"]


def test_recover_dropped_entries_keeps_duplicate_of_kept_entry():
    record = _record("Widget Assembly Guide", 5, 0.6, printed="5")
    kept = _record("Widget Assembly Guide", 5, 0.9, printed="5")
    pages = _page_texts(10)
    pages[4] = "Widget Assembly Guide\nbody\n"
    recovered = enrich.recover_dropped_entries([kept, record], pages, 0.8)
    assert recovered[1] is record


def test_recover_dropped_entries_skips_heading_only():
    record = _record("Widget Assembly Guide", 5, 0.6, mapping="heading-only")
    pages = _page_texts(10)
    pages[4] = "Widget Assembly Guide\nbody\n"
    recovered = enrich.recover_dropped_entries([record], pages, 0.8)
    assert recovered[0] is record


def test_recover_dropped_entries_skips_above_recovery_confidence():
    records, pages = _bracketed_records()
    assert enrich.recover_dropped_entries(records, pages, 0.9) is records


def _tree_entry(
    title: str, recovered: bool = False, children: list | None = None
) -> dict:
    evidence = (
        {
            "recovery": {
                "origin": "toc_matched",
                "reason": "mapped-page",
                "target_page": 1,
            }
        }
        if recovered
        else {}
    )
    return {
        "title": title,
        "page_number": 1,
        "confidence": 0.9,
        "evidence": evidence,
        "children": children or [],
    }


def test_nest_recovered_containers_moves_following_siblings():
    tree = [
        _tree_entry("I Practical Algorithm Design", recovered=True),
        _tree_entry("1 Introduction"),
        _tree_entry("2 Algorithm Analysis"),
    ]
    nested = enrich._nest_recovered_containers(tree)
    assert [node["title"] for node in nested] == ["I Practical Algorithm Design"]
    assert [child["title"] for child in nested[0]["children"]] == [
        "1 Introduction",
        "2 Algorithm Analysis",
    ]


def test_nest_recovered_containers_ignores_kept_container():
    tree = [_tree_entry("Part One"), _tree_entry("1 Introduction")]
    nested = enrich._nest_recovered_containers(tree)
    assert [node["title"] for node in nested] == ["Part One", "1 Introduction"]


def test_nest_recovered_containers_stops_at_next_container():
    tree = [
        _tree_entry("Part One", recovered=True),
        _tree_entry("1 Introduction"),
        _tree_entry("Part Two", recovered=True),
        _tree_entry("2 Analysis"),
    ]
    nested = enrich._nest_recovered_containers(tree)
    assert [node["title"] for node in nested] == ["Part One", "Part Two"]
    assert [child["title"] for child in nested[0]["children"]] == ["1 Introduction"]
    assert [child["title"] for child in nested[1]["children"]] == ["2 Analysis"]


def test_nest_recovered_containers_ignores_non_container_recovery():
    tree = [_tree_entry("1.2 Sorting", recovered=True), _tree_entry("1.3 Searching")]
    nested = enrich._nest_recovered_containers(tree)
    assert [node["title"] for node in nested] == ["1.2 Sorting", "1.3 Searching"]


def test_recover_dropped_entries_recovers_mapped_record():
    record = _record("Widget Assembly Guide", 5, 0.6, printed="5")
    pages = _page_texts(10)
    pages[4] = "Widget Assembly Guide\nbody\n"
    recovered = enrich.recover_dropped_entries([record], pages, 0.8)
    assert recovered[0]["page_number"] == 5
    assert recovered[0]["confidence"] >= 0.8
    assert recovered[0]["evidence"]["recovery"]["reason"] == "mapped-page"
    assert recovered[0]["evidence"]["recovery"]["origin"] == "toc_matched"


# ---------------------------------------------------------------------------
# Chapter-bounded numbered subtree induction
# ---------------------------------------------------------------------------


def _subtree_parent(
    title: str = "Chapter 1 Introduction", page: int = 10, level: int = 1
) -> dict:
    return {
        "title": title,
        "page_number": page,
        "level": level,
        "confidence": 0.95,
        "children": [],
        "evidence": {
            "printed_page": str(page),
            "printed_page_end": None,
            "page_mapping": "page-labels",
            "heading_page": page,
            "page_distance": 0,
            "title_similarity": 1.0,
            "toc_level": level,
            "heading_level": 1,
            "level_source": "toc-prefix",
        },
    }


def _subtree_heading(
    title: str, page: int, size: float, bold: bool = False
) -> enrich.Heading:
    return enrich.Heading(
        title=title, page=page, level=1, size=size, bold=bold, score=0.5
    )


def _line_span(
    page: int, text: str, size: float, bold: bool = False, top: float = 100.0
) -> enrich.Span:
    return enrich.Span(
        page=page,
        text=text,
        size=size,
        bold=bold,
        top=top,
        left=0.0,
        width=float(len(text)),
        page_height=800.0,
    )


def _candidate(
    number: str,
    page: int,
    tier: tuple[float, bool] = (16.0, False),
    top: float = 100.0,
) -> enrich._SubtreeCandidate:
    token, _, rest = number.partition(" ")
    key = tuple(int(part) for part in token.split("."))
    title = f"{token} {rest}".strip()
    return enrich._SubtreeCandidate(title, page, top, key, tier)


def _page_texts_with(count: int, entries: dict[int, list[str]]) -> list[str]:
    pages = [f"page {index} filler text\n" for index in range(1, count + 1)]
    for page, lines in entries.items():
        pages[page - 1] = "\n".join(lines) + "\n"
    return pages


def _subtree_inputs(
    page_texts: list[str],
    spans: list[enrich.Span],
    parent: dict,
    headings: list[enrich.Heading],
) -> tuple[list[list[enrich._SubtreeCandidate]], dict]:
    lines = enrich._merge_lines(spans)
    return enrich._subtree_candidates(lines, page_texts, set(), [(parent, 1)], headings)


def test_tier_between_requires_strict_body_and_parent_bounds():
    assert enrich._tier_between((16.0, False), (10.0, False), (24.0, True))
    assert enrich._tier_between((16.0, True), (16.0, False), (24.0, False))
    assert not enrich._tier_between((10.0, False), (10.0, False), (24.0, True))
    assert not enrich._tier_between((24.0, True), (10.0, False), (24.0, True))
    assert not enrich._tier_between((26.0, True), (10.0, False), (24.0, True))


def test_body_tier_is_character_weighted_mode():
    lines = [
        enrich.Line(1, "a long body text run", 10.0, False, 0.0, 800.0),
        enrich.Line(2, "x", 20.0, False, 0.0, 800.0),
    ]
    assert enrich._body_tier(lines) == (10.0, False)


def test_choose_subtree_tier_requires_three_chapters():
    parents = [
        (_subtree_parent(f"Chapter {index} X", page=10 * index), 1)
        for index in (1, 2, 3)
    ]
    intervals = [[_candidate("1.1", 11)], [_candidate("2.1", 21)], []]
    tier_intervals = {(16.0, False): {0, 1}}
    tier, plan = enrich._choose_subtree_tier(
        parents, intervals, [[], [], []], set(), set(), {}, tier_intervals, 3, 0.8
    )
    assert tier is None
    assert plan == []


def test_choose_subtree_tier_accepts_recurring_tier():
    parents = [
        (_subtree_parent(f"Chapter {index} X", page=10 * index), 1)
        for index in (1, 2, 3)
    ]
    intervals = [
        [_candidate("1.1", 11)],
        [_candidate("2.1", 21)],
        [_candidate("3.1", 31)],
    ]
    tier_intervals = {(16.0, False): {0, 1, 2}}
    tier, plan = enrich._choose_subtree_tier(
        parents, intervals, [[], [], []], set(), set(), {}, tier_intervals, 3, 0.8
    )
    assert tier == (16.0, False)
    assert len(plan) == 3


def test_choose_subtree_tier_keeps_one_document_wide_tier():
    parents = [
        (_subtree_parent(f"Chapter {index} X", page=10 * index), 1)
        for index in (1, 2, 3)
    ]
    intervals = [
        [
            _candidate("1.1", 11, tier=(16.0, False)),
            _candidate("1.2", 12, tier=(18.0, False)),
        ],
        [
            _candidate("2.1", 21, tier=(16.0, False)),
            _candidate("2.2", 22, tier=(18.0, False)),
        ],
        [
            _candidate("3.1", 31, tier=(16.0, False)),
            _candidate("3.2", 32, tier=(18.0, False)),
        ],
    ]
    tier_intervals = {(16.0, False): {0, 1, 2}, (18.0, False): {0, 1, 2}}
    tier, plan = enrich._choose_subtree_tier(
        parents, intervals, [[], [], []], set(), set(), {}, tier_intervals, 3, 0.8
    )
    assert tier == (18.0, False)
    assert {candidate.tier for _, candidate, _ in plan} == {(18.0, False)}


def test_monotonic_candidates_drops_repeats_and_backwards_numbers():
    found = [
        _candidate("1.1", 11, top=100),
        _candidate("1.3", 12, top=100),
        _candidate("1.2", 13, top=100),
        _candidate("1.3", 14, top=100),
        _candidate("1.4", 15, top=100),
    ]
    kept = enrich._monotonic_candidates(found, (16.0, False))
    assert [candidate.key for candidate in kept] == [(1, 1), (1, 3), (1, 4)]


def test_subtree_candidates_requires_number_anchored_to_parent():
    parent = _subtree_parent("Chapter 1 Introduction", page=10)
    headings = [_subtree_heading("Chapter 1 Introduction", 10, 24.0, True)]
    spans = [_line_span(10, "Chapter 1 Introduction", 24.0, True, top=50)]
    for page in range(10, 15):
        for offset in range(4):
            spans.append(
                _line_span(
                    page,
                    "body filler text for the page",
                    10.0,
                    top=200.0 + offset * 20,
                )
            )
    spans.extend(
        [
            _line_span(11, "1.1 Anchored Section", 16.0),
            _line_span(12, "2.1 Wrong Chapter", 16.0),
            _line_span(13, "1.2 Another Section", 16.0),
        ]
    )
    page_texts = _page_texts_with(
        20,
        {
            10: ["Chapter 1 Introduction"],
            11: ["1.1 Anchored Section"],
            12: ["2.1 Wrong Chapter"],
            13: ["1.2 Another Section"],
        },
    )
    intervals, _ = _subtree_inputs(page_texts, spans, parent, headings)
    assert [candidate.key for candidate in intervals[0]] == [(1, 1), (1, 2)]


@pytest.mark.parametrize(
    "label",
    [
        "Figure",
        "Table",
        "Listing",
        "Equation",
        "Theorem",
        "Lemma",
        "Example",
        "Exercise",
        "Box",
    ],
)
def test_subtree_candidates_rejects_caption_and_environment_labels(label: str):
    parent = _subtree_parent("Chapter 1 Introduction", page=10)
    headings = [_subtree_heading("Chapter 1 Introduction", 10, 24.0, True)]
    spans = [_line_span(10, "Chapter 1 Introduction", 24.0, True, top=50)]
    for page in range(10, 14):
        for offset in range(4):
            spans.append(
                _line_span(
                    page, "body filler text for the page", 10.0, top=200.0 + offset * 20
                )
            )
    spans.append(_line_span(11, f"1.1 {label} 2.1 Something", 16.0))
    page_texts = _page_texts_with(
        20, {10: ["Chapter 1 Introduction"], 11: [f"1.1 {label} 2.1 Something"]}
    )
    intervals, _ = _subtree_inputs(page_texts, spans, parent, headings)
    assert intervals[0] == []


def test_exercise_marker_reads_short_standalone_headings():
    assert enrich._exercise_marker("Exercises") == ()
    assert enrich._exercise_marker("PROBLEMS") == ()
    assert enrich._exercise_marker("1.2 Exercises") == (1, 2)
    assert enrich._exercise_marker("Problems for Section 1.1") == ()
    assert enrich._exercise_marker("exercises help students build skills.") is None
    assert (
        enrich._exercise_marker(
            "problems in each chapter and often involve calculus, multipliers"
        )
        is None
    )


def test_in_environment_blocks_only_under_the_marker():
    markers: list[tuple[int, float, tuple[int, ...], tuple[float, int]]] = [
        (10, 100.0, (1, 2), enrich._tier_rank((16.0, False)))
    ]
    inside = _candidate("1.2.1 Deeper", 11)
    following = _candidate("1.3 Next", 12)
    assert enrich._in_environment(markers, inside)
    assert not enrich._in_environment(markers, following)


def test_in_environment_ignores_marker_below_candidate_tier():
    markers: list[tuple[int, float, tuple[int, ...], tuple[float, int]]] = [
        (10, 100.0, (1, 2), enrich._tier_rank((12.0, False)))
    ]
    assert not enrich._in_environment(markers, _candidate("1.2.1 Deeper", 11))


def test_subtree_title_quality_rejects_prose_and_math():
    assert enrich._subtree_title_quality("1.1 Good Heading", 4)
    assert not enrich._subtree_title_quality("1.1 this is lowercase prose", 4)
    assert not enrich._subtree_title_quality(
        "1.1 One two three four five six seven eight nine ten eleven", 4
    )
    assert not enrich._subtree_title_quality("1.1 Energy = mass", 4)


def test_plan_subtree_skips_numbers_already_in_the_tree():
    parent = _subtree_parent("Chapter 1 Introduction", page=10)
    parent["children"] = [
        {"title": "1.2 Existing", "page_number": 12, "confidence": 0.9, "children": []}
    ]
    intervals = [[_candidate("1.1 New", 11), _candidate("1.2 Existing", 12)]]
    plan = enrich._plan_subtree(
        [(parent, 1)], intervals, [[]], set(), {(1, 2)}, {}, (16.0, False), 3, 0.8
    )
    assert [candidate.key for _, candidate, _ in plan] == [(1, 1)]


def test_plan_subtree_skips_titles_already_on_the_page():
    parent = _subtree_parent("Chapter 1 Introduction", page=10)
    intervals = [[_candidate("1.1 New", 11)]]
    plan = enrich._plan_subtree(
        [(parent, 1)],
        intervals,
        [[]],
        set(),
        set(),
        {enrich._normalize_title("1.1 New"): {11}},
        (16.0, False),
        3,
        0.8,
    )
    assert plan == []


def test_plan_subtree_requires_printed_depth_for_two_level_numbers():
    parent = _subtree_parent("Chapter 1 Introduction", page=10)
    parent["children"] = [
        {"title": "1.1 Anchor", "page_number": 11, "confidence": 0.9, "children": []}
    ]
    intervals = [[_candidate("1.1.1 Deeper", 12)]]
    without = enrich._plan_subtree(
        [(parent, 1)], intervals, [[]], set(), set(), {}, (16.0, False), 3, 0.8
    )
    with_printed = enrich._plan_subtree(
        [(parent, 1)], intervals, [[]], {(1, 1, 1)}, set(), {}, (16.0, False), 3, 0.8
    )
    assert without == []
    assert [candidate.key for _, candidate, _ in with_printed] == [(1, 1, 1)]


def test_plan_subtree_respects_max_depth():
    parent = _subtree_parent("Chapter 1 Introduction", page=10)
    intervals = [[_candidate("1.1 Section", 11)]]
    assert (
        enrich._plan_subtree(
            [(parent, 2)], intervals, [[]], set(), set(), {}, (16.0, False), 2, 0.8
        )
        == []
    )


def test_induce_subtree_attaches_children_beneath_parent():
    parents = [
        _subtree_parent(f"Chapter {index} Introduction", page=10 * index)
        for index in (1, 2, 3)
    ]
    spans = []
    headings = []
    page_texts = _page_texts_with(40, {})
    for index, parent in enumerate(parents, start=1):
        page = parent["page_number"]
        headings.append(_subtree_heading(parent["title"], page, 24.0, True))
        spans.append(_line_span(page, parent["title"], 24.0, True, top=50))
        page_texts[page - 1] = parent["title"] + "\n"
        for offset in range(4):
            spans.append(
                _line_span(
                    page, "body filler text for the page", 10.0, top=200.0 + offset * 20
                )
            )
        for delta in (1, 2):
            title = f"{index}.{delta} Section"
            spans.append(_line_span(page + delta, title, 16.0))
            page_texts[page + delta - 1] = title + "\n"
    added, summary = enrich.induce_subtree(
        parents, spans, page_texts, set(), headings, [], 3, 0.8
    )
    assert [node["title"] for node in added] == [
        "1.1 Section",
        "1.2 Section",
        "2.1 Section",
        "2.2 Section",
        "3.1 Section",
        "3.2 Section",
    ]
    assert [child["title"] for child in parents[0]["children"]] == [
        "1.1 Section",
        "1.2 Section",
    ]
    assert summary["tier"] == [16.0, False]


def _numbered_pdf(tmp_path: Path, count: int = 8) -> Path:
    path = tmp_path / "numbered.pdf"
    pdf = pikepdf.Pdf.new()
    for _ in range(count):
        pdf.add_blank_page(page_size=(612, 792))
    pdf.Root["/PageLabels"] = pikepdf.Dictionary(
        {
            "/Nums": pikepdf.Array(
                [0, pikepdf.Dictionary({"/S": pikepdf.Name("/D"), "/St": 1})]
            )
        }
    )
    pdf.save(path)
    pdf.close()
    return path


def _subtree_book_texts() -> list[str]:
    pages = [f"page {index} prose without entries\n" for index in range(1, 9)]
    pages[0] = (
        "CONTENTS\n"
        "1 Alpha . . . . . . . . 3\n"
        "2 Beta . . . . . . . . 5\n"
        "3 Gamma . . . . . . . . 7\n"
    )
    pages[2] = "1 Alpha\nbody text for alpha\n"
    pages[3] = "1.1 First Section\nbody text for first\n"
    pages[4] = "2 Beta\nbody text for beta\n"
    pages[5] = "2.1 Second Section\nbody text for second\n"
    pages[6] = "3 Gamma\nbody text for gamma\n"
    pages[7] = "3.1 Third Section\nbody text for third\n"
    return pages


def _subtree_book_xml() -> str:
    pages = []
    for number in range(1, 9):
        body = '<fontspec id="0" size="10" family="Body"/>'
        heading = {
            3: ("1 Alpha", 24),
            5: ("2 Beta", 24),
            7: ("3 Gamma", 24),
            4: ("1.1 First Section", 16),
            6: ("2.1 Second Section", 16),
            8: ("3.1 Third Section", 16),
        }.get(number)
        if heading is not None:
            body += f'<fontspec id="1" size="{heading[1]}" family="Body"/>'
            body += f'<text top="50" left="10" width="100" font="1">{heading[0]}</text>'
        for offset in range(4):
            top = 200 + offset * 20
            body += (
                f'<text top="{top}" left="10" width="100" font="0">'
                f"body text {offset}</text>"
            )
        pages.append(_page(number, body))
    return _span_xml(pages)


def test_collect_enrich_induces_numbered_subtree(monkeypatch, tmp_path: Path):
    pdf = _numbered_pdf(tmp_path)
    _patch_pipeline(monkeypatch, _subtree_book_texts(), _subtree_book_xml())
    result = enrich.collect_enrich(pdf)
    info = result["stats"]["subtree_induced"]
    assert info is not None
    assert info["tier"] == [16.0, False]
    assert [entry["title"] for entry in info["added"]] == [
        "1.1 First Section",
        "2.1 Second Section",
        "3.1 Third Section",
    ]
    roots = result["entries"]
    assert [root["title"] for root in roots] == ["1 Alpha", "2 Beta", "3 Gamma"]
    assert [child["title"] for child in roots[0]["children"]] == ["1.1 First Section"]
    assert all(
        child["page_number"] == root["page_number"] + 1
        for root, child in zip(
            roots, [root["children"][0] for root in roots], strict=True
        )
    )


def test_collect_enrich_subtree_respects_max_depth(monkeypatch, tmp_path: Path):
    pdf = _numbered_pdf(tmp_path)
    _patch_pipeline(monkeypatch, _subtree_book_texts(), _subtree_book_xml())
    result = enrich.collect_enrich(pdf, max_depth=1)
    info = result["stats"]["subtree_induced"]
    assert info is not None and info["added"] == []
    assert all(not root["children"] for root in result["entries"])


def test_collect_enrich_skips_subtree_on_degenerate_spans(
    monkeypatch, sample_pdf_with_toc: Path
):
    monkeypatch.setattr(_shared, "_require", lambda name: None)
    monkeypatch.setattr(
        sources, "read_page_text", lambda path, *args, **kwargs: ["", "text"]
    )
    monkeypatch.setattr(
        sources, "read_spans", lambda path, *args, **kwargs: _ocr_spans()
    )
    calls: list[int] = []

    def fake_induce_subtree(*args, **kwargs):
        calls.append(1)
        return [], {}

    monkeypatch.setattr(subtree, "induce_subtree", fake_induce_subtree)
    enrich.collect_enrich(sample_pdf_with_toc)
    assert calls == []


# ---------------------------------------------------------------------------
# Provenance-tiered confidence
# ---------------------------------------------------------------------------


def _reconciled_record(
    title: str = "Sorting Algorithms",
    page: int = 3,
    similarity: float = 0.95,
    mapping: str = "page-labels",
) -> dict:
    return {
        "title": title,
        "page_number": page,
        "level": 1,
        "confidence": 0.5,
        "evidence": {
            "page_mapping": mapping,
            "title_similarity": similarity,
            "level_source": "toc-prefix",
            "toc_level": 1,
            "heading_level": 1,
        },
    }


def test_apply_record_provenance_confirms_body_match():
    record = _reconciled_record(title="Sorting Algorithms Overview")
    pages = ["", "", "Sorting Algorithms Overview\nbody\n"]
    enrich._apply_record_provenance([record], pages, False, 3)
    evidence = record["evidence"]
    assert evidence["provenance"] == confidence.RECONCILED_CONFIRMED
    assert evidence["body_confirmed"] is True
    assert (
        record["confidence"]
        == confidence.CALIBRATION[confidence.RECONCILED_CONFIRMED][0]
    )
    assert record["level_confidence"] >= 0.8


def test_apply_record_provenance_maps_without_body_match():
    record = _reconciled_record(similarity=0.92)
    pages = ["", "", "unrelated body text\n"]
    enrich._apply_record_provenance([record], pages, False, 3)
    assert record["evidence"]["provenance"] == confidence.RECONCILED_MAPPED
    assert record["evidence"]["body_confirmed"] is False
    assert record["confidence"] >= 0.8


def test_apply_record_provenance_marks_unmapped_low():
    record = _reconciled_record(mapping="none")
    enrich._apply_record_provenance([record], ["", "", "text"], False, 3)
    assert record["evidence"]["provenance"] == confidence.RECONCILED_MAPPED
    assert record["evidence"]["calibration_bucket"] == 2
    assert record["confidence"] < 0.8


def _snap_record(printed: int, page: int, similarity: float = 0.9) -> dict:
    return {
        "title": f"Chapter {printed}",
        "page_number": page,
        "level": 1,
        "confidence": 0.1,
        "evidence": {
            "printed_page": str(printed),
            "page_mapping": "printed-numbers",
            "title_similarity": similarity,
            "level_source": "toc-indent",
            "toc_level": 1,
            "heading_level": None,
        },
    }


def test_apply_record_provenance_snaps_against_book_median_offset():
    records = [_snap_record(10, 20), _snap_record(11, 21), _snap_record(12, 22)]
    isolated = _snap_record(13, 40)
    records.append(isolated)
    enrich._apply_record_provenance(records, ["body"] * 50, True, 3)
    # The middle record has consistent siblings on both sides.
    assert records[1]["evidence"]["provenance"] == confidence.SNAPPED_CONSISTENT
    assert records[1]["evidence"]["calibration_bucket"] == 0
    for record in (records[0], records[2]):
        assert record["evidence"]["provenance"] == confidence.SNAPPED_CONSISTENT
        assert record["evidence"]["calibration_bucket"] == 1
    assert isolated["evidence"]["provenance"] == confidence.SNAPPED_ISOLATED
    assert isolated["confidence"] < 0.8


def test_apply_record_provenance_near_unbracketed_snap():
    records = [
        _snap_record(10, 20),
        _snap_record(11, 21),
        _snap_record(12, 22),
    ]
    near = _snap_record(30, 41, similarity=0.95)
    enrich._apply_record_provenance(records + [near], ["body"] * 60, True, 3)
    assert near["evidence"]["provenance"] == confidence.SNAPPED_CONSISTENT
    assert near["evidence"]["calibration_bucket"] == 1
    assert near["confidence"] >= 0.8


def test_heading_records_cap_degenerate_fallback():
    headings = [
        enrich.Heading("CHAPTER I.", 1, 1, 1.0, False, 0.5),
        enrich.Heading("CHAPTER II.", 2, 1, 1.0, False, 0.5),
    ]
    records = enrich._heading_records(
        headings, ["CHAPTER I.\nbody", "CHAPTER II.\nbody"], 3, digital=False
    )
    assert records
    for record in records:
        assert record["evidence"]["provenance"] == (
            confidence.HEADING_FALLBACK_UNSTRUCTURED
        )
        assert record["confidence"] < 0.5


def test_heading_records_cohort_digital_cadence():
    headings = [
        enrich.Heading("1 Alpha", 1, 1, 20.0, False, 0.8),
        enrich.Heading("2 Beta", 2, 1, 20.0, False, 0.8),
    ]
    records = enrich._heading_records(
        headings,
        ["1 Alpha\nbody", "2 Beta\nbody"],
        3,
        digital=True,
        total_pages=10,
    )
    assert records
    for record in records:
        assert record["evidence"]["provenance"] == (confidence.HEADING_COHORT_DIGITAL)


def test_build_entry_tree_keeps_level_confidence():
    records = [
        {
            "title": "A",
            "page_number": 1,
            "level": 1,
            "confidence": 0.9,
            "level_confidence": 0.42,
            "evidence": {},
        }
    ]
    tree = enrich.build_entry_tree(records, 3)
    assert tree[0]["level_confidence"] == 0.42


def test_level_confidence_never_prunes():
    tree = [
        {
            "title": "A",
            "page_number": 1,
            "confidence": 0.9,
            "level_confidence": 0.05,
            "children": [],
            "evidence": {},
        }
    ]
    assert [entry["title"] for entry in enrich.prune_entries(tree, 0.8)] == ["A"]


def test_fill_empty_titles_keeps_the_tree():
    entries: list[dict[str, Any]] = [
        {
            "title": "",
            "page_number": 3,
            "children": [{"title": " ", "page_number": 4, "children": []}],
        }
    ]
    filled: list[str] = []
    enrich._fill_empty_titles(entries, filled)
    assert filled == ["Untitled (page 3)", "Untitled (page 4)"]
    assert entries[0]["children"][0]["title"] == "Untitled (page 4)"
