#!/usr/bin/env python3
"""Evaluate ``link-refs`` against author-written internal links in arXiv PDFs.

The arXiv corpus stores born-digital LaTeX papers. Their ``hyperref`` links are
internal ``/Link`` annotations with a ``/GoTo`` destination, so the PDF itself
is the ground truth: source page, source rectangle, and destination page.

The harness selects papers that carry internal links, extracts the existing
annotations, runs ``linkrefs.plan_links`` on a copy of each paper (library
form, never the CLI), and matches the generated links against the ground
truth. A generated link is a true positive when its source rectangle overlaps
a ground-truth rectangle and its target page equals the ground-truth
destination page.

Because ``hyperref`` also links citations, theorems, and footnotes that
``link-refs`` intentionally ignores, the harness reports both the unfiltered
numbers and the numbers restricted to the reference kinds the detector
supports. The filter rule is explicit in ``filter_ground_truth`` and printed
in the aggregate report.

An unmatched generated link is not automatically a false positive: the author
may simply have omitted ``\\ref{}``. The harness therefore treats the author's
hyperref links as positive-unlabeled data and reports a strict lower-bound
precision, an audited estimate with a Wilson interval, and supported-kind
recall together. Each unmatched link is adjudicated by a deterministic
pre-adjudicator (a canonical caption or heading on the target page), then by
the frozen append-only ledger, and otherwise stays UNCLASSIFIED, which counts
as a false positive in the lower bound. The ledger is keyed by paper, source
page, kind, normalized anchor, target page and a context digest, so a verdict
cannot silently migrate to a different context.

The run is deterministic (papers are sorted, sampling is seeded) and read-only
(the input PDFs are never written to, and the copy under ``--work-dir`` is
removed unless ``--keep-copies`` is given).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import html
import json
import math
import re
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from calpdf import linkrefs  # noqa: E402
from calpdf.document import _page_geometry  # noqa: E402
from calpdf.textnorm import _number_key  # noqa: E402

DEFAULT_DATASET = Path("/data/media/datasets/arxiv-links")
DEFAULT_WORK_DIR = Path("/tmp/opencode/link-eval-work")
DEFAULT_LEDGER = REPO_ROOT / "tools" / "adjudications" / "arxiv.jsonl"

AUTO_JUDGE = "deterministic"
LEDGER_JUDGE = "agent-round3"

# Reference kinds the filter keeps. page, section, figure, and table are
# emitted by linkrefs today (table references travel through the figure
# detector). equation is listed as supported by the evaluation spec, but the
# current detector has no equation path, so equation ground truth can only
# lower recall and can never produce a false positive.
SUPPORTED_KINDS = ("page", "section", "figure", "table", "equation")
KIND_ORDER = ("page", "section", "figure", "table", "equation")

_NAMED_KINDS = {
    "equation": "equation",
    "eq": "equation",
    "cite": "citation",
    "citation": "citation",
    "bibcite": "citation",
    "bibr": "citation",
    "figure": "figure",
    "fig": "figure",
    "subfigure": "figure",
    "table": "table",
    "tab": "table",
    "section": "section",
    "subsection": "section",
    "subsubsection": "section",
    "chapter": "section",
    "appendix": "section",
    "part": "section",
    "paragraph": "section",
    "page": "page",
    "hfootnote": "footnote",
    "footnote": "footnote",
    "fn": "footnote",
    "theorem": "theorem",
    "thm": "theorem",
    "lemma": "theorem",
    "lem": "theorem",
    "proposition": "theorem",
    "prop": "theorem",
    "corollary": "theorem",
    "cor": "theorem",
    "definition": "theorem",
    "defin": "theorem",
    "remark": "theorem",
    "rem": "theorem",
    "example": "theorem",
    "claim": "theorem",
    "assumption": "theorem",
    "conjecture": "theorem",
    "proof": "theorem",
    "exercise": "theorem",
    "item": "item",
    "enumi": "item",
    "enumii": "item",
    "enumiii": "item",
    "algocf": "algorithm",
    "algocfline": "algorithm",
    "algorithm": "algorithm",
}

_PAGE_TAG = re.compile(r"<page\s+([^>]*)>")
_WORD_TAG = re.compile(r"<word\s+([^>]*)>(.*?)</word>", re.S)
_ATTR = re.compile(r'([\w-]+)\s*=\s*"([^"]*)"')

_TEXT_KINDS = (
    (re.compile(r"^(?:pages?|pp?\.)\s*[a-z]?-?\d"), "page"),
    (
        re.compile(r"^(?:sections?|sec\.|\u00a7|chapters?|ch\.|appendix|part)\s*\S"),
        "section",
    ),
    (re.compile(r"^(?:figures?|figs?\.?|plates?)\s*\S"), "figure"),
    (re.compile(r"^(?:tables?|tabs?\.?)\s*\S"), "table"),
    (re.compile(r"^(?:equations?|eqs?\.?|formula)\s*\(?\d"), "equation"),
    (
        re.compile(
            r"^(?:theorems?|lemmas?|corollary|cor\.|propositions?|prop\.|"
            r"definitions?|def\.|remarks?|claims?|assumptions?)\s*\d"
        ),
        "theorem",
    ),
)
_CITATION_TEXT = re.compile(r"^\[[\d,;\s\u2013-]+\]")
_BARE_PAREN_NUMBER = re.compile(r"^\(\d+(?:\.\d+)*\)$")
_FOOTNOTE_TEXT = re.compile(r"^[\d*\u2020\u2021\u00a7\u00b6]+$")


@dataclass
class GroundTruthLink:
    """One existing internal link annotation in the source paper."""

    source_page: int
    rect: tuple[float, float, float, float]
    target_page: Optional[int]
    dest_name: Optional[str]
    text: str
    kind: str


@dataclass
class GeneratedLink:
    """One link proposed by ``linkrefs.plan_links``."""

    source_page: int
    rect: tuple[float, float, float, float]
    target_page: int
    kind: str
    text: str


# ---------------------------------------------------------------------------
# Argument handling
# ---------------------------------------------------------------------------


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate link-refs against the internal hyperref links of an arXiv corpus."
        )
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="PDFs to evaluate instead of the dataset (optional)",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET,
        help=(
            "arXiv corpus root with link-scan.json and pdfs/ "
            f"(default: {DEFAULT_DATASET})"
        ),
    )
    parser.add_argument(
        "--min-internal",
        type=int,
        default=5,
        help="Only papers with at least this many internal links (default 5)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Evaluate at most this many papers, 0 means all (default 0)",
    )
    parser.add_argument(
        "--sample",
        type=int,
        default=0,
        help="Deterministically sample this many papers before --limit (default 0)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=0,
        help="Seed for --sample selection (default 0)",
    )
    parser.add_argument(
        "--min-overlap",
        type=float,
        default=0.25,
        help=(
            "Minimum intersection over the smaller rectangle for a match (default 0.25)"
        ),
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=30,
        help="ToC search window passed to plan_links (default 30)",
    )
    parser.add_argument(
        "--max-links",
        type=int,
        default=500,
        help="Maximum links per paper passed to plan_links (default 500)",
    )
    parser.add_argument(
        "--jobs",
        "-j",
        type=int,
        default=1,
        help="Evaluate this many papers in parallel processes (default 1)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable the extraction cache",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=None,
        help="Directory for cached extraction results (default: user cache dir)",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=DEFAULT_WORK_DIR,
        help=f"Where paper copies are made (default: {DEFAULT_WORK_DIR})",
    )
    parser.add_argument(
        "--keep-copies",
        action="store_true",
        help="Keep the paper copies in --work-dir instead of removing them",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="List the unmatched generated links per paper",
    )
    parser.add_argument(
        "--dump-mismatches",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            "Write every unmatched generated link as JSONL to PATH, with the "
            "source and target page text and the overlapping ground truth"
        ),
    )
    parser.add_argument(
        "--adjudication-ledger",
        type=Path,
        default=DEFAULT_LEDGER,
        help=(
            "Frozen append-only adjudication ledger for unmatched links "
            f"(default: {DEFAULT_LEDGER})"
        ),
    )
    parser.add_argument(
        "--no-ledger",
        action="store_true",
        help="Ignore the adjudication ledger, so every non-auto link is unclassified",
    )
    parser.add_argument(
        "--write-adjudications",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            "Append this run's adjudicated verdicts that are not already in "
            "the ledger to the ledger file at PATH"
        ),
    )
    parser.add_argument(
        "--holdout",
        type=Path,
        default=None,
        metavar="SPLIT",
        help=(
            "Evaluate only the papers of a holdout split JSON (see "
            "--split-mode). Without it the full selection is evaluated."
        ),
    )
    parser.add_argument(
        "--split-mode",
        choices=("holdout", "dev"),
        default="holdout",
        help="Which side of the split --holdout selects (default: holdout)",
    )
    return parser.parse_args(argv)


# ---------------------------------------------------------------------------
# Corpus selection
# ---------------------------------------------------------------------------


def load_corpus(dataset: Path, min_internal: int) -> list[Path]:
    """Return the eligible PDFs of a corpus, sorted by id."""
    scan = dataset / "link-scan.json"
    if not scan.is_file():
        raise FileNotFoundError(f"Corpus scan not found: {scan}")
    rows = json.loads(scan.read_text())
    pdfs: list[Path] = []
    for row in rows:
        if "error" in row or row.get("internal", 0) < min_internal:
            continue
        path = dataset / "pdfs" / f"{row['id']}.pdf"
        if path.is_file():
            pdfs.append(path)
    return sorted(pdfs)


def select_papers(
    paths: list[Path], limit: int = 0, sample: int = 0, seed: int = 0
) -> list[Path]:
    """Select papers deterministically.

    Sampling ranks the sorted paths by ``sha256(seed:id)`` so the choice does
    not depend on the Python random implementation. ``--limit`` is applied
    after ``--sample``.
    """
    ordered = sorted(paths)
    if sample:
        ordered = sorted(
            ordered,
            key=lambda path: hashlib.sha256(f"{seed}:{path.stem}".encode()).hexdigest(),
        )[:sample]
    if limit:
        ordered = ordered[:limit]
    return ordered


def load_split(path: Path) -> dict[str, Any]:
    """Load a split JSON written by the holdout split builder."""
    return json.loads(path.read_text(encoding="utf-8"))


def apply_split(
    paths: list[Path],
    split: dict[str, Any],
    mode: str = "holdout",
    corpus: str = "arxiv",
) -> list[Path]:
    """Keep only the papers on one side of a split.

    The split stores ``dev`` and ``holdout`` id lists per corpus under
    ``corpora``. Papers are matched by file stem, and paths outside both lists
    are dropped so a holdout run can never include a dev paper by accident.
    """
    section = (split.get("corpora") or {}).get(corpus) or {}
    ids = set(section.get(mode) or [])
    return [path for path in paths if path.stem in ids]


# ---------------------------------------------------------------------------
# Ground-truth extraction
# ---------------------------------------------------------------------------


def _attrs(fragment: str) -> dict[str, str]:
    """Parse one tag's attributes with lowercased names."""
    return {key.lower(): value for key, value in _ATTR.findall(fragment)}


