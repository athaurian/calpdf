# Page commands

Five commands work on whole pages. They share one page-spec grammar and one write policy:

- **Atomic writes:** outputs are written to a temporary file in the destination directory, fsynced, and renamed into place, so a failure does not write a partial PDF.
- **Overwrite protection:** an existing output file is rejected unless `--overwrite` is passed. In-place writes are not affected by that rule.
- **JSON output:** every command accepts `--format json`. Payload fields are documented in [JSON contracts](../reference/json-contracts.md#page-operations).

## Page specs

A page spec is a comma-separated list of 1-based page numbers and ranges, evaluated against the document page count.

| Spec      | Meaning                              |
| :-------- | :----------------------------------- |
| `4`       | Page 4 only.                         |
| `4-6`     | Pages 4, 5, and 6.                   |
| `4-`      | Page 4 through the last page.        |
| `3,1-2,5` | Pages 3, 1, 2, and 5, in that order. |

- **Order:** preserved. Duplicates are allowed, so `3,1,1` extracts page 3 followed by page 1 twice.
- **Bounds:** page numbers must be at least 1 and at most the document page count.
- **Ranges:** a range must not end before it starts.
- **Empty elements:** rejected, such as `1,,2`.
- **`end` keyword:** not supported here, although `ocr` accepts it. Use an open range such as `4-` instead.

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

- **Copied:** document info and XMP metadata.
- **Not copied:** outlines and page labels, because their targets may no longer exist.
- **Output path:** must differ from the input.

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

- **Metadata and page sizes:** document info and XMP metadata are copied from the first input. Every page preserves its own page boxes ([`MediaBox`](../reference/glossary.md#mediabox), [`CropBox`](../reference/glossary.md#cropbox)), and a warning is added when inputs have differing page sizes.
- **Outlines:** every input outline is concatenated with a page offset. Entries deeper than 10 levels are dropped with a warning.
- **Page labels:** every input label tree is concatenated with a page offset. For a document without labels, the command writes its physical page numbers as decimal labels, which fills gaps in the merged sequence.
- **Forms:** interactive forms are dropped with a warning. Merged field names would otherwise collide, and renamed fields can point at the wrong widget.
- **Encryption:** an encrypted input is refused with `CALPDF-E004`. Decrypt it first.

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

- **Selection:** exactly one of `--every` or `--ranges` is required, and `--every` must be at least 1.
- **Naming:** files are named `<stem>-part-001.pdf`, `<stem>-part-002.pdf`, and so on.
- **Staging:** every part is written into a staging directory first, and the staging directory is renamed into place only when all parts succeed.
- **Existing destination:** refused unless `--overwrite` is set.
- **Symlink destination:** refused, because replacing it would write to the link path instead of the directory it names.
- **`--overwrite`:** the old directory is moved aside before the staging directory is renamed into place, and moved back if the rename fails. POSIX has no atomic directory swap, so a crash between those steps can strand the old directory under a hidden `.calpdf-split-old-*` name. Inspect the parent directory if a split is interrupted.

## `rotate-pages`

Adds a right-angle rotation to the selected pages.

```bash
calpdf rotate-pages book.pdf --degrees 90 --pages 1-3 --output rotated.pdf
calpdf rotate-pages book.pdf --degrees 180 --pages 5 --in-place
```

| Option                    | Default  | Description                                          |
| :------------------------ | :------- | :--------------------------------------------------- |
| `--degrees N`             | Required | `90`, `180`, or `270`.                               |
| `--pages SPEC`            | Required | Pages to rotate.                                     |
| `-o`, `--output PATH`     | None     | Path of the PDF to write.                            |
| `--overwrite`             | Off      | Replace an existing output file.                     |
| `--in-place`              | Off      | Modify the input, keeping a `.bak` backup.           |
| `--invalidate-signatures` | Off      | Write to a signed input, invalidating the signature. |
| `-f`, `--format FORMAT`   | `text`   | `text` or `json`.                                    |

- **Write target:** pass exactly one of `--output` or `--in-place`. An `--output` path equal to the input is treated as in-place.
- **Rotation:** added to the page's current `/Rotate` value, so two 90-degree runs equal one 180-degree run. Other angles are rejected.
- **Signed input:** refused unless `--invalidate-signatures` is passed.

## `crop-pages`

Sets the CropBox of the selected pages.

```bash
calpdf crop-pages book.pdf --box 20,20,592,772 --pages 1- --output cropped.pdf
calpdf crop-pages scan.pdf --box 0,0,400,600 --pages 2-4 --in-place
```

| Option                    | Default  | Description                                          |
| :------------------------ | :------- | :--------------------------------------------------- |
| `--box x0,y0,x1,y1`       | Required | Crop box in PDF points.                              |
| `--pages SPEC`            | Required | Pages to crop.                                       |
| `-o`, `--output PATH`     | None     | Path of the PDF to write.                            |
| `--overwrite`             | Off      | Replace an existing output file.                     |
| `--in-place`              | Off      | Modify the input, keeping a `.bak` backup.           |
| `--invalidate-signatures` | Off      | Write to a signed input, invalidating the signature. |
| `-f`, `--format FORMAT`   | `text`   | `text` or `json`.                                    |

- **Write target:** pass exactly one of `--output` or `--in-place`. An `--output` path equal to the input is treated as in-place.
- **Box shape:** the box must have a positive width and height.
- **Box outside the MediaBox:** a box that extends past it is clamped with a warning, and a box that does not intersect it is an error.
- **Scope:** only the CropBox changes. The MediaBox is preserved.
- **Signed input:** refused unless `--invalidate-signatures` is passed.

## In-place writes

`rotate-pages` and `crop-pages` accept `--in-place`.

- **Backup:** the original is copied to a `.bak` file once and is never overwritten.
- **Concurrent change:** if the input changes during the operation, the write is aborted and the backup stays intact.
- **Signed input:** both commands refuse a digitally signed input unless `--invalidate-signatures` is passed.

See [Backup behavior](../reference/backup-behavior.md) for the general policy.

## Errors

Codes are defined in [Errors](../reference/errors.md).
