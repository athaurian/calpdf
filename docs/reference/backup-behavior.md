# Backup behavior

[In-place commands](glossary.md#in-place-command) share a single `book.pdf.bak` backup file alongside `book.pdf`, and the glossary lists which commands count as in-place. Passing `-o` with a different path writes to a new file and never creates or reads a `.bak` file, while an `-o` path equal to the input is treated as in-place.

## The `.bak` recovery copy

When you run an in-place command for the first time, `calpdf` copies `book.pdf` to `book.pdf.bak` through a temporary file, so a crash never installs a truncated backup. An existing backup is never overwritten.

```mermaid
flowchart TD
  A[In-place command] --> B{book.pdf exists?}
  B -- no --> M[Fail with CALPDF-E001 and suggest restore]
  B -- yes --> C{book.pdf.bak exists?}
  C -- no --> D[Create .bak from book.pdf]
  C -- yes --> E{--from-backup passed?}
  D --> F[Source is book.pdf]
  E -- yes --> G[Source is .bak]
  E -- no --> F
  F --> H[Write result to book.pdf]
  G --> H
```

Every in-place command reads the current `book.pdf` by default, so chained edits build on each other. Running `fill-form --in-place`, then `apply-toc`, then `optimize` keeps the filled form and the new bookmarks.

These commands accept `--from-backup` to read [`book.pdf.bak`](glossary.md#bak-baseline) instead:

- `replace-cover` and `set-cover`
- `optimize`
- `link-refs`

Use it when you want to re-run an experiment from the unmodified original without stacking edits. The flag warns when the backup is older than the current PDF, because edits made after the backup are then discarded.

### Missing `book.pdf`

Every in-place command fails with `CALPDF-E001` when `book.pdf` is missing, even if `book.pdf.bak` exists. The error names the backup and suggests `calpdf restore`.

### Chained in-place edits

To chain operations (`set-cover`, then `apply-toc`, then `optimize`), run them in order. Each one reads the result of the previous one. If you want a later step to start from the original instead, pass `--from-backup` on a command that supports it, or write the step to an explicit output file with `-o`.

## Overwrite protection

A command that writes to an explicit output path rejects an existing file unless `--overwrite` is passed, and the error names the path and the flag. In-place writes are not affected, since they update the PDF and keep the `.bak` recovery copy. `split-pages` applies the same rule to an existing output directory.

## Write locks

Every write operation acquires an exclusive advisory lock on the resolved target path.

- **Location and naming:** Lock files are named after the SHA-256 hash of the resolved path and stored in `$XDG_RUNTIME_DIR/calpdf-locks/` (or a per-user directory in the system temp directory). Keeping them separate prevents locks from appearing beside your PDFs or propagating through file sync.
- **Concurrency and deadlock prevention:** In-place commands keep the lock for the entire read-modify-write cycle. Commands that lock both an input and an output acquire them in sorted resolved-path order.
- **Cleanup:** Empty lock files remain on disk intentionally because unlinking an active lock file can make a waiting process and a new process lock different inodes for the same path. You can safely delete them when no `calpdf` processes are running.

## Original PDF restore

`calpdf restore book.pdf` reverts an in-place edit. It copies `book.pdf.bak` back over `book.pdf` and deletes the backup.

```bash
calpdf restore book.pdf
```

Add `--dry-run` to inspect the backup without writing. It reports:

- The backup path
- Whether the backup exists
- Its size and age

It also warns when the backup is older than the current PDF.

```bash
calpdf restore book.pdf --dry-run
```

Both the dry run and the real restore verify that the backup opens as a valid PDF and fail with `CALPDF-E003` when it is unreadable.

Pass either the PDF path (`book.pdf`) or the backup path (`book.pdf.bak`). You can also use the **Backup** tab in the [Calibre plugin](../calibre.md).
