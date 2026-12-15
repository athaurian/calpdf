# calpdf ToC core - consolidated code knowledge for independent review

Written 2026-12-11 on optiplex by the implementing agent. This document condenses
everything learned while building and iterating on the table-of-contents core of
`calpdf`, the parts of the codebase that are complex enough to deserve careful
review. It is meant to be passed alone to a larger model, so it restates the
essentials instead of referring elsewhere.

How to use it. The codebase is the authority. Where this document states a
threshold or a formula, it was read from the code at the time of writing, but
constants get tuned. Treat descriptions of intent and invariants as stable, and
exact numbers as current values.

## What to produce

Write the full analysis as a Markdown document, not as a chat reply. It will be
saved as `EXTERNAL-CODE-ANALYSIS.md` and pasted back to the implementing agent,
which will act on it mechanically. Use this shape:

1. A short verdict on the overall architecture and where the risk concentrates.
2. One section per question group (A to J), answering each numbered question you
   have an opinion on and quoting the question number.
3. For every recommendation, the evidence from this document, the alternative
   considered, and the trade-off.
4. A list of questions you could not judge without more code, naming the exact
   file or function you would need to see.
5. An explicit drop list, anything you believe should be removed or simplified
   rather than improved.

Do not restate the architecture back. Depth over breadth where they conflict.

## 1. System overview

`calpdf` is a Python CLI (Typer, pikepdf, poppler command-line tools) for PDF
book work. The ToC core consists of:

- `enrich-toc` - propose a table of contents for a book (title, target page,
  depth per entry), from the printed ToC pages and from typographic headings.
- `link-refs` - turn textual cross-references ("see page 42", "Section 3.2",
  "Fig. 4.1") into internal clickable link annotations.
- `tools/evaluate-enrich.py` - the evaluation harness that scores `enrich-toc`
  against reference ToCs, and the diagnostics used to guide the iterations.
- `apply-toc` / `export-toc` / `audit-toc` - support commands around ToC I/O.

Design constraints that shaped everything:

- Pure Python with poppler subprocesses, no new dependencies, no compiled
  rewrites. Performance comes from an extraction cache and book-level
  parallelism.
- Precision first. The tools run unattended in batch, so a wrong entry or a
  wrong link is worse than a missing one.
- The working tree is uncommitted by the owner's choice. There is no commit to
  diff against, so the code itself is the state.

## 2. Module map (after the shared-core refactor)

Package `src/calpdf/`:

| Module | Responsibility |
| :--- | :--- |
| `enrich.py` | the enrich-toc pipeline: extraction, detection, parsing, mapping, matching, reconciliation, recovery, subtree induction, cache |
| `linkrefs.py` | link-refs: reference detection, resolution, annotation writing |
| `hierarchy.py` | global level model: entry signatures, precedence, tree invariants |
| `document.py` | shared: span and bbox XML parsing, `Span`/`Line` reconstruction, degeneracy classifier, page geometry and rotation |
| `textnorm.py` | shared: title folding, roman and page parsing, token/trigram/Levenshtein similarity |
| `headings.py` | shared: typographic and text-fallback heading detection |
| `pagemap.py` | shared: `/PageLabels`, margin-number segments, offset mapping, label index |
| `toc.py` | outline read/write, apply-toc |
| `audit.py` | audit-toc coverage metrics |
| `common.py` | `AppError`, `run_ordered`, helpers |
| `tools/evaluate-enrich.py` | evaluation harness with diagnostics |

The split follows responsibility, not layers.
`enrich.py` remains the orchestration module and re-exports every moved name,
so its public surface did not change when the core was extracted.

## 3. Data model

The core types, all plain dataclasses:

- `Span` (document.py) - one word from the text layer: text, size, family,
  bold flag, and a position `(left, top, width, height)` plus page height.
- `Line` (document.py) - merged spans forming one visual text line, with
  `left` and `right` edges used by the geometric detection.
- `TocEntry` (enrich.py) - one parsed printed-ToC entry. It carries the title,
  the printed page token (with an optional range end), and the assigned level
  with its indent and source.
