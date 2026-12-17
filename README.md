<div align="center">
<img src="docs/favicon.svg" alt="calpdf monogram" width="128">

# calpdf

</div>

Hi. This is a command-line toolkit for sanitizing PDFs. It's also available as a [Calibre plugin](https://github.com/athaurian/calibre-calpdf) if you prefer to use a GUI. See [Installation](https://athaurian.github.io/calpdf/installation/) to set up the CLI and its optional dependencies.

> [!NOTE]
> Calibre inspired the name "calpdf", but calpdf itself is a standalone tool you can use anywhere on disk.

## Commands

| Command         | Purpose                                                                                                                                                                                                                            |
| :-------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `info`          | Show page count, dimensions, PDF version, file size, and [bookmark count](https://athaurian.github.io/calpdf/glossary/#outline)                                                                                                    |
| `replace-cover` | Replace the first page(s) or prepend a cover from a local PNG/JPEG                                                                                                                                                                 |
| `dl-cover`      | Download a cover image by [ASIN](https://athaurian.github.io/calpdf/glossary/#asin), [ISBN](https://athaurian.github.io/calpdf/glossary/#isbn), or [Open Library ID](https://athaurian.github.io/calpdf/glossary/#open-library-id) |
| `set-cover`     | Download a cover by ID and apply it to a PDF in one step                                                                                                                                                                           |
| `extract-cover` | Extract the largest image on a page (defaults to page 1)                                                                                                                                                                           |
| `export-toc`    | Export the bookmark tree as JSON or a readable terminal tree                                                                                                                                                                       |
| `apply-toc`     | Replace the PDF bookmark tree from a JSON file                                                                                                                                                                                     |
| `audit-toc`     | Rank PDFs by bookmark coverage and flag sparse tables of contents (ToC)                                                                                                                                                            |
| `enrich-toc`    | Propose a ToC from the PDF's own contents with [confidence](https://athaurian.github.io/calpdf/glossary/#confidence) scores                                                                                                        |
| `link-refs`     | Add internal links for page, chapter, section, and figure cross-references                                                                                                                                                         |
| `ocr`           | [OCR](https://athaurian.github.io/calpdf/glossary/#ocr) pages without a [text layer](https://athaurian.github.io/calpdf/glossary/#text-layer), report per-page text as JSON or plain text, and optionally write a searchable PDF      |
| `math-ocr`      | OCR one formula region of a page with a hosted vision model and return LaTeX                                                                                                                                                                         |
| `optimize`      | Compress streams, [linearize](https://athaurian.github.io/calpdf/glossary/#linearization), and strip metadata and structure trees with `qpdf`, plus optional color-profile stripping                                               |
| `restore`       | Restore a PDF from its `.bak` backup and remove the backup                                                                                                                                                                         |
| `capabilities`  | Report the machine-readable contract: schema version, commands, feature flags, and external tools                                                                                                                                  |
| `cascade`       | Extract a PDF through the staged cascade: profile each page, plan by tier, cache every stage, and record a resumable ledger                                                                                                         |
| `search`        | Search page text with literal or regular expression patterns                                                                                                                                                                       |
| `layout`        | Report per-page layout geometry: character boxes, drawn rules, image boxes, and table cells                                                                                                                                        |
| `images`        | List embedded images with native dimensions, and optionally extract them into a directory                                                                                                                                          |
| `model`         | Build the canonical document model: typed blocks, reading order, and provenance as JSON, text, Markdown, LaTeX, or HTML                                                                                                            |
| `patch`         | Create, apply, and revert audited correction patches over a document model, with an immutable log and event-sourced status history                                                                                                 |
| `review`        | Accept or reject proposed patches, and approve or reopen the corrected document                                                                                                                          |
| `library`       | Reconcile a Calibre library: scan, plan, apply, and report metadata, cover, and ToC findings                                                                                                              |
| `structure`     | Show a tagged PDF's structure tree text with role, page, `/Alt`, and `/ActualText`                                                                                                                                                  |
| `annotations`   | Inventory the annotations attached to PDF pages                                                                                                                                                                                   |
| `extract-pages` | Copy selected pages into a new PDF, in the order given                                                                                                                                                                             |
| `merge-pages`   | Merge PDFs into one, keeping every page                                                                                                                                                                                            |
| `split-pages`   | Split a PDF into one file per range or every N pages                                                                                                                                                                               |
| `rotate-pages`  | Rotate selected pages by a right angle                                                                                                                                                                                             |
| `crop-pages`    | Set the CropBox of selected pages                                                                                                                                                                                                  |
| `form-fields`   | List the AcroForm fields of a PDF                                                                                                                                                                                                  |
| `fill-form`     | Fill AcroForm fields from a JSON file                                                                                                                                                                                              |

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
