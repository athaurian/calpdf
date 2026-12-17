# `capabilities`

Reports the machine-readable contract that front ends use to discover what this
`calpdf` build can do. It prints one JSON object and never reads or writes a
PDF.

```bash
calpdf capabilities --format json
```

## Output

| Field            | Meaning                                                                                                                                            |
| :--------------- | :------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema_version` | Contract version. A front end must reject any value it does not recognize.                                                                         |
| `calpdf_version` | Installed package version.                                                                                                                         |
| `commands`       | Top-level command names registered directly on the CLI, in alphabetical order. The `library` group is not listed.                                  |
| `features`       | Capability flags derived from the commands each feature requires.                                                                                  |
| `external_tools` | Versions of `ocrmypdf`, `tesseract`, `qpdf`, `pdftotext`, `pdftoppm`, `pdftohtml`, `pdfimages`, and `gs`, or `null` when a tool is missing or its version cannot be parsed. |

## Options

| Option           | Default | Meaning                                          |
| :--------------- | :------ | :----------------------------------------------- |
| `-f`, `--format` | `json`  | Output format. The contract defines `json` only. |

### Feature flags

| Flag             | Requires                                                    |
| :--------------- | :---------------------------------------------------------- |
| `ocr`            | `ocr`                                                       |
| `ocr_text_layer` | `ocr`, which can write a text-layer PDF with `--pdf-output` |
| `search`         | `search`                                                    |
| `annotations`    | `annotations`                                               |
| `pages`          | the five page commands                                      |
| `forms`          | `form-fields` and `fill-form`                               |
| `encryption`     | not implemented across the command surface, so always false |

A front end treats a `false` flag as "do not call this feature" and falls
back to a smaller tool set instead of invoking a missing command. A `true` flag
only means the command is registered. It does not guarantee that the external
tool the command requires is installed, so check `external_tools` as well.

## Example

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
    "encryption": false
  },
  "external_tools": {
    "ocrmypdf": "17.15.1",
    "tesseract": "5.5.5",
    "qpdf": "12.4.3",
    "pdftotext": "26.11.0",
    "pdftohtml": "26.11.0",
    "pdfimages": "26.11.0",
    "gs": "10.08.1"
  }
}
```

The command list is read from the registered CLI and is a contract. A front end must tolerate commands and feature flags added in later versions.
