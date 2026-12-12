#!/usr/bin/env python3
"""Consolidate several Markdown documents into one delimited review package.

Each input document is preceded by a prominent marker so a reader (human or
model) can tell where one document ends and the next begins. Intended for
pasting into a chat window that cannot accept file attachments.

Usage:
    build-review-package.py -o out.md doc1.md doc2.md ...
"""

from __future__ import annotations

import argparse
from pathlib import Path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", "-o", type=Path, required=True, help="Consolidated output file"
    )
    parser.add_argument(
        "--title", default="calpdf review package", help="Package title"
    )
    parser.add_argument("inputs", nargs="+", type=Path, help="Markdown files in order")
    return parser.parse_args(argv)


def build(title: str, inputs: list[Path]) -> str:
    names = [path.name for path in inputs]
    lines = [f"# {title}", ""]
    lines.append(f"{len(inputs)} documents follow, separated by DOCUMENT markers.")
    lines.append("")
    for index, name in enumerate(names, start=1):
        lines.append(f"{index}. {name}")
    lines.append("")
    for index, (path, name) in enumerate(zip(inputs, names, strict=True), start=1):
        lines.append("")
        lines.append("---")
        lines.append("")
        lines.append(f"# ===== DOCUMENT {index} of {len(inputs)}: {name} =====")
        lines.append("")
        text = path.read_text(encoding="utf-8").rstrip("\n")
        lines.append(text)
        lines.append("")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    for path in args.inputs:
        if not path.is_file():
            print(f"Error: {path} is not a file", flush=True)
            return 1
    package = build(args.title, args.inputs)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(package, encoding="utf-8")
    print(f"Wrote {args.output} ({len(package)} chars, {len(args.inputs)} documents)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
