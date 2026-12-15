#!/usr/bin/env python3
"""Collect books that need model assistance for ToC enrichment.

Runs the enrich-toc pipeline over a library directory (strictly read-only),
keeps the books whose proposal is empty or too thin, and writes a JSON work
list for a model session that can inspect the hard ToC pages with the
pdf_* tools. The model's proposals are still verified by the same
deterministic gates before anything is applied.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from calpdf import enrich  # noqa: E402

DEFAULT_REPORT = Path(
    "/data/media/datasets/icdar-book-structure/reports/hybrid-failures.json"
)


def collect_pdfs(paths: list[Path]) -> list[Path]:
    """Expand files and directories into a sorted, deduplicated PDF list."""
    found: dict[Path, None] = {}
    for path in paths:
        if path.is_dir():
            for pdf in sorted(path.rglob("*.pdf")):
                found[pdf] = None
        elif path.suffix.lower() == ".pdf":
            found[path] = None
    return sorted(found)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="PDFs or directories")
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=DEFAULT_REPORT,
        help="JSON work list destination",
    )
    parser.add_argument(
        "--min-entries",
        type=int,
        default=3,
        help="A book with fewer proposed entries is a failure (default 3)",
    )
    parser.add_argument("--limit", type=int, default=0, help="Stop after N books")
    parser.add_argument(
        "--cache-dir", type=Path, default=None, help="Extraction cache directory"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    pdfs = collect_pdfs(args.paths)
    if args.limit:
        pdfs = pdfs[: args.limit]

    failures: list[dict] = []
    done = 0
    for path in pdfs:
        try:
            report = enrich.collect_enrich(path, cache_dir=args.cache_dir)
        except Exception as exc:  # one bad book must not stop the batch
            failures.append(
                {"path": str(path), "reason": "error", "error": str(exc)[:200]}
            )
            continue
        done += 1
        entries = report.get("entries") or []
        stats = report.get("stats") or {}
        parsed = len(stats.get("raw_parsed") or [])
        if len(entries) >= args.min_entries and not (
            parsed >= 8 and len(entries) < parsed / 4
        ):
            continue
        if not entries:
            reason = "no_entries"
        elif parsed >= 8 and len(entries) < parsed / 4:
            reason = "toc_collapse"
        else:
            reason = "few_entries"
        failures.append(
            {
                "path": str(path),
                "reason": reason,
                "pages": report.get("pages"),
                "toc_pages": report.get("toc_pages"),
                "entries": len(entries),
                "stats": report.get("stats"),
            }
        )

    payload = {"evaluated": done, "total": len(pdfs), "failures": failures}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    print(
        f"{len(failures)} of {done} books need attention, work list at {args.output}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
