# `export-toc`

Exports a PDF's [outline](../reference/glossary.md#outline) (bookmark tree) as JSON (for editing and re-applying with [`apply-toc`](apply-toc.md)) or as an indented terminal tree.

```bash
# Write editable ToC JSON to a file
calpdf export-toc book.pdf -o toc.json

# Inspect the bookmark hierarchy in the terminal
calpdf export-toc book.pdf --format tree
```

## Options

| Option                        | Default | Description                                                                       |
| :---------------------------- | :------ | :-------------------------------------------------------------------------------- |
| `-o`, `--output PATH`         | stdout  | Write JSON output to `PATH`. Ignored with a warning when `--format tree` is used. |
| `--overwrite`                 | Off     | Replace an existing output file.                                                  |
| `-f`, `--format [json\|tree]` | `json`  | Output format. `apply-toc` consumes the `json` form.                              |

## Page numbers and broken bookmarks

- **1-indexed physical pages:** `page_number` always refers to the [physical page](../reference/glossary.md#physical-page) index starting at `1`, regardless of Roman numerals or custom reader [page labels](../reference/glossary.md#page-label) (`i`, `ii`, `A-1`). See [ToC JSON format](../reference/toc-json-format.md).
- **Unlinked bookmarks (`page_number: null`):** If the source PDF has a bookmark with no [destination](../reference/glossary.md#destination) page, `export-toc` preserves it with `"page_number": null`. You must replace `null` with an integer page number before running [`apply-toc`](apply-toc.md).

## PDFs without bookmarks

Exporting JSON from a PDF without bookmarks writes an empty list (`[]`), which you can populate and apply:

```bash
calpdf export-toc book.pdf -o toc.json
# Edit toc.json to add {"title": "...", "page_number": 1, "children": []} entries
calpdf apply-toc book.pdf toc.json
```
