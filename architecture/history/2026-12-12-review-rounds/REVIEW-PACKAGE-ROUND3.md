# calpdf review package - round 3

4 documents follow, separated by DOCUMENT markers.

1. CODE-REVIEW.md
2. ITERATION-RESULTS.md
3. EXTERNAL-CODE-ANALYSIS.md
4. ROUND3-REQUEST.md


---

# ===== DOCUMENT 1 of 4: CODE-REVIEW.md =====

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


---

# ===== DOCUMENT 2 of 4: ITERATION-RESULTS.md =====

# Iteration results since the code review

Written 2026-12-11 on optiplex. This digest covers every change made in response
to the round-1 and round-2 analyses. Each item was tried with measurement and
kept only when its metric held. Rejected items are listed with their numbers so
they are not retried blindly.

Verification standard. The Calibre aggregates and the ICDAR 100-book subset were
re-run independently by the implementing agent. The ICDAR full-set aggregates
come from the delegated runs, cross-checked against the previous full-set number
for consistency. All runs used the warm extraction cache.

## Final state

| Setup | title F1 | level F1 | Notes |
| :--- | ---: | ---: | :--- |
| Calibre library (70 books) | 0.602 | 0.503 | P 0.953, R 0.440 |
| ICDAR 2013 full set (964 books) | 0.429 | 0.353 | P 0.483, R 0.385 |
| link-refs book audit (12 books) | - | - | precision 0.979 |
| link-refs arXiv (100 papers) | - | - | classified precision 0.988 |

`make check` passes.

## Kept changes

- Scale-invariant degeneracy gate. Bold spread over pages replaces a single
  bold span, and intra-line size jitter plus top-3 size concentration replaces
  the span-count ratio. Measured first. The old gate misclassified exactly one
  Calibre scanned book and no ICDAR book (1097 of 1098 have zero spans from
  the span extractor). All ICDAR books classify degenerate, 69 of 70 Calibre
  books keep their classification, and the odd scan is justified. Calibre title
  0.598 to 0.601.
- Token-overlap branch without the 0.9 multiplier, gated on at least 3 tokens.
  Calibre 0.601 to 0.602, ICDAR unchanged.
- `/PageLabels` sampled verification in link-refs. Found one real off-by-one
  book. Book audit 0.979.
- Cache key gains a middle 64 KiB slice at size // 2. Migrated 2852 entries
  with zero conflicts.
- Roman and letter token grammar, an upper bound of 150 on roman page values,
  and archaic forms (`iiii`, `ij`). Documented limits remain for `mix`, `li`
  and OCR homoglyphs.
- Multi-page continuation invariants (monotonic numbers with one
  roman-to-arabic reset, index signature, body-opener stop). Measured effect
  nil, kept as a preventive guard.
- LIS coverage for right-margin columns with outlier masking. ICDAR title
  precision 0.471 to 0.475.
- Sampled `/PageLabels` veto in enrich page mapping, offset-mode segment
  clustering with 3-page support and a monotonic chain, offset corroboration,
  structural-prefix and page-number join gates, and target-page confirmation
  normalization (NFKC, hyphen-break joining, arabic/roman/English number
  equivalence). ICDAR segments fell from 9181 to 3440 and ICDAR title F1 rose
  0.421 to 0.429.
- link-refs precision fixes on arXiv evidence: bibliography context rejection,
  citation-bracket rejection, no truncated-number resolution, whole-occurrence
  positioning. Classified precision 0.842 to 0.988 with spurious false
  positives 86 to 0, recall 0.193 to 0.191, book audit 0.979.

## Rejected with measurements

- Numbering-conflict veto in title similarity. Calibre title F1 0.601 to 0.582
  with the cap variant, and the stripped-only variant lowered the ICDAR subset.
- Removing the 0.8 confidence floor on snap and heading paths. No threshold met
  both floors. The full curve showed the raw score is not monotone in precision
  (snap entries scoring below 0.2 are 57 percent correct while heading entries
  at 0.6 to 0.8 are 0.5 to 1 percent correct), which argues for a redesigned
  model rather than a threshold change.
- Two-clause ToC qualification. ICDAR title F1 0.422 to 0.458 but Calibre 0.602
  to 0.555, concentrated in multi-page ToCs without monotonic numbers.
- Blank-line and margin-band all-caps join gates. Minus 0.002 F1.

## Known remaining work

- Confidence formula redesign. The non-monotone evidence shows the linear blend
  measures something other than correctness. Needs a design, not a tweak.
- Module split (`printed_toc.py`, `extract.py` out of `enrich.py`). Awaiting
  owner approval.
- Fixture-backed canary integration suite.
- Geometric column splitting for two-column ToCs.
- Hierarchy simplification. The 5-tuple signature model measured +0.002 level F1
  and a reviewer proposed trimming it.
- Equation references are not detected by link-refs at all. A scope limit.
- Subtree induction was recommended for removal at 18 recovered entries. Kept
  by owner-facing judgment as precision-safe and tested.


---

# ===== DOCUMENT 3 of 4: EXTERNAL-CODE-ANALYSIS.md =====

# External Code Analysis: `calpdf` ToC Core

## 1. Architectural Verdict and Risk Concentration

The pipeline's core design—deterministic, zero-dependency, precision-first extraction backed by a content-addressed cache and a quantitative harness—is sound, and the Calibre precision (`0.953`) and `link-refs` sampled precision (`1.0`) prove the approach can deliver unattended batch quality. However, iterative patching across two diverged corpora has created four concentrated structural risks:

1. **Silent calibration breakdown across pipeline paths.** Because the snap and heading paths compute confidence with a hard `0.8` floor (`0.8 + 0.2 * score`), `--min-confidence 0.8` prunes `0%` of ICDAR entries (where precision is `0.469`) while pruning `29%` of reconciled Calibre entries (where precision is `0.953`). The confidence gate is effectively inverted relative to actual error risk.


2. **A mathematically broken degeneracy gate.** `_spans_degenerate` uses `len(sizes) / len(spans) >= 0.05` and `any(span.bold)`. Because rounded font sizes are bounded (`~700` distinct values across `5.0–75.0` at `0.1` resolution), the ratio mathematically fails on any scanned book exceeding `~14,000` spans (`~40–50` pages) whenever OCR spans are present, and a single bold digitizer stamp flips an entire scanned book onto the born-digital path.


3. **Unchecked trust in `/PageLabels` and brittle ASCII/English assumptions.** Section 4.5 notes that `/PageLabels` can be wrong or partial, yet `linkrefs.py:_page_confirms` unconditionally returns `True` for `source == "page-labels"`. Separately, NFKD-to-ASCII folding in `_normalize_title` silently erases non-Latin titles, and English-only sentinel/guard wordlists fail silently on European and non-English books.


4. **Complexity accumulating in low-leverage late stages while upstream detection stalls.** Subtree induction (`+18` entries across `20,242` Calibre references) and the 5-tuple global hierarchy model (`+0.002` level F1 on both corpora) add substantial surface area for negligible measurable gain, while `317` ICDAR books remain undetected upstream and `enrich.py` remains an overloaded orchestration-plus-heuristics module.



---

## 2. Detailed Review by Question Group

### A. Printed-ToC Detection (Line-Based Path)

**A1.** A conjunctive rule requiring leader dots will regress modern born-digital books (especially LaTeX and minimalist trade layouts) that align page numbers with pure whitespace rather than leader dots. Replace the single weighted sum with a **disjunctive-conjunctive (DNF) gate**: require *structural page-number evidence* (`>= 3` lines with trailing numeric tokens whose sequence is weakly monotonic) **AND** *at least one corroborating ToC signal* (leader dots, a ToC header anchor, or non-tabular title-like prose lines). Test first on the Calibre corpus plus the `215` undetected zero-score ICDAR books by comparing precision/recall of `(monotonic trailing numbers >= 3) AND (leader_dots OR anchor OR title_lines)` against the current single cutoff.

* **Evidence:** Weighted sums let high counts of one noisy feature (such as tabular numbers or dotted index lines) cross a global cutoff, while `215` of `272` zero-score ICDAR books fail detection partly because wrapped-prose ToCs lack leader dots.


* **Alternative considered:** Requiring `>= 1` leader-dot line AND `>= 3` standalone page numbers.
* **Trade-off:** The DNF gate preserves recall on dotless born-digital books while eliminating single-signal false positives, at the cost of testing two structural clauses instead of tuning one scalar weight.

**A2.** Stop continuation on the first page that violates any of three invariants: (1) **cross-page monotonicity**—extracted trailing page numbers fail to continue monotonically from the previous ToC page's maximum (allowing at most one Roman-to-Arabic front-matter reset), (2) **index signature**—a high fraction of lines contain comma-separated multi-page lists (`12, 45, 78–81`) or alphabetical sort with non-monotonic page numbers, or (3) **section boundary header**—the top of the candidate page carries a non-ToC or body opener (`Preface`, `Chapter 1`, `List of Plates`, `Index`).

