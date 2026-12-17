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
| [`ocr`](commands/ocr.md)                                                | [OCR](glossary.md#ocr) pages without a [text layer](glossary.md#text-layer), report per-page text as JSON or text, and optionally write a searchable PDF |
| [`math-ocr`](commands/math-ocr.md)                                      | OCR one formula region of a page with a hosted vision model and return the LaTeX                                                                                        |
| [`optimize`](commands/optimize.md)                                      | Compress, [linearize](glossary.md#linearization), and strip metadata and structure trees with `qpdf`                            |
| [`restore`](commands/restore.md)                                        | Revert an [in-place edit](glossary.md#in-place-command) from its `.bak` file                                                    |
| [`capabilities`](commands/capabilities.md)                              | Report the contract version, available commands, feature flags, and external tools                                             |
| [`cascade`](commands/cascade.md)                                        | Extract a PDF through the staged cascade with per-page profiling, tier routing, caching, and a resumable ledger                 |
| [`search`](commands/search.md)                                          | Search page text with literal or regular expression patterns                                                                   |
| [`layout`](commands/layout.md)                                          | Report per-page layout geometry: character boxes, drawn rules, image boxes, and table cells                                    |
| [`images`](commands/images.md)                                          | List embedded images with native dimensions, and optionally extract them                                                     |
| [`model`](commands/model.md)                                            | Build the canonical document model: typed blocks, reading order, and provenance                                                |
| [`patch`](commands/corrections.md)                                      | Create, apply, and revert audited correction patches                                                                            |
| [`review`](commands/corrections.md)                                     | Accept or reject patches, approve or reopen the document                                                                        |
| [`library`](commands/library.md)                                        | Reconcile a Calibre library: scan, plan, apply, and report metadata, cover and ToC findings                                      |
| [`structure`](commands/structure.md)                                    | Show a tagged PDF's structure tree text with role, page, `/Alt`, and `/ActualText`                                              |
| [`annotations`](commands/annotations.md)                                | Inventory the annotations attached to PDF pages                                                                                |
| [`extract-pages`](commands/pages.md#extract-pages)                      | Copy selected pages into a new PDF, in the order given                                                                          |
| [`merge-pages`](commands/pages.md#merge-pages)                          | Merge PDFs into one, keeping every page                                                                                         |
| [`split-pages`](commands/pages.md#split-pages)                          | Split a PDF into one file per range or every N pages                                                                            |
| [`rotate-pages`](commands/pages.md#rotate-pages)                        | Rotate selected pages by a right angle                                                                                          |
| [`crop-pages`](commands/pages.md#crop-pages)                            | Set the CropBox of selected pages                                                                                               |
| [`form-fields`](commands/forms.md)                                    | List the AcroForm fields of a PDF                                                                                              |
| [`fill-form`](commands/forms.md)                                      | Fill AcroForm fields from a JSON file                                                                                          |

## Guides and reference

| Page                                            | Description                                                                                  |
| :---------------------------------------------- | :------------------------------------------------------------------------------------------- |
| [Installation](installation.md)                 | Install with `uv` or from the Arch Linux Forge repository                                    |
| [Calibre plugin](calibre.md)                    | Use `calpdf` inside Calibre and share the same Python environment                            |
| [Global options](global-options.md)             | `--quiet`, `--no-color`, `--json-errors`, `--version`, and shell completion                   |
| [Glossary](glossary.md)                         | Terms used across the guides, with external references                                       |
| [ToC JSON format](reference/toc-json-format.md) | Schema and page-numbering rules for `export-toc`, `enrich-toc`, and `apply-toc`              |
| [JSON contracts](reference/json-contracts.md)   | Capabilities handshake, error envelope, and per-command JSON payloads                       |
| [Backup behavior](reference/backup-behavior.md) | How `.bak` files are created, read on request, and restored                                  |
| [Development](development.md)                   | Test, lint, documentation build targets, and evaluation benchmarks                           |

## Showcase

This recording runs [`info`](commands/info.md), [`replace-cover`](commands/replace-cover.md), and [`restore`](commands/restore.md) on a small sample book.

<div class="asciinema-demo" role="group" data-asciinema-cast="assets/casts/cover-and-restore.cast" data-asciinema-poster="npt:2" aria-label="Terminal recording of a cover replacement and restore session"></div>
