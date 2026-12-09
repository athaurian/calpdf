# `ocr`

Extracts text from PDF pages that have no text layer, using `pdftoppm` to render
the page and `tesseract` to recognize it. The PDF is never modified.

```bash
# OCR every page without a text layer, JSON to stdout
calpdf ocr scanned-book.pdf

# Write the per-page text to a file
calpdf ocr scanned-book.pdf -o pages.json

# Human-readable output for a quick look
calpdf ocr scanned-book.pdf --format text

# Re-OCR everything, for example after changing the language
calpdf ocr scanned-book.pdf --force --lang eng
```

## Requirements

`poppler` (`pdftotext`, `pdftoppm`) and `tesseract` must be on `PATH`. The command
reports which one is missing instead of failing obscurely. Tesseract language data
is installed separately, and the language code is passed through with `--lang`.

## Options

| Option                  | Default | Description                                                       |
| :---------------------- | :------ | :---------------------------------------------------------------- |
| `-o`, `--output PATH`   | stdout  | Write output to `PATH`. Ignored with a warning for `--format text` |
| `--format [json\|text]`  | `json`  | Output format                                                     |
| `--dpi INTEGER`         | `300`   | Render resolution. Higher is slower and more accurate              |
| `--lang TEXT`           | `eng`   | Tesseract language code                                           |
| `--force`               | off     | OCR every page, even pages that already have text                  |
| `-j`, `--jobs INTEGER`  | `2`     | Pages to OCR in parallel                                          |

## Output

JSON output has one record per page, in page order.

```json
{
  "file": "scanned-book.pdf",
  "pages": 320,
  "dpi": 300,
  "lang": "eng",
  "ocrPages": [1, 2, 3, 7],
  "pageText": [
    {"page": 1, "source": "ocr", "text": "Contents\n1 Introduction 1"},
    {"page": 4, "source": "text", "text": "Already has a text layer"}
  ]
}
```

- `ocrPages` lists the pages that were rendered and recognized
- `source` is `ocr` for recognized pages and `text` for pages whose existing text
  layer was kept

Text output prints each page under a `===== page N (source) =====` marker.

## Related

The output feeds ToC work: [`audit-toc`](audit-toc.md) ranks bookmark coverage, and
the recognized text can validate entries exported with [`export-toc`](export-toc.md).
