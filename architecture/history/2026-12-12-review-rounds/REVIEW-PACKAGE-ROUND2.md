# calpdf review package - round 2

4 documents follow, separated by DOCUMENT markers.

1. PROJECT-CONTEXT.md
2. HARNESS-DIAGNOSTICS.md
3. EXTERNAL-ANALYSIS.md
4. ROUND2-REQUEST.md


---

# ===== DOCUMENT 1 of 4: PROJECT-CONTEXT.md =====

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


---

# ===== DOCUMENT 2 of 4: HARNESS-DIAGNOSTICS.md =====

# enrich-toc evaluation harness: diagnostics

Repository: `/data/projects/github/athaurian/calpdf` (owner renowned).
Scope: `tools/evaluate-enrich.py` instrumentation plus two behaviour-neutral
stats fields in `src/calpdf/enrich.py`. No commits, no stashes, the working tree
was left as found.

## Commands

All runs used the warm extraction cache:

```sh
export CALPDF_CACHE_DIR=/data/media/datasets/icdar-book-structure/cache
cd /data/projects/github/athaurian/calpdf

# Calibre, default output (must stay byte-identical)
.venv/bin/python tools/evaluate-enrich.py -j 2 /data/media/calibre

# Calibre, diagnostics
.venv/bin/python tools/evaluate-enrich.py --diagnostics -j 2 /data/media/calibre

# ICDAR 2013, diagnostics
.venv/bin/python tools/evaluate-enrich.py --diagnostics \
  --icdar-xml /data/media/datasets/icdar-book-structure/groundtruth2013/free_groundtruth_2013.xml \
  -j 2 /data/media/datasets/icdar-book-structure/pdfs
```

The default Calibre run was captured before and after the change and compared
with `diff`. The standard output and standard error are byte-identical.

## What changed

`tools/evaluate-enrich.py`:

- New `--diagnostics` flag. Without it, every existing line is unchanged.
- Dual-tier title scoring. The existing tier stays exactly as it was, and a
  fuzzy tier (`title_fuzzy`) is added on top.
- Conditional `link | title` and `level | title` ratios.
- Per-book funnel counters.
- Zero-title book partition.
- Calibre recall decomposition (default mode only).

`src/calpdf/enrich.py` gains two fields in `stats`, `parsedDepth` and
`mappedEntries`. Both are computed after the pipeline has already produced its
output. The entries, warnings, and every other field are unchanged.
`mappedEntries` repeats the existing page-mapping calls to count parsed entries
that resolve to a physical page, because `reconcile_entries` and
`snap_entries_to_lines` did not expose that count.

Note on "always reported". The task asks for fuzzy metrics in the aggregate
"always", but also requires the default output to stay byte-identical. Those
two cannot both be true. Fuzzy metrics and every other new line are emitted
only under `--diagnostics`. The strict aggregate block is unmodified.

## Title normalization rules applied

### Shared folding (`enrich._normalize_title`)

1. Unicode `NFKD` compatibility decomposition. This turns the `fi`/`fl`
   ligatures into `fi`/`fl` and decomposes accents (`é` becomes `e` plus a
   combining accent).
2. Encode to ASCII and drop anything that does not encode. Combining accents,
   non-Latin scripts, and characters that NFKD does not decompose (`æ`, `œ`,
   `ß`) are dropped. For example `Straße` becomes `strae`, `Æsop` becomes `sop`.
3. Lowercase.
4. Replace every run of characters outside `[a-z0-9]` with one space.
   Punctuation and symbols disappear.
5. Collapse whitespace and strip.

### Prefix stripping (`enrich._strip_numbering`, on the folded text)

1. Remove a leading `chapter|part|section|appendix|unit|book` followed by
   `[0-9ivxlcdm]+` and an optional `.` or `)`.
2. Remove a leading `\d+(?:\.\d+)*` with an optional `.` or `)`.
3. Collapse whitespace.

### Existing ("strict") title tier

Despite the name used in the review, this tier is **not exact equality**. A
pair is a match when `enrich._feature_similarity` is at least `0.8`. That score
is the maximum of:

- Sørensen-Dice over character trigrams of the folded title,
- Sørensen-Dice over trigrams of the prefix-stripped title,
- Sørensen-Dice over trigrams of the compact (space-free) title,
- `0.9 * |tokens(A) ∩ tokens(B)| / max(|tokens(A)|, |tokens(B)|)` on the
  stripped title

