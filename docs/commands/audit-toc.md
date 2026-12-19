# `audit-toc`

Ranks PDFs by how well their [bookmarks](../reference/glossary.md#outline) cover the document, so you can sort a whole library from the sparsest ToC to the richest in one run (see [Metrics](#metrics) for the scores).

```bash
calpdf audit-toc book.pdf
calpdf audit-toc ~/Calibre\ Library --min-coverage 0.1
calpdf audit-toc ~/Calibre\ Library --format json -o audit.json
```

Directories are searched recursively, and files below `--min-coverage` are flagged (`below_threshold` in JSON) and listed by default in text output. Use `--all` to show every file, and the output ranks results by coverage, then file path.

## Metrics

| Metric    | Meaning                                                                                           |
| :-------- | :------------------------------------------------------------------------------------------------ |
| `pages`   | Total pages in the PDF                                                                            |
| `bm`      | Bookmark entries, including nested ones                                                           |
| `top`     | Top-level bookmark entries                                                                        |
| `dep`     | Deepest nesting level                                                                             |
| `uniq`    | Distinct pages targeted by at least one bookmark                                                  |
| `cov%`    | `uniq / pages`, the share of pages a bookmark points at                                           |
| `/100p`   | Bookmark density, entries per hundred pages                                                       |
| `max_gap` | Largest distance between consecutive bookmark targets, with page 1 and the last page as endpoints |

## Options

| Option                        | Default | Description                                                                                                      |
| :---------------------------- | :------ | :--------------------------------------------------------------------------------------------------------------- |
| `-f`, `--format [text\|json]` | `text`  | `text` prints a ranked table of flagged files. `json` outputs every file with a summary block.                   |
| `-o`, `--output PATH`         | stdout  | Write JSON output to `PATH`. Has no effect (and prints a warning) when `--format text` is active.                |
| `--overwrite`                 | Off     | Replace an existing output file.                                                                                 |
| `--min-coverage FLOAT`        | `0.15`  | Flag files whose bookmarked pages cover less than this fraction (0-1, for example 0.15 for 15%) of the document. |
| `--all`                       | off     | List every PDF in text output instead of only the flagged ones.                                                  |
| `-j`, `--jobs INTEGER`        | `1`     | Number of PDFs audited in parallel processes.                                                                    |

## Output

With `--format json`, one object is printed:

```json
{
  "schema_version": 1,
  "summary": {
    "files": 1,
    "below_threshold": 1,
    "errors": 0,
    "median_coverage": 0.0594,
    "median_per100_pages": 9.16,
    "threshold": 0.15
  },
  "files": [
    {
      "file": "book.pdf",
      "pages": 404,
      "size_bytes": 12345678,
      "outline": { "top_level": 12, "total": 37, "max_depth": 3 },
      "targets": 37,
      "unique_targets": 24,
      "coverage": 0.0594,
      "per100_pages": 9.16,
      "first_target": 1,
      "last_target": 390,
      "max_gap": 120,
      "median_gap": 5,
      "below_threshold": true
    }
  ]
}
```

Each readable file carries the metrics from the table above plus `size_bytes`, `first_target`, `last_target`, `median_gap`, and `below_threshold`. A file that cannot be audited is recorded as `{"file": ..., "error": ...}`, and the summary counts it under `errors`. Median fields are `null` when no file was readable.

## Related

[`enrich-toc`](enrich-toc.md) proposes missing bookmarks, [`export-toc`](export-toc.md) inspects an existing outline, and [`apply-toc`](apply-toc.md) writes bookmarks back to a PDF.
