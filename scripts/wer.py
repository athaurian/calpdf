#!/usr/bin/env python3
"""Word and character error rates for calpdf extraction stages.

Three kinds of measurement share one set of metrics, and every report names
which one it is.

``compare`` (agreement)
    For one PDF and page range, the reference is the existing text layer
    (pdftotext) and the hypothesis is ``calpdf ocr --mode force`` (text-only,
    no output file). A text layer is itself extractor output, often OCR, so
    this measures agreement between two extractors rather than accuracy.
    Pages without a text layer are skipped and counted, never scored as 100
    percent error.

    With ``--gold alt`` the reference is the /Alt and /ActualText material
    reported by ``calpdf structure`` and the hypothesis defaults to the text
    layer. /Alt is usually LaTeX written by the authoring tool while the
    hypothesis is plain text, so the comparison is a cross-notation sanity
    check, not an accuracy measurement. ``--strip-latex`` narrows part of
    that gap.

``compare --render`` (accuracy)
    The selected pages are rendered to images with pdftoppm, assembled into
    an image-only PDF, and OCRed, then scored against the text layer. On a
    born-digital PDF whose text layer is authoritative this measures true
    OCR error. When the text layer is itself OCR the measurement degrades
    back to agreement, so the report warns when the producer metadata looks
    OCR generated.

``icdar`` (agreement)
    A deterministic, size-stratified sample of the ICDAR book-structure
    corpus repeats the text-layer vs OCR comparison at book scale and, as a
    separate bonus, measures ToC title recovery against the official ideal
    ToC ground truth. The ICDAR text layer is Internet Archive OCR, so the
    full-text numbers are OCR-vs-OCR agreement, not accuracy. Title recovery
    is not full-text WER: the ground truth contains only ToC entries, so
    nothing outside them is scored.

Comparability
    Dehyphenation is on by default. Repeated running headers and footers are
    removed with a repeated-edge-line heuristic (``--keep-running-lines``
    disables it). Reference and hypothesis lines are aligned monotonically
    in reading order, and each page is split into a prose bucket and a
    math-heavy bucket, where a line is math-heavy when at least
    ``MATH_DENSITY_THRESHOLD`` of its non-space characters are math symbols.

Normalization is explicit in every report. The defaults apply NFKC,
dehyphenation and whitespace collapse. Punctuation stripping, lowercasing
and LaTeX command stripping are opt-in flags, and the full set is recorded in
the JSON report.

Metrics use the usual Levenshtein definition: WER is the token edit distance
divided by the reference token count, and CER is the character edit distance
divided by the reference character count. WER and CER are always reported
together. A row with an empty reference has a null rate, and its edits count
as insertions in the aggregate when other rows provide reference units, so a
blank page cannot masquerade as a perfect or a terrible score.

The Markdown table goes to stdout. ``--json PATH`` additionally writes the
per-page rows and the run configuration.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from PIL import Image

DEFAULT_ICDAR = Path("/data/media/datasets/icdar-book-structure")
DEFAULT_SEED = "20261213"
RECOVERED_WER = 0.2
MATH_DENSITY_THRESHOLD = 0.2
RUNNING_EDGE_LINES = 2
RUNNING_MIN_PAGES = 3
RUNNING_MIN_FRACTION = 0.5
BUCKETS = ("prose", "math")


def _default_calpdf() -> str:
    """Use the calpdf next to the running interpreter when there is one."""
    candidate = Path(sys.executable).with_name("calpdf")
    return str(candidate) if candidate.is_file() else "calpdf"


_LATEX_BLOCK = re.compile(r"\\(?:begin|end)\s*\{[^{}]*\}")
_LATEX_COMMAND = re.compile(r"\\[A-Za-z]+\s*\*?")
_MATH_DELIMITER = re.compile(r"\\[()[\]](?!\w)|\$")
_HYPHEN_BREAK = re.compile(r"(?<=[A-Za-z])-[ \t]*\n[ \t]*(?=[a-z])")
_WHITESPACE = re.compile(r"\s+")
_DIGITS = re.compile(r"\d+")
_ROMAN_LINE = re.compile(r"[ivxlcdm]+")
_MATH_SYMBOLS = frozenset("$\\^_=+<>|~×÷±∑∫√∞≤≥≈≠∂∇∈∉⊂⊃∪∩→←↔⋅·°′″")
_OCR_PRODUCER_HINTS = ("lura", "abbyy", "ocr", "tesseract", "scan")


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def edit_distance(reference: Sequence[Any], hypothesis: Sequence[Any]) -> int:
    """Levenshtein distance with unit insertion, deletion and substitution."""
    if reference == hypothesis:
        return 0
    if len(reference) < len(hypothesis):
        reference, hypothesis = hypothesis, reference
    previous = list(range(len(hypothesis) + 1))
    for row, ref_item in enumerate(reference, start=1):
        current = [row]
        for column, hyp_item in enumerate(hypothesis, start=1):
            current.append(
                min(
                    current[column - 1] + 1,
                    previous[column] + 1,
                    previous[column - 1] + (ref_item != hyp_item),
                )
            )
        previous = current
    return previous[-1]


@dataclass(frozen=True)
class ErrorRate:
    """Edit distance over a reference length, before dividing."""

    edits: int
    reference_units: int

    @property
    def rate(self) -> float | None:
        """The error rate, or None when the reference is empty and edits exist."""
        if self.reference_units == 0:
            return 0.0 if self.edits == 0 else None
        return self.edits / self.reference_units


def _units(text: str, unit: str) -> list[str]:
    return text.split() if unit == "word" else list(text)


def error_rate(reference: str, hypothesis: str, unit: str = "word") -> ErrorRate:
    """Edit distance of *hypothesis* from *reference* in words or characters."""
    ref = _units(reference, unit)
    hyp = _units(hypothesis, unit)
    return ErrorRate(edit_distance(ref, hyp), len(ref))


def word_error_rate(reference: str, hypothesis: str) -> ErrorRate:
    return error_rate(reference, hypothesis, "word")


def char_error_rate(reference: str, hypothesis: str) -> ErrorRate:
    return error_rate(reference, hypothesis, "char")


def aggregate_error_rate(rows: Iterable[ErrorRate]) -> float | None:
    """Corpus error rate: total edits over total reference units.

    Rows with an empty reference contribute their edits (pure insertions) but
    no units. With no reference units at all there is nothing to measure.
    """
    rows = list(rows)
    units = sum(row.reference_units for row in rows)
    if not units:
        return None
    return sum(row.edits for row in rows) / units


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------


def strip_latex(text: str) -> str:
    """Drop LaTeX commands and delimiters while keeping their arguments."""
    text = _LATEX_BLOCK.sub(" ", text)
    text = _LATEX_COMMAND.sub(" ", text)
    text = _MATH_DELIMITER.sub(" ", text)
    text = text.replace("\\\\", " ")
    text = re.sub(r"[{}]", " ", text)
    return text.replace("~", " ").replace("&", " ")


def _without_punctuation(text: str) -> str:
    return "".join(
        " " if unicodedata.category(char).startswith("P") else char for char in text
    )


@dataclass(frozen=True)
class Normalization:
    """Explicit text normalization applied before every metric."""

    nfkc: bool = True
    lower: bool = False
    strip_punctuation: bool = False
    strip_latex: bool = False
    dehyphenate: bool = True

    def _prepare(self, text: str) -> str:
        """Steps that need the whole text, including line boundaries."""
        if self.strip_latex:
            text = strip_latex(text)
        if self.dehyphenate:
            text = _HYPHEN_BREAK.sub("", text)
        if self.nfkc:
            text = unicodedata.normalize("NFKC", text)
        if self.lower:
            text = text.lower()
        return text

    def _line(self, text: str) -> str:
        if self.strip_punctuation:
            text = _without_punctuation(text)
        return _WHITESPACE.sub(" ", text).strip()

    def apply(self, text: str) -> str:
        return self._line(self._prepare(text))

    def apply_lines(self, text: str) -> list[str]:
        """Normalize like :meth:`apply` but keep line breaks for line analysis."""
        lines = [self._line(raw) for raw in self._prepare(text).splitlines()]
        return [line for line in lines if line]

    def label(self) -> str:
        names = [
            name
            for name, enabled in (
                ("nfkc", self.nfkc),
                ("lower", self.lower),
                ("punct", self.strip_punctuation),
                ("latex", self.strip_latex),
                ("dehyphen", self.dehyphenate),
            )
            if enabled
        ]
        return "+".join(names) or "none"


def normalization_from_args(args: argparse.Namespace) -> Normalization:
    return Normalization(
        nfkc=not args.no_nfkc,
        lower=args.lower,
        strip_punctuation=args.strip_punctuation,
        strip_latex=args.strip_latex,
        dehyphenate=not args.no_dehyphenate,
    )


def _add_normalization_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-nfkc", action="store_true", help="Skip Unicode NFKC.")
    parser.add_argument("--lower", action="store_true", help="Lowercase the text.")
    parser.add_argument(
        "--strip-punctuation",
        action="store_true",
        help="Replace Unicode punctuation with spaces.",
    )
    parser.add_argument(
        "--strip-latex",
        action="store_true",
        help="Drop LaTeX commands and delimiters (for /Alt references).",
    )
    parser.add_argument(
        "--no-dehyphenate",
        action="store_true",
        help="Keep line-break hyphenation separate (joining it is the default).",
    )


# ---------------------------------------------------------------------------
# Running headers and footers
# ---------------------------------------------------------------------------


def _running_signature(line: str) -> str:
    """Compare page-edge lines across pages: case, digits and roman numerals."""
    text = _WHITESPACE.sub(" ", line).strip().lower()
    if _ROMAN_LINE.fullmatch(text):
        return "#"
    return _DIGITS.sub("#", text)


def strip_running_lines(
    pages: dict[int, list[str]],
    *,
    edge: int = RUNNING_EDGE_LINES,
    min_pages: int = RUNNING_MIN_PAGES,
    min_fraction: float = RUNNING_MIN_FRACTION,
) -> tuple[dict[int, list[str]], list[str]]:
    """Remove lines that repeat at page edges, such as headers and footers.

    Only the first and last *edge* non-empty lines of each page are candidates.
    A candidate is removed when it appears on at least *min_pages* pages and on
    at least *min_fraction* of them, compared after lowercasing and replacing
    digits (and roman-numeral-only lines) with ``#`` so page numbers match.
    Returns the cleaned pages and a description of what was removed, most
    frequent first.
    """
    counts: dict[str, int] = {}
    for lines in pages.values():
        signatures = {_running_signature(line) for line in lines[:edge] + lines[-edge:]}
        for signature in signatures:
            counts[signature] = counts.get(signature, 0) + 1
    threshold = max(min_pages, math.ceil(min_fraction * len(pages)))
    removed = {signature for signature, count in counts.items() if count >= threshold}
    cleaned = {
        page: [line for line in lines if _running_signature(line) not in removed]
        for page, lines in pages.items()
    }
    report = [
        f"{signature} ({counts[signature]} pages)"
        for signature in sorted(removed, key=lambda item: (-counts[item], item))
    ]
    return cleaned, report


# ---------------------------------------------------------------------------
# Reading-order alignment and buckets
# ---------------------------------------------------------------------------


def align_lines(
    reference: Sequence[str], hypothesis: Sequence[str]
) -> list[tuple[str | None, str | None]]:
    """Pair lines monotonically so text keeps its reading order.

    Matching uses token sequences, so whitespace differences do not matter.
    Within a replace block lines are paired by position, and surplus lines
    become deletions or insertions. The alignment attributes errors to
    buckets; WER itself stays the optimal token alignment.
    """
    matcher = difflib.SequenceMatcher(
        a=[tuple(line.split()) for line in reference],
        b=[tuple(line.split()) for line in hypothesis],
        autojunk=False,
    )
    pairs: list[tuple[str | None, str | None]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        ref_chunk = list(reference[i1:i2])
        hyp_chunk = list(hypothesis[j1:j2])
        if tag == "equal":
            pairs.extend(zip(ref_chunk, hyp_chunk, strict=True))
        elif tag == "replace":
            for index in range(max(len(ref_chunk), len(hyp_chunk))):
                pairs.append(
                    (
                        ref_chunk[index] if index < len(ref_chunk) else None,
                        hyp_chunk[index] if index < len(hyp_chunk) else None,
                    )
                )
        elif tag == "delete":
            pairs.extend((line, None) for line in ref_chunk)
        else:
            pairs.extend((None, line) for line in hyp_chunk)
    return pairs


def math_density(line: str) -> float:
    """Fraction of non-space characters that are mathematical notation."""
    visible = [char for char in line if not char.isspace()]
    if not visible:
        return 0.0
    symbols = sum(
        1
        for char in visible
        if char in _MATH_SYMBOLS or unicodedata.category(char) in ("Sm", "Sk")
    )
    return symbols / len(visible)


def is_math_heavy(line: str, threshold: float = MATH_DENSITY_THRESHOLD) -> bool:
    """Whether a line's symbol density reaches the math-heavy threshold."""
    return math_density(line) >= threshold


