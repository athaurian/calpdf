import importlib.util
import sys
from pathlib import Path
from typing import Any

import pikepdf
from PIL import Image

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "wer.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("wer_harness", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


wer = _load()


class TestEditDistance:
    def test_identical_sequences(self):
        assert wer.edit_distance("abc", "abc") == 0
        assert wer.edit_distance(["a", "b"], ["a", "b"]) == 0

    def test_both_empty(self):
        assert wer.edit_distance("", "") == 0
        assert wer.edit_distance([], []) == 0

    def test_empty_reference_is_pure_insertions(self):
        assert wer.edit_distance("", "abc") == 3
        assert wer.edit_distance([], ["a", "b", "c"]) == 3

    def test_empty_hypothesis_is_pure_deletions(self):
        assert wer.edit_distance("abc", "") == 3

    def test_substitution_cheaper_than_delete_plus_insert(self):
        assert wer.edit_distance("kitten", "sitting") == 3
        assert wer.edit_distance("abc", "adc") == 1

    def test_is_symmetric(self):
        pairs = [("kitten", "sitting"), ("", "x"), ("abc", "ab")]
        for left, right in pairs:
            assert wer.edit_distance(left, right) == wer.edit_distance(right, left)

    def test_unicode_characters_count_once(self):
        assert wer.edit_distance("naïve", "naive") == 1
        assert wer.edit_distance("漢字", "漢") == 1

    def test_token_lists(self):
        assert wer.edit_distance(["the", "cat"], ["the", "dog"]) == 1


class TestWordErrorRate:
    def test_perfect_match(self):
        rate = wer.word_error_rate("one two three", "one two three")
        assert (rate.edits, rate.reference_units, rate.rate) == (0, 3, 0.0)

    def test_substitution(self):
        rate = wer.word_error_rate("one two three", "one 2 three")
        assert (rate.edits, rate.reference_units) == (1, 3)
        assert rate.rate == 1 / 3

    def test_insertion(self):
        rate = wer.word_error_rate("one two", "one two three")
        assert (rate.edits, rate.reference_units) == (1, 2)

    def test_deletion(self):
        rate = wer.word_error_rate("one two three", "one three")
        assert (rate.edits, rate.reference_units) == (1, 3)

    def test_empty_reference_with_hypothesis_is_unmeasurable(self):
        rate = wer.word_error_rate("", "extra")
        assert rate.reference_units == 0
        assert rate.rate is None

    def test_both_empty_is_zero(self):
        rate = wer.word_error_rate("", "")
        assert rate.edits == 0
        assert rate.rate == 0.0

    def test_whitespace_only_reference_has_no_units(self):
        rate = wer.word_error_rate("  \n ", "word")
        assert rate.reference_units == 0
        assert rate.rate is None


class TestCharacterErrorRate:
    def test_perfect_match(self):
        rate = wer.char_error_rate("abc", "abc")
        assert (rate.edits, rate.reference_units, rate.rate) == (0, 3, 0.0)

    def test_one_character_wrong(self):
        rate = wer.char_error_rate("abc", "abd")
        assert (rate.edits, rate.reference_units) == (1, 3)

    def test_empty_reference(self):
        assert wer.char_error_rate("", "x").rate is None
        assert wer.char_error_rate("", "").rate == 0.0


class TestAggregate:
    def test_aggregate_is_micro_average(self):
        rows = [wer.ErrorRate(1, 10), wer.ErrorRate(3, 10)]
        assert wer.aggregate_error_rate(rows) == 4 / 20

    def test_empty_references_are_excluded(self):
        rows = [wer.ErrorRate(0, 0), wer.ErrorRate(1, 2)]
        assert wer.aggregate_error_rate(rows) == 0.5

    def test_insertions_count_when_other_rows_have_units(self):
        rows = [wer.ErrorRate(2, 0), wer.ErrorRate(1, 10)]
        assert wer.aggregate_error_rate(rows) == 3 / 10

    def test_no_measurable_rows(self):
        assert wer.aggregate_error_rate([wer.ErrorRate(0, 0)]) is None
        assert wer.aggregate_error_rate([wer.ErrorRate(2, 0)]) is None


