# `annotations`

Lists the annotations attached to a PDF's pages. Widget annotations are excluded unless `--include-widgets` is given.

```bash
calpdf annotations book.pdf
calpdf annotations book.pdf --format text
calpdf annotations book.pdf --pages 1-10
calpdf annotations book.pdf --include-widgets
```

The command only reads the PDF. Indirect objects in each page's `/Annots` array are resolved, and malformed entries are skipped with a warning instead of failing the run.

## Options

| Option                        | Default | Description                               |
| :---------------------------- | :------ | :---------------------------------------- |
| `--pages TEXT`                | all     | Pages to inspect, such as `1,4-6` or `9-` |
| `--include-widgets`           | off     | Include form widget annotations           |
| `-f`, `--format [json\|text]` | `json`  | Output format                             |

## Output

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

- `annotations` contains one record per annotation, ordered by page and then by position in the page's `/Annots` array.
- `page` is the 1-based page number.
- `rect` is the annotation rectangle in PDF units, or `null` when it is malformed.
- `contents` is the `/Contents` text, or `null` when absent.
- `author` is the `/T` entry, or `null` when absent.
- `name` is the `/NM` entry, or `null` when absent.
- `flags` is the `/F` bit field. Flag 2 marks a hidden annotation, for example.
- `is_widget` marks form field widgets, which are excluded unless `--include-widgets` is given.
- `relation` describes the `/Popup` or `/IRT` target, recording its type, object reference, subtype, and name, or is `null` when the annotation has no relation.
- `warnings` lists skipped entries, such as an `/Annots` value that is not an array or an entry without a subtype.

Text output prints one line per annotation with its subtype and recorded fields.
