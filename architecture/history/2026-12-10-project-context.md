# calpdf - consolidated project context for external review

Written 2026-12-10 on optiplex. This document is a complete account of the `calpdf`
project as it stands, written for an external reviewer who has no access to the
machine, the repository, or the conversation history that produced this state.

How to read it:

- Every number in the Evaluation and Performance sections is measured, not estimated.
  Estimates are labeled as such.
- Inferences and open questions are collected in Known gaps and Open questions and are
  labeled there. Do not treat them as facts.
- The module inventory and algorithm descriptions are accurate to the file structure,
  but the reviewer should not assume they capture every helper detail.

## 1. What calpdf is

`calpdf` is a personal PDF toolkit (Python package `calpdf`, version 0.2.0, MIT) that
grows out of a Calibre-based ebook workflow. It is a CLI built with Typer, using
pikepdf for PDF manipulation, Pillow for covers, and requests for downloads. It runs
on Python 3.11+ (3.13 in practice).

Its first commands were practical glue for library maintenance.

| Area | Commands |
| :--- | :--- |
| covers | `dl-cover`, `extract-cover`, `replace-cover`, `set-cover` |
| PDF handling | `optimize`, `restore`, `ocr` |
| outlines | `export-toc`, `apply-toc`, `audit-toc` |
| book info | `info` |

The current focus is
narrower. It is the **ToC core**, meaning `enrich-toc` (propose a table of contents
for a book that lacks one), `link-refs` (turn textual cross-references into internal
links), and the evaluation harness that measures both.

Repository: `/data/projects/github/athaurian/calpdf`. Owner: renowned.

## 2. Hard constraints and owner decisions

These are standing decisions. Advice that violates them is not actionable.

- **No language rewrite for speed.** No C, C++, Rust or Go ports. Performance work
  comes from caching, fixing algorithm shape, and parallelization. Only substantial
  optimizations, no micro-optimizations.
- **calpdf changes stay uncommitted** in the working tree by the owner's decision.
  Nothing is committed or pushed without explicit permission. The last commit is
  `a4df4f4 feat: add audit-toc and ocr commands`.
- **No new Python dependencies** without asking.
- **The Calibre library is edited only through `calibredb`**, never by direct SQLite
  writes. `calibre-server` is a user service that must be stopped for structural
  library changes.
- **Originals are never deleted** from the originals archive. Superseded files go to
  a `replaced-mismatches` directory. A valid MD5 does not prove the right book.
- **Data sourcing is constrained.** No automated bulk download from unauthorized
  sources, open-access books come from their official source, and the ICDAR
  corpus is research-use only under `/data`.
- **`make check` must pass** before any change is considered done (ruff, format, mypy,
  prettier, zensical strict build, pytest).
- **Documentation artifacts are written in English**, without semicolons or em dashes
  in prose.
- **Daily operation is batch, precision first.** The tools run unattended, so
  precision must stay at or above 0.95 and recall is optimized subject to that.
- **Durable documentation belongs in Obsidian**, not in scratch files. `/tmp` is
  tmpfs and is wiped on reboot, so only `/data` survives.

## 3. Repository layout

```
/data/projects/github/athaurian/calpdf/
  src/calpdf/        package modules
  tests/             pytest suite
  docs/              zensical (MkDocs-compatible) documentation site
  tools/             evaluation harnesses (evaluate-enrich.py)
  context/           this dossier and the external analysis it invites
  pyproject.toml     deps: pikepdf, Pillow, typer, requests, rich
  Makefile           check = lint + format check + typecheck + docs build + pytest
  zensical.toml      docs configuration
```

Module inventory (line counts as of 2026-12-10):

| Module | Lines | Responsibility |
| :--- | ---: | :--- |
| `src/calpdf/enrich.py` | 2631 | enrich-toc pipeline: extraction, ToC detection, parsing, page mapping, headings, matching, snapping |
| `src/calpdf/linkrefs.py` | 1205 | link-refs pipeline (in progress, see 4.2) |
| `src/calpdf/toc.py` | 452 | outline read/write, apply-toc |
| `src/calpdf/audit.py` | 252 | audit-toc: coverage and consistency metrics for existing outlines |
| `src/calpdf/prune.py` | 235 | prune outline entries |
| `src/calpdf/optimize.py` | 280 | PDF optimization |
| `src/calpdf/replace.py` | 550 | cover replacement |
| `src/calpdf/ocr.py` | 189 | OCR command |
| `src/calpdf/output.py` | 163 | JSON/text output conventions |
| `src/calpdf/common.py` | - | shared helpers, AppError, run_ordered |
| `tools/evaluate-enrich.py` | 488 | evaluation harness for the ToC core |
| `tests/test_enrich.py` | 1232 | enrich tests |
| `tests/test_link_refs.py` | 596 | link-refs tests |
| `tests/test_toc.py` | 412 | toc tests |