def _word_spans(
    path: Path,
) -> tuple[dict[int, list[tuple[float, float, float, float, str]]], dict[int, float]]:
    """Run ``pdftotext -bbox`` and return word boxes and page heights.

    Word boxes are ``(x0, y0, x1, y1, text)`` in the upright visual space with
    a top-left origin. ``enrich.read_bbox_spans`` is not used because the
    tolerant parser lowercases attribute names, which drops the coordinates
    with current poppler output.
    """
    proc = subprocess.run(
        ["pdftotext", "-bbox", str(path), "-"],
        capture_output=True,
        text=True,
        check=True,
    )
    words: dict[int, list[tuple[float, float, float, float, str]]] = {}
    heights: dict[int, float] = {}
    page = 0
    for chunk in re.split(r"(<page\s+[^>]*>)", proc.stdout):
        match = _PAGE_TAG.match(chunk)
        if match:
            page += 1
            attrs = _attrs(match.group(1))
            heights[page] = float(attrs.get("height", 0) or 0)
            words[page] = []
            continue
        if page == 0:
            continue
        for word in _WORD_TAG.finditer(chunk):
            attrs = _attrs(word.group(1))
            text = html.unescape(" ".join(word.group(2).split()))
            if not text:
                continue
            try:
                box = (
                    float(attrs["xmin"]),
                    float(attrs["ymin"]),
                    float(attrs["xmax"]),
                    float(attrs["ymax"]),
                )
            except (KeyError, ValueError):
                continue
            words[page].append((*box, text))
    return words, heights


def _page_texts(path: Path) -> dict[int, str]:
    """Return the plain text of each page, 1-based, with layout preserved."""
    proc = subprocess.run(
        ["pdftotext", "-layout", str(path), "-"],
        capture_output=True,
        text=True,
        check=True,
    )
    return {
        index: text
        for index, text in enumerate(proc.stdout.split("\f"), start=1)
        if text.strip()
    }


def _walk_name_tree(node: Any, out: dict[str, Any], depth: int = 0) -> None:
    """Collect a PDF name tree into a flat name -> value map."""
    if node is None or depth > 32:
        return
    names = node.get("/Names")
    if names is not None:
        items = list(names)
        for index in range(0, len(items) - 1, 2):
            out[str(items[index]).lstrip("/")] = items[index + 1]
    for kid in node.get("/Kids") or []:
        _walk_name_tree(kid, out, depth + 1)


