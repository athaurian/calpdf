# `link-refs`

Turns textual cross-references in a PDF into internal
[link annotations](../reference/glossary.md#link-annotation). A reference such as
`page 42`, `chapter 3`, or `fig. 7` becomes clickable and jumps to the top of
its target page. The command favors precision. It links a reference only when
it can verify the target, and it drops anything ambiguous, counting each drop
in the report.

```bash
# Write an annotated copy
calpdf link-refs book.pdf -o book-linked.pdf

# Report the links without writing anything
calpdf link-refs book.pdf --dry-run

# Annotate the input in place, keeping a .bak backup
calpdf link-refs book.pdf --in-place
```

With `--in-place`, a re-run reads the current PDF and keeps `.bak` as a recovery copy. Pass `--from-backup` to read the [`.bak` baseline](../reference/glossary.md#bak-baseline) instead. See [Backup behavior](../reference/backup-behavior.md) for the shared [in-place](../reference/glossary.md#in-place-command) backup rules.

## Requirements

`poppler` (`pdftotext`, `pdftohtml`) must be on `PATH`.

## Detected references

- **Page references** such as `page 42`, with ranges like `pp. 12-15` and
  roman forms like `page iv`.
- **Chapter and section references** such as `chapter 3`, `section 2.1`, or
  `§ 2.1`.
- **Figure, plate, and table references** such as `fig. 7`, `plate IV`, or
  `table 2`.

Bare numbers are never treated as references. Lines that are themselves
headings or [running margins](../reference/glossary.md#running-margin) are ignored, and the
detected [printed ToC](../reference/glossary.md#printed-toc) pages are skipped entirely,
which keeps a table of contents from turning into a page full of links.

## Mechanism

1. Extract the text of every page with `pdftotext -layout`.
2. Detect the printed ToC pages in the first `--pages` pages and skip them.
3. Resolve [printed page numbers](../reference/glossary.md#printed-page) with the same
   [page mapping](../reference/glossary.md#page-mapping) as [`enrich-toc`](enrich-toc.md).
   - **Page label preference:** The PDF's [page labels](../reference/glossary.md#page-label) (`/PageLabels`) are
     preferred, otherwise the offset is inferred from numbers repeated in page
     margins.
   - **Margin verification:** A margin-based mapping is accepted only when the target page carries the
     mapped number.
   - **Label trust check:** Labels are checked against the margins of evenly spaced body pages first.
     An identity map contradicted by a consistent shift, or labels that no
     sampled page confirms while three or more sampled pages disagree, are
     treated as untrusted and fall back to per-target confirmation.
4. Resolve chapter and section references against the PDF
   [outline](../reference/glossary.md#outline) first, then against heading candidates
   detected in the text.
   - **Target-page confirmation:** The heading title must be found on the target page, matching wrapped and
     hyphenated lines.
   - **Title normalization:** Title confirmation folds ligatures and typographic punctuation (Unicode NFKC),
     joins a trailing hyphen before a lowercase continuation, and treats
     arabic, roman, and English-word numbers as equivalent, so `Chapter 3`
     confirms a page that prints `CHAPTER III` or `CHAPTER THREE`.
   - **Unique outline fallback:** A unique outline entry is also accepted when its number starts a line on
     the target page next to a word of its title.
   - **Number matching:** For heading candidates, a chapter reference only matches a heading that
     names the chapter, which prevents `chapter 3` from pointing at an
     arbitrary numbered subsection. Outline entries match the reference by
     number, and a unique match is still confirmed on the target page by its
     number and a title token.
5. Resolve figure, plate, and table references only when exactly one matching
   caption line can be found.
   - **Chapter disambiguation:** A number repeated in more than one chapter is resolved when the source
     page and exactly one caption fall inside the same verified chapter
     interval.
   - **Unmatched captions:** A missing or duplicated caption is reported as unmatched, never guessed.
6. Locate each reference in the `pdftohtml` text spans to build its rectangle.
   On rotated pages the displayed coordinates are converted back to unrotated
   PDF user space.
7. Add one `/Link` annotation per reference, with a `/XYZ`
   [destination](../reference/glossary.md#destination) at the visible top of the target
   page.

## Options

| Option                        | Default    | Description                                                                                                     |
| :---------------------------- | :--------- | :-------------------------------------------------------------------------------------------------------------- |
| `-o`, `--output PATH`         | none       | Write the annotated PDF to `PATH`                                                                               |
| `--overwrite`                 | Off        | Replace an existing output file.                                                                                |
| `--in-place`                  | off        | Annotate the input PDF, keeping a `.bak` backup                                                                 |
| `--from-backup`               | off        | Read the `.bak` backup as the source instead of the current PDF                                                 |
| `--dry-run`                   | off        | Report the links without writing a PDF                                                                          |
| `-f`, `--format [json\|text]` | `json`     | `json` is machine-readable, `text` is a readable report                                                         |
| `--max-links INTEGER`         | `500`      | Maximum number of link annotations to keep. Must not be negative, and `0` keeps none.                           |
| `--pages INTEGER`             | `30`       | Leading-page window searched for ToC-like [front matter](../reference/glossary.md#front-matter). Must be positive.        |
| `--no-cache`                  | off        | Disable the extraction cache for page text and spans                                                            |
| `--cache-dir PATH`            | user cache | Store extraction artifacts in `PATH` instead of the default (see [`enrich-toc` caching](enrich-toc.md#caching)) |
| `--invalidate-signatures`     | off        | Write to a digitally signed PDF, invalidating its signatures                                                    |

One of `--output`, `--in-place` or `--dry-run` is required, which keeps the
command from modifying a file by accident. A digitally signed input is refused
before the output file is written, because new annotations invalidate the
signature. Pass `--invalidate-signatures` to write despite the invalidation.

## Output

The report is written to stdout, as JSON by default (`--format text` prints a
readable summary). Unless `--dry-run` is set, the annotated PDF is written to
the chosen destination. With `-o`, the PDF is written to that path while the
report stays on stdout, so redirect stdout to save it. The report lists every
kept link and every drop reason:

```json
{
  "schema_version": 1,
  "file": "book.pdf",
  "pages": 404,
  "toc_pages": [3, 4, 5],
  "page_mapping": { "source": "page-labels", "segments": [] },
  "stats": {
    "detected": 220,
    "resolved": 67,
    "dropped": 153,
    "dropped_by_reason": { "ambiguous-section": 151, "unverified-page": 2 },
    "written": 67,
    "max_links": 500
  },
  "links": [
    {
      "page": 10,
      "target": 41,
      "kind": "section",
      "label": "chapter",
      "text": "Chapter 2",
      "printed_page": "2",
      "resolution": "outline",
      "rect": [61.2, 700.4, 121.8, 711.9]
    }
  ],
  "warnings": [],
  "output_file": "book-linked.pdf"
}
```

`page` is the page the reference is on and `target` is the
[physical page](../reference/glossary.md#physical-page) it points to. `printed_page` is the
reference number as printed (for example `2` for `chapter 2`). A page range
such as `pp. 12-15` also carries `printed_page_end`. Page and caption links
carry an `anchor` field with the printed page token or the caption line. The `resolution`
field records the evidence behind a link:

| `resolution`      | Evidence                               |
| :---------------- | :------------------------------------- |
| `page-labels`     | The PDF's `/PageLabels`                |
| `printed-numbers` | Page numbers repeated in the margins   |
| `outline`         | A PDF outline entry                    |
| `heading`         | A heading detected in the text         |
| `caption`         | A figure, plate, or table caption line |

Every dropped reference is counted under one of these reasons:

| Reason               | Meaning                                                |
| :------------------- | :----------------------------------------------------- |
| `unmapped-page`      | The printed page number has no physical page           |
| `unverified-page`    | A page mapped, but its margin did not confirm it       |
| `self-reference`     | The link would point at its own page                   |
| `ambiguous-section`  | More than one heading shares the number                |
| `unverified-section` | The heading was not found on its target page           |
| `caption-not-found`  | No matching caption line                               |
| `ambiguous-caption`  | More than one page carries the same caption            |
| `malformed-rotation` | The page rotation is not a right angle                 |
| `no-position`        | No text rectangle was found for the reference          |
| `duplicate`          | The same rectangle and target already exist            |
| `max-links`          | The `--max-links` cap was reached                      |
| `unmapped-section`   | No heading carries that chapter or section number      |
| `unmapped-figure`    | The figure, plate, or table number could not be parsed |

## Related

[`enrich-toc`](enrich-toc.md) proposes a table of contents,
[`export-toc`](export-toc.md) shows the current outline, and
[`apply-toc`](apply-toc.md) writes bookmarks back to the PDF.
