import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pikepdf
import pytest

HARNESS_PATH = Path(__file__).resolve().parents[1] / "tools" / "evaluate-links.py"


@pytest.fixture(scope="module")
def harness() -> Any:
    spec = importlib.util.spec_from_file_location("evaluate_links", HARNESS_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _truth(
    harness: Any,
    rect: tuple[float, float, float, float] = (10.0, 10.0, 20.0, 20.0),
    target: int | None = 2,
    kind: str = "section",
    source: int = 1,
    text: str = "Section 2",
) -> Any:
    return harness.GroundTruthLink(
        source_page=source,
        rect=rect,
        target_page=target,
        dest_name=None,
        text=text,
        kind=kind,
    )


def _generated(
    harness: Any,
    rect: tuple[float, float, float, float] = (10.0, 10.0, 20.0, 20.0),
    target: int = 2,
    kind: str = "section",
    source: int = 1,
    text: str = "section 2",
) -> Any:
    return harness.GeneratedLink(
        source_page=source,
        rect=rect,
        target_page=target,
        kind=kind,
        text=text,
    )


# ---------------------------------------------------------------------------
# Rectangle overlap
# ---------------------------------------------------------------------------


def test_overlap_ratio_identical(harness: Any):
    rect = (0.0, 0.0, 10.0, 10.0)
    assert harness.overlap_ratio(rect, rect) == 1.0


def test_overlap_ratio_disjoint(harness: Any):
    assert harness.overlap_ratio((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0


def test_overlap_ratio_uses_smaller_box(harness: Any):
    big = (0.0, 0.0, 100.0, 100.0)
    small = (10.0, 10.0, 20.0, 20.0)
    assert harness.overlap_ratio(big, small) == 1.0


def test_overlap_ratio_partial(harness: Any):
    left = (0.0, 0.0, 10.0, 10.0)
    right = (5.0, 0.0, 15.0, 10.0)
    assert harness.overlap_ratio(left, right) == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


def test_match_requires_same_source_and_target(harness: Any):
    truth = [_truth(harness, target=2)]
    generated = [_generated(harness, target=3)]
    matches, unmatched_generated, unmatched_truth = harness.match_links(
        generated, truth
    )
    assert matches == []
    assert len(unmatched_generated) == 1
    assert len(unmatched_truth) == 1


def test_match_requires_overlap(harness: Any):
    truth = [_truth(harness, rect=(0, 0, 10, 10))]
    generated = [_generated(harness, rect=(50, 50, 60, 60))]
    matches, _, _ = harness.match_links(generated, truth)
    assert matches == []


def test_match_is_one_to_one(harness: Any):
    truth = [_truth(harness)]
    generated = [_generated(harness), _generated(harness)]
    matches, unmatched_generated, unmatched_truth = harness.match_links(
        generated, truth
    )
    assert len(matches) == 1
    assert len(unmatched_generated) == 1
    assert unmatched_truth == []


def test_match_greedy_prefers_best_overlap(harness: Any):
    truth_low = _truth(harness, rect=(0, 0, 10, 10), target=2)
    truth_high = _truth(harness, rect=(0, 0, 10, 10), target=2)
    generated = _generated(harness, rect=(2, 0, 12, 10))
    # Both candidates tie at 0.8 overlap, so index order consumes the first
    # truth entry.
    matches, _, unmatched_truth = harness.match_links(
        [generated], [truth_low, truth_high]
    )
    assert len(matches) == 1
    assert matches[0][1] == 0
    assert len(unmatched_truth) == 1


def test_match_prefers_higher_overlap(harness: Any):
    low = _truth(harness, rect=(5, 0, 25, 10))
    high = _truth(harness, rect=(0, 0, 10, 10))
    generated = _generated(harness, rect=(0, 0, 10, 10))
    matches, _, unmatched_truth = harness.match_links([generated], [low, high])
    assert len(matches) == 1
    assert matches[0][1] == 1
    assert len(unmatched_truth) == 1


# ---------------------------------------------------------------------------
# Kind classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("equation.1.2", "equation"),
        ("cite.Gess2016", "citation"),
        ("section.3", "section"),
        ("subsection.2.1", "section"),
        ("section*.4", "section"),
        ("figure.2", "figure"),
        ("table.1", "table"),
        ("Hfootnote.3", "footnote"),
        ("theorem.2.1", "theorem"),
        ("lem.1", "theorem"),
        ("page.4", "page"),
        ("Item.7", "item"),
        ("unknown.1", "other"),
    ],
)
def test_classify_kind_from_dest_name(harness: Any, name: str, expected: str):
    assert harness.classify_kind(name, "") == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Section 2.1", "section"),
        ("chapter 3", "section"),
        ("Fig. 3", "figure"),
        ("Table 2", "table"),
        ("page 42", "page"),
        ("Eq. (4)", "equation"),
        ("[12]", "citation"),
        ("(4)", "ambiguous"),
        ("Theorem 2", "theorem"),
        ("", "other"),
    ],
)
def test_classify_kind_from_anchor_text(harness: Any, text: str, expected: str):
    assert harness.classify_kind(None, text) == expected