def _named_destinations(pdf: Any) -> dict[str, Any]:
    named: dict[str, Any] = {}
    names = pdf.Root.get("/Names")
    if names is not None:
        _walk_name_tree(names.get("/Dests"), named)
    dests = pdf.Root.get("/Dests")
    if dests is not None and hasattr(dests, "items"):
        for key, value in dests.items():
            named.setdefault(str(key).lstrip("/"), value)
    return named


def _destination_page(
    dest: Any,
    page_index: dict[Any, int],
    named: dict[str, Any],
    depth: int = 0,
) -> Optional[int]:
    """Resolve a destination to a 1-based physical page number."""
    import pikepdf

    if dest is None or depth > 8:
        return None
    if isinstance(dest, (pikepdf.String, pikepdf.Name)):
        value = named.get(str(dest).lstrip("/"))
        if value is None:
            return None
        return _destination_page(value, page_index, named, depth + 1)
    if isinstance(dest, pikepdf.Dictionary):
        return _destination_page(dest.get("/D"), page_index, named, depth + 1)
    if not isinstance(dest, pikepdf.Array) or len(dest) == 0:
        return None
    first = dest[0]
    try:
        objgen = first.objgen
    except AttributeError:
        objgen = None
    if objgen is not None:
        return page_index.get(objgen)
    if isinstance(first, int):
        return int(first)
    return None


def _annotation_destination(annot: Any) -> tuple[Any, Optional[str]]:
    """Return (destination, named destination key) for an internal link.

    External actions and links without a destination return ``(None, None)``.
    """
    import pikepdf

    dest = annot.get("/Dest")
    if dest is not None:
        name = str(dest).lstrip("/") if isinstance(dest, pikepdf.Name) else None
        if isinstance(dest, pikepdf.String):
            name = str(dest)
        return dest, name
    action = annot.get("/A")
    if action is None or str(action.get("/S", "")) != "/GoTo":
        return None, None
    dest = action.get("/D")
    name = None
    if isinstance(dest, pikepdf.String):
        name = str(dest)
    elif isinstance(dest, pikepdf.Name):
        name = str(dest).lstrip("/")
    return dest, name


def _rect(value: Any) -> Optional[tuple[float, float, float, float]]:
    """Normalize a PDF rectangle to (x0, y0, x1, y1)."""
    if value is None or len(value) != 4:
        return None
    try:
        numbers = [float(item) for item in value]
    except (TypeError, ValueError):
        return None
    return (
        min(numbers[0], numbers[2]),
        min(numbers[1], numbers[3]),
        max(numbers[0], numbers[2]),
        max(numbers[1], numbers[3]),
    )