- `Heading` (enrich.py) - a body heading candidate: title, page, level, size,
  bold, top, page height.
- `PageSegment` (enrich.py) - an inferred printed-page numbering segment, used
  by page mapping.
- `EntrySignals` and `Signature` (hierarchy.py) - the per-entry evidence and the
  discrete signature used by the global level model.
- `Reference` and `Link` (linkrefs.py) - a detected textual reference and a
  resolved annotation candidate.

## 4. The enrich-toc pipeline

Stages run in this order. Each stage notes its invariants and the traps that
have bitten during development.

### 4.1 Extraction and cache

Two artifacts per PDF come from poppler:

- plain page text via `pdftotext`
- word spans via `pdftohtml -xml`, or word boxes via `pdftotext -bbox` for the
  geometric path (see 4.3)

The extraction cache is content-addressed. The key hashes the file size, the
SHA-256 of the first and last 64 KiB of the PDF, the poppler version and a cache
schema number. Path and mtime deliberately do not enter the key, so moved or
restored files still hit. `_load_cache` validates the stored digest, schema and
kind before use. Cache location comes from `CALPDF_CACHE_DIR`, defaulting to
XDG. The warm production cache sits at
`/data/media/datasets/icdar-book-structure/cache` and survives reboots.

One trap. The poppler version is part of the key for a reason. Span XML output
changed between poppler releases, and a stale entry from another version can
silently alter detection.

### 4.2 Printed-ToC detection (born-digital path)

`detect_toc_pages` scans the front-matter window (the `--pages` option) and
scores each page from line-level evidence: lines that look like
`Title .... 42`, leader dots, standalone page numbers, structural labels such
as CONTENTS, and title-like prose. `score_toc_page` aggregates this and
`_toc_page_qualifies` applies the threshold.

Multi-page ToCs are handled by continuation logic, and a running-header guard
keeps repeated headers from inflating scores. Noise filters reject dotted
index-like lines and non-ToC lists when the header names them (the guard knows
Illustrations, Plates, Figures, Tables, Maps, Diagrams, Index, Errata).

Invariant: detection must never regress the born-digital path. The geometric
path below is gated on degenerate spans, so detection changes for scanned books
cannot alter born-digital behavior.

### 4.3 Geometric detection (scanned path)

The OCR text layer carries meaningless font metadata (sizes from 5 to 75,
single family, no bold), so typography cannot be trusted. Word positions can.
`_spans_degenerate` classifies a document as degenerate when spans are absent,
or when many distinct sizes, a single family, no bold and a high size-to-span
ratio co-occur. On degenerate documents only, detection switches to geometry
over the cached bbox/span data:

1. Right-margin number clustering. Right-aligned numeric tokens (roman or
   arabic, within the page count) are clustered by right edge. A strictly or
   weakly increasing sequence along one right margin is strong ToC evidence.
2. Fuzzy `Contents` anchors (OCR-tolerant, including spaced lettering like
   `C O N T E N T S`) and sequential ordinal runs (`CHAPTER I/II/III`, `1./2.`).
3. The non-ToC list guard, because Lists of Plates and Tables are
   geometrically identical to a ToC.
4. Wrapped-entry grouping by hanging-indent x0 deltas and vertical gap
   clustering, with continuation across consecutive pages while the page
   numbers keep increasing.

Why this shape: on the ICDAR 2013 corpus this path took detection from 417
undetected books down to 317, recovered 120 books, and introduced zero
non-ToC-list false positives. A funnel note: `pdftohtml -xml` drops the hidden
OCR layer entirely on this corpus, which is why the geometric path reads
`pdftotext -bbox` output instead, cached as its own artifact kind.

### 4.4 Printed-ToC parsing

`parse_toc_entries` splits each ToC line into title and page token. Page tokens
can be arabic, roman, letters, or ranges (`1-33`, `iv-viii`, parsed only on the
scanned path with guards: mixed kinds, descending ranges, year ranges such as
1914-1918, and merged two-column lines are rejected). Levels come from
indentation and numbering prefixes, with `_assign_levels` normalizing
inconsistent indentation.

