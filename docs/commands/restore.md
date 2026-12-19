# `restore`

Reverts an [in-place edit](../reference/glossary.md#in-place-command) by copying the `.bak` backup over the PDF, then deleting the backup.

```bash
calpdf restore book.pdf
calpdf restore book.pdf --dry-run
```

Pass either the PDF path (`book.pdf`) or the backup path (`book.pdf.bak`).

## Options

| Option      | Default | Description                                                                              |
| :---------- | :------ | :--------------------------------------------------------------------------------------- |
| `--dry-run` | Off     | Report the backup path, existence, size, and age without restoring or deleting anything. |

## Dry run

`--dry-run` inspects the backup and prints:

- the target PDF and backup paths
- whether the backup exists
- the backup size and age
- a warning when the backup is older than the current PDF, since restoring it discards content written after the backup was made

It writes nothing and does not modify or delete the backup. A missing backup is reported and the command exits with an error, matching a real restore.

A backup that does not open as a PDF fails with `CALPDF-E003` in both the dry run and the real restore, because copying it over the PDF would corrupt the file. The backup is not modified.

## Related

[Backup behavior](../reference/backup-behavior.md) explains when `.bak` files are created and which commands read them as their baseline.