def test_classify_kind_footnote_needs_same_page(harness: Any):
    assert harness.classify_kind(None, "3", 4, 4) == "footnote"
    assert harness.classify_kind(None, "3", 4, 5) == "other"


# ---------------------------------------------------------------------------
# Ground-truth filter
# ---------------------------------------------------------------------------


def test_filter_keeps_supported_kinds(harness: Any):
    links = [
        _truth(harness, kind="page", target=3),
        _truth(harness, kind="section", target=4),
        _truth(harness, kind="figure", target=5),
        _truth(harness, kind="table", target=6),
        _truth(harness, kind="equation", target=7),
    ]
    kept, excluded = harness.filter_ground_truth(links)
    assert len(kept) == 5
    assert excluded == {}


def test_filter_drops_unsupported_self_and_unresolved(harness: Any):
    links = [
        _truth(harness, kind="citation"),
        _truth(harness, kind="theorem"),
        _truth(harness, kind="footnote"),
        _truth(harness, kind="other"),
        _truth(harness, kind="section", target=1, source=1),
        _truth(harness, kind="section", target=None),
        _truth(harness, kind="section", target=2),
    ]
    kept, excluded = harness.filter_ground_truth(links)
    assert len(kept) == 1
    assert excluded["citation"] == 1
    assert excluded["theorem"] == 1
    assert excluded["footnote"] == 1
    assert excluded["other"] == 1
    assert excluded["self-reference"] == 1
    assert excluded["unresolved"] == 1


# ---------------------------------------------------------------------------
# Metrics and selection
# ---------------------------------------------------------------------------


def test_prf_zero_denominators(harness: Any):
    assert harness.prf(0, 0, 0) == (0.0, 0.0, 0.0)


def test_prf_values(harness: Any):
    precision, recall, f1 = harness.prf(2, 4, 5)
    assert precision == 0.5
    assert recall == 0.4
    assert f1 == pytest.approx(2 * 0.5 * 0.4 / 0.9)


def test_select_papers_is_deterministic(harness: Any):
    paths = [Path(f"{index:04d}.pdf") for index in range(20)]
    first = harness.select_papers(paths, sample=5, seed=7)
    second = harness.select_papers(paths, sample=5, seed=7)
    assert first == second
    assert len(first) == 5
    assert set(first) <= set(paths)


def test_select_papers_seed_changes_selection(harness: Any):
    paths = [Path(f"{index:04d}.pdf") for index in range(50)]
    assert harness.select_papers(paths, sample=10, seed=1) != harness.select_papers(
        paths, sample=10, seed=2
    )


def test_select_papers_limit_applies_after_sample(harness: Any):
    paths = [Path(f"{index:04d}.pdf") for index in range(20)]
    sampled = harness.select_papers(paths, sample=8, seed=3)
    limited = harness.select_papers(paths, limit=3, sample=8, seed=3)
    assert limited == sampled[:3]


