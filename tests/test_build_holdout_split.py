import importlib.util
import sys
from pathlib import Path
from typing import Any

HARNESS_PATH = Path(__file__).resolve().parents[1] / "tools" / "build-holdout-split.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("build_holdout_split", HARNESS_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


harness = _load()


def test_score_bucket_boundaries():
    assert harness.score_bucket(0.0) == "0"
    assert harness.score_bucket(0.1) == "(0,0.25)"
    assert harness.score_bucket(0.25) == "[0.25,0.5)"
    assert harness.score_bucket(0.5) == "[0.5,0.75)"
    assert harness.score_bucket(1.0) == "[0.75,1]"


def test_stratified_split_is_deterministic_and_exact():
    signals = {
        f"book{index}": {"f1": (index % 5) / 4, "toc": index % 2 == 0}
        for index in range(40)
    }
    dev, holdout, composition = harness.stratified_split(signals, 12, "seed")
    assert len(dev) + len(holdout) == 40
    assert len(holdout) == 12
    assert set(dev).isdisjoint(holdout)
    assert sum(item["holdout"] for item in composition.values()) == 12
    assert harness.stratified_split(signals, 12, "seed") == (
        dev,
        holdout,
        composition,
    )
    assert harness.stratified_split(signals, 12, "other")[1] != holdout


def test_parse_harness_output_reads_blocks(tmp_path: Path):
    output = tmp_path / "run.txt"
    output.write_text(
        "A.pdf\n"
        "  proposed 3  reference 4  matched 2  toc [7, 8]  mapping page-labels\n"
        "  title     P 0.500  R 0.500  F1 0.500\n"
        "B.pdf\n"
        "  proposed 1  reference 2  matched 0  toc []  mapping heading-only\n"
        "  title     P 0.000  R 0.000  F1 0.000\n"
        "C.pdf\n"
        "  error: unreadable\n"
    )
    books = harness.parse_harness_output(output)
    assert books == {
        "A": {"f1": 0.5, "toc": True},
        "B": {"f1": 0.0, "toc": False},
    }
