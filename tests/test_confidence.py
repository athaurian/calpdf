from calpdf import confidence


def test_confidence_values_stay_in_range():
    for tier in confidence.TIERS:
        for bucket in range(confidence.bucket_count(tier)):
            value = confidence.confidence_for(tier, bucket)
            assert 0.0 < value < 1.0


def test_unstructured_heading_fallback_is_hard_capped():
    value = confidence.confidence_for(confidence.HEADING_FALLBACK_UNSTRUCTURED, 0)
    assert value < 0.5
    assert value <= confidence.HEADING_FALLBACK_CAP


def test_unknown_bucket_falls_back_to_last_value():
    tier = confidence.RECONCILED_CONFIRMED
    last = confidence.CALIBRATION[tier][-1]
    assert confidence.confidence_for(tier, 99) == last


def test_snapped_bucket_prefers_bracketed_near_offset():
    assert confidence.snapped_bucket(0, True, 0.5) == 0
    assert confidence.snapped_bucket(2, True, 0.1) == 0
    assert confidence.snapped_bucket(1, False, 0.9) == 1
    assert confidence.snapped_bucket(1, False, 0.5) == 2
    assert confidence.snapped_bucket(7, True, 0.9) == 2
    assert confidence.snapped_bucket(None, False, 0.9) == 2


def test_heading_tier_requires_cadence_for_digital():
    assert confidence.heading_tier(True, 0.1, 0) == confidence.HEADING_COHORT_DIGITAL
    assert (
        confidence.heading_tier(True, 2.0, 0)
        == confidence.HEADING_FALLBACK_UNSTRUCTURED
    )
    assert (
        confidence.heading_tier(True, None, 0)
        == confidence.HEADING_FALLBACK_UNSTRUCTURED
    )


def test_heading_tier_structures_degenerate_runs():
    assert (
        confidence.heading_tier(False, None, 3)
        == confidence.HEADING_FALLBACK_STRUCTURED
    )
    assert (
        confidence.heading_tier(False, None, 2)
        == confidence.HEADING_FALLBACK_UNSTRUCTURED
    )


def test_heading_bucket_splits_digital_by_numbering():
    assert confidence.heading_bucket(True, 0.1, 5, True) == 0
    assert confidence.heading_bucket(True, 0.1, 0, False) == 1
    assert confidence.heading_bucket(False, None, 5, True) == 0
    assert confidence.heading_bucket(False, None, 3, True) == 1


def test_level_confidence_orders_sources():
    prefix = confidence.level_confidence("toc-prefix", 2, 3)
    global_level = confidence.level_confidence("toc-global", 1, 3)
    indent = confidence.level_confidence("toc-indent", 2, 3)
    tier = confidence.level_confidence("heading-tier", 2, 3)
    assert prefix >= global_level > indent > tier


def test_level_confidence_heading_prefix_beats_tier():
    numbered = confidence.level_confidence(
        "heading-only", 1, 3, title="Chapter 4 Results"
    )
    bare = confidence.level_confidence("heading-only", 1, 3, title="Results")
    assert numbered > bare


def test_level_confidence_clamped_is_low():
    clamped = confidence.level_confidence("toc-prefix", 3, 3, toc_level=5)
    unclamped = confidence.level_confidence("toc-prefix", 2, 3, toc_level=2)
    assert clamped < unclamped


def test_median_offset_odd_and_even():
    assert confidence.median_offset([3]) == 3
    assert confidence.median_offset([5, 1, 3]) == 3
    assert confidence.median_offset([1, 2, 3, 4]) == 2.5
    assert confidence.median_offset([]) is None


def test_offset_residual():
    assert confidence.offset_residual(10, 8.0) == 2
    assert confidence.offset_residual(5, 8.0) == 3
    assert confidence.offset_residual(None, 8.0) is None
    assert confidence.offset_residual(3, None) is None