class TestNormalization:
    def test_default_collapses_whitespace(self):
        norm = wer.Normalization()
        assert norm.apply("  a \n\t b  ") == "a b"

    def test_nfkc_folds_compatibility_forms(self):
        norm = wer.Normalization()
        assert norm.apply("ﬁne") == "fine"
        assert norm.apply("１２") == "12"

    def test_nfkc_can_be_disabled(self):
        norm = wer.Normalization(nfkc=False)
        assert norm.apply("ﬁne") == "ﬁne"

    def test_lower(self):
        assert wer.Normalization(lower=True).apply("Mixed CASE") == "mixed case"

    def test_punctuation_stripping_replaces_with_space(self):
        norm = wer.Normalization(strip_punctuation=True)
        assert norm.apply("hello, world!") == "hello world"

    def test_punctuation_stays_by_default(self):
        assert wer.Normalization().apply("hello, world!") == "hello, world!"

    def test_dehyphenate_joins_line_break(self):
        norm = wer.Normalization(dehyphenate=True)
        assert norm.apply("process-\ning") == "processing"

    def test_dehyphenation_is_on_by_default(self):
        assert wer.Normalization().apply("process-\ning") == "processing"

    def test_dehyphenation_can_be_disabled(self):
        norm = wer.Normalization(dehyphenate=False)
        assert norm.apply("process-\ning") == "process- ing"

    def test_apply_lines_keeps_line_structure(self):
        lines = wer.Normalization().apply_lines("first line\nsecond  line\n\n")
        assert lines == ["first line", "second line"]

    def test_apply_lines_dehyphenates_across_lines(self):
        assert wer.Normalization().apply_lines("process-\ning\nnext") == [
            "processing",
            "next",
        ]

    def test_latex_commands_are_removed_and_arguments_kept(self):
        norm = wer.Normalization(strip_latex=True)
        assert norm.apply(r"\frac{1}{2}") == "1 2"
        assert norm.apply(r"$\alpha$ \textbf{word}") == "word"

    def test_latex_block_and_delimiters(self):
        norm = wer.Normalization(strip_latex=True)
        assert norm.apply(r"\begin{equation} x^2 \end{equation}") == "x^2"

    def test_label_lists_only_enabled_steps(self):
        assert wer.Normalization().label() == "nfkc+dehyphen"
        assert wer.Normalization(lower=True, strip_latex=True).label() == (
            "nfkc+lower+latex+dehyphen"
        )
        assert wer.Normalization(dehyphenate=False, nfkc=False).label() == "none"


class TestParsePages:
    def test_all_pages(self):
        assert wer.parse_pages(None, 3) == [1, 2, 3]

    def test_range_and_list(self):
        assert wer.parse_pages("1-2,4", 5) == [1, 2, 4]

    def test_open_ended_range(self):
        assert wer.parse_pages("3-", 5) == [3, 4, 5]

    def test_out_of_range_pages_are_dropped(self):
        assert wer.parse_pages("0,2,9", 3) == [2]


class TestStratifiedSample:
    def test_deterministic_and_size_ordered(self, tmp_path: Path):
        pdfs = []
        for index in range(20):
            path = tmp_path / f"book{index:02d}.pdf"
            path.write_bytes(b"x" * (index + 1))
            pdfs.append(path)
        first = wer.stratified_sample(pdfs, 8, 4, "seed")
        second = wer.stratified_sample(pdfs, 8, 4, "seed")
        assert first == second
        assert len(first) == 8
        other = wer.stratified_sample(pdfs, 8, 4, "other")
        assert other != first

    def test_uneven_strata_still_sample_the_requested_count(self, tmp_path: Path):
        pdfs = []
        for index in range(22):
            path = tmp_path / f"book{index:02d}.pdf"
            path.write_bytes(b"x" * (index + 1))
            pdfs.append(path)
        sample = wer.stratified_sample(pdfs, 8, 4, "seed")
        assert len(sample) == 8
        assert len(set(sample)) == 8

    def test_sample_does_not_exceed_available(self, tmp_path: Path):
        pdfs = []
        for index in range(3):
            path = tmp_path / f"book{index}.pdf"
            path.write_bytes(b"x")
            pdfs.append(path)
        assert len(wer.stratified_sample(pdfs, 40, 4, "seed")) == 3