def test_join_words_tightens_punctuation(harness: Any):
    assert harness._join_words(["[", "7", "]", ",", "see"]) == "[7], see"


# ---------------------------------------------------------------------------
# Mismatch dump
# ---------------------------------------------------------------------------


def test_parse_args_dump_mismatches_default(harness: Any):
    args = harness.parse_args([])
    assert args.dump_mismatches is None


def test_parse_args_dump_mismatches_path(harness: Any):
    args = harness.parse_args(["--dump-mismatches", "out/mismatches.jsonl"])
    assert args.dump_mismatches == Path("out/mismatches.jsonl")


def test_mismatch_records_carry_page_text_and_overlaps(harness: Any):
    truth_matched = _truth(harness, target=4, text="Figure 2")
    truth_other = _truth(harness, rect=(50, 50, 60, 60), target=5, text="Table 3")
    generated = _generated(harness, rect=(10, 10, 20, 20), target=3, text="Fig. 2")
    records = harness.mismatch_records(
        "paper",
        [generated],
        [truth_matched, truth_other],
        [truth_matched, truth_other],
        [(0, 0, 1.0)],
        {1: "source page", 3: "target page"},
        0.25,
    )
    assert len(records) == 1
    record = records[0]
    assert record["paper"] == "paper"
    assert record["text"] == "Fig. 2"
    assert record["source_text"] == "source page"
    assert record["target_text"] == "target page"
    assert len(record["overlapping_truth"]) == 1
    overlap = record["overlapping_truth"][0]
    assert overlap["target_page"] == 4
    assert overlap["matched"] is True


def test_mismatch_records_missing_page_text_is_empty(harness: Any):
    generated = _generated(harness, target=9)
    records = harness.mismatch_records("paper", [generated], [], [], [], {}, 0.25)
    assert records[0]["target_text"] == ""
    assert records[0]["overlapping_truth"] == []


def test_write_mismatches_jsonl(harness: Any, tmp_path: Path):
    path = tmp_path / "nested" / "mismatches.jsonl"
    records = [
        {"mismatches": [{"paper": "a", "text": "Fig. 2"}, {"paper": "b"}]},
        {"mismatches": []},
        {"mismatches": [{"paper": "c"}]},
    ]
    assert harness.write_mismatches(path, records) == 3
    lines = path.read_text().splitlines()
    assert len(lines) == 3
    assert [json.loads(line)["paper"] for line in lines] == ["a", "b", "c"]


# ---------------------------------------------------------------------------
# Ground-truth extraction from a synthetic PDF
# ---------------------------------------------------------------------------


def test_extract_ground_truth_resolves_named_destination(
    harness: Any, monkeypatch, tmp_path: Path
):
    path = tmp_path / "named.pdf"
    with pikepdf.Pdf.new() as pdf:
        for _ in range(3):
            pdf.add_blank_page(page_size=(612, 792))
        destination = pikepdf.Array(
            [pdf.pages[1].obj, pikepdf.Name("/XYZ"), 0, 0, None]
        )
        names = pikepdf.Array(
            [
                pikepdf.String("section.2"),
                pikepdf.Dictionary({"/D": destination}),
            ]
        )
        pdf.Root["/Names"] = pikepdf.Dictionary(
            {"/Dests": pikepdf.Dictionary({"/Names": names})}
        )
        annot = pdf.make_indirect(
            pikepdf.Dictionary(
                {
                    "/Type": pikepdf.Name("/Annot"),
                    "/Subtype": pikepdf.Name("/Link"),
                    "/Rect": pikepdf.Array([10, 20, 100, 40]),
                    "/A": pikepdf.Dictionary(
                        {
                            "/S": pikepdf.Name("/GoTo"),
                            "/D": pikepdf.String("section.2"),
                        }
                    ),
                }
            )
        )
        pdf.pages[0].obj["/Annots"] = pikepdf.Array([annot])
        pdf.save(path)
    monkeypatch.setattr(harness, "_word_spans", lambda _path: ({}, {}))
    links = harness.extract_ground_truth(path)
    assert len(links) == 1
    assert links[0].source_page == 1
    assert links[0].target_page == 2
    assert links[0].rect == (10.0, 20.0, 100.0, 40.0)
    assert links[0].kind == "section"


