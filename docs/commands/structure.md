# `structure`

Shows the structure tree text of a tagged PDF. Each structure element is
listed in tree order with its role, its page number when `/Pg` resolves to a
page, and its `/Alt` and `/ActualText` entries.

```bash
calpdf structure book.pdf
calpdf structure book.pdf --format text
```

Tagged PDFs carry a logical structure tree next to the page content. Screen
readers use it, and a tagged math document keeps the exact formula in `/Alt`
or `/ActualText`. The command reads `/StructTreeRoot` with `pikepdf` and never
modifies the PDF.

An untagged PDF returns an empty `entries` list with `tagged` set to `false`.
Malformed entries are skipped and reported in `warnings`.

## Options

| Option                        | Default | Description   |
| :---------------------------- | :------ | :------------ |
| `-f`, `--format [json\|text]` | `json`  | Output format |

## Output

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

- `entries` is in structure tree order, depth first.
- `page` is the 1-based page number from `/Pg`, inherited from the parent
  element when the element has none, or `null` when it cannot be resolved.
- `role` is the `/S` role name without the leading slash.
- `alt` is `/Alt` and `actual_text` is `/ActualText`, each `null` when absent or
  empty.
- `tagged` is `false` when the document has no usable `/StructTreeRoot`.
- `warnings` lists skipped kids, cycles, and truncation at the depth limit.

Text output prints one line per entry with its page, role, and any alt or
actual text.

## Errors

| Code          | Condition                                               |
| :------------ | :------------------------------------------------------ |
| `CALPDF-E001` | Input file missing                                      |
| `CALPDF-E003` | Unreadable or zero-page PDF                             |
| `CALPDF-E004` | Encrypted input, decrypt it first with `qpdf --decrypt` |

Malformed structure trees are not errors. The command keeps the entries it can
read and reports the rest in `warnings`.