def _rate_summary(
    reference: str, hypothesis: str, *, lines: int | None = None
) -> dict[str, Any]:
    words = word_error_rate(reference, hypothesis)
    chars = char_error_rate(reference, hypothesis)
    summary: dict[str, Any] = {
        "reference_words": words.reference_units,
        "word_edits": words.edits,
        "wer": words.rate,
        "reference_chars": chars.reference_units,
        "char_edits": chars.edits,
        "cer": chars.rate,
    }
    if lines is not None:
        summary["lines"] = lines
    return summary


def _bucket_rates(
    reference_lines: Sequence[str],
    hypothesis_lines: Sequence[str],
    threshold: float = MATH_DENSITY_THRESHOLD,
) -> dict[str, dict[str, Any]]:
    """WER and CER per bucket, with lines attributed in reading order."""
    grouped: dict[str, tuple[list[str], list[str]]] = {
        name: ([], []) for name in BUCKETS
    }
    for reference, hypothesis in align_lines(reference_lines, hypothesis_lines):
        line = reference if reference is not None else (hypothesis or "")
        bucket = "math" if is_math_heavy(line, threshold) else "prose"
        if reference is not None:
            grouped[bucket][0].append(reference)
        if hypothesis is not None:
            grouped[bucket][1].append(hypothesis)
    return {
        name: _rate_summary(" ".join(refs), " ".join(hyps), lines=len(refs))
        for name, (refs, hyps) in grouped.items()
    }