Registered commands: `apply-toc`, `audit-toc`, `dl-cover`, `enrich-toc`,
`export-toc`, `extract-cover`, `info`, `link-refs`, `ocr`, `optimize`,
`replace-cover`, `restore`, `set-cover`.

## 4. The ToC core

### 4.1 enrich-toc

Problem: given a PDF, propose a table of contents (title, target page, nesting
level per entry) that matches the book's real structure, so it can be applied with
`apply-toc`. The pipeline lives in `enrich.py` and runs in these stages:

1. **Page text extraction** (`read_page_text`): per-page plain text via poppler's
   `pdftotext`. Cached (see Performance).
2. **Span extraction** (`read_spans`): per-word font spans (size, family, bold,
   position) via `pdftohtml -xml`. Cached. This is what typographic heading
   detection consumes.
3. **Printed ToC page detection** (`detect_toc_pages`): scores pages by
   entry-density signals (lines that look like `Title .... 42`, leader dots,
   standalone page numbers, structural labels like CONTENTS), with continuation
   handling for multi-page ToCs and a running-header guard. `_toc_page_qualifies`
   applies the threshold.
4. **Printed ToC parsing** (`parse_toc_entries`): splits each line into title and
   page token (arabic or roman numerals, or ranges such as `1-33` on the scanned
   path), assigns levels from indentation and numbering prefixes.
5. **Page mapping** (`page_label_map`, `infer_segments`, `map_printed_page`) turns
   the printed page number into a physical page index. It uses three sources in
   order of preference, the PDF's own page labels (`/PageLabels`), inferred
   segments from page-number tokens observed in margins, then a plain offset.
6. **Heading candidates:** two paths.
   - Typographic (`heading_candidates`): clusters spans by size and boldness,
     filters body-size text, merges repeated running margins, assigns levels.
   - Text fallback (`text_heading_candidates`): for degenerate font metadata
     (see below), uses line-level signals instead, such as CHAPTER/PART/SECTION
     labels, numbered prefixes and short standalone all-caps lines, excluding
     running margins, dotted ToC lines and bare page numbers.
7. **Degeneracy gate** (`_spans_degenerate`): detects OCR-style text layers
   (many distinct sizes, single family, no bold, high size-to-span ratio). When
   degenerate, the text fallback replaces typographic heading detection. This
   keeps born-digital behavior unchanged.
8. **Matching and snapping:** printed ToC entries are matched to headings by a
   weighted title similarity over normalized tokens, trigrams and prefix features
   (`title_similarity`, `_feature_similarity`). Entries whose page mapping is
   untrustworthy are snapped to the best-matching line block within a +/-10 page
   window (`snap_entries_to_lines`, `_snap_page_scores`, `_block_token_sets`).
9. **Reconciliation:** merges printed-ToC entries with heading entries and
   resolves duplicates. It attaches orphans, caps depth (`--max-depth`), and
   filters by confidence (`--min-confidence`, default 0.8).

Options: `--format json|text`, `--only-missing` (keep the existing outline, add only
uncovered entries, with `--merge-tolerance`), `--headings-only`, `--min-confidence`,
`--max-depth`, `--pages` (front-matter scan window), `--output`.

History of the metric work on this pipeline (Calibre harness, level F1): 0.207 to
0.488 through depth-aligned metrics, prefix/indent/heading-tier inference and orphan
reattachment, then 0.491 after the scanned-path iteration.

### 4.2 link-refs

Completed 2026-12-10, uncommitted. `calpdf link-refs <pdf>` detects page, section
and figure references in page text and writes internal `/Link` annotations with
`/XYZ` destinations at the top of the target page. Page references resolve
through the enrich-toc page mapping (page labels, then margin-offset segments)
with target-page confirmation for margin mappings. Section references resolve
against the outline first, then detected headings, and the heading title must
appear on the target page. Figure references link only when exactly one caption
line matches. Anything ambiguous is dropped and counted by reason in the JSON
report.

Annotations are written to `--output`, in place with `--in-place` (keeping a
`.bak` backup), or not at all with `--dry-run`. The destination top respects
`/CropBox`, and candidates whose rectangle already carries a `/Link` annotation
are skipped, so the command is idempotent. Pages with `/Rotate` are not
transformed yet.

Sampled precision on 12 Calibre books was 1.0 over 536 verified links, with the
mix page 192, section 270, figure 74. An independent spot check on one book found
32 of 32 links landing on pages that contain their anchor.

