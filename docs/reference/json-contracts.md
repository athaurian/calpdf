# JSON contracts

calpdf writes machine-readable output for front ends such as the pdf-tools OpenCode plugin, so that output is a contract. Every command object payload carries `schemaVersion`, set to `1` for the contract described here. The ToC interchange commands are the exception: `export-toc` and `enrich-toc` emit a bare JSON array (see [ToC JSON format](toc-json-format.md)). Field additions keep existing keys so an older reader can ignore unknown ones.

Successful JSON is written to stdout. When `--json-errors` or `CALPDF_JSON_ERRORS=1` is active, calpdf errors (exit code 1) write one JSON object to stderr, described under [Error envelope](#error-envelope). Typer usage errors (exit code 2) emit a `CALPDF-E002` envelope in the same mode. Default `--format` varies by command: `info`, `audit-toc`, `apply-toc`, and the page operations default to `text`, while `capabilities`, `ocr`, `search`, `structure`, `annotations`, `link-refs`, `export-toc`, `enrich-toc`, `form-fields`, and `fill-form` default to `json`.

## Capabilities

`calpdf capabilities --format json` is the handshake. A front end runs it once per process to discover what the installed calpdf can do instead of inferring it from a version string.

```json
{
  "schemaVersion": 1,
  "calpdfVersion": "0.3.0",
  "commands": [
    "annotations",
    "apply-toc",
    "audit-toc",
    "capabilities",
    "crop-pages",
    "dl-cover",
    "enrich-toc",
    "export-toc",
    "extract-cover",
    "extract-pages",
    "fill-form",
    "form-fields",
    "info",
    "layout",
    "link-refs",
    "math-ocr",
    "merge-pages",
    "ocr",
    "optimize",
    "replace-cover",
    "restore",
    "rotate-pages",
    "search",
    "set-cover",
    "split-pages",
    "structure"
  ],
  "features": {
    "ocr": true,
    "ocrTextLayer": true,
    "search": true,
    "annotations": true,
    "pages": true,
    "forms": true,
    "encryption": false
  },
  "externalTools": {
    "ocrmypdf": "17.15.1",
    "tesseract": "5.5.5",
    "qpdf": "12.4.3",
    "pdftotext": "26.11.0",
    "pdftohtml": "26.11.0",
    "gs": "10.08.1"
  }
}
```

| Field           | Type             | Meaning                                                                       |
| :-------------- | :--------------- | :---------------------------------------------------------------------------- |
| `schemaVersion` | integer          | Contract version. A front end rejects a value it does not recognize.          |
| `calpdfVersion` | string           | Installed package version, or `unknown` when package metadata is unavailable. |
| `commands`      | array of strings | Every command name registered on the CLI, in alphabetical order.              |
| `features`      | object           | Boolean feature flags.                                                        |
| `externalTools` | object           | Version string per external tool, or `null`.                                  |

### `features`

A feature is `true` only when every command it requires is available. A front end can then degrade instead of invoking a missing command. Each bullet below names one key.

- **`ocr`** covers text extraction from pages without a text layer.
- **`ocrTextLayer`** covers writing an OCR text layer into a PDF.
- **`search`** covers page text search.
- **`annotations`** covers the annotation inventory.
- **`pages`** covers the page operation commands.
- **`forms`** covers the form commands.
- **`encryption`** covers password-protected documents.

### `externalTools`

The object reports one version per external tool. A value is `null` when the tool is not on `PATH` or prints no parsable version. A `null` is not an error by itself, and a command that requires the tool reports the missing dependency when it runs. Feature flags reflect registered commands, not tool availability, so check both objects before running a command.

### Stability

The command list and feature flags grow as commands land, so a front end must read them instead of assuming a fixed set.

## Error envelope

On failure, `--json-errors` (or the `CALPDF_JSON_ERRORS` environment variable set to `1`) writes one JSON object to stderr. The environment variable works without the CLI flag.

```json
{
  "schemaVersion": 1,
  "error": {
    "code": "CALPDF-E006",
    "message": "'qpdf' exited with status 8: damaged xref",
    "detail": { "exitCode": 8 }
  }
}
```

| Field           | Type    | Meaning                                  |
| :-------------- | :------ | :--------------------------------------- |
| `schemaVersion` | integer | Envelope version. `1` for this contract. |
| `error.code`    | string  | Stable code from the table below.        |
| `error.message` | string  | Short human-readable description.        |
| `error.detail`  | object  | Context. May be empty.                   |

`error.detail` carries context such as the file path, the tool name, and the tool exit code. A timeout adds `timedOut`. A refused overwrite is a `CALPDF-E007` with `detail.path` set to the existing file, `detail.overwrite` set to `false`, and `detail.reason` set to `exists`. Treat unknown keys as additional context.

### `detail.reason`

Overloaded codes carry a `detail.reason` string so a front end can branch without parsing the message.

| Code | `reason` values |
| :--- | :--- |
| `CALPDF-E004` | `password_required`, `wrong_password`, `encryption_would_be_removed` |
| `CALPDF-E006` | `tool_failed`, `missing_language` |
| `CALPDF-E007` | `exists`, `signed`, `concurrent_modification`, `io_error` |
| `CALPDF-E009` | `timeout` |

A missing value means the reason was not classified, so treat `reason` as optional.

### Code table

| Code          | Meaning                             |
| :------------ | :---------------------------------- |
| `CALPDF-E000` | Unclassified failure                |
| `CALPDF-E001` | Input not found or not a file       |
| `CALPDF-E002` | Invalid argument or page range      |
| `CALPDF-E003` | Invalid or unreadable PDF           |
| `CALPDF-E004` | Encrypted PDF, password required    |
| `CALPDF-E005` | External tool missing               |
| `CALPDF-E006` | External tool failed                |
| `CALPDF-E007` | Write refused or write failed       |
| `CALPDF-E008` | Validation error (ToC, form values) |
| `CALPDF-E009` | Timeout or cancellation             |

Exit codes are `0` for success, `1` for a calpdf error, and `2` for a Typer usage error. With `--json-errors` or `CALPDF_JSON_ERRORS=1`, both calpdf errors and usage errors write an envelope, and a usage error keeps exit code `2` and uses `CALPDF-E002`. Without that mode, Typer reports usage errors as plain text.

## Command payloads

The sections below record the shape each command prints today. Planned fields are marked and do not exist yet.

### Field naming

The v1 payloads use different keys for the same idea. Do not rename them, because that breaks existing consumers. New commands and v2 use `file` for the input path and `output` for a written PDF.

Input paths are `file` in most payloads and `input` in the page operations. Written PDFs are `output` in most payloads and `outputFile` in `link-refs`, where it is omitted instead of `null` on a dry run. `ocr` carries both `lang` and `language`, and `language` is the contract name.

### `export-toc`

A JSON array of bookmark entries, printed to stdout or written to `--output`. The field rules are in [ToC JSON format](toc-json-format.md).

```json
[
  {
    "title": "Chapter 1",
    "pageNumber": 11,
    "children": [
      { "title": "1.1 Definitions", "pageNumber": 11, "children": [] }
    ]
  },
  { "title": "Index", "pageNumber": null, "children": [] }
]
```

- **`pageNumber`** is a 1-indexed physical page, or `null` for a bookmark without a page target.
- **No outline** produces `[]`.

No field changes are planned for this shape.

### `apply-toc`

With `--format json` (and `--format text` remains the default), the command prints one object after a successful write. `--dry-run` returns the same shape with `dryRun: true` and no write.

```json
{
  "schemaVersion": 1,
  "file": "book.pdf",
  "output": "book.pdf",
  "inPlace": true,
  "backup": "book.pdf.bak",
  "pages": 404,
  "bookmarks": 37,
  "cleared": false,
  "dryRun": false,
  "warnings": []
}
```

- **`bookmarks`** is the number of outline entries after the write, and `cleared` is `true` when it is 0.
- **`backup`** is `null` when the write targeted a separate output file.
- **`warnings`** is reserved for non-fatal messages and is always empty in schema version 1.

### `info`

```json
{
  "schemaVersion": 1,
  "file": "book.pdf",
  "pages": 404,
  "version": "1.7",
  "sizeBytes": 12345678,
  "outline": { "topLevel": 12, "total": 37 },
  "pagesDetail": [
    { "number": 1, "width": 612.0, "height": 792.0, "rotate": 0 }
  ]
}
```

- **`pagesDetail`** has one entry per page, with the MediaBox size after rotation.
- **`outline`** counts the top-level bookmarks and the whole tree.

### `audit-toc`

```json
{
  "schemaVersion": 1,
  "summary": {
    "files": 1,
    "belowThreshold": 1,
    "errors": 0,
    "medianCoverage": 0.0594,
    "medianPer100Pages": 9.16,
    "threshold": 0.15
  },
  "files": [
    {
      "file": "book.pdf",
      "pages": 404,
      "sizeBytes": 12345678,
      "outline": { "topLevel": 12, "total": 37, "maxDepth": 3 },
      "targets": 37,
      "uniqueTargets": 24,
      "coverage": 0.0594,
      "per100Pages": 9.16,
      "firstTarget": 1,
      "lastTarget": 390,
      "maxGap": 120,
      "medianGap": 5,
      "belowThreshold": true
    }
  ]
}
```

- A file that cannot be read is reported as `{"file": ..., "error": ...}` and counts in `summary.errors`
- The median fields are `null` when no file was readable


### `enrich-toc`

A JSON array of ToC entries in the same format as `export-toc`, with extra keys that `apply-toc` ignores.

```json
[
  {
    "title": "1 Fundamentals",
    "pageNumber": 17,
    "children": [],
    "confidence": 0.9898,
    "levelConfidence": 0.95,
    "evidence": {
      "printedPage": "3",
      "printedPageEnd": null,
      "pageMapping": "page-labels",
      "headingPage": 17,
      "pageDistance": 0,
      "titleSimilarity": 1.0,
      "levelSource": "toc-prefix",
      "provenance": "reconciled_confirmed",
      "calibrationBucket": 0,
      "bodyConfirmed": true
    }
  }
]
```

- **`confidence`** is between 0 and 1 and is the only score `--min-confidence` gates.
- **`levelConfidence`** is between 0 and 1 and estimates nesting reliability.
- **`evidence`** records the printed page token, the mapping, and the match details.
- **`evidence.recovery`** and **`evidence.subtree`** appear only on entries that carry them.
- **No candidates** produces `[]`.

See [`enrich-toc`](../commands/enrich-toc.md#output) for the full key list. No field changes are planned for this shape.

### `link-refs`

One report object on stdout with `--format json` (the default). `--format text` prints a human-readable summary.

```json
{
  "schemaVersion": 1,
  "file": "book.pdf",
  "pages": 404,
  "tocPages": [3, 4, 5],
  "pageMapping": { "source": "page-labels", "segments": [] },
  "stats": {
    "detected": 220,
    "resolved": 67,
    "dropped": 153,
    "droppedByReason": { "ambiguous-section": 151, "unverified-page": 2 },
    "written": 67,
    "maxLinks": 500
  },
  "links": [
    {
      "page": 10,
      "target": 41,
      "kind": "section",
      "label": "chapter",
      "text": "Chapter 2",
      "printedPage": "2",
      "resolution": "outline",
      "rect": [61.2, 700.4, 121.8, 711.9]
    }
  ],
  "warnings": [],
  "outputFile": "book-linked.pdf"
}
```

- **`stats.written`** is the number of link annotations written, or `0` when nothing was written.
- **`outputFile`** appears only when the annotated PDF was written.
- **`links[].resolution`** names the evidence behind a link, listed in [`link-refs`](../commands/link-refs.md#output).
- **`stats.droppedByReason`** counts every dropped reference by reason.

**Planned.** A `truncated` flag when `--max-links` drops references, and a `compact` mode that omits `links` while keeping the counts.

### `ocr`

One object with the per-page OCR result.

```json
{
  "schemaVersion": 1,
  "file": "scanned-book.pdf",
  "pages": 320,
  "backend": "ocrmypdf",
  "backendVersion": "17.15.1",
  "language": "eng",
  "lang": "eng",
  "mode": "skip",
  "dpi": 300,
  "ocrPages": [1, 2, 3, 7],
  "skippedPages": [4, 5],
  "pageText": [
    { "page": 1, "source": "ocr", "text": "Contents" },
    { "page": 4, "source": "text", "text": "Already has a text layer" }
  ],
  "output": null,
  "inPlace": false,
  "backup": null,
  "warnings": []
}
```

- **`ocrPages`** lists the pages marked `ocr` or `ocr-empty`.
- **`skippedPages`** lists the remaining pages, including pages outside `--pages`.
- **`pageText[].source`** is `text`, `ocr`, or `ocr-empty`.
- **`lang`** and **`language`** both carry the Tesseract language code, and `language` is the name used by the contract.
- **Region mode** (`--bbox`) sets `mode` to `region` and `backend` to `tesseract`, echoes the requested rectangle as `bbox`, and keeps one `pageText` record per page with only the selected page carrying the region text.

| Field            | Meaning                                      |
| :--------------- | :------------------------------------------- |
| `schemaVersion`  | Contract version, `1`                        |
| `backend`        | Always `ocrmypdf`                            |
| `backendVersion` | Version of the installed ocrmypdf            |
| `mode`           | OCR mode: `skip`, `redo`, or `force`         |
| `dpi`            | Rasterization resolution                     |
| `output`         | Written PDF path (from `--pdf-output` or `--in-place`), or `null` in text-only mode |
| `inPlace`        | Whether the PDF was replaced in place        |
| `backup`         | Backup path for an in-place write, or `null` |
| `warnings`       | Non-fatal messages                           |
| `bbox`           | Requested region `[x, y, width, height]`, only in region mode |

### `search`

One object with every match, in page order.

```json
{
  "schemaVersion": 1,
  "file": "book.pdf",
  "query": "chapter",
  "options": {
    "regex": false,
    "caseSensitive": false,
    "pages": null,
    "context": 80,
    "maxResults": 200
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
  "schemaVersion": 1,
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
      "isWidget": false,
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
- **`isWidget`** marks form widgets, which are excluded unless `--include-widgets` is set.
- **`warnings`** lists skipped entries, such as an `/Annots` value that is not an array.

### `structure`

One object with the structure tree entries of a tagged PDF, in tree order.

```json
{
  "schemaVersion": 1,
  "file": "quiz.pdf",
  "pages": 4,
  "tagged": true,
  "entries": [
    { "page": 1, "role": "Document", "alt": null, "actualText": null },
    { "page": 1, "role": "H1", "alt": null, "actualText": "Question 1" },
    { "page": 2, "role": "Formula", "alt": "\\overline{A \\cup B}", "actualText": null }
  ],
  "warnings": []
}
```

- **`page`** is the 1-based page number from `/Pg`, inherited from the parent element, or `null` when it cannot be resolved.
- **`role`** is the `/S` role name without the leading slash.
- **`alt`** and **`actualText`** are the `/Alt` and `/ActualText` strings, or `null` when absent or empty.
- **`tagged`** is `false` when the document has no usable `/StructTreeRoot`.
- **`warnings`** lists skipped kids, cycles, and truncation at the depth limit.

### Page operations

Each page operation command prints one object with `--format json`.

```json
{
  "schemaVersion": 1,
  "command": "extract-pages",
  "input": "/abs/book.pdf",
  "output": "/abs/selected.pdf",
  "pages": 3,
  "warnings": [],
  "pageNumbers": [3, 1, 1]
}
```

- **`input`** is a path string, or a list of paths for `merge-pages`.
- **`output`** is the written PDF, or the output directory for `split-pages`.
- **`pages`** is the number of pages written.
- **`pageNumbers`** lists the selected or modified pages when the command has them.
- **`split-pages`** adds an `outputs` list of `{file, pages}` objects.
- **`rotate-pages`** adds `degrees`, and `crop-pages` adds `box`.
- **In-place runs** add `inPlace` and `backup`.

### `form-fields` and `fill-form`

`form-fields` prints the AcroForm inventory.

```json
{
  "schemaVersion": 1,
  "file": "/abs/forms.pdf",
  "pages": 2,
  "xfa": false,
  "fields": [
    {
      "name": "Name",
      "type": "text",
      "value": "Ada Lovelace",
      "defaultValue": null,
      "options": [],
      "readOnly": false,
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
  "schemaVersion": 1,
  "file": "/abs/forms.pdf",
  "applied": { "name": "/Yes" },
  "skipped": [{ "name": "locked", "reason": "read-only" }],
  "warnings": ["Field 'locked' is read-only and was skipped."],
  "output": "/abs/filled.pdf",
  "inPlace": false,
  "backup": null,
  "flattened": false,
  "encrypted": false
}
```

- **`applied`** contains the PDF values that were written, not the JSON input.
- **`xfa`** is `true` when the form is XFA, which `fill-form` rejects.
- **`skipped`** lists fields that were not written, with a reason.