* **Evidence:** Continuation currently risks spilling into dense non-ToC sections because indexes share entry density with ToCs, and `31` detected ICDAR books are non-ToC lists or non-monotonic parses.


* **Alternative considered:** Using entry-density drop alone to halt continuation.
* **Trade-off:** Monotonicity and comma-list checks cleanly separate alphabetical indexes from multi-page ToCs; the risk is prematurely stopping a ToC that restarts numbering per volume/part, which can be mitigated by permitting a single reset to `1` when preceded by a `PART`/`VOLUME` line.

**A3.** Yes—if the running-header guard computes line repetition over only the front-matter window, it will strip a repeated `CONTENTS` header on continuation pages and, more dangerously, strip repeated `LIST OF PLATES` / `LIST OF ILLUSTRATIONS` headers, silently disarming the non-ToC list guard. Distinguish running headers from ToC/list titles by (1) computing repetition across the full document (or pages outside the candidate front-matter run), (2) explicitly exempting ToC anchors and non-ToC list guard headers from removal before detection, and (3) checking visual position/size (true running headers repeat at fixed top/bottom margin `y` in body/smaller size).

* **Evidence:** Multi-page ToCs and Lists of Plates both repeat their titles in running margins, and detection depends on both structural labels (`CONTENTS`) and header-based non-ToC list guards.


* **Alternative considered:** Disabling the running-header guard during ToC detection entirely.
* **Trade-off:** Disabling the guard lets book-title running headers inflate scores; exempting explicit structural headers and measuring repetition outside the ToC block keeps both protections intact with minor extra bookkeeping.

**A4.** Do not replace the fixed window with "scan until the first body chapter." That introduces a circular dependency (reliable chapter detection requires heading/page-mapping stages that run downstream) and aborts early on preface prose mentioning "Chapter 1." Keep `--pages` as an explicit CLI override, and replace a narrow static default with a **proportional bounded window**—e.g., front `min(max(40, ceil(0.15 * N)), 80)` pages, plus an optional high-threshold scan of the last `min(20, ceil(0.10 * N))` pages when front-matter detection finds nothing (European/French historical books in ICDAR frequently place the *Table des matières* at the back).

* **Evidence:** `--pages` is a fixed front-matter window that causes silent misses on deep-ToC books, and `317` ICDAR books remain undetected.


* **Alternative considered:** Scanning from page 1 until the first detected body chapter heading.
* **Trade-off:** A proportional front-plus-fallback-back window avoids circular stage dependencies and recovers back-of-book ToCs; it slightly increases scan work on misses, which is negligible because extraction is cached.



**A5.** Augment the header-name guard with three content-based classifiers: (1) **repetitive object-prefix ratio**—reject candidate pages where `>= 50%` of entries start with or contain repeated media/caption tokens (`Fig.`, `Plate`, `Table`, `Map`, `No.`, `Facing`, `Chart`) or attribution phrases (`Courtesy`, `From`), (2) **caption-vs-heading target check**—when multiple monotonic ToC-like blocks exist in front matter, check whether their mapped target lines match body headings vs. figure/plate captions, and (3) **hierarchy/diversity prior**—prefer a front-matter block containing mixed structural markers (`Part`/`Chapter`/unnumbered front-back matter) over a flat, single-prefix list.

* **Evidence:** `31` detected ICDAR books are non-ToC lists or non-monotonic parses, and a monotonic List of Plates with a generic header slips past the header-only guard.


* **Alternative considered:** Expanding the English header blacklist alone.
* **Trade-off:** Content-based guards catch untitled, generic-header, and continuation-page plate lists, at the cost of needing a small multilingual object-noun lexicon to avoid English bias.

---

### B. Geometric Detection (Scanned Path)

**B1.** Add a **left-gutter whitespace ratio** check immediately before each right-aligned numeric token: require `x0(num) - x1(prev_word) >= max(2.5 * median_word_gap, 0.08 * line_width)` (or leader dots immediately preceding `num`). Justified body lines distribute slack evenly across all inter-word spaces and almost never leave a large isolated gap right before a line-ending number; ToC entries almost always do.

* **Evidence:** Right-margin clustering relies on `right` edge alignment of `Line`/word boxes, which collides with justified body text ending in years or numbers.


* **Alternative considered:** Filtering out 4-digit years (`1800–2099`) only.
* **Trade-off:** Year filtering misses 1–3 digit numbers at the end of justified lines; the left-gutter requirement separates ToC columns structurally, at the minor risk of missing a very long ToC title that nearly touches its page number (mitigated by allowing leader dots or accepting `>= 70%` of clustered lines having a clear gutter).

**B2.** Replace strict/weak adjacent monotonicity with a **Longest Increasing Subsequence (LIS) coverage check** (weakly increasing, allowing one Roman-to-Arabic transition): accept a right-margin column when `len(LIS) / len(candidates) >= 0.85` (tolerating at least `1` outlier when `len >= 5`) and there are no more than `2` consecutive violations. Mask out non-LIS tokens during parsing so OCR misreads (e.g., `24 -> 84`) do not break the sequence or poison page mapping.

* **Evidence:** Scanned OCR frequently corrupts single digits, and strict/weak adjacent monotonicity breaks entire page runs on one misread token.


* **Alternative considered:** Allowing fixed numeric jitter (`p[i] >= p[i-1] - k`).
* **Trade-off:** Numeric jitter fails when OCR turns `12` into `72` (which breaks the *next* valid entry `18`), whereas LIS isolates single-point spikes cleanly. The trade-off is slightly higher risk of accepting noisy numeric columns, controlled by keeping the `0.85` floor and requiring `>= 4` LIS points.

**B3.** Keep fuzzy spaced anchors (`C O N T E N T S`) as a **separate cheap prior signal** rather than folding them into a general text score. Apply whitespace-collapsed bounded edit matching (`edit_dist <= 1` for length `>= 7`) strictly to short, isolated lines (`<= 30` chars, top third of page or centered), and use a hit solely to relax the minimum required right-margin entry count (e.g., from `5` down to `3`).

* **Evidence:** Spaced lettering is common in historical scanned books, and fuzzy matching on arbitrary body lines risks false triggers.


* **Alternative considered:** Requiring an exact header match or removing anchor matching in favor of pure geometry.
* **Trade-off:** Using anchors as a bounded prior recovers short 3–4 entry ToCs without letting an anchor alone qualify a non-ToC page.

**B4.** When entries wrap without a hanging indent, the first failure mode is **over-splitting / title truncation**: lines without a right-margin page number are either discarded or emitted as unmapped stubs, leaving the numbered line with only the tail fragment of the title (which then fails `title_similarity >= 0.8`). The secondary failure is **under-splitting / entry fusion** whenever an entry's page number is missed by OCR and uniform vertical spacing causes two entries to merge. Make the **right-margin page number the primary delimiter** (detecting per-page whether numbers align to the first line or last line of wrapped entries) and use vertical gaps plus capitalization/prefix starts (`Chapter`, `1.`, `I.`) only as tie-breakers.

* **Evidence:** Wrapped-entry grouping currently relies on hanging-indent `x0` deltas and vertical gap clustering, and wrapped-prose ToCs without leader dots account for a large share of the `215` undetected ICDAR books.


* **Alternative considered:** Relying solely on vertical gap clustering when `x0` deltas are zero.
* **Trade-off:** Tightly set ToCs often have identical intra-entry and inter-entry leading, making vertical gaps indistinguishable; keying boundaries on right-margin page tokens handles flush-left wrapping directly, with the trade-off that a missed OCR page number can still fuse two adjacent entries unless a prefix cue breaks them.

**B5.** Do **not** try to unify both paths onto `pdftotext -bbox` alone: `pdftotext -bbox` does not emit font size, family, or bold attributes needed by born-digital typographic heading detection (`headings.py`), and Hard Invariant #1 forbids regressing born-digital behavior. Instead, **retain both poppler extractors behind one strict adapter boundary in `document.py**` that normalizes coordinates, rotation, and encoding into identical `Span`/`Line` contracts, and add a coordinate-parity test comparing both extractors on born-digital PDFs.

* **Evidence:** `pdftohtml -xml` drops hidden OCR layers on ICDAR (forcing `pdftotext -bbox` for scanned books), while born-digital heading detection depends on font size and boldness.


* **Alternative considered:** Switching everything to `pdftotext -bbox` or adding a third-party PDF parser (`pymupdf`/`pdfplumber`).
* **Trade-off:** New dependencies are ruled out by design constraints, and dropping `pdftohtml -xml` would cripple born-digital headings. Keeping two thin poppler adapters incurs modest schema maintenance (already mitigated by keying the cache on poppler version and artifact kind) in exchange for preserving both pipelines.



---

### C. Parsing