# ---------------------------------------------------------------------------
# Subprocess helpers
# ---------------------------------------------------------------------------


class HarnessError(RuntimeError):
    """A required command failed or is missing."""


def _run_command(cmd: list[str]) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise HarnessError(f"Command not found: {cmd[0]}") from exc
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip()[-1500:]
        raise HarnessError(f"{cmd[0]} failed with exit {proc.returncode}:\n{tail}")
    return proc.stdout


def pdf_metadata(pdf: Path) -> dict[str, str]:
    """Lowercase-keyed pdfinfo fields."""
    metadata: dict[str, str] = {}
    for line in _run_command(["pdfinfo", str(pdf)]).splitlines():
        key, separator, value = line.partition(":")
        if separator:
            metadata[key.strip().lower()] = value.strip()
    return metadata


def page_count(pdf: Path) -> int:
    pages = pdf_metadata(pdf).get("pages")
    if pages is None:
        raise HarnessError(f"pdfinfo reported no page count for {pdf}")
    return int(pages)


def looks_ocr_produced(producer: str) -> bool:
    """Whether producer metadata suggests the text layer came from OCR."""
    lowered = producer.lower()
    return any(hint in lowered for hint in _OCR_PRODUCER_HINTS)


def text_layer(pdf: Path) -> list[str]:
    """Per-page text from pdftotext, the reference for the OCR comparison."""
    pages = _run_command(["pdftotext", str(pdf), "-"]).split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    return pages


def structure_text(pdf: Path, calpdf: str) -> dict[int, list[str]]:
    """Map page number to the /Alt and /ActualText strings calpdf reports."""
    report = json.loads(
        _run_command([calpdf, "structure", str(pdf), "--format", "json"])
    )
    by_page: dict[int, list[str]] = {}
    for entry in report.get("entries", []):
        page = entry.get("page")
        if page is None:
            continue
        for value in (entry.get("alt"), entry.get("actual_text")):
            if value:
                by_page.setdefault(int(page), []).append(value)
    return by_page


def ocr_text(
    pdf: Path,
    pages: str | None,
    *,
    calpdf: str,
    dpi: int,
    lang: str,
    timeout: int,
) -> dict[int, str]:
    """Per-page OCR text from a text-only forced OCR run."""
    cmd = [
        calpdf,
        "ocr",
        str(pdf),
        "--mode",
        "force",
        "--format",
        "json",
        "--dpi",
        str(dpi),
        "--lang",
        lang,
    ]
    if pages:
        cmd += ["--pages", pages]
    if timeout:
        cmd += ["--timeout", str(timeout)]
    report = json.loads(_run_command(cmd))
    return {
        int(entry["page"]): entry.get("text", "")
        for entry in report.get("page_text", [])
        if entry.get("source") in ("ocr", "ocr-empty")
    }


