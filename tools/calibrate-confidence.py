#!/usr/bin/env python3
"""Fit the provenance-tier calibration table with book-grouped CV.

Input is one or more JSONL dumps of evaluated entries. Each row needs
``book``, ``tier``, ``bucket`` and ``matched`` (see the ``--dump-confidence``
option of ``tools/evaluate-enrich.py``). Labels are passed as
``LABEL=PATH`` so books from different corpora never collide.

The estimator never pools entries. For one tier and bucket it first computes a
precision per book, then averages the books equally and shrinks that mean
toward the tier prior with a few pseudo-books:

    p_bucket = (sum over books of p_book + m * prior) / (B + m)

Five-fold cross-validation is grouped by book. The script prints the frozen
table for ``src/calpdf/confidence.py`` plus the out-of-fold precision of each
bucket, so the monotonicity of the fitted table can be audited.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Optional

PSEUDO_BOOKS = 3.0
FOLDS = 5


def load_rows(specs: list[str]) -> list[dict]:
    """Read labeled JSONL dumps into rows with a corpus-qualified book id."""
    rows: list[dict] = []
    for spec in specs:
        label, _, name = spec.partition("=")
        if not name:
            raise SystemExit(f"Expected LABEL=PATH, got {spec!r}")
        with Path(name).open(encoding="utf-8") as handle:
            for line in handle:
                row = json.loads(line)
                row["book"] = f"{label}:{row['book']}"
                row["corpus"] = label
                rows.append(row)
    return rows


def book_precisions(rows: Iterable[dict]) -> dict[str, float]:
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for row in rows:
        counts[row["book"]][1] += 1
        if row["matched"]:
            counts[row["book"]][0] += 1
    return {book: hit / total for book, (hit, total) in counts.items() if total}


def mean_precision(rows: Iterable[dict]) -> Optional[float]:
    precisions = book_precisions(rows)
    if not precisions:
        return None
    return sum(precisions.values()) / len(precisions)


def estimate(
    rows: list[dict], prior: float, pseudo_books: float = PSEUDO_BOOKS
) -> float:
    """Shrink the book-weighted mean toward the prior."""
    precisions = book_precisions(rows)
    if not precisions:
        return prior
    total = sum(precisions.values()) + pseudo_books * prior
    return total / (len(precisions) + pseudo_books)


def fold_of(book: str) -> int:
    digest = hashlib.sha256(book.encode("utf-8")).digest()
    return digest[0] % FOLDS


def fit(
    rows: list[dict], train: Optional[list[dict]] = None
) -> dict[str, tuple[float, ...]]:
    source = rows if train is None else train
    tiers = sorted({row["tier"] for row in rows if row["tier"]})
    table: dict[str, tuple[float, ...]] = {}
    for tier in tiers:
        tier_rows = [row for row in source if row["tier"] == tier]
        prior = mean_precision(tier_rows)
        if prior is None:
            prior = 0.5
        buckets = sorted({row["bucket"] for row in rows if row["tier"] == tier})
        values = []
        for bucket in buckets:
            bucket_rows = [row for row in tier_rows if row["bucket"] == bucket]
            values.append(round(estimate(bucket_rows, prior), 4))
        table[tier] = tuple(values)
    return table


def out_of_fold(rows: list[dict]) -> list[dict]:
    predicted: list[dict] = []
    for fold in range(FOLDS):
        test = [row for row in rows if fold_of(row["book"]) == fold]
        train = [row for row in rows if fold_of(row["book"]) != fold]
        table = fit(rows, train)
        for row in test:
            values = table.get(row["tier"])
            if not values:
                continue
            bucket = min(row["bucket"], len(values) - 1)
            predicted.append({**row, "predicted": values[bucket]})
    return predicted


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rows",
        action="append",
        required=True,
        metavar="LABEL=PATH",
        help="JSONL confidence dump, repeatable",
    )
    args = parser.parse_args()
    rows = load_rows(args.rows)
    table = fit(rows)
    print("Fitted table:")
    print("CALIBRATION: dict[str, tuple[float, ...]] = {")
    for tier, values in table.items():
        rendered = ", ".join(f"{value:.4f}" for value in values)
        print(f"    {tier!r}: ({rendered}),")
    print("}")
    print()
    print("Per tier (book-weighted):")
    for tier in table:
        tier_rows = [row for row in rows if row["tier"] == tier]
        prior = mean_precision(tier_rows) or 0.0
        books = len(book_precisions(tier_rows))
        print(f"  {tier:<32} prior {prior:.3f}  books {books}")
    print()
    predicted = out_of_fold(rows)
    print("Out-of-fold precision by tier and bucket:")
    groups: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for row in predicted:
        groups[(row["tier"], row["bucket"])].append(row)
    for key in sorted(groups):
        group = groups[key]
        mean = mean_precision(group) or 0.0
        hits = sum(1 for row in group if row["matched"])
        print(
            f"  {key[0]:<32} b{key[1]}  books {len(book_precisions(group)):>4} "
            f"n {len(group):>6}  book-mean {mean:.3f}  pooled {hits / len(group):.3f}"
        )
    print()
    print("Monotonicity audit inside each tier (book-mean, out of fold):")
    for tier in table:
        values = [
            mean_precision(groups[(tier, bucket)]) or 0.0
            for bucket in sorted({key[1] for key in groups if key[0] == tier})
        ]
        violations = sum(
            1
            for left, right in zip(values, values[1:], strict=False)
            if right > left + 0.02
        )
        shown = " ".join(f"{value:.3f}" for value in values)
        print(f"  {tier:<32} [{shown}] violations {violations}")


if __name__ == "__main__":
    main()