Matching is greedy one-to-one, ordered by `(similarity, -page distance,`
`proposed index, reference index)` descending.

### Fuzzy tier (`title_fuzzy`, new)

Normalization first strips prefixes from the raw title, then folds:

1. Repeatedly remove a leading structural label plus number
   (`Chapter 1`, `Part IV`), a numeric section (`1.2.3`) or a roman numeral
   with punctuation (`I.`), case-insensitively. A bare `I` with no punctuation
   is kept. `I Am Legend` is not stripped.
2. Apply `_normalize_title`.
3. Apply `_strip_numbering`.
4. Remove any remaining leading number.

Similarity is the maximum of normalized Levenshtein similarity
(`1 - distance / max(len(A), len(B))`) and token F1
(`2 * |A ∩ B| / (|A| + |B|)`).

A pair matches at `>= 0.8`, again greedy one-to-one.

Because the existing tier is trigram/token based while the fuzzy tier is
Levenshtein/token based, the fuzzy tier is not a superset of the existing one.
It can score lower when the trigram tier is more permissive. That is a
metric-convention effect, not a parser regression.

## Bucket definitions

### Zero-title partition

Applied in order to books whose strict title F1 is `0.000` (no strict match):

- **(a)** `parsed_count > 0` and `post_conf_count == 0`: mapping or
  confidence cascade.
- **(b)** `post_conf_count >= 2 * max(reference_count, 1)` and
  `monotonic_ratio < 0.5`: false-positive ToC detection (Index, List of
  Plates) when the proposed page numbers are not monotonic.
- **(c)** `max_fuzzy_title_overlap >= 0.6`: OCR noise, prefix convention
  mismatch or title truncation.
- **(d)** everything else: low fuzzy overlap, column split or other. Includes
  the high-`monotonic_ratio` case the review describes.

`monotonic_ratio` is the fraction of adjacent proposed page numbers (in
flattened document order) that do not decrease. It is `1.0` for fewer than two
entries.

### Calibre recall decomposition

Each missed reference entry is classified in order:

- **(4)** the entry has a fuzzy-tier match. It matched structurally but
  failed the existing title tier.
- **(1)** the book had no detected ToC pages and the confidence threshold
  pruned entries (`post_conf_count > proposed_count`).
- **(3)** the book had no detected ToC pages and nothing was pruned, or a ToC
  was detected but nothing parsed.
- **(2)** a ToC was detected and parsed, but `parsedDepth < reference_depth`.
- **(3)** residual. A usable ToC was detected and its depth was not the limiting
  factor, yet the entry was still not recovered (mapping, snapping or
  reconciliation loss).

Bucket 3 covers "no usable printed ToC, or the printed ToC did not recover the
entry", not only "detection failed".

## Calibre results (70 books, default mode)

The default aggregate is unchanged from the pre-change run (`title` P 0.953,
R 0.407, F1 0.571). With `--diagnostics` the output adds these rows after the
same block:

```text
Aggregate over 70 books (8651 proposed entries, 20242 reference entries)
  metric          P       R      F1
  title       0.953   0.407   0.571
  link        0.952   0.407   0.570
  level       0.820   0.351   0.491
  complete    0.820   0.350   0.491
  title_fuzzy 0.942   0.403   0.564

Conditional metrics (ratio of end-to-end counts)
  link | title   0.999
  level | title  0.861
```

Funnel totals over the 70 books (7 books had no detected ToC pages):

| Counter | Total |
| :--- | ---: |
| detected ToC pages | 395 |
| parsed entries | 13220 |
| mapped entries | 12747 |
| reconciled records | 12184 |
| proposed entries | 8651 |
| reference entries | 20242 |

Zero-title partition (10 books):

```text
(a) mapping or confidence cascade:      0
(b) false-positive ToC detection:        0
(c) OCR noise or prefix mismatch:        1  Elementary Linear Algebra, 12th Edition - Howard Anton
(d) column split or other:              9
```

Recall decomposition (12000 missed reference entries):

```text
(1) no printed ToC, heading proposals pruned:        0
(2) printed ToC parsed shallower than reference:   3633
(3) no usable printed ToC / not recovered:         8303
(4) fuzzy match, strict title tier failed:           64
```

## ICDAR 2013 results (964 books with ground truth)