**C1.** Yes—replace line-based merge rejection with **page-level geometric column detection and splitting** before line assembly. A two-column ToC exhibits a clean vertical whitespace river near `x ∈ [0.35W, 0.65W]` across a majority of lines, and/or bimodal right-aligned number clusters (one near `~0.45W`, one near `~0.90W`). Even on an individual line, an interior numeric token followed by a wide horizontal gap and additional text is a far cleaner geometric merge signal than string regexes. Splitting spans by column `x`-interval recovers both columns instead of dropping the page.

* **Evidence:** `_merged_column_line` and `_merged_column_page` currently reject merged lines using text heuristics and disable range parsing on ambiguous columns.


* **Alternative considered:** Keeping line-based rejection and tuning regex guards.
* **Trade-off:** Line-based rejection destroys recall on every two-column ToC; geometric column splitting recovers those books at the risk of mis-splitting a wide single-column ToC with a large leader-dot gap (prevented by requiring both halves to contain text-plus-number structure, not text on the left and only numbers on the right).

**C2.** Yes—path-dependent parsing grammar is a design smell. Born-digital anthologies, proceedings, and edited volumes routinely use page ranges (`1-33`, `iv-viii`), and gating grammar on `_spans_degenerate` means a single bold span anywhere in a PDF silently changes how ToC lines parse. Enable range parsing uniformly across both paths, guarded strictly by **semantic and layout checks**: reject mixed kinds, descending ranges, year ranges (`1800–2099` or values `> total_pages`), ranges inconsistent with monotonic neighbors, and unsplit multi-column pages.

* **Evidence:** Range parsing is currently restricted to the scanned path with semantic/column guards, creating divergent behavior for identical text.


* **Alternative considered:** Leaving range parsing gated on the scanned path to protect born-digital precision.
* **Trade-off:** Uniform grammar removes a hidden state-dependent branch and recovers born-digital range ToCs; the guard set plus a Calibre before/after check ensures Hard Invariant #1 and `#3` (`P >= 0.95`) remain intact.



**C3.** Explicit structural numbering (`1.2` under `1`, `1.2.3` under `1.2`) and explicit structural keywords (`Part`, `Chapter`, `Section`) should **override raw indentation** whenever the numbering prefix belongs to a coherent sequence in the document (at least `2` entries sharing that numbering schema). Indentation in PDFs is frequently flattened by flush-left typography or distorted by OCR crop/skew; numbering syntax is explicit authorial intent. Only fall back to indentation when numbering is absent or isolated (e.g., a single title beginning with a stray decimal).

* **Evidence:** `_assign_levels` normalizes inconsistent indentation, and dotted numbering already carries explicit depth in `hierarchy.py`.


* **Alternative considered:** Letting indentation win or averaging indentation and numbering depth.
* **Trade-off:** Prioritizing numbering fixes flush-left and OCR-skewed ToCs; the edge case where an author numbers sections `1.1, 1.2` without emitting a parent `1` is already safely handled by the tree-monotonicity clamp (`depth <= prev + 1`).



---

### D. Page Mapping

**D1.** Add a **sampled margin-number cross-check** before trusting `/PageLabels`: sample `6–10` evenly spaced body pages (e.g., `20%–90%` of the document) and extract margin page numbers via `_page_number_tokens`. Flag `/PageLabels` as **untrusted/uncalibrated** if:

1. `/PageLabels` is the trivial identity map (`1..N` starting at physical page 1 with no style transitions) **AND** `>= 3` sampled pages show a consistent non-zero shift (`physical - printed == k != 0`), OR
2. `>= 3` sampled pages yield unambiguous margin numbers that disagree with `/PageLabels` by a consistent offset while `0` sampled pages confirm `/PageLabels`.

* **Evidence:** Section 4.5 warns that `/PageLabels` can be wrong or partial and poison every downstream match, yet `map_printed_page` trusts `/PageLabels` unconditionally as priority #1.


* **Alternative considered:** Ignoring `/PageLabels` whenever margin numbers exist.
* **Trade-off:** Always preferring margin numbers breaks PDFs with clean `/PageLabels` but unprinted/image-heavy pages; the sampled veto keeps `/PageLabels` as the fast path while catching default-identity and shifted-label PDFs at near-zero cost.

**D2.** Add **both** a minimum segment support (`>= 3` pages agreeing on the same constant offset `physical - printed == c` within a contiguous span) **and** inter-segment monotonicity (Arabic body segments must increase monotonically; allow at most one Roman-to-Arabic transition). Better yet, infer segments by **offset-mode clustering (RANSAC-style grouping on `physical - printed`)** rather than brittle consecutive runs so one missing/OCR-corrupted page number does not shatter a 200-page segment into tiny fragments.

* **Evidence:** Margin-token segments can currently fragment into many small segments, and wrong inferred segments poison downstream matches.


* **Alternative considered:** Accepting 1–2 page segments to handle tiny inserted front-matter sections.
* **Trade-off:** A `>= 3` page floor may miss a 2-page Roman preface segment (acceptable under precision-first), while eliminating the vast majority of spurious segments triggered by stray header/footer digits.

**D3.** Do **not** apply a blind `0.5` confidence cap solely because the source is plain offset; instead, make plain-offset mappings **unverified by default** (set `page_score = 0.0` / cap at `0.5`) *unless* the target page independently confirms the entry via verbatim title confirmation or margin page-number match. That ties the cap to whether the offset is actually corroborated rather than penalizing a valid offset that lands directly on the printed heading.

* **Evidence:** Plain offset is the least trustworthy source (`4.5`), while unmapped entries are capped at `0.5` (`4.8`) and verbatim target-page confirmation yields `0.965` precision in recovery (`4.9`).


* **Alternative considered:** Unconditionally capping all plain-offset entries at `0.5` (effectively dropping them under `--min-confidence 0.8`).
* **Trade-off:** Requiring target-page confirmation preserves high precision without throwing away books whose only mapping is a valid constant offset; entries on pages where OCR garbles the heading will be dropped, which aligns with Hard Invariant #3.



**D4.** Before trusting Roman and letter page-token conversion, add unit tests covering six edge cases:

1. **Strict canonical Roman grammar** to reject English words composed of Roman letters (`d`, `c`, `m`, `v`, `x`, `id`, `mi`, `di`, `li`, `mix`, `dim`, `mid`, `civil`, `mild`).
2. **Upper vs. lowercase Roman disambiguation**: uppercase `I/II/IV/V` trailing a title (`Henry V`, `Part IV`) vs. lowercase `iv/ix` page numbers.
3. **OCR homoglyphs**: `l`/`I`/`1` and `O`/`0` in Roman (`iij`, `iv` read as `1v` or `lv`) and Arabic tokens.
4. **Upper bound on Roman page values**: cap front-matter Roman pagination at `min(total_pages, 150)` so Roman dates (`MDCCCXC`) or stray `M`/`D`/`C` tokens never map to pages `500–1000`.
5. **Archaic historical Roman forms** (relevant to ICDAR): `iiii` (`4`) and trailing `j` (`ij`, `iij`, `vij`).
6. **Letter-numbered plates/appendices**: hyphenated labels (`A-5`, `B-12`) distinguished from numeric ranges (`4-5`), bare letters (`A`, `B`, `C`) prevented from colliding with initials/grades, and skipped letters (`I`, `O`).

* **Evidence:** `_page_value` normalizes Arabic, Roman, and letter tokens across both ToC parsing and `link-refs` confirmation, and ICDAR consists of historical scanned books.


* **Alternative considered:** Permissive additive Roman decoding (`sum` of character values).
* **Trade-off:** Strict canonical validation plus a `<= 150` cap eliminates word/date false positives; supporting archaic `iiii`/`ij` optionally behind a scanned-book flag avoids regressing born-digital books.

---

### E. Headings and the Degeneracy Gate

**E1.** The current `_spans_degenerate` implementation has two mathematical defects that must be replaced:

1. `len(sizes) / len(spans) >= 0.05` is **not scale-invariant**. Because rounded `size` (`5.0–75.0` at `0.1` step) has at most `~700` possible values, any scanned book with more than `~14,000` spans (`~40–50` pages) mathematically *cannot* reach `0.05` and will be misclassified as born-digital whenever spans are non-empty.


2. `if any(span.bold for span in spans): return False` allows a **single** bold span (e.g., a digitizer cover stamp or one OCR glitch) to disable the scanned path for the entire book.



Replace the gate with **scale-invariant distributional checks**:

* Replace `any(bold)` with a bold-spread check: require bold spans on `>= 3` distinct non-cover pages (or `bold_fraction >= 0.002` across `>= 3` pages).
* Replace `len(sizes) / len(spans) >= 0.05` with **intra-line font-size jitter** (fraction of lines with `>= 3` spans whose font-size range exceeds `2.0pt`—near `0` on born-digital, high on OCR where box height sets font size) combined with **top-3 size concentration** (born-digital books concentrate `> 85%` of spans in `<= 3` sizes; OCR is diffuse).
* **Evidence:** Code excerpt in Section 4.6 (`_spans_degenerate`) and OCR description in Section 4.3 (sizes `5` to `75`, single family, no bold).


