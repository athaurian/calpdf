# `search`

Finds text in a PDF's [text layer](../reference/glossary.md#text-layer) and reports each match with its page, character offsets, matched text, and a context snippet. Matches from every page are returned in page order.

```bash
calpdf search book.pdf --query "chapter"
calpdf search book.pdf --query "chapter" --format text
calpdf search book.pdf --query "\d+\.\d+" --regex --pages 1-20
calpdf search book.pdf --query "Figure" --case-sensitive --max-results 50
```

Page text is extracted with `pdftotext`, which requires `poppler` on `PATH`. A scanned page with no text layer returns nothing, so run [`ocr`](ocr.md) first to read those pages.

## Matching

- `--query` is literal text unless `--regex` is given.
- Matching ignores case unless `--case-sensitive` is given.
- Whitespace is collapsed before matching, so a query can span a line break. Offsets count characters in the collapsed page text.
- Matches do not overlap. After a match the search continues at its end.
- A regular expression that runs past the match timeout stops with an error instead of hanging the command.

## Options

| Option                        | Default  | Description                                                      |
| :---------------------------- | :------- | :--------------------------------------------------------------- |
| `-q`, `--query TEXT`          | required | Text or regular expression to find                               |
| `--regex`                     | off      | Treat `--query` as a regular expression                          |
| `--case-sensitive`            | off      | Match letter case exactly                                        |
| `--pages TEXT`                | all      | Pages to search, such as `1,4-6` or `9-`                         |
| `--context INTEGER`           | `80`     | Characters of context on each side of a match                    |
| `--max-results INTEGER`       | `200`    | Stop once the match count reaches this limit and set `truncated` |
| `-f`, `--format [json\|text]` | `json`   | Output format                                                    |

## Output

```json
{
  "schema_version": 1,
  "file": "book.pdf",
  "query": "chapter",
  "options": {
    "regex": false,
    "case_sensitive": false,
    "pages": null,
    "context": 80,
    "max_results": 200
  },
  "matches": [
    {
      "page": 3,
      "start": 120,
      "end": 127,
      "text": "Chapter",
      "context": "Contents Chapter 1 The beginning"
    }
  ],
  "truncated": false,
  "warnings": []
}
```

- `matches` contains one record per match, ordered by page and then by `start`.
- `page` is the 1-based page number, and `start` and `end` are character offsets in the collapsed page text.
- `text` is the matched text and `context` is the surrounding snippet.
- `truncated` is `true` when the document has more matches than the `--max-results` limit.
- `warnings` reports a missing text layer, with a hint to run `ocr`.

Text output prints `p. N [start-end]` for each match, followed by its context line.

## Related

[`ocr`](ocr.md) builds a text layer for scanned pages, and [`annotations`](annotations.md) lists the notes and links attached to pages.
