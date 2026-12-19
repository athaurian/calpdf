# `model`

Builds the canonical document model of a PDF. The model is the typed intermediate representation shared by calpdf, the pdf-tools plugin, and the evaluation harness. Every page carries its text and its blocks in reading order, with lines, spans and provenance where a producer supplies them. The PDF is read and never modified.

```bash
calpdf model book.pdf
calpdf model book.pdf --view markdown
calpdf model book.pdf --pages 1-3 --include-provenance
calpdf model book.pdf --include-raw --out model.json
calpdf model book.pdf --view text --max-chars 2000
```

Blocks are stored in reading order, and the array index is the order, while a block id is page-scoped and never reused. Page text is derived from every block's text joined in order, skipping headers and footers, and captions and formulas stay in place, with a formula block always carrying its transcription in `text`.

## Raw primitives

`--include-raw` adds low-level primitives to each page:

- Per-character boxes
- Drawn rules
- Embedded images
- Tagged structure

Raw data is excluded from the document hash, so turning it on or off never changes a patch base or a determinism check.

## Views

| View       | Output                                             |
| :--------- | :------------------------------------------------- |
| `json`     | The model as JSON                                  |
| `text`     | Page text, pages separated by a form feed          |
| `markdown` | Blocks rendered by kind, with tables as GFM tables |
| `latex`    | Display formulas as equation environments          |
| `html`     | Tables as HTML tables, other blocks as paragraphs  |

## Options

| Option                                       | Default | Description                                |
| :------------------------------------------- | :------ | :----------------------------------------- |
| `--pages TEXT`                               | all     | Pages to model, such as `1,4-6` or `9-`    |
| `--view [json\|text\|markdown\|latex\|html]` | `json`  | Output view                                |
| `--out PATH`                                 | stdout  | Output path, `-` for stdout                |
| `--include-provenance`                       | off     | Include block provenance in JSON           |
| `--include-raw`                              | off     | Include raw primitives in JSON             |
| `--max-chars INTEGER`                        | `0`     | Output cap in characters, `0` for no limit |

## Output

```json
{
  "schema_version": 1,
  "id": "doc-5f25f97604e682d3",
  "state": "extracted",
  "revision": 0,
  "source": {
    "path": "/abs/book.pdf",
    "sha256": "5f25f9...",
    "size_bytes": 120000,
    "mime": "application/pdf",
    "page_count": 3
  },
  "meta": {
    "title": "Book",
    "encrypted": false,
    "tagged": false,
    "page_labels": null
  },
  "pages": [
    {
      "id": "doc-5f25f97604e682d3:p0001",
      "number": 1,
      "label": null,
      "width": 612.0,
      "height": 792.0,
      "rotation": 0,
      "crop_box": null,
      "media_box": [0.0, 0.0, 612.0, 792.0],
      "text": "Hello world",
      "blocks": [
        {
          "id": "b1",
          "kind": "paragraph",
          "bbox": [72.0, 69.3, 300.0, 81.3],
          "text": "Hello world"
        }
      ],
      "warnings": []
    }
  ],
  "outline": [],
  "warnings": []
}
```

Provenance is omitted from blocks unless `--include-provenance` is passed. Optional fields are omitted when absent, while required collections such as `blocks` stay present, empty when a page has no content.
