---
template: home.html
---

# calpdf

calpdf is a command-line toolkit for sanitizing and repairing PDFs. Use the command and reference tables below to look up specific tools, or jump to the [showcase](#showcase) for a terminal recording of a typical workflow.

---

## Commands

| Command                                                                 | Description                                                                                                                     |
| :---------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------ |
| [`info`](commands/info.md)                                              | Inspect page count, dimensions, PDF version, file size, and [bookmarks](glossary.md#outline)                                    |
| [`replace-cover`](commands/replace-cover.md)                            | Replace the first page(s) or insert a new cover from a PNG/JPEG                                                                 |
| [`dl-cover`](commands/dl-cover.md)                                      | Download a cover image by [ASIN](glossary.md#asin), [ISBN](glossary.md#isbn), or [Open Library ID](glossary.md#open-library-id) |
| [`set-cover`](commands/replace-cover.md#download-and-apply-in-one-step) | Download a cover by ID and apply it in one step                                                                                 |
| [`extract-cover`](commands/extract-cover.md)                            | Extract the largest embedded image from a page                                                                                  |
| [`export-toc`](commands/export-toc.md)                                  | Export PDF bookmarks as JSON or an indented tree                                                                                |
| [`apply-toc`](commands/apply-toc.md)                                    | Replace PDF bookmarks from a JSON file                                                                                          |
| [`audit-toc`](commands/audit-toc.md)                                    | Rank PDFs by bookmark coverage and flag sparse ToCs                                                                             |
| [`enrich-toc`](commands/enrich-toc.md)                                  | Propose PDF bookmarks from the [printed ToC](glossary.md#printed-toc) and body headings                                         |
| [`link-refs`](commands/link-refs.md)                                    | Add internal links for page, chapter, section, and figure references                                                            |
| [`ocr`](commands/ocr.md)                                                | [OCR](glossary.md#ocr) pages without a [text layer](glossary.md#text-layer) and write the text as JSON or text                  |
| [`optimize`](commands/optimize.md)                                      | Compress, [linearize](glossary.md#linearization), and strip metadata and structure trees with `qpdf`                            |
| [`restore`](reference/backup-behavior.md#original-pdf-restore)          | Revert an [in-place edit](glossary.md#in-place-command) from its `.bak` file                                                    |

## Guides and reference

| Page                                            | Description                                                                                  |
| :---------------------------------------------- | :------------------------------------------------------------------------------------------- |
| [Installation](installation.md)                 | Install with `uv` or from the Arch Linux Forge repository                                    |
| [Calibre plugin](calibre.md)                    | Use `calpdf` inside Calibre and share the same Python environment                            |
| [Global options](global-options.md)             | `--quiet`, `--no-color`, `--version`, and shell completion                                   |
| [Glossary](glossary.md)                         | Terms used across the guides, with external references                                       |
| [ToC JSON format](reference/toc-json-format.md) | Schema and page-numbering rules for `export-toc`, `enrich-toc`, and `apply-toc`              |
| [Backup behavior](reference/backup-behavior.md) | How `.bak` files are created, reused as a [baseline](glossary.md#bak-baseline), and restored |
| [Development](development.md)                   | Test, lint, documentation build targets, and evaluation benchmarks                           |

## Showcase

This recording runs [`info`](commands/info.md), [`replace-cover`](commands/replace-cover.md), and [`restore`](reference/backup-behavior.md#original-pdf-restore) on a small sample book.

<div class="asciinema-demo" role="group" data-asciinema-cast="assets/casts/cover-and-restore.cast" data-asciinema-poster="npt:2" aria-label="Terminal recording of a cover replacement and restore session"></div>