The notorious trap is two-column ToCs where a line merges the title of one
entry with the page number of another. `_merged_column_line` and
`_merged_column_page` reject those, and range parsing is disabled on pages with
ambiguous column layout.

### 4.5 Page mapping

Printed page numbers (`iv`, `A-5`, `312`) must become physical page indices.
`map_printed_page` tries, in order:

1. `/PageLabels` from the PDF, read by `page_label_map`.
2. Inferred segments from page-number tokens observed in margins
   (`infer_segments`), which handle offset front matter.
3. A plain offset.

`_page_value` normalizes arabic, roman and letter tokens. The result records
which source was used, and the harness exposes it per book as
`mapping page-labels | printed-numbers | heading-only`.

Trap: page labels can be absent, wrong or partial, and a wrong mapping is worse
than none because it poisons every downstream match. The link-refs resolver
therefore requires target-page confirmation whenever the mapping came from
inferred segments.

### 4.6 Heading detection

Two paths, selected by the degeneracy gate:

- Typographic (`headings.py`): cluster spans by size and boldness, drop
  body-size text, merge repeated running margins, assign levels by tier.
- Text fallback: line-level signals for degenerate documents - CHAPTER, PART,
  SECTION labels, numbered prefixes, short standalone all-caps lines - while
  excluding running margins (page numbers ignored), dotted ToC lines and bare
  page numbers. Up to two following all-caps lines are joined.

The gate itself is a small heuristic over the span list:

```python
def _spans_degenerate(spans: list[Span]) -> bool:
    if not spans:
        return True
    first_page = min(span.page for span in spans)
    bold_pages = {span.page for span in spans if span.bold and span.page != first_page}
    if len(bold_pages) >= _BOLD_SPREAD_PAGES:
        return False
    sizes = Counter(round(span.size, 1) for span in spans if span.size > 0)
    total = sum(sizes.values())
    if total == 0:
        return True
    top3 = sum(count for _, count in sizes.most_common(3)) / total
    lines: dict[tuple[int, int], list[Span]] = {}
    for span in spans:
        lines.setdefault((span.page, round(span.top / 2)), []).append(span)
    multi = 0
    jittery = 0
    for group in lines.values():
        if len(group) < 3:
            continue
        multi += 1
        values = [span.size for span in group if span.size > 0]
        if values and max(values) - min(values) > _SIZE_JITTER_POINTS:
            jittery += 1
    jitter = jittery / multi if multi else 0.0
    return jitter >= _SIZE_JITTER_FRACTION and top3 <= _TOP3_SIZE_CONCENTRATION
```

### 4.7 Matching and snapping

Printed-ToC entries are matched to headings with `title_similarity`, built on
`_feature_similarity`, the maximum of trigram Dice scores over the folded,
prefix-stripped and compact title forms plus a token-overlap term. Folding is
NFKD to ASCII, lowercase, punctuation to space. Prefix stripping removes
`Chapter 1`-style labels and decimal numbering. A pair matches at 0.8. The similarity is the maximum of the component scores:

```python
def _feature_similarity(left: _TitleFeatures, right: _TitleFeatures) -> float:
    if not left.normalized or not right.normalized:
        return 0.0
    best = _dice(left.normalized_trigrams, right.normalized_trigrams)
    if left.stripped and right.stripped:
        best = max(best, _dice(left.stripped_trigrams, right.stripped_trigrams))
    if left.compact and right.compact:
        best = max(best, _dice(left.compact_trigrams, right.compact_trigrams))
    if len(left.tokens) >= 3 and len(right.tokens) >= 3:
        overlap = len(left.tokens & right.tokens) / max(
            len(left.tokens), len(right.tokens)
        )
        best = max(best, overlap)
    return round(best, 4)
```

When an entry's page mapping is untrustworthy, `snap_entries_to_lines` searches
a window of about ten pages around both candidate mappings, scores line blocks
by weighted token containment, and snaps to the best page. Entries below a score
floor are dropped.

