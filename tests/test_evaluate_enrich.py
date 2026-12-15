import importlib.util
from pathlib import Path
from typing import Any

import pytest

HARNESS_PATH = Path(__file__).resolve().parents[1] / "tools" / "evaluate-enrich.py"


@pytest.fixture(scope="module")
def harness() -> Any:
    spec = importlib.util.spec_from_file_location("evaluate_enrich", HARNESS_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _entry(title: str, page: int, children: list[dict] | None = None) -> dict:
    return {"title": title, "page_number": page, "children": children or []}


def test_level_metric_ignores_unmatched_part(harness: Any):
    reference = [
        _entry(
            "Part One",
            1,
            [
                _entry(
                    "Chapter 1",
                    10,
                    [_entry("Section 1.1", 12)],
                )
            ],
        )
    ]
    proposed = [
        _entry(
            "Chapter 1",
            10,
            [_entry("Section 1.1", 12)],
        )
    ]
    prop = harness.flatten(proposed)
    ref = harness.flatten(reference)
    matched = harness.match_entries(prop, ref, tolerance=1)
    assert len(matched) == 2
    assert harness.level_matches(matched, prop, ref) == 2


def test_level_metric_detects_real_hierarchy_difference(harness: Any):
    reference = [
        _entry("Chapter 1", 10),
        _entry("Section 1.1", 12),
    ]
    proposed = [
        _entry(
            "Chapter 1",
            10,
            [_entry("Section 1.1", 12)],
        )
    ]
    prop = harness.flatten(proposed)
    ref = harness.flatten(reference)
    matched = harness.match_entries(prop, ref, tolerance=1)
    assert len(matched) == 2
    assert harness.level_matches(matched, prop, ref) == 1


def test_headings_only_flag_is_forwarded(harness: Any, monkeypatch):
    captured: dict = {}

    def fake_collect(path: Path, **kwargs: Any) -> dict:
        captured.update(kwargs)
        return {
            "entries": [],
            "toc_pages": [],
            "page_mapping": {"source": "none"},
        }

    monkeypatch.setattr(harness.enrich, "collect_enrich", fake_collect)
    monkeypatch.setattr(
        harness,
        "read_toc",
        lambda path: [{"title": "A", "page_number": 1, "children": []}],
    )
    args = harness.parse_args(["--headings-only", "book.pdf"])
    harness.evaluate_book(Path("book.pdf"), args)
    assert captured["headings_only"] is True


def test_subtree_audit_measures_induced_entries(harness: Any, monkeypatch):
    def fake_collect(path: Path, **kwargs: Any) -> dict:
        return {
            "entries": [],
            "toc_pages": [],
            "page_mapping": {"source": "page-labels"},
            "stats": {
                "subtree_induced": {
                    "parents": 4,
                    "chapters": 4,
                    "tier": [16.0, False],
                    "added": [
                        {"title": "1.1 Section", "page_number": 11},
                        {"title": "1.2 Unlisted", "page_number": 12},
                    ],
                }
            },
        }

    monkeypatch.setattr(harness.enrich, "collect_enrich", fake_collect)
    monkeypatch.setattr(
        harness,
        "read_toc",
        lambda path: [
            {
                "title": "Chapter 1",
                "page_number": 10,
                "children": [
                    {"title": "1.1 Section", "page_number": 11, "children": []}
                ],
            }
        ],
    )
    args = harness.parse_args(["--diagnostics", "book.pdf"])
    record = harness.evaluate_book(Path("book.pdf"), args)
    assert record["subtree_audit"] == {
        "total": 2,
        "matched": 1,
        "parents": 4,
        "chapters": 4,
        "tier": [16.0, False],
    }


def test_link_metric_still_uses_page_distance(harness: Any):
    reference = [_entry("Chapter 1", 10)]
    proposed = [_entry("Chapter 1", 14)]
    prop = harness.flatten(proposed)
    ref = harness.flatten(reference)
    matched = harness.match_entries(prop, ref, tolerance=1)
    assert len(matched) == 1
    assert matched[0][3] == 4
    assert harness.level_matches(matched, prop, ref) == 1
    assert harness.complete_matches(matched, prop, ref, 1) == 0


def test_match_entries_uses_cached_features(harness: Any):
    proposed = [
        _entry("1 Fundamentals", 10),
        _entry("Sorting", 30),
    ]
    reference = [
        _entry("CHAPTER 1 Fundamentals", 11),
        _entry("2 Sorting", 31),
        _entry("Index", 90),
    ]
    prop = harness.flatten(proposed)
    ref = harness.flatten(reference)
    matched = harness.match_entries(prop, ref, tolerance=1)
    assert sorted((p, r) for p, r, _, _ in matched) == [(0, 0), (1, 1)]


def test_parse_args_defaults_for_jobs_and_cache(harness: Any, tmp_path: Path):
    args = harness.parse_args([str(tmp_path / "a.pdf")])
    assert args.jobs == 1
    assert args.no_cache is False
    assert args.cache_dir is None


def test_parse_args_accepts_jobs_and_cache_options(harness: Any, tmp_path: Path):
    args = harness.parse_args(
        [
            "-j",
            "3",
            "--no-cache",
            "--cache-dir",
            str(tmp_path),
            str(tmp_path / "a.pdf"),
        ]
    )
    assert args.jobs == 3
    assert args.no_cache is True
    assert args.cache_dir == tmp_path


def test_evaluate_safe_reports_errors_without_raising(harness: Any, tmp_path: Path):
    args = harness.parse_args([str(tmp_path)])
    record, error = harness.evaluate_safe((tmp_path / "missing.pdf", args))
    assert record is None
    assert error is not None
    assert "missing.pdf" in error


ICDAR_XML = """<?xml version="1.0" encoding="UTF-8"?>
<bs-submission>
<book>
<bookid>AAA</bookid>
<toc-entry title="Part One" page="1">
<toc-entry title="Chapter 1" page="5"/>
<toc-entry title="Chapter 2" page="9">
<toc-entry title="Section 2.1" page="10"/>
</toc-entry>
</toc-entry>
<toc-section page="12"/>
<toc-entry title="No page"/>
<toc-entry title="Orphan">
<toc-entry title="Promoted Child" page="20"/>
</toc-entry>
<toc-entry title="Index" page="99"/>
</book>
</bs-submission>
"""


def test_parse_icdar_ground_truth_nesting(harness: Any, tmp_path: Path):
    xml = tmp_path / "groundtruth.xml"
    xml.write_text(ICDAR_XML)
    books = harness.parse_icdar_ground_truth(xml)
    flat = harness.flatten(books["AAA"])
    titles = [entry["title"] for entry in flat]
    assert titles == [
        "Part One",
        "Chapter 1",
        "Chapter 2",
        "Section 2.1",
        "Promoted Child",
        "Index",
    ]
    levels = {entry["title"]: entry["level"] for entry in flat}
    assert levels["Part One"] == 1
    assert levels["Chapter 2"] == 2
    assert levels["Section 2.1"] == 3
    assert levels["Promoted Child"] == 1


def test_evaluate_book_uses_icdar_ground_truth(
    harness: Any, tmp_path: Path, monkeypatch
):
    xml = tmp_path / "groundtruth.xml"
    xml.write_text(ICDAR_XML)

    def fake_collect(path: Path, **kwargs: Any) -> dict:
        return {
            "entries": [_entry("Part One", 1)],
            "toc_pages": [2],
            "page_mapping": {"source": "labels"},
        }

    monkeypatch.setattr(harness.enrich, "collect_enrich", fake_collect)
    args = harness.parse_args(["--icdar-xml", str(xml), str(tmp_path)])
    record = harness.evaluate_book(tmp_path / "AAA.pdf", args)
    assert record is not None
    assert record["reference"] == 6
    assert record["proposed"] == 1
    assert record["title"] == 1


def test_evaluate_book_skips_unknown_icdar_book(
    harness: Any, tmp_path: Path, monkeypatch
):
    xml = tmp_path / "groundtruth.xml"
    xml.write_text(ICDAR_XML)
    monkeypatch.setattr(
        harness.enrich,
        "collect_enrich",
        lambda path, **kwargs: {
            "entries": [],
            "toc_pages": [],
            "page_mapping": {"source": "none"},
        },
    )
    args = harness.parse_args(["--icdar-xml", str(xml), str(tmp_path)])
    assert harness.evaluate_book(tmp_path / "BBB.pdf", args) is None


def test_fuzzy_normalize_strips_leading_labels(harness: Any):
    assert harness.fuzzy_normalize("Chapter 1 Fundamentals") == "fundamentals"
    assert harness.fuzzy_normalize("1.2 Sorting") == "sorting"
    assert harness.fuzzy_normalize("I. Introduction") == "introduction"
    assert harness.fuzzy_normalize("Part IV. The End") == "the end"


def test_fuzzy_normalize_keeps_real_words(harness: Any):
    assert harness.fuzzy_normalize("The I Ching") == "the i ching"
    assert harness.fuzzy_normalize("I Am Legend") == "i am legend"


def test_levenshtein_similarity(harness: Any):
    assert harness._levenshtein_similarity("sorting", "sorting") == 1.0
    assert harness._levenshtein_similarity("kitten", "sitting") == pytest.approx(
        1 - 3 / 7
    )
    assert harness._levenshtein_similarity("", "") == 0.0


def test_token_f1(harness: Any):
    left = frozenset(["alpha", "beta"])
    right = frozenset(["alpha", "gamma"])
    assert harness._token_f1(left, right) == pytest.approx(0.5)
    assert harness._token_f1(left, frozenset()) == 0.0


def test_match_entries_fuzzy_is_one_to_one(harness: Any):
    proposed = [_entry("Introduction", 5), _entry("Introduction", 6)]
    reference = [_entry("Introduction", 5)]
    matched = harness.match_entries_fuzzy(proposed, reference, tolerance=1)
    assert len(matched) == 1
    assert matched[0][:2] == (0, 0)


def test_match_entries_fuzzy_ignores_prefix_convention(harness: Any):
    proposed = [_entry("1 Overview", 10)]
    reference = [_entry("CHAPTER 1 Overview", 10)]
    assert harness.match_entries_fuzzy(proposed, reference, tolerance=1)


def test_max_fuzzy_overlap_uses_levenshtein(harness: Any):
    proposed = [_entry("Probabilty and Statistics", 1)]
    reference = [_entry("Probability and Statistics", 1)]
    assert harness.max_fuzzy_overlap(proposed, reference) >= 0.9


def test_max_fuzzy_overlap_empty_is_zero(harness: Any):
    assert harness.max_fuzzy_overlap([], [_entry("A", 1)]) == 0.0


def test_monotonic_ratio(harness: Any):
    assert harness.monotonic_ratio([]) == 1.0
    assert harness.monotonic_ratio([_entry("A", 3), _entry("B", 1)]) == 0.0
    assert (
        harness.monotonic_ratio([_entry("A", 1), _entry("B", 1), _entry("C", 2)]) == 1.0
    )
    assert (
        harness.monotonic_ratio([_entry("A", 2), _entry("B", 1), _entry("C", 3)]) == 0.5
    )


def _funnel(**overrides: Any) -> dict:
    funnel = {
        "detected_toc_pages": 3,
        "parsed_count": 10,
        "post_map_count": 9,
        "post_conf_count": 8,
        "proposed_count": 6,
        "reference_count": 10,
        "max_fuzzy_title_overlap": 0.2,
        "monotonic_ratio": 1.0,
        "first_toc_header": "",
        "toc_source_ratio": 1.0,
        "mapped_to_parsed_ratio": 1.0,
        "non_toc_list_hit": False,
        "raw_parsed_monotonic_ratio": 1.0,
        "len_ratio": 1.0,
        "internal_digit_ratio": 0.0,
        "max_token_containment": 0.0,
        "empty_folded_ref_ratio": 0.0,
    }
    funnel.update(overrides)
    return funnel


def test_zero_score_bucket_partitions(harness: Any):
    assert harness.zero_score_bucket(_funnel(parsed_count=5, post_conf_count=0)) == "a"
    assert (
        harness.zero_score_bucket(
            _funnel(post_conf_count=20, reference_count=5, monotonic_ratio=0.2)
        )
        == "b"
    )
    assert harness.zero_score_bucket(_funnel(max_fuzzy_title_overlap=0.7)) == "c"
    assert harness.zero_score_bucket(_funnel(max_fuzzy_title_overlap=0.3)) == "d"


def test_recall_bucket_partitions(harness: Any):
    base = {
        "fuzzy_matched": False,
        "detected_toc": True,
        "post_conf_count": 8,
        "proposed_count": 6,
        "parsed_count": 10,
        "parsed_depth": 2,
        "reference_depth": 1,
    }
    assert harness.recall_bucket(**{**base, "fuzzy_matched": True}) == 4
    assert harness.recall_bucket(**{**base, "detected_toc": False}) == 1
    assert (
        harness.recall_bucket(**{**base, "detected_toc": False, "post_conf_count": 6})
        == 3
    )
    assert harness.recall_bucket(**{**base, "parsed_depth": 0}) == 2
    assert harness.recall_bucket(**base) == 3


def test_evaluate_book_diagnostics_funnel(harness: Any, monkeypatch):
    def fake_collect(path: Path, **kwargs: Any) -> dict:
        return {
            "entries": [_entry("Introduction", 5)],
            "toc_pages": [2, 3],
            "page_mapping": {"source": "printed-numbers"},
            "stats": {
                "parsed_entries": 4,
                "parsed_depth": 0,
                "mapped_entries": 3,
                "matched": 2,
                "kept": 1,
            },
        }

    monkeypatch.setattr(harness.enrich, "collect_enrich", fake_collect)
    monkeypatch.setattr(
        harness,
        "read_toc",
        lambda path: [
            _entry("Introduction", 5),
            _entry("Appendix", 20),
        ],
    )
    args = harness.parse_args(["--diagnostics", "book.pdf"])
    record = harness.evaluate_book(Path("book.pdf"), args)
    assert record is not None
    assert record["bookid"] == "book"
    assert record["title_fuzzy"] == 1
    funnel = record["funnel"]
    assert funnel["detected_toc_pages"] == 2
    assert funnel["parsed_count"] == 4
    assert funnel["post_map_count"] == 3
    assert funnel["post_conf_count"] == 2
    assert funnel["proposed_count"] == 1
    assert funnel["reference_count"] == 2
    # One reference is matched, the other is missed with a shallow parsed ToC.
    assert record["recall_buckets"] == [0, 1, 0, 0]


def test_default_mode_has_no_diagnostics_fields(harness: Any, monkeypatch):
    monkeypatch.setattr(
        harness.enrich,
        "collect_enrich",
        lambda path, **kwargs: {
            "entries": [_entry("Introduction", 5)],
            "toc_pages": [2],
            "page_mapping": {"source": "none"},
        },
    )
    monkeypatch.setattr(harness, "read_toc", lambda path: [_entry("Introduction", 5)])
    args = harness.parse_args(["book.pdf"])
    record = harness.evaluate_book(Path("book.pdf"), args)
    assert record is not None
    assert record["funnel"] is None
    assert record["recall_buckets"] is None
    assert "title_fuzzy" not in "\n".join(harness.render_book(record, verbose=False))


def _record(**overrides: Any) -> dict:
    record = {
        "name": "book.pdf",
        "bookid": "book",
        "proposed": 10,
        "reference": 20,
        "title": 5,
        "link": 4,
        "level": 3,
        "complete": 3,
        "title_fuzzy": 6,
        "funnel": _funnel(),
        "recall_buckets": None,
    }
    record.update(overrides)
    return record


def test_render_aggregate_default_is_unchanged(harness: Any):
    lines = harness.render_aggregate([_record()])
    assert lines[0] == ""
    assert lines[2] == "  metric          P       R      F1"
    assert lines[3].startswith("  title")
    assert "Per-book dispersion" in "\n".join(lines)
    assert not any("title_fuzzy" in line for line in lines)


def test_render_aggregate_diagnostics_appends_rows(harness: Any):
    lines = harness.render_aggregate([_record()], diagnostics=True)
    text = "\n".join(lines)
    assert "title_fuzzy" in text
    assert "link | title   0.800" in text
    assert "level | title  0.600" in text
    assert "Zero-title books: 0" in text


def test_render_aggregate_zero_partition_and_recall(harness: Any):
    records = [
        _record(
            bookid="zero-a", title=0, funnel=_funnel(parsed_count=5, post_conf_count=0)
        ),
        _record(bookid="zero-c", title=0, funnel=_funnel(max_fuzzy_title_overlap=0.8)),
        _record(bookid="ok", title=3, recall_buckets=[1, 2, 3, 4]),
    ]
    lines = harness.render_aggregate(records, diagnostics=True)
    text = "\n".join(lines)
    assert "Zero-title books: 2" in text
    assert "(a) mapping or confidence cascade: 1  [zero-a]" in text
    assert "(c) OCR noise or prefix mismatch: 1  [zero-c]" in text
    assert "Recall decomposition (missed reference entries: 10)" in text
    assert "(1) no printed ToC, heading proposals pruned: 1" in text
    assert "(4) fuzzy match, strict title tier failed: 4" in text


def test_pages_monotonic_ratio_skips_unknown(harness: Any):
    assert harness.pages_monotonic_ratio([]) == 1.0
    assert harness.pages_monotonic_ratio([None, None]) == 1.0
    assert harness.pages_monotonic_ratio([1, 2, None, 1]) == 1.0
    assert harness.pages_monotonic_ratio([2, 1, None, 3]) == 0.0
    assert harness.pages_monotonic_ratio([3, 3, 4]) == 1.0


def test_non_toc_list_header(harness: Any):
    assert harness.non_toc_list_header("List of Illustrations")
    assert harness.non_toc_list_header("LIST OF PLATES")
    assert harness.non_toc_list_header("Index")
    assert not harness.non_toc_list_header("Contents")
    assert not harness.non_toc_list_header("Table of Contents")


def test_interior_digit_ratio(harness: Any):
    assert harness.has_interior_digit("Getting Started 12 Next Chapter 34")
    assert not harness.has_interior_digit("Chapter 12")
    assert harness.interior_digit_ratio(["A 12 B 34", "Chapter 1"]) == 0.5
    assert harness.interior_digit_ratio([]) == 0.0


def test_title_length_ratio_and_containment(harness: Any):
    proposed = [_entry("Sorting", 1), _entry("Graphs", 2)]
    reference = [_entry("Sorting Algorithms", 1), _entry("Graphs", 2)]
    assert harness.title_length_ratio(proposed, reference) == pytest.approx(6.5 / 12)
    assert harness.max_token_containment(proposed, reference) == 1.0
    assert harness.title_length_ratio([], reference) == 0.0


def test_empty_folded_ratio(harness: Any):
    entries = [_entry("第一章", 1), _entry("Introduction", 2)]
    assert harness.empty_folded_ratio(entries) == 0.5
    assert harness.empty_folded_ratio([]) == 0.0


def test_has_hierarchical_number(harness: Any):
    assert harness.has_hierarchical_number("1.2 Sorting")
    assert harness.has_hierarchical_number("Chapter 2.3 Graphs")
    assert not harness.has_hierarchical_number("Chapter 2")
    assert not harness.has_hierarchical_number("Sorting 1.2")


def test_zero_score_bucket_v2_splits_no_toc_first(harness: Any):
    assert (
        harness.zero_score_bucket_v2(
            {"funnel": _funnel(detected_toc_pages=0, parsed_count=0)}
        )
        == "0"
    )


def test_zero_score_bucket_v2_new_counters(harness: Any):
    assert (
        harness.zero_score_bucket_v2(
            {"funnel": _funnel(parsed_count=10, mapped_to_parsed_ratio=0.1)}
        )
        == "a"
    )
    assert (
        harness.zero_score_bucket_v2(
            {
                "funnel": _funnel(
                    first_toc_header="List of Plates", non_toc_list_hit=True
                )
            }
        )
        == "b"
    )
    assert (
        harness.zero_score_bucket_v2(
            {"funnel": _funnel(parsed_count=10, raw_parsed_monotonic_ratio=0.4)}
        )
        == "b"
    )
    assert (
        harness.zero_score_bucket_v2({"funnel": _funnel(empty_folded_ref_ratio=0.8)})
        == "d1"
    )
    assert (
        harness.zero_score_bucket_v2(
            {"funnel": _funnel(len_ratio=2.0, internal_digit_ratio=0.8)}
        )
        == "d2"
    )
    assert (
        harness.zero_score_bucket_v2(
            {"funnel": _funnel(len_ratio=0.4, max_token_containment=0.9)}
        )
        == "d3"
    )
    assert harness.zero_score_bucket_v2({"funnel": _funnel()}) == "d4"


def test_render_aggregate_zero_partition_v2(harness: Any):
    records = [
        _record(
            bookid="zero-0",
            title=0,
            funnel=_funnel(detected_toc_pages=0, parsed_count=0),
        ),
        _record(
            bookid="zero-d2",
            title=0,
            funnel=_funnel(len_ratio=2.0, internal_digit_ratio=0.8),
        ),
    ]
    text = "\n".join(harness.render_aggregate(records, diagnostics=True))
    assert "Zero-title partition v2" in text
    assert "(0) no ToC detected: 1" in text
    assert "(d2) merged multi-column rows: 1" in text


def test_apply_split_filters_by_corpus_section(harness: Any):
    split = {
        "corpora": {
            "icdar": {"dev": ["a", "b"], "holdout": ["c"]},
            "calibre": {"dev": [], "holdout": ["/library/Author/Book One/x.pdf"]},
        }
    }
    paths = [Path("a.pdf"), Path("b.pdf"), Path("c.pdf")]
    assert harness.apply_split(paths, split, "holdout", "icdar") == [Path("c.pdf")]
    assert harness.apply_split(paths, split, "dev", "icdar") == [
        Path("a.pdf"),
        Path("b.pdf"),
    ]
    assert harness.apply_split(paths, split, "holdout", "calibre") == []
    library = [Path("/library/Author/Book One/x.pdf"), Path("/library/Other/y.pdf")]
    assert harness.apply_split(library, split, "holdout", "calibre") == [library[0]]


def _book(bookid: str, title: int, proposed: int, reference: int) -> dict:
    return {
        "bookid": bookid,
        "title": title,
        "proposed": proposed,
        "reference": reference,
    }


def test_dispersion_lines_report_spread(harness: Any):
    records = [
        _book("good", 10, 10, 10),
        _book("bad", 0, 10, 10),
        _book("mid", 5, 10, 10),
    ]
    lines = harness.dispersion_lines(records)
    text = "\n".join(lines)
    # micro F1 = 0.5, so "good" is above and "bad" below.
    assert "books improved  1" in text
    assert "books regressed 1" in text
    assert "macro book F1   0.500" in text
    assert "max single-book precision drop 0.500" in text
