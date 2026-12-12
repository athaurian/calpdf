# Installation

## Requirements

- Python `3.11+`
- Git and [`uv`](https://docs.astral.sh/uv/) (for source installs)
- `poppler` (`pdftotext`, `pdftoppm`, `pdftohtml`) on `PATH`, which only [`enrich-toc`](commands/enrich-toc.md), [`link-refs`](commands/link-refs.md), and [`ocr`](commands/ocr.md) use
- `tesseract` on `PATH` (only required for [`calpdf ocr`](commands/ocr.md))
- `qpdf` on `PATH` (only required for [`calpdf optimize`](commands/optimize.md))

## Installation with `uv`

```bash
git clone https://github.com/athaurian/calpdf.git
cd calpdf
uv tool install .
```

If `~/.local/bin` is not on your `PATH`, run `uv tool update-shell` and restart your shell.

## Arch Linux (Forge repository)

If you use the [`forge`](https://github.com/athaurian/forge) repository, install the signed package with `pacman`:

```bash
sudo pacman -S calpdf-git
```

If you also use the [Calibre plugin](calibre.md), use this package instead of `uv tool install`, because `pacman` installs `calpdf` into the system Python environment that Calibre imports from.

## Install verification

```bash
calpdf --version
# Replace book.pdf with any local PDF
calpdf info book.pdf
```
