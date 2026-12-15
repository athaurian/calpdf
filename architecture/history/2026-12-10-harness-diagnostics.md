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
