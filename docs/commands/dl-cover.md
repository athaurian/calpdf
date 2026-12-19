# `dl-cover`

Downloads a book cover by Amazon [ASIN](../reference/glossary.md#asin) (`B08X92NRKV`), [ISBN](../reference/glossary.md#isbn)-10/13 (`9780387967875`), or [Open Library ID](../reference/glossary.md#open-library-id) (`OL123W`).

To download a cover and apply it to a PDF in one step, use [`set-cover`](replace-cover.md#download-and-apply-in-one-step).

```bash
# Saves to 9780387967875_cover.jpg (or .png, matching the server's format)
calpdf dl-cover 9780387967875

# Write raw downloaded bytes to an explicit path
calpdf dl-cover B08X92NRKV -o cover.jpg
```

## Lookup order and filtering

`dl-cover` queries sources in order and stops at the first valid image:

1. Amazon (two product image variants)
2. Open Library (by ISBN, then by Open Library ID)

To avoid saving broken placeholders, `dl-cover` skips HTTP errors, non-JPEG/PNG responses, and tiny placeholder images (such as 1×1 tracking pixels). Every source receives the identifier in order, so an Open Library ID still queries Amazon first.

## Output naming and `--output`

- **Default filename:** Validates the identifier (ASCII letters, digits, and dashes only), then appends `_cover.jpg` or `_cover.png` based on the image's actual header bytes.
- **`-o`, `--output PATH`:** Writes the downloaded bytes directly to `PATH` without transcoding, and keeps an existing file unless `--overwrite` is passed. Make sure the extension matches the downloaded format (most sources return JPEG).
