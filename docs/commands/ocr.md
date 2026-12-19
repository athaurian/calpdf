# `ocr`

Runs [OCR](../reference/glossary.md#ocr) on a PDF with `ocrmypdf` and reports the text of
every page. The default is text-only mode, which never modifies the input. Use
`--pdf-output` or `--in-place` to write a PDF with an embedded
[text layer](../reference/glossary.md#text-layer). With `--bbox`, one region of one page
is rendered with `pdftoppm` and recognized with Tesseract instead. With
`--layout-aware`, each page is segmented into columns, blocks and tables, and
every region is OCRed in reading order.

```bash
# OCR pages without a text layer, JSON report to stdout
calpdf ocr scanned-book.pdf

# Write the per-page report to a file
calpdf ocr scanned-book.pdf -o pages.json

# Human-readable output for a quick look
calpdf ocr scanned-book.pdf --format text

# Re-OCR a mixed document, only the first 20 pages
calpdf ocr mixed.pdf --mode force --pages 1-20

# OCR one formula region on page 3: x,y,width,height in points, top-left origin
calpdf ocr slides.pdf --pages 3 --bbox 72,120,300,80

# Segment pages into columns, blocks and tables, then OCR each region
calpdf ocr two-column.pdf --layout-aware

# Tune the Tesseract engine for a dense table
calpdf ocr table.pdf --layout-aware --psm 6 --oem 1

# Write a searchable PDF
calpdf ocr scanned-book.pdf --pdf-output searchable.pdf

# Rewrite the input and keep scanned-book.pdf.bak
calpdf ocr scanned-book.pdf --in-place
```

## Requirements

| Tool        | Purpose                                                                                          |
| :---------- | :----------------------------------------------------------------------------------------------- |
| `ocrmypdf`  | Text-layer creation, page preprocessing and OCR orchestration                                    |
| `tesseract` | Recognition engine, with the [language data](../reference/glossary.md#language-data) you request |
| `pdftotext` | Per-page text extraction from the input and the OCRed PDF                                        |
| `gs`        | Optional. Ghostscript is used for rasterization when available                                   |
| `unpaper`   | Optional. Required by `--clean`                                                                  |
| `pdftoppm`  | Optional. Required by `--ocr-images`, `--deskew`, `--bbox`, and `--layout-aware`                 |

The command reports the missing tool by name instead of failing obscurely.
Requested languages are checked against `tesseract --list-langs`, and the error
lists the languages that are installed.

## Mechanism

1. Validation covers the input file, the page range, the required tools, the
   language data, and free disk space. Encrypted input is refused, and signed
   input is refused unless `--invalidate-signatures` is set.
2. `ocrmypdf` writes a temporary PDF with the text layer plus a sidecar text
   file.
3. `pdftotext` reads the temporary PDF, so every page has exactly one text
   entry even when `ocrmypdf` skips pages.
4. The text before and after OCR is compared per page, and each page is marked
   `text`, `ocr`, or `ocr-empty`.
5. In text-only mode the temporary PDF is deleted. In write mode it is
   installed atomically, and an in-place write keeps the original as `.bak`.

## Modes

| Mode    | Behavior                                                                                   |
| :------ | :----------------------------------------------------------------------------------------- |
| `skip`  | Default. Keep pages that already have text and OCR only pages without it                   |
| `redo`  | Remove a hidden OCR layer, keep visible text, and OCR the raster content again             |
| `force` | Rasterize every page and OCR it, keeping links. `--force` is the old spelling of this mode |

## Region OCR

`--bbox x,y,width,height` OCRs one rectangle of one page. The values are PDF
points from the top-left corner of the displayed page, which is the CropBox
after rotation. `--pages` must select exactly one page, so `--bbox` without
`--pages` is rejected on a multi-page document.

The region is rendered with `pdftoppm` at `--dpi` and passed to Tesseract with
`--lang`, `--psm`, and `--oem`, the same options used for `--ocr-images`. The
bbox is checked against the page:

- A bbox that extends past the page is clamped, with a warning.
- A bbox that does not intersect the page is rejected with `CALPDF-E002`.

Region mode is text-only, so it refuses `--pdf-output` and `--in-place` with
`CALPDF-E002` and bypasses the `ocrmypdf` pipeline. The OCR mode and the page
preprocessing flags have no effect, because that pipeline never runs. The
report still keeps the normal per-page shape, with the region text on the
selected page and the requested bbox echoed as `bbox`.

## Layout-aware OCR

`--layout-aware` OCRs a page region by region instead of as one image. The
page is rendered once, and each region is then recognized in this order:

1. Tesseract's TSV output supplies the text-line boxes, and `pdfplumber`
   supplies the detected tables.
2. Lines inside a table are dropped, and recursive XY cuts group the remaining
   lines into blocks.
3. Blocks and tables are ordered together with the same algorithm.
4. Each block and table cell is OCRed from its own crop.

Because each region is recognized from its own crop, a two-column page is read
column by column and a table is read row by row instead of being interleaved.

A vertical cut separates columns and a horizontal cut separates stacked bands.
The algorithm cuts at the widest gap, and a vertical cut takes precedence on
ties so a column gutter is preferred.

Table rows join their cells with a pipe surrounded by spaces. The engine call
is tuned per block:

- Single-line blocks use page segmentation mode 7, while multi-line blocks use
  mode 6.
- `--psm` sets the mode for the first full-page pass.
- Both `--psm` and `--oem` apply to every Tesseract call.

Layout-aware OCR is text-only and refuses `--pdf-output`, `--in-place`,
`--bbox`, and `--ocr-images` with `CALPDF-E002`. Table detection reads the
vector lines in the PDF, so a scanned page that is one large image has no
detected tables and segmentation uses its text lines alone.

## Page ranges

`--pages` accepts `N` (one page), `N-M` (a range), `N-` (through the last page),
comma-separated tokens such as `1-3,7`, and `end` for the last page. A zero
page, a reversed range or a page past the document is rejected with
`CALPDF-E002`.

## Options

| Option                        | Default | Description                                                                                                                                             |
| :---------------------------- | :------ | :------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `-o`, `--output PATH`         | stdout  | Write the JSON report or the text output to `PATH`                                                                                                      |
| `--overwrite`                 | Off     | Replace an existing output file.                                                                                                                        |
| `-f`, `--format [json\|text]` | `json`  | Output format                                                                                                                                           |
| `--dpi INTEGER`               | `300`   | Oversampling resolution, passed to `ocrmypdf --oversample`                                                                                              |
| `--lang`, `--language TEXT`   | `eng`   | Tesseract language code, for example `eng` or `eng+deu`                                                                                                 |
| `--mode [skip\|redo\|force]`  | `skip`  | How to treat pages that already have text                                                                                                               |
| `--pages TEXT`                | all     | Page range to OCR                                                                                                                                       |
| `--bbox TEXT`                 | none    | OCR one region of one page: `x,y,width,height` in points, top-left origin. Requires `--pages` with one page and refuses `--pdf-output` and `--in-place` |
| `--layout-aware`              | off     | Segment each page into columns, blocks, and tables and OCR every region in reading order. Text-only                                                     |
| `--psm INTEGER`               | auto    | Page segmentation mode, `0`-`13`. Passed to `ocrmypdf --tesseract-pagesegmode`                                                                          |
| `--oem INTEGER`               | auto    | OCR engine mode, `0`-`3`. Passed to `ocrmypdf --tesseract-oem`                                                                                          |
| `-j`, `--jobs INTEGER`        | `2`     | Parallel workers, clamped to the CPU count                                                                                                              |
| `--deskew`                    | off     | Deskew pages before OCR                                                                                                                                 |
| `--rotate-pages`              | off     | Detect and correct page orientation                                                                                                                     |
| `--clean`                     | off     | Clean scanning noise before OCR                                                                                                                         |
| `--ocr-images`                | off     | OCR images embedded in the selected pages, reported in `image_text`                                                                                     |
| `--min-text-chars INTEGER`    | `0`     | In `skip` mode, re-OCR pages whose text is shorter than this                                                                                            |
| `--remove-background`         | off     | Remove gray or color backgrounds                                                                                                                        |
| `--invalidate-signatures`     | off     | OCR a signed PDF anyway, invalidating the signature                                                                                                     |
| `--pdf-output PATH`           | none    | Write the OCRed PDF here                                                                                                                                |
| `--in-place`                  | off     | Rewrite the input PDF, keeping a `.bak` backup                                                                                                          |
| `--timeout INTEGER`           | `0`     | Time limit in seconds, `0` for no limit. Also passed as `ocrmypdf --tesseract-timeout`                                                                  |
| `--force`                     | off     | Deprecated. Same as `--mode force`                                                                                                                      |

Use either `--pdf-output` or `--in-place`, not both. `--pdf-output` equal to the
input path is treated as an in-place write.

## Output

JSON output has one record per page, in page order. The `page_text` list is
abridged in the example below.

```json
{
  "schema_version": 1,
  "file": "mixed.pdf",
  "pages": 3,
  "backend": "ocrmypdf",
  "backend_version": "17.15.1",
  "language": "eng",
  "lang": "eng",
  "mode": "skip",
  "dpi": 300,
  "ocr_pages": [2, 3],
  "skipped_pages": [1],
  "page_text": [
    { "page": 1, "source": "text", "text": "Already has a text layer" },
    { "page": 2, "source": "ocr", "text": "Scanned page text" }
  ],
  "output": null,
  "in_place": false,
  "backup": null,
  "warnings": []
}
```

- `source` is `text` when the existing layer was kept, `ocr` when OCR produced
  text, and `ocr-empty` when OCR ran but found nothing. In `redo` mode every
  selected page is reported as `ocr` or `ocr-empty`, because it is re-processed
  even when the text is unchanged.
- `ocr_pages` lists pages marked `ocr` or `ocr-empty`.
- `skipped_pages` lists the remaining pages, including pages outside `--pages`.
- `image_text` lists embedded-image OCR results with `page`, `bbox` and `text`,
  and `image_ocr_pages` lists their pages. Both appear only with `--ocr-images`.
- `output` is the written PDF path, or `null` in text-only mode.
- `in_place` is `true` when the input was rewritten, and `backup` is then the
  `.bak` path.
- `warnings` carries non-fatal notes such as a tagged input or an existing
  backup that was kept.
- `lang` is kept for compatibility and equals `language`.
- In region mode, `bbox` echoes the requested rectangle, `mode` is `region`,
  `backend` is `tesseract`, and `page_text` keeps one record per page with only
  the selected page carrying the region text.
- In layout-aware mode, `mode` echoes the requested `skip`, `redo`, or `force`,
  `backend` is `tesseract`, `layout_aware` is `true`, the `psm`/`oem` engine
  options are echoed, and each OCRed page entry carries `region_count`.

Text output prints each page under a `===== page N (source) =====` marker. In
region mode it prints the bbox and the region text instead.

## Write mode

With `--pdf-output`, the OCRed PDF is written to the new path and the input is
left unchanged. With `--in-place`, the original is copied to `<name>.bak` first
if no backup exists, and the new PDF replaces the input atomically. An existing
`.bak` is never overwritten.

Signed input is refused with `CALPDF-E007` because OCR invalidates the
signature. Pass `--invalidate-signatures` to proceed anyway.

## Errors

Codes are defined in [Errors](../reference/errors.md).

| Code          | Condition                                                                                           |
| :------------ | :-------------------------------------------------------------------------------------------------- |
| `CALPDF-E001` | Input file missing                                                                                  |
| `CALPDF-E002` | Invalid page range, bbox, or argument                                                               |
| `CALPDF-E003` | Unreadable or zero-page PDF                                                                         |
| `CALPDF-E004` | Encrypted input, decrypt it first with `qpdf --decrypt`                                             |
| `CALPDF-E005` | A required tool is missing, such as `ocrmypdf`, `tesseract`, `pdftotext`, or `pdftoppm`             |
| `CALPDF-E006` | Missing language data or a non-zero `ocrmypdf`, `pdftoppm`, or `tesseract` exit, with a stderr tail |
| `CALPDF-E007` | Signed input, insufficient disk space, or a failed write                                            |
| `CALPDF-E009` | Timeout. The process group is killed and nothing is written                                         |

## Related

The report feeds ToC work: [`audit-toc`](audit-toc.md) ranks bookmark coverage,
and the recognized text can validate entries exported with
[`export-toc`](export-toc.md). [`link-refs`](link-refs.md) reads the text layer
written by `--pdf-output` or `--in-place`.
