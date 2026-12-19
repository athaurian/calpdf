# `extract-cover`

Extracts the largest embedded raster image from a PDF page (page 1 by default).

```bash
# Saves to book_cover.jpg or book_cover.png
calpdf extract-cover book.pdf

# Extract from page 2 to a custom path
calpdf extract-cover book.pdf --page 2 -o cover.png
```

## Limitations

Selection is by pixel area. If a cover is drawn entirely with vector paths, text, or tiled image strips instead of a single raster image, `extract-cover` either finds no image or extracts only the largest fragment.

## Options

| Option                 | Default                 | Description                                                                                                                                                                                                                                                                                                                   |
| :--------------------- | :---------------------- | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-o`, `--output PATH`  | `BOOK_STEM_cover.<ext>` | Output file path. Unless `--raw` is set, the image is converted to match the `.jpg`/`.jpeg` or `.png` extension of `PATH`.                                                                                                                                                                                                    |
| `--overwrite`          | Off                     | Replace an existing output file.                                                                                                                                                                                                                                                                                              |
| `-p`, `--page INTEGER` | `1`                     | 1-indexed [physical page](../reference/glossary.md#physical-page) number to inspect.                                                                                                                                                                                                                                                    |
| `--raw`                | Off                     | Write the extracted image without transcoding it to the format implied by the extension of `PATH`. The PDF library picks the output format (`.png`, `.jpg`, or `.tiff`), so the extension may not match the contents. Without `-o`, the default name is `<PDF_stem>_cover.jpg`, or `.png` when the image uses Flate encoding. |

## Extracted image in Calibre

If a PDF has a good cover on page 1 that is missing from Calibre's library metadata:

1. Run `calpdf extract-cover book.pdf`.
2. Open **Edit metadata** for the book in Calibre.
3. Drag `book_cover.jpg` (or `.png`) onto the cover preview pane.