`--diagnostics` on the full PDF directory. 133 PDFs without enough outline
entries were skipped and one was unreadable. The run evaluated 964 books.

```text
Aggregate over 964 books (42956 proposed entries, 45522 reference entries)
  metric          P       R      F1
  title       0.399   0.377   0.387
  link        0.353   0.333   0.343
  level       0.325   0.307   0.316
  complete    0.287   0.271   0.279
  title_fuzzy 0.391   0.369   0.380

Conditional metrics (ratio of end-to-end counts)
  link | title   0.884
  level | title  0.815

Zero-title books: 272
  (a) mapping or confidence cascade:       0
  (b) false-positive ToC detection:         0
  (c) OCR noise or prefix mismatch:        50
  (d) column split or other:              222
```

Funnel totals over the 964 books:

| Counter | Total |
| :--- | ---: |
| detected ToC pages | 1279 |
| parsed entries | 23883 |
| mapped entries | 22615 |
| reconciled records | 42956 |
| proposed entries | 42956 |
| reference entries | 45522 |

417 books had no detected ToC pages and 547 had a parsed printed ToC. On this
corpus the min-confidence prune removed nothing (`reconciled == proposed`).
Bucket (a) is empty and the ICDAR data does not support the confidence-gate
hypothesis. Only 3 of 964 books have `monotonic_ratio < 0.5`, which leaves
bucket (b) empty as well. One reason is that heading-only proposals are
emitted in page order, which makes their monotonic ratio 1.0 by construction.
The 272 zero-title books split between (c) and (d) only.

## Reading the numbers

- The fuzzy tier scores slightly below the existing tier on both corpora
  (`0.564` vs `0.571` F1 on Calibre, `0.380` vs `0.387` on ICDAR). The existing
  tier already accepts trigram-Dice matches at 0.8, while the fuzzy tier uses
  Levenshtein similarity and token F1. The two tiers measure related but
  different conventions.
- Conditional accuracy confirms the review's read. On Calibre, when the title
  matched, the link was right 99.9% of the time and the level 86.1% of the
  time. On ICDAR the same ratios are 88.4% and 81.5%. Title recall remains the
  bottleneck.
- The Calibre recall decomposition assigns the largest single group (8303 of
  12000) to the residual bucket, where a usable printed ToC was detected but
  the entry was not recovered. The shallow-depth group is 3633 entries. Only
  64 misses had a fuzzy match.

## Tests

`tests/test_evaluate_enrich.py` gained tests covering prefix stripping,
Levenshtein and token F1 similarity, one-to-one fuzzy matching, maximum fuzzy
overlap, monotonic ratio, both bucket classifiers, the diagnostics funnel on a
book, the absence of diagnostics fields by default, and aggregate rendering.
No existing test regressed, and `make check` passes.


---

# ===== DOCUMENT 3 of 4: EXTERNAL-ANALYSIS.md =====

# calpdf External Technical Review

Prepared 2026-12-10 from the consolidated project dossier. Every recommendation respects the standing constraints: pure Python with no new dependencies, no compiled-language rewrites, no destructive outline edits, and strict adherence to `make check`.

---

## Ranked Findings

### 1. Typographic degeneracy discards intact geometric layout, driving the 213-book blind spot

**Evidence**

- On ICDAR 2013, 213 of 964 books ($22.1\%$) never detect a printed ToC and score zero. The 692 books that score at all average $0.541$ title F1, which proves detection failure is the single largest drag on corpus-wide quality.
- `read_spans` already extracts per-word bounding boxes `(size, family, bold, position)` from `pdftohtml -xml`, yet `_spans_degenerate` discards the span path completely when OCR produces noisy font sizes and a single Courier family.
- Current ToC detection (`detect_toc_pages`) scores pages by line-level entry density. On wrapped-prose ToCs where one entry spans 4 to 6 lines without leader dots, entry density falls to roughly $0.15$ to $0.25$ and fails `_toc_page_qualifies`.

**Recommendation**

Decouple **typographic validity** (font size, family, bold) from **geometric validity** (bounding-box coordinates). OCR text layers corrupt font metadata, not word positions `(x, y, w, h)`. Redesign printed-ToC detection and parsing around three geometric and sequential signals in pure Python:

1. **Right-margin monotonic number sequences:** On candidate front-matter pages, cluster right-aligned numeric tokens (Roman or Arabic within $[1, N_{\text{pages}}]$) by their right-edge coordinate $x_1$. Even when only 6 of 45 lines carry page numbers, a strictly or weakly increasing sequence (for example `1, 14, 29, 43, 58, 72`) aligned along a common right margin has near-zero false-positive rate in normal body prose.
2. **Structural anchor and ordinal-run scoring:** Combine monotonic right-margin sequences with fuzzy heading anchors (tolerant to OCR errors and spaced lettering like `C O N T E N T S`) and sequential ordinal runs (`CHAPTER I/II/III`, `1./2./3.`). Use the monotonic sequence to reject back-of-book or front-of-book Indexes, which have alphabetically ordered entries and non-monotonic, comma-separated page numbers.
3. **Layout-aware continuation and wrapped-entry grouping:** Once a ToC starts, lower the qualification bar on immediately following pages as long as the page-number sequence continues monotonically from the prior page's last number. Inside detected ToC pages, group wrapped lines into logical entries using hanging-indent geometry ($x_0$ deltas) and vertical inter-line gap clustering instead of splitting strictly on newlines. Reuse vertical gap plus horizontal centering in `text_heading_candidates` as a geometric heading signal for scanned books.

**Alternative considered**

Lowering the line-density threshold in `_toc_page_qualifies` or switching plain-text extraction to `pdftotext -layout` with whitespace heuristics.

**Trade-off**

Lowering the line-density threshold recovers only marginal wrapped-prose recall while raising false positives on lists of plates, bibliographies, and indexes. `pdftotext -layout` quantizes proportional coordinates into coarse character columns and breaks on slightly skewed OCR scans. Using span geometry adds moderate clustering logic and requires running `read_spans` over the `--pages` front-matter window even on degenerate PDFs, which adds a small cold-run extraction cost that is amortized by the existing extraction cache.

---

### 2. In-domain Calibre recall ($0.407$) is the real bottleneck, not conditional level accuracy

**Evidence**

- On the Calibre library (the corpus that governs daily use), `title` precision is $0.953$ while recall is $0.407$.
- Conditional accuracies derived directly from Section 5.3 reveal where errors actually live:
  - Calibre `link | title` $= 0.952 / 0.953 = 99.9\%$.
  - Calibre `level | title` $= 0.820 / 0.953 = 86.0\%$.
  - ICDAR 2013 `link | title` $= 0.353 / 0.399 = 88.5\%$.
  - ICDAR 2013 `level | title` $= 0.325 / 0.399 = 81.5\%$.
  - ICDAR 2013 `complete | title` $= 0.287 / 0.399 = 71.9\%$, matching the independent product $0.885 \times 0.815 = 72.1\%$.
- Because `level` requires a `title` match first, `level F1` ($0.491$ Calibre, $0.316$ ICDAR) appears weakest only because it inherits every `title` recall miss. Perfect level prediction on Calibre would cap `level F1` at $0.571$, whereas lifting recall from $0.407$ to $0.750$ at $0.90$ precision lifts `level F1` above $0.70$.

**Recommendation**

Shift immediate effort ahead of level tuning to a 47-second warm diagnostic sweep on Calibre that decomposes the missing $59.3\%$ recall into four disjoint buckets:

1. Books lacking a printed ToC where born-digital typographic headings were pruned by `--min-confidence 0.8`.
2. Books with a shallow printed ToC (1 to 2 levels) whose PDF outline includes deeper body subsections that reconciliation discarded.
3. Books where a real printed ToC failed detection.
4. Proposed entries that matched structurally but failed exact normalized title equality.

Once measured, replace the single global confidence threshold with **path-calibrated confidence**: a born-digital PDF with clean typographic hierarchy (for example a rare bold font size appearing 8 to 30 times at page or section starts with consistent numbering) should be able to pass threshold without printed-ToC corroboration, while OCR text-fallback proposals retain a stricter bar. Also permit safe additive enrichment of deeper born-digital body headings beneath matched printed-ToC chapters.

**Alternative considered**

Globally lowering `--min-confidence` (for example from $0.8$ to $0.5$), or prioritizing level heuristics first.

**Trade-off**

Globally lowering `--min-confidence` improves Calibre recall at the expense of precision regressions on noisy scanned PDFs and unvetted heading-only proposals. Maintaining separate calibration curves for born-digital typographic headings versus OCR text fallbacks adds a small tuning surface that must be validated on both corpora, but it directly unlocks daily-use recall without trading away ICDAR stability.