class TestRunningLines:
    def test_repeated_header_and_footer_are_removed(self):
        pages = {
            1: ["Chapter 1: Limits", "body one", "12"],
            2: ["Chapter 1: Limits", "body two", "13"],
            3: ["Chapter 1: Limits", "body three", "14"],
        }
        cleaned, removed = wer.strip_running_lines(pages)
        assert cleaned == {1: ["body one"], 2: ["body two"], 3: ["body three"]}
        assert any("chapter #: limits" in item for item in removed)
        assert any(item.startswith("# (") for item in removed)

    def test_short_documents_keep_lines(self):
        pages = {1: ["Header", "one"], 2: ["Header", "two"]}
        cleaned, removed = wer.strip_running_lines(pages)
        assert cleaned == pages
        assert removed == []

    def test_only_page_edges_are_candidates(self):
        lines = ["a", "b", "Middle", "c", "d"]
        pages = {page: list(lines) for page in (1, 2, 3)}
        cleaned, _ = wer.strip_running_lines(pages)
        assert cleaned[1] == ["Middle"]

    def test_distinct_page_numbers_share_a_signature(self):
        pages = {
            1: ["Report", "text one", "1"],
            2: ["Report", "text two", "2"],
            3: ["Report", "text three", "3"],
        }
        cleaned, _ = wer.strip_running_lines(pages)
        assert cleaned == {1: ["text one"], 2: ["text two"], 3: ["text three"]}

    def test_roman_numeral_footer_is_a_page_number(self):
        pages = {
            1: ["Header", "text one", "xiv"],
            2: ["Header", "text two", "xv"],
            3: ["Header", "text three", "xvi"],
        }
        cleaned, _ = wer.strip_running_lines(pages)
        assert cleaned == {1: ["text one"], 2: ["text two"], 3: ["text three"]}


class TestAlignLines:
    def test_equal_lines_pair_one_to_one(self):
        assert wer.align_lines(["a b", "c d"], ["a b", "c d"]) == [
            ("a b", "a b"),
            ("c d", "c d"),
        ]

    def test_missing_hypothesis_line_is_a_deletion(self):
        assert wer.align_lines(["a", "b", "c"], ["a", "c"]) == [
            ("a", "a"),
            ("b", None),
            ("c", "c"),
        ]

    def test_extra_hypothesis_line_is_an_insertion(self):
        assert wer.align_lines(["a", "c"], ["a", "b", "c"]) == [
            ("a", "a"),
            (None, "b"),
            ("c", "c"),
        ]

    def test_pairs_keep_reference_order(self):
        pairs = wer.align_lines(["one", "two", "three"], ["three", "one", "two"])
        assert [ref for ref, _ in pairs if ref is not None] == [
            "one",
            "two",
            "three",
        ]


class TestMathBucket:
    def test_math_density(self):
        assert wer.math_density("x = 1") > 0
        assert wer.math_density("plain words only") == 0
        assert wer.math_density("   ") == 0

    def test_formula_is_math_heavy(self):
        assert wer.is_math_heavy(r"f(x) = x^2 + 3x")
        assert wer.is_math_heavy(r"$\int_0^1 x dx$")

    def test_prose_is_not_math_heavy(self):
        assert not wer.is_math_heavy("The limit exists at every point.")

    def test_threshold_is_configurable(self):
        line = "x = 1"
        assert not wer.is_math_heavy(line, threshold=0.9)
        assert wer.is_math_heavy(line, threshold=0.1)

    def test_buckets_separate_prose_from_math(self):
        buckets = wer._bucket_rates(
            ["The cat sat.", "x = 1 + 2"],
            ["The cat sat.", "x = 1 + 3"],
        )
        assert buckets["prose"]["wer"] == 0
        assert buckets["prose"]["cer"] == 0
        assert buckets["math"]["wer"] == 1 / 5
        assert buckets["math"]["cer"] == 1 / len("x = 1 + 2")
        assert buckets["math"]["lines"] == 1

    def test_bucket_with_insertions_still_reports_edits(self):
        buckets = wer._bucket_rates([], ["x = 1"])
        assert buckets["math"]["reference_words"] == 0
        assert buckets["math"]["word_edits"] == 3
        assert buckets["math"]["wer"] is None


