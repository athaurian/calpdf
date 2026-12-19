# `apply-toc`

Replaces the entire [outline](../reference/glossary.md#outline) (bookmark tree) of a PDF with the hierarchy defined in a ToC JSON file. [`export-toc`](export-toc.md) and [`enrich-toc`](enrich-toc.md) both write this format, and `apply-toc` ignores extra keys such as `confidence` and `evidence`.

```bash
calpdf apply-toc book.pdf toc.json
calpdf apply-toc book.pdf toc.json -o book-toc.pdf
calpdf apply-toc book.pdf toc.json --dry-run
```

If `-o` / `--output` is omitted, `book.pdf` is modified [in place](../reference/glossary.md#in-place-command) (see [Backup behavior](../reference/backup-behavior.md)).

An empty JSON list clears the outline. Use it when a PDF carries bookmarks you want to remove entirely:

```bash
echo '[]' > empty.json
calpdf apply-toc book.pdf empty.json
```

## Options

| Option                | Default  | Description                                                                          |
| :-------------------- | :------- | :----------------------------------------------------------------------------------- |
| `-o`, `--output PATH` | In place | Write the modified PDF to `PATH` instead of overwriting the input file.              |
| `--overwrite`         | Off      | Replace an existing output file.                                                     |
| `--dry-run`           | Off      | Validate the ToC against the document and report the result without writing the PDF. |
| `--invalidate-signatures` | Off  | Apply the ToC to a digitally signed PDF, invalidating its signatures.                |
| `-f`, `--format [text\|json]` | `text` | `json` prints a `schema_version: 1` result object for the dry run and the real run. |

## Dry run

`--dry-run` opens the same source document a real run would use, validates every entry, and prints a summary with the target path, the document page count, and the number of bookmarks. It creates no backup and writes no PDF. An empty list reports that applying it would clear the outline. With `--format json` the dry run prints the same object as a real run, with `"dry_run": true`.

## Validation and page labels

Before modifying the PDF, `apply-toc` validates every entry against the [ToC JSON format](../reference/toc-json-format.md):

- **`title`:** Must be a non-empty string.
- **`page_number`:** Must be an integer between `1` and the document's [physical page](../reference/glossary.md#physical-page) count. Entries exported with `"page_number": null` are rejected until you assign a valid page number.
- **`children`:** Must be a list of nested bookmark entries.
- **Nesting depth:** The tree may nest at most 10 levels. An entry at depth 11 is rejected.

Each error names the entry path, such as `root[0].children[1].page_number`, so a large ToC is easy to repair.

Replacing bookmarks only updates the outline tree. Existing custom [page labels](../reference/glossary.md#page-label) in the PDF (such as Roman numerals `i–xii` for [front matter](../reference/glossary.md#front-matter)) are preserved intact.

## Demo

<div class="asciinema-demo" role="group" data-asciinema-cast="../../assets/casts/toc-round-trip.cast" data-asciinema-poster="npt:2" aria-label="Terminal recording of a table of contents round trip"></div>
<p class="asciinema-caption">The sample book is small, so the numbers are small too.</p>
