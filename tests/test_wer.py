import importlib.util
import sys
from pathlib import Path
from typing import Any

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

    def test_no_measurable_rows(self):
        assert wer.aggregate_error_rate([wer.ErrorRate(0, 0)]) is None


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

    def test_hyphen_stays_by_default(self):
        assert wer.Normalization().apply("process-\ning") == "process- ing"

    def test_latex_commands_are_removed_and_arguments_kept(self):
        norm = wer.Normalization(strip_latex=True)
        assert norm.apply(r"\frac{1}{2}") == "1 2"
        assert norm.apply(r"$\alpha$ \textbf{word}") == "word"

    def test_latex_block_and_delimiters(self):
        norm = wer.Normalization(strip_latex=True)
        assert norm.apply(r"\begin{equation} x^2 \end{equation}") == "x^2"

    def test_label_lists_only_enabled_steps(self):
        assert wer.Normalization().label() == "nfkc"
        assert wer.Normalization(lower=True, strip_latex=True).label() == (
            "nfkc+lower+latex"
        )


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