## 5. Evaluation

### 5.1 The harness

`tools/evaluate-enrich.py` runs `enrich-toc` over a set of PDFs and scores the
proposed ToC against a reference ToC. Two reference sources:

- **Default:** the PDF's existing outline (Calibre library mode). This measures
  agreement with the outline a book already has.
- **`--icdar-xml`:** an ICDAR ground truth XML file. Books are matched by bookid,
  so the PDFs must be named `<bookid>.pdf`.

Options include `-j/--jobs` (parallel books), `--cache-dir`, `--limit`,
`--verbose`. With the caching and parallel harness in place, it also serves as the
performance measurement tool.

Metrics per book and aggregated: `title` (P/R/F1 of proposed entries matching
reference titles), `link` (title plus target page agreement), `level` (title plus
depth agreement), `complete` (all three). Matching is one-to-one between proposed
and reference entries.

Title matching is not exact equality. A proposed and reference title match when
`_feature_similarity` reaches 0.8, the maximum of trigram Dice scores over the
folded, prefix-stripped, and compact title forms plus a token-overlap term. The
folding drops accents and non-ASCII characters, lowercases, and removes
punctuation, and prefix stripping removes leading chapter and part labels and
decimal numbering. Under `--diagnostics` the harness also reports a second fuzzy
tier (normalized Levenshtein or token F1 at 0.8) and conditional `link | title`
and `level | title` ratios.

### 5.2 Corpora

- **Calibre library:** the in-domain corpus at `/data/media/calibre`, real books
  with real outlines. The harness evaluates 70 books with 20,242 reference
  entries. This is the score that matters for daily use.
- **ICDAR Book Structure Extraction** (research use). Ground truth is a set of
  human-annotated ideal ToCs in XML, one `<bookid>` element per book with nested
  `<toc-entry>`.
  - 2009 subset: 100 books (2.4 GB) at
    `/data/media/datasets/icdar-book-structure/pdfs` with
    `groundtruth/free_groundtruth_100.xml`.
  - 2013 full set: 967 annotated books, `groundtruth2013/free_groundtruth_2013.xml`
    (45,717 toc-entry elements). 965 PDFs retrieved (23 GB), 2 have no downloadable
    PDF derivative on archive.org, 1 is corrupt.

These are old scanned Internet Archive books with OCR text layers. They are out of
domain for the Calibre library, which is exactly why they are useful, because they
expose whether the tool generalizes.

### 5.3 Measured results

Calibre library harness (born-digital, default mode):

| Metric | P | R | F1 |
| :--- | ---: | ---: | ---: |
| title | 0.953 | 0.407 | 0.571 |
| link | 0.952 | 0.407 | 0.570 |
| level | 0.820 | 0.351 | 0.491 |
| complete | 0.820 | 0.350 | 0.491 |

ICDAR 100-book subset (scanned, after the scanned-path iteration):

| Metric | P | R | F1 |
| :--- | ---: | ---: | ---: |
| title | 0.462 | 0.410 | 0.434 |
| link | 0.391 | 0.347 | 0.368 |
| level | 0.378 | 0.335 | 0.355 |

ICDAR 2013 full set, 964 books evaluated (2026-12-10):

| Metric | P | R | F1 |
| :--- | ---: | ---: | ---: |
| title | 0.399 | 0.377 | 0.387 |
| link | 0.353 | 0.333 | 0.343 |
| level | 0.325 | 0.307 | 0.316 |
| complete | 0.287 | 0.271 | 0.279 |

42,956 proposed entries against 45,522 reference entries. One PDF unreadable
(`BBBEC405760EF6D5.pdf`, invalid XRef entry 0). 133 PDFs skipped as having no
ground truth (they belong to the 2009 subset, not the 2013 XML).

The scanned path scored literally 0.000 title F1 before the text fallback existed,
0.429 after it, and 0.434 after page-range parsing. The in-domain score stayed at
0.571/0.491 throughout, so the scanned work did not trade one corpus against the
other.

### 5.4 Calibre library application lessons

The tool has been applied to real books. An apply pass of 11 proposed ToCs was
reverted after learning they added no coverage (the existing outlines already
matched the printed ToCs) and that a pruning step had removed 13 pre-existing
entries from book 96. Book 178's polish was accepted only after proving a
text-check failure was a false positive (JavaScript inside `<script>` eaten by a
tag regex) and fixing the checker rather than relaxing flags. Lessons for the
reviewer: never prune existing outline entries, and validate checkers before
trusting their failures.

## 6. Performance engineering

Measured on optiplex (4-core Intel i3-8100T):