One trap. The title tier is fuzzy, not exact. Comparisons across iterations
must keep that in mind, and a second Levenshtein-based tier scores slightly
lower because it measures a different convention (it is a diagnostic, not the
yardstick).

### 4.8 Confidence and pruning

Confidence depends on the path:

- Reconcile path (born-digital books with a parsed ToC):
  `0.6 * title + 0.3 * page + 0.1 * level`, capped at 0.5 when the printed page
  did not map.
- Snap path: `0.8 + 0.2 * score * page_score`.
- Heading paths: `0.8 + 0.2 * score`.

`--min-confidence` (default 0.8) prunes records, with a depth clamp applied
first. The reconcile path computes confidence per candidate heading:

```python
confidence = 0.6 * similarity + 0.3 * page_score + 0.1 * level_score
if physical is None:
    confidence = min(confidence, 0.5)
```

Consequence worth knowing: on the ICDAR corpus no book runs the reconcile
path, where the floor is 0.8 by formula, so the gate cannot prune anything
there. On Calibre it drops roughly 29 percent of reconciled records. The gate is
therefore corpus-dependent through the pipeline mix, not through entry quality.

### 4.9 Reconciliation and recovery

Reconciliation merges printed-ToC records with heading records, deduplicates,
attaches orphans, clamps depth and applies the confidence gate.

Recall recovery (`recover_dropped_entries`) runs after reconciliation on the
reconcile path and rescues records the gate would drop, but only with three
locks:

1. Target-page evidence - direct mapping, or unique monotonic interpolation
   between verbatim-confirmed sibling anchors with a consistent offset.
2. Verbatim title confirmation on the target page (at least two significant
   tokens, containment at or above 0.8, or an exact heading-line match).
3. No duplicate of a kept entry on the same page.

Recovered records carry `evidence.recovery` with origin and reason, and adopt a
level from their parsed context or the deeper bracket anchor. Additional guards
reject merged multi-column rows, caption and environment labels, and metadata
lines.

Measured effect on Calibre: 546 recovered entries at 0.965 title precision,
recall 0.407 to 0.433, at flat precision.

### 4.10 Subtree induction

On born-digital books with a verified printed-ToC skeleton, chapters open
intervals `[P_k, P_{k+1})` and deep numbered sub-headings inside an interval are
accepted only when all three locks hold:

1. One document-wide sub-heading font tier strictly between body and parent
   tiers, recurring in at least three chapters.
2. A `k.m` or `k.m.j` number anchored to the parent, monotonic within the
   interval.
3. No caption or environment label (Figure, Table, Theorem, Exercise and the
   like).

Accepted headings attach as children, respect `--max-depth`, and are globally
deduplicated. Measured effect: 18 entries on Calibre, all correct. The locks are
strict, so the method is safe but the payoff is small.

### 4.11 Global hierarchy

`hierarchy.py` builds a document-wide model over ToC entries:

- Signature per entry, a tuple of keyword class (PART, BOOK, CHAPTER, SECTION,
  APPENDIX, FRONT_BACK, NONE), numbering schema (ROMAN, ARABIC, DOTTED_2,
  DOTTED_3, ALPHA, NONE), case style, x-indent band (1D gap clustering over
  span x0) and font tier.
- Structural precedence `Part > Book > Chapter/Appendix > Section` and dotted
  numbering depths, refined by observed parent-child transitions.
- A per-class depth map that only overrides a class on a strong local
  majority. Two invariants then apply. No downward level jump exceeds one, and
  front/back-matter sentinels (Preface, Introduction, Appendix, Bibliography,
  Index) are anchored at top chapter level.
- Without a skeleton, the old per-entry levels remain.

Measured effect: level F1 0.496 to 0.498 on Calibre and 0.345 to 0.347 on
ICDAR. Structural overrides that scored below baseline were rejected and are
not in the code.

### 4.12 Options semantics

- `--only-missing` keeps the existing outline and adds only uncovered entries,
  with `--merge-tolerance` pages of slack. It must never remove existing
  entries. A pruning bug once removed 13 entries from a book and the applied
  ToCs had to be restored from backup.
