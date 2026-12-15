# ToC JSON format

[`export-toc`](../commands/export-toc.md) and [`apply-toc`](../commands/apply-toc.md) use a UTF-8 JSON array of bookmark objects. [`enrich-toc`](../commands/enrich-toc.md) writes the same format with extra keys. Top-level array items are root bookmarks, and nested items are stored in each entry's `children` array.

```json
[
  {
    "title": "Preface",
    "page_number": 5,
    "children": []
  },
  {
    "title": "Chapter 1: Foundations",
    "page_number": 11,
    "children": [
      {
        "title": "1.1 Definitions",
        "page_number": 11,
        "children": []
      },
      {
        "title": "1.2 Examples",
        "page_number": 18,
        "children": []
      }
    ]
  }
]
```

## Field rules

| Field        | Type                | Rules                                                                                                                                                                       |
| :----------- | :------------------ | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `title`      | `string`            | Required. Must be non-empty when passed to `apply-toc`.                                                                                                                     |
| `page_number` | `integer` or `null` | Required. 1-indexed [physical page](../glossary.md#physical-page) number (`1` to total pages). Always refers to the physical PDF page, not custom display labels like `iv`. |
| `children`   | `array`             | Required. List of child bookmark objects (`[]` when the bookmark has no children).                                                                                          |

`apply-toc` ignores extra keys such as `confidence`, `level_confidence`, and `evidence`.

### Null page numbers

A PDF can contain section header bookmarks without a page [destination](../glossary.md#destination). `export-toc` exports these as `"page_number": null` so no hierarchy data is lost, but `apply-toc` requires every bookmark to point to a valid integer page. Assign a page number or remove the entry before running `apply-toc`.
