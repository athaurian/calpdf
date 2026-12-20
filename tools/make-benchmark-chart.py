#!/usr/bin/env python3
"""Generate the benchmark chart in CONTRIBUTING.md with matplotlib.

Two SVGs are written, `docs/assets/benchmark.svg` for light mode and
`docs/assets/benchmark-dark.svg` for dark mode, and CONTRIBUTING references them
through a `<picture>` element between the `benchmarks:start` and
`benchmarks:end` markers. GitHub sanitizes inline SVG in Markdown, while an SVG
file referenced as an image renders. The background stays transparent and the
palette follows GitHub's own colors, so the chart sits on the page instead of
in a white box.

Run with:
    uv run --with matplotlib --with fonttools --with brotli \
        tools/make-benchmark-chart.py
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from fontTools.ttLib import TTFont  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / "CONTRIBUTING.md"
ASSET = REPO / "docs" / "assets" / "benchmark.svg"
DARK_ASSET = REPO / "docs" / "assets" / "benchmark-dark.svg"
FONT = REPO / "docs" / "fonts" / "geist-variable.woff2"

START = "<!-- benchmarks:start -->"
END = "<!-- benchmarks:end -->"

# Full-corpus numbers only (see the documentation verification ledger).
TOC = {
    "Calibre library\n(70 books)": {"precision": 0.953, "recall": 0.440, "f1": 0.602},
    "ICDAR 2013\n(964 books)": {"precision": 0.483, "recall": 0.385, "f1": 0.429},
}
LINKS = {
    "arXiv\n(100 papers)": {"precision": 0.993, "recall": 0.191},
    "book audit\n(12 books)": {"precision": 0.979},
}

# ICDAR 2013 book-structure competition winner (MDCS), title-level F1. Same
# metric family as ours, but a different title matcher and per-book macro
# averaging. Its complete-entry F1 (title, depth and page all correct) is
# 43.61%, quoted in the caption.
BASELINE = {"value": 0.5959, "label": "ICDAR 2013 winner, title F1"}

COLORS = {
    "precision": "#0969da",
    "recall": "#9a6700",
    "f1": "#1a7f37",
    "muted": "#656d76",
    "grid": "#d8dee4",
}
# GitHub's dark palette, swapped in for the dark-mode file.
DARK_COLORS = {
    "#0969da": "#58a6ff",
    "#9a6700": "#d29922",
    "#1a7f37": "#3fb950",
    "#656d76": "#8b949e",
    "#d8dee4": "#30363d",
}


def simplify_styles(svg: str) -> str:
    """Turn style="a: b; c: d" into SVG presentation attributes (no semicolons)."""

    def replace(match: re.Match[str]) -> str:
        declarations = []
        for declaration in match.group(1).split(";"):
            key, _, value = declaration.partition(":")
            key = key.strip()
            value = value.strip()
            # Geist is set from the stylesheet, and empty declarations are noise.
            if not key or not value or key == "font-family":
                continue
            declarations.append(f'{key}="{value}"')
        return " ".join(declarations)

    svg = re.sub(r'style="([^"]*)"', replace, svg)
    return re.sub(r"<style[^>]*>.*?</style>\s*", "", svg, flags=re.S)


def load_geist() -> str:
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "Geist.ttf"
        font = TTFont(FONT)
        font.flavor = None
        font.save(target)
        font_manager.fontManager.addfont(str(target))
        return font_manager.FontProperties(fname=str(target)).get_name()


def grouped(ax, groups, keys, labels):
    width = 0.8 / len(keys)
    for index, key in enumerate(keys):
        values = [group.get(key, 0.0) for group in groups.values()]
        positions = [position + index * width for position in range(len(groups))]
        bars = ax.bar(
            positions,
            values,
            width=width,
            color=COLORS[key],
            label=labels[key],
            edgecolor="none",
        )
        for bar, value in zip(bars, values, strict=True):
            if value <= 0:
                continue
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                value + 0.015,
                f"{value * 100:.1f}%",
                ha="center",
                va="bottom",
                fontsize=7.5,
                color=COLORS["muted"],
            )
    centers = [
        position + (len(keys) - 1) * width / 2 for position in range(len(groups))
    ]
    ax.set_xticks(centers)
    ax.set_xticklabels(list(groups), fontsize=8.5, color=COLORS["muted"])


def style(ax):
    ax.set_ylim(0, 1.08)
    ax.set_yticks([0, 0.25, 0.5, 0.75, 1.0])
    ax.set_yticklabels(["0%", "25%", "50%", "75%", "100%"], fontsize=7.5)
    ax.tick_params(axis="y", colors=COLORS["muted"], length=0)
    ax.tick_params(axis="x", length=0)
    ax.yaxis.grid(True, color=COLORS["grid"], linewidth=0.7)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(COLORS["grid"])


def build(font_family: str) -> str:
    plt.rcParams.update(
        {
            "font.family": font_family,
            "svg.fonttype": "none",
            "text.color": COLORS["muted"],
            "axes.labelcolor": COLORS["muted"],
            "figure.dpi": 100,
        }
    )
    figure, (left, right) = plt.subplots(
        1,
        2,
        figsize=(5.8, 2.15),
        gridspec_kw={"width_ratios": [3, 2], "wspace": 0.28},
    )

    grouped(
        left,
        TOC,
        ["precision", "recall", "f1"],
        {"precision": "Precision", "recall": "Recall", "f1": "F1"},
    )
    left.set_title(
        "ToC title-level metrics", fontsize=9, color=COLORS["muted"], loc="left"
    )
    if BASELINE:
        left.axhline(
            BASELINE["value"],
            color=COLORS["muted"],
            linewidth=1,
            linestyle=(0, (4, 3)),
            zorder=3,
        )
        left.text(
            1.015,
            BASELINE["value"],
            f"{BASELINE['value'] * 100:.1f}%",
            transform=left.get_yaxis_transform(),
            ha="right",
            va="bottom",
            fontsize=7,
            color=COLORS["muted"],
            fontstyle="italic",
        )

    grouped(
        right,
        LINKS,
        ["precision", "recall"],
        {"precision": "Precision", "recall": "Recall"},
    )
    right.set_title("link-refs", fontsize=9, color=COLORS["muted"], loc="left")

    for ax in (left, right):
        style(ax)

    handles = [
        Patch(color=COLORS["precision"], label="Precision"),
        Patch(color=COLORS["recall"], label="Recall"),
        Patch(color=COLORS["f1"], label="F1"),
    ]
    if BASELINE:
        handles.append(
            Patch(
                facecolor="none",
                edgecolor=COLORS["muted"],
                linestyle=(0, (4, 3)),
                label=BASELINE["label"],
            )
        )
    figure.legend(
        handles=handles,
        loc="lower center",
        ncol=4 if BASELINE else 3,
        frameon=False,
        fontsize=7.5,
        bbox_to_anchor=(0.5, -0.02),
        handlelength=1.6,
        columnspacing=1.4,
    )
    figure.subplots_adjust(left=0.07, right=0.98, top=0.88, bottom=0.28)

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "chart.svg"
        figure.savefig(target, format="svg", transparent=True)
        svg = target.read_text(encoding="utf-8")
    plt.close(figure)

    # Inline-ready: drop the XML prologue, doctype, and metadata.
    svg = re.sub(r"<\?xml[^>]*\?>\s*", "", svg)
    svg = re.sub(r"<!DOCTYPE[^>]*>\s*", "", svg)
    svg = re.sub(r"<metadata>.*?</metadata>\s*", "", svg, flags=re.S)
    svg = re.sub(r"<!--.*?-->\s*", "", svg, flags=re.S)
    svg = simplify_styles(svg)
    svg = svg.replace(
        "<svg ",
        '<svg font-family="Helvetica, Arial, sans-serif" ',
        1,
    )
    # Transparent background, with padding for breathing room on the page.
    match = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg)
    if match:
        width, height = (float(value) for value in match.groups())
        pad = 8
        svg = svg.replace(
            match.group(0),
            f'viewBox="-{pad} -{pad} {width + 2 * pad:.1f} {height + 2 * pad:.1f}"',
        )
        svg = svg.replace(f'width="{width}pt"', f'width="{width + 2 * pad:.1f}pt"')
        svg = svg.replace(
            f'height="{height}pt"', f'height="{height + 2 * pad:.1f}pt"'
        )
    return svg.strip()


def replace_block(document: str) -> str:
    caption = (
        '<p class="benchmark-caption">Title-level precision, recall, and F1 for '
        "ToC enrichment on the Calibre library and the full ICDAR 2013 Book "
        "Structure Extraction set, and "
        "precision and recall for link-refs on the arXiv sample, and precision "
        "on the book audit. The dashed line is the ICDAR 2013 competition "
        "winner's title F1 (59.6%), for context only, since it uses a different "
        "title matcher and "
        "per-book macro-averaging. Its complete-entry F1, which also requires "
        "correct depth and page, is 43.6%. No public baseline exists for "
        "internal cross-reference link detection, and the nearest published "
        "work reports on footnotes and figure captions instead.</p>"
    )
    picture = (
        '<p align="center">\n'
        '  <picture>\n'
        '    <source media="(prefers-color-scheme: dark)" '
        'srcset="docs/assets/benchmark-dark.svg">\n'
        '    <img src="docs/assets/benchmark.svg" alt="Benchmark chart for ToC '
        'enrichment and link-refs, with the ICDAR 2013 winner baseline.">\n'
        '  </picture>\n'
        '</p>'
    )
    block = f'{START}\n{picture}\n{caption}\n{END}'
    pattern = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
    if not pattern.search(document):
        raise SystemExit(f"markers not found in {DOC}")
    return pattern.sub(lambda _: block, document)


def main() -> int:
    family = load_geist()
    svg = build(family)
    ASSET.parent.mkdir(parents=True, exist_ok=True)
    ASSET.write_text(svg + "\n", encoding="utf-8")
    dark = svg
    for light_color, dark_color in DARK_COLORS.items():
        dark = dark.replace(light_color, dark_color)
    DARK_ASSET.write_text(dark + "\n", encoding="utf-8")
    document = DOC.read_text(encoding="utf-8")
    DOC.write_text(replace_block(document), encoding="utf-8")
    print(f"charts written to {ASSET} and {DARK_ASSET}, block into {DOC}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
