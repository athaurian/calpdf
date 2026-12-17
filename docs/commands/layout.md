# `layout`

Reports per-page layout geometry that plain text extraction loses, including character boxes and the vector rules behind fraction bars and table borders. Each page entry also lists image boxes and detected tables with their cell text. The PDF is read with `pdfplumber` and never modified.

```bash
calpdf layout book.pdf
calpdf layout book.pdf --pages 1-3 --no-tables
calpdf layout book.pdf --pages 7 --format text
calpdf layout book.pdf --max-chars 0
```

Math documents draw fraction bars, radical overbars, and table borders as vector rules, which text extraction cannot see. The report exposes those rules as lines, rectangles, and curves. Each record carries its box, line width, and stroke or fill flags. Character records carry the font and size of every glyph, so the plugin can reconstruct superscripts and subscripts from geometry.

Coordinates are PDF points with a top-left origin. The `y` axis grows downward from the top of the displayed page. Page width and height are the displayed size after rotation, and `rotation` records the clockwise page rotation.

`--max-chars` caps character records. The `char_count` field is the real number of characters on the page and `chars_truncated` reports whether `chars` was cut. Table detection can be slow on large pages, so `--no-tables` skips it.

## Options

| Option                        | Default | Description                                          |
| :---------------------------- | :------ | :--------------------------------------------------- |
| `--pages TEXT`                | all     | Pages to inspect, such as `1,4-6` or `9-`            |
| `--tables` / `--no-tables`    | on      | Detect tables and report their cells                 |
| `--max-chars INTEGER`         | `2000`  | Maximum character records per page, `0` for no limit |
| `-f`, `--format [json\|text]` | `json`  | Output format                                        |

## Output

```json
{
  "schema_version": 1,
  "file": "quiz.pdf",
  "pages": 4,
  "options": { "pages": "2", "tables": true, "max_chars": 2000 },
  "layout": [
    {
      "page": 2,
      "width": 612.0,
      "height": 792.0,
      "rotation": 0,
      "text": "Question 3",
      "char_count": 10,
      "chars": [
        {
          "text": "Q",
          "x": 72.0,
          "y": 69.3,
          "width": 9.33,
          "height": 12.0,
          "size": 12.0,
          "font": "Helvetica"
        }
      ],
      "chars_truncated": false,
      "rules": [
        {
          "kind": "rect",
          "x": 100.4,
          "y": 120.0,
          "width": 11.76,
          "height": 0.6,
          "line_width": 1.0,
          "stroke": false,
          "fill": true
        }
      ],
      "images": [],
      "tables": [
        {
          "x": 72.0,
          "y": 300.0,
          "width": 240.0,
          "height": 48.0,
          "row_count": 2,
          "column_count": 2,
          "rows": [
            ["x", "f(x)"],
            ["2", "4"]
          ]
        }
      ]
    }
  ],
  "warnings": []
}
```

- `layout` has one entry per selected page, in page order.
- `width`, `height`, and `rotation` describe the displayed page.
- `text` is the reading-order text and `char_count` counts every character on the page.
- `chars` contains `text`, `x`, `y`, `width`, `height`, `size`, and `font`, with `x` and `y` at the top-left corner of the glyph box.
- `chars_truncated` is `true` when `--max-chars` cut the list.
- `rules` merges lines, rectangles, and curves, sorted by `y` then `x`. Each record carries `kind` and the box, plus `points` for the element's own point list (line endpoints, rectangle corners, curve control points), `line_width`, and the `stroke`/`fill` flags. `points` is an empty list when pdfplumber reports none.
- `images` reports each image's `name`, box, and source pixel size.
- `tables` reports each detected table's box, row and column counts, and `rows` of cell text. An empty cell is `""`.
- `options` echoes the request.
- `warnings` reports pages that could not be read and a missing text layer.

Text output prints one summary line per page plus each table's rows.

## Errors

| Code          | Condition                                               |
| :------------ | :------------------------------------------------------ |
| `CALPDF-E001` | Input file missing                                      |
| `CALPDF-E002` | Invalid page selection                                  |
| `CALPDF-E003` | Unreadable or zero-page PDF                             |
| `CALPDF-E004` | Encrypted input, decrypt it first with `qpdf --decrypt` |

A malformed page is skipped with a warning instead of failing the run.

## Related

[`search`](search.md) finds text matches, [`structure`](structure.md) exposes tagged structure text, and [`ocr`](ocr.md) adds a text layer to scanned pages.