def test_extract_ground_truth_resolves_direct_destination(
    harness: Any, monkeypatch, tmp_path: Path
):
    path = tmp_path / "direct.pdf"
    with pikepdf.Pdf.new() as pdf:
        for _ in range(3):
            pdf.add_blank_page(page_size=(612, 792))
        destination = pikepdf.Array([pdf.pages[2].obj, pikepdf.Name("/Fit")])
        annot = pdf.make_indirect(
            pikepdf.Dictionary(
                {
                    "/Type": pikepdf.Name("/Annot"),
                    "/Subtype": pikepdf.Name("/Link"),
                    "/Rect": pikepdf.Array([5, 6, 7, 8]),
                    "/Dest": destination,
                }
            )
        )
        pdf.pages[0].obj["/Annots"] = pikepdf.Array([annot])
        pdf.save(path)
    monkeypatch.setattr(harness, "_word_spans", lambda _path: ({}, {}))
    links = harness.extract_ground_truth(path)
    assert len(links) == 1
    assert links[0].target_page == 3


# ---------------------------------------------------------------------------
# Adjudication: anchors, pre-verification and the frozen ledger
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "anchor", "number"),
    [
        ("Fig. 3", "figure 3", "3"),
        ("FIGURE 2", "figure 2", "2"),
        ("Table I", "table 1", "I"),
        ("Section IV", "section 4", "IV"),
        ("section 2.3", "section 2.3", "2.3"),
        ("appendix C", "appendix c", "C"),
        ("page 42", "page 42", "42"),
        ("", "unknown", None),
    ],
)
def test_canonical_anchor(harness: Any, text: str, anchor: str, number: str | None):
    assert harness.canonical_anchor(text) == (anchor, number)


def test_pre_adjudicate_accepts_caption_on_target_page(harness: Any):
    text = "Intro\nFigure 3: The pipeline\nmore"
    assert harness.pre_adjudicate("figure", "3", text) == (
        "true_positive",
        "caption-match",
    )


def test_pre_adjudicate_accepts_roman_caption_number(harness: Any):
    assert harness.pre_adjudicate("table", "1", "TABLE I.\nFRAME LEVEL") == (
        "true_positive",
        "caption-match",
    )


def test_pre_adjudicate_rejects_running_text_mention(harness: Any):
    # A line starting with the label but continuing as prose is not a caption.
    assert harness.pre_adjudicate("figure", "2", "Fig. 2, that are larger than") is None


def test_pre_adjudicate_accepts_section_heading(harness: Any):
    text = "prose\n2.3. Melody Transcription\nmore"
    assert harness.pre_adjudicate("section", "2.3", text) == (
        "true_positive",
        "heading-match",
    )


def test_pre_adjudicate_rejects_numbered_prose(harness: Any):
    text = "3. In this section we describe the experiment and its result."
    assert harness.pre_adjudicate("section", "3", text) is None


def test_pre_adjudicate_accepts_margin_page_number(harness: Any):
    text = "body text\n42\n"
    assert harness.pre_adjudicate("page", "42", text) == (
        "true_positive",
        "margin-match",
    )


def test_context_sha1_is_stable_and_context_sensitive(harness: Any):
    source = "See Figure 2 for details.\nOther line."
    first = harness.context_sha1(source, "Figure 2", "target page")
    assert first == harness.context_sha1(source, "Figure 2", "target page")
    assert first != harness.context_sha1(source, "Figure 2", "other target")
    assert first != harness.context_sha1("Different source", "Figure 2", "target page")


