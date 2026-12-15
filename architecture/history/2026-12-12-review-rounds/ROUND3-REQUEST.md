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
