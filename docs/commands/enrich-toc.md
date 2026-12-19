# `enrich-toc`

Proposes a table of contents for a PDF from the PDF's own content. The command
reads the printed contents pages, maps their page numbers to
[physical pages](../reference/glossary.md#physical-page), finds headings in the text
layout, and reconciles the two into a confidence-scored ToC. The PDF is never
modified.

```bash
# Propose a ToC as JSON on stdout
calpdf enrich-toc book.pdf

# Write the proposed ToC to a file, then apply it
calpdf enrich-toc book.pdf -o toc.json
calpdf apply-toc book.pdf toc.json

# Keep the existing outline and only fill in missing entries
calpdf enrich-toc book.pdf --only-missing -o toc.json

# Ignore the printed ToC and propose headings only
calpdf enrich-toc book.pdf --headings-only -o toc.json

# Human-readable report
calpdf enrich-toc book.pdf --format text
```

## Requirements

`poppler` (`pdftotext`, `pdftohtml`) must be on `PATH`. The command reports which
tool is missing instead of failing obscurely.

## Options

| Option                        | Default    | Description                                                                                        |
| :---------------------------- | :--------- | :------------------------------------------------------------------------------------------------- |
| `-o`, `--output PATH`         | stdout     | Write output to `PATH`. Ignored with a warning for `--format text`                                 |
| `--overwrite`                 | Off        | Replace an existing output file.                                                                   |
| `-f`, `--format [json\|text]` | `json`     | `json` is apply-toc compatible, `text` is a readable report                                        |
| `--only-missing`              | off        | Keep the existing [outline](../reference/glossary.md#outline) and add only entries it does not already cover |
| `--merge-tolerance INTEGER`   | `2`        | Page slack for deciding an entry is already covered by the outline                                 |
| `--headings-only`             | off        | Ignore the printed ToC and build the ToC from detected headings only                               |
| `--min-confidence FLOAT`      | `0.8`      | Drop entries below this confidence (0-1)                                                           |
| `--max-depth INTEGER`         | `3`        | Maximum nesting depth of the proposed ToC                                                          |
| `--pages INTEGER`             | `30`       | Size of the leading-page ToC search window                                                         |
| `--no-cache`                  | off        | Disable the extraction cache for page text and spans                                               |
| `--cache-dir PATH`            | user cache | Store extraction artifacts in `PATH` instead of the default cache                                  |

## Output

JSON output is a list of ToC entries in the same format as
[`export-toc`](export-toc.md), with extra keys that `apply-toc` ignores:

```json
[
  {
    "title": "1 Fundamentals",
    "page_number": 17,
    "children": [],
    "confidence": 0.9898,
    "level_confidence": 0.95,
    "evidence": {
      "printed_page": "3",
      "printed_page_end": null,
      "page_mapping": "page-labels",
      "heading_page": 17,
      "page_distance": 0,
      "title_similarity": 1.0,
      "level_source": "toc-prefix",
      "provenance": "reconciled_confirmed",
      "calibration_bucket": 0,
      "body_confirmed": true
    }
  }
]
```

- `page_number` is always a physical page, counting from 1.
- `confidence` is between 0 and 1. It estimates the precision of the entry's
  provenance tier and calibration bucket, and it is the only score
  `--min-confidence` gates.
- `level_confidence` is between 0 and 1. It estimates the reliability of the
  nesting depth and is never used to prune.
- `evidence` records the printed page token, how it was mapped, the matched
  heading page, the page distance, and the title similarity.
- `evidence.provenance` names the confidence tier and
  `evidence.calibration_bucket` its bucket inside that tier.
- **`evidence.level_source`:** Names the signal that set the level (`toc-global`,
  `toc-prefix`, `toc-indent`, `heading-tier`, `heading-only`, or
  `subtree-numbering`).
- `evidence.recovery` appears only on entries recovered after reconciliation
  and names the origin (`toc_matched` or `toc_unmatched`), the reason
  (`mapped-page` or `bracket-interpolation`), and the target page.
- `evidence.subtree` appears only on induced sub-entries and names the parent
  title and page, the section number and the font tier.

The pipeline report stats carry `stats.gate_filtered`, the count of candidate
entries dropped by the `--min-confidence` gate in the same pass. The count is
computed during pruning in that pass, so one run reports the exact number of
candidates the gate removed.

A printed-ToC entry that the threshold would drop can still be recovered when
its target page and verbatim title are corroborated, and its confidence is
raised to at least 0.8.
The default threshold keeps the calibrated buckets whose measured precision
clears 0.8, which favors precision over recall. Lower thresholds admit buckets
with less reliable provenance.

### Existing outline merge

With `--only-missing`, existing entries are kept and rebuilt in page order.
Existing entries without a page target are dropped because `apply-toc` requires
an integer page. `--merge-tolerance` sets the number of pages of slack that count
as already covered, and `0` requires the exact page. The value must be zero or
positive.

## Caching

Page text, parsed spans and the word boxes used by geometric ToC detection are
cached by PDF content hash, poppler version and cache schema version, which
lets repeated runs over the same books skip extraction entirely. The default location is `$XDG_CACHE_HOME/calpdf` (or
`~/.cache/calpdf`), overridable with `CALPDF_CACHE_DIR` or `--cache-dir`. Use
`--no-cache` to bypass it.

## Mechanism

1. Extract the text of every page with `pdftotext -layout`.
2. Detect the [printed ToC](../reference/glossary.md#printed-toc) pages in the first
   `--pages` pages.

   - **Main signals:** entry-like line density and an aligned number column.
     [Dot leaders](../reference/glossary.md#dot-leader) are optional.
   - **Continuation pages:** appended while they carry a `Contents` header or
     continue the same page-number sequence. One
     [roman-to-arabic page-number reset](../reference/glossary.md#roman-to-arabic-reset) is
     allowed.
   - **End of the run:** a continuation page that opens a body section, starts a
     non-ToC list, or reads like an index (comma-separated multi-page lists or
     alphabetical non-monotonic entries).
   - **Rejected on the [scanned path](#scanned-books-and-ocr-text-layers):**
     pages headed by a list of illustrations, plates, figures, tables, maps,
     diagrams, an index, or errata, because those lists look like a ToC to a
     density score.
   - **Right-margin numbers on the scanned path:** accepted by
     [longest increasing subsequence](../reference/glossary.md#lis) coverage of at least
     0.85 with four points and one roman-to-arabic reset allowed. Tokens outside
     that subsequence are masked as OCR misreads.

3. Parse entries into a title, a [printed page](../reference/glossary.md#printed-page)
   number, and a nesting level.

   - **Joined lines:** multi-line entries are joined, and so are entries whose
     number is on its own line.
   - **Two-column pages:** a ToC page whose span geometry shows a vertical
     whitespace river or two separated right-aligned number columns is split
     into its left and right text streams, and the left column is parsed before
     the right. Both halves must carry titles and page numbers, so a
     single-column page whose right half is only the number column is never
     split.
   - **Scanned books:** a trailing page range such as `1-33` or `iv-viii` is kept
     as one entry. The range start is the printed page, and the end is recorded.
   - **Nesting levels:** the [global hierarchy pass](#global-hierarchy-pass)
     below refines them.

4. Map printed page numbers to physical pages.

   - **Preferred source:** the PDF's [`/PageLabels`](../reference/glossary.md#page-label),
     after a sampled check against margin numbers.
   - **Ignored labels:** a trivial identity map contradicted by a consistent
     non-zero shift, or labels contradicted by at least three sampled pages
     while none confirm, are ignored with a warning.
   - **Fallback:** the offset is inferred from pages whose header or footer
     repeats the printed number.
   - **Clustering:** offsets are clustered with a gap tolerance, which keeps a
     missing margin number from splitting a long segment, and each
     [segment](../reference/glossary.md#offset-segment) requires at least three supporting
     pages.
   - **Overlapping spans:** segments whose physical spans overlap must keep
     printed numbers increasing, with at most one roman-to-arabic
     [front-matter](../reference/glossary.md#front-matter) transition.
   - **Restarted numbering:** a chapter that restarts its numbering in a
     disjoint span keeps its own segment, which keeps roman front matter and
     restarted numbering consistent.

5. Extract heading candidates from `pdftohtml -xml` spans. Each candidate is
   scored from typographic and layout features.

   - **Font size:** against the body size.
   - **Boldness:** whether the span uses a bold font.
   - **Local maximum:** a locally maximal size.
   - **Numbering prefix:** a leading number such as `1.2`.
   - **Line shape:** a short standalone line.

6. Reconcile each ToC entry with the best heading using normalized title
   similarity (trigram [Dice](../reference/glossary.md#dice)) plus page proximity. The
   matched entry then enters the provenance-tiered confidence model in the next
   section.

   A printed-ToC record that the confidence gate would drop receives one
   corroboration path before pruning. It is recovered only when all of these
   locks are satisfied:

   - **Verified target page:** Its target page is mapped through `/PageLabels` or a header/footer
     segment. Otherwise its printed page must lie strictly inside a monotonic
     bracket of two mapped, verbatim-confirmed sibling entries with a
     consistent offset, which makes the interpolation unique.
   - **Full title match:** Every significant title token, at least three of them,
     appears together in one line or a two-line window of the target page text.
     The corroboration floor is two significant tokens matching at least 80%,
     and recovery requires every significant token.
   - **No duplicate:** No already kept entry duplicates it on the same page.

   Recovery has these limits:

   - **Never recovered:** merged multi-column rows, caption, or environment
     labels, and metadata lines.
   - **Recovered entries:** raised to at least 0.8 and given an
     `evidence.recovery` block that names the origin and reason.
   - **Container entries:** a recovered structural container adopts the following
     sibling entries, so chapters that the printed ToC lists beside a part are
     nested under it.
   - **Everything else:** stays dropped exactly as before.

### Provenance-tiered confidence

The [confidence](../reference/glossary.md#confidence) is not one linear score across
every source. Entries are first partitioned into
[provenance](../reference/glossary.md#provenance) tiers, because their measured base
rates differ by two orders of magnitude, and each tier is calibrated
separately.

| Tier                            | Evidence                                                                                                                     |
| :------------------------------ | :--------------------------------------------------------------------------------------------------------------------------- |
| `reconciled_confirmed`          | printed ToC, mapped page, and the title is confirmed on that page                                                            |
| `reconciled_mapped`             | printed ToC with a verified page-label or printed-number mapping, without body confirmation                                  |
| `snapped_consistent`            | line-matched printed ToC entry within two pages of the book's median ToC-to-body offset, or bracketed by consistent siblings |
| `snapped_isolated`              | line-matched printed ToC entry with no consistent offset and no bracket                                                      |
| `heading_cohort_digital`        | born-digital typographic heading in a font tier at book cadence (0.02 to 0.5 headings per page)                              |
| `heading_fallback_structured`   | degenerate text heading in a monotonic numbered run of three or more members                                                 |
| `heading_fallback_unstructured` | isolated degenerate heading, hard-capped below 0.5                                                                           |

Inside a tier the model scores only features measured monotone in that tier,
in coarse buckets. Reconciled entries use title similarity, snapped entries use
offset residual and bracket status, and heading entries use numbered status and
sequence run length. Each bucket carries an empirical precision estimate
shrunk toward the tier prior, fitted with five-fold book-grouped
[cross-validation](../reference/glossary.md#cross-validation) on the
[dev split](../reference/glossary.md#dev-split). No global regression is fitted.

[`level_confidence`](../reference/glossary.md#level-confidence) is high for explicit
numbering or a global ToC skeleton, medium for an indent or font tier, and low
for a fallback or a level clamped by `--max-depth`.

### Global hierarchy pass

The parser assigns levels one line at a time. When the parsed ToC has a global
[skeleton](../reference/glossary.md#skeleton), a second pass maps each entry signature to
one depth and repairs the sequence.

**Signature.** Each entry is reduced to five signals:

| Signal           | Values                                                                       |
| :--------------- | :--------------------------------------------------------------------------- |
| keyword class    | `Part`, `Book`, `Chapter`, `Section`, `Appendix`, front or back matter, none |
| numbering schema | roman, arabic, dotted two levels, dotted three levels, alphabetic, none      |
| letter case      | upper, title, lower                                                          |
| x band           | 1D gap cluster over span left edges on the ToC pages                         |
| font tier        | 1D gap cluster over span sizes                                               |

A missing edge is estimated from the character indent.

**Precedence.** Adjacent entries produce parent-child hints from the x band,
the structural order `Part > Chapter > two-level number > three-level number`
and container keywords. A class takes the majority of its local
levels when that majority is strong (at least five members and 90 percent
agreement) and keeps the per-entry level otherwise. A dotted `Section n.m`
label is always at least second level.

**[Sentinels](../reference/glossary.md#sentinel).** `Preface`, `Introduction`,
`Appendix`, `Bibliography`, and `Index` at a document boundary are anchored to
the top chapter level, so they never nest under the last subsection of the
final chapter. A sentinel inside the body, such as an `Introduction` section
under Chapter 1, is left where it is.

**Monotonic levels.** The sequence is normalized to tree depths. No step
descends by more than one level, and an entry that pops back to a shallower
depth returns there instead of staying at a clamped level.

A ToC has a skeleton when its numbering implies at least two depths, or when
it has more than one x band and at least one observed parent-child hint.
Without a skeleton the per-entry levels are kept unchanged. Entries processed
by this pass report `level_source` `toc-global` in the JSON evidence.

### Chapter-bounded subtree induction

On born-digital books with a parsed printed ToC, the proposed tree can be
extended with body sub-headings that the printed ToC omits. Each kept chapter
entry opens an interval `[P_k, P_{k+1})`, and a numbered heading is attached
beneath its chapter only when all three locks are satisfied:

- **One document-wide font tier:** The heading's font tier must sit strictly
  below the matched parent heading and strictly above body text, and the same
  tier must recur in at least three chapters. Only one tier is used per
  document.
- **Anchored, monotonic numbering:** The heading number must extend the
  parent's number (`k.1`, `k.2`, or `k.m.1`) and must increase through the
  interval. A `k.m.1` entry is accepted only when `k.m` exists or is accepted
  in the same chapter, and the printed ToC already shows three-level numbering
  there.
- **No caption or environment label:** Lines that name a caption or a
  numbered environment are rejected, and so are entries inside an exercises or
  problems block.

Accepted headings are attached as children of their parent entry. They
respect `--max-depth` and are skipped when the same number or the same title on
the same page is already proposed. Induced entries carry the subtree-numbering
[calibration bucket](../reference/glossary.md#calibration-bucket) (`confidence` 0.972)
and an `evidence.subtree` block.

### Scanned books and OCR text layers

Scanned books can carry an [OCR](../reference/glossary.md#ocr)
[text layer](../reference/glossary.md#text-layer) whose spans have no usable typography,
such as one span per word with a different size, a single font family, or no
bold runs at all. A PDF that yields no text spans from `pdftohtml` while
`pdftotext` still sees text takes the same path. When the span typography is
degenerate, three fallbacks take over automatically, leaving born-digital
behavior unchanged:

- **Line matching for printed ToC entries:** The mapped page is only a hint.
  Every page within about ten pages of a candidate mapping is searched for a
  line, or a short run of lines, that contains the entry's significant words.
  Rare words count more than common ones, and both the `/PageLabels` mapping
  and the header or footer offset mapping are candidate centers. An entry is
  kept only when the best line scores high enough, and its page becomes that
  line's page. Weak entries are dropped, because a wrong page is worse than a
  missing entry.
- **Text-based heading candidates:** Headings are recognized from line text
  instead. The signals are chapter, part, or section labels and numbered
  prefixes such as `1.2`. Short standalone all-caps lines also count. Repeated
  [running margins](../reference/glossary.md#running-margin) (with their page number
  ignored), dotted ToC lines, and bare page numbers are excluded.
  Up to two following all-caps lines are joined, so a heading split over two
  or more lines stays whole. Joining stops at a standalone page number or at
  a new `CHAPTER`, `SECTION`, or `PART` prefix. That keeps a running header
  out of the heading.
- **Geometric ToC detection:** When the line-density detector finds no printed
  ToC, the analysis uses word geometry instead. Word boxes are read from the
  cached spans, or from `pdftotext -bbox` over the front-matter window when
  `pdftohtml` drops the invisible OCR text layer. A page is ToC evidence when right-aligned page
  numbers cluster on a common right edge and increase down the page. A fuzzy
  `Contents` heading, tolerant to OCR errors and letter-spaced forms such as
  `C O N T E N T S`, and increasing chapter ordinal runs strengthen the
  evidence. Consecutive pages continue the same ToC while the number sequence
  keeps increasing. Wrapped titles are grouped into one entry by hanging-indent
  left edges and vertical gaps instead of by newline alone.

### Heading-only mode

When no printed ToC is found, only headings are proposed, and a warning says
so. `--headings-only` selects that path explicitly.

The heading path builds a tree from page order, font-size tiers and numbering
prefixes. Only the largest tiers, up to `--max-depth`, are used, with a
numbering prefix taking precedence when it fits.

Every entry is checked against the extracted text of its own page, and a
heading not found in it is dropped. One heading per page and level is kept,
the highest scoring one.

## Related

[`audit-toc`](audit-toc.md) ranks bookmark coverage, [`export-toc`](export-toc.md)
shows the current outline, and [`apply-toc`](apply-toc.md) writes a ToC back to
the PDF.
