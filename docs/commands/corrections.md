# Corrections

Two commands manage the correction workflow: `patch` creates, applies and reverts audited edits, and `review` decides their status. The document model is never edited in place. A patch is an immutable JSON record of typed operations with exact before and after values, and each apply returns a new document.

```bash
calpdf patch book.pdf --list
calpdf patch book.pdf --patch fix.json
calpdf patch book.pdf --apply patch-0001-3fa9c2d1
calpdf patch book.pdf --revert patch-0001-3fa9c2d1
calpdf patch book.pdf --diff
calpdf review book.pdf.calpdf --accept patch-0002-9b1c0d2e
calpdf review book.pdf.calpdf --reject patch-0003-77aa10cc --reason "wrong page"
calpdf review book.pdf.calpdf --approve
calpdf review book.pdf.calpdf --reopen
```

## The workdir

A PDF argument opens or creates a correction workdir at `.calpdf/<stem>/` beside it. The workdir holds:

| File            | Contents                                                  |
| :-------------- | :-------------------------------------------------------- |
| `base.json`     | The extracted document, the replay origin                 |
| `document.json` | The current document                                      |
| `patches.jsonl` | Immutable patch records, one per line                     |
| `events.jsonl`  | Immutable status transitions, one per line                |
| `chain.json`    | The current chain snapshot, rebuildable from the two logs |

`chain.json` can be deleted at any time, and the next command rebuilds it from `patches.jsonl` and `events.jsonl`. A truncated final log line is discarded with a warning, and any earlier unreadable line is an error.

## Patch files

`--patch` accepts a JSON list of operations, or an object with `operations`, an optional `author` (`{"kind": "human" | "model" | "stage", "name": "..."}`) and an optional `reason`.

The operations are:

| Operation      | Fields                               |
| :------------- | :----------------------------------- |
| `replace_text` | `target`, `before`, `after`          |
| `set_kind`     | `target`, `before`, `after`          |
| `set_bbox`     | `target`, `before`, `after`          |
| `set_formula`  | `target`, `before`, `after`          |
| `delete_block` | `target`, `before`                   |
| `insert_block` | `target` (page id), `after`, `index` |
| `move_block`   | `target`, `before`, `after`          |

`target` is `<page id>/<block id>`. Before values must match the current document exactly, or the patch is refused as stale.

## Status

A patch starts `proposed`, a human patch applies directly, and a model patch must be accepted with `review --accept` before `patch --apply` runs it. Rejected patches stay in the log forever and are skipped on replay, and only the head patch can be reverted.

The document moves `extracted` to `corrected` on the first apply, `corrected` to `approved` with `review --approve`, and back with `--reopen`.

## Options

### `patch`

| Option         | Default | Description                      |
| :------------- | :------ | :------------------------------- |
| `--patch PATH` | none    | Append a patch from a JSON file  |
| `--list`       | off     | List the patch log               |
| `--apply ID`   | none    | Apply a patch by id              |
| `--revert ID`  | none    | Revert the head patch by id      |
| `--diff`       | off     | Print every operation and event  |
| `--json`       | off     | Print the log and chain as JSON  |
| `--out PATH`   | none    | Write the current document here  |
| `--overwrite`  | off     | Replace an existing `--out` file |

### `review`

| Option          | Default | Description                      |
| :-------------- | :------ | :------------------------------- |
| `--accept ID`   | none    | Accept a proposed patch          |
| `--reject ID`   | none    | Reject a patch, with `--reason`  |
| `--reason TEXT` | none    | Reason recorded with a rejection |
| `--approve`     | off     | Approve the corrected document   |
| `--reopen`      | off     | Reopen an approved document      |
