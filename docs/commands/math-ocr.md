# `math-ocr`

Runs math OCR on one region of one PDF page and returns the LaTeX. The region
is rendered with `pdftoppm` and recognized with
[texify](https://github.com/VikParuchuri/texify) using greedy decoding. The
input PDF is never modified.

```bash
# OCR one formula on page 3: x0,y0,x1,y1 in points, top-left origin
calpdf math-ocr book.pdf --page 3 --bbox 72,120,372,200

# Render at a higher resolution for a small formula
calpdf math-ocr book.pdf --page 3 --bbox 72,120,372,200 --dpi 600

# Write the JSON report to a file
calpdf math-ocr book.pdf --page 3 --bbox 72,120,372,200 -o formula.json

# Print only the LaTeX
calpdf math-ocr book.pdf --page 3 --bbox 72,120,372,200 --format text
```

## Installation

The command requires the optional `math` extra, which pins `texify==0.2.1` and
`transformers==4.44.2`. texify 0.2.1 fails to load with other transformers
versions. The extra also pulls in `torch`.

The default torch wheel is the CUDA build and is large. On a CPU-only machine,
install the CPU wheels instead:

```bash
# uv: resolve torch and torchvision from the CPU index
uv tool install --torch-backend cpu 'calpdf[math]'

# pip: install the CPU PyTorch wheels first, then the extra
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
pip install 'calpdf[math]'
```

The first run downloads the texify weights, about 600 MB, into the Hugging Face
cache.

## Requirements

| Tool                   | Purpose                                        |
| :--------------------- | :--------------------------------------------- |
| `pdftoppm`             | Render the region to an image (Poppler)        |
| `texify`               | Math recognition, from the `math` extra        |
| `transformers==4.44.2` | Model runtime, pinned by the `math` extra      |
| `torch`                | Inference backend, the CPU build is sufficient |

Without the extra, the command fails with `CALPDF-E005` and an install hint.

## Mechanism

1. Validation covers the input file, the bbox, and the page number. A bbox
   that extends past the page is clipped with a warning.
2. `pdftoppm` renders the region at `--dpi` into a temporary PNG.
3. texify loads its model and processor and decodes greedily at temperature 0.
4. The temporary image is deleted.

Geometry errors are reported before the tools are checked, so a bad bbox is
`CALPDF-E002` even when `pdftoppm` or texify is not installed.

## Options

| Option                        | Default | Description                                             |
| :---------------------------- | :------ | :------------------------------------------------------ |
| `-p`, `--page INTEGER`        | none    | 1-based page number that contains the formula. Required |
| `--bbox TEXT`                 | none    | `x0,y0,x1,y1` in PDF points, top-left origin. Required  |
| `--dpi INTEGER`               | `300`   | Rendering resolution                                    |
| `-o`, `--output PATH`         | stdout  | Write the JSON report or the LaTeX to `PATH`            |
| `--overwrite`                 | Off     | Replace an existing output file                         |
| `-f`, `--format [json\|text]` | `json`  | Output format. `text` prints only the LaTeX             |

The bbox uses the displayed page, which is the CropBox after rotation. It must
have `x1 > x0` and `y1 > y0`, with non-negative `x0` and `y0`.

## Output

```json
{
  "schema_version": 1,
  "file": "book.pdf",
  "page": 3,
  "pages": 12,
  "bbox": [72.0, 120.0, 372.0, 200.0],
  "dpi": 300,
  "backend": "texify",
  "latex": "\\frac{a}{b}",
  "warnings": []
}
```

- `bbox` is the requested region after clipping to the page.
- `latex` is texify's output, wrapped in `$$...$$`. An empty result adds
  a warning.
- `warnings` carries non-fatal notes, such as a clamped bbox.

`--format text` prints only the LaTeX, so you can pipe the output into another
tool.

## Errors

| Code          | Condition                                               |
| :------------ | :------------------------------------------------------ |
| `CALPDF-E001` | Input file missing                                      |
| `CALPDF-E002` | Invalid bbox, page number, dpi, or other argument       |
| `CALPDF-E003` | Unreadable or zero-page PDF                             |
| `CALPDF-E004` | Encrypted input, decrypt it first with `qpdf --decrypt` |
| `CALPDF-E005` | `pdftoppm` or texify is missing, with an install hint   |
| `CALPDF-E006` | `pdftoppm` or texify failed, with the backend message   |
| `CALPDF-E007` | Failed `--output` write or a refused overwrite          |

## Related

[`ocr`](ocr.md) extracts prose text from a page, including its region mode for
non-math images. [`capabilities`](capabilities.md) lists the registered
commands.