* **Alternative considered:** Tuning the `0.05` constant downward (e.g., `0.005`).
* **Trade-off:** Any `len(sizes) / len(spans)` ratio fails at a different book length; switching to intra-line size variance and top-3 size concentration is invariant to book length (`10` pages or `1,000` pages), with the minor cost of grouping spans by line during classification (lines are already built in `document.py`).



**E2.** Keep typographic tier clustering **document-wide**, not per section. Per-section clustering creates a circular dependency (you do not know section boundaries before finding headings) and suffers small-sample instability when a chapter has only `1–3` headings. To handle books that shrink headings mid-document (e.g., Notes/Appendices in smaller type), normalize heading span sizes by the **local page's modal body font size** (`rel_size = span.size / page_body_size`) before document-wide clustering.

* **Evidence:** `headings.py` clusters spans by raw size and boldness across the document.


* **Alternative considered:** Running independent size clustering per detected chapter.
* **Trade-off:** Relative sizing (`size / page_body_size`) handles mid-document font shrinkage cleanly without circularity or small-sample noise; on sparse pages with no body text (title pages, chapter openers), fall back to the document modal body size.

**E3.** If an all-caps chapter title is followed in extracted text order by an all-caps running header (which happens regularly when `pdftotext` misorders headers/footers or when chapter-specific running headers escape exact-match margin removal), joining up to two following all-caps lines fuses the running header into the chapter title, crashing `title_similarity` below `0.8` and breaking matching. Gate joining on: (1) no blank line or large vertical gap (`dy <= 1.8 * line_height` when geometry is present), (2) neither line sits in the top/bottom page-margin band (`10%` of page height) or contains a standalone page number, and (3) stop joining if the next line begins a new structural prefix (`CHAPTER`, `SECTION`, `PART`).

* **Evidence:** Text fallback joins up to two following all-caps lines while relying on exact-match running-margin exclusion.


* **Alternative considered:** Disabling multi-line all-caps joining entirely.
* **Trade-off:** Disabling joining breaks legitimate two-line wrapped chapter titles; geometry/gap/margin gating preserves wrapped titles while stopping header fusion.

**E4.** Pure unconstrained fuzzy running-margin removal *will* delete legitimate headings (e.g., `CHAPTER I` vs. `CHAPTER II`, or `PART 1` vs. `PART 2` have high string similarity). Make running-margin removal **position-gated and structure-aware**: (1) restrict candidate removal strictly to the top-most and bottom-most visual lines (`top/bottom 10–12%` of page height, or first/last non-blank text line), (2) use tight fuzzy matching (normalized similarity `>= 0.88`, length `>= 8` chars) across `>= 3` pages (checking odd and even pages separately for verso/recto headers), and (3) exempt structural openers (`CHAPTER <N>`, `PART <N>`) on the *first* page where a given `<N>` appears or when positioned below the top-margin band.

* **Evidence:** Exact stripped-text margin removal misses OCR-perturbed running headers on scanned books, while blind fuzzy matching risks colliding with sequential chapter headings.


* **Alternative considered:** Keeping exact stripped-text comparison only.
* **Trade-off:** Position-gated fuzzy removal cleans OCR noise from running headers on ICDAR without touching body headings; the small risk is missing a single-page running header, which cannot repeat anyway.

---

### F. Matching and Snapping

**F1.** `max` across views is the right structural idea *only* if invalid shortcuts are vetoed; replacing `max` with a flat weighted average would penalize legitimate ToC-vs-heading format differences (e.g., `Chapter 3: Methods` in ToC vs. `Methods` in body, where `stripped = 1.0` and `normalized` is low). However, the current `max` in `_feature_similarity` has a severe **prefix-stripping collision bug**: `Chapter 1: Overview` and `Chapter 5: Overview` (or `1.2 Summary` and `4.2 Summary`) both strip to `Overview`/`Summary` and score `1.0`! Add a **numbering-conflict veto**: if both `left` and `right` contain an explicit chapter/section number and those numbers disagree, forbid `stripped` from being used (or cap similarity at `0.5`).

* **Evidence:** Code excerpt in Section 4.7 (`_feature_similarity`) computes `max` over `normalized`, `stripped`, `compact`, and `0.9 * overlap` with no cross-check on stripped numbers.


* **Alternative considered:** Weighted linear combination of the four similarity components.
* **Trade-off:** Keeping `max` with a numbering-conflict veto preserves recall when only one side carries a prefix (`Chapter 1: Foo` vs `Foo`) while preventing cross-chapter false matches on repeated subtitles.

**F2.** The `0.9` scaling factor on token overlap is **arbitrary and counterproductive**. Because the match threshold is `0.8`, a bag-of-words exact overlap (`1.0 * 0.9 = 0.9 >= 0.8`) still passes identically to an exact match—including 1-word generic collisions—while a 4-of-5 token match (one OCR-garbled word in a 5-word title) drops to `0.9 * 0.8 = 0.72 < 0.8` and fails. Remove the `0.9` factor; instead, gate the `token_overlap` branch on `min(len(left.tokens), len(right.tokens)) >= 3` (to prevent short generic bag-of-words collisions) and use a tiny tie-breaker (`0.99`) only if ranking exact trigram matches ahead of reordered tokens matters.

* **Evidence:** Section 4.7 excerpt (`best = max(best, 0.9 * overlap)`) paired with the `0.8` match threshold.


* **Alternative considered:** Tuning the constant to `0.85` or `0.95`.
* **Trade-off:** Gating on token count directly addresses the actual precision risk (short titles) without artificially penalizing single-word OCR errors in longer titles.

**F3.** Two observables directly diagnose snap-window width in `--diagnostics`:

1. **Too narrow:** A pile-up of *true-positive* snaps at the boundary (`|snapped_page - mapped_page| ∈ {9, 10}`), paired with dropped entries whose ground-truth page sits at `11 <= |gt_page - mapped_page| <= 30`.
2. **Too wide:** False-positive links (`title` matched, `link` wrong) concentrated at larger deltas (`|delta| >= 5`), caused by snapping onto running headers, cross-references, or repeated section titles (`Summary`, `Exercises`).
If missed entries share a **consistent book-wide shift** (e.g., every entry is off by `+14` pages), the root cause is a bad global page offset, not a too-narrow per-entry snap window—fix the global offset from high-confidence anchors instead of widening the per-entry window.

* **Evidence:** `snap_entries_to_lines` searches a `~10`-page window around candidate mappings and drops entries below a score floor.


* **Alternative considered:** Widening the snap window globally (e.g., to `±25` pages).
* **Trade-off:** Widening per-entry search invites false snaps on repeated headings; instrumenting `snap_delta` precision buckets separates true window truncation from global-offset failure.

**F4.** Distinguish between the **pipeline** (`enrich.py`) and the **evaluator** (`tools/evaluate-enrich.py`):

* In the **pipeline**, standard Hungarian assignment is the wrong upgrade because it ignores document page order; **order-preserving (monotonic) DP sequence alignment** (`O(N * M)`, ~30 lines of pure Python, zero dependencies) *is* worth the modest complexity if repeated titles (`Summary`, `Notes`, `Exercises`) are causing cross-chapter steals.
* In the **evaluator**, do **not** replace greedy one-to-one with optimal assignment: it breaks comparability with prior runs and adds complexity for tiny delta (`<0.005` typically).
* **Evidence:** Both matching and evaluation use greedy one-to-one matching, and books frequently repeat generic sub-headings across chapters.


* **Alternative considered:** Unconstrained Hungarian bipartite matching in both pipeline and evaluator.
* **Trade-off:** Monotonic DP in the pipeline enforces the fundamental physical invariant that ToC order matches book order; its only failure mode (an out-of-order ToC entry, e.g., an errata/appendix listed early) is rare and easily handled by allowing low-penalty skips.

---

### G. Confidence and Reconciliation

**G1.** Remove `level_score` from the inclusion confidence formula and stop collapsing title match and page mapping into one linear sum. With `0.6 * similarity + 0.3 * page_score + 0.1 * level_score` and cutoff `0.8`, an exact title match (`1.0`) with an uncertain page (`0.0`) scores at most `0.70` and gets dropped—which is why Calibre drops `29%` of reconciled records and needed a post-hoc recovery stage that rescued `546` entries at `0.965` precision. Conversely, a mediocre `0.67` title similarity sails past `0.8` whenever `page_score = level_score = 1.0`. Replace the linear blend with a **two-gate inclusion criterion**: (1) `title_similarity >= T_title` AND (2) verified target page (direct verified mapping, heading match on target page, or monotonic-interpolation + verbatim confirmation). Keep `level_score` purely as a hierarchy diagnostic.

* **Evidence:** Section 4.8 formula, `29%` Calibre drop rate, and Section 4.9 recovery stats (`546` entries at `0.965` precision).


