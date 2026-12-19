# `info`

Displays a PDF's page count, specification version, and file size, plus its [bookmark count](../reference/glossary.md#outline) (total and top-level) and page dimensions.

```bash
calpdf info book.pdf
calpdf info book.pdf --format json -o info.json
```

## Options

| Option                        | Default | Description                                                                                                                                                                        |
| :---------------------------- | :------ | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-f`, `--format [text\|json]` | `text`  | `text` prints a summary with the first five page sizes plus the count of remaining pages. `json` outputs machine-readable metadata including individual dimensions for every page. |
| `-o`, `--output PATH`         | stdout  | Write JSON output to `PATH`. Has no effect (and prints a warning) when `--format text` is active.                                                                                  |
| `--overwrite`                 | Off     | Replace an existing output file.                                                                                                                                                   |

## Output

With `--format json`, one object is printed:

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

| Field         | Meaning                                                       |
| :------------ | :------------------------------------------------------------ |
| `file`        | Input path.                                                   |
| `pages`       | Page count.                                                   |
| `version`     | PDF specification version.                                    |
| `size_bytes`   | File size in bytes.                                           |
| `outline`     | Bookmark counts: `top_level` entries and `total` entries in the whole tree. |
| `pages_detail` | One entry per page with the MediaBox size after rotation and the rotation angle. |

