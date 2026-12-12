from calpdf import hierarchy


def _signature(keyword: str, numbering: str, band: int = 1, tier: int = 1):
    return hierarchy.Signature(keyword, numbering, "TITLE", band, tier)


# ---------------------------------------------------------------------------
# Signature clustering
# ---------------------------------------------------------------------------


def test_keyword_class_reads_leading_labels():
    assert hierarchy.keyword_class("PART I Devices") == hierarchy.PART
    assert hierarchy.keyword_class("Book Two") == hierarchy.BOOK
    assert hierarchy.keyword_class("Chapter 4 Diodes") == hierarchy.CHAPTER
    assert hierarchy.keyword_class("Section 4.2 Diodes") == hierarchy.SECTION
    assert hierarchy.keyword_class("Appendix A Tables") == hierarchy.APPENDIX
    assert hierarchy.keyword_class("Preface") == hierarchy.FRONT_BACK
    assert hierarchy.keyword_class("Index") == hierarchy.FRONT_BACK
    assert hierarchy.keyword_class("Introduction to Algorithms") == hierarchy.FRONT_BACK
    assert hierarchy.keyword_class("Signals and Amplifiers") == hierarchy.NONE


def test_numbering_schema_covers_every_form():
    assert hierarchy.numbering_schema("Part II Devices") == hierarchy.ROMAN
    assert hierarchy.numbering_schema("IV. Early Years") == hierarchy.ROMAN
    assert hierarchy.numbering_schema("Chapter 4 Diodes") == hierarchy.ARABIC
    assert hierarchy.numbering_schema("12 Filters") == hierarchy.ARABIC
    assert hierarchy.numbering_schema("2.1 Basics") == hierarchy.DOTTED_2
    assert hierarchy.numbering_schema("8.7-3 Quantization") == hierarchy.DOTTED_2
    assert hierarchy.numbering_schema("2.1.3 Details") == hierarchy.DOTTED_3
    assert hierarchy.numbering_schema("A. Tables") == hierarchy.ALPHA
    assert hierarchy.numbering_schema("Preface") == hierarchy.NONE


def test_numbering_schema_reads_merged_two_column_rows():
    assert (
        hierarchy.numbering_schema("Cell 536 9.2.3 Large-Signal Operation")
        == hierarchy.DOTTED_3
    )
    assert (
        hierarchy.numbering_schema("Mirrors 523 9.1 Small-Signal Operation")
        == hierarchy.DOTTED_2
    )


def test_case_style_classifies_letter_case():
    assert hierarchy.case_style("PART ONE") == "UPPER"
    assert hierarchy.case_style("Part One") == "TITLE"
    assert hierarchy.case_style("part one") == "LOWER"
    assert hierarchy.case_style("1.2") == "LOWER"


def test_cluster_1d_splits_on_wide_gaps():
    bands = hierarchy.cluster_1d([10.0, 10.4, 20.0, 30.2], min_gap=4.0)
    assert bands == {10.0: 1, 10.4: 1, 20.0: 2, 30.2: 3}


def test_cluster_1d_keeps_jitter_together():
    bands = hierarchy.cluster_1d([100.0, 101.5, 103.0], min_gap=4.0)
    assert set(bands.values()) == {1}


def test_font_tiers_order_largest_first():
    tiers = hierarchy._font_tiers([20.0, 20.0, 12.0, 12.0, 8.0])
    assert tiers == [1, 1, 2, 2, 3]


def test_font_tiers_without_sizes_is_flat():
    assert hierarchy._font_tiers([None, None]) == [1, 1]


def test_x_indent_bands_use_span_edges():
    entries = [
        hierarchy.EntrySignals("A", x=100.0, indent=0),
        hierarchy.EntrySignals("B", x=100.5, indent=1),
        hierarchy.EntrySignals("C", x=130.0, indent=5),
        hierarchy.EntrySignals("D", x=160.0, indent=9),
    ]
    assert hierarchy.x_indent_bands(entries) == [1, 1, 2, 3]


def test_x_indent_bands_fill_missing_edges_from_indent():
    entries = [
        hierarchy.EntrySignals("A", x=100.0, indent=0),
        hierarchy.EntrySignals("B", x=None, indent=4),
        hierarchy.EntrySignals("C", x=140.0, indent=8),
    ]
    bands = hierarchy.x_indent_bands(entries)
    assert bands[0] < bands[1] < bands[2]


# ---------------------------------------------------------------------------
# Precedence mapping
# ---------------------------------------------------------------------------


def test_structural_depth_follows_precedence():
    assert hierarchy.structural_depth(_signature(hierarchy.PART, hierarchy.ROMAN)) == 1
    assert (
        hierarchy.structural_depth(_signature(hierarchy.CHAPTER, hierarchy.ARABIC)) == 1
    )
    assert (
        hierarchy.structural_depth(_signature(hierarchy.NONE, hierarchy.DOTTED_2)) == 2
    )
    assert (
        hierarchy.structural_depth(_signature(hierarchy.NONE, hierarchy.DOTTED_3)) == 3
    )
    assert (
        hierarchy.structural_depth(_signature(hierarchy.SECTION, hierarchy.ARABIC)) == 2
    )
    assert (
        hierarchy.structural_depth(_signature(hierarchy.NONE, hierarchy.NONE)) is None
    )