* **Alternative considered:** Re-weighting the linear formula to `0.75 * title + 0.25 * page + 0.0 * level`.
* **Trade-off:** Re-weighting still lets one score compensate for a failure in an orthogonal dimension; decoupled conjunctive gates directly enforce both title accuracy and link validity, eliminating the need for a separate kill-then-resurrect recovery loop.

**G2.** The `0.5` cap on unmapped entries is **in the wrong pipeline position**, not wrong in principle. Currently, Stage 4.8 caps unmapped entries at `0.5` (killing them), and Stage 4.9 immediately resurrects them using monotonic interpolation plus verbatim confirmation. Move monotonic interpolation + verbatim target-page confirmation **upstream** into page resolution (before confidence gating) so resolved entries receive a real physical page and pass normally. Keep the `0.5` cap strictly for entries that still have `physical is None` after all resolution attempts—an entry with no target page cannot produce a valid PDF link.

* **Evidence:** Section 4.8 caps `physical is None` at `0.5`, then Section 4.9 rescues `546` such records at `0.965` title precision.


* **Alternative considered:** Removing the `0.5` cap so unmapped entries can pass `--min-confidence 0.8`.
* **Trade-off:** Emitting unmapped entries breaks PDF outline navigation; moving interpolation upstream simplifies the control flow (one resolution pipeline instead of prune-then-recover) while preserving the safety cap on truly unresolvable entries.

**G3.** A path-dependent `0.8` confidence floor is **unambiguously a bug**. Because snap (`0.8 + 0.2 * score * page_score`) and heading (`0.8 + 0.2 * score`) paths cannot emit a score below `0.8`, `--min-confidence 0.8` is a silent no-op on the entire ICDAR corpus, letting `0.469` precision output pass completely unpruned. Remove the `+ 0.8` floor and calibrate each path's raw score onto a common `[0, 1]` scale so that `0.8` means high precision across *all* paths (measure the precision-recall trade-off on an ICDAR validation split).

* **Evidence:** Section 4.8 explicitly notes that on ICDAR no book runs the reconcile path and the gate cannot prune anything, while Section 7 shows ICDAR precision is `0.469` vs. Calibre `0.953`.


