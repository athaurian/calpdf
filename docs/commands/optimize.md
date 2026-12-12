# `optimize`

Compresses streams, removes unreferenced resources, and
[linearizes](../glossary.md#linearization) a PDF using `qpdf`.

```bash
calpdf optimize book.pdf
calpdf optimize book.pdf --keep-metadata --strip-color-profiles -o book-opt.pdf
```

## Requirements

`qpdf` must be on `PATH`.

## Output

If `-o` / `--output` is omitted, `book.pdf` is modified
[in place](../glossary.md#in-place-command) (see [Backup behavior](../reference/backup-behavior.md)).

## Default removals

To shrink files as much as possible, `optimize` strips two structures:

- **Document info and [XMP metadata](../glossary.md#xmp) (title, author, subject, keywords):** Removed by default. Pass `--keep-metadata` to preserve these fields.
- **Document [structure tree](../glossary.md#structure-tree) (accessibility tags):** Always removed, even when `--keep-metadata` is set. Tagged PDFs store large element trees that can account for a sizable fraction of the file, so do not run `optimize` on documents whose screen-reader tag trees you need to keep.

## Options

| Option                   | Default  | Description                                                                                                                                                  |
| :----------------------- | :------- | :----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-o`, `--output PATH`    | In place | Write the optimized PDF to `PATH` instead of overwriting the input file.                                                                                     |
| `--keep-metadata`        | Off      | Preserve document info/[XMP metadata](../glossary.md#xmp) (does not preserve the structure tree).                                                            |
| `--strip-color-profiles` | Off      | Remove `OutputIntents` and `ICCBased` color spaces. Useful when embedded [ICC profiles](../glossary.md#icc-profile) bloat a grayscale or standard sRGB book. |
| `--force`                | Off      | Keep the output even if `qpdf` exits with an error code other than `0` or `3`.                                                                               |

## Size changes and `qpdf` warnings

- **When files do not shrink (or grow slightly):** PDFs dominated by already-compressed JPEG/JBIG2 scans have little stream redundancy left for `qpdf` to remove. Small PDFs can also grow because `qpdf` adds linearization tables for fast web/reader paging.
- **`qpdf` [exit code 3](../glossary.md#exit-code-3) vs `--force`:** `qpdf` returns exit code `3` when it repairs minor spec violations and still produces a valid PDF, and `calpdf` accepts `3` automatically. Pass `--force` only for a harder failure when you want the partial output.