- `--headings-only` skips printed-ToC parsing entirely.
- `--max-depth` caps nesting (default 3).
- `--min-confidence` drops low-confidence entries (default 0.8).
- `--pages` sets the front-matter scan window.

## 5. link-refs

`linkrefs.py` detects reference mentions in page text and turns them into
internal `/Link` annotations.

Detection kinds:

- Page references - `page 42`, `p. 42`, `pp. 12-15`, roman forms.
- Section references - `chapter 3`, `section 2.1`, `§ 2.1`.
- Figure, plate, table and equation references - `fig. 7`, `plate IV`,
  `table 2`.

Resolution, precision first:

Page numbers map through the same page mapping as enrich-toc. When the
  mapping came from inferred segments, the target page must confirm the
  reference. The confirmation rule is asymmetric by design:

```python
def _page_confirms(target, token, source, context) -> bool:
    if not 1 <= target <= context.total_pages:
        return False
    if source == "page-labels":
        return True
    text = context.page_texts[target - 1] if target - 1 < len(context.page_texts) else ""
    tokens = _page_number_tokens(text, context.total_pages)
    value = _page_value(token)
    if value is None:
        return False
    kind = "roman" if _is_roman(token) else "arabic"
    return any(token_kind == kind and number == value for token_kind, number in tokens)
```
- Section references resolve against the outline first, then detected
  headings, and the heading title must appear on the target page. A
  number-assisted path accepts the number at a line start plus one title token
  within two lines.
- Figure references link only when exactly one caption line matches, or when a
  verified chapter partition leaves exactly one match in the source page's
  chapter interval.

Geometry: annotation rectangles are converted from the upright visual space of
the text extractor into PDF user space, honoring `/CropBox` and inherited
`/Rotate` (0, 90, 180, 270, with malformed rotations skipped). Destinations are
`/XYZ` at the visible top of the target page.

Idempotency is enforced. A candidate whose rectangle already overlaps an
existing `/Link` annotation is skipped, so publisher or LaTeX links are never
duplicated.

Output is a JSON report with detected and resolved counts, drops by reason, and
the link list. Writing happens only with `--output`, `--in-place` (with `.bak`)
or not at all with `--dry-run`.

Measured on books: sampled precision 1.0 over the first 536 links on 12 Calibre
books, and 0.979 after the `/PageLabels` verification pass. Measured on arXiv:
classified precision 0.988 over a 100-paper sample, with filtered precision
0.901 and recall 0.191 against all supported-kind ground truth.

## 6. Evaluation harness

`tools/evaluate-enrich.py` runs enrich-toc over a set of PDFs and scores the
output against a reference ToC - the PDF's existing outline, or with
`--icdar-xml` the ICDAR ground truth matched by bookid.

Metrics, one-to-one greedy matching: `title` (matched titles), `link` (title and
target page), `level` (title and depth), `complete` (all three). The aggregate
also reports conditional ratios `link | title` and `level | title`, which matter
because level F1 inherits every title miss.

`--diagnostics` adds per-book funnel counters from detected pages through
proposed entries, the zero-title partition by bucket, and the Calibre recall
decomposition. Default output is byte-identical with or without the flag
being off, which is enforced by diff in every validation run.

Corpora:

- Calibre library, 70 evaluated books, 20,242 reference entries.
- ICDAR 2009 subset, 100 scanned books.
- ICDAR 2013 full set, 967 annotated books, 965 PDFs retrieved, 964 evaluated,
  45,522 reference entries, research use only under `/data`.

## 7. Current measured state

| Setup | title F1 | level F1 | Notes |
| :--- | ---: | ---: | :--- |
| Calibre library | 0.602 | 0.503 | P 0.953, R 0.440 |
| ICDAR 2013 full set | 0.429 | 0.353 | P 0.483, R 0.385 |

For `link-refs`, the book audit precision is 0.979, and on a 100-paper sample of the arXiv benchmark (author-written hyperref links as ground truth) the classified precision is 0.988 with figure 0.978 and table 0.979, after rejecting bibliography and citation contexts and forbidding truncated-number resolution. Page references on arXiv are the weak kind (bare `\pageref` numbers) and equation references are not detected at all, which are scope limits rather than bugs. The full per-kind breakdown is in `tools/evaluate-links.py` output.