* **Alternative considered:** Keeping the `0.8` floor and introducing a separate `--scanned-min-confidence` flag.
* **Trade-off:** A second flag exposes internal path plumbing to users and leaves `--min-confidence` broken; unifying calibration makes the CLI contract honest and will raise ICDAR precision substantially, at the expected cost of some ICDAR recall (consistent with Hard Invariant #3).



**G4.** **Binds first:** Lock 2 (`>= 2` significant tokens and `>= 0.8` verbatim containment on the target page) binds first on single-word structural titles (`Preface`, `Introduction`, `Index`, `Appendix`, `Bibliography`) and on OCR-corrupted or abbreviated ToC titles; Lock 1 (monotonic interpolation between sibling anchors) binds second at book boundaries (the first and last chapters lack a left or right bracket).
**Relax first if recall stalls:**

1. Relax Lock 2 for **1-token titles** *only* when Lock 1 is a direct verified mapping and the token appears as a **standalone heading line** (not inline body prose) on the target page.
2. Relax Lock 1 at **first/last chapter boundaries** via constant-offset extrapolation from `>= 2` confirmed adjacent chapters *only* when Lock 2 holds strictly (`>= 3` tokens, `>= 0.9` containment).
Never relax Lock 3 (deduplication).

* **Evidence:** Section 4.9 lists the three recovery locks and shows high precision (`0.965`), leaving substantial headroom before hitting the `0.95` Calibre floor.


* **Alternative considered:** Lowering verbatim containment from `0.8` to `0.6` globally.
* **Trade-off:** Lowering containment globally invites body-prose false matches; targeted relaxation for standalone 1-token headers and boundary extrapolation recovers the two highest-frequency missed patterns with minimal precision risk.

**G5.** Enforced ordering invariant: **Deduplicate BEFORE orphan reattachment, then clamp depth, then assert tree invariants.** If orphan reattachment runs before deduplication, children can attach to a duplicate entry that is later deleted (re-orphaning them or dropping their subtrees), or merging two duplicates silently loses one duplicate's attached children. Deduplicating first—choosing the higher-confidence/reconciled survivor per `(page, normalized_title)`—ensures every orphan attaches once to a surviving canonical parent.

* **Evidence:** Section 4.9 states that reconciliation merges, deduplicates, attaches orphans, clamps depth, and applies the confidence gate, without stating the strict ordering invariant between dedup and orphan reattachment.


* **Alternative considered:** Attaching orphans first so parent-child context informs deduplication.
* **Trade-off:** Deduplicating first is simpler and guarantees no dangling parent pointers; if orphan reattachment can ever change levels or synthesize parents, follow it with a final uniqueness/validity assertion.

---

### H. Global Hierarchy

**H1.** **Most signal:** `numbering schema` (`DOTTED_2`, `DOTTED_3`, `ROMAN`, `ARABIC`) and `keyword class` (`PART`, `BOOK`, `CHAPTER`, `SECTION`, `APPENDIX`).
**Drop first:** **`case style`** (and drop `font tier` on degenerate documents). Case style is noisy under OCR, inconsistent across typographic traditions, and redundant with `font tier` on born-digital books. Worse, multiplying 5 signature dimensions fragments buckets into tiny counts, starving the local-majority estimator—which directly explains why `hierarchy.py` moved level F1 by only `+0.002` on both corpora (`0.496 -> 0.498` and `0.345 -> 0.347`).

* **Evidence:** Section 4.11 describes the 5-tuple signature and reports `+0.002` level F1 on both Calibre and ICDAR.


* **Alternative considered:** Keeping all 5 dimensions and lowering the majority threshold.
* **Trade-off:** Lowering the majority threshold on sparse buckets introduces noisy overrides; dropping `case style` collapses fragmented buckets so real structural classes accumulate enough support to make reliable decisions.

**H2.** Under a local-majority rule without an explicit minimum support count (`min_count >= 3`), a singleton class either trivially hits `100%` majority (letting one noisy parse dictate a class override) or gets skipped and falls back to the closed sentinel rule (`Appendix` forced to top chapter level). Both fail on a legitimate mid-book chapter appendix (e.g., `Appendix to Chapter 4` indented or numbered `4.A`). Require `count >= 3` for any class-level majority override, and resolve singletons by **explicit numbering/local indentation relative to the preceding entry**, applying the top-chapter sentinel anchor *only* to back-matter or unindented appendices.

* **Evidence:** Section 4.11 states that overrides require a strong local majority and that sentinels (`Appendix`, etc.) are anchored at top chapter level.


* **Alternative considered:** Treating all `Appendix` entries unconditionally as top-level chapters.
* **Trade-off:** Context-checking mid-book appendices avoids mis-promoting per-chapter appendices while keeping end-of-book appendices cleanly anchored at chapter level.

**H3.** On non-English books, the closed English sentinel list silently fails to fire. Expand it in two ways: (1) add a small curated multilingual sentinel table covering the major Latin-script publishing languages present in ICDAR/Calibre (French, German, Spanish, Italian, Portuguese—~50 words total, zero dependencies), and (2) add a **language-agnostic positional fallback**: unnumbered entries appearing strictly *before* the first numbered `Chapter`/`Part` or *after* the last numbered `Chapter`/`Part` default to top chapter level unless their indent/font tier strictly marks them as sub-entries.

* **Evidence:** Section 4.11 uses an English sentinel list (`Preface`, `Introduction`, `Appendix`, `Bibliography`, `Index`), and Section 9 notes non-Latin titles already fold to empty strings.


* **Alternative considered:** Keeping English-only sentinels and relying on indentation for non-English books.
* **Trade-off:** Adding ~50 European front/back-matter words plus positional anchoring carries almost zero maintenance cost and immediately improves hierarchy on non-English ICDAR books without risking English regressions.

**H4.** Yes—a legitimate book can skip a typographic level (e.g., `Part I` directly followed by a level-3 styled entry or an unnumbered section), **but the invariant (`level[i] <= level[i-1] + 1`) must be kept** because PDF `/Outlines` is a strict parent-child tree: you cannot serialize a depth-3 child directly under a depth-1 parent without inventing a phantom blank level-2 node. Ensure the clamp shifts the **entire descendant subtree** by the same delta (so a level-3 node clamped to level 2 pulls its level-4 children to level 3, rather than flattening children onto level 2 alongside their parent).

* **Evidence:** Section 4.11 enforces no downward level jump `> 1`, and `toc.py` writes PDF outlines.


* **Alternative considered:** Allowing arbitrary downward jumps or inserting synthetic placeholder nodes.
* **Trade-off:** Synthetic placeholder nodes pollute the reader's ToC; subtree-preserving clamping keeps valid PDF outline trees and preserves relative parent-child hierarchy.

---

### I. `link-refs`

**I1.** Yes—**wrong `/PageLabels` are common enough that unconditionally returning `True` in `_page_confirms` is a precision hazard.** Many PDF producers emit a default identity `/PageLabels` (`1, 2, 3...` from physical page 1) on books with unnumbered front matter; under the current code (`if source == "page-labels": return True`), every `"see page 42"` link silently points 10–15 pages too early with zero confirmation. Replace the unconditional bypass with a **book-level `/PageLabels` verification** (same sampled margin-number check as **D1**): only skip per-page `_page_confirms` if `/PageLabels` passes book-level verification; otherwise require per-target `_page_confirms` just like inferred segments.

* **Evidence:** Section 4.5 explicitly warns that `/PageLabels` can be "absent, wrong or partial," directly contradicting the unconditional `return True` in Section 5 (`_page_confirms`).


* **Alternative considered:** Requiring per-page `_page_confirms` even when `/PageLabels` is verified.
* **Trade-off:** Per-page confirmation on every `/PageLabels` book would drop valid links to full-page plates/chapter openers that omit printed page numbers; book-level verification catches broken/identity `/PageLabels` while preserving recall on genuinely labeled PDFs.

**I2.** Beyond line wrapping, five common patterns break target-page section title confirmation:

1. **End-of-line hyphenation**: `pro-\ncessing` unwrapped with a space (`pro- cessing`) fails exact/substring match against `processing`.
2. **Ligatures and Unicode punctuation**: `fi`/`fl` ligatures, curly quotes, en/em dashes, and math symbols (`§`, Greek letters) differing between outline metadata and extracted page text.
3. **Number representation mismatch**: reference/outline uses `Chapter 3` while body heading prints `CHAPTER III` or `CHAPTER THREE` (or splits `CHAPTER 3` and the title across a decorative rule / blank line).
4. **Shortened vs. full titles**: outline stores a shortened title (or omits a subtitle) while the body prints the full title, or vice versa.
5. **Two-column interleaving**: `pdftotext` interleaves columns on multi-column pages, scrambling wrapped heading text.
Normalize de-hyphenation (`-\n` before lowercase -> join directly), ligatures/NFKC, and Arabic↔Roman↔English-word number equivalence in the target-page matcher.

* **Evidence:** Section 5 states section references require the heading title on the target page (or number at line start plus one title token within two lines).


* **Alternative considered:** Dropping target-page title confirmation when the outline already gives a page number.
* **Trade-off:** Dropping confirmation risks linking to shifted/stale outline pages; fixing de-hyphenation, ligatures, and number equivalence recovers valid confirmations without weakening precision.

**I3.** **Keep uniqueness (globally or within a verified chapter interval) as the default rule; do not use proximity to break arbitrary ties.** Books routinely cross-reference earlier chapters (`"as shown in Fig. 2"` in Chapter 5 referring to Chapter 1's Fig. 2, while Chapter 5 also has a Fig. 2)—proximity would silently wire the wrong link, violating precision-first (`1.0` sampled precision). Only permit proximity tie-breaking when an explicit **local directional cue** is present (`"Fig. 2 below"`, `"Fig. 2 above"`, `"the following figure"`) AND a unique matching caption exists within `[source_page - 2, source_page + 2]` in the stated direction.

* **Evidence:** Section 5 enforces unique caption matching (globally or per-chapter) and achieves `1.0` precision across `74` sampled figure links.


* **Alternative considered:** Linking to the nearest matching caption page whenever multiple matches exist.
* **Trade-off:** Preserves `1.0` figure-link precision at the cost of leaving genuinely ambiguous un-scoped cross-chapter figure references unlinked.

**I4.** Verify the rotation and `/CropBox` transform **without rasterizing** using a **synthetic ground-truth PDF round-trip test** in `pikepdf`: construct minimal 2-page PDFs for every combination of `/Rotate ∈ {0, 90, 180, 270}` and non-zero `/CropBox` (e.g., `[36, 54, 576, 756]`), placing `"see page 2"` via an explicit PDF content stream (`BT /F1 12 Tf 1 0 0 1 x y Tm (see page 2) Tj ET`) where the exact user-space glyph box `(x, y, x+w, y+h)` is known by construction. Run `link-refs` (which invokes poppler and applies the inverse rotation/zoom transform) and assert the emitted `/Link` `/Rect` encloses the known user-space `(x, y)` box within `~3pt`. This independently tests poppler's upright coordinate export, zoom scaling, Y-flip, `/CropBox` offset, and `/Rotate` inversion end-to-end with zero rendering and zero circular math.

* **Evidence:** Section 5 converts upright extractor rectangles into PDF user space honoring `/CropBox` and inherited `/Rotate` (0/90/180/270).


* **Alternative considered:** Unit-testing the transform matrix algebra directly against its own inverse.
* **Trade-off:** Algebraic self-tests cannot catch wrong poppler zoom constants or Y-origin/CropBox sign conventions; synthetic `pikepdf` round-trip tests catch real integration bugs while running in milliseconds without rendering dependencies.

**I5.** Half-a-point rectangle equality is **too tight and risks violating Hard Invariant #5**. Publisher and LaTeX `hyperref` links frequently box *only* the number (`42` inside `page 42`, or `3.2` inside `Section 3.2`) or pad the box by `1–3pt` beyond poppler's tight glyph bbox—all of which miss a `0.5pt` equality check and produce stacked duplicate `/Link` annotations. Conversely, skipping on *any* non-zero overlap (`> 0pt`) causes false skips when tight line spacing makes a link on line `k-1` graze line `k`'s ascenders. Replace `0.5pt` equality with **relative overlap on the smaller box**: skip if `area(A ∩ B) / min(area(A), area(B)) >= 0.25` (or vertical overlap `>= 50%` of candidate height AND horizontal overlap `>= 20%` of the narrower rect).

* **Evidence:** Section 5 enforces idempotency against publisher/LaTeX links (Hard Invariant #5), while I5 notes comparison is within `0.5pt`.


* **Alternative considered:** Skipping on any positive intersection area (`area(A ∩ B) > 0`).
* **Trade-off:** Relative-overlap gating catches both padded and sub-span (`"3.2"` inside `"Section 3.2"`) publisher links while remaining immune to adjacent-line grazing.

**I6.** Using arXiv `hyperref` links as ground truth introduces **four major biases** relative to scanned historical books:

1. **Reference-kind skew:** arXiv is dominated by equation/section/figure/theorem links (`Eq. (4)`, `Sec. 2.1`) and contains almost *no* printed page references (`see page 42`, `p. iv`), leaving the page-mapping and Roman-page paths unmeasured.
2. **Clean-text bias:** Born-digital LaTeX has zero OCR noise, zero page-offset drift, and clean `/PageLabels`, overstating recall on scanned books.
3. **False-negative ground truth:** Authors frequently forget `\ref{}` on plain-text mentions (`"as in Section 2"`), causing valid `link-refs` links to be falsely scored as precision errors, while `hyperref` also links bibliography citations (`[12]`) and footnotes that `link-refs` intentionally ignores.
4. **Flat structure:** Short papers rarely reset figure numbering per chapter (`Fig. 1` in every chapter).

Use arXiv strictly as a **high-volume recall/regression suite for born-digital section/figure/table/equation links** (filtering ground truth to internal `/GoTo` destinations whose anchor text matches `link-refs`'s supported kinds), and pair it with a small (`20–30` book) manually audited benchmark from Calibre + ICDAR covering printed page references and OCR noise.

* **Evidence:** Section 7 states an arXiv corpus of `~1,000` papers is being built using author `hyperref` links as ground truth for `link-refs` recall.


* **Alternative considered:** Treating raw arXiv F1 as the overall `link-refs` benchmark.
* **Trade-off:** Filtering arXiv targets and maintaining a small book-specific audit set adds modest setup effort but prevents optimizing `link-refs` for LaTeX preprints at the expense of real books.

---

### J. Architecture, Testing and Harness

**J1.** Draw the next two boundaries out of `enrich.py` in this order:

1. **`printed_toc.py` (or `toc_detect.py`)**: Printed-ToC detection (both line-based and geometric), non-ToC list guards, ToC line parsing, column guards, and indentation-level assignment. This is the largest heuristic surface and has zero dependency on matching, confidence, or reconciliation.
2. **`extract.py` (or `cache.py`)**: Poppler subprocess runners (`pdftotext`, `pdftohtml -xml`, `pdftotext -bbox`), poppler version probing, and the content-addressed extraction cache. Decoupling subprocess I/O lets unit/integration tests run the entire enrichment pipeline on serialized extraction fixtures in milliseconds.
Leave `enrich.py` as the thin pipeline orchestrator + matching/reconciliation coordinator (keeping re-exports only if external callers depend on them).

* **Evidence:** Section 2 shows `enrich.py` still owns extraction, detection, parsing, mapping coordination, matching, reconciliation, recovery, subtree induction, and caching.


* **Alternative considered:** Splitting every stage into its own tiny module (`snap.py`, `recover.py`, `induce.py`, `reconcile.py`).
* **Trade-off:** Over-fragmenting tightly coupled reconciliation/matching stages creates circular imports and indirection; extracting `printed_toc.py` and `extract.py` removes the two largest, cleanly separable subsystems without over-engineering.

**J2.** Keep the shared core organized by **domain responsibility** (`document.py`, `textnorm.py`, `pagemap.py`, `headings.py`, `hierarchy.py`) and organize `enrich-toc`-only code by **pipeline stage** (`extract.py`, `printed_toc.py`, `enrich.py`). Reorganizing the shared core around `enrich-toc`'s pipeline stages would create awkward cross-stage imports for `linkrefs.py` and `audit.py`, which consume `pagemap`, `headings`, and `document` in different orders.

* **Evidence:** Section 2 maps both `enrich.py` and `linkrefs.py` onto the same shared modules (`document`, `textnorm`, `headings`, `pagemap`).


* **Alternative considered:** Pure pipeline-stage package layout (`stage1_extract.py` .. `stage6_reconcile.py`).
* **Trade-off:** The hybrid boundary keeps shared primitives reusable by `link-refs` while making the `enrich-toc` flow easy to read sequentially.

**J3.** What edits can bypass `hash(size, first_64KiB, last_64KiB)`:

* Normal PDF saves and PDF incremental updates append to EOF and change file size and/or the trailer in the last 64 KiB, so they **already bust** the cache.
* An edit bypasses the cache only on a **same-length in-place byte rewrite strictly inside `(64 KiB, size - 64 KiB)**` (e.g., hex-editing a stream or mutating an early xref entry inside a `>64 KiB` uncompressed xref table on a `>3,200`-object scanned PDF without altering file size or the EOF trailer).
Defending with full-file SHA-256 is **not worth the I/O cost** on multi-hundred-megabyte scanned ICDAR PDFs. If you want cheap extra insurance, add one **middle 64 KiB slice** at `size // 2` (one `seek()`, `<0.1 ms`) and stop there.
* **Evidence:** Section 4.1 documents the cache key (file size, SHA-256 of first/last 64 KiB, poppler version, schema number) and notes the warm ICDAR cache on disk.


* **Alternative considered:** Hashing the entire PDF file with SHA-256.
* **Trade-off:** Full-file hashing eliminates theoretical middle-file collisions at a significant wall-clock penalty across `964+` large scanned PDFs; a middle 64 KiB sample gives near-complete practical safety for negligible cost.

**J4.** Neither title-only tier alone is the honest headline number for a reviewer. Report **`link F1` (correct title AND correct target page)** as the primary headline metric alongside **`title F1`** and **`complete F1`**—and between the two title matchers, treat the **stricter Levenshtein-based tier** as the conservative/honest floor while keeping the trigram tier for continuity against prior iterations (and explicitly document the matcher convention). A ToC entry with a fuzzy-matched title pointing to the wrong page is broken navigation; reporting `title F1` without `link F1` hides page-mapping failures.

* **Evidence:** Section 4.7 notes the trigram title tier is fuzzy (using `max` over stripped/compact/overlap forms) while the Levenshtein tier scores lower, and Section 6 already computes `title`, `link`, `level`, and `complete`.


* **Alternative considered:** Using trigram `title F1` alone as the single headline metric.
* **Trade-off:** Putting `link F1` and the stricter matcher front-and-center lowers the headline number optically, but gives reviewers and downstream engineering decisions an accurate measure of end-to-end usability.

**J5.** Keep byte-identical default output (Hard Invariant #4), **provided it costs zero branching inside the evaluation logic**. Always populate a lightweight `Diagnostics` dataclass unconditionally during evaluation, and branch *only once* at the output formatter (or write diagnostics to a separate JSON sidecar). Byte-identity is only a complexity burden if `if diagnostics:` checks are scattered across the scoring loop.

* **Evidence:** Section 6 and Hard Invariant #4 enforce byte-identical default output when `--diagnostics` is off.


* **Alternative considered:** Always printing diagnostics or dropping the byte-identity invariant.
* **Trade-off:** Always-collect / conditionally-format preserves existing diff-based validation scripts with negligible runtime overhead and clean code.

**J6.** Add a **curated, deterministic 15–25 book "canary" integration suite** (backed by committed compressed extraction fixtures for fast CI, plus an optional local-PDF marker running real poppler subprocesses) spanning every hard invariant and major failure mode:

1. Born-digital with valid `/PageLabels` AND a born-digital PDF with broken default-identity `/PageLabels`.
2. `--only-missing` applied to a PDF with an existing outline, asserting strict superset retention (directly preventing recurrence of the `13`-entry deletion bug).


3. Scanned OCR PDF with hidden text layer (exercising `pdftotext -bbox`, degeneracy gate, and geometric detection).
4. Two-column ToC + monotonic `List of Plates` / `List of Illustrations` (asserting `0` false-positive non-ToC detections).
5. Rotated pages (`0/90/180/270` + non-zero `/CropBox`) with pre-existing `/Link` annotations for `link-refs` (asserting coordinate accuracy and zero duplicate links).
Assert per-book precision/recall floors rather than brittle exact counts so legitimate improvements never break CI.

* **Evidence:** Unit tests currently rely on generated PDFs, while real failures came from corpus-specific traps (`pdftohtml -xml` dropping hidden OCR, `--only-missing` deleting 13 entries, non-ToC lists, rotated boxes).


* **Alternative considered:** Running the full `1,034`-book Calibre + ICDAR benchmark on every change.
* **Trade-off:** Full corpus runs are too slow for tight edit loops and depend on non-redistributable datasets; a fixture-backed canary pack catches cross-stage regressions in seconds during `make check`.



---

## 3. Questions Requiring More Code to Judge Fully

The analytical recommendations above identify design invariants and clear bugs visible in `CODE-REVIEW.md`, but final threshold tuning and safe refactoring on the items below require inspecting the exact implementations:

| Question(s) | Exact File & Function(s) Needed | What Cannot Be Judged From This Document Alone |
| --- | --- | --- |
| **A1, A2, A3** | `src/calpdf/enrich.py`: `detect_toc_pages`, `score_toc_page`, `_toc_page_qualifies`, and the running-header guard | Current feature weights, exact continuation stop conditions, and whether running-header stripping runs before or after header-based non-ToC list checks. |
| **B4** | `src/calpdf/enrich.py`: geometric wrapped-entry grouping function | Whether page numbers are assumed to sit on the first or last line of a wrapped entry and how `x0`/gap thresholds are computed. |
| **C1, C2, C3** | `src/calpdf/enrich.py`: `parse_toc_entries`, `_merged_column_line`, `_merged_column_page`, `_assign_levels` | Whether `parse_toc_entries` receives `Line` geometry (`Span` x-coordinates) or plain strings, and how `_assign_levels` resolves indent vs. prefix conflicts today. |
| **D1, D2, D4** | `src/calpdf/pagemap.py`: `page_label_map`, `infer_segments`, `map_printed_page`, `_page_value` | Exact segment-formation algorithm, whether minimum segment lengths already exist, and the current Roman/letter regexes. |
| **E2, E3, E4** | `src/calpdf/headings.py`: typographic clustering, text-fallback heading detector, and running-margin filter | Whether page height/geometry is available inside the text-fallback all-caps joiner and running-margin remover. |
| **F3, G5** | `src/calpdf/enrich.py`: `snap_entries_to_lines`, reconciliation pipeline (`recover_dropped_entries`, deduplication, orphan reattachment) | Exact ordering of dedup vs. orphan reattachment, snap scoring formula, and how `--only-missing` merges into existing outlines. |
| **H2, H4** | `src/calpdf/hierarchy.py`: signature builder, transition/majority override logic, depth-clamping pass | Whether majority overrides enforce a minimum sample count `n`, and whether depth clamping shifts descendant subtrees or flattens them. |
| **I4, I5** | `src/calpdf/linkrefs.py`: rectangle rotation/CropBox transform and existing-link overlap predicate | Exact matrix/zoom inversion math (to check for edge-case sign/offset bugs) and whether the `0.5pt` check is edge-wise equality or intersection. |
| **J4, J5** | `tools/evaluate-enrich.py`: greedy matcher, strict vs. fuzzy tier implementation, and `--diagnostics` collection | Exact difference between the two title tiers and whether `if diagnostics:` branches currently leak into scoring logic.

 |

---

## 4. Explicit Drop List (Remove or Simplify Rather Than Improve)

Act on these by deleting or simplifying rather than adding tuning layers:

1. **Drop the `+ 0.8` confidence floor on snap and heading paths (`src/calpdf/enrich.py`).**
* *Evidence:* Forces all snap/heading entries to `>= 0.8`, disabling `--min-confidence 0.8` across the entire ICDAR corpus (`0.469` precision).


* *Alternative considered:* Adding a separate scanned-path confidence flag.
* *Trade-off:* Removing the floor will reduce ICDAR recall when `--min-confidence 0.8` starts pruning low-scoring entries, which is the intended precision-first behavior.


2. **Drop subtree induction (`src/calpdf/enrich.py`, Section 4.10).**
* *Evidence:* Yields only `18` entries across `20,242` Calibre reference entries (`< 0.09%` recall) while maintaining cross-chapter font-tier tracking, interval management, caption blacklists, and extra deduplication.


* *Alternative considered:* Relaxing the three induction locks to boost recall.
* *Trade-off:* Relaxing locks risks breaking the `>= 0.95` Calibre precision invariant for marginal recall; dropping the subsystem entirely removes complexity with near-zero metric loss.


3. **Drop `case style` from `hierarchy.py` `Signature` (and `font tier` on degenerate docs)—and consider dropping the statistical transition/majority override layer entirely if trimming dimensions does not lift level F1 by at least `+0.02`.**
* *Evidence:* The full 5-tuple model + transition refinement + majority override delivers only `+0.002` level F1 on Calibre (`0.496 -> 0.498`) and `+0.002` on ICDAR (`0.345 -> 0.347`).


* *Alternative considered:* Adding more signature features or tuning majority thresholds.
* *Trade-off:* Simplifying `hierarchy.py` to deterministic structural precedence (`Part > Book > Chapter/Appendix > Section` + dotted numbering depth) + multilingual/positional sentinels + subtree-preserving monotonicity clamping keeps ~99.5% of current level F1 at a fraction of the complexity.


4. **Drop the `len(sizes) / len(spans) >= 0.05` ratio and `any(span.bold)` check in `document.py:_spans_degenerate`.**
* *Evidence:* Mathematically fails on books with `>14,000` spans and flips entire scanned books on a single bold artifact.


* *Alternative considered:* Lowering `0.05` to a smaller constant.
* *Trade-off:* Replacing with scale-invariant intra-line size variance and multi-page bold spread requires line grouping (already computed) and fixes a latent cliff on long scanned books.


5. **Drop the scanned-only gate on range parsing (`src/calpdf/enrich.py`, Section 4.4).**
* *Evidence:* Path-dependent grammar causes identical ToC lines to parse differently depending on `_spans_degenerate`, despite semantic/layout guards already existing.


* *Alternative considered:* Maintaining separate born-digital and scanned parser branches.
* *Trade-off:* One unified parser with content/column guards reduces branch drift; verify on Calibre before keeping.


6. **Drop `level_score` from the reconcile inclusion confidence formula (`src/calpdf/enrich.py`, Section 4.8).**
* *Evidence:* Uncertainty in nesting depth should not prune entries whose title and target page are verified; the current `0.6/0.3/0.1` blend contributed to dropping `29%` of Calibre reconciled records.


* *Alternative considered:* Reducing the weight from `0.1` to `0.05`.
* *Trade-off:* Zeroing/removing `level_score` from inclusion cleanly decouples existence precision from hierarchy accuracy.


7. **Drop the arbitrary `0.9` multiplier on `token_overlap` in `textnorm.py:_feature_similarity`.**
* *Evidence:* Still passes exact bag-of-words collisions (`0.9 >= 0.8`) while rejecting 4-of-5 token OCR matches (`0.72 < 0.8`).


* *Alternative considered:* Tuning the constant.
* *Trade-off:* Replacing with a `>= 3` token minimum directly blocks short-title false positives without penalizing single-token OCR noise in longer titles.


8. **Drop the unconditional `if source == "page-labels": return True` bypass in `linkrefs.py:_page_confirms`.**
* *Evidence:* Directly contradicts Section 4.5's finding that `/PageLabels` can be wrong or partial.


* *Alternative considered:* Keeping the bypass and relying on users to inspect outputs.
* *Trade-off:* Gating the bypass on a cheap book-level `/PageLabels` verification check adds milliseconds per PDF and protects `link-refs`'s `1.0` precision invariant against default-identity `/PageLabels`.


9. **Drop post-hoc `recover_dropped_entries` as a separate resurrection pass once monotonic interpolation + verbatim confirmation are moved upstream into page resolution.**
* *Evidence:* Currently Stage 4.8 kills unmapped entries at `0.5` and Stage 4.9 immediately resurrects `546` of them at `0.965` precision.


* *Alternative considered:* Keeping both stages and maintaining duplicate guards (column merges, captions, metadata lines) in two places.
* *Trade-off:* Folding monotonic interpolation into page mapping/reconciliation removes duplicated guard logic and yields one linear, debuggable confidence flow while keeping the exact same `0.965`-precision recovery mechanism.


---

# ===== DOCUMENT 4 of 4: ROUND3-REQUEST.md =====

# Round 3 request

This package contains four documents.

1. The updated architecture review.
2. The iteration results since your last analysis.
3. Your previous analysis for continuity.
4. This request.

## What changed since your last analysis

Read ITERATION-RESULTS.md for the full record. Every recommendation was tried with measurement, and the digest lists each kept or rejected item with its numbers. The most important evidence of the round came from the confidence-floor experiment. The raw score is not monotone in precision, so the confidence model needs a redesign, not a threshold change.

Current state, verified: Calibre title F1 0.602 (P 0.953) and level 0.503, ICDAR 2013 full set title F1 0.429 (P 0.483), link-refs book-audit precision 0.979, and the full test suite passing.

The standing target is unchanged: batch operation, precision at or above 0.95, and reliability on any newly added book. Minor inconsistencies are acceptable when they can be identified and resolved in review.

## Questions

Answer any subset, grouped as below, by quoting the question id.

### A. Confidence model

**A1.** Given that snap entries scoring below 0.2 are 57 percent correct while heading entries at 0.6 to 0.8 are 0.5 to 1 percent correct, what model would you propose instead of the linear blend?

**A2.** Would you separate entry existence from hierarchy correctness, scoring each independently, or keep one score?

**A3.** Should heading-derived entries be scored on typographic tier evidence instead of title similarity at all?

**A4.** Can a principled calibration (for example isotonic regression over diagnostics) be done in pure Python without a new dependency, and would you trust it on 70 books?

### B. Evaluation protocol

**B1.** The arXiv classified precision relies on an agent classifying each false positive. How would you make that classification reproducible and auditable?

**B2.** Is the one-to-one rectangle-overlap plus target-page match the right true-positive criterion, or should target page alone count?

**B3.** Because ground truth is author hyperref output, omissions are systematic. How should an unmatched generated link be treated statistically?

**B4.** What per-kind headline metric would you report so the easy kinds cannot mask the hard ones?

### C. Kept but unproven changes

**C1.** Continuation invariants produced no measured change. Is keeping zero-effect guards a good habit or complexity debt?

**C2.** Offset corroboration was neutral on both corpora. Same question.

**C3.** The cache key samples the head, tail and middle. Is three-region sampling principled, or would a cheap full-file hash be better?

**C4.** Which kept change would you re-examine first as a liability?

### D. Module architecture

**D1.** Now that the shared core exists, is `printed_toc.py` the right next boundary, or `extract.py`?

**D2.** Where should the evaluation harnesses live as they grow, `tools/` or inside the package?

**D3.** Does `hierarchy.py` deserve to survive as a module given its measured +0.002 level F1?

**D4.** What fixture strategy would let the pipeline run without poppler subprocesses in tests?

### E. Detection and parsing

**E1.** The two-clause gate raised ICDAR 0.422 to 0.458 but dropped Calibre 0.602 to 0.555. Is there a hybrid, such as a weighted sum with a hard floor on structural evidence, worth trying?

**E2.** Geometric detection recovered 120 of 417 undetected books. What is the most likely reason for the remaining 297?

**E3.** Range parsing is still scanned-only. Do the current Calibre numbers justify unifying it now?

**E4.** The non-ToC list guard mixes header names and content heuristics. Which signal would you trust most?

### F. link-refs

**F1.** Equation references are not detected at all. Should they be in scope?

**F2.** Page references on arXiv had 0.000 precision before the fixes and remain the weak kind. Is the page kind worth keeping?

**F3.** The bibliography detector is heuristic and English-oriented. How would you make it robust across languages?

**F4.** With classified precision at 0.988, which recall lever would you pull next?

### G. Process

**G1.** We iterate with measured batches on two corpora. What would you change in that process to reduce overfitting to them?

**G2.** Which single change from this whole iteration do you expect to matter most a year from now?

## What to produce

Write the full analysis as a Markdown document, not as a chat reply. It will be saved as `EXTERNAL-CODE-ANALYSIS-ROUND3.md` and acted on mechanically. Use this shape:

1. A short verdict on the current architecture and where the risk concentrates now.
2. One section per question group (A to G), answering each question you have an opinion on and quoting the id.
3. For every recommendation, the evidence from these documents plus the alternative you weighed against the trade-off.
4. A list of questions you could not judge without more code, naming the exact file or function you would need to see.
5. An explicit drop list, anything you believe should be removed or simplified rather than improved.

Do not restate the architecture back. Depth over breadth where they conflict.