---

### 3. Exact-string evaluation masks true extraction quality and obscures the 57 detected-but-zero books

**Evidence**

- On ICDAR 2013, `enrich-toc` proposes $42{,}956$ entries against $45{,}522$ reference entries (nearly $1:1$ volume), yet `title` precision and recall sit at $0.399$ and $0.377$ under strict normalized equality.
- Of the 270 zero-scoring ICDAR books, 213 never detected a ToC and 57 did detect one. By page-mapping mode, the 270 zeros split into 218 `heading-only`, 49 `page-labels`, and 3 `printed-numbers`. That means at least 52 of the 57 detected-but-zero books actually resolved a non-heading-only page mapping, yet still scored **zero on `title`** (a metric that does not directly require page agreement).
- The concrete example `6AD91AD5A04A7129.pdf` proposed 137 entries against 9 reference entries with zero matches and `heading-only` mapping, a $15\times$ over-proposal characteristic of either a false-positive ToC page (such as an Index) or unchecked OCR heading noise.

**Recommendation**

Upgrade `tools/evaluate-enrich.py` to separate extraction errors from matching artifacts and page-mapping cascades:

1. **Add dual-tier scoring alongside existing strict metrics:** Keep exact normalized `title` F1 for historical comparability, and add fuzzy title matching (normalized Levenshtein similarity $\ge 0.80$ or token F1 $\ge 0.80$ after optional leading chapter/number stripping, aligned with the ICDAR Book Structure Extraction benchmark). Report **conditional** `link | title` and `level | title` alongside end-to-end F1.
2. **Add a cheap 4-bucket diagnostic for zero-scoring detected books:** Emit per book `(detected_toc_pages, parsed_count, post_map_count, post_conf_count, max_fuzzy_title_overlap, monotonic_ratio)`. Without opening a single PDF manually, this partitions the 57 books:
   - `parsed_count > 0` and `post_conf_count == 0` isolates a mapping or confidence-gate cascade (entries parsed from a real ToC, then dropped when mapping or snapping failed to lift confidence to $0.8$).
   - `post_conf_count >> ref_count` and low `monotonic_ratio` isolates false-positive ToC detection on Indexes or Lists of Plates.
   - `max_fuzzy_title_overlap >= 0.6` with exact score $0$ isolates OCR character noise, wrapped-title truncation, or prefix-convention mismatch between printed ToC and ground truth.
   - Low fuzzy overlap with high `monotonic_ratio` isolates broken title/page column splitting.
3. **Add a small outline-less Calibre gold set:** Existing Calibre outlines self-select for publisher-generated PDFs and do not test the target population (books that lack outlines). Hand-verify 20 to 30 outline-less Calibre books once as a permanent regression anchor.

**Alternative considered**

Replacing exact title matching outright with fuzzy matching, or manually inspecting the 57 failing PDFs one by one.

**Trade-off**

Replacing exact match breaks continuity with past runs ($0.207 \to 0.491$ and $0.387$) and can hide systematic title truncation if the fuzzy threshold is loose. Dual reporting with stage-funnel counts adds minor complexity to `evaluate-enrich.py` and makes reports slightly wider, but it eliminates guesswork when prioritizing pipeline fixes.

---

### 4. Local level heuristics hit an $81\%$ to $86\%$ conditional ceiling that requires global structural signatures

**Evidence**

- Conditional level accuracy is $86.0\%$ on Calibre and $81.5\%$ on ICDAR 2013.
- Current level assignment relies on local per-entry signals (indentation, numbering prefixes, heading tiers) followed by orphan reattachment.

**Recommendation**

Sequence this work **after** Findings 1 through 3 so level improvements compound on higher recall. Replace local per-line level heuristics with a two-pass global hierarchy model:

