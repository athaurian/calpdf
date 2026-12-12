# `apply-toc`

Replaces the entire [outline](../glossary.md#outline) (bookmark tree) of a PDF with the hierarchy defined in a ToC JSON file. [`export-toc`](export-toc.md) and [`enrich-toc`](enrich-toc.md) both write this format, and `apply-toc` ignores extra keys such as `confidence` and `evidence`.

```bash
calpdf apply-toc book.pdf toc.json
calpdf apply-toc book.pdf toc.json -o book-toc.pdf
```

If `-o` / `--output` is omitted, `book.pdf` is modified [in place](../glossary.md#in-place-command) (see [Backup behavior](../reference/backup-behavior.md)).

## Options

| Option                | Default  | Description                                                             |
| :-------------------- | :------- | :---------------------------------------------------------------------- |
| `-o`, `--output PATH` | In place | Write the modified PDF to `PATH` instead of overwriting the input file. |

## Validation and page labels

Before modifying the PDF, `apply-toc` validates every entry against the [ToC JSON format](../reference/toc-json-format.md):

- **`title`:** Must be a non-empty string.
- **`pageNumber`:** Must be an integer between `1` and the document's [physical page](../glossary.md#physical-page) count. Entries exported with `"pageNumber": null` are rejected until you assign a valid page number.
- **`children`:** Must be a list of nested bookmark entries.

Replacing bookmarks only updates the outline tree. Existing custom [page labels](../glossary.md#page-label) in the PDF (such as Roman numerals `i–xii` for [front matter](../glossary.md#front-matter)) are preserved intact.

## Demo

<div class="asciinema-demo" role="group" data-asciinema-cast="../../assets/casts/toc-round-trip.cast" data-asciinema-poster="npt:2" aria-label="Terminal recording of a table of contents round trip"></div>
<p class="asciinema-caption">The sample book is small, so the numbers are small too.</p>
