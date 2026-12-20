# `cascade`

Not every PDF page needs the same kind of extraction. For example, a page with a usable text layer can be read directly, whereas a scanned page needs OCR, and a page full of mathematical notation or a complicated table may need something more capable, such as a hosted model. Applying the most expensive extraction method to every page would waste _both_ time and money.

`cascade` takes a different approach. It examines the pages individually and builds an extraction plan for each one. Pages start with the cheapest available methods, moving to more expensive stages only when their content calls for them. If a local method is sufficient, there is no reason to involve a hosted model. If it isn't, the cascade can go further, provided the selected tier and available budget permit it.

This makes extraction adaptive at the page level rather than forcing an entire document through a single pipeline. Every stage result is cached, and a ledger keeps track of completed work so an interrupted run can be resumed without repeating it. Throughout the process, the original PDF remains untouched.

```bash
calpdf cascade book.pdf
calpdf cascade book.pdf --tier local
calpdf cascade book.pdf --dry-run
calpdf cascade book.pdf --resume
calpdf cascade book.pdf --max-calls 50 --max-usd 1.50
calpdf cascade book.pdf --save-intermediates --ledger work/ledger.jsonl
```

## Routing

Before extraction begins, `cascade` profiles each page. It looks at measurable characteristics such as text size, text coverage, and mathematical density to determine what kind of content the page contains.

A page can belong to several classes at once. For example, a page containing ordinary prose alongside mathematical notation may be classified as both `text` and `formula`. The available classes are:

- `text`
- `scan`
- `mixed`
- `formula`
- `table`
- `empty`

These classifications determine which extraction stages are relevant to the page. Their rules are combined to produce a plan, with one exception: `empty` is an exclusive classification.

A stage represents one step in the extraction process. It might read an existing text layer, apply local OCR, or use a model to interpret more difficult content. The selected tier determines how far the plan is allowed to go:

| Tier       | Allowed stages                                              |
| ---------- | ----------------------------------------------------------- |
| `local`    | `text-layer`, `segment-heuristic`, `ocr-local`              |
| `balanced` | All local stages, plus `parse`                              |
| `cloud`    | All balanced stages, plus `formula-vlm` and `segment-model` |

Consider a scanned page. If the selected tier permits `parse`, the page is routed through that stage. Otherwise, it receives local OCR and heuristic segmentation. If `parse` fails during execution, or the budget no longer permits it, `cascade` falls back to local OCR and segmentation. This way, a failed or unaffordable stage does not necessarily mean losing the page's extracted content.

## Keeping runs within budget

More capable extraction methods can consume provider calls and incur costs. `cascade` therefore supports two independent limits:

- `--max-calls` limits the number of stage calls.
- `--max-usd` limits the estimated expenditure for the run.

Before executing a stage, the budget gate checks whether it is permitted. If either limit would be exceeded, the stage is refused and recorded as `budget-exhausted`. The page retains whatever earlier extraction results are available.

These limits apply to execution, not planning. A dry run can show which stages are intended to run, but it does not reserve budget or guarantee that every planned stage will execute.

## Resuming interrupted work

Long extraction runs should not have to start over just because something interrupted them. `cascade` maintains a ledger to keep track of completed stages.

The ledger is an append-only JSON Lines file. Each completed stage gets its own record, written under a lock. It serves a different purpose from the cache: the ledger records what has finished, while the cache holds the actual stage outputs.

When invoked with `--resume`, `cascade` checks the ledger for completed stages and restores their results from the cache instead of calling the corresponding tools again. Work can therefore continue from the last recorded stage rather than repeating the entire extraction.

The loader also tolerates an incomplete final record. If a process is interrupted while writing the ledger, a truncated final line is ignored.

## Reusing extraction results

Each stage output is cached using a hash of its inputs. When a later run encounters the same stage with the same inputs, it can reuse the cached result instead of performing the extraction again.

Cache entries do not expire automatically. If an entry is corrupt, `cascade` treats it as a cache miss and emits a warning rather than relying on invalid data.

The cache and ledger live in the same work directory. By default, this directory is created under the user's cache directory and keyed by the PDF's hash and name. Supplying `--ledger` changes the location of the ledger and its associated cache.

## Options

| Option                            | Default        | Description                                                                           |
| :-------------------------------- | :------------- | :------------------------------------------------------------------------------------ |
| `--pages TEXT`                    | all            | Pages to process, such as `1,4-6` or `9-`                                             |
| `--tier [local\|balanced\|cloud]` | `balanced`     | Maximum extraction tier available to the run                                          |
| `--max-calls INTEGER`             | unlimited      | Maximum number of stage calls                                                         |
| `--max-usd FLOAT`                 | unlimited      | Maximum estimated expenditure                                                         |
| `--dry-run`                       | off            | Print the per-page extraction plan and estimate without executing stages              |
| `--resume`                        | off            | Skip completed stages recorded in the ledger and restore their results from the cache |
| `--save-intermediates`            | off            | Write intermediate stage documents to the work directory                              |
| `--ledger PATH`                   | cache work dir | Location of the ledger and associated cache                                           |
| `--out PATH`                      | stdout         | Output destination, use `-` for stdout                                                |
| `--view [json\|text\|markdown]`   | `json`         | Output format                                                                         |

## Output

A dry run prints the proposed extraction plan for each page, including its classifications, quality assessment, planned stages, and estimated cost.

For example:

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

A normal run produces the extracted document in the selected output format. Page-specific warnings are attached to the pages they concern. These include `CASCADE_BUDGET_EXHAUSTED` when a stage cannot proceed within the configured budget and `CASCADE_MODEL_UNAVAILABLE` when a required model client is unavailable.

## Known limitations

There are a few things to keep in mind when interpreting a plan.

First, planning does not reserve or charge token and USD budgets. Those checks happen when stages are executed, so a stage appearing in the dry-run plan is not a guarantee that it will run.

Second, model availability depends on the model client being wired into the application. If a planned model stage has no available client, it is skipped with `CASCADE_MODEL_UNAVAILABLE`.

Finally, checking which models a provider offers is still planned work.
