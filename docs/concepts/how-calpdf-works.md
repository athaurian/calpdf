# calpdf concepts

calpdf is a command-line PDF toolkit for inspecting, sanitizing, and repairing PDFs. Every command works on a PDF on disk, and the library commands and the Calibre plugin also work with a Calibre library. Behind the command list are four ideas that keep showing up. Three run through every PDF command: the document model, extraction, and corrections. The fourth is the library loop, which adds Calibre to the picture. This page explains what they are and how they fit together.

## The document model

A PDF does not store text as paragraphs. It stores positioned glyphs, and reasoning about a page means rebuilding the structure first: characters into lines, lines into blocks, blocks into reading order. calpdf calls the result the document model, a typed representation of the whole document with pages, blocks, text, and provenance where a producer supplies it.

The model is the shared language of the commands that need to understand a page. `model` builds and prints it, `cascade` produces it through staged extraction, `patch` edits it, and the pdf-tools plugin and the evaluation harness consume it. Commands that only move pages or swap an image do not need it, which is why they stay simple.

## Extraction

Getting text out of a PDF is a ladder of costs. A born-digital page carries a text layer that can be read directly. A scanned page has only an image, so OCR is the only way to read it. A page of formulas or a complicated table may need a hosted model. `ocr` runs the OCR pipeline for one document, `layout` reports the geometry that OCR and table work rely on, and `cascade` sets each page's depth, capped by a routing tier and recorded in a resumable ledger. `math-ocr` reads a single formula region, and `model` assembles the full typed document.

## Corrections

Extraction is not the final word. A heading can be misread, a block can be assigned to the wrong page. Corrections fix the model without editing it in place: `patch` records each change as an immutable patch and applies it, while `review` accepts or rejects the proposal and tracks the document's approval. The history is kept in a workdir beside the PDF, and the document moves from `extracted` to `corrected` to `approved`. [Corrections](../commands/corrections.md) explains the chain.

## The library loop

For a whole Calibre library, `library` runs one loop:

- `scan` captures the library into a snapshot.
- `plan` turns it into findings in a manifest.
- `apply` writes the approved changes.
- `report` summarizes them.

The library stays the authority for curated metadata, and writes are checked against the manifest pin. [Library](../commands/library.md) covers the details.

## Reading and writing

Most commands either read a PDF and print a report, or write a new PDF. Writes that replace the input are in-place writes, and they share one `book.pdf.bak` backup that is never overwritten, with `restore` to revert it. [Backup behavior](../reference/backup-behavior.md) has the rules.

## Output and errors

Every command has two audiences. People get the default text output, and front ends get JSON, which carries a `schema_version` and is documented as a contract. `capabilities` is the handshake a front end runs to discover what a build can do. Failures use stable `CALPDF-Exxx` codes, with exit code `1` for calpdf errors and `2` for usage errors, and `--json-errors` turns them into one JSON envelope on stderr. [Errors](../reference/errors.md) lists every code.

## Getting started

[Installation](../installation.md) sets up the CLI and its optional tools. [Workflows](../workflows.md) covers the common sequences. The command reference on the [home page](../index.md) is the lookup for when you already have a command in mind.