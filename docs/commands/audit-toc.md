# `audit-toc`

Ranks PDFs by how well their bookmarks cover the document. Each file receives a coverage score, a bookmark density, and the largest unbookmarked page span, so a whole library can be sorted from the sparsest ToC to the richest in one run.

```bash
calpdf audit-toc book.pdf
calpdf audit-toc ~/Library --min-coverage 0.1
calpdf audit-toc ~/Library --format json -o audit.json
```

Directories are searched recursively. Files below `--min-coverage` are flagged (`belowThreshold` in JSON) and listed by default in text output. Use `--all` to show every file.

## Metrics

| Metric   | Meaning                                                           |
| :------- | :---------------------------------------------------------------- |
| `pages`  | Total pages in the PDF                                            |
| `bm`     | Bookmark entries, including nested ones                           |
| `top`    | Top-level bookmark entries                                        |
| `dep`    | Deepest nesting level                                             |
| `uniq`   | Distinct pages targeted by at least one bookmark                  |
| `cov%`   | `uniq / pages`, the share of pages a bookmark points at           |
| `/100p`  | Bookmark density, entries per hundred pages                       |
| `maxGap` | Largest span of pages with no bookmark target, including the ends |

## Options

| Option                  | Default | Description                                                                                       |
| :---------------------- | :------ | :------------------------------------------------------------------------------------------------ |
| `--format [text\|json]` | `text`  | `text` prints a ranked table of flagged files. `json` outputs every file with a summary block.    |
| `-o`, `--output PATH`   | stdout  | Write JSON output to `PATH`. Has no effect (and prints a warning) when `--format text` is active. |
| `--min-coverage FLOAT`  | `0.15`  | Flag files whose bookmarked pages cover less than this fraction (0-1) of the document.            |
| `--all`                 | off     | List every PDF in text output instead of only the flagged ones.                                   |
