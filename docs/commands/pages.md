# Page commands

Five commands work on whole pages: `extract-pages`, `merge-pages`,
`split-pages`, `rotate-pages`, and `crop-pages`. They share one page-spec
grammar and one write policy. Outputs are written to a temporary file in the
destination directory, fsynced, and renamed into place, so a failure does not
write a partial PDF. An existing output file is rejected unless `--overwrite`
is passed, and in-place writes are not affected by that rule.

## Page specs

A page spec is a comma-separated list of 1-based page numbers and ranges,
evaluated against the document page count.

| Spec      | Meaning                              |
| :-------- | :----------------------------------- |
| `4`       | Page 4 only.                         |
| `4-6`     | Pages 4, 5, and 6.                   |
| `4-`      | Page 4 through the last page.        |
| `3,1-2,5` | Pages 3, 1, 2, and 5, in that order. |

Order is preserved and duplicates are allowed, which means `3,1,1` extracts
page 3 followed by page 1 twice. Page numbers must be at least 1 and at most the
document page count. A range must not end before it starts, and empty
elements such as `1,,2` are rejected. The `end` keyword that `ocr` accepts is
not supported here, use an open range such as `4-` instead.

## `extract-pages`

Writes a new PDF with the selected pages.

```bash
calpdf extract-pages book.pdf --pages 3,1,1 --output selected.pdf
calpdf extract-pages book.pdf --pages 1-10 --output chapter.pdf
```

| Option                  | Default  | Description                      |
| :---------------------- | :------- | :------------------------------- |
| `--pages SPEC`          | Required | Pages to extract.                |
| `-o`, `--output PATH`   | Required | Path of the PDF to write.        |
| `--overwrite`           | Off      | Replace an existing output file. |
| `-f`, `--format FORMAT` | `text`   | `text` or `json`.                |

The document info and XMP metadata are copied from the input. Outlines and
page labels are not, because their targets may no longer exist. The output
must differ from the input.

## `merge-pages`

Concatenates the input PDFs in input order.

```bash
calpdf merge-pages front.pdf body.pdf index.pdf --output book.pdf
```

| Option                  | Default  | Description                      |
| :---------------------- | :------- | :------------------------------- |
| `INPUT...`              | Required | Input PDFs, in merge order.      |
| `-o`, `--output PATH`   | Required | Path of the merged PDF to write. |
| `--overwrite`           | Off      | Replace an existing output file. |
| `-f`, `--format FORMAT` | `text`   | `text` or `json`.                |

Merge behavior:

- **Metadata and page sizes:** Document info and XMP metadata are copied from
  the first input. Every page preserves its own page boxes (`MediaBox`,
  `CropBox`), and a warning is added when inputs have differing page sizes.
- **Outlines:** Every input outline is concatenated with a page offset.
  Entries deeper than 10 levels are dropped with a warning.
- **Page labels:** Every input label tree is concatenated with a page offset.
  For a document without labels, the command writes its physical page numbers
  as decimal labels, which fills gaps in the merged sequence.
- **Forms:** Interactive forms are dropped with a warning. Merged field names
  would otherwise collide, and renamed fields can point at the wrong widget.
- **Encryption:** An encrypted input is refused with `CALPDF-E004`. Decrypt it
  first.

## `split-pages`

Splits one PDF into one file per chunk or range inside an output directory.

```bash
calpdf split-pages book.pdf --every 50 --output-dir parts
calpdf split-pages book.pdf --ranges 1-10,11- --output-dir parts
```

| Option                  | Default  | Description                                  |
| :---------------------- | :------- | :------------------------------------------- |
| `--every N`             | None     | Fixed-size chunks of N pages.                |
| `--ranges SPEC`         | None     | One output file per comma-separated element. |
| `--output-dir DIR`      | Required | Directory that receives the split PDFs.      |
| `--overwrite`           | Off      | Replace an existing output directory.        |
| `-f`, `--format FORMAT` | `text`   | `text` or `json`.                            |

Exactly one of `--every` or `--ranges` is required, and `--every` must be at
least 1. Files are named `<stem>-part-001.pdf`, `<stem>-part-002.pdf`, and so
on. Every part is written into a staging directory first, and the staging
directory is renamed into place only when all parts succeed. An existing
destination is refused unless `--overwrite` is set. A symbolic-link destination
is refused, because replacing it would write to the link path instead of the
directory it names.