## 8. Hard invariants

A change must not break these:

1. Born-digital behavior is unchanged by scanned-path work (gated by the
   degeneracy classifier).
2. `--only-missing` and `apply-toc` never remove existing entries.
3. Precision comes before recall. Calibre precision must stay at or above 0.95.
4. Default harness output stays byte-identical when diagnostics are off.
5. Existing `/Link` annotations are never duplicated or overwritten by
   link-refs.
6. The extraction cache key remains content-based. Moved files must hit.
7. `make check` passes.

## 9. Known failure modes with evidence

- 215 of 272 zero-score ICDAR books never detect a printed ToC. Wrapped-prose
  ToCs without leader dots score below the line-density threshold. The
  geometric path recovered 120 books of 417, leaving 317 undetected.
- 31 detected ICDAR books are non-ToC lists or non-monotonic parses. The guard
  catches header-named lists, but a monotonic List of Plates with a generic
  header could still slip through.
- The confidence gate behaves differently per corpus by pipeline mix (see
  4.8), which makes cross-corpus confidence comparisons misleading.
- Non-Latin titles fold to nothing in `_normalize_title`, so such books can
  never match. None appeared in the ICDAR zero sample, but the mechanism is
  real.
- `link-refs` has no large-scale recall measurement yet, and captured figure
  references are per-chapter by nature, which the chapter-scoped path only
  partly addresses.

## 10. Specific architectural questions

Answer any subset. The group letters are for reference in your reply. Questions
you cannot judge from this document belong in your "needs more code" list,
naming the file or function you would need.

### A. Printed-ToC detection (line-based path)

**A1.** Qualification uses one global cutoff over a weighted page score. Would a
two-signal rule, for example at least one leader-dot line and at least three
standalone page numbers, generalize better than a weighted sum? State what you
would test first.

**A2.** Continuation extends a ToC across consecutive pages. What invariant
should stop it at the first page that is not a ToC, given that indexes can have
similar entry density?

**A3.** The running-header guard removes repeated margins. Could it also remove
a legitimate repeated ToC header such as CONTENTS on every ToC page, and how
would you distinguish the two?

**A4.** The front-matter window is fixed by `--pages`. Books whose ToC sits
deeper fail silently. Is a fixed window the right design, or should the scan run
until the first body chapter?

**A5.** A List of Plates is geometrically identical to a ToC, so the guard
relies on header names. How would you make the guard content-based instead?

### B. Geometric detection (scanned path)

**B1.** Right-margin clustering groups numbers by right edge. On justified text
a page number can share its right edge with body text. Which additional feature
would separate ToC number columns from incidental right-aligned tokens?

**B2.** Monotonicity is strict or weak increase. How much OCR tolerance for a
misread number would you allow before breaking a sequence?

**B3.** Spaced anchors such as C O N T E N T S are matched fuzzily. Is that the
right tolerance, or should anchors be a separate cheap signal?

**B4.** Wrapped entries group by hanging-indent deltas and vertical gaps. What
failure do you expect first when entries wrap without a hanging indent?

**B5.** The geometric path reads bbox output because the span extractor drops
the hidden OCR layer. Is depending on two different poppler extractors for two
paths a maintenance risk, and would you unify them?

### C. Parsing

**C1.** Two-column merge rejection is line-based. Is there a cheaper geometric
signal, such as the x position of the page number, that would catch merges more
reliably?

**C2.** Range parsing is enabled only on the scanned path and disabled on
ambiguous columns. Is path-dependent grammar a smell that will produce
inconsistent bugs?

**C3.** Indentation levels are normalized. What should happen when indentation
contradicts a numbering prefix, for example a `1.2` entry indented at chapter
level?

### D. Page mapping

**D1.** `/PageLabels` are trusted first. Which cheap consistency check would
catch a PDF whose labels exist but are wrong?

