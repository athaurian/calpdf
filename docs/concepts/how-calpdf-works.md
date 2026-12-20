# calpdf concepts

`calpdf` is a command-line toolkit for inspecting, sanitizing, and repairing PDFs. At the file level, every command operates on a PDF on disk. When you manage a collection rather than a single file, the `library` commands and the Calibre plugin extend that work to a Calibre library.

Although the command list covers a wide range of tasks, the toolkit is built around four recurring ideas rather than a loose collection of utilities. Three of them, the **document model**, **extraction**, and **corrections**, shape how `calpdf` works with individual PDFs. The fourth, the **library loop**, governs how changes are planned and applied across a Calibre library. Understanding how these four pieces fit together makes the rest of the CLI predictable.

## The document model

A PDF does not store text as paragraphs or sections. At its core, it stores positioned glyphs (individual characters placed at coordinates on a page), which means doing anything semantic with a page requires reconstructing its structure first: grouping characters into lines, lines into blocks, and blocks into reading order.

`calpdf` calls this reconstructed structure the **document model**. It is a typed representation of the entire document: its pages, blocks, and text, along with provenance wherever a producer supplies it.

The document model acts as the shared language for every part of `calpdf` that needs to understand a page's contents:

- `model` builds and prints the document model.
- `cascade` produces it through staged, adaptive extraction.
- `patch` records and applies edits against it.
- The `pdf-tools` plugin for OpenCode and the evaluation harness consume it directly.

Not every command builds the model. Operations that only rearrange pages or swap an image work on the PDF directly, which keeps them fast and simple.

## Extraction

Getting text out of a PDF is not a uniform task, and applying the heaviest method to every page wastes both time and money. `calpdf` treats extraction as a ladder of increasing cost and capability:

- **Born-digital pages** already carry a text layer that can be read directly.
- **Scanned pages** contain only page images and require OCR to recover text.
- **Complex pages** with dense mathematical notation or intricate tables may require a hosted model.

Different commands enter at different rungs of this ladder:

- `layout` reports the page geometry that OCR and table work rely on.
- `ocr` runs the OCR pipeline across a single document.
- `math-ocr` reads a single formula region.
- `cascade` chooses each page's extraction depth, capped by a routing tier and recorded in a resumable ledger.
- `model` assembles the full typed document.

## Corrections

Extraction is rarely the final word on a document. A heading can be misread, or a block can be assigned to the wrong page. Fixing those errors should improve the result without erasing what the extractor originally produced.

That is why `calpdf` never edits the extracted document in place. Instead, corrections are stored as an immutable history in a work directory beside the PDF, divided between two commands:

- `patch` records each edit as an immutable patch and applies it to produce a new document state.
- `review` accepts or rejects proposed patches and tracks the document's approval status.

As corrections are applied and reviewed, the document moves through three states:

1. `extracted`: the initial document produced by extraction.
2. `corrected`: the state entered once corrections are applied.
3. `approved`: the final state once the corrected document passes review.

See [Corrections](../commands/corrections.md) for how the patch chain and review workflow operate.

## The library loop

Working on a single PDF is self-contained, but updating an entire Calibre library carries a different risk: Calibre manages its own database and curated metadata, and the library can change between inspection and execution.

To keep bulk updates safe and inspectable, `calpdf library` separates discovery from writing through a four-step loop:

1. `scan` captures the library's current state into a snapshot.
2. `plan` turns that snapshot into findings and proposed changes in a manifest.
3. `apply` writes the approved changes to the library.
4. `report` summarizes the results.

Throughout this loop, the Calibre library remains the authority for curated metadata. Before `apply` writes anything, it verifies the library against the manifest pin, the hash tying the manifest to the snapshot it was planned from, so changes are never applied to a library that has drifted since the plan was created.

See [Library](../commands/library.md) for the complete library workflow and options.

## Reading, writing, and backups

Most `calpdf` commands fall into one of three file-handling patterns:

- **Read-only commands** inspect a PDF and print a report without modifying the file.
- **New-file commands** read an input PDF and write their result to a separate output file.
- **In-place commands** replace the input PDF directly.

Whenever a command writes in place, `calpdf` keeps a backup beside the file at `book.pdf.bak`. All in-place commands share this single backup and never overwrite it once created, so even after a chain of edits you can return to the original file with `restore`.

See [Backup behavior](../reference/backup-behavior.md) for the exact backup and recovery rules.

## Output and errors

Every command in `calpdf` serves two audiences: people working interactively in a terminal, and front ends or scripts integrating `calpdf` programmatically.

- **Human-readable text** is the default output, formatted for direct reading.
- **Structured JSON** is available for front ends and automation. Every JSON response includes a `schema_version` field and is documented as a stable contract.
- **Capability discovery** comes from `capabilities`, which gives a front end a handshake to inspect what a given build of `calpdf` supports before running commands.

Failures follow the same dual-audience design. Errors use stable `CALPDF-Exxx` codes and distinguish runtime failures from invalid command invocations by exit status:

- Exit code `1` indicates a `calpdf` error.
- Exit code `2` indicates a usage error.

Passing `--json-errors` emits failures as a single JSON envelope on `stderr`, allowing front ends to parse errors without scraping terminal output. See [Errors](../reference/errors.md) for the full list of error codes.

## Getting started

Where to go next depends on what you are trying to do:

- Follow [Installation](../installation.md) to set up the CLI and its optional external tools.
- Read [Workflows](../workflows.md) to see how commands combine into common end-to-end tasks.
- Use the command reference on the [home page](../index.md) when you already have a specific command in mind.