def images_to_pdf(paths: Sequence[Path], target: Path, dpi: int) -> None:
    """Combine rendered page images into one image-only PDF."""
    images = [Image.open(path).convert("RGB") for path in paths]
    try:
        images[0].save(
            target,
            "PDF",
            resolution=dpi,
            save_all=True,
            append_images=images[1:],
        )
    finally:
        for image in images:
            image.close()


def render_ocr_text(
    pdf: Path,
    pages: Sequence[int],
    *,
    calpdf: str,
    dpi: int,
    lang: str,
    timeout: int,
    workdir: Path,
) -> dict[int, str]:
    """OCR page images rendered by pdftoppm, keyed by original page number."""
    images: list[Path] = []
    for page in pages:
        prefix = workdir / f"page-{page:04d}"
        _run_command(
            [
                "pdftoppm",
                "-r",
                str(dpi),
                "-f",
                str(page),
                "-l",
                str(page),
                "-singlefile",
                "-png",
                str(pdf),
                str(prefix),
            ]
        )
        image = prefix.with_suffix(".png")
        if not image.is_file():
            raise HarnessError(f"pdftoppm produced no image for page {page}")
        images.append(image)
    image_pdf = workdir / "rendered.pdf"
    images_to_pdf(images, image_pdf, dpi)
    ocr = ocr_text(image_pdf, None, calpdf=calpdf, dpi=dpi, lang=lang, timeout=timeout)
    return {page: ocr.get(index, "") for index, page in enumerate(pages, start=1)}


def parse_pages(spec: str | None, total: int) -> list[int]:
    """Expand an ocrmypdf-style page range such as ``1-3,7``."""
    if spec is None:
        return list(range(1, total + 1))
    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_text, end_text = part.split("-", 1)
            start = int(start_text) if start_text else 1
            end = int(end_text) if end_text else total
        else:
            start = end = int(part)
        pages.update(range(start, end + 1))
    return sorted(page for page in pages if 1 <= page <= total)


# ---------------------------------------------------------------------------
# Measurement labels
# ---------------------------------------------------------------------------


def measurement_label(
    gold: str, rendered: bool, reference_ocr_like: bool
) -> tuple[str, str]:
    """The kind of number being reported and a one-line caveat."""
    if gold == "alt":
        return (
            "cross-notation",
            "Reference is LaTeX /Alt text and the hypothesis is plain text, "
            "so notation differences are expected.",
        )
    if rendered and not reference_ocr_like:
        return (
            "accuracy",
            "OCR of rendered page images scored against the born-digital text layer.",
        )
    if rendered:
        return (
            "agreement",
            "OCR of rendered page images scored against a text layer that is "
            "itself OCR output.",
        )
    return (
        "agreement",
        "OCR scored against an existing text layer that may itself be OCR "
        "output, so this is extractor agreement, not accuracy.",
    )


# ---------------------------------------------------------------------------
# Single-document comparison
# ---------------------------------------------------------------------------


def _rate_row(
    page: int,
    reference_lines: Sequence[str],
    hypothesis_lines: Sequence[str],
    include_text: bool,
) -> dict[str, Any]:
    reference = " ".join(reference_lines)
    hypothesis = " ".join(hypothesis_lines)
    row: dict[str, Any] = {
        "page": page,
        **_rate_summary(reference, hypothesis),
        "hypothesis_words": len(hypothesis.split()),
        "hypothesis_chars": len(hypothesis),
        "buckets": _bucket_rates(reference_lines, hypothesis_lines),
    }
    if include_text:
        row["reference"] = reference
        row["hypothesis"] = hypothesis
    return row


