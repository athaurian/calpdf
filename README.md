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
| `ocr`           | [OCR](https://athaurian.github.io/calpdf/glossary/#ocr) pages without a [text layer](https://athaurian.github.io/calpdf/glossary/#text-layer) and write the text as JSON or plain text                                             |
| `optimize`      | Compress streams, [linearize](https://athaurian.github.io/calpdf/glossary/#linearization), and strip metadata and structure trees with `qpdf`, plus optional color-profile stripping                                               |
| `restore`       | Restore a PDF from its `.bak` backup and remove the backup                                                                                                                                                                         |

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

When you run an [in-place command](https://athaurian.github.io/calpdf/glossary/#in-place-command) (`replace-cover`, `set-cover`, `apply-toc`, `optimize` without `-o`, or `link-refs --in-place`), `calpdf` saves the original file to `book.pdf.bak`.

For most of them, if `book.pdf.bak` already exists, the command reads from [`book.pdf.bak`](https://athaurian.github.io/calpdf/glossary/#bak-baseline) as its input so repeated runs (such as testing different cover fit modes) start from the unmodified original instead of stacking changes. `apply-toc` is the exception. It edits the current PDF and keeps `.bak` as a recovery copy.

To chain different edits in place, either write each step to `-o`, or remove `book.pdf.bak` between steps once you are happy with the current state. Run `calpdf restore book.pdf` at any time to revert to `.bak`. See [Backup behavior](https://athaurian.github.io/calpdf/reference/backup-behavior/) for the per-command details.

## Documentation

For the full set of guides, see the [documentation index](https://athaurian.github.io/calpdf/).

## License

MIT