1. **Document-wide signature clustering:** Compute a discrete signature per ToC entry: `(keyword_class, numbering_schema, case_style, x_indent_band, font_tier)`, where `keyword_class` captures `PART | BOOK | CHAPTER | SECTION | APPENDIX | FRONT_BACK | NONE`, `numbering_schema` captures `ROMAN | ARABIC | DOTTED_2 | DOTTED_3 | ALPHA | NONE`, and `x_indent_band` comes from 1D gap clustering over span $x_0$ values across the full ToC rather than `pdftotext` space counts.
2. **Global precedence and tree invariants:** Map each signature class to a consistent depth across the entire book using structural precedence (`PART > CHAPTER > DOTTED_2 > DOTTED_3`) and observed parent-child transitions. Then enforce two hard tree-validity invariants: disallow downward jumps greater than $1$ ($L_1 \to L_3$ without an intervening $L_2$), and anchor recognized front/back-matter sentinels (`Preface`, `Introduction`, `Appendix`, `Bibliography`, `Index`) at top chapter level so they never nest under the final subsection of the last chapter.

**Alternative considered**

Training a lightweight supervised classifier over ICDAR and Calibre outline depths.

**Trade-off**

A trained classifier either introduces dependencies (violating project policy) or requires custom feature engineering that risks overfitting to 19th-century Internet Archive formatting. Global signature inference is deterministic, interpretable, and zero-dependency. Expect a realistic ceiling near $90\%$ to $93\%$ conditional level accuracy because publisher and human-annotator conventions genuinely disagree on flat versus nested front-matter.

---

### 5. `link-refs` should keep precision-first, but decouple section and figure resolution from page confirmation

**Evidence**

- `linkrefs.py` (1,205 lines) adopts a precision-first policy, dropping ambiguous references by reason, and uses `enrich-toc` page mapping alongside label, heading, caption indexes, and page confirmation.
- Unlike `enrich-toc` (where a user inspects dozens of outline entries before applying), `link-refs` writes hundreds of annotations distributed throughout a book where false positives go unnoticed until a reader hits a wrong jump.

**Recommendation**