def test_ledger_roundtrip(tmp_path: Path, harness: Any):
    path = tmp_path / "ledger.jsonl"
    key = harness.AdjudicationKey("paper", 1, "figure", "figure 2", 3, "abc")
    entry = harness.Adjudication(
        key, "true_positive", "caption-match", "agent", "2026-12-11"
    )
    assert harness.append_ledger(path, [entry]) == 1
    loaded = harness.load_ledger(path)
    assert loaded[key] == entry
    # Append-only: a second verdict for the same key wins on load.
    newer = harness.Adjudication(
        key, "false_positive", "target-mismatch", "agent", "2026-12-12"
    )
    harness.append_ledger(path, [newer])
    assert harness.load_ledger(path)[key] == newer
    assert len(path.read_text().splitlines()) == 2


def test_load_ledger_missing_file_is_empty(tmp_path: Path, harness: Any):
    assert harness.load_ledger(tmp_path / "absent.jsonl") == {}


def test_adjudicate_unmatched_prefers_deterministic(harness: Any):
    link = _generated(harness, target=3, text="Figure 2")
    key = harness.AdjudicationKey("paper", 1, "figure", "figure 2", 3, "whatever")
    ledger = {
        key: harness.Adjudication(
            key, "false_positive", "target-mismatch", "agent", "2026-12-11"
        )
    }
    result = harness.adjudicate_unmatched(
        "paper", link, "See Figure 2.", "Figure 2: A caption", ledger
    )
    assert result["verdict"] == "true_positive"
    assert result["reason_code"] == "caption-match"
    assert result["judge_id"] == harness.AUTO_JUDGE


def test_adjudicate_unmatched_reads_ledger(harness: Any):
    link = _generated(harness, target=3, text="Figure 2")
    context = harness.context_sha1("See Figure 2.", "Figure 2", "no caption here")
    key = harness.AdjudicationKey("paper", 1, "figure", "figure 2", 3, context)
    ledger = {
        key: harness.Adjudication(
            key, "true_positive", "author-omission", "agent-round3", "2026-12-11"
        )
    }
    result = harness.adjudicate_unmatched(
        "paper", link, "See Figure 2.", "no caption here", ledger
    )
    assert result["verdict"] == "true_positive"
    assert result["reason_code"] == "author-omission"
    assert result["judge_id"] == "agent-round3"


def test_adjudicate_unmatched_is_unclassified_without_a_verdict(harness: Any):
    link = _generated(harness, target=3, text="Figure 2")
    result = harness.adjudicate_unmatched(
        "paper", link, "See Figure 2.", "no caption here", {}
    )
    assert result["verdict"] == "unclassified"
    assert result["reason_code"] == "not-in-ledger"
    assert result["judge_id"] is None


def test_wilson_interval_bounds(harness: Any):
    low, high = harness.wilson_interval(5, 10)
    assert low == pytest.approx(0.2366, abs=1e-3)
    assert high == pytest.approx(0.7634, abs=1e-3)
    assert harness.wilson_interval(0, 10)[0] == 0.0
    assert harness.wilson_interval(10, 10)[1] == 1.0
    assert harness.wilson_interval(0, 0) == (0.0, 0.0)


def test_pu_estimate_scales_unmatched(harness: Any):
    estimate = harness.pu_estimate(8, 2, 1, 2)
    assert estimate["strict"] == pytest.approx(0.8)
    assert estimate["rate"] == pytest.approx(0.5)
    assert estimate["audited"] == pytest.approx(0.9)
    assert estimate["low"] < estimate["audited"] < estimate["high"]


def test_apply_split_filters_by_corpus_section(harness: Any):
    split = {
        "corpora": {
            "arxiv": {"dev": ["a", "b"], "holdout": ["c"]},
        }
    }
    paths = [Path("a.pdf"), Path("b.pdf"), Path("c.pdf"), Path("d.pdf")]
    assert harness.apply_split(paths, split, "holdout") == [Path("c.pdf")]
    assert harness.apply_split(paths, split, "dev") == [Path("a.pdf"), Path("b.pdf")]
