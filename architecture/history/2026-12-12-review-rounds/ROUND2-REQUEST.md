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