1. **Preserve precision-first as a non-negotiable default**, and export a structured drop-reason histogram in `--format json` so future recall work targets the highest-yield safe drop categories.
2. **Split resolution strategy by reference kind:**
   - **Page references (`p. 42`, `pp. 12-15`):** Require `enrich-toc` page mapping plus page confirmation (valid range, non-self-referential, corroborated margin number when available), because bare numbers carry high ambiguity.
   - **Section, figure, table, and equation references (`Section 3.2`, `Fig. 4.1`, `Table 2`):** Do **not** gate these on printed-page mapping or page confirmation. When the heading or caption is located directly on physical page $P$, the physical destination is already known. Verify targets instead using (a) **caption-anchor syntax** (label begins a line or block followed by `:`, `.`, or a wide gap, distinguishing actual captions from inline prose mentions like `"as shown in Fig. 4.1"`), (b) **physical-page monotonicity** (`Fig. 4.1` precedes `Fig. 4.2`), and (c) **chapter-scope disambiguation** for books that reset numbering per chapter (resolving unqualified `"Figure 1"` using the enclosing chapter's physical page span from the existing outline or `enrich-toc`).
3. **Harden PDF annotation geometry and idempotency before library use:** Verify coordinate conversion from `pdftohtml -xml` (top-left scaled space) to PDF user space (bottom-left points) across non-zero `/CropBox` origins and `/Rotate` ($90/180/270$). Prefer `/XYZ` destinations using the target heading or caption `y`-coordinate so clicks land on the figure rather than the top of the page. Skip any candidate whose `/Rect` overlaps an existing `/Link` annotation so `link-refs` is strictly idempotent and never breaks existing LaTeX or publisher hyperlinks.

**Alternative considered**

Applying uniform page confirmation to every reference kind, or loosening ambiguity checks to raise raw link counts.

**Trade-off**

Requiring page confirmation on section and figure references needlessly drops valid links in every book whose printed page mapping is incomplete or heading-only. Loosening ambiguity guards inflates recall with silent wrong-page jumps that undermine user trust. Direct physical-target verification with caption-anchor syntax recovers the bulk of safe recall while preserving high precision, at the cost of testing a tighter caption-versus-mention filter across varied layouts.

---

### 6. `enrich.py` (2,631 lines) is creating active duplication with `linkrefs.py`, calling for a sequenced shared-core split

**Evidence**

- `enrich.py` spans 2,631 lines with 1,232 lines of tests (`test_enrich.py`).
- `linkrefs.py` (1,205 lines) already contains its own "span-based line reconstruction, normalization helpers, roman and key parsing" while also consuming `enrich-toc` page mapping.
- 18 changed or untracked paths currently sit uncommitted in the working tree.

**Recommendation**

Do **not** refactor before running the cheap diagnostic passes in Findings 2 and 3, to avoid adding churn while hypotheses remain untested. Once diagnostics and the initial `link-refs` baseline settle (and optionally after an owner-approved commit checkpoint), extract a clean two-layer architecture without over-fragmenting:

1. **Shared document layer** (used by `enrich`, `linkrefs`, and `audit`):
   - `document.py`: poppler extraction (`pdftotext`, `pdftohtml -xml`), extraction cache, `Span` and `Line` geometric reconstruction, poppler-to-PDF coordinate conversion, degeneracy classifier.
   - `textnorm.py`: Unicode/OCR normalization, Roman numeral and section-key parsing, token/trigram similarity helpers.
   - `pagemap.py`: `/PageLabels`, margin-number segment inference, offset mapping, bidirectional lookup.
   - `headings.py`: typographic, geometric, and text-fallback heading detection.
2. **ToC pipeline package (`src/calpdf/enrich/`)**:
   - `detect.py`: printed ToC detection, continuation, and non-ToC rejection.
   - `parse.py`: single-line and wrapped-prose entry parsing plus global level inference.
   - `reconcile.py`: matching, snapping, confidence calibration, and non-destructive outline merge (`--only-missing`).
   - `__init__.py`: re-exports the existing public surface so callers and tests remain stable.

As part of extracting `document.py`, upgrade the extraction cache key from `(path, size, mtime)` to `(file_size, head_tail_sha256, poppler_version, cache_schema)` using the first and last 64 KiB of the PDF. The current stat-based key is not genuinely content-addressed and can silently stale on coarse mtimes or miss when files are moved or restored from archive.

**Alternative considered**

Keeping `enrich.py` monolithic until all accuracy work completes, or refactoring immediately before running diagnostics.

**Trade-off**

Keeping the monolith guarantees ongoing drift between `enrich.py` and `linkrefs.py` on span-line geometry, Roman parsing, and normalization, and slows A/B experiments on wrapped-prose ToC detection. Refactoring immediately delays high-leverage diagnostic findings while expanding an already large uncommitted diff. Extracting the shared core right after Findings 2 and 3 align both pipelines on one geometry and normalization layer exactly when layout-aware ToC work begins.

---

## Suggested Execution Sequence

1. **Instrument first (Findings 2 & 3):** Add dual fuzzy/strict reporting, conditional `link | title` and `level | title`, the Calibre 4-bucket recall decomposition, and the ICDAR 57-book zero-score diagnostic to `tools/evaluate-enrich.py`. Run on warm cache (47 s Calibre, fast subset on ICDAR).
2. **Capture daily-use wins (Finding 2):** Calibrate born-digital typographic heading confidence and additive sub-heading merging based on the Calibre recall breakdown.
3. **Stabilize `link-refs` (Finding 5):** Verify direct caption/heading resolution without printed-page gating, test `/CropBox`/`/Rotate`/existing-link idempotency, and audit a 50-link precision sample.
4. **Extract shared core (Finding 6):** Deduplicate `document.py`, `textnorm.py`, `pagemap.py`, and `headings.py` between `enrich` and `linkrefs`, and harden the cache key.
5. **Close the 213-book blind spot (Finding 1):** Build geometric right-margin monotonic ToC detection and wrapped-prose entry grouping on top of `document.py`.
6. **Refine hierarchy (Finding 4):** Introduce global signature clustering and tree-validity invariants once recall and detection gains stabilize.

---

## Information Missing from This Dossier

The following concrete facts were absent from the dossier and would sharpen prioritization and thresholds if supplied:

1. **Calibre evaluation corpus demographics:** Total book count, total reference outline entries, fraction of books that physically contain a printed ToC versus none, born-digital versus scanned split, and outline depth distribution. Without this, the $0.407$ recall ceiling cannot be partitioned cleanly.
2. **Confidence scoring mechanics and PR curve:** How entry confidence is computed for printed-ToC entries, snapped entries, and heading-only entries, plus precision/recall across `--min-confidence` values ($0.5, 0.6, 0.7, 0.8, 0.9$).
3. **Stage-by-stage attrition funnel:** Per-stage survival counts across both corpora (ToC pages detected, raw entries parsed, entries mapped, entries snapped, entries surviving `--min-confidence`).
4. **Exact evaluator normalization rules:** Whether `evaluate-enrich.py` strips leading chapter/section prefixes (`Chapter 1`, `1.2`, `I.`), ligatures, or punctuation before testing title equality. This determines how much of the ICDAR exact-match gap is metric convention versus parser error.
5. **Small sampled error table for the 57 detected-but-zero ICDAR books and Calibre misses:** Even 10 rows listing `(book_id, ref_count, proposed_count, detected_pages, sample_gt_title, sample_proposed_title)` would immediately separate false-positive detections from mapping or string-normalization failures.
6. **`link-refs` geometry, multi-line span, and existing-link behavior:** Whether `linkrefs.py` handles `/CropBox` offsets, `/Rotate` transforms, line-wrapped references (such as `"Section\n3.2"`), and pre-existing `/Link` annotations without duplication.
7. **Snapping trigger and non-destructive merge invariants:** The exact condition that classifies a page mapping as "untrustworthy" for the $\pm 10$-page snap window, and the exact invariant enforcing that `apply-toc` and `--only-missing` can never replicate the book 96 pruning regression.
8. **Target operating mode for daily Calibre use:** Whether `enrich-toc` and `link-refs` are designed for unattended batch application (requiring precision $\ge 0.95$) or human-in-the-loop review before applying (where $0.85$ precision at $0.75$ recall delivers higher utility).


---

# ===== DOCUMENT 4 of 4: ROUND2-REQUEST.md =====

# Round 2 request

This package contains four documents.

1. The updated project dossier.
2. The evaluation diagnostics produced since round 1.
3. Your round-1 analysis.
4. This request.

The diagnostics are new evidence, so revise your conclusions rather than
restating them.

## What changed since round 1

- **Harness diagnostics landed** (document 2). Key results:
  - Conditional accuracy confirms your read on recall. `link | title` is 0.999
    on Calibre and 0.884 on ICDAR, and `level | title` is 0.861 and 0.815.
  - The Calibre recall decomposition of 12,000 missed reference entries assigns
    3,633 to a printed ToC parsed shallower than the reference outline, 8,303 to
    books with no usable printed ToC, and 64 to fuzzy-only matches. Confidence
    pruning accounts for zero.
  - The ICDAR zero-score partition (272 books) puts 50 in bucket (c), meaning
    fuzzy title overlap at or above 0.6, and 222 in bucket (d), meaning low
    overlap. Buckets (a) and (b) are empty because `--min-confidence` pruned
    nothing on this corpus and heading-only proposals are monotonic by
    construction.
- **`link-refs` is complete and verified.** Sampled precision was 1.0 over 536
  links on 12 books, and an independent spot check confirmed all 32 links of one
  book. Pages with `/Rotate` are not transformed yet.
- **Operating mode is decided.** The tools run unattended in batch, so
  precision must stay at or above 0.95 and recall is optimized subject to that.
  Drop recommendations that trade precision for recall.

## Corrections to round-1 premises

- The existing title tier is **not exact string equality**. It is trigram and
  token similarity at a 0.8 threshold (details in the dossier, section 5.1).
  Finding 3 rested partly on the opposite assumption. Reassess what the
  dual-tier comparison adds and whether the "exact-match masks quality" argument
  still holds.
- Empty buckets are absence of support, not disproof. The confidence-cascade and
  false-positive-detection hypotheses still deserve a cheap counter if they
  could fire on a different corpus.

## Round-2 asks, in priority order

1. Against the diagnostics, which of Findings 1 to 6 survive unchanged, which
   change, and which would you drop?
2. The 222 bucket-(d) ICDAR books have low fuzzy title overlap. What is the most
   likely cause, and what cheap extra counter would separate false-positive ToC
   detection from wrong page mapping from column-split parsing?
3. In-domain recall splits into shallow parsed depth (3,633) and no usable
   printed ToC (8,303). Under the precision-first constraint, which should be
   attacked first, and with what concrete method?
4. For `link-refs`, the known gaps are `/Rotate` handling and any resolution
   path that still requires printed-page confirmation for section or figure
   references. What is the minimal change set that raises recall without losing
   the measured precision?
5. What evidence is still missing that we could gather cheaply before a third
   round?

## Output shape

Same as round 1, a ranked list of findings with evidence, recommendation,
alternative and trade-off. Include only findings that changed or are new, and
explicitly list what you would drop from round 1.

