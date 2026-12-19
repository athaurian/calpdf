# `math-ocr`

Runs math OCR on one region of one PDF page and returns the LaTeX. The region
is rendered with `pdftoppm` and transcribed by a hosted NVIDIA vision model
through the shared NIM client at temperature 0. The crop is sent to the hosted service
on every call. The input PDF is never modified.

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

## Hosted access

The command sends the rendered crop to a hosted NVIDIA vision model. Set the
account key in the environment before running the command:

```bash
export NVIDIA_API_KEY=...
```

Running the command is the consent for that one crop to be sent to the hosted service and
for the hosted call to spend account quota. No local model weights download.

## Requirements

| Tool             | Purpose                                 |
| :--------------- | :-------------------------------------- |
| `pdftoppm`       | Render the region to an image (Poppler) |
| `NVIDIA_API_KEY` | Hosted account key from the environment |
| Network access   | Reach the hosted NVIDIA chat endpoint   |

Without the key, the command fails with `CALPDF-E005` and a hint that names
the environment variable.

## Mechanism

1. Validation covers the input file, the bbox, and the page number. A bbox
   that extends past the page is clipped with a warning.
2. `pdftoppm` renders the region at `--dpi` into a temporary PNG.
3. The crop is passed to the hosted vision model as an image part with a
   transcription prompt at temperature 0.
4. The reply has any code fence and one outer delimiter pair stripped.
5. The temporary image is deleted.

Geometry errors are reported before the tools are checked, so a bad bbox is
`CALPDF-E002` even when `pdftoppm` is not installed or the key is missing.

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
  "backend": "nvidia-nim-chat",
  "latex": "\\frac{a}{b}",
  "warnings": []
}
```

- `bbox` is the requested region after clipping to the page.
- `backend` is `nvidia-nim-chat` for the hosted route.
- `latex` is the cleaned model output with outer delimiters stripped. An
  empty result adds a warning.
- `warnings` carries non-fatal notes, such as a clamped bbox.

`--format text` prints only the LaTeX, so you can pipe the output into another
tool.

## Errors

Codes are defined in [Errors](../reference/errors.md).

| Code          | Condition                                               |
| :------------ | :------------------------------------------------------ |
| `CALPDF-E001` | Input file missing                                      |
| `CALPDF-E002` | Invalid bbox, page number, dpi, or other argument       |
| `CALPDF-E003` | Unreadable or zero-page PDF                             |
| `CALPDF-E004` | Encrypted input, decrypt it first with `qpdf --decrypt` |
| `CALPDF-E005` | `pdftoppm` is missing or `NVIDIA_API_KEY` is not set    |
| `CALPDF-E006` | Rendering or the hosted transcription failed            |
| `CALPDF-E007` | Failed `--output` write or a refused overwrite          |

## Related

[`ocr`](ocr.md) extracts prose text from a page, including its region mode for
non-math images. [`capabilities`](capabilities.md) lists the registered
commands.
