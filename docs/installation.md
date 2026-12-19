# Installation

## Requirements

| Dependency                                       | Needed for                                                                                                                                                                                             |
| :----------------------------------------------- | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Python `3.11+`                                   | Running calpdf                                                                                                                                                                                         |
| Git and [`uv`](https://docs.astral.sh/uv/)       | Source installs                                                                                                                                                                                        |
| `poppler` (`pdftotext`, `pdftohtml`, `pdftoppm`) | [`enrich-toc`](commands/enrich-toc.md), [`link-refs`](commands/link-refs.md), [`ocr`](commands/ocr.md), [`search`](commands/search.md), and [`math-ocr`](commands/math-ocr.md) (which uses `pdftoppm`) |
| `ocrmypdf` and `tesseract` (plus language data)  | [`calpdf ocr`](commands/ocr.md)                                                                                                                                                                        |
| `gs` (Ghostscript)                               | Optional, for rasterization by ocrmypdf                                                                                                                                                                |
| `qpdf`                                           | [`calpdf optimize`](commands/optimize.md)                                                                                                                                                              |
| Calibre (optional)                               | The [Calibre plugin](calibre.md) and [`calpdf library`](commands/library.md), which also uses `calibredb` for metadata and cover writes                                                                |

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
