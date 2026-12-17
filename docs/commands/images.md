# `images`

Lists the embedded images of a PDF with their native dimensions, colour space, encoding, and stored size. With `--extract` it also writes the pixel data into a directory. The input PDF is never modified.

```bash
calpdf images book.pdf
calpdf images book.pdf --pages 2-4
calpdf images book.pdf --extract ./images
calpdf images book.pdf --extract ./images --encoding jpeg --prefix plate
```

The list is read from `pdfimages -list`, so `width` and `height` are the stored pixel dimensions, not the placement box on the page. Use `layout` for the box where the image is drawn. One page can carry more than one image, and an image with a soft mask lists the mask as its own row.

Extraction runs `pdfimages` once per contiguous page run. File names carry the run's first page, such as `image-p2-000.png`, and the report pairs each file with its list row. When the counts differ, the files are reported unpaired with a warning instead of guessing.

## Options

| Option                       | Default | Description                                              |
| :--------------------------- | :------ | :------------------------------------------------------- |
| `--pages TEXT`               | all     | Pages to inspect, such as `1,4-6` or `9-`                |
| `--extract DIRECTORY`        | none    | Existing directory to write extracted images into        |
| `--encoding [png\|jpeg\|native]` | `png` | Extraction encoding. `native` keeps the stored codec     |
| `--prefix TEXT`              | `image` | File-name prefix for extracted images                     |
| `-f`, `--format [json\|text]` | `json`  | Output format                                            |

## Output

```json
{
  "schema_version": 1,
  "file": "book.pdf",
  "pages": 4,
  "selection": "2-4",
  "count": 1,
  "images": [
    {
      "page": 2,
      "num": 0,
      "type": "image",
      "width": 64,
      "height": 64,
      "color": "gray",
      "components": 1,
      "bpc": 8,
      "encoding": "image",
      "interpolated": false,
      "object": "12 0",
      "x_ppi": 8,
      "y_ppi": 6,
      "size_bytes": 617
    }
  ],
  "warnings": [],
  "extracted": [
    {
      "file": "/scratch/images/image-p2-000.png",
      "paired": true,
      "page": 2,
      "num": 0,
      "width": 64,
      "height": 64,
      "encoding": "image"
    }
  ]
}
```

- `images` carries one record per listed image in page order. `num` is the pdfimages index, `encoding` is the stored codec such as `image` (Flate), `jpeg`, or `jpx`, and `object` is the PDF object number and generation.
- `x_ppi` and `y_ppi` are the effective placement resolution, and they are `0` when the placement carries none.
- `size_bytes` is the stored stream size, not the decoded pixel size.
- `extracted` appears only with `--extract`. A paired entry maps the file to its list row, and an unpaired entry carries only `file` and `paired: false`.
- `selection` echoes the page selection, and it is `null` when every page was read.
- `warnings` reports unpaired extracted files.

Text output prints one line per image plus each written file.

## Errors

| Code          | Condition                                               |
| :------------ | :------------------------------------------------------ |
| `CALPDF-E001` | Input file missing                                      |
| `CALPDF-E002` | Invalid page selection                                  |
| `CALPDF-E003` | Unreadable or zero-page PDF                             |
| `CALPDF-E004` | Encrypted input, decrypt it first with `qpdf --decrypt` |
| `CALPDF-E005` | `pdfimages` is missing from PATH                        |
| `CALPDF-E006` | Extraction directory does not exist                     |

## Related

[`layout`](layout.md) reports the placement box of each image, [`extract-cover`](extract-cover.md) pulls the largest image on one page, and [`render`](../reference/json-contracts.md) turns pages into images.