**D2.** Margin-token segments can be many and small. Would you add a minimum
segment size or a monotonicity check?

**D3.** The plain offset fallback is the least trustworthy source. Should
entries mapped by offset be capped in confidence the way unmapped ones are
capped at 0.5?

**D4.** Which token edge cases (iv versus 4, letter-numbered plates) would you
test before trusting the roman and letter conversion?

### E. Headings and the degeneracy gate

**E1.** The gate is a size-ratio heuristic with a bold escape hatch. If you
could see only the ICDAR corpus, what would you add or remove?

**E2.** Typographic tiers cluster by size and boldness per document. Should
tiers be per section instead, given books that shrink headings mid-document?

**E3.** The text fallback joins up to two following all-caps lines. What failure
do you expect when a chapter title is followed by an all-caps page header?

**E4.** Running-margin removal compares exact stripped text. Would fuzzy
comparison be safer, or would it start deleting legitimate headings?

### F. Matching and snapping

**F1.** The excerpt shows the similarity is a maximum over its components. Is
max the right aggregation, or should components be weighted by their measured
reliability?

**F2.** Token overlap is scaled by 0.9 to stay below exact trigram matches. Is
that constant principled or arbitrary?

**F3.** Snapping searches a window of about ten pages. Which observable would
tell you the window is too wide or too narrow?

**F4.** Matching is greedy one-to-one. Would optimal assignment change the
numbers enough to justify the complexity?

### G. Confidence and reconciliation

**G1.** The reconcile confidence weights title, page, and level at 0.6, 0.3,
and 0.1. What would you change knowing that page mapping is the least reliable
signal?

**G2.** Unmapped entries are capped at 0.5, yet recovery now rescues some at
0.965 precision. Is the cap still the right design?

**G3.** Snap and heading paths have a 0.8 floor, so the gate cannot prune them.
Is a path-dependent floor a bug or a feature?

**G4.** Recovery needs three locks. Which do you expect to bind first in
practice, and which would you relax first if recall stalled?

**G5.** Orphan reattachment and deduplication both run after matching. What
ordering invariant must hold between them?

### H. Global hierarchy

**H1.** The signature has five components. Which carries most of the signal,
and which would you drop first?

**H2.** The depth map overrides a class only on a strong local majority. What
happens to a class that appears once, such as a lone Appendix mid-book?

**H3.** Sentinels are a closed list of English words. What should happen on a
non-English book?

**H4.** The monotonic invariant forbids downward jumps greater than one. Could
a legitimate book violate it, for example a Part followed directly by a
third-level entry?

### I. link-refs

**I1.** Page confirmation is skipped for `/PageLabels` mappings, as the excerpt
shows. Is a wrong label mapping plausible enough to confirm anyway?

**I2.** Section references require the heading title on the target page,
matched after line unwrapping. What else commonly breaks that confirmation?

**I3.** Figure references link only on a unique caption line, globally or
in-chapter. Is uniqueness the right test, or should proximity to the source
page break ties?

**I4.** The rotation transform inverts extractor coordinates including a zoom
factor. How would you verify it independently on a rotated page without
rendering?

**I5.** Idempotency compares rectangles within half a point. Would you skip on
any overlap instead, and what could that lose?

**I6.** The arXiv plan uses author-written hyperref links as ground truth. What
bias does that introduce for a tool aimed at scanned old books with printed
page references?

### J. Architecture, testing and harness

**J1.** `enrich.py` remains the largest module. Where would you draw the next
boundary, and what would you name it?

**J2.** The shared core was cut by responsibility. Would you organize it around
pipeline stages instead?

**J3.** The cache key hashes the first and last 64 KiB. What edit could change
behavior without changing either end, and is defending against it worth the
cost?

**J4.** The harness reports a strict tier (trigram-based) and a fuzzy tier
(Levenshtein-based). Which is the honest headline number for a reviewer?

**J5.** Diagnostics stay behind a flag to keep default output byte-identical.
Is byte-identity worth the complexity it imposes?

**J6.** Tests are mostly unit-level with generated PDFs. Given the two corpora,
what is the most valuable integration test we could add?