class TestRateRow:
    def test_row_has_wer_cer_and_buckets(self):
        row = wer._rate_row(1, ["The cat sat."], ["The cat set."], include_text=False)
        assert row["page"] == 1
        assert row["reference_words"] == 3
        assert row["wer"] == 1 / 3
        assert row["reference_chars"] == len("The cat sat.")
        assert row["cer"] == 1 / len("The cat sat.")
        assert set(row["buckets"]) == {"prose", "math"}

    def test_include_text_keeps_normalized_text(self):
        row = wer._rate_row(1, ["a b"], ["a c"], include_text=True)
        assert row["reference"] == "a b"
        assert row["hypothesis"] == "a c"

    def test_document_summary_aggregates_buckets(self):
        rows = [
            wer._rate_row(1, ["x = 1"], ["x = 2"], False),
            wer._rate_row(2, ["plain text"], ["plain test"], False),
        ]
        summary = wer._document_summary(rows)
        assert summary["buckets"]["math"]["wer"] == 1 / 3
        assert summary["buckets"]["prose"]["wer"] == 1 / 2
        assert summary["wer"] is not None
        assert summary["cer"] is not None

    def test_all_prose_bucket_matches_page_rates(self):
        row = wer._rate_row(
            1,
            ["The cat sat.", "A dog ran."],
            ["The cat set.", "A dog ran fast."],
            False,
        )
        assert row["buckets"]["prose"]["wer"] == row["wer"]
        assert row["buckets"]["prose"]["cer"] == row["cer"]


class TestImagesToPdf:
    def test_one_pdf_page_per_image(self, tmp_path: Path):
        paths = []
        for index, color in enumerate(((255, 0, 0), (0, 255, 0))):
            path = tmp_path / f"page{index}.png"
            Image.new("RGB", (40, 60), color).save(path)
            paths.append(path)
        target = tmp_path / "out.pdf"
        wer.images_to_pdf(paths, target, 72)
        with pikepdf.open(target) as pdf:
            assert len(pdf.pages) == 2


class TestRenderOcrText:
    def test_pages_map_back_to_original_numbers(self, tmp_path: Path, monkeypatch: Any):
        commands: list[list[str]] = []

        def fake_run(cmd: list[str]) -> str:
            commands.append(cmd)
            if cmd[0] == "pdftoppm":
                Path(cmd[-1] + ".png").write_bytes(b"png")
            return ""

        def fake_images_to_pdf(paths: Any, target: Path, dpi: int) -> None:
            target.write_bytes(b"%PDF-1.4")

        def fake_ocr(pdf: Path, pages: Any, **kwargs: Any) -> dict[int, str]:
            assert pages is None
            return {1: "first", 2: "second"}

        monkeypatch.setattr(wer, "_run_command", fake_run)
        monkeypatch.setattr(wer, "images_to_pdf", fake_images_to_pdf)
        monkeypatch.setattr(wer, "ocr_text", fake_ocr)
        result = wer.render_ocr_text(
            tmp_path / "in.pdf",
            [3, 7],
            calpdf="calpdf",
            dpi=200,
            lang="eng",
            timeout=0,
            workdir=tmp_path,
        )
        assert result == {3: "first", 7: "second"}
        assert [cmd[0] for cmd in commands] == ["pdftoppm", "pdftoppm"]
        assert commands[0][commands[0].index("-f") + 1] == "3"
        assert commands[1][commands[1].index("-f") + 1] == "7"


class TestMeasurement:
    def test_alt_comparison_is_cross_notation(self):
        assert wer.measurement_label("alt", False, False)[0] == "cross-notation"

    def test_render_on_born_digital_is_accuracy(self):
        assert wer.measurement_label("text", True, False)[0] == "accuracy"

    def test_render_on_ocr_reference_is_agreement(self):
        assert wer.measurement_label("text", True, True)[0] == "agreement"

    def test_plain_compare_is_agreement(self):
        assert wer.measurement_label("text", False, False)[0] == "agreement"

    def test_ocr_producer_detection(self):
        assert wer.looks_ocr_produced("Recoded by LuraDocument PDF v2.28")
        assert wer.looks_ocr_produced("ABBYY FineReader")
        assert not wer.looks_ocr_produced("pdfTeX-1.40.29")
        assert not wer.looks_ocr_produced("")


