<div align="center">
<img src="docs/favicon.svg" alt="calpdf monogram" width="128">

# calpdf

</div>

Hi. calpdf is a command-line PDF toolkit for inspecting, sanitizing, and repairing PDFs. It's also available as a [Calibre plugin](https://github.com/athaurian/calibre-calpdf) if you prefer to use a GUI. See [Installation](https://athaurian.github.io/calpdf/installation/) to set up the CLI and its optional dependencies.

> [!NOTE]
> Calibre inspired the name "calpdf", but calpdf itself is a standalone tool you can use anywhere on disk.

## Commands

Every command is documented in the [command reference](https://athaurian.github.io/calpdf/#commands). The quick start below covers the common ones.

## Quick start

```bash
# Inspect the PDF
calpdf info book.pdf

# Download and apply a cover by ISBN, writing to a new file (omit -o to edit in place)
calpdf set-cover book.pdf 9780387967875 -o book-covered.pdf

# Export bookmarks, edit toc.json, and apply them
calpdf export-toc book.pdf -o toc.json
calpdf apply-toc book.pdf toc.json

# Compress with qpdf
calpdf optimize book.pdf -o book-opt.pdf
```

### In-place backups

When you run an [in-place command](https://athaurian.github.io/calpdf/glossary/#in-place-command), `calpdf` copies the current file to `book.pdf.bak` on the first run and never overwrites an existing backup. In-place commands are `replace-cover`, `set-cover`, `apply-toc`, `optimize` without `-o`, and `link-refs`, `ocr`, `rotate-pages`, `crop-pages`, or `fill-form` with `--in-place` or an output path that names the input.

Every in-place command reads the current `book.pdf`, so chained edits build on each other. `replace-cover`, `set-cover`, `optimize`, and `link-refs` also accept `--from-backup` when you want to experiment from the unmodified original instead.

To revert to the backup, run `calpdf restore book.pdf`. See [Backup behavior](https://athaurian.github.io/calpdf/reference/backup-behavior/) for the per-command details.

## Documentation

For the full set of guides, see the [documentation index](https://athaurian.github.io/calpdf/).

## License

MIT
