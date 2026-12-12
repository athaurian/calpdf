#!/usr/bin/env python3
"""Build the locked dev/holdout split for the calpdf evaluation corpora.

The split is written as one small JSON file outside the repository (by
default under /data/media/datasets) and consumed by ``evaluate-enrich.py``
and ``evaluate-links.py`` through ``--holdout``.

Books are stratified by their current title-F1 bucket and by whether a
printed ToC was detected, both read from a previous harness output. Inside a
stratum the order is ``sha256(seed:bookid)``, so the split is deterministic
and does not depend on the Python random implementation. Holdout books are
meant for milestone evaluation only: every inner-loop run uses the dev side.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Optional

DEFAULT_OUTPUT = Path("/data/media/datasets/icdar-book-structure/holdout-split.json")

_BLOCK_NAME = re.compile(r"^(.+)\.pdf$")
_BLOCK_PROGRESS = re.compile(r"^\s+proposed (\d+)\s+reference (\d+)\s+matched")
_BLOCK_TITLE = re.compile(r"^\s+title\s+P ([\d.]+)\s+R ([\d.]+)\s+F1 ([\d.]+)")


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--icdar-results",
        type=Path,
        required=True,
        help="Harness output text for the ICDAR corpus (one block per book)",
    )
    parser.add_argument(
        "--calibre-results",
        type=Path,
        required=True,
        help="Harness output text for the Calibre corpus (one block per book)",
    )
    parser.add_argument(
        "--calibre-root",
        type=Path,
        default=Path("/data/media/calibre"),
        help=(
            "Calibre library root used to expand duplicate file names into "
            "unique absolute paths (default: /data/media/calibre)"
        ),
    )
    parser.add_argument(
        "--arxiv-dataset",
        type=Path,
        default=Path("/data/media/datasets/arxiv-links"),
        help="arXiv corpus root with pdfs/ and link-scan.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Split JSON to write (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--icdar-holdout",
        type=int,
        default=264,
        help="ICDAR holdout size (default 264)",
    )
    parser.add_argument(
        "--calibre-holdout",
        type=int,
        default=20,
        help="Calibre holdout size (default 20)",
    )
    parser.add_argument(
        "--arxiv-holdout-fraction",
        type=float,
        default=0.25,
        help="arXiv holdout fraction (default 0.25)",
    )
    parser.add_argument(
        "--seed",
        default="calpdf-holdout-v1",
        help="Seed for the hash ordering (default calpdf-holdout-v1)",
    )
    return parser.parse_args(argv)


def parse_harness_output(path: Path) -> dict[str, dict[str, object]]:
    """Parse per-book blocks from a harness run into bookid -> signals.

    A block starts with ``NAME.pdf`` and carries a progress line with the
    proposed/reference counts and the detected ToC pages, then a title metric
    line. Blocks without a title line (errors) are skipped.
    """
    books: dict[str, dict[str, object]] = {}
    current: Optional[str] = None
    toc_seen: Optional[bool] = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        name = _BLOCK_NAME.match(line.strip())
        if name and not line.startswith(" "):
            current = name.group(1)
            toc_seen = None
            continue
        if current is None:
            continue
        if _BLOCK_PROGRESS.match(line):
            toc = re.search(r"toc (\[[^\]]*\])", line)
            if toc is not None:
                toc_seen = toc.group(1) != "[]"
            continue
        title = _BLOCK_TITLE.match(line)
        if title is not None:
            books[current] = {
                "f1": float(title.group(3)),
                "toc": bool(toc_seen),
            }
            current = None
    return books


def score_bucket(f1: float) -> str:
    """Bucket a title F1 into the five strata used by the split."""
    if f1 <= 0.0:
        return "0"
    if f1 < 0.25:
        return "(0,0.25)"
    if f1 < 0.5:
        return "[0.25,0.5)"
    if f1 < 0.75:
        return "[0.5,0.75)"
    return "[0.75,1]"


def _rank(identifier: str, seed: str) -> str:
    return hashlib.sha256(f"{seed}:{identifier}".encode()).hexdigest()


def stratified_split(
    signals: dict[str, dict[str, object]], holdout: int, seed: str
) -> tuple[list[str], list[str], dict[str, dict[str, int]]]:
    """Split ids into (dev, holdout) with per-stratum holdout counts.

    Strata are (score bucket, detected ToC). The holdout count per stratum is
    the floor of its proportional share, and the remaining seats go to the
    largest fractional remainders, tie-broken by stratum key. Within a stratum
    the lowest hash ranks go to holdout.
    """
    strata: dict[tuple[str, bool], list[str]] = defaultdict(list)
    for identifier, signal in signals.items():
        strata[(score_bucket(float(signal["f1"])), bool(signal["toc"]))].append(
            identifier
        )
    total = sum(len(ids) for ids in strata.values())
    target = min(holdout, total)
    exact = {
        key: len(ids) * target / total if total else 0.0 for key, ids in strata.items()
    }
    counts = {key: int(value) for key, value in exact.items()}
    remaining = target - sum(counts.values())
    order = sorted(
        strata,
        key=lambda key: (-(exact[key] - counts[key]), key[0], key[1]),
    )
    for key in order[:remaining]:
        counts[key] += 1
    dev: list[str] = []
    held: list[str] = []
    composition: dict[str, dict[str, int]] = {}
    for key in sorted(strata):
        ids = sorted(strata[key], key=lambda identifier: _rank(identifier, seed))
        take = counts[key]
        held.extend(ids[:take])
        dev.extend(ids[take:])
        composition[f"{key[0]}|toc={str(key[1]).lower()}"] = {
            "total": len(ids),
            "dev": len(ids) - take,
            "holdout": take,
        }
    return sorted(dev), sorted(held), composition


def arxiv_split(
    dataset: Path, fraction: float, seed: str
) -> tuple[list[str], list[str]]:
    """Split the arXiv papers by hash, stratified on having internal links."""
    pdfs = sorted(path.stem for path in (dataset / "pdfs").glob("*.pdf"))
    with_links: set[str] = set()
    scan = dataset / "link-scan.json"
    if scan.is_file():
        for row in json.loads(scan.read_text()):
            if "error" not in row and row.get("internal", 0) >= 5:
                with_links.add(str(row["id"]))
    strata: dict[bool, list[str]] = defaultdict(list)
    for identifier in pdfs:
        strata[identifier in with_links].append(identifier)
    dev: list[str] = []
    held: list[str] = []
    for key in sorted(strata):
        ids = sorted(strata[key], key=lambda identifier: _rank(identifier, seed))
        take = round(len(ids) * fraction)
        held.extend(ids[:take])
        dev.extend(ids[take:])
    return sorted(dev), sorted(held)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    icdar_signals = parse_harness_output(args.icdar_results)
    calibre_names = parse_harness_output(args.calibre_results)
    # Calibre books can share a file name across author directories, so the
    # harness name is expanded to the unique absolute path when possible.
    by_name: dict[str, list[Path]] = {}
    if args.calibre_root.is_dir():
        for candidate in args.calibre_root.rglob("*.pdf"):
            by_name.setdefault(candidate.name, []).append(candidate)
    calibre_signals: dict[str, dict[str, object]] = {}
    for name, signal in calibre_names.items():
        matches = sorted(by_name.get(f"{name}.pdf", []))
        if matches:
            for match in matches:
                calibre_signals[str(match)] = signal
        else:
            calibre_signals[name] = signal
    if not icdar_signals or not calibre_signals:
        print("Error: no per-book blocks found in the harness output.", file=sys.stderr)
        return 1
    icdar_dev, icdar_holdout, icdar_composition = stratified_split(
        icdar_signals, args.icdar_holdout, args.seed
    )
    calibre_dev, calibre_holdout, calibre_composition = stratified_split(
        calibre_signals, args.calibre_holdout, args.seed
    )
    arxiv_dev, arxiv_holdout = arxiv_split(
        args.arxiv_dataset, args.arxiv_holdout_fraction, args.seed
    )
    split = {
        "seed": args.seed,
        "method": (
            "Within each stratum (title-F1 bucket x detected-ToC), ids are "
            "ranked by sha256(seed:id) and the holdout takes the lowest ranks "
            "up to the stratum's proportional share (largest remainder)."
        ),
        "policy": (
            "Holdout books are evaluated only at milestones, never during "
            "inner-loop tuning."
        ),
        "corpora": {
            "icdar": {
                "dev": icdar_dev,
                "holdout": icdar_holdout,
                "composition": icdar_composition,
            },
            "calibre": {
                "dev": calibre_dev,
                "holdout": calibre_holdout,
                "composition": calibre_composition,
            },
            "arxiv": {"dev": arxiv_dev, "holdout": arxiv_holdout},
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(split, indent=1, sort_keys=True) + "\n")
    print(
        f"Wrote {args.output}: icdar dev {len(icdar_dev)} holdout "
        f"{len(icdar_holdout)}, calibre dev {len(calibre_dev)} holdout "
        f"{len(calibre_holdout)}, arxiv dev {len(arxiv_dev)} holdout "
        f"{len(arxiv_holdout)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
