from calpdf.textnorm import (
    _is_roman,
    _normalize_for_match,
    _page_value,
    _roman_to_int,
    _title_key,
)


class TestMatchNormalization:
    def test_hyphenated_line_break_is_joined(self):
        assert _normalize_for_match("pro-\ncessing") == "processing"

    def test_ligatures_and_typographic_punctuation_fold(self):
        assert _normalize_for_match("ﬁnance – “Markets”") == "finance markets"

    def test_arabic_roman_and_english_numbers_are_equivalent(self):
        assert _normalize_for_match("Chapter 3") == _normalize_for_match("CHAPTER III")
        assert _normalize_for_match("Chapter 3") == _normalize_for_match(
            "Chapter Three"
        )
        assert _normalize_for_match("Part IV") == _normalize_for_match("part four")
        assert _normalize_for_match("chapter twenty one") == "chapter 21"

    def test_single_letter_roman_needs_a_structural_context(self):
        assert _normalize_for_match("i think so") == "i think so"
        assert _normalize_for_match("chapter v") == "chapter 5"

    def test_roman_word_shapes_are_left_alone(self):
        assert _normalize_for_match("civil engineering") == "civil engineering"
        assert _normalize_for_match("mix design") == "mix design"

    def test_anchored_words_convert_only_at_line_start_or_keyword(self):
        assert _normalize_for_match("in one case") == "in 1 case"
        assert _normalize_for_match("in one case", anchor_words=True) == "in one case"
        assert _normalize_for_match("one hundred years", anchor_words=True) == (
            "100 years"
        )
        assert _normalize_for_match("chapter one", anchor_words=True) == "chapter 1"
        assert _normalize_for_match("see section two", anchor_words=True) == (
            "see section 2"
        )


class TestRomanNumerals:
    def test_english_words_are_not_page_numbers(self):
        for word in ("mix", "dim", "mid", "civil", "mild"):
            assert _page_value(word) is None
        # "mix" is a canonical 1009 (M + IX), so the page cap rejects it
        # and the grammar does not.
        assert _roman_to_int("mix") == 1009
        for word in ("dim", "mid", "civil", "mild"):
            assert _roman_to_int(word) is None
            assert not _is_roman(word)

    def test_single_letter_tokens_stay_canonical(self):
        # d, c, m, v, and x are valid numerals and also words or initials.
        # The page cap, not the grammar, rejects the large values.
        assert _roman_to_int("c") == 100
        assert _roman_to_int("v") == 5
        assert _roman_to_int("x") == 10
        assert _page_value("d") is None
        assert _page_value("m") is None
        assert _page_value("c") == 100

    def test_canonical_word_shapes_remain_a_limit(self):
        # "li" is a canonical 51 and an English word. Nothing distinguishes
        # them without context, so it stays accepted.
        assert _roman_to_int("li") == 51

    def test_case_must_be_all_upper_or_all_lower(self):
        assert _is_roman("IV")
        assert _is_roman("iv")
        assert not _is_roman("Iv")
        assert not _is_roman("i_v")

    def test_trailing_title_numbers_count_only_at_line_start(self):
        assert _title_key("Henry V") is None
        assert _title_key("Part IV") == (4,)
        assert _title_key("IV. Front Matter") == (4,)

    def test_archaic_forms(self):
        assert _roman_to_int("iiii") == 4
        assert _roman_to_int("ij") == 2
        assert _roman_to_int("iij") == 3
        assert _roman_to_int("vij") == 7

    def test_archaic_forms_do_not_fire_on_uppercase_prose(self):
        # Clock-style IIII and the initial pair IJ are uppercase prose, not
        # scanned margin numerals.
        assert _roman_to_int("IIII") is None
        assert _roman_to_int("IJ") is None
        assert _page_value("IIII") is None
        assert _page_value("IJ") is None
        # Canonical uppercase numerals still parse.
        assert _roman_to_int("XIV") == 14
        assert _page_value("XIV") == 14

    def test_page_value_caps_roman_values(self):
        assert _page_value("MDCCCXC") is None
        assert _page_value("m") is None
        assert _page_value("cl") == 150
        assert _page_value("cli") is None
        assert _page_value("cl", max_roman=30) is None
        assert _page_value("xx", max_roman=30) == 20

    def test_ocr_homoglyphs_are_a_documented_limit(self):
        # "1v" is not normalized to "iv", and "lv" is a valid 55, so no
        # correction is safe without more context.
        assert _page_value("1v") is None
        assert _page_value("lv") == 55

    def test_letter_numbered_plates(self):
        assert _page_value("A-5") == 5
        assert _page_value("B-12") == 12
        assert _page_value("4-5") is None
        assert _page_value("A") is None
        assert _page_value("I") == 1
        assert _page_value("O") is None
