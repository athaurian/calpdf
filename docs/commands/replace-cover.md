# `replace-cover`

Replaces the opening page(s) of a PDF, or prepends a new page 1, using a local PNG or JPEG image.

```bash
calpdf replace-cover book.pdf cover.jpg
calpdf replace-cover book.pdf cover.png --mode insert --fit fill -o output.pdf
```

For in-place editing without `-o` / `--output`, see [Backup behavior](../reference/backup-behavior.md).

## Options

| Option                           | Default       | Description                                                                                                                                                                                                                            |
| :------------------------------- | :------------ | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-o`, `--output PATH`            | In place      | Write the modified PDF to `PATH` instead of overwriting the input file.                                                                                                                                                                |
| `--overwrite`                    | Off           | Replace an existing output file.                                                                                                                                                                                                       |
| `-m`, `--mode [replace\|insert]` | `replace`     | `replace` removes the first `--pages` pages before inserting the cover, **along with any [bookmarks](../reference/glossary.md#outline) and internal links targeting those removed pages**. Use `insert` when page 1 is content you want to keep. |
| `-n`, `--pages INTEGER`          | `1`           | Number of leading pages to remove in `replace` mode (1 to the PDF's page count). Ignored in `insert` mode.                                                                                                                             |
| `--fit [match-width\|fill\|fit]` | `match-width` | How to adapt the cover image when its aspect ratio differs from the target page.                                                                                                                                                       |
| `-d`, `--dpi INTEGER`            | `300`         | Raster resolution (`72–1200` [DPI](../reference/glossary.md#dpi)) used to render the cover at the target page size.                                                                                                                              |
| `--from-backup`                  | Off           | Read `book.pdf.bak` as the source instead of the current PDF.                                                                                                                                    |
| `--invalidate-signatures`        | Off           | Write to a digitally signed PDF, invalidating its signatures.                                                                                                                                    |

In-place runs read the current PDF and keep `.bak` as a recovery copy. Pass `--from-backup` to start from the unmodified backup instead.

## Fit modes and page sizing

`calpdf` picks the target page width and height from the first page after the cover (for example, page 2 when replacing page 1). If no pages remain (for example, a single-page PDF in `replace` mode), the page size is taken from the last existing page.

- **`match-width` (default):** Scales the cover to match the target page width and adjusts the cover page's height to match the image's aspect ratio. Prevents cropping and margins while keeping page width consistent across the book.
- **`fill`:** Scales the image to completely fill the target width and height, cropping any excess on the top/bottom or left/right edges.
- **`fit`:** Scales the entire image to fit inside the target width and height, centering it with margins on the shorter axis.

## Download and apply in one step

`set-cover` downloads a cover by [ASIN](../reference/glossary.md#asin), [ISBN](../reference/glossary.md#isbn), or [Open Library ID](../reference/glossary.md#open-library-id) and applies it in one step:

```bash
calpdf set-cover book.pdf 9780387967875
calpdf set-cover book.pdf B08X92NRKV --mode insert --fit fill -o output.pdf
```

It uses the same lookup rules as [`dl-cover`](dl-cover.md) and the same options as `replace-cover`, including the `-m`, `-n`, and `-d` short flags (see [Options](#options)), and it follows the same [in-place backup behavior](../reference/backup-behavior.md) when `-o` is omitted. The downloaded image is stored in a temporary file and deleted as soon as the PDF is updated. Use [`dl-cover`](dl-cover.md) first if you want to keep a copy of the image on disk.