With `--overwrite`, the old directory is moved aside before the staging
directory is renamed into place, and moved back if the rename fails. POSIX has
no atomic directory swap, so a crash after the old directory is moved aside and
before the rename can strand it under a hidden `.calpdf-split-old-*` name.
Inspect the parent directory if a split is interrupted.

## `rotate-pages`

Adds a right-angle rotation to the selected pages.

```bash
calpdf rotate-pages book.pdf --degrees 90 --pages 1-3 --output rotated.pdf
calpdf rotate-pages book.pdf --degrees 180 --pages 5 --in-place
```

| Option                  | Default  | Description                                |
| :---------------------- | :------- | :----------------------------------------- |
| `--degrees N`           | Required | `90`, `180`, or `270`.                     |
| `--pages SPEC`          | Required | Pages to rotate.                           |
| `-o`, `--output PATH`   | None     | Path of the PDF to write.                  |
| `--overwrite`           | Off      | Replace an existing output file.           |
| `--in-place`            | Off      | Modify the input, keeping a `.bak` backup. |
| `--invalidate-signatures` | Off    | Write to a signed input, invalidating the signature. |
| `-f`, `--format FORMAT` | `text`   | `text` or `json`.                          |

Pass exactly one of `--output` or `--in-place`, and an `--output` path equal to
the input is treated as in-place. The rotation is added to the page's current
`/Rotate` value, so two 90-degree runs equal one 180-degree run. Other angles
are rejected. A digitally signed input is refused unless
`--invalidate-signatures` is passed.

## `crop-pages`

Sets the CropBox of the selected pages.

```bash
calpdf crop-pages book.pdf --box 20,20,592,772 --pages 1- --output cropped.pdf
calpdf crop-pages scan.pdf --box 0,0,400,600 --pages 2-4 --in-place
```

| Option                  | Default  | Description                                |
| :---------------------- | :------- | :----------------------------------------- |
| `--box x0,y0,x1,y1`     | Required | Crop box in PDF points.                    |
| `--pages SPEC`          | Required | Pages to crop.                             |
| `-o`, `--output PATH`   | None     | Path of the PDF to write.                  |
| `--overwrite`           | Off      | Replace an existing output file.           |
| `--in-place`            | Off      | Modify the input, keeping a `.bak` backup. |
| `--invalidate-signatures` | Off    | Write to a signed input, invalidating the signature. |
| `-f`, `--format FORMAT` | `text`   | `text` or `json`.                          |

Pass exactly one of `--output` or `--in-place`, and an `--output` path equal to
the input is treated as in-place. The box must have a positive width and
height. A box that extends past the MediaBox is clamped to it with a warning. A
box that does not intersect the MediaBox is an error. Only the CropBox changes,
the MediaBox is preserved. A digitally signed input is refused unless
`--invalidate-signatures` is passed.

## JSON output

Every command accepts `--format json` and prints one object on stdout.

```json
{
  "schema_version": 1,
  "command": "extract-pages",
  "input": "/abs/book.pdf",
  "output": "/abs/selected.pdf",
  "pages": 3,
  "page_numbers": [3, 1, 1],
  "warnings": []
}
```

- `input` is a path string, or a list of paths for `merge-pages`.
- `output` is the written PDF, or the output directory for `split-pages`.
- `pages` is the number of pages written.
- `page_numbers` lists the pages that were selected or modified.
- `split-pages` adds an `outputs` list with `file` and `pages` per part.
- `rotate-pages` adds `degrees`, `crop-pages` adds `box`.
- In-place runs add `in_place` and `backup`.

## In-place writes

`rotate-pages` and `crop-pages` accept `--in-place`. The original is copied
to a `.bak` file once and is never overwritten. If the input changes during
the operation, the write is aborted and the backup stays intact. Both commands
refuse a digitally signed input unless `--invalidate-signatures` is passed.
See [Backup behavior](../reference/backup-behavior.md) for the general policy.

## Errors

| Code          | Meaning                        |
| :------------ | :----------------------------- |
| `CALPDF-E001` | Input not found.               |
| `CALPDF-E002` | Invalid argument or page spec. |
| `CALPDF-E003` | Invalid or unreadable PDF.     |
| `CALPDF-E004` | Encrypted PDF.                 |
| `CALPDF-E007` | Write refused or write failed. |
