# `cascade`

Extracts a PDF through the staged cascade. Each page is profiled first, its stages are planned from the routing tier, and every stage result is cached by content and recorded in a resumable ledger. Cheap deterministic stages run first. A paid model stage runs only where the cheap path fails and a model client is available. The PDF is read and never modified.

```bash
calpdf cascade book.pdf
calpdf cascade book.pdf --tier local
calpdf cascade book.pdf --dry-run
calpdf cascade book.pdf --resume
calpdf cascade book.pdf --max-calls 50 --max-usd 1.50
calpdf cascade book.pdf --save-intermediates --ledger work/ledger.jsonl
```

## Routing

Profiling labels each page from measured signals such as text size, coverage and math density. The classes are `text`, `scan`, `mixed`, `formula`, `table` and `empty`.

A page keeps every class whose rule matches, except `empty`, which is exclusive. The plan is the union of the class rules, filtered by the tier:

| Tier       | Allowed stages                              |
| ---------- | ------------------------------------------- |
| `local`    | text-layer, segment-heuristic, ocr-local    |
| `balanced` | local plus parse                            |
| `cloud`    | balanced plus formula-vlm and segment-model |

A scan page routes to `parse` when the tier allows it, and to `ocr-local` plus `segment-heuristic` otherwise. When `parse` fails or the budget runs out, the cascade falls back to local OCR and segmentation so the page keeps its blocks.

## Budget and ledger

`--max-calls` and `--max-usd` cap the run. Every stage is checked before it runs, and a refused stage is recorded as `budget-exhausted` while the page keeps its earlier layers.

The ledger is JSON Lines and is appended under a lock. `--resume` skips stages the ledger records as complete and rebuilds their output from the cache. A truncated final line is ignored on load.

## Caching

Stage outputs are cached under a hash of the stage inputs, so a rerun costs nothing. Entries never expire, and a corrupt entry is treated as a miss with a warning.

By default the work dir is under the user cache directory, keyed by the PDF hash and name. `--ledger` places the ledger and cache elsewhere.

## Options

| Option                            | Default        | Description                                        |
| :-------------------------------- | :------------- | :------------------------------------------------- |
| `--pages TEXT`                    | all            | Pages to process, such as `1,4-6` or `9-`          |
| `--tier [local\|balanced\|cloud]` | `balanced`     | Routing tier                                       |
| `--max-calls INTEGER`             | unlimited      | Maximum stage calls for this run                   |
| `--max-usd FLOAT`                 | unlimited      | Maximum estimated spend for this run               |
| `--dry-run`                       | off            | Print the per-page plan and estimate, make no call |
| `--resume`                        | off            | Skip stages recorded as complete in the ledger     |
| `--save-intermediates`            | off            | Write per-stage documents to the work dir          |
| `--ledger PATH`                   | cache work dir | Ledger path                                        |
| `--out PATH`                      | stdout         | Output path, `-` for stdout                        |
| `--view [json\|text\|markdown]`   | `json`         | Output view                                        |

## Output

`--dry-run` prints the plan per page:

```json
{
  "tier": "balanced",
  "pages": [
    {
      "page": 1,
      "classes": ["text"],
      "quality": "good",
      "plan": ["segment-heuristic"],
      "estimate_usd": null
    }
  ]
}
```

A real run prints the extracted document in the selected view. Warnings such as `CASCADE_BUDGET_EXHAUSTED` or `CASCADE_MODEL_UNAVAILABLE` are attached to the pages they concern.

## Known limitations

Planning does not charge token or USD budgets, so the budget gate runs at execution time. A planned model stage with no wired model client is skipped with `CASCADE_MODEL_UNAVAILABLE`, and a provider model-list check is still planned work.
