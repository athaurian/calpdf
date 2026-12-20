# Corrections

Extraction is not the final word on a document. OCR can mistake a character, a formula can be misread, and a block can end up in the wrong place. These errors need to be corrected, but correcting them should never mean losing sight of what the extractor originally produced.

`calpdf` treats corrections as a history of changes, not edits to an existing document. The `patch` command creates, applies, and reverts changes. The `review` command accepts or rejects proposed changes and manages the document's approval state. Together, they provide a way to improve an extraction without erasing its history.

At the center of this system is the patch, an immutable JSON record containing typed operations, each with the exact values before and after the change. Applying a patch produces a new document state. The original extraction remains intact, and every subsequent correction is recorded rather than written over the previous one.

Corrections operate on calpdf's document model, not on the PDF itself. The model represents the extracted document as pages and blocks, with text arranged in reading order. The PDF remains the original source, whereas the document model is where corrections take effect.

```bash
calpdf patch book.pdf --list
calpdf patch book.pdf --patch fix.json
calpdf patch book.pdf --apply patch-0001-3fa9c2d1
calpdf patch book.pdf --revert patch-0001-3fa9c2d1
calpdf patch book.pdf --diff

calpdf review .calpdf/book --accept patch-0002-9b1c0d2e
calpdf review .calpdf/book --reject patch-0003-77aa10cc --reason "wrong page"
calpdf review .calpdf/book --approve
calpdf review .calpdf/book --reopen
```

## A separate home for corrections

Corrections need somewhere to live without interfering with the source PDF. When given a PDF path, either command opens or creates a correction workdir beside it, at `.calpdf/<stem>/`.

This directory holds the original extraction, the current document, and the complete history of changes:

| File            | Contents                                              |
| :-------------- | :---------------------------------------------------- |
| `base.json`     | Original extracted document and replay origin         |
| `document.json` | Current document state                                |
| `patches.jsonl` | Immutable patch records, one per line                 |
| `events.jsonl`  | Immutable status transitions, one per line            |
| `chain.json`    | Current chain snapshot, rebuildable from the two logs |

The distinction between the original extraction and the current document matters. `base.json` is the starting point for reconstruction. The patch and event logs describe everything that happened afterward, and `chain.json` is the resulting snapshot.

In other words, the current document is not the only record of the work. The history is sufficient to reconstruct it. Because `chain.json` is derived from the logs, it can be deleted and rebuilt by the next command without losing correction history.

The logs also have defined recovery behavior. A truncated final line is discarded with a warning, since it may have resulted from an interrupted write. An unreadable line anywhere earlier in a log is an error.

## Describing a correction

A patch is a collection of typed operations against the document model. You can provide one as a JSON list of operations or as an object containing `operations`, with optional `author` and `reason` metadata.

For example, the following patch corrects a misread heading:

```json
{
  "author": { "kind": "human", "name": "ada" },
  "reason": "The heading was misread",
  "operations": [
    {
      "op": "replace_text",
      "target": "doc-5f25f97604e682d3:p0001/b3",
      "before": "lntroduction",
      "after": "Introduction"
    }
  ]
}
```

The `author` field identifies the source of the correction. Its `kind` is one of `human`, `model`, or `stage`. The `name` field identifies the author. The `reason` field provides context for the change.

Each operation identifies a target and describes the expected previous value and its replacement. The available operations are:

| Operation      | Fields                      |
| :------------- | :-------------------------- |
| `replace_text` | `target`, `before`, `after` |
| `set_kind`     | `target`, `before`, `after` |
| `set_bbox`     | `target`, `before`, `after` |
| `set_formula`  | `target`, `before`, `after` |
| `delete_block` | `target`, `before`          |
| `insert_block` | `target`, `after`, `index`  |
| `move_block`   | `target`, `before`, `after` |

A target identifies a page and block using the form `<page id>/<block id>`. For `insert_block`, the target is a page ID instead.

The `before` value is more than descriptive metadata. It is a precondition: it must match the current document exactly when the patch is applied. If the document has changed since the patch was written, the operation is refused as stale rather than applied against an unexpected state.

This protects the document from a particularly troublesome class of errors: a correction that was valid when proposed but no longer describes the content it intends to change. A patch must match the document it is being applied to, not merely resemble an earlier version of it.

## The review and application lifecycle

Not every correction should take effect immediately. A human-authored patch can be applied directly, but a model-authored patch must first pass through review.

Every patch begins in the `proposed` state. From there, its path depends on who authored it:

- **Human patches** can be applied directly with `patch --apply`.
- **Model patches** must first be accepted with `review --accept`. Only then can `patch --apply` execute them.

This distinction keeps generated corrections separate from verified changes. A model can suggest an edit, but its suggestion does not become part of the document merely because it exists.

Review is also not limited to approving changes. A proposed patch can be rejected with `review --reject`, optionally recording an explanation through `--reason`. Rejected patches remain in the history permanently, but are skipped during replay. The record therefore preserves both the corrections that were made and the proposals that were considered but declined.

Reverting a change does not erase its history either. Only the head patch can be reverted, preserving the ordering of the correction chain.

The document itself has a separate approval lifecycle:

1. A newly extracted document begins in the `extracted` state.
2. Applying its first patch moves it to `corrected`.
3. Running `review --approve` moves the corrected document to `approved`.
4. Running `review --reopen` returns an approved document to the `corrected` state.

Patch review and document approval serve different purposes. Accepting a patch authorizes a proposed change to be applied. Approving the document indicates that the corrected result has passed review. Keeping these states separate makes it possible to track individual editing decisions without confusing them with the status of the document as a whole.

## Options

The correction workflow is divided between two commands, each responsible for a different part of the process.

### `patch`

| Option         | Default | Description                          |
| :------------- | :------ | :----------------------------------- |
| `--patch PATH` | none    | Append a patch from a JSON file      |
| `--list`       | off     | List the patch log                   |
| `--apply ID`   | none    | Apply a patch by ID                  |
| `--revert ID`  | none    | Revert the head patch by ID          |
| `--diff`       | off     | Print every operation and event      |
| `--json`       | off     | Print the log and chain as JSON      |
| `--out PATH`   | none    | Write the current document to a file |
| `--overwrite`  | off     | Replace an existing `--out` file     |

### `review`

| Option          | Default | Description                                      |
| :-------------- | :------ | :----------------------------------------------- |
| `--accept ID`   | none    | Accept a proposed patch                          |
| `--reject ID`   | none    | Reject a patch, can be accompanied by `--reason` |
| `--reason TEXT` | none    | Record the reason for rejecting a patch          |
| `--approve`     | off     | Approve the corrected document                   |
| `--reopen`      | off     | Reopen an approved document                      |

The two commands deliberately separate changing the document from making decisions about proposed changes as follows:

- `patch` manages the correction history and its application.
- `review` manages the decisions that govern which changes may proceed and whether the resulting document is approved.