- Full Calibre library run: **317 s cold, 47 s warm at 4 workers**, output
  byte-identical.
- Extraction cache: content-addressed by PDF digest (path, size, mtime), poppler
  version and cache schema. One entry per (PDF, artifact kind, text or spans).
  Located at `/data/media/datasets/icdar-book-structure/cache` (moved off tmpfs so
  it survives reboots).
- Parallel harness: `-j` workers over books, ordered output preserved.

Rejected as out of policy or shape: rewriting in a compiled language,
micro-optimizations. Accepted: caching, one PageLabels index per document, bulk
named-destination reads, single-open audit, precomputed matching features.

## 7. Known gaps with evidence

From the full-set run (964 books):

- **270 books score zero.** Breakdown by page-mapping mode among those: 218
  heading-only, 49 page-labels, 3 printed-numbers.
- **213 of those 270 never detected a printed ToC.** Their proposals come from
  headings alone. This is the dominant failure class and the biggest lever.
- **57 detected a ToC but still scored zero.** Matching or page mapping failed
  there. One concrete example, `6AD91AD5A04A7129.pdf`, had 137 proposed entries
  against 9 reference entries, 0 matched, heading-only mapping.
- **The 692 books that score at all average title F1 0.541.** So the tool is
  moderate when detection succeeds and blind when it does not.
- **The remaining undetected ToCs** are mostly wrapped prose pages (entries broken
  over several lines, no leader dots) that fall below the entry-density threshold.
  This is an inference from sampling, not a full classification.
- **In-domain recall is 0.407.** Inferred cause: many library books have no
  printed ToC pages, so entries cannot be proposed for them.
- **Book 78** (Calibre) is image-only, so nothing can be proposed until OCR text
  is integrated into the pipeline. `ocr` exists as a command but is not wired in.
- **Scanned text layers carry 5-75pt "Courier" noise.** The degeneracy gate
  handles this, but it is a heuristic threshold, not a guarantee.

## 8. Current working-tree state

`git status` shows 18 changed or untracked paths, nothing committed. Highlights:
`enrich.py` and its tests are new and untracked, `linkrefs.py` with its tests and
docs is new, several existing modules are modified. The owner intentionally keeps
it this way. An external reviewer should assume the working tree, not the last
commit, is the current state.

Evidence files produced during the work lived under `/tmp/opencode` and were lost
in a reboot on 2026-12-10. The durable copies are the benchmark report at
`/data/media/datasets/icdar-book-structure/reports/` and this dossier.

## 9. Open questions for the reviewer

Ranked by expected impact:

1. **Printed-ToC detection for wrapped-prose pages.** 213 of 964 books fail here.
   Current scoring is line-based entry density. Would a layout-aware approach
   (text-line clustering, section-title detection) recover them without harming
   precision? Is the current threshold architecture the right shape at all?
2. **The 57 detected-but-zero books.** Is the failure more likely in matching
   (title similarity, orphans) or in page mapping (page labels wrong or absent)?
   What diagnostic would separate the two cheaply?
3. **Level accuracy is the weakest metric (0.316 full set, 0.491 in-domain).**
   The current approach infers levels from indentation, numbering prefixes and
   heading tiers. Is there a fundamentally better signal available in the text?
4. **link-refs design.** Once its first numbers exist, is precision-first
   dropping leaving too much on the table? Is page confirmation the right
   resolution strategy for section and figure references?
5. **Architecture.** `enrich.py` is one large module. Is that a liability for the
   next iterations, and what would a principled split look like?
6. **Evaluation design.** The ICDAR metric matches title strings exactly after
   normalization, one-to-one. Is that the right yardstick for entries whose OCR
   titles are noisy, or does it systematically understate matching quality?

## 10. Appendix - glossary

- **Printed page:** the page number as printed in the book (front matter may use
  roman numerals).
- **Physical page:** the index of the page in the PDF file, 1-based.
- **Page mapping:** the function from printed to physical page. Sources are
  page-labels (`/PageLabels` in the PDF), inferred segments (observed margin
  numbers), and a plain offset.
- **Heading-only:** no printed ToC matched, entries proposed from detected
  headings alone.
- **Degenerate spans:** OCR text layer whose font metadata carries no usable
  typography.
- **Title F1:** the primary metric, precision and recall over matched entries
  with normalized title equality.

## 11. What the return document should contain

Requested shape, so the analysis is directly actionable:

1. Ranked findings, each with the evidence it rests on.
2. For each finding, the recommendation, the alternative considered and the
   trade-off.
3. Anything the reviewer believes is missing from this dossier, listed
   explicitly.
4. No restating of known facts. Depth over breadth where they conflict.