def _user_to_visual(
    rect: tuple[float, float, float, float], geometry: Any
) -> tuple[float, float, float, float]:
    """Map a user-space rectangle to upright visual space (y up).

    This is the inverse of ``document._visual_to_user`` for the two opposite
    corners, so the result is normalized.
    """
    rotate = geometry.rotate or 0
    points = []
    for user_x, user_y in ((rect[0], rect[1]), (rect[2], rect[3])):
        if rotate == 90:
            point = (user_y - geometry.bottom, geometry.right - user_x)
        elif rotate == 180:
            point = (geometry.right - user_x, geometry.top - user_y)
        elif rotate == 270:
            point = (geometry.top - user_y, user_x - geometry.left)
        else:
            point = (user_x - geometry.left, user_y - geometry.bottom)
        points.append(point)
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _join_words(words: list[str]) -> str:
    text = " ".join(words)
    text = re.sub(r"\s+([,.;:!?)\]])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    return text.strip()


def _anchor_text(
    rect: Optional[tuple[float, float, float, float]],
    page: int,
    geometry: Any,
    words: dict[int, list[tuple[float, float, float, float, str]]],
    heights: dict[int, float],
) -> str:
    height = heights.get(page, 0.0)
    if rect is None or height <= 0:
        return ""
    visual = _user_to_visual(rect, geometry)
    picked: list[tuple[float, float, str]] = []
    for x0, top, x1, bottom, text in words.get(page, []):
        y0 = height - bottom
        y1 = height - top
        if min(visual[2], x1) <= max(visual[0], x0):
            continue
        if min(visual[3], y1) <= max(visual[1], y0):
            continue
        picked.append((top, x0, text))
    picked.sort()
    return _join_words([item[2] for item in picked])


def classify_kind(
    dest_name: Optional[str],
    text: str,
    source_page: Optional[int] = None,
    target_page: Optional[int] = None,
) -> str:
    """Classify one link's reference kind.

    A named destination is authoritative because LaTeX names the counter
    (``equation.1.2``, ``cite.Key``, ``section.3``). Without one, explicit
    anchor-text labels are used. Anything ambiguous stays ``ambiguous`` or
    ``other`` and is excluded by the filter.
    """
    if dest_name:
        prefix = re.split(r"[.:]", dest_name.strip().lower(), maxsplit=1)[0]
        kind = _NAMED_KINDS.get(prefix.rstrip("*"))
        if kind is not None:
            return kind
    lowered = " ".join(text.split()).strip().lower()
    if not lowered:
        return "other"
    for pattern, kind in _TEXT_KINDS:
        if pattern.match(lowered):
            return kind
    if _CITATION_TEXT.match(lowered):
        return "citation"
    if _BARE_PAREN_NUMBER.match(lowered):
        return "ambiguous"
    if (
        _FOOTNOTE_TEXT.match(lowered)
        and source_page is not None
        and source_page == target_page
    ):
        return "footnote"
    return "other"


def filter_ground_truth(
    links: list[GroundTruthLink],
) -> tuple[list[GroundTruthLink], Counter[str]]:
    """Keep only references link-refs can be expected to produce.

    The rule, applied in this order:

    1. Drop entries whose destination page could not be resolved.
    2. Drop kinds outside ``SUPPORTED_KINDS`` (citations, theorem-like
       environments, footnotes, list items, and unclassified anchors).
    3. Drop self-references, which link-refs deliberately refuses to create.

    Returns the kept links and a counter of the drop reasons.
    """
    kept: list[GroundTruthLink] = []
    excluded: Counter[str] = Counter()
    for link in links:
        if link.target_page is None:
            excluded["unresolved"] += 1
            continue
        if link.kind not in SUPPORTED_KINDS:
            excluded[link.kind] += 1
            continue
        if link.target_page == link.source_page:
            excluded["self-reference"] += 1
            continue
        kept.append(link)
    return kept, excluded


def extract_ground_truth(path: Path) -> list[GroundTruthLink]:
    import pikepdf

    words, heights = _word_spans(path)
    links: list[GroundTruthLink] = []
    with pikepdf.open(path) as pdf:
        page_index = {page.obj.objgen: index for index, page in enumerate(pdf.pages, 1)}
        named = _named_destinations(pdf)
        for page_number, page in enumerate(pdf.pages, start=1):
            geometry = _page_geometry(page.obj)
            for annot in page.obj.get("/Annots") or []:
                if str(annot.get("/Subtype", "")) != "/Link":
                    continue
                rect = _rect(annot.get("/Rect"))
                if rect is None:
                    continue
                dest, dest_name = _annotation_destination(annot)
                if dest is None:
                    continue
                target = _destination_page(dest, page_index, named)
                text = _anchor_text(rect, page_number, geometry, words, heights)
                links.append(
                    GroundTruthLink(
                        source_page=page_number,
                        rect=rect,
                        target_page=target,
                        dest_name=dest_name,
                        text=text,
                        kind=classify_kind(dest_name, text, page_number, target),
                    )
                )
    return links


# ---------------------------------------------------------------------------
# Matching and metrics
# ---------------------------------------------------------------------------


def _area(rect: tuple[float, float, float, float]) -> float:
    return max(rect[2] - rect[0], 0.0) * max(rect[3] - rect[1], 0.0)


def overlap_ratio(
    left: tuple[float, float, float, float],
    right: tuple[float, float, float, float],
) -> float:
    """Intersection over the smaller rectangle's area."""
    x0 = max(left[0], right[0])
    y0 = max(left[1], right[1])
    x1 = min(left[2], right[2])
    y1 = min(left[3], right[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    smaller = min(_area(left), _area(right))
    if smaller <= 0:
        return 0.0
    return (x1 - x0) * (y1 - y0) / smaller


def match_links(
    generated: list[GeneratedLink],
    truth: list[GroundTruthLink],
    min_overlap: float = 0.25,
) -> tuple[
    list[tuple[int, int, float]],
    list[GeneratedLink],
    list[GroundTruthLink],
]:
    """Greedily match generated links to ground truth one-to-one.

    A pair is a candidate when the source pages agree, the target pages are
    equal, and the rectangles overlap by at least *min_overlap*. Candidates
    are consumed in descending overlap order with index tie-breaks, so the
    result is deterministic. Returns (matches, unmatched generated, unmatched
    truth) with matches as (generated index, truth index, overlap).
    """
    candidates: list[tuple[float, int, int]] = []
    for generated_index, generated_link in enumerate(generated):
        for truth_index, truth_link in enumerate(truth):
            if generated_link.source_page != truth_link.source_page:
                continue
            if generated_link.target_page != truth_link.target_page:
                continue
            ratio = overlap_ratio(generated_link.rect, truth_link.rect)
            if ratio < min_overlap:
                continue
            candidates.append((ratio, generated_index, truth_index))
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))

    used_generated: set[int] = set()
    used_truth: set[int] = set()
    matches: list[tuple[int, int, float]] = []
    for ratio, generated_index, truth_index in candidates:
        if generated_index in used_generated or truth_index in used_truth:
            continue
        used_generated.add(generated_index)
        used_truth.add(truth_index)
        matches.append((generated_index, truth_index, ratio))

    unmatched_generated = [
        link for index, link in enumerate(generated) if index not in used_generated
    ]
    unmatched_truth = [
        link for index, link in enumerate(truth) if index not in used_truth
    ]
    return matches, unmatched_generated, unmatched_truth


def generated_kind(link: GeneratedLink) -> str:
    kind = classify_kind(None, link.text, link.source_page, link.target_page)
    if kind in KIND_ORDER:
        return kind
    return link.kind if link.kind in KIND_ORDER else "other"


def prf(correct: int, proposed: int, reference: int) -> tuple[float, float, float]:
    precision = correct / proposed if proposed else 0.0
    recall = correct / reference if reference else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return precision, recall, f1


# ---------------------------------------------------------------------------
# Adjudication: deterministic pre-verification and the frozen ledger
# ---------------------------------------------------------------------------

_LABEL_SYNONYMS = {
    "fig": "figure",
    "figs": "figure",
    "figure": "figure",
    "figures": "figure",
    "tab": "table",
    "tabs": "table",
    "table": "table",
    "tables": "table",
    "sec": "section",
    "secs": "section",
    "section": "section",
    "sections": "section",
    "\u00a7": "section",
    "appendix": "appendix",
    "appendices": "appendix",
    "chap": "chapter",
    "chapter": "chapter",
    "chapters": "chapter",
    "p": "page",
    "pp": "page",
    "page": "page",
    "pages": "page",
    "plate": "plate",
    "plates": "plate",
}

_ANCHOR_LABEL = re.compile(
    r"^(?P<label>figures?|figs?|tables?|tabs?|sections?|secs?|\u00a7|appendices|"
    r"appendix|chapters?|chaps?|pages?|pp?|plates?)\.?\s*"
    r"(?P<number>[A-Za-z]?-?\d+(?:[.\-\u2013]\d+)*|[IVXLCDM]+|[A-Z])\b",
    re.IGNORECASE,
)

_CAPTION_LINE = re.compile(
    r"^\s*(?P<label>figure|fig\.?|table|tab\.?|plate)\s*"
    r"(?P<number>[A-Za-z]?\d+(?:[.\-]\d+)*|[IVXLCDM]+)\b",
    re.IGNORECASE,
)

_SECTION_LABEL = re.compile(
    r"^\s*(?:section|sec\.?|\u00a7)\s*(?P<number>\S+)", re.IGNORECASE
)

_HEADING_NUMBER = re.compile(
    r"^\s*(?P<number>\d+(?:\.\d+)*|[IVXLCDM]+)[.)]?\s+(?P<rest>\S.*)$"
)

_MARGIN_TOKEN = re.compile(r"^(?:\d{1,4}|[ivxlcdm]{1,7})$", re.IGNORECASE)


def _same_number(left: str, right: str) -> bool:
    """True when two number tokens denote the same value (3, III, 3.)."""
    left_key = _number_key(left.strip(" .,;:()[]"))
    right_key = _number_key(right.strip(" .,;:()[]"))
    if left_key is not None and right_key is not None:
        return left_key == right_key
    return left.strip(" .,;:()[]").lower() == right.strip(" .,;:()[]").lower()


def _canonical_number(number: str, label: str = "") -> str:
    """Render a number token in its canonical arabic form when possible.

    Single letters after ``appendix`` stay letters, because Appendix C is a
    label rather than the roman numeral 100.
    """
    token = number.strip(" .,;:()[]")
    if label == "appendix" and len(token) == 1 and token.isalpha():
        return token.lower()
    key = _number_key(token)
    if key is None:
        return token.lower()
    return ".".join(str(part) for part in key)


def canonical_anchor(text: str) -> tuple[str, Optional[str]]:
    """Normalize an anchor such as ``Fig. 3`` to ``("figure 3", "3")``.

    Label synonyms fold to figure, table, section, appendix, chapter, page or
    plate, and roman numerals become arabic. The second value is the raw
    number token, or None when the anchor carries no recognizable number.
    """
    cleaned = " ".join(text.split()).strip(" .,:;")
    match = _ANCHOR_LABEL.match(cleaned)
    if match is None:
        normalized = re.sub(r"[^a-z0-9]+", " ", cleaned.lower()).strip()
        return normalized or "unknown", None
    label = _LABEL_SYNONYMS.get(
        match.group("label").lower().rstrip("."), match.group("label").lower()
    )
    number = match.group("number")
    return f"{label} {_canonical_number(number, label)}", number


def _title_like(rest: str) -> bool:
    """True when the remainder of a line looks like a heading, not prose."""
    stripped = rest.strip()
    if not stripped or len(stripped) > 90:
        return False
    if stripped.endswith((".", ";", ":")) and len(stripped.split()) > 4:
        return False
    if not stripped[:1].isupper() and not stripped[:1].isdigit():
        return False
    return len(stripped.split()) <= 12


def _caption_match(label: str, number: str, target_text: str) -> Optional[str]:
    """Return the target-page caption line for a figure/table/plate anchor.

    The number must be followed by caption punctuation (``:``, ``.`` or a
    dash) or end the line. A running-text mention such as ``Fig. 2, that are
    larger ...`` starts a line but is not a caption, so it goes to
    adjudication instead of auto-verifying.
    """
    for line in target_text.splitlines():
        match = _CAPTION_LINE.match(line)
        if match is None:
            continue
        caption_label = _LABEL_SYNONYMS.get(
            match.group("label").lower().rstrip("."), match.group("label").lower()
        )
        if caption_label != label:
            continue
        if not _same_number(match.group("number"), number):
            continue
        tail = line[match.end("number") :].lstrip()
        if tail and tail[0] not in ":.\u2013-":
            continue
        return line.strip()
    return None


def _section_match(number: str, target_text: str) -> Optional[str]:
    """Return the target-page heading line for a section/appendix anchor.

    A literal ``Section 4.1`` mention is accepted anywhere. A bare heading
    number must start a line and the remainder must look like a title, so a
    numbered list item or a sentence beginning with a number is not mistaken
    for a heading.
    """
    for line in target_text.splitlines():
        match = _SECTION_LABEL.match(line)
        if match is not None and _same_number(match.group("number"), number):
            return line.strip()
        heading = _HEADING_NUMBER.match(line)
        if heading is None:
            continue
        if not _same_number(heading.group("number"), number):
            continue
        if _title_like(heading.group("rest")):
            return line.strip()
    return None


def _margin_match(number: str, target_text: str) -> Optional[str]:
    """Return the target-page margin line carrying a page anchor's number."""
    lines = [line.strip() for line in target_text.splitlines() if line.strip()]
    for line in [*lines[:2], *lines[-2:]]:
        for token in re.split(r"[\s\[\]().-]+", line):
            if token and _MARGIN_TOKEN.fullmatch(token) and _same_number(token, number):
                return line
    return None


def pre_adjudicate(
    anchor_label: str, number: Optional[str], target_text: str
) -> Optional[tuple[str, str]]:
    """Deterministically verify an unmatched link against its target page.

    Returns ``(verdict, reason_code)`` when the target page carries a
    canonical caption or heading for the anchor, otherwise None so the link
    needs adjudication. ``anchor_label`` is the canonical label from
    :func:`canonical_anchor`.
    """
    if number is None or not target_text:
        return None
    if anchor_label in ("figure", "table", "plate"):
        line = _caption_match(anchor_label, number, target_text)
        if line is not None:
            return "true_positive", "caption-match"
        return None
    if anchor_label in ("section", "appendix", "chapter"):
        line = _section_match(number, target_text)
        if line is not None:
            return "true_positive", "heading-match"
        return None
    if anchor_label == "page":
        line = _margin_match(number, target_text)
        if line is not None:
            return "true_positive", "margin-match"
    return None


def _anchor_source_line(source_text: str, anchor: str) -> str:
    """Return the source line carrying *anchor*, or the first non-empty line."""
    wanted = " ".join(anchor.lower().split())
    for line in source_text.splitlines():
        if wanted and wanted in " ".join(line.lower().split()):
            return line.strip()
    for line in source_text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def context_sha1(source_text: str, anchor: str, target_text: str) -> str:
    """Hash the adjudication context: source anchor line and target page text.

    Whitespace is collapsed first, so the digest only changes when the words
    around the decision change, not when poppler reflows them.
    """
    digest = hashlib.sha1()
    digest.update(" ".join(_anchor_source_line(source_text, anchor).split()).encode())
    digest.update(b"\x00")
    digest.update(" ".join(target_text.split()).encode())
    return digest.hexdigest()


@dataclass(frozen=True)
class AdjudicationKey:
    """Identity of one adjudicated unmatched link."""

    paper_id: str
    source_page: int
    kind: str
    normalized_anchor: str
    target_page: int
    context_sha1: str


@dataclass(frozen=True)
class Adjudication:
    """One frozen verdict for an unmatched generated link."""

    key: AdjudicationKey
    verdict: str
    reason_code: str
    judge_id: str
    date: str

    def record(self) -> dict[str, Any]:
        """Serialize to the flat JSONL shape of the ledger."""
        return {
            "paper_id": self.key.paper_id,
            "source_page": self.key.source_page,
            "kind": self.key.kind,
            "normalized_anchor": self.key.normalized_anchor,
            "target_page": self.key.target_page,
            "context_sha1": self.key.context_sha1,
            "verdict": self.verdict,
            "reason_code": self.reason_code,
            "judge_id": self.judge_id,
            "date": self.date,
        }


def load_ledger(path: Optional[Path]) -> dict[AdjudicationKey, Adjudication]:
    """Load the frozen ledger, last entry wins for a repeated key."""
    if path is None or not path.is_file():
        return {}
    entries: dict[AdjudicationKey, Adjudication] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        key = AdjudicationKey(
            paper_id=str(record["paper_id"]),
            source_page=int(record["source_page"]),
            kind=str(record["kind"]),
            normalized_anchor=str(record["normalized_anchor"]),
            target_page=int(record["target_page"]),
            context_sha1=str(record["context_sha1"]),
        )
        entries[key] = Adjudication(
            key=key,
            verdict=str(record["verdict"]),
            reason_code=str(record["reason_code"]),
            judge_id=str(record["judge_id"]),
            date=str(record["date"]),
        )
    return entries


def append_ledger(path: Path, entries: list[Adjudication]) -> int:
    """Append verdicts to the ledger and return how many were written.

    The file is only ever opened for append, so earlier verdicts stay frozen.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry.record(), ensure_ascii=False) + "\n")
    return len(entries)


def adjudicate_unmatched(
    paper_id: str,
    link: GeneratedLink,
    source_text: str,
    target_text: str,
    ledger: dict[AdjudicationKey, Adjudication],
) -> dict[str, Any]:
    """Classify one unmatched generated link.

    The deterministic pre-adjudicator runs first. Links it cannot verify are
    looked up in the frozen ledger by their full context key. Anything absent
    stays ``unclassified`` and counts as a false positive in the headline.
    """
    kind = generated_kind(link)
    normalized_anchor, number = canonical_anchor(link.text)
    label = normalized_anchor.split(" ", 1)[0]
    context = context_sha1(source_text, link.text, target_text)
    key = AdjudicationKey(
        paper_id=paper_id,
        source_page=link.source_page,
        kind=kind,
        normalized_anchor=normalized_anchor,
        target_page=link.target_page,
        context_sha1=context,
    )
    pre = pre_adjudicate(label, number, target_text)
    if pre is not None:
        verdict, reason, judge = pre[0], pre[1], AUTO_JUDGE
    elif key in ledger:
        entry = ledger[key]
        verdict, reason, judge = entry.verdict, entry.reason_code, entry.judge_id
    else:
        verdict, reason, judge = "unclassified", "not-in-ledger", None
    return {
        "text": link.text,
        "source_page": link.source_page,
        "target_page": link.target_page,
        "kind": kind,
        "normalized_anchor": normalized_anchor,
        "context_sha1": context,
        "verdict": verdict,
        "reason_code": reason,
        "judge_id": judge,
    }


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95 percent Wilson score interval for a binomial proportion."""
    if total <= 0:
        return (0.0, 0.0)
    proportion = successes / total
    denominator = 1 + z * z / total
    centre = (proportion + z * z / (2 * total)) / denominator
    margin = (
        z
        * math.sqrt(proportion * (1 - proportion) / total + z * z / (4 * total * total))
        / denominator
    )
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def pu_estimate(
    matched: int, unmatched: int, audited_true: int, audited: int
) -> dict[str, float]:
    """Return strict, audited and interval precision for one PU slice.

    ``strict`` treats every unmatched link as a false positive. ``audited``
    scales the audited true-positive rate over all unmatched links, and its
    interval propagates the Wilson interval of that rate.
    """
    total = matched + unmatched
    strict = matched / total if total else 0.0
    rate = audited_true / audited if audited else 0.0
    audited_precision = (matched + unmatched * rate) / total if total else 0.0
    low, high = wilson_interval(audited_true, audited)
    return {
        "strict": strict,
        "audited": audited_precision,
        "low": (matched + unmatched * low) / total if total else 0.0,
        "high": (matched + unmatched * high) / total if total else 0.0,
        "rate": rate,
    }


# ---------------------------------------------------------------------------
# Per-paper evaluation
# ---------------------------------------------------------------------------


def _score(
    generated: list[GeneratedLink],
    truth: list[GroundTruthLink],
    min_overlap: float,
) -> dict[str, Any]:
    matches, unmatched_generated, unmatched_truth = match_links(
        generated, truth, min_overlap
    )
    return {
        "tp": len(matches),
        "fp": len(unmatched_generated),
        "fn": len(unmatched_truth),
        "reference": len(truth),
        "matches": matches,
        "unmatched_generated": unmatched_generated,
        "unmatched_truth": unmatched_truth,
    }


def _unmatched_reasons(
    unmatched: list[GeneratedLink],
    truth_all: list[GroundTruthLink],
    min_overlap: float,
) -> Counter[str]:
    """Bucket unmatched generated links by how plausible they are.

    ``plausible`` means no ground-truth rectangle on the source page overlaps
    the generated one: the author may simply have omitted ``\\ref{}`` for that
    plain-text mention. ``target-mismatch`` overlaps ground truth but points
    elsewhere, and ``duplicate`` overlaps ground truth that is already matched
    with the same target.
    """
    reasons: Counter[str] = Counter()
    for link in unmatched:
        overlapping = [
            item
            for item in truth_all
            if item.source_page == link.source_page
            and overlap_ratio(link.rect, item.rect) >= min_overlap
        ]
        if not overlapping:
            reasons["plausible"] += 1
        elif any(item.target_page == link.target_page for item in overlapping):
            reasons["duplicate"] += 1
        else:
            reasons["target-mismatch"] += 1
    return reasons


def mismatch_records(
    paper: str,
    unmatched: list[GeneratedLink],
    truth_all: list[GroundTruthLink],
    kept: list[GroundTruthLink],
    matches: list[tuple[int, int, float]],
    page_texts: dict[int, str],
    min_overlap: float,
) -> list[dict[str, Any]]:
    """Build one JSON-serializable record per unmatched generated link.

    Each record carries the anchor text, the full text of the source and
    target pages (for judging whether the target page contains the referenced
    item), and every ground-truth link whose source rectangle overlaps the
    generated one, with a ``matched`` flag so duplicates are visible.
    """
    matched_truth = {id(kept[truth_index]) for _, truth_index, _ in matches}
    records: list[dict[str, Any]] = []
    for link in unmatched:
        overlapping = [
            item
            for item in truth_all
            if item.source_page == link.source_page
            and overlap_ratio(link.rect, item.rect) >= min_overlap
        ]
        records.append(
            {
                "paper": paper,
                "source_page": link.source_page,
                "target_page": link.target_page,
                "kind": link.kind,
                "text": link.text,
                "rect": list(link.rect),
                "source_text": page_texts.get(link.source_page, ""),
                "target_text": page_texts.get(link.target_page, ""),
                "overlapping_truth": [
                    {
                        "source_page": item.source_page,
                        "target_page": item.target_page,
                        "kind": item.kind,
                        "text": item.text,
                        "dest_name": item.dest_name,
                        "matched": id(item) in matched_truth,
                    }
                    for item in overlapping
                ],
            }
        )
    return records


def write_mismatches(path: Path, records: list[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            for item in record["mismatches"]:
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")
                count += 1
    return count


def evaluate_paper(
    path: Path,
    args: argparse.Namespace,
    ledger: Optional[dict[AdjudicationKey, Adjudication]] = None,
) -> dict[str, Any]:
    """Evaluate one paper and return its metric counts.

    Every unmatched generated link is adjudicated: the deterministic
    pre-adjudicator first, then the frozen ledger, otherwise unclassified.
    """
    ledger = ledger or {}
    truth_all = extract_ground_truth(path)
    kept, excluded = filter_ground_truth(truth_all)

    args.work_dir.mkdir(parents=True, exist_ok=True)
    work = args.work_dir / f"{path.stem}.pdf"
    shutil.copy2(path, work)
    try:
        report, links = linkrefs.plan_links(
            work,
            pages=args.pages,
            max_links=args.max_links,
            use_cache=not args.no_cache,
            cache_dir=args.cache_dir,
        )
    finally:
        if not args.keep_copies:
            work.unlink(missing_ok=True)

    generated = [
        GeneratedLink(
            source_page=link.source_page,
            rect=tuple(float(value) for value in link.rect),
            target_page=link.target_page,
            kind=link.kind,
            text=link.text,
        )
        for link in links
        if link.rect is not None
    ]

    page_texts = _page_texts(path)
    resolved_truth = [item for item in truth_all if item.target_page is not None]
    unfiltered = _score(generated, resolved_truth, args.min_overlap)
    filtered = _score(generated, kept, args.min_overlap)
    adjudications = [
        adjudicate_unmatched(
            path.stem,
            link,
            page_texts.get(link.source_page, ""),
            page_texts.get(link.target_page, ""),
            ledger,
        )
        for link in filtered["unmatched_generated"]
    ]

    kinds: dict[str, Counter[str]] = {kind: Counter() for kind in KIND_ORDER}
    for item in kept:
        kinds[item.kind]["gt"] += 1
    for _, truth_index, _ in filtered["matches"]:
        kinds[kept[truth_index].kind]["tp"] += 1
    for item in filtered["unmatched_truth"]:
        kinds[item.kind]["fn"] += 1
    for item in filtered["unmatched_generated"]:
        kind = generated_kind(item)
        if kind in kinds:
            kinds[kind]["fp"] += 1
    for item in adjudications:
        kind = item["kind"]
        if kind not in kinds:
            continue
        if item["verdict"] == "true_positive":
            kinds[kind]["verified"] += 1
        elif item["verdict"] == "false_positive":
            kinds[kind]["adjudicated_fp"] += 1
        else:
            kinds[kind]["unclassified"] += 1

    mismatches: list[dict[str, Any]] = []
    if args.dump_mismatches:
        mismatches = mismatch_records(
            path.stem,
            filtered["unmatched_generated"],
            truth_all,
            kept,
            filtered["matches"],
            page_texts,
            args.min_overlap,
        )
        for record, adjudication in zip(mismatches, adjudications, strict=False):
            record.update(
                {
                    "normalized_anchor": adjudication["normalized_anchor"],
                    "context_sha1": adjudication["context_sha1"],
                    "verdict": adjudication["verdict"],
                    "reason_code": adjudication["reason_code"],
                    "judge_id": adjudication["judge_id"],
                }
            )

    return {
        "name": path.name,
        "id": path.stem,
        "generated": len(generated),
        "gt_total": len(truth_all),
        "gt_resolved": len(resolved_truth),
        "gt_filtered": len(kept),
        "unfiltered": unfiltered,
        "filtered": filtered,
        "kinds": {kind: dict(counts) for kind, counts in kinds.items()},
        "adjudications": adjudications,
        "excluded": dict(excluded),
        "drops": dict(report["stats"]["droppedByReason"]),
        "unmatched_reasons": dict(
            _unmatched_reasons(
                filtered["unmatched_generated"], truth_all, args.min_overlap
            )
        ),
        "mismatches": mismatches,
        "capped": report["stats"]["resolved"] >= args.max_links,
    }


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_book(record: dict[str, Any], verbose: bool) -> list[str]:
    filtered = record["filtered"]
    precision, recall, f1 = prf(
        filtered["tp"], filtered["tp"] + filtered["fp"], filtered["reference"]
    )
    reasons = record["unmatched_reasons"]
    lines = [
        record["name"],
        (
            f"  generated {record['generated']}  ground truth {record['gt_total']}  "
            f"filtered {record['gt_filtered']}  tp {filtered['tp']}  "
            f"fp {filtered['fp']}  fn {filtered['fn']}  "
            f"plausible {reasons.get('plausible', 0)}"
        ),
        f"  {'filtered':<9} P {precision:.3f}  R {recall:.3f}  F1 {f1:.3f}",
    ]
    if verbose and filtered["unmatched_generated"]:
        lines.append("  unmatched generated:")
        for link in filtered["unmatched_generated"][:20]:
            lines.append(
                f"    - p{link.source_page} -> {link.target_page} "
                f"{link.kind} {link.text!r}"
            )
    return lines


def _sum(records: list[dict[str, Any]], section: str, key: str) -> int:
    return sum(record[section][key] for record in records)


def _metric_line(label: str, correct: int, proposed: int, reference: int) -> str:
    precision, recall, f1 = prf(correct, proposed, reference)
    return f"  {label:<11} {precision:>7.3f} {recall:>7.3f} {f1:>7.3f}"


def render_aggregate(records: list[dict[str, Any]]) -> list[str]:
    generated = sum(record["generated"] for record in records)
    filtered_reference = sum(record["filtered"]["reference"] for record in records)
    lines = [
        "",
        f"Aggregate over {len(records)} papers "
        f"({generated} generated links, {filtered_reference} filtered reference links)",
        f"  {'metric':<11} {'P':>7} {'R':>7} {'F1':>7}",
    ]
    for label, section in (("unfiltered", "unfiltered"), ("filtered", "filtered")):
        correct = _sum(records, section, "tp")
        proposed = correct + _sum(records, section, "fp")
        reference = correct + _sum(records, section, "fn")
        lines.append(_metric_line(label, correct, proposed, reference))

    matched = _sum(records, "filtered", "tp")
    unmatched = _sum(records, "filtered", "fp")
    verdicts: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    judges: Counter[str] = Counter()
    for record in records:
        for item in record["adjudications"]:
            verdicts[item["verdict"]] += 1
            reasons[item["reason_code"]] += 1
            judges[item["judge_id"] or "none"] += 1
    audited_true = verdicts.get("true_positive", 0)
    audited = audited_true + verdicts.get("false_positive", 0)
    estimate = pu_estimate(matched, unmatched, audited_true, audited)
    lines.append("")
    lines.append("Precision under author hyperref as positive-unlabeled ground truth")
    lines.append(
        f"  strict lower bound M/(M+U)  {estimate['strict']:.3f}  "
        f"(M {matched}, U {unmatched})"
    )
    lines.append(
        f"  audited estimate            {estimate['audited']:.3f}  "
        f"95% CI [{estimate['low']:.3f}, {estimate['high']:.3f}]  "
        f"n_audited {audited} of {unmatched}  p_hat_U {estimate['rate']:.3f}"
    )
    supported = _sum(records, "filtered", "reference")
    supported_recall = matched / supported if supported else 0.0
    lines.append(
        f"  supported-kind recall       {supported_recall:.3f}  "
        f"(M {matched} of {supported} supported ground truth)"
    )
    lines.append(
        f"  adjudication verdicts: true_positive {audited_true}  "
        f"false_positive {verdicts.get('false_positive', 0)}  "
        f"unclassified {verdicts.get('unclassified', 0)}"
    )
    lines.append(
        "  by judge: "
        + "  ".join(f"{judge} {count}" for judge, count in sorted(judges.items()))
    )
    lines.append(
        "  by reason: "
        + "  ".join(f"{reason} {count}" for reason, count in sorted(reasons.items()))
    )

    lines.append("")
    lines.append("Per-kind (filtered ground truth; false positives by generated kind)")
    lines.append(
        f"  {'kind':<11} {'GT':>7} {'TP':>7} {'FP':>7} {'FN':>7} "
        f"{'P':>7} {'R':>7} {'F1':>7} {'n_gen':>7} {'aud_P':>7} "
        f"{'95% CI':>15} {'verified':>8}"
    )
    totals = {kind: Counter() for kind in KIND_ORDER}
    for record in records:
        for kind, counts in record["kinds"].items():
            totals[kind].update(counts)
    kind_rows: list[tuple[str, int, float, float, float, float, float]] = []
    for kind in KIND_ORDER:
        counts = totals[kind]
        precision, recall, f1 = prf(
            counts["tp"], counts["tp"] + counts["fp"], counts["gt"]
        )
        n_gen = counts["tp"] + counts["fp"]
        audited_kind = counts["verified"] + counts["adjudicated_fp"]
        kind_estimate = pu_estimate(
            counts["tp"], counts["fp"], counts["verified"], audited_kind
        )
        kind_rows.append(
            (
                kind,
                n_gen,
                precision,
                kind_estimate["audited"],
                kind_estimate["low"],
                kind_estimate["high"],
                recall,
            )
        )
        lines.append(
            f"  {kind:<11} {counts['gt']:>7} {counts['tp']:>7} "
            f"{counts['fp']:>7} {counts['fn']:>7} "
            f"{precision:>7.3f} {recall:>7.3f} {f1:>7.3f} {n_gen:>7} "
            f"{kind_estimate['audited']:>7.3f} "
            f"[{kind_estimate['low']:.3f}, {kind_estimate['high']:.3f}] "
            f"{counts['verified']:>8}"
        )

    gated = [
        (kind, audited_precision)
        for kind, n_gen, _, audited_precision, _, _, _ in kind_rows
        if n_gen >= 20
    ]
    if gated:
        weakest = min(gated, key=lambda item: item[1])
        lines.append(
            f"  min-kind audited precision (n_gen >= 20): {weakest[1]:.3f} "
            f"({weakest[0]})"
        )
    else:
        lines.append("  min-kind audited precision (n_gen >= 20): no kind gated")
    measured = [row for row in kind_rows if row[1] > 0]
    if measured:
        macro_precision = sum(row[2] for row in measured) / len(measured)
        macro_audited = sum(row[3] for row in measured) / len(measured)
        macro_recall = sum(row[6] for row in measured) / len(measured)
        lines.append(
            f"  macro over kinds with n_gen > 0: P {macro_precision:.3f}  "
            f"audited P {macro_audited:.3f}  R {macro_recall:.3f}  "
            f"(micro P {estimate['strict']:.3f}  audited {estimate['audited']:.3f}  "
            f"R {supported_recall:.3f})"
        )

    drops: Counter[str] = Counter()
    for record in records:
        drops.update(record["drops"])
    lines.append("")
    lines.append("link-refs drops by reason")
    if drops:
        ordered = sorted(drops.items(), key=lambda item: (-item[1], item[0]))
        for reason, count in ordered:
            lines.append(f"  {reason:<24} {count}")
    else:
        lines.append("  none")

    excluded: Counter[str] = Counter()
    for record in records:
        excluded.update(record["excluded"])
    lines.append("")
    lines.append("Ground truth excluded from the filtered set")
    if excluded:
        for reason, count in sorted(
            excluded.items(), key=lambda item: (-item[1], item[0])
        ):
            lines.append(f"  {reason:<24} {count}")
    else:
        lines.append("  none")

    reasons: Counter[str] = Counter()
    for record in records:
        reasons.update(record["unmatched_reasons"])
    lines.append("")
    lines.append("Unmatched generated links")
    lines.append(
        f"  plausible (no ground-truth rectangle overlaps): "
        f"{reasons.get('plausible', 0)}"
    )
    lines.append(
        f"  overlaps ground truth with a different target: "
        f"{reasons.get('target-mismatch', 0)}"
    )
    lines.append(f"  duplicate of matched ground truth: {reasons.get('duplicate', 0)}")
    capped = sum(1 for record in records if record["capped"])
    if capped:
        lines.append("")
        lines.append(f"Papers at the max-links cap: {capped}")
    return lines


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def evaluate_safe(
    item: tuple[Path, argparse.Namespace, dict[AdjudicationKey, Adjudication]],
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Evaluate one paper, returning (record, error message) instead of raising."""
    path, args, ledger = item
    try:
        return evaluate_paper(path, args, ledger), None
    except Exception as exc:  # keep going, one bad paper must not stop the run
        return None, f"{path.name}: {exc}"


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    try:
        if args.paths:
            paths = sorted(args.paths)
        else:
            paths = load_corpus(args.dataset, args.min_internal)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    paths = select_papers(paths, args.limit, args.sample, args.seed)
    if args.holdout is not None:
        try:
            paths = apply_split(paths, load_split(args.holdout), args.split_mode)
        except (FileNotFoundError, json.JSONDecodeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
    if not paths:
        print("No papers selected.", file=sys.stderr)
        return 1
    ledger = {} if args.no_ledger else load_ledger(args.adjudication_ledger)
    if not args.no_ledger and args.adjudication_ledger.is_file():
        print(
            f"Adjudication ledger: {len(ledger)} frozen verdicts from "
            f"{args.adjudication_ledger}",
            file=sys.stderr,
        )

    work = [(path, args, ledger) for path in paths]
    jobs = max(1, args.jobs)
    records: list[dict[str, Any]] = []
    errors = 0

    def consume(results: Any) -> None:
        """Print each finished paper as soon as it is available, in order."""
        nonlocal errors
        for _path, (record, error) in zip(paths, results, strict=False):
            if error is not None:
                errors += 1
                print(f"Error: {error}", file=sys.stderr)
                continue
            if record is None:
                continue
            records.append(record)
            for line in render_book(record, args.verbose):
                print(line)

    if jobs == 1:
        consume(evaluate_safe(item) for item in work)
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as pool:
            futures = [pool.submit(evaluate_safe, item) for item in work]
            consume(future.result() for future in futures)

    if not records:
        print("No papers were evaluated.", file=sys.stderr)
        return 1
    for line in render_aggregate(records):
        print(line)
    if args.dump_mismatches:
        count = write_mismatches(args.dump_mismatches, records)
        print(f"\nWrote {count} mismatches to {args.dump_mismatches}")
    if args.write_adjudications:
        new_entries: list[Adjudication] = []
        seen: set[AdjudicationKey] = set(ledger)
        today = date.today().isoformat()
        for record in records:
            for item in record["adjudications"]:
                if item["verdict"] not in ("true_positive", "false_positive"):
                    continue
                key = AdjudicationKey(
                    paper_id=record["id"],
                    source_page=item["source_page"],
                    kind=item["kind"],
                    normalized_anchor=item["normalized_anchor"],
                    target_page=item["target_page"],
                    context_sha1=item["context_sha1"],
                )
                if key in seen:
                    continue
                seen.add(key)
                new_entries.append(
                    Adjudication(
                        key=key,
                        verdict=item["verdict"],
                        reason_code=item["reason_code"],
                        judge_id=item["judge_id"] or AUTO_JUDGE,
                        date=today,
                    )
                )
        written = append_ledger(args.write_adjudications, new_entries)
        print(f"\nAppended {written} adjudications to {args.write_adjudications}")
    if errors:
        print(f"\n{errors} papers could not be evaluated.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