def _bucket_summary(
    bucket_rows: Sequence[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for name in BUCKETS:
        rows = [row[name] for row in bucket_rows]
        summary[name] = {
            "lines": sum(row.get("lines", 0) for row in rows),
            "reference_words": sum(row["reference_words"] for row in rows),
            "word_edits": sum(row["word_edits"] for row in rows),
            "wer": aggregate_error_rate(
                ErrorRate(row["word_edits"], row["reference_words"]) for row in rows
            ),
            "reference_chars": sum(row["reference_chars"] for row in rows),
            "char_edits": sum(row["char_edits"] for row in rows),
            "cer": aggregate_error_rate(
                ErrorRate(row["char_edits"], row["reference_chars"]) for row in rows
            ),
        }
    return summary


def _document_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    word_rates = [
        ErrorRate(row["word_edits"], row["reference_words"])
        for row in rows
        if row["reference_words"]
    ]
    char_rates = [
        ErrorRate(row["char_edits"], row["reference_chars"])
        for row in rows
        if row["reference_chars"]
    ]
    return {
        "pages": len(rows),
        "measured_pages": len(word_rates),
        "reference_words": sum(row.reference_units for row in word_rates),
        "word_edits": sum(row.edits for row in word_rates),
        "wer": aggregate_error_rate(word_rates),
        "reference_chars": sum(row.reference_units for row in char_rates),
        "char_edits": sum(row.edits for row in char_rates),
        "cer": aggregate_error_rate(char_rates),
        "mean_page_wer": (
            sum(row.rate for row in word_rates if row.rate is not None)
            / len(word_rates)
            if word_rates
            else None
        ),
        "buckets": _bucket_summary([row["buckets"] for row in rows]),
    }


def compare(args: argparse.Namespace) -> dict[str, Any]:
    norm = normalization_from_args(args)
    hypothesis_kind = args.hypothesis or ("ocr" if args.gold == "text" else "text")
    reference_pdf = args.reference_pdf or args.pdf
    if args.render and (args.gold != "text" or hypothesis_kind != "ocr"):
        raise HarnessError("--render requires --gold text and an OCR hypothesis.")
    producer = pdf_metadata(reference_pdf).get("producer", "") if args.render else ""
    ocr_like = looks_ocr_produced(producer)
    measurement, measurement_note = measurement_label(args.gold, args.render, ocr_like)
    total = page_count(reference_pdf)
    selected = parse_pages(args.pages, total)
    warnings: list[str] = []
    if args.render and ocr_like:
        warnings.append(
            f"Reference producer {producer!r} looks OCR-generated; "
            "--render then measures agreement, not accuracy."
        )

    if args.gold == "alt":
        alt = structure_text(args.pdf, args.calpdf)
        reference_lines = {
            page: [
                line for entry in alt.get(page, []) for line in norm.apply_lines(entry)
            ]
            for page in selected
        }
        if not alt:
            warnings.append("No /Alt or /ActualText entries were found.")
    else:
        reference_pages = text_layer(reference_pdf)
        reference_lines = {
            page: norm.apply_lines(
                reference_pages[page - 1] if page - 1 < len(reference_pages) else ""
            )
            for page in selected
        }

    if hypothesis_kind == "ocr":
        if args.render:
            with tempfile.TemporaryDirectory(prefix="calpdf-wer-") as tmp:
                hypothesis_by_page = render_ocr_text(
                    args.pdf,
                    selected,
                    calpdf=args.calpdf,
                    dpi=args.dpi,
                    lang=args.lang,
                    timeout=args.timeout,
                    workdir=Path(tmp),
                )
        else:
            hypothesis_by_page = ocr_text(
                args.pdf,
                args.pages,
                calpdf=args.calpdf,
                dpi=args.dpi,
                lang=args.lang,
                timeout=args.timeout,
            )
        hypothesis_lines = {
            page: norm.apply_lines(hypothesis_by_page.get(page, ""))
            for page in selected
        }
    else:
        hypothesis_pages = text_layer(args.pdf)
        hypothesis_lines = {
            page: norm.apply_lines(
                hypothesis_pages[page - 1] if page - 1 < len(hypothesis_pages) else ""
            )
            for page in selected
        }

    removed_reference: list[str] = []
    removed_hypothesis: list[str] = []
    if not args.keep_running_lines:
        reference_lines, removed_reference = strip_running_lines(reference_lines)
        hypothesis_lines, removed_hypothesis = strip_running_lines(hypothesis_lines)

    rows: list[dict[str, Any]] = []
    skipped: list[int] = []
    for page in selected:
        reference = reference_lines.get(page, [])
        hypothesis = hypothesis_lines.get(page, [])
        if not reference:
            skipped.append(page)
            continue
        rows.append(_rate_row(page, reference, hypothesis, args.include_text))
    if skipped:
        joined = ", ".join(map(str, skipped))
        warnings.append(f"Pages without reference text were skipped: {joined}.")
    return {
        "schema_version": 2,
        "command": "compare",
        "name": args.name or args.pdf.stem,
        "pdf": str(args.pdf),
        "reference_pdf": str(reference_pdf),
        "gold": args.gold,
        "hypothesis": hypothesis_kind,
        "rendered": args.render,
        "measurement": measurement,
        "measurement_note": measurement_note,
        "page_spec": args.pages,
        "normalization": asdict(norm),
        "normalization_label": norm.label(),
        "running_lines": {
            "enabled": not args.keep_running_lines,
            "removed_reference": removed_reference,
            "removed_hypothesis": removed_hypothesis,
        },
        "bucket_threshold": MATH_DENSITY_THRESHOLD,
        "pages": rows,
        "document": _document_summary(rows),
        "skipped_pages": skipped,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# ICDAR corpus run
# ---------------------------------------------------------------------------


def load_toc_groundtruth(path: Path) -> dict[str, list[str]]:
    """Map book id to the titles of its ideal ToC entries."""
    root = ET.parse(path).getroot()
    books: dict[str, list[str]] = {}
    for book in root.iter("book"):
        bookid = (book.findtext("bookid") or "").strip()
        titles = [
            (entry.get("title") or "").strip() for entry in book.iter("toc-entry")
        ]
        titles = [title for title in titles if title]
        if bookid and titles:
            books[bookid] = titles
    return books


def _sample_key(seed: str, name: str) -> str:
    return hashlib.sha256(f"{seed}:{name}".encode()).hexdigest()


def stratified_sample(
    pdfs: list[Path], count: int, strata: int, seed: str
) -> list[Path]:
    """Pick *count* PDFs spread over file-size strata, ordered by hash of seed."""
    ordered = sorted(pdfs, key=lambda path: (path.stat().st_size, path.name))
    strata = max(1, min(strata, len(ordered)))
    chunks = [
        ordered[index * len(ordered) // strata : (index + 1) * len(ordered) // strata]
        for index in range(strata)
    ]
    base, extra = divmod(count, len(chunks))
    sample: list[Path] = []
    for index, chunk in enumerate(chunks):
        take = base + (1 if index < extra else 0)
        take = min(take, len(chunk))
        ranked = sorted(chunk, key=lambda path: _sample_key(seed, path.name))
        sample.extend(ranked[:take])
    return sample


def _page_positions(total: int, count: int) -> list[int]:
    """Evenly spaced 1-based pages, avoiding the cover."""
    positions = {
        min(total, max(1, round(total * (index + 1) / (count + 1))))
        for index in range(count)
    }
    return sorted(positions)


def _toc_title_metrics(
    pdf: Path, titles: list[str], norm: Normalization, window: int
) -> dict[str, Any]:
    """Match each ground-truth title to its best line in the first pages.

    The best line is chosen by token edit distance among lines that share at
    least one token with the title. This is an optimistic recovery bound: the
    match may come from body text rather than the printed ToC.
    """
    title_norm = Normalization(
        nfkc=norm.nfkc,
        lower=True,
        strip_punctuation=norm.strip_punctuation,
        strip_latex=norm.strip_latex,
        dehyphenate=norm.dehyphenate,
    )
    pages = text_layer(pdf)[:window]
    lines: list[tuple[str, list[str]]] = []
    for text in pages:
        for raw_line in text.splitlines():
            normalized = title_norm.apply(raw_line)
            if normalized:
                lines.append((normalized, normalized.split()))

    titles_total = 0
    edits_total = 0
    units = 0
    char_edits_total = 0
    char_units = 0
    recovered = 0
    for title in titles:
        reference_text = title_norm.apply(title)
        reference = reference_text.split()
        if not reference:
            continue
        reference_tokens = set(reference)
        best: int | None = None
        best_text = ""
        for candidate_text, candidate in lines:
            if not reference_tokens.intersection(candidate):
                continue
            distance = edit_distance(reference, candidate)
            if best is None or distance < best:
                best = distance
                best_text = candidate_text
        if best is None:
            best = len(reference)
        titles_total += 1
        edits_total += best
        units += len(reference)
        char_edits_total += edit_distance(reference_text, best_text)
        char_units += len(reference_text)
        if best / len(reference) <= RECOVERED_WER:
            recovered += 1
    return {
        "titles": titles_total,
        "edits": edits_total,
        "reference_units": units,
        "wer": edits_total / units if units else None,
        "char_edits": char_edits_total,
        "reference_chars": char_units,
        "cer": char_edits_total / char_units if char_units else None,
        "recovered": recovered,
        "recovered_rate": recovered / titles_total if titles_total else None,
        "normalization": asdict(title_norm),
        "window_pages": window,
    }


def _book_entry(
    pdf: Path,
    args: argparse.Namespace,
    norm: Normalization,
    groundtruth: dict[str, list[str]],
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "book": pdf.name,
        "bookid": pdf.stem,
        "size_bytes": pdf.stat().st_size,
    }
    try:
        pages = text_layer(pdf)
    except HarnessError as exc:
        entry.update({"status": "error", "error": str(exc)})
        return entry
    entry["pages"] = len(pages)
    positions = _page_positions(len(pages), args.pages_per_book)
    reference_lines = {
        page: norm.apply_lines(pages[page - 1])
        for page in positions
        if page - 1 < len(pages)
    }
    removed_reference: list[str] = []
    if not args.keep_running_lines:
        reference_lines, removed_reference = strip_running_lines(reference_lines)
    entry["running_lines_removed"] = removed_reference
    measured = [page for page in positions if reference_lines.get(page)]
    entry["selected_pages"] = positions
    entry["empty_selected_pages"] = [page for page in positions if page not in measured]
    if not measured:
        entry["status"] = "skipped-no-text-layer"
    else:
        try:
            ocr = ocr_text(
                pdf,
                ",".join(map(str, measured)),
                calpdf=args.calpdf,
                dpi=args.dpi,
                lang=args.lang,
                timeout=args.timeout,
            )
        except HarnessError as exc:
            entry.update({"status": "error", "error": str(exc)})
            return entry
        hypothesis_lines = {
            page: norm.apply_lines(ocr.get(page, "")) for page in measured
        }
        removed_hypothesis: list[str] = []
        if not args.keep_running_lines:
            hypothesis_lines, removed_hypothesis = strip_running_lines(hypothesis_lines)
        entry["running_lines_removed_hypothesis"] = removed_hypothesis
        rows = [
            _rate_row(
                page,
                reference_lines[page],
                hypothesis_lines.get(page, []),
                include_text=False,
            )
            for page in measured
        ]
        summary = _document_summary(rows)
        entry.update(
            {
                "status": "measured",
                "measured_pages": measured,
                "page_rows": rows,
                "wer": summary["wer"],
                "cer": summary["cer"],
                "reference_words": summary["reference_words"],
                "reference_chars": summary["reference_chars"],
                "buckets": summary["buckets"],
            }
        )
    titles = groundtruth.get(pdf.stem)
    if titles:
        entry["toc_titles"] = _toc_title_metrics(pdf, titles, norm, args.toc_window)
    return entry


def icdar(args: argparse.Namespace) -> dict[str, Any]:
    norm = normalization_from_args(args)
    corpus = args.corpus
    pdfs = sorted((corpus / "pdfs").glob("*.pdf"))
    if not pdfs:
        raise HarnessError(f"No PDFs under {corpus / 'pdfs'}")
    gt_path = (
        args.groundtruth or corpus / "groundtruth2013" / "free_groundtruth_2013.xml"
    )
    groundtruth = load_toc_groundtruth(gt_path) if not args.no_toc_titles else {}
    sample = stratified_sample(pdfs, args.sample, args.strata, args.seed)

    entries: list[dict[str, Any]] = []
    for index, pdf in enumerate(sample, start=1):
        print(f"[{index}/{len(sample)}] {pdf.name}", file=sys.stderr, flush=True)
        entries.append(_book_entry(pdf, args, norm, groundtruth))

    measured = [entry for entry in entries if entry["status"] == "measured"]
    skipped = [entry for entry in entries if entry["status"] == "skipped-no-text-layer"]
    errored = [entry for entry in entries if entry["status"] == "error"]

    def _mean(values: list[float]) -> float | None:
        return sum(values) / len(values) if values else None

    wer_values = [entry["wer"] for entry in measured if entry["wer"] is not None]
    cer_values = [entry["cer"] for entry in measured if entry["cer"] is not None]
    toc_entries = [entry["toc_titles"] for entry in measured if "toc_titles" in entry]
    toc_units = sum(entry["reference_units"] for entry in toc_entries)
    toc_char_units = sum(entry["reference_chars"] for entry in toc_entries)
    page_rows = [row for entry in measured for row in entry["page_rows"]]
    micro_wer = aggregate_error_rate(
        ErrorRate(row["word_edits"], row["reference_words"]) for row in page_rows
    )
    micro_cer = aggregate_error_rate(
        ErrorRate(row["char_edits"], row["reference_chars"]) for row in page_rows
    )
    return {
        "schema_version": 2,
        "command": "icdar",
        "measurement": "agreement",
        "measurement_note": (
            "The ICDAR text layer is Internet Archive OCR, so full-text WER and "
            "CER measure OCR-vs-OCR agreement, not accuracy."
        ),
        "corpus": str(corpus),
        "groundtruth": str(gt_path) if not args.no_toc_titles else None,
        "sampling": {
            "sample_size": args.sample,
            "strata": args.strata,
            "seed": args.seed,
            "order": "sha256(seed:filename) within contiguous file-size strata",
            "pages_per_book": args.pages_per_book,
            "page_choice": "evenly spaced interior pages",
            "books": [
                {
                    "book": pdf.name,
                    "bookid": pdf.stem,
                    "size_bytes": pdf.stat().st_size,
                }
                for pdf in sample
            ],
        },
        "normalization": asdict(norm),
        "normalization_label": norm.label(),
        "running_lines": {
            "enabled": not args.keep_running_lines,
            "books_with_removals": sum(
                1
                for entry in entries
                if entry.get("running_lines_removed")
                or entry.get("running_lines_removed_hypothesis")
            ),
        },
        "bucket_threshold": MATH_DENSITY_THRESHOLD,
        "books": entries,
        "summary": {
            "books_available": len(pdfs),
            "books_sampled": len(sample),
            "books_measured": len(measured),
            "books_skipped_no_text_layer": len(skipped),
            "books_errored": len(errored),
            "pages_measured": len(page_rows),
            "pages_selected": sum(
                len(entry.get("selected_pages", [])) for entry in entries
            ),
            "micro_wer": micro_wer,
            "micro_cer": micro_cer,
            "macro_wer": _mean(wer_values),
            "median_wer": sorted(wer_values)[len(wer_values) // 2]
            if wer_values
            else None,
            "macro_cer": _mean(cer_values),
            "buckets": _bucket_summary([row["buckets"] for row in page_rows]),
            "toc_books_with_groundtruth": len(toc_entries),
            "toc_titles": sum(entry["titles"] for entry in toc_entries),
            "toc_title_wer": (
                sum(entry["edits"] for entry in toc_entries) / toc_units
                if toc_units
                else None
            ),
            "toc_title_cer": (
                sum(entry["char_edits"] for entry in toc_entries) / toc_char_units
                if toc_char_units
                else None
            ),
            "toc_recovered_rate": (
                sum(entry["recovered"] for entry in toc_entries)
                / sum(entry["titles"] for entry in toc_entries)
                if sum(entry["titles"] for entry in toc_entries)
                else None
            ),
        },
    }


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------


def _format_rate(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate * 100:.1f}%"


def _bucket_table(buckets: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        "| Bucket | Lines | Ref words | WER | Ref chars | CER |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, label in (("prose", "Prose"), ("math", "Math-heavy")):
        bucket = buckets[name]
        lines.append(
            f"| {label} | {bucket.get('lines', 0)} | {bucket['reference_words']} "
            f"| {_format_rate(bucket['wer'])} | {bucket['reference_chars']} "
            f"| {_format_rate(bucket['cer'])} |"
        )
    return lines


def render_compare_markdown(result: dict[str, Any]) -> str:
    document = result["document"]
    gold = "text layer" if result["gold"] == "text" else "/Alt structure text"
    hypothesis = "OCR" if result["hypothesis"] == "ocr" else "text layer"
    if result["rendered"]:
        hypothesis += " of rendered page images"
    lines = [
        f"### WER/CER ({result['measurement']}): {result['name']}",
        "",
        f"- Reference: `{result['reference_pdf']}` ({gold})",
        f"- Hypothesis: {hypothesis}",
        f"- Measures: {result['measurement_note']}",
        f"- Pages: {result['page_spec'] or 'all'}",
        f"- Normalization: `{result['normalization_label']}`",
        "",
        "| Page | Ref words | WER | Ref chars | CER |",
        "| ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in result["pages"]:
        lines.append(
            f"| {row['page']} | {row['reference_words']} | {_format_rate(row['wer'])} "
            f"| {row['reference_chars']} | {_format_rate(row['cer'])} |"
        )
    lines.append(
        f"| **Document** | {document['reference_words']} "
        f"| {_format_rate(document['wer'])} "
        f"| {document['reference_chars']} | {_format_rate(document['cer'])} |"
    )
    lines += ["", *_bucket_table(document["buckets"])]
    if result["warnings"]:
        lines += ["", *[f"- Warning: {warning}" for warning in result["warnings"]]]
    return "\n".join(lines)


def render_icdar_markdown(result: dict[str, Any]) -> str:
    summary = result["summary"]
    sampling = result["sampling"]
    lines = [
        "### WER/CER agreement: ICDAR book-structure sample",
        "",
        f"- Corpus: `{result['corpus']}`",
        f"- Measures: {result['measurement_note']}",
        f"- Sample: {sampling['sample_size']} books over {sampling['strata']} "
        f"size strata, seed `{sampling['seed']}`, "
        f"{sampling['pages_per_book']} pages per book",
        f"- Normalization: `{result['normalization_label']}`",
        "",
        "| Book | MB | Pages | Measured | WER | CER "
        "| ToC titles | Title WER/CER | Recovered |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for entry in result["books"]:
        size = entry["size_bytes"] / (1024 * 1024)
        toc = entry.get("toc_titles")
        status = entry["status"]
        measured = len(entry["measured_pages"]) if status == "measured" else 0
        title_rates = (
            f"{_format_rate(toc['wer'])} / {_format_rate(toc['cer'])}" if toc else "-"
        )
        lines.append(
            f"| {entry['bookid'][:12]} | {size:.1f} | {entry.get('pages', '?')} "
            f"| {measured} | {_format_rate(entry.get('wer'))} "
            f"| {_format_rate(entry.get('cer'))} "
            f"| {toc['titles'] if toc else '-'} "
            f"| {title_rates} "
            f"| {_format_rate(toc['recovered_rate']) if toc else '-'} |"
        )
    lines += [
        "",
        "| Metric | Value |",
        "| :--- | ---: |",
        "| Books sampled / measured / skipped / errored | "
        f"{summary['books_sampled']} / "
        f"{summary['books_measured']} / "
        f"{summary['books_skipped_no_text_layer']} / "
        f"{summary['books_errored']} |",
        f"| Pages measured | {summary['pages_measured']} |",
        f"| Micro WER | {_format_rate(summary['micro_wer'])} |",
        f"| Macro WER (mean per book) | {_format_rate(summary['macro_wer'])} |",
        f"| Median book WER | {_format_rate(summary['median_wer'])} |",
        f"| Micro CER | {_format_rate(summary['micro_cer'])} |",
        f"| Macro CER (mean per book) | {_format_rate(summary['macro_cer'])} |",
        f"| ToC titles scored | {summary['toc_titles']} |",
        f"| ToC title WER | {_format_rate(summary['toc_title_wer'])} |",
        f"| ToC title CER | {_format_rate(summary['toc_title_cer'])} |",
        f"| ToC titles recovered (WER <= {RECOVERED_WER:.0%}) | "
        f"{_format_rate(summary['toc_recovered_rate'])} |",
        "",
        *_bucket_table(summary["buckets"]),
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _add_compare_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("pdf", type=Path, help="PDF to OCR and measure")
    parser.add_argument("--pages", help="Page range, for example 1-4,7 (default: all)")
    parser.add_argument(
        "--reference-pdf",
        type=Path,
        help="PDF whose text layer is the reference (default: the input PDF)",
    )
    parser.add_argument(
        "--gold",
        choices=("text", "alt"),
        default="text",
        help="Reference source: the text layer or structure /Alt text",
    )
    parser.add_argument(
        "--hypothesis",
        choices=("ocr", "text"),
        help="Hypothesis source (default: ocr for text gold, text for alt gold)",
    )
    parser.add_argument(
        "--render",
        action="store_true",
        help=(
            "Render pages with pdftoppm and OCR the images instead of the PDF "
            "(true-gold path for born-digital references; needs --gold text)"
        ),
    )
    parser.add_argument(
        "--keep-running-lines",
        action="store_true",
        help="Keep repeated page-edge lines instead of stripping headers/footers",
    )
    parser.add_argument("--calpdf", default=_default_calpdf(), help="calpdf executable")
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--lang", default="eng")
    parser.add_argument("--timeout", type=int, default=0)
    parser.add_argument("--name", help="Label in the report")
    parser.add_argument(
        "--include-text",
        action="store_true",
        help="Store the normalized reference and hypothesis per page in JSON",
    )
    parser.add_argument("--json", type=Path, help="Write the JSON report here")
    _add_normalization_options(parser)


def _add_icdar_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--corpus",
        type=Path,
        default=DEFAULT_ICDAR,
        help=f"ICDAR book-structure root (default: {DEFAULT_ICDAR})",
    )
    parser.add_argument("--sample", type=int, default=40, help="Books to sample")
    parser.add_argument("--strata", type=int, default=4, help="File-size strata")
    parser.add_argument("--seed", default=DEFAULT_SEED, help="Sampling seed")
    parser.add_argument(
        "--pages-per-book", type=int, default=3, help="Interior pages to OCR per book"
    )
    parser.add_argument(
        "--toc-window",
        type=int,
        default=30,
        help="First pages searched when matching ToC titles",
    )
    parser.add_argument(
        "--groundtruth",
        type=Path,
        help=(
            "Ground-truth XML "
            "(default: CORPUS/groundtruth2013/free_groundtruth_2013.xml)"
        ),
    )
    parser.add_argument(
        "--no-toc-titles", action="store_true", help="Skip the ToC title measurement"
    )
    parser.add_argument(
        "--keep-running-lines",
        action="store_true",
        help="Keep repeated page-edge lines instead of stripping headers/footers",
    )
    parser.add_argument("--calpdf", default=_default_calpdf(), help="calpdf executable")
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--lang", default="eng")
    parser.add_argument("--timeout", type=int, default=0)
    parser.add_argument("--json", type=Path, help="Write the JSON report here")
    _add_normalization_options(parser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Word and character error rates for calpdf extraction stages. "
            "Every report names whether it measures agreement, accuracy or "
            "cross-notation similarity."
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    compare_parser = subparsers.add_parser(
        "compare",
        help="Text layer vs OCR (or /Alt gold) for one PDF",
        description=(
            "Score OCR against a reference for one PDF. By default this is "
            "agreement between OCR and the existing text layer. --render "
            "scores OCR of rendered page images against the text layer, which "
            "is true OCR accuracy when the text layer is born-digital."
        ),
    )
    _add_compare_options(compare_parser)
    icdar_parser = subparsers.add_parser(
        "icdar",
        help="Sampled ICDAR books plus ToC title recovery",
        description=(
            "Agreement between OCR and the Internet Archive text layer of "
            "sampled ICDAR books, plus ToC title recovery against ground truth."
        ),
    )
    _add_icdar_options(icdar_parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "compare":
            result = compare(args)
            markdown = render_compare_markdown(result)
        else:
            result = icdar(args)
            markdown = render_icdar_markdown(result)
    except HarnessError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(markdown)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(f"JSON written to {args.json}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
