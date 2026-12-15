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
