#!/usr/bin/env python3
"""Word and character error rates for calpdf extraction stages.

Two measurements share one set of metrics.

``compare``
    For one PDF and page range, the reference is the existing text layer
    (pdftotext) and the hypothesis is ``calpdf ocr --mode force`` (text-only,
    no output file). This measures the OCR stage against the text layer, not
    absolute extraction accuracy: many text layers are themselves machine
    made, and mathematical notation is unreliable in both. Pages without a
    text layer are skipped and counted, never scored as 100 percent error.

    With ``--gold alt`` the reference is the /Alt and /ActualText material
    reported by ``calpdf structure`` and the hypothesis defaults to the text
    layer. /Alt is usually LaTeX written by the authoring tool while the
    hypothesis is plain text, so the comparison is a cross-notation sanity
    check, not an accuracy measurement. ``--strip-latex`` narrows part of
    that gap.

``icdar``
    A deterministic, size-stratified sample of the ICDAR book-structure
    corpus repeats the text-layer vs OCR comparison at book scale and, as a
    separate bonus, measures ToC title recovery against the official ideal
    ToC ground truth. Title recovery is not full-text WER: the ground truth
    contains only ToC entries, so nothing outside them is scored.

Normalization is explicit in every report. The defaults apply NFKC and
whitespace collapse. Punctuation stripping, lowercasing, dehyphenation and
LaTeX command stripping are opt-in flags.

Metrics use the usual Levenshtein definition: WER is the token edit distance
divided by the reference token count, and CER is the character edit distance
divided by the reference character count. An empty reference produces null
and is excluded from aggregates, so a blank page cannot masquerade as a
perfect or a terrible score.

The Markdown table goes to stdout. ``--json PATH`` additionally writes the
per-page rows and the run configuration.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

DEFAULT_ICDAR = Path("/data/media/datasets/icdar-book-structure")
DEFAULT_SEED = "20261213"
RECOVERED_WER = 0.2


def _default_calpdf() -> str:
    """Use the calpdf next to the running interpreter when there is one."""
    candidate = Path(sys.executable).with_name("calpdf")
    return str(candidate) if candidate.is_file() else "calpdf"


_LATEX_BLOCK = re.compile(r"\\(?:begin|end)\s*\{[^{}]*\}")
_LATEX_COMMAND = re.compile(r"\\[A-Za-z]+\s*\*?")
_MATH_DELIMITER = re.compile(r"\\[()[\]](?!\w)|\$")
_HYPHEN_BREAK = re.compile(r"(?<=[A-Za-z])-[ \t]*\n[ \t]*(?=[a-z])")
_WHITESPACE = re.compile(r"\s+")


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
    """Corpus error rate: total edits over total reference units."""
    measured = [row for row in rows if row.reference_units]
    if not measured:
        return None
    return sum(row.edits for row in measured) / sum(
        row.reference_units for row in measured
    )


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


@dataclass(frozen=True)
class Normalization:
    """Explicit text normalization applied before every metric."""

    nfkc: bool = True
    lower: bool = False
    strip_punctuation: bool = False
    strip_latex: bool = False
    dehyphenate: bool = False

    def apply(self, text: str) -> str:
        if self.strip_latex:
            text = strip_latex(text)
        if self.dehyphenate:
            text = _HYPHEN_BREAK.sub("", text)
        if self.nfkc:
            text = unicodedata.normalize("NFKC", text)
        if self.lower:
            text = text.lower()
        if self.strip_punctuation:
            text = "".join(
                " " if unicodedata.category(char).startswith("P") else char
                for char in text
            )
        return _WHITESPACE.sub(" ", text).strip()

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
        dehyphenate=args.dehyphenate,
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
        "--dehyphenate",
        action="store_true",
        help="Join words hyphenated across a line break.",
    )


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


def page_count(pdf: Path) -> int:
    for line in _run_command(["pdfinfo", str(pdf)]).splitlines():
        if line.startswith("Pages:"):
            return int(line.split()[1])
    raise HarnessError(f"pdfinfo reported no page count for {pdf}")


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
        for value in (entry.get("alt"), entry.get("actualText")):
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
        for entry in report.get("pageText", [])
        if entry.get("source") in ("ocr", "ocr-empty")
    }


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
# Single-document comparison
# ---------------------------------------------------------------------------


def _rate_row(
    page: int, reference: str, hypothesis: str, include_text: bool
) -> dict[str, Any]:
    words = word_error_rate(reference, hypothesis)
    chars = char_error_rate(reference, hypothesis)
    row: dict[str, Any] = {
        "page": page,
        "referenceWords": words.reference_units,
        "hypothesisWords": len(hypothesis.split()),
        "wordEdits": words.edits,
        "wer": words.rate,
        "referenceChars": chars.reference_units,
        "hypothesisChars": len(hypothesis),
        "charEdits": chars.edits,
        "cer": chars.rate,
    }
    if include_text:
        row["reference"] = reference
        row["hypothesis"] = hypothesis
    return row


def _document_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    word_rates = [
        ErrorRate(row["wordEdits"], row["referenceWords"])
        for row in rows
        if row["referenceWords"]
    ]
    char_rates = [
        ErrorRate(row["charEdits"], row["referenceChars"])
        for row in rows
        if row["referenceChars"]
    ]
    return {
        "pages": len(rows),
        "measuredPages": len(word_rates),
        "referenceWords": sum(row.reference_units for row in word_rates),
        "wordEdits": sum(row.edits for row in word_rates),
        "wer": aggregate_error_rate(word_rates),
        "referenceChars": sum(row.reference_units for row in char_rates),
        "charEdits": sum(row.edits for row in char_rates),
        "cer": aggregate_error_rate(char_rates),
        "meanPageWer": (
            sum(row.rate for row in word_rates if row.rate is not None)
            / len(word_rates)
            if word_rates
            else None
        ),
    }


def compare(args: argparse.Namespace) -> dict[str, Any]:
    norm = normalization_from_args(args)
    hypothesis_kind = args.hypothesis or ("ocr" if args.gold == "text" else "text")
    reference_pdf = args.reference_pdf or args.pdf
    total = page_count(reference_pdf)
    selected = parse_pages(args.pages, total)
    warnings: list[str] = []

    if args.gold == "alt":
        alt = structure_text(args.pdf, args.calpdf)
        reference_by_page = {page: " ".join(alt.get(page, [])) for page in selected}
        if not alt:
            warnings.append("No /Alt or /ActualText entries were found.")
    else:
        reference_pages = text_layer(reference_pdf)
        reference_by_page = {
            page: reference_pages[page - 1] if page - 1 < len(reference_pages) else ""
            for page in selected
        }

    if hypothesis_kind == "ocr":
        hypothesis_by_page = ocr_text(
            args.pdf,
            args.pages,
            calpdf=args.calpdf,
            dpi=args.dpi,
            lang=args.lang,
            timeout=args.timeout,
        )
    else:
        hypothesis_pages = text_layer(args.pdf)
        hypothesis_by_page = {
            page: hypothesis_pages[page - 1] if page - 1 < len(hypothesis_pages) else ""
            for page in selected
        }

    rows: list[dict[str, Any]] = []
    skipped: list[int] = []
    for page in selected:
        reference = norm.apply(reference_by_page.get(page, ""))
        hypothesis = norm.apply(hypothesis_by_page.get(page, ""))
        if not reference.strip():
            skipped.append(page)
            continue
        rows.append(_rate_row(page, reference, hypothesis, args.include_text))
    if skipped:
        joined = ", ".join(map(str, skipped))
        warnings.append(f"Pages without reference text were skipped: {joined}.")
    return {
        "schemaVersion": 1,
        "command": "compare",
        "name": args.name or args.pdf.stem,
        "pdf": str(args.pdf),
        "referencePdf": str(reference_pdf),
        "gold": args.gold,
        "hypothesis": hypothesis_kind,
        "pageSpec": args.pages,
        "normalization": asdict(norm),
        "normalizationLabel": norm.label(),
        "pages": rows,
        "document": _document_summary(rows),
        "skippedPages": skipped,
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
    lines: list[list[str]] = []
    for text in pages:
        for raw_line in text.splitlines():
            normalized = title_norm.apply(raw_line)
            if normalized:
                lines.append(normalized.split())

    titles_total = 0
    edits_total = 0
    units = 0
    recovered = 0
    for title in titles:
        reference = title_norm.apply(title).split()
        if not reference:
            continue
        reference_tokens = set(reference)
        best: int | None = None
        for candidate in lines:
            if not reference_tokens.intersection(candidate):
                continue
            distance = edit_distance(reference, candidate)
            if best is None or distance < best:
                best = distance
        if best is None:
            best = len(reference)
        titles_total += 1
        edits_total += best
        units += len(reference)
        if best / len(reference) <= RECOVERED_WER:
            recovered += 1
    return {
        "titles": titles_total,
        "edits": edits_total,
        "referenceUnits": units,
        "wer": edits_total / units if units else None,
        "recovered": recovered,
        "recoveredRate": recovered / titles_total if titles_total else None,
        "normalization": asdict(title_norm),
        "windowPages": window,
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
        "sizeBytes": pdf.stat().st_size,
    }
    try:
        pages = text_layer(pdf)
    except HarnessError as exc:
        entry.update({"status": "error", "error": str(exc)})
        return entry
    entry["pages"] = len(pages)
    positions = _page_positions(len(pages), args.pages_per_book)
    measured = [
        page for page in positions if page - 1 < len(pages) and pages[page - 1].strip()
    ]
    entry["selectedPages"] = positions
    entry["emptySelectedPages"] = [page for page in positions if page not in measured]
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
        rows = [
            _rate_row(
                page,
                norm.apply(pages[page - 1]),
                norm.apply(ocr.get(page, "")),
                include_text=False,
            )
            for page in measured
        ]
        summary = _document_summary(rows)
        entry.update(
            {
                "status": "measured",
                "measuredPages": measured,
                "pageRows": rows,
                "wer": summary["wer"],
                "cer": summary["cer"],
                "referenceWords": summary["referenceWords"],
                "referenceChars": summary["referenceChars"],
            }
        )
    titles = groundtruth.get(pdf.stem)
    if titles:
        entry["tocTitles"] = _toc_title_metrics(pdf, titles, norm, args.toc_window)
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
    toc_entries = [entry["tocTitles"] for entry in measured if "tocTitles" in entry]
    toc_units = sum(entry["referenceUnits"] for entry in toc_entries)
    page_rows = [row for entry in measured for row in entry["pageRows"]]
    micro_wer = aggregate_error_rate(
        ErrorRate(row["wordEdits"], row["referenceWords"]) for row in page_rows
    )
    micro_cer = aggregate_error_rate(
        ErrorRate(row["charEdits"], row["referenceChars"]) for row in page_rows
    )
    return {
        "schemaVersion": 1,
        "command": "icdar",
        "corpus": str(corpus),
        "groundtruth": str(gt_path) if not args.no_toc_titles else None,
        "sampling": {
            "sampleSize": args.sample,
            "strata": args.strata,
            "seed": args.seed,
            "order": "sha256(seed:filename) within contiguous file-size strata",
            "pagesPerBook": args.pages_per_book,
            "pageChoice": "evenly spaced interior pages",
            "books": [
                {
                    "book": pdf.name,
                    "bookid": pdf.stem,
                    "sizeBytes": pdf.stat().st_size,
                }
                for pdf in sample
            ],
        },
        "normalization": asdict(norm),
        "normalizationLabel": norm.label(),
        "books": entries,
        "summary": {
            "booksAvailable": len(pdfs),
            "booksSampled": len(sample),
            "booksMeasured": len(measured),
            "booksSkippedNoTextLayer": len(skipped),
            "booksErrored": len(errored),
            "pagesMeasured": len(page_rows),
            "pagesSelected": sum(
                len(entry.get("selectedPages", [])) for entry in entries
            ),
            "microWer": micro_wer,
            "microCer": micro_cer,
            "macroWer": _mean(wer_values),
            "medianWer": sorted(wer_values)[len(wer_values) // 2]
            if wer_values
            else None,
            "macroCer": _mean(cer_values),
            "tocBooksWithGroundtruth": len(toc_entries),
            "tocTitles": sum(entry["titles"] for entry in toc_entries),
            "tocTitleWer": (
                sum(entry["edits"] for entry in toc_entries) / toc_units
                if toc_units
                else None
            ),
            "tocRecoveredRate": (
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


def render_compare_markdown(result: dict[str, Any]) -> str:
    document = result["document"]
    lines = [
        f"### WER/CER: {result['name']}",
        "",
        f"- Reference: `{result['referencePdf']}` ({result['gold']})",
        f"- Hypothesis: {result['hypothesis']}",
        f"- Pages: {result['pageSpec'] or 'all'}",
        f"- Normalization: `{result['normalizationLabel']}`",
        "",
        "| Page | Ref words | WER | Ref chars | CER |",
        "| ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in result["pages"]:
        lines.append(
            f"| {row['page']} | {row['referenceWords']} | {_format_rate(row['wer'])} "
            f"| {row['referenceChars']} | {_format_rate(row['cer'])} |"
        )
    lines.append(
        f"| **Document** | {document['referenceWords']} "
        f"| {_format_rate(document['wer'])} "
        f"| {document['referenceChars']} | {_format_rate(document['cer'])} |"
    )
    if result["warnings"]:
        lines += ["", *[f"- Warning: {warning}" for warning in result["warnings"]]]
    return "\n".join(lines)


def render_icdar_markdown(result: dict[str, Any]) -> str:
    summary = result["summary"]
    sampling = result["sampling"]
    lines = [
        "### WER/CER: ICDAR book-structure sample",
        "",
        f"- Corpus: `{result['corpus']}`",
        f"- Sample: {sampling['sampleSize']} books over {sampling['strata']} "
        f"size strata, seed `{sampling['seed']}`, "
        f"{sampling['pagesPerBook']} pages per book",
        f"- Normalization: `{result['normalizationLabel']}`",
        "",
        "| Book | MB | Pages | Measured | WER | CER "
        "| ToC titles | Title WER | Recovered |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for entry in result["books"]:
        size = entry["sizeBytes"] / (1024 * 1024)
        toc = entry.get("tocTitles")
        status = entry["status"]
        measured = len(entry["measuredPages"]) if status == "measured" else 0
        lines.append(
            f"| {entry['bookid'][:12]} | {size:.1f} | {entry.get('pages', '?')} "
            f"| {measured} | {_format_rate(entry.get('wer'))} "
            f"| {_format_rate(entry.get('cer'))} "
            f"| {toc['titles'] if toc else '-'} "
            f"| {_format_rate(toc['wer']) if toc else '-'} "
            f"| {_format_rate(toc['recoveredRate']) if toc else '-'} |"
        )
    lines += [
        "",
        "| Metric | Value |",
        "| :--- | ---: |",
        f"| Books sampled / measured / skipped / errored | {summary['booksSampled']} / "
        f"{summary['booksMeasured']} / {summary['booksSkippedNoTextLayer']} / "
        f"{summary['booksErrored']} |",
        f"| Pages measured | {summary['pagesMeasured']} |",
        f"| Micro WER | {_format_rate(summary['microWer'])} |",
        f"| Macro WER (mean per book) | {_format_rate(summary['macroWer'])} |",
        f"| Median book WER | {_format_rate(summary['medianWer'])} |",
        f"| Micro CER | {_format_rate(summary['microCer'])} |",
        f"| ToC titles scored | {summary['tocTitles']} |",
        f"| ToC title WER | {_format_rate(summary['tocTitleWer'])} |",
        f"| ToC titles recovered (WER <= {RECOVERED_WER:.0%}) | "
        f"{_format_rate(summary['tocRecoveredRate'])} |",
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
    parser.add_argument("--calpdf", default=_default_calpdf(), help="calpdf executable")
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--lang", default="eng")
    parser.add_argument("--timeout", type=int, default=0)
    parser.add_argument("--json", type=Path, help="Write the JSON report here")
    _add_normalization_options(parser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Word and character error rates for calpdf extraction stages."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    compare_parser = subparsers.add_parser(
        "compare", help="Text layer vs OCR (or /Alt gold) for one PDF"
    )
    _add_compare_options(compare_parser)
    icdar_parser = subparsers.add_parser(
        "icdar", help="Sampled ICDAR books plus ToC title recovery"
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
