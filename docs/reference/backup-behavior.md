# Backup behavior

[In-place commands](../glossary.md#in-place-command) ([`replace-cover`](../commands/replace-cover.md), including [`set-cover`](../commands/replace-cover.md#download-and-apply-in-one-step), [`apply-toc`](../commands/apply-toc.md), [`optimize`](../commands/optimize.md) when run without `-o` / `--output`, and [`link-refs`](../commands/link-refs.md) with `--in-place`) share a single `book.pdf.bak` backup file alongside `book.pdf`. Passing `-o` with a different path writes to a new file and never creates or reads a `.bak` file. An `-o` path equal to the input is treated as in-place.

## The `.bak` input baseline

When you run an in-place command for the first time, `calpdf` copies `book.pdf` to `book.pdf.bak`.

```mermaid
flowchart TD
  A[In-place command] --> B{book.pdf.bak exists?}
  B -- no --> C[Create .bak from book.pdf]
  B -- yes --> D{Command reads the backup?}
  D -- "yes: cover, optimize, link-refs" --> E[Source is .bak]
  D -- "no: apply-toc" --> F[Source is book.pdf, .bak kept]
  C --> G[Write the result to book.pdf]
  E --> G
  F --> G
```

On any later in-place run while `book.pdf.bak` still exists, most in-place commands read from the [`.bak` baseline](../glossary.md#bak-baseline) instead of the already-modified `book.pdf`. This lets you re-run a command with different settings (for example, testing `--fit match-width` vs `--fit fill` on a cover) without stacking edits on top of an already-altered PDF.

[`apply-toc`](../commands/apply-toc.md) is the exception. It always edits `book.pdf` itself and keeps `book.pdf.bak` as the unmodified recovery copy, because a ToC write replaces the whole [outline](../glossary.md#outline) instead of stacking on it. A second in-place `apply-toc` run builds on the first run's result.

### Missing `book.pdf`

The commands differ. The cover commands continue from `book.pdf.bak`. `optimize` and `link-refs` validate `book.pdf` first and fail. `apply-toc` stops with an error that names the backup and suggests `calpdf restore`.

### Chained in-place edits

Because the cover, `optimize`, and `link-refs` commands start from `book.pdf.bak`, running a second such command (or editing `book.pdf` in an external program) while `book.pdf.bak` exists overwrites the changes in `book.pdf` with a fresh pass from `.bak`. If `book.pdf` was modified after `book.pdf.bak`, `calpdf` prints a warning before proceeding. `apply-toc` does not read the backup, so it never triggers that warning.

To chain operations (`set-cover`, then `apply-toc`, then `optimize`):

- **Commit the current state as the new baseline:** Delete `book.pdf.bak` between steps so the next `.bak`-reading command backs up your updated PDF.
- **Write to explicit output files:** Pass `-o` to each step.

Two cover commands in a row still need the delete between them. `apply-toc` itself does not require it, but a `.bak`-reading command after it does.

## Original PDF restore

`calpdf restore book.pdf` reverts an in-place edit. It copies `book.pdf.bak` back over `book.pdf` and deletes the backup.

```bash
calpdf restore book.pdf
```

Pass either the PDF path (`book.pdf`) or the backup path (`book.pdf.bak`). You can also use the **Backup** tab in the [Calibre plugin](../calibre.md).