class TestCompareRun:
    def _args(self, pdf: Path, *extra: str) -> Any:
        return wer.build_parser().parse_args(["compare", str(pdf), *extra])

    def test_render_requires_text_gold(self, capsys: Any, tmp_path: Path):
        assert (
            wer.main(
                [
                    "compare",
                    str(tmp_path / "x.pdf"),
                    "--render",
                    "--gold",
                    "alt",
                ]
            )
            == 1
        )
        assert "--render" in capsys.readouterr().err

    def test_defaults(self):
        args = self._args(Path("x.pdf"))
        assert args.render is False
        assert args.keep_running_lines is False
        assert args.no_dehyphenate is False

    def test_render_scores_rendered_ocr(self, tmp_path: Path, monkeypatch: Any):
        pdf = tmp_path / "doc.pdf"
        pdf.write_bytes(b"%PDF")
        monkeypatch.setattr(
            wer, "pdf_metadata", lambda path: {"producer": "pdf_te_x", "pages": "2"}
        )
        monkeypatch.setattr(wer, "page_count", lambda path: 2)
        monkeypatch.setattr(
            wer,
            "text_layer",
            lambda path: ["page one text\nx = 1", "page two text"],
        )
        monkeypatch.setattr(
            wer,
            "render_ocr_text",
            lambda *args, **kwargs: {1: "page one text\nx = 2", 2: "page two test"},
        )
        result = wer.compare(self._args(pdf, "--render"))
        assert result["measurement"] == "accuracy"
        assert result["rendered"] is True
        assert result["document"]["wer"] is not None
        assert result["document"]["buckets"]["math"]["wer"] is not None

    def test_ocr_like_reference_downgrades_to_agreement(
        self, tmp_path: Path, monkeypatch: Any
    ):
        pdf = tmp_path / "doc.pdf"
        pdf.write_bytes(b"%PDF")
        monkeypatch.setattr(
            wer,
            "pdf_metadata",
            lambda path: {"producer": "Recoded by LuraDocument PDF", "pages": "1"},
        )
        monkeypatch.setattr(wer, "page_count", lambda path: 1)
        monkeypatch.setattr(wer, "text_layer", lambda path: ["some text"])
        monkeypatch.setattr(
            wer, "render_ocr_text", lambda *args, **kwargs: {1: "some test"}
        )
        result = wer.compare(self._args(pdf, "--render"))
        assert result["measurement"] == "agreement"
        assert any("LuraDocument" in warning for warning in result["warnings"])

    def test_keep_running_lines_is_recorded(self, tmp_path: Path, monkeypatch: Any):
        pdf = tmp_path / "doc.pdf"
        pdf.write_bytes(b"%PDF")
        monkeypatch.setattr(wer, "pdf_metadata", lambda path: {"pages": "1"})
        monkeypatch.setattr(wer, "page_count", lambda path: 1)
        monkeypatch.setattr(wer, "text_layer", lambda path: ["a\nb\nc"])
        monkeypatch.setattr(wer, "ocr_text", lambda *args, **kwargs: {1: "a\nb\nc"})
        result = wer.compare(self._args(pdf, "--keep-running-lines"))
        assert result["running_lines"]["enabled"] is False
        assert result["measurement"] == "agreement"

    def test_markdown_names_measurement_and_buckets(
        self, tmp_path: Path, monkeypatch: Any
    ):
        pdf = tmp_path / "doc.pdf"
        pdf.write_bytes(b"%PDF")
        monkeypatch.setattr(wer, "pdf_metadata", lambda path: {"pages": "1"})
        monkeypatch.setattr(wer, "page_count", lambda path: 1)
        monkeypatch.setattr(wer, "text_layer", lambda path: ["The cat sat.\nx = 1"])
        monkeypatch.setattr(
            wer, "ocr_text", lambda *args, **kwargs: {1: "The cat set.\nx = 2"}
        )
        result = wer.compare(self._args(pdf))
        markdown = wer.render_compare_markdown(result)
        assert "(agreement)" in markdown
        assert "| Page | Ref words | WER | Ref chars | CER |" in markdown
        assert "| Prose |" in markdown
        assert "| Math-heavy |" in markdown


class TestIcdarRun:
    def test_icdar_reports_agreement_and_buckets(
        self, tmp_path: Path, monkeypatch: Any
    ):
        corpus = tmp_path / "corpus"
        (corpus / "pdfs").mkdir(parents=True)
        (corpus / "pdfs" / "book.pdf").write_bytes(b"%PDF")
        monkeypatch.setattr(wer, "text_layer", lambda pdf: ["Header\nbody text\n1"])
        monkeypatch.setattr(
            wer, "ocr_text", lambda pdf, pages, **kwargs: {1: "Header\nbody txt\n1"}
        )
        args = wer.build_parser().parse_args(
            [
                "icdar",
                "--corpus",
                str(corpus),
                "--sample",
                "1",
                "--no-toc-titles",
            ]
        )
        result = wer.icdar(args)
        assert result["measurement"] == "agreement"
        assert result["summary"]["micro_wer"] is not None
        assert result["summary"]["micro_cer"] is not None
        assert result["summary"]["buckets"]["prose"]["wer"] is not None
        markdown = wer.render_icdar_markdown(result)
        assert "agreement" in markdown
        assert "| Prose |" in markdown
        assert "| Math-heavy |" in markdown
