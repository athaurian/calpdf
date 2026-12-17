# JSON contracts

calpdf writes machine-readable output for front ends such as the pdf-tools OpenCode plugin, so that output is a contract. Command object payloads carry `schema_version`. The handshake and error envelope report the contract version (`2`). Each command data document reports its document schema version (`1`). The exceptions are the ToC interchange commands, which emit a bare JSON array (`export-toc` and `enrich-toc`, see [ToC JSON format](toc-json-format.md)). The `cascade --dry-run` plan object carries `schema_version: 1` under the cascade spec. Field additions keep existing keys so an older reader can ignore unknown ones.

Successful JSON is written to stdout. When `--json-errors` or `CALPDF_JSON_ERRORS=1` is active, calpdf errors (exit code 1) write one JSON object to stderr, described under [Error envelope](#error-envelope). Typer usage errors (exit code 2) emit a `CALPDF-E002` envelope in the same mode. Default `--format` varies by command: `info`, `audit-toc`, `apply-toc`, and the page operations default to `text`, while `capabilities`, `ocr`, `search`, `structure`, `annotations`, `link-refs`, `export-toc`, `enrich-toc`, `form-fields`, `fill-form`, `layout`, `model`, `cascade`, and `math-ocr` default to `json`. The `patch` and `review` commands default to a text table.

## Capabilities

`calpdf capabilities --format json` is the handshake. A front end runs it once per process to discover what the installed calpdf can do instead of inferring it from a version string.

```json
{
  "schema_version": 2,
  "calpdf_version": "0.3.0",
  "commands": [
    "annotations",
    "apply-toc",
    "audit-toc",
    "capabilities",
    "cascade",
    "crop-pages",
    "dl-cover",
    "enrich-toc",
    "export-toc",
    "extract-cover",
    "extract-pages",
    "fill-form",
    "form-fields",
    "images",
    "info",
    "layout",
    "link-refs",
    "math-ocr",
    "merge-pages",
    "model",
    "ocr",
    "optimize",
    "patch",
    "replace-cover",
    "restore",
    "review",
    "rotate-pages",
    "search",
    "set-cover",
    "split-pages",
    "structure"
  ],
  "features": {
    "ocr": true,
    "ocr_text_layer": true,
    "search": true,
    "annotations": true,
    "pages": true,
    "forms": true,
    "images": true,
    "model": true,
    "layout": true,
    "cascade": true,
    "correction": true,
    "encryption": false
  },
  "external_tools": {
    "ocrmypdf": "17.15.1",
    "tesseract": "5.5.5",
    "qpdf": "12.4.3",
    "pdftotext": "26.11.0",
    "pdftoppm": "26.12.0",
    "pdftohtml": "26.11.0",
    "pdfimages": "26.11.0",
    "gs": "10.08.1"
  }
}
```

| Field            | Type             | Meaning                                                                                                           |
| :--------------- | :--------------- | :---------------------------------------------------------------------------------------------------------------- |
| `schema_version` | integer          | Contract version. A front end rejects a value it does not recognize.                                              |
| `calpdf_version` | string           | Installed package version, or `unknown` when package metadata is unavailable.                                     |
| `commands`       | array of strings | Top-level command names registered directly on the CLI, in alphabetical order. The `library` group is not listed. |
| `features`       | object           | Boolean feature flags.                                                                                            |
| `external_tools` | object           | Version string per external tool, or `null`.                                                                      |

### `features`

A feature is `true` only when every command it requires is available. A front end can then degrade instead of invoking a missing command. Each bullet below names one key.

- **`ocr`** and **`ocr_text_layer`** cover OCR and writing a text layer into a PDF.
- **`search`** covers page text search.
- **`annotations`** covers the annotation inventory.
- **`pages`** covers the page operation commands.
- **`forms`** covers the form commands.
- **`model`** covers the document model command.
- **`layout`** covers the layout command.
- **`cascade`** covers the extraction cascade command.
- **`correction`** covers patch and review commands.
- **`encryption`** covers password-protected documents.

### `external_tools`

The object reports one version per external tool. A value is `null` when the tool is not on `PATH` or prints no parsable version. A `null` is not an error by itself, and a command that requires the tool reports the missing dependency when it runs. Feature flags reflect registered commands, not tool availability, so check both objects before running a command.

### Stability

The command list and feature flags grow as commands land, so a front end must read them instead of assuming a fixed set. The list contains top-level commands only. The `library` group and its subcommands are absent from it.

## Error envelope

On failure, `--json-errors` (or the `CALPDF_JSON_ERRORS` environment variable set to `1`) writes one JSON object to stderr. The environment variable works without the CLI flag.

```json
{
  "schema_version": 2,
  "error": {
    "code": "CALPDF-E006",
    "message": "'qpdf' exited with status 8: damaged xref",
    "detail": { "exit_code": 8 }
  }
}
```

| Field            | Type    | Meaning                                  |
| :--------------- | :------ | :--------------------------------------- |
| `schema_version` | integer | Envelope version. `2` for this contract. |
| `error.code`     | string  | Stable code from the table below.        |
| `error.message`  | string  | Short human-readable description.        |
| `error.detail`   | object  | Context. May be empty.                   |

`error.detail` carries context such as the file path, the tool name, and the tool exit code. A timeout adds `timed_out`. A refused overwrite is a `CALPDF-E007` with `detail.path` set to the existing file, `detail.overwrite` set to `false`, and `detail.reason` set to `exists`. Treat unknown keys as additional context.

### `detail.reason`

Overloaded codes carry a `detail.reason` string so a front end can branch without parsing the message.

| Code          | `reason` values                                                      |
| :------------ | :------------------------------------------------------------------- |
| `CALPDF-E001` | `source_unreadable`                                                  |
| `CALPDF-E002` | `page_range`, `usage`                                                |
| `CALPDF-E003` | `source_unsupported_mime`, `invalid_pdf`, `page_unreadable`            |
| `CALPDF-E004` | `password_required`, `wrong_password`, `encryption_would_be_removed` |
| `CALPDF-E006` | `tool_failed`, `missing_language`                                    |
| `CALPDF-E007` | `exists`, `signed`, `concurrent_modification`, `io_error`            |
| `CALPDF-E008` | `model_invalid`, `cascade_stage_failed`, `cascade_budget_exhausted`, `cascade_model_unavailable`, `cascade_ocr_unavailable`, `cascade_cache_corrupt`, `cascade_ledger_locked`, `cascade_plan_empty`, `patch_invalid`, `patch_stale_operation`, `patch_target_missing`, `patch_operation_invalid`, `patch_order_invalid`, `patch_chain_corrupt`, `model_base_mismatch`, `model_state_invalid`, `model_version_unsupported` |
| `CALPDF-E009` | `timeout`                                                            |

Domain codes from `document-model.md`, `extraction-cascade.md`, and `correction-workflow.md` map through this table. The wire code stays the `E00x` code. The condition travels in `detail.reason`.

A missing value means the reason was not classified, so treat `reason` as optional.

### Domain code mapping

Every domain condition in the three specs maps to one wire code and one
`detail.reason` value. Rows marked planned name the target mapping. Live
code does not emit that reason yet. The source-unreadable condition uses the
single shared wire code `CALPDF-E001` with reason `source_unreadable` for
both the model and cascade domain codes.

| Domain code | Wire code | `detail.reason` |
| :---------- | :-------- | :-------------- |
| `MODEL_SOURCE_UNREADABLE` | `CALPDF-E001` | `source_unreadable` |
| `CASCADE_SOURCE_UNREADABLE` | `CALPDF-E001` | `source_unreadable` |
| `MODEL_PAGE_RANGE` | `CALPDF-E002` | `page_range` |
| `MODEL_SOURCE_UNSUPPORTED_MIME` | `CALPDF-E003` | `source_unsupported_mime` |
| `CASCADE_PAGE_UNREADABLE` | `CALPDF-E003` | `page_unreadable` |
| `MODEL_INVALID` | `CALPDF-E008` | `model_invalid` |
| `MODEL_VERSION_UNSUPPORTED` | `CALPDF-E008` | `model_version_unsupported` |
| `MODEL_BASE_MISMATCH` | `CALPDF-E008` | `model_base_mismatch` |
| `MODEL_STATE_INVALID` | `CALPDF-E008` | `model_state_invalid` |
| `CASCADE_STAGE_FAILED` | `CALPDF-E008` | `cascade_stage_failed` |
| `CASCADE_BUDGET_EXHAUSTED` | `CALPDF-E008` | `cascade_budget_exhausted` |
| `CASCADE_MODEL_UNAVAILABLE` | `CALPDF-E008` | `cascade_model_unavailable` |
| `CASCADE_OCR_UNAVAILABLE` | `CALPDF-E008` | `cascade_ocr_unavailable` |
| `CASCADE_CACHE_CORRUPT` | `CALPDF-E008` | `cascade_cache_corrupt` |
| `CASCADE_LEDGER_LOCKED` | `CALPDF-E008` | `cascade_ledger_locked` |
| `CASCADE_PLAN_EMPTY` | `CALPDF-E008` | `cascade_plan_empty` |
| `PATCH_INVALID` | `CALPDF-E008` | `patch_invalid` |
| `PATCH_STALE_OPERATION` | `CALPDF-E008` | `patch_stale_operation` |
| `PATCH_TARGET_MISSING` | `CALPDF-E008` | `patch_target_missing` |
| `PATCH_OPERATION_INVALID` | `CALPDF-E008` | `patch_operation_invalid` |
| `PATCH_ORDER_INVALID` | `CALPDF-E008` | `patch_order_invalid` |
| `PATCH_CHAIN_CORRUPT` | `CALPDF-E008` | `patch_chain_corrupt` |
| `CASCADE_LEDGER_CORRUPT` | warning only | `cascade_ledger_corrupt` |
| `CASCADE_RESUME_INCOMPLETE` | warning only | `cascade_resume_incomplete` |

The last two rows are document warning codes. They never appear as wire
error codes.

### Code table

| Code          | Meaning                             |
| :------------ | :---------------------------------- |
| `CALPDF-E000` | Unclassified failure                |
| `CALPDF-E001` | Input not found or not a file       |
| `CALPDF-E002` | Invalid argument or page range      |
| `CALPDF-E003` | Invalid or unreadable PDF           |
| `CALPDF-E004` | Encrypted PDF: password required, wrong password, or encryption would be removed |
| `CALPDF-E005` | External tool missing               |
| `CALPDF-E006` | External tool failed                |
| `CALPDF-E007` | Write refused or write failed       |
| `CALPDF-E008` | Validation error (ToC, form values) |
| `CALPDF-E009` | Timeout or cancellation             |

Exit codes are `0` for success, `1` for a calpdf error, and `2` for a Typer usage error. With `--json-errors` or `CALPDF_JSON_ERRORS=1`, both calpdf errors and usage errors write an envelope, and a usage error keeps exit code `2` and uses `CALPDF-E002`. Without that mode, Typer reports usage errors as plain text.

## Command payloads

The sections below record the shape the commands documented here print today. Planned fields are marked and do not exist yet.

The following registered commands have no payload section yet. Their payloads are planned, not contracts:

| Command | Payload status |
| :------ | :------------- |
| `cascade` | planned |
| `dl-cover` | planned |
| `extract-cover` | planned |
| `layout` | planned |
| `math-ocr` | planned |
| `model` | planned |
| `optimize` | planned |
| `patch` | planned |
| `replace-cover` | planned |
| `restore` | planned |
| `review` | planned |
| `set-cover` | planned |

### Field naming

The v1 payloads use different keys for the same idea. Do not rename them, because that breaks existing consumers. New commands and v2 use `file` for the input path and `output` for a written PDF.

Input paths are `file` in most payloads and `input` in the page operations. Written PDFs are `output` in most payloads and `output_file` in `link-refs`, where it is omitted instead of `null` on a dry run. `ocr` carries both `lang` and `language`, and `language` is the contract name. These legacy key differences stay in schema version 1. Renaming any of them is a versioned change.

### `warnings` element type

The element type of `warnings` depends on the payload family. Every schema version 1 payload documented in this file (`apply-toc`, `link-refs`, `ocr`, `search`, `annotations`, `structure`, the page operations, `form-fields`, and `fill-form`) carries `warnings` as an array of strings. The document model payloads planned for `model` and `cascade` carry `warnings` as an array of warning objects with `code`, `message`, and `severity`, plus `page` only when the warning is page-scoped. That object shape is the `Warning` type in `document-model.md`. A reader must not assume one element type across both families.

### Coordinates

Box-like fields do not all share one frame. The binding per field is:

| Field | Shape | Units and origin |
| :---- | :---- | :--------------- |
| Model `Box`, `bbox`, and `rect` in model and cascade documents | `[x0, y0, x1, y1]` | PDF points. Origin at the top-left of the visible page box in displayed orientation. Y increases downward. |
| `link-refs` `links[].rect` | `[x0, y0, x1, y1]` | PDF points in unrotated PDF user space. Origin at the bottom-left. Y increases upward. This is the legacy annotation space, not a model `Box`. |
| `annotations` `rect` | `[x0, y0, x1, y1]` or `null` | The raw `/Rect` values in PDF points, bottom-left origin, y upward. |
| `ocr` `bbox` (region mode only) | `[x, y, width, height]` | PDF points. Origin at the top-left of the page. |
| `crop-pages` `box` in the page operations payload | `[x0, y0, x1, y1]` | The requested crop box in PDF points, bottom-left CropBox coordinates, before clamping to the MediaBox. |
| `info` `pages_detail[].width` and `height` | numbers | PDF points in displayed orientation, after rotation. |

A consumer that feeds a legacy `rect` into the document model must convert
between the bottom-left and top-left frames at its own boundary. The model
never stores bottom-left coordinates.

### `export-toc`

A JSON array of bookmark entries, printed to stdout or written to `--output`. The field rules are in [ToC JSON format](toc-json-format.md).

```json
[
  {
    "title": "Chapter 1",
    "page_number": 11,
    "children": [
      { "title": "1.1 Definitions", "page_number": 11, "children": [] }
    ]
  },
  { "title": "Index", "page_number": null, "children": [] }
]
```

- **`page_number`** is a 1-indexed physical page, or `null` for a bookmark without a page target.
- **No outline** produces `[]`.

No field changes are planned for this shape.

### `apply-toc`

With `--format json` (and `--format text` remains the default), the command prints one object after a successful write. `--dry-run` returns the same shape with `dry_run: true` and no write.

```json
{
  "schema_version": 1,
  "file": "book.pdf",
  "output": "book.pdf",
  "in_place": true,
  "backup": "book.pdf.bak",
  "pages": 404,
  "bookmarks": 37,
  "cleared": false,
  "dry_run": false,
  "warnings": []
}
```

- **`bookmarks`** is the number of outline entries after the write, and `cleared` is `true` when it is 0.
- **`backup`** is `null` when the write targeted a separate output file.
- **`warnings`** is reserved for non-fatal messages and is always empty in schema version 1.

### `info`

```json
{
  "schema_version": 1,
  "file": "book.pdf",
  "pages": 404,
  "version": "1.7",
  "size_bytes": 12345678,
  "outline": { "top_level": 12, "total": 37 },
  "pages_detail": [
    { "number": 1, "width": 612.0, "height": 792.0, "rotate": 0 }
  ]
}
```

- **`pages_detail`** has one entry per page, with the MediaBox size after rotation.
- **`outline`** counts the top-level bookmarks and the whole tree.

### `audit-toc`

```json
{
  "schema_version": 1,
  "summary": {
    "files": 1,
    "below_threshold": 1,
    "errors": 0,
    "median_coverage": 0.0594,
    "median_per100_pages": 9.16,
    "threshold": 0.15
  },
  "files": [
    {
      "file": "book.pdf",
      "pages": 404,
      "size_bytes": 12345678,
      "outline": { "top_level": 12, "total": 37, "max_depth": 3 },
      "targets": 37,
      "unique_targets": 24,
      "coverage": 0.0594,
      "per100_pages": 9.16,
      "first_target": 1,
      "last_target": 390,
      "max_gap": 120,
      "median_gap": 5,
      "below_threshold": true
    }
  ]
}
```

- A file that cannot be read is reported as `{"file": ..., "error": ...}` and counts in `summary.errors`.
- The median fields are `null` when no file was readable.
- The command exits `0` when a report is printed, including when a file
  stayed below the coverage threshold and when a per-file error record was
  produced. Exit `1` means the command itself failed and reports the error
  envelope instead of a report. Exit `2` is a usage error.

### `enrich-toc`

A JSON array of ToC entries in the same format as `export-toc`, with extra keys that `apply-toc` ignores.

```json
[
  {
    "title": "1 Fundamentals",
    "page_number": 17,
    "children": [],
    "confidence": 0.9898,
    "level_confidence": 0.95,
    "evidence": {
      "printed_page": "3",
      "printed_page_end": null,
      "page_mapping": "page-labels",
      "heading_page": 17,
      "page_distance": 0,
      "title_similarity": 1.0,
      "level_source": "toc-prefix",
      "provenance": "reconciled_confirmed",
      "calibration_bucket": 0,
      "body_confirmed": true
    }
  }
]
```

- **`confidence`** is between 0 and 1 and is the only score `--min-confidence` gates.
- **`level_confidence`** is between 0 and 1 and estimates nesting reliability.
- **`evidence`** records the printed page token, the mapping, and the match details.
- **`evidence.recovery`** and **`evidence.subtree`** appear only on entries that carry them.
- **No candidates** produces `[]`.

See [`enrich-toc`](../commands/enrich-toc.md#output) for the full key list. No field changes are planned for this shape.

### `link-refs`

One report object on stdout with `--format json` (the default). `--format text` prints a human-readable summary.

```json
{
  "schema_version": 1,
  "file": "book.pdf",
  "pages": 404,
  "toc_pages": [3, 4, 5],
  "page_mapping": { "source": "page-labels", "segments": [] },
  "stats": {
    "detected": 220,
    "resolved": 67,
    "dropped": 153,
    "dropped_by_reason": { "ambiguous-section": 151, "unverified-page": 2 },
    "written": 67,
    "max_links": 500
  },
  "links": [
    {
      "page": 10,
      "target": 41,
      "kind": "section",
      "label": "chapter",
      "text": "Chapter 2",
      "printed_page": "2",
      "resolution": "outline",
      "rect": [61.2, 700.4, 121.8, 711.9]
    }
  ],
  "warnings": [],
  "output_file": "book-linked.pdf"
}
```

- **`stats.written`** is the number of link annotations written, or `0` when nothing was written.
- **`output_file`** appears only when the annotated PDF was written.
- **`links[].resolution`** names the evidence behind a link, listed in [`link-refs`](../commands/link-refs.md#output).
- **`links[].printed_page_end`** is present on page-range links. **`links[].anchor`** is present on page and caption links. Its value is the printed page token or the caption line.
- **`stats.dropped_by_reason`** counts every dropped reference by reason.

**Truncation.** The report carries `truncated: true` when references were dropped at `--max-links`. Dropped counts stay in `stats.dropped_by_reason` under `max-links`. **Planned.** A `compact` mode that omits `links` while keeping the counts.

### `ocr`

One object with the per-page OCR result.

```json
{
  "schema_version": 1,
  "file": "scanned-book.pdf",
  "pages": 320,
  "backend": "ocrmypdf",
  "backend_version": "17.15.1",
  "language": "eng",
  "lang": "eng",
  "mode": "skip",
  "dpi": 300,
  "ocr_pages": [1, 2, 3, 7],
  "skipped_pages": [4, 5],
  "rotated_pages": 1,
  "page_text": [
    { "page": 1, "source": "ocr", "text": "Contents" },
    { "page": 4, "source": "text", "text": "Already has a text layer" }
  ],
  "output": null,
  "in_place": false,
  "backup": null,
  "warnings": []
}
```

- **`ocr_pages`** lists the pages marked `ocr` or `ocr-empty`.
- **`skipped_pages`** lists the remaining pages, including pages outside `--pages`.
- **`rotated_pages`** counts OCR-processed pages whose output `/Rotate` differs from the input `/Rotate`. It is `0` unless `--rotate-pages` was requested, and skipped pages never count.
- **`page_text[].source`** is `text`, `ocr`, or `ocr-empty`.
- **`lang`** and **`language`** both carry the Tesseract language code, and `language` is the name used by the contract.
- **Region mode** (`--bbox`) sets `mode` to `region` and `backend` to `tesseract`, echoes the requested rectangle as `bbox`, and keeps one `page_text` record per page with only the selected page carrying the region text.
- **Layout-aware mode** (`--layout-aware`) sets `backend` to `tesseract`, keeps the requested `mode`, and adds `layout_aware: true` with the `psm` and `oem` engine options echoed.

| Field             | Meaning                                                                             |
| :---------------- | :---------------------------------------------------------------------------------- |
| `schema_version`  | Document schema version, `1`                                                        |
| `backend`         | `ocrmypdf`, or `tesseract` in region and layout-aware modes                         |
| `backend_version` | Version of the backend that ran                                                     |
| `mode`            | OCR mode: `skip`, `redo`, `force`, or `region` in region mode                       |
| `dpi`             | Rasterization resolution                                                            |
| `output`          | Written PDF path (from `--pdf-output` or `--in-place`), or `null` in text-only mode |
| `in_place`        | Whether the PDF was replaced in place                                               |
| `backup`          | Backup path for an in-place write, or `null`                                        |
| `rotated_pages`   | Count of OCR-processed pages whose output rotation differs from the input, `0` unless `--rotate-pages` was requested |
| `warnings`        | Array of strings with non-fatal messages                                            |
| `bbox`            | Requested region `[x, y, width, height]`, only in region mode                       |

### `search`

One object with every match, in page order.

```json
{
  "schema_version": 1,
  "file": "book.pdf",
  "query": "chapter",
  "options": {
    "regex": false,
    "case_sensitive": false,
    "pages": null,
    "context": 80,
    "max_results": 200
  },
  "matches": [
    {
      "page": 3,
      "start": 120,
      "end": 127,
      "text": "Chapter",
      "context": "Contents Chapter 1 The beginning"
    }
  ],
  "truncated": false,
  "warnings": []
}
```

- **`start`** and **`end`** are character offsets in the whitespace-collapsed page text.
- **`truncated`** is `true` when `--max-results` stopped the scan early.
- **`warnings`** reports a missing text layer with a hint to run `ocr`.

### `annotations`

One object with one record per annotation, in page and `/Annots` order.

```json
{
  "schema_version": 1,
  "file": "book.pdf",
  "pages": 320,
  "annotations": [
    {
      "subtype": "Text",
      "page": 12,
      "rect": [10.0, 20.0, 30.0, 40.0],
      "contents": "A note",
      "author": "Alice",
      "name": "note-1",
      "flags": 2,
      "is_widget": false,
      "relation": {
        "type": "popup",
        "object": "18 0 R",
        "subtype": "Popup",
        "name": null
      }
    }
  ],
  "warnings": []
}
```

- Every optional annotation field is `null` when absent or malformed.
- **`is_widget`** marks form widgets, which are excluded unless `--include-widgets` is set.
- **`warnings`** lists skipped entries, such as an `/Annots` value that is not an array.

### `structure`

One object with the structure tree entries of a tagged PDF, in tree order.

```json
{
  "schema_version": 1,
  "file": "quiz.pdf",
  "pages": 4,
  "tagged": true,
  "entries": [
    { "page": 1, "role": "Document", "alt": null, "actual_text": null },
    { "page": 1, "role": "H1", "alt": null, "actual_text": "Question 1" },
    {
      "page": 2,
      "role": "Formula",
      "alt": "\\overline{A \\cup B}",
      "actual_text": null
    }
  ],
  "warnings": []
}
```

- **`page`** is the 1-based page number from `/Pg`, inherited from the parent element, or `null` when it cannot be resolved.
- **`role`** is the `/S` role name without the leading slash.
- **`alt`** and **`actual_text`** are the `/Alt` and `/ActualText` strings, or `null` when absent or empty.
- **`tagged`** is `false` when the document has no usable `/StructTreeRoot`.
- **`warnings`** lists skipped kids, cycles, and truncation at the depth limit.

### Page operations

Each page operation command prints one object with `--format json`.

```json
{
  "schema_version": 1,
  "command": "extract-pages",
  "input": "/abs/book.pdf",
  "output": "/abs/selected.pdf",
  "pages": 3,
  "warnings": [],
  "page_numbers": [3, 1, 1]
}
```

- **`input`** is a path string, or a list of paths for `merge-pages`.
- **`output`** is the written PDF, or the output directory for `split-pages`.
- **`pages`** is the number of pages written.
- **`page_numbers`** lists the selected or modified pages when the command has them.
- **`split-pages`** adds an `outputs` list of `{file, pages}` objects.
- **`rotate-pages`** adds `degrees`, and `crop-pages` adds `box`.
- **In-place runs** add `in_place` and `backup`.

| Field | Type | Meaning |
| :---- | :--- | :------ |
| `schema_version` | integer | Document schema version, `1`. |
| `command` | string | The page operation that ran. |
| `input` | string or array of strings | Input path, or the input list for `merge-pages`. |
| `output` | string | Written PDF path, or the output directory for `split-pages`. |
| `pages` | integer | Number of pages written. |
| `page_numbers` | array of integers | Selected or modified pages, when the command reports them. |
| `warnings` | array of strings | Non-fatal messages. |
| `outputs` | array of objects | `split-pages` only. Each entry has `file` and `pages`. |
| `degrees` | integer | `rotate-pages` only. The rotation added, one of `90`, `180`, or `270`. |
| `box` | array of four numbers | `crop-pages` only. The requested `[x0, y0, x1, y1]` crop box in PDF points with a bottom-left origin, before clamping to the MediaBox. |
| `in_place` | boolean | Present on in-place runs. |
| `backup` | string or `null` | Backup path on in-place runs, otherwise `null` when present. |

### `form-fields` and `fill-form`

`form-fields` prints the AcroForm inventory.

```json
{
  "schema_version": 1,
  "file": "/abs/forms.pdf",
  "pages": 2,
  "xfa": false,
  "fields": [
    {
      "name": "Name",
      "type": "text",
      "value": "Ada Lovelace",
      "default_value": null,
      "options": [],
      "read_only": false,
      "required": false,
      "page": 1,
      "kids": [],
      "flags": 0
    }
  ],
  "warnings": []
}
```

`fill-form` prints what was applied and what was skipped.

```json
{
  "schema_version": 1,
  "file": "/abs/forms.pdf",
  "applied": { "name": "/Yes" },
  "skipped": [{ "name": "locked", "reason": "read-only" }],
  "warnings": ["Field 'locked' is read-only and was skipped."],
  "output": "/abs/filled.pdf",
  "in_place": false,
  "backup": null,
  "flattened": false,
  "encrypted": false
}
```

- **`applied`** contains the PDF values that were written, not the JSON input.
- **`xfa`** is `true` when the form is XFA, which `fill-form` rejects.
- **`skipped`** lists fields that were not written, with a reason.
