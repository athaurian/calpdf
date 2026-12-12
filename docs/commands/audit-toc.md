# `audit-toc`

Ranks PDFs by how well their [bookmarks](../glossary.md#outline) cover the document, so you can sort a whole library from the sparsest ToC to the richest in one run (see [Metrics](#metrics) for the scores).

```bash
calpdf audit-toc book.pdf
calpdf audit-toc ~/Calibre\ Library --min-coverage 0.1
calpdf audit-toc ~/Calibre\ Library --format json -o audit.json
```

Directories are searched recursively. Files below `--min-coverage` are flagged (`belowThreshold` in JSON) and listed by default in text output. Use `--all` to show every file. The output ranks results by coverage, then file path.

## Metrics

| Metric   | Meaning                                                                                           |
| :------- | :------------------------------------------------------------------------------------------------ |
| `pages`  | Total pages in the PDF                                                                            |
| `bm`     | Bookmark entries, including nested ones                                                           |
| `top`    | Top-level bookmark entries                                                                        |
| `dep`    | Deepest nesting level                                                                             |
| `uniq`   | Distinct pages targeted by at least one bookmark                                                  |
| `cov%`   | `uniq / pages`, the share of pages a bookmark points at                                           |
| `/100p`  | Bookmark density, entries per hundred pages                                                       |
| `maxGap` | Largest distance between consecutive bookmark targets, with page 1 and the last page as endpoints |

## Options

| Option                        | Default | Description                                                                                                      |
| :---------------------------- | :------ | :--------------------------------------------------------------------------------------------------------------- |
| `-f`, `--format [text\|json]` | `text`  | `text` prints a ranked table of flagged files. `json` outputs every file with a summary block.                   |
| `-o`, `--output PATH`         | stdout  | Write JSON output to `PATH`. Has no effect (and prints a warning) when `--format text` is active.                |
| `--min-coverage FLOAT`        | `0.15`  | Flag files whose bookmarked pages cover less than this fraction (0-1, for example 0.15 for 15%) of the document. |
| `--all`                       | off     | List every PDF in text output instead of only the flagged ones.                                                  |
| `-j`, `--jobs INTEGER`        | `1`     | Number of PDFs audited in parallel processes.                                                                    |

## Related

[`enrich-toc`](enrich-toc.md) proposes missing bookmarks, [`export-toc`](export-toc.md) inspects an existing outline, and [`apply-toc`](apply-toc.md) writes bookmarks back to a PDF.
