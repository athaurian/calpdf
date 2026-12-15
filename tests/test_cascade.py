"""Tests for the extraction cascade: profiling, routing, budget, ledger, cache."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from calpdf import cascade
from calpdf.cascade import (
    Budget,
    BudgetState,
    Cache,
    Ledger,
    LedgerEntry,
    PageClass,
    RoutingPolicy,
    StageName,
    plan_stages,
    profile_page,
    run_cascade,
)
from calpdf.cli import app
from calpdf.model import BlockKind, SegmentOptions, segment, validate

runner = CliRunner()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def make_entry(
    lines: list[str] | None = None,
    *,
    font_size: float = 12.0,
    width: float = 612.0,
    height: float = 792.0,
    images: list[dict] | None = None,
    rules: list[dict] | None = None,
    tables: list[dict] | None = None,
) -> dict:
    lines = lines or []
    chars = []
    y = 100.0
    for line_text in lines:
        x = 72.0
        for char in line_text:
            chars.append(
                {
                    "text": char,
                    "x": x,
                    "y": y,
                    "width": 6.0,
                    "height": font_size,
                    "size": font_size,
                    "font": "Helvetica",
                }
            )
            x += 6.0
        y += font_size * 1.4
    return {
        "page": 1,
        "width": width,
        "height": height,
        "rotation": 0,
        "text": "\n".join(lines),
        "chars": chars,
        "chars_truncated": False,
        "rules": rules or [],
        "images": images or [],
        "tables": tables or [],
    }


def full_page_image() -> dict:
    return {
        "name": "scan",
        "x": 0,
        "y": 0,
        "width": 612,
        "height": 792,
        "src_width": 100,
        "src_height": 100,
    }


# ---------------------------------------------------------------------------
# Profiling
# ---------------------------------------------------------------------------


def test_empty_page_profile() -> None:
    profile = profile_page(make_entry())
    assert profile.classes == [PageClass.EMPTY]
    assert profile.quality == "unusable"


def test_text_page_profile() -> None:
    profile = profile_page(make_entry(["x" * 200]))
    assert PageClass.TEXT in profile.classes
    assert profile.quality == "good"


def test_scan_page_profile() -> None:
    profile = profile_page(make_entry(["tiny"], images=[full_page_image()]))
    assert PageClass.SCAN in profile.classes


def test_mixed_page_profile() -> None:
    profile = profile_page(make_entry(["x" * 200], images=[full_page_image()]))
    assert PageClass.MIXED in profile.classes


def test_formula_page_profile() -> None:
    profile = profile_page(make_entry(["∫∑√±× x²"]))
    assert PageClass.FORMULA in profile.classes


def test_table_page_profile() -> None:
    table = {
        "x": 70,
        "y": 90,
        "width": 200,
        "height": 100,
        "row_count": 2,
        "column_count": 2,
        "rows": [["a", "b"], ["c", "d"]],
    }
    profile = profile_page(make_entry(["ab"], tables=[table]))
    assert PageClass.TABLE in profile.classes


def test_replacement_ratio_degrades_quality() -> None:
    entry = make_entry(["x" * 100])
    entry["text"] = "x" * 90 + "\ufffd" * 10
    profile = profile_page(entry)
    assert profile.signals.replacement_ratio > 0.05
    assert profile.quality == "degraded"


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


def _profile(entry: dict):
    return profile_page(entry)


def test_text_page_plans_segmentation() -> None:
    policy = RoutingPolicy.default()
    plan = plan_stages(_profile(make_entry(["x" * 200])), policy, Budget.unlimited())
    assert plan == [StageName.SEGMENT_HEURISTIC]


def test_scan_routes_to_parse_in_balanced_tier() -> None:
    policy = RoutingPolicy.default()
    plan = plan_stages(
        _profile(make_entry(["tiny"], images=[full_page_image()])),
        policy,
        Budget.unlimited(),
    )
    assert plan == [StageName.PARSE]


def test_scan_routes_to_local_ocr_in_local_tier() -> None:
    policy = RoutingPolicy.default()
    local = RoutingPolicy(rules=policy.rules, tiers=policy.tiers, tier="local")
    plan = plan_stages(
        _profile(make_entry(["tiny"], images=[full_page_image()])),
        local,
        Budget.unlimited(),
    )
    assert plan == [StageName.OCR_LOCAL, StageName.SEGMENT_HEURISTIC]


def test_completed_stages_are_removed() -> None:
    policy = RoutingPolicy.default()
    plan = plan_stages(
        _profile(make_entry(["x" * 200])),
        policy,
        Budget.unlimited(),
        completed=frozenset({StageName.SEGMENT_HEURISTIC}),
    )
    assert plan == []


# ---------------------------------------------------------------------------
# Budget, ledger, cache
# ---------------------------------------------------------------------------


def test_budget_refuses_over_limit() -> None:
    state = BudgetState(Budget(max_calls=1))
    assert state.can_spend()
    state.spend(0.0)
    assert not state.can_spend()


def test_budget_from_config_requires_all_limits() -> None:
    budget = Budget.from_config(
        {"max_calls": 10, "max_usd": 1.5, "max_total_output_tokens": 4096}
    )
    assert budget.max_calls == 10
    assert budget.max_usd == 1.5
    assert budget.max_total_output_tokens == 4096
    with pytest.raises(ValueError, match="missing limits"):
        Budget.from_config({"max_calls": 10})
    with pytest.raises(ValueError, match="finite"):
        Budget.from_config(
            {"max_calls": 10, "max_usd": -1.0, "max_total_output_tokens": 4096}
        )


def test_run_cascade_requires_explicit_budget(sample_pdf: Path, tmp_path: Path) -> None:
    workdir = tmp_path / "work"
    with pytest.raises(ValueError, match="budget is required"):
        run_cascade(
            sample_pdf,
            cache=Cache(workdir / "cache"),
            ledger=Ledger(workdir / "ledger.jsonl"),
            workdir=workdir,
        )


def test_run_cascade_missing_source_is_source_unreadable(tmp_path: Path) -> None:
    from calpdf.errors import CalpdfError

    workdir = tmp_path / "work"
    with pytest.raises(CalpdfError) as caught:
        run_cascade(
            tmp_path / "missing.pdf",
            budget=Budget.unlimited(),
            cache=Cache(workdir / "cache"),
            ledger=Ledger(workdir / "ledger.jsonl"),
            workdir=workdir,
        )
    assert caught.value.code == "CALPDF-E001"
    assert caught.value.detail["reason"] == "source_unreadable"


def test_ledger_corrupt_lines_counted(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_text('{"bad": true}\nnot json\n123\n[1, 2]\n', encoding="utf-8")
    ledger = Ledger(path)
    assert ledger.entries() == []
    assert ledger.corrupt_lines == 4


def test_cache_shape_corrupt_entry_is_a_corrupt_miss(tmp_path: Path) -> None:
    cache = Cache(tmp_path / "cache")
    path = cache._path("ab" * 32)
    path.parent.mkdir(parents=True)
    path.write_text("[1, 2, 3]\n", encoding="utf-8")
    value, corrupt = cache.get("ab" * 32)
    assert value is None
    assert corrupt is True


def test_budget_usd_limit() -> None:
    state = BudgetState(Budget(max_usd=0.5))
    assert state.can_spend(0.4)
    assert not state.can_spend(0.6)
    state.spend(0.4)
    assert not state.can_spend(0.2)


def test_ledger_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path)
    entry = LedgerEntry(
        ts="2026-12-14T00:00:00+00:00",
        run="run-20261214T000000-abcd",
        page=1,
        stage=StageName.SEGMENT_HEURISTIC,
        model=None,
        cached=False,
        prompt_tokens=None,
        completion_tokens=None,
        cost_usd=0.0,
        status="ok",
        error=None,
        cache_key="k1",
    )
    ledger.append(entry)
    assert ledger.entries() == [entry]
    assert ledger.completed() == {(1, StageName.SEGMENT_HEURISTIC, "k1")}


def test_ledger_ignores_corrupt_lines(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_text('not json\n{"page": 1}\n', encoding="utf-8")
    assert Ledger(path).entries() == []


def test_cache_round_trip(tmp_path: Path) -> None:
    cache = Cache(tmp_path / "cache")
    assert cache.get("abc") == (None, False)
    cache.put("abc", {"text": "hi"})
    assert cache.get("abc") == ({"text": "hi"}, False)
    (tmp_path / "cache" / "ab" / "abc.json").write_text("{broken", encoding="utf-8")
    assert cache.get("abc") == (None, True)


# ---------------------------------------------------------------------------
# Segmentation
# ---------------------------------------------------------------------------


def test_segment_merges_lines_into_one_block() -> None:
    blocks = segment(make_entry(["first line", "second line"]))
    assert len(blocks) == 1
    assert blocks[0].text == "first line\nsecond line"
    assert blocks[0].kind is BlockKind.PARAGRAPH


def test_segment_orders_columns() -> None:
    entry = make_entry()
    chars = []
    for column_x, label, base_y in ((72.0, "L", 100.0), (400.0, "R", 110.0)):
        for row in range(2):
            chars.append(
                {
                    "text": label,
                    "x": column_x,
                    "y": base_y + row * 20,
                    "width": 6.0,
                    "height": 12.0,
                    "size": 12.0,
                    "font": "Helvetica",
                }
            )
    entry["chars"] = chars
    blocks = segment(entry)
    assert [block.text for block in blocks] == ["L\nL", "R\nR"]


def test_segment_marks_heading_by_size() -> None:
    entry = make_entry(["Big", "small text"])
    for char in entry["chars"][:3]:
        char["size"] = 24.0
        char["height"] = 24.0
    for char in entry["chars"][3:]:
        char["y"] = 140.0
    blocks = segment(entry)
    assert blocks[0].kind is BlockKind.TITLE
    assert blocks[1].kind is BlockKind.PARAGRAPH


def test_segment_marks_formula() -> None:
    blocks = segment(make_entry(["∫∑√x"]))
    assert blocks[0].kind is BlockKind.FORMULA
    assert blocks[0].formula is not None


def test_segment_table_payload() -> None:
    entry = make_entry(["ab"])
    entry["tables"] = [
        {
            "x": 60,
            "y": 90,
            "width": 200,
            "height": 40,
            "row_count": 1,
            "column_count": 2,
            "rows": [["a", "b"]],
        }
    ]
    blocks = segment(entry)
    assert blocks[0].kind is BlockKind.TABLE
    assert blocks[0].table is not None
    assert blocks[0].table.rows == 1


def test_segment_options_are_accepted() -> None:
    blocks = segment(make_entry(["one line"]), SegmentOptions(heading_ratio=0.5))
    assert blocks


# ---------------------------------------------------------------------------
# End to end
# ---------------------------------------------------------------------------


def test_run_cascade_builds_a_valid_document(sample_pdf: Path, tmp_path: Path) -> None:
    workdir = tmp_path / "work"
    result = run_cascade(
        sample_pdf,
        cache=Cache(workdir / "cache"),
        ledger=Ledger(workdir / "ledger.jsonl"),
        budget=Budget.unlimited(),
        workdir=workdir,
    )
    assert len(result.document.pages) == 3
    assert all(page.blocks for page in result.document.pages)
    assert validate(result.document) == []
    # With ocrmypdf available the OCR-local fallback also runs per page.
    expected_calls = 6 if shutil.which("ocrmypdf") else 3
    assert result.ledger.calls == expected_calls
    assert len(result.profiles) == 3


def test_run_cascade_page_unreadable_warning(
    monkeypatch: pytest.MonkeyPatch, sample_pdf: Path, tmp_path: Path
) -> None:
    original = cascade.profile_page

    def flaky_profile(entry, **kwargs):
        if int(entry.get("page", 0)) == 2:
            raise ValueError("synthetic profile failure on page 2")
        return original(entry, **kwargs)

    monkeypatch.setattr(cascade, "profile_page", flaky_profile)
    workdir = tmp_path / "work"
    result = run_cascade(
        sample_pdf,
        cache=Cache(workdir / "cache"),
        ledger=Ledger(workdir / "ledger.jsonl"),
        budget=Budget.unlimited(),
        workdir=workdir,
    )
    assert len(result.document.pages) == 3
    assert [profile.page for profile in result.profiles] == [1, 3]
    bad_page = result.document.pages[1]
    assert bad_page.number == 2
    assert bad_page.text == ""
    assert bad_page.blocks == []
    assert bad_page.crop_box is None
    assert bad_page.media_box is None
    assert [warning.code for warning in bad_page.warnings] == [
        "CASCADE_PAGE_UNREADABLE"
    ]
    assert bad_page.warnings[0].page == 2
    assert "synthetic profile failure" in bad_page.warnings[0].message
    assert any(
        warning.code == "CASCADE_PAGE_UNREADABLE"
        for warning in result.document.warnings
    )
    assert result.document.pages[0].blocks
    assert result.document.pages[2].blocks


def test_run_cascade_cache_hits(sample_pdf: Path, tmp_path: Path) -> None:
    workdir = tmp_path / "work"
    cache = Cache(workdir / "cache")
    ledger = Ledger(workdir / "ledger.jsonl")
    first = run_cascade(
        sample_pdf,
        cache=cache,
        ledger=ledger,
        budget=Budget.unlimited(),
        workdir=workdir,
    )
    second = run_cascade(
        sample_pdf,
        cache=cache,
        ledger=ledger,
        budget=Budget.unlimited(),
        workdir=workdir,
    )
    expected_calls = 6 if shutil.which("ocrmypdf") else 3
    assert first.ledger.calls == expected_calls
    assert second.ledger.cache_hits == expected_calls
    assert second.ledger.calls == 0


def test_run_cascade_resume_rebuilds_from_cache(
    sample_pdf: Path, tmp_path: Path
) -> None:
    workdir = tmp_path / "work"
    cache = Cache(workdir / "cache")
    ledger = Ledger(workdir / "ledger.jsonl")
    first = run_cascade(
        sample_pdf,
        cache=cache,
        ledger=ledger,
        budget=Budget.unlimited(),
        workdir=workdir,
    )
    resumed = run_cascade(
        sample_pdf,
        cache=cache,
        ledger=ledger,
        budget=Budget.unlimited(),
        workdir=workdir,
        resume=True,
    )
    assert resumed.document.to_json() == first.document.to_json()


def test_run_cascade_budget_zero(sample_pdf: Path, tmp_path: Path) -> None:
    workdir = tmp_path / "work"
    result = run_cascade(
        sample_pdf,
        cache=Cache(workdir / "cache"),
        ledger=Ledger(workdir / "ledger.jsonl"),
        budget=Budget(max_calls=0),
        workdir=workdir,
    )
    assert result.ledger.calls == 0
    assert any(w.code == "CASCADE_BUDGET_EXHAUSTED" for w in result.document.warnings)


def test_cascade_dry_run(sample_pdf: Path) -> None:
    result = runner.invoke(app, ["cascade", str(sample_pdf), "--dry-run"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["tier"] == "balanced"
    assert payload["pages"][0]["plan"] == ["parse"]


def test_cascade_command_writes_output(sample_pdf: Path, tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    result = runner.invoke(
        app, ["cascade", str(sample_pdf), "--ledger", str(ledger), "--view", "text"]
    )
    assert result.exit_code == 0, result.output
    assert ledger.exists()
    assert "Page 1" in result.output