def test_transition_prefers_x_band_then_precedence():
    part = _signature(hierarchy.PART, hierarchy.ROMAN, band=1)
    chapter = _signature(hierarchy.CHAPTER, hierarchy.ARABIC, band=1)
    assert hierarchy._transition(part, chapter, 1, 1) == (part, chapter)

    deep = _signature(hierarchy.NONE, hierarchy.DOTTED_2, band=3)
    shallow = _signature(hierarchy.NONE, hierarchy.NONE, band=1)
    assert hierarchy._transition(deep, shallow, 2, None) == (shallow, deep)


def test_transition_detects_numbered_children():
    dotted = _signature(hierarchy.NONE, hierarchy.DOTTED_2, band=2)
    tripled = _signature(hierarchy.NONE, hierarchy.DOTTED_3, band=2)
    assert hierarchy._transition(dotted, tripled, 2, 3) == (dotted, tripled)


# ---------------------------------------------------------------------------
# Invariants
# ---------------------------------------------------------------------------


def test_monotonic_invariant_compresses_a_jump():
    assert hierarchy._enforce_monotonic([1, 1, 4, 4, 5]) == [1, 1, 2, 2, 3]


def test_monotonic_invariant_keeps_a_valid_ladder():
    assert hierarchy._enforce_monotonic([1, 2, 3, 2, 1]) == [1, 2, 3, 2, 1]


def test_monotonic_invariant_pops_back_to_the_lower_depth():
    assert hierarchy._enforce_monotonic([1, 4, 5, 4]) == [1, 2, 3, 2]


def _levels_and_entries(pairs):
    entries = [
        hierarchy.EntrySignals(title, x=float(x), level=level)
        for title, x, level in pairs
    ]
    levels = [entry.level for entry in entries]
    return levels, entries


def test_sentinel_invariant_pulls_back_matter_up():
    levels, entries = _levels_and_entries(
        [
            ("Chapter 1", 100, 1),
            ("1.1 Basics", 120, 2),
            ("1.1.1 Detail", 140, 3),
            ("Index", 140, 3),
        ]
    )
    anchored = hierarchy._anchor_sentinels(levels, entries)
    assert anchored[-1] == 1
    assert anchored[:3] == [1, 2, 3]


def test_sentinel_invariant_leaves_body_introduction_alone():
    levels, entries = _levels_and_entries(
        [
            ("Chapter 1", 100, 1),
            ("Introduction", 120, 2),
            ("Chapter 2", 100, 1),
        ]
    )
    assert hierarchy._anchor_sentinels(levels, entries) == [1, 2, 1]


def test_sentinel_invariant_anchors_front_matter():
    levels, entries = _levels_and_entries(
        [
            ("Preface", 120, 3),
            ("Chapter 1", 100, 1),
        ]
    )
    assert hierarchy._anchor_sentinels(levels, entries)[0] == 1


# ---------------------------------------------------------------------------
# Global assignment and fallback
# ---------------------------------------------------------------------------


def test_assign_global_levels_returns_none_without_skeleton():
    entries = [
        hierarchy.EntrySignals("10.4 Markov Chains", x=100.0, level=1),
        hierarchy.EntrySignals("10.5 Graph Theory", x=100.0, level=1),
        hierarchy.EntrySignals("10.6 Games", x=100.0, level=1),
    ]
    assert hierarchy.assign_global_levels(entries) is None


def test_assign_global_levels_returns_none_without_structural_numbering():
    entries = [
        hierarchy.EntrySignals("Alpha", x=100.0, level=1),
        hierarchy.EntrySignals("Beta", x=120.0, level=2),
        hierarchy.EntrySignals("Gamma", x=140.0, level=3),
    ]
    assert hierarchy.assign_global_levels(entries) is None


def test_assign_global_levels_applies_invariants():
    entries = [
        hierarchy.EntrySignals("Chapter 1", x=100.0, level=1),
        hierarchy.EntrySignals("Alpha", x=120.0, level=4),
        hierarchy.EntrySignals("Beta", x=140.0, level=5),
    ]
    levels = hierarchy.assign_global_levels(entries, max_depth=3)
    assert levels == [1, 2, 3]


def test_assign_global_levels_caps_at_max_depth():
    entries = [
        hierarchy.EntrySignals("1 One", x=100.0, level=1),
        hierarchy.EntrySignals("1.1 Two", x=120.0, level=2),
        hierarchy.EntrySignals("1.1.1 Three", x=140.0, level=3),
        hierarchy.EntrySignals("1.1.1.1 Four", x=160.0, level=4),
    ]
    levels = hierarchy.assign_global_levels(entries, max_depth=3)
    assert levels is not None
    assert max(levels) <= 3


def test_assign_global_levels_raises_dotted_section_label():
    entries = [
        hierarchy.EntrySignals("Chapter 1", x=100.0, level=1),
        hierarchy.EntrySignals("Section 1.1 Basics", x=120.0, level=1),
        hierarchy.EntrySignals("Chapter 2", x=100.0, level=1),
        hierarchy.EntrySignals("Section 2.1 More", x=120.0, level=1),
    ]
    levels = hierarchy.assign_global_levels(entries)
    assert levels == [1, 2, 1, 2]
