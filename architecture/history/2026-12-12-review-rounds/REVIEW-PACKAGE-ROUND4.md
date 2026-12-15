# calpdf documentation set review - round 4

| Field | Value |
| --- | --- |
| Round | 4 |
| Created | 2026-12-12 |
| Reviewer | A stronger external model (manual paste) |
| Documents | 22 |

# calpdf documentation set - external review request (round 4)

## What this is

calpdf is a Python command-line toolkit for sanitizing and repairing PDFs:
covers, bookmark trees (ToC), internal cross-reference links, OCR, qpdf
optimization, and backups. This packet contains the complete user-facing
documentation set, which is the project README and every Markdown page of the
documentation site (Zensical, MkDocs-Material compatible), published at
https://athaurian.github.io/calpdf.

The docs were just overhauled with a style pass, noun-phrase headings, removal
of passages that repeated the code, and a generated benchmark figure on the
development page. I want an independent review of the result: correctness,
clarity, structure, and tone.

## Facts the reviewer cannot inspect

- The implementation is Python under `src/calpdf`. Because you cannot see it,
  treat documented defaults and option names as claims to verify, not as
  proven errors.
- Internal links are relative paths between pages (for example
  `../commands/apply-toc.md`). The navigation tree is defined in
  `zensical.toml`, which is not in this packet. Do not flag a page as
  unreachable just because you cannot see the nav.
- Screenshots on the Calibre page are hosted in a separate repository
  (`calibre-calpdf`). Terminal demos are asciinema casts under
  `docs/assets/casts`. Both render on the site.
- The large inline SVG on the development page is generated output from
  `tools/make-benchmark-chart.py`, not hand-written. Review its caption and the
  surrounding prose, not the SVG markup.
- Deliberate terminology: "provenance" is the established term for the
  confidence tiers in `enrich-toc`. Headings use noun phrases ("Mechanism",
  "Options", "Output"). The benchmark figures are full-corpus numbers by
  policy, so do not ask for holdout splits.
- The style rules in force for this project forbid em dashes and semicolons
  in prose, trailing periods on bullets without a bold lead-in, and colons
  outside a bold lead-in or a list, table, or code block. Flag violations, but
  do not propose a wholesale rewrite to a different style.
- Non-goals for this review: changing CLI behavior, redesigning the command
  page set, adding new features or benchmarks.

## The review brief

Concrete question types to apply to every document:

- **Correctness and consistency.** Contradictions between pages: defaults,
  option names, backup rules, page-number semantics, file naming, or
  terminology that disagree across documents. Claims that look stale or
  implausible for the current CLI.
- **Clarity.** Passages a first-time user would misread: ambiguous pronouns,
  unexplained jargon, mechanism text that buries the actionable summary, and
  examples whose comments do not match the command.
- **Completeness and structure.** Missing cross-links between related pages,
  topics that appear once and are never linked from anywhere, duplicated
  explanations that belong in one place and are referenced from there, and
  ordering problems within a page.
- **Tone and audience.** The README and the docs index need the same voice.
  Flag register mismatches, marketing-ish claims, and unexplained acronyms.
- **Actionability.** Quick starts and examples that run as written, and
  placeholder values that could be mistaken for real ones.
- **Style-rule violations** as listed above.

Focus on high-value fixes. For a page that is fine, write one line saying so,
not a rewrite.

## How to respond

- Group feedback by document path, in packet order.
- For each item: severity (blocker, major, minor, nit), the quoted current
  text, and a concrete replacement or concrete action.
- If you propose restructuring a page, sketch the resulting heading outline.
- Finish with a short list of cross-cutting principles that keep the whole set
  consistent.
- Write the full response as Markdown. An agent session then processes the
  response as a decision ledger.

## Documents

| # | Document | Kind | Source |
| --- | --- | --- | --- |
| 1 | Project README | Overview | `/data/projects/github/athaurian/calpdf/README.md` |
| 2 | Documentation index | Overview | `/data/projects/github/athaurian/calpdf/docs/index.md` |
| 3 | Installation | Guide | `/data/projects/github/athaurian/calpdf/docs/installation.md` |
| 4 | Calibre plugin | Guide | `/data/projects/github/athaurian/calpdf/docs/calibre.md` |
| 5 | Global options | Reference | `/data/projects/github/athaurian/calpdf/docs/global-options.md` |
| 6 | Command: info | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/info.md` |
| 7 | Command: dl-cover | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/dl-cover.md` |
| 8 | Command: replace-cover | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/replace-cover.md` |
| 9 | Command: set-cover | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/set-cover.md` |
| 10 | Command: extract-cover | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/extract-cover.md` |
| 11 | Command: export-toc | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/export-toc.md` |
| 12 | Command: apply-toc | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/apply-toc.md` |
| 13 | Command: audit-toc | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/audit-toc.md` |
| 14 | Command: enrich-toc | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/enrich-toc.md` |
| 15 | Command: link-refs | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/link-refs.md` |
| 16 | Command: ocr | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/ocr.md` |
| 17 | Command: optimize | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/optimize.md` |
| 18 | Command: restore | Command reference | `/data/projects/github/athaurian/calpdf/docs/commands/restore.md` |
| 19 | ToC JSON format | Reference | `/data/projects/github/athaurian/calpdf/docs/reference/toc-json-format.md` |
| 20 | Backup behavior | Reference | `/data/projects/github/athaurian/calpdf/docs/reference/backup-behavior.md` |
| 21 | Development | Contributor guide | `/data/projects/github/athaurian/calpdf/docs/development.md` |
| 22 | Showcase | Guide | `/data/projects/github/athaurian/calpdf/docs/showcase.md` |

---

## Document 1: Project README

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/README.md` |
| Kind | Overview |
| Bytes | 3525 |
| SHA-256 | `18d5020aa82f9de6497e59cc3a280080a8be96fa3b9a6ce926a374b4685ad04c` |

````markdown
<div align="center">
<img src="docs/favicon.svg" alt="calpdf monogram" width="128">

# calpdf

</div>

Hi. This is a command-line toolkit for sanitizing PDFs. It's also available as a [Calibre plugin](https://github.com/athaurian/calibre-calpdf) if you prefer to use a GUI.

> [!NOTE]
> Calibre inspired the name "calpdf", but calpdf itself is a standalone tool you can use anywhere on disk.

## Commands

| Command         | Purpose                                                                                          |
| :-------------- | :----------------------------------------------------------------------------------------------- |
| `info`          | Show page count, dimensions, PDF version, file size, and bookmark count                          |
| `dl-cover`      | Download a cover image by ASIN, ISBN, or Open Library ID                                         |
| `replace-cover` | Replace the first page(s) or prepend a cover from a local PNG/JPEG                               |
| `set-cover`     | Download a cover by ID and apply it to a PDF in one step                                         |
| `extract-cover` | Extract the largest image on a page (defaults to page 1)                                         |
| `export-toc`    | Export the bookmark tree as JSON or a readable terminal tree                                     |
| `apply-toc`     | Replace the PDF bookmark tree from a JSON file                                                   |
| `audit-toc`     | Rank PDFs by bookmark coverage and flag sparse ToCs                                              |
| `enrich-toc`    | Propose a ToC from the PDF's own contents with confidence scores                                 |
| `link-refs`     | Add internal links for page, chapter, section, and figure cross-references                       |
| `ocr`           | OCR pages without a text layer and write the text as JSON or plain text                          |
| `optimize`      | Compress streams, linearize, and strip metadata with `qpdf`, plus native color-profile stripping |
| `restore`       | Restore a PDF from its `.bak` backup and remove the backup                                       |

## Quick start

```bash
# Inspect the PDF
calpdf info book.pdf

# Download and apply a cover by ISBN, writing to a new file or in place
calpdf set-cover book.pdf 9780387967875 -o book-covered.pdf

# Export bookmarks, edit toc.json, and apply them
calpdf export-toc book.pdf -o toc.json
calpdf apply-toc book.pdf toc.json

# Compress with qpdf
calpdf optimize book.pdf -o book-opt.pdf
```

### In-place backups

When you run an in-place command (`replace-cover`, `set-cover`, `apply-toc`, `optimize` without `-o`, or `link-refs --in-place`), `calpdf` saves the original file to `book.pdf.bak`.

For most of them, if `book.pdf.bak` already exists, the command reads from `book.pdf.bak` as its input so repeated runs (such as testing different cover fit modes) start from the unmodified original instead of stacking changes. `apply-toc` is the exception. It edits the current PDF and keeps `.bak` as a recovery copy.

To chain different edits in place, either write to `-o` or remove `book.pdf.bak` between steps when you are happy with the current state. Run `calpdf restore book.pdf` at any time to revert to `.bak`. See [Backup behavior](docs/reference/backup-behavior.md) for the per-command details.

## Documentation

For the full set of guides, see the [documentation index](https://athaurian.github.io/calpdf).

## License

MIT
````

---

## Document 2: Documentation index

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/index.md` |
| Kind | Overview |
| Bytes | 3093 |
| SHA-256 | `0ce0e405fac532de4d4c9f3d48c90cb4dfa571f78faa185bfe94b7702cef160f` |

```markdown
---
template: home.html
---

# calpdf

This is the documentation index. If you want an overview instead, see [the project's README.md](https://github.com/athaurian/calpdf/blob/main/README.md). For a terminal recording of the main workflow, see the [showcase](showcase.md).

---

## Commands

| Command                                      | Description                                                           |
| :------------------------------------------- | :-------------------------------------------------------------------- |
| [`info`](commands/info.md)                   | Inspect page count, dimensions, PDF version, file size, and bookmarks |
| [`replace-cover`](commands/replace-cover.md) | Replace the first page(s) or insert a new cover from a PNG/JPEG       |
| [`dl-cover`](commands/dl-cover.md)           | Download a cover image by ASIN, ISBN, or Open Library ID              |
| [`set-cover`](commands/set-cover.md)         | Download a cover by ID and apply it in one step                       |
| [`extract-cover`](commands/extract-cover.md) | Extract the largest embedded image from a page                        |
| [`export-toc`](commands/export-toc.md)       | Export PDF bookmarks as JSON or an indented tree                      |
| [`apply-toc`](commands/apply-toc.md)         | Replace PDF bookmarks from a JSON file                                |
| [`audit-toc`](commands/audit-toc.md)         | Rank PDFs by bookmark coverage and flag sparse ToCs                   |
| [`enrich-toc`](commands/enrich-toc.md)       | Propose PDF bookmarks from the printed ToC and body headings          |
| [`link-refs`](commands/link-refs.md)         | Add internal links for page, chapter, section, and figure references  |
| [`ocr`](commands/ocr.md)                     | OCR pages without a text layer and write the text as JSON or text     |
| [`optimize`](commands/optimize.md)           | Compress and linearize PDFs with `qpdf`                               |
| [`restore`](commands/restore.md)             | Revert an in-place edit from its `.bak` file                          |

## Guides and reference

| Page                                            | Description                                                       |
| :---------------------------------------------- | :---------------------------------------------------------------- |
| [Installation](installation.md)                 | Install with `uv` or from the Arch Linux Forge repository         |
| [Calibre plugin](calibre.md)                    | Use `calpdf` inside Calibre and share the same Python environment |
| [Global options](global-options.md)             | `--quiet`, `--no-color`, `--version`, and shell completion        |
| [ToC JSON format](reference/toc-json-format.md) | Schema and page-numbering rules for `export-toc` and `apply-toc`  |
| [Backup behavior](reference/backup-behavior.md) | How `.bak` files are created, reused as a baseline, and restored  |
| [Development](development.md)                   | Test, lint, and documentation build targets                       |
```

---

## Document 3: Installation

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/installation.md` |
| Kind | Guide |
| Bytes | 1038 |
| SHA-256 | `b3ec1b84694073711240723ffda171fc73114e42209de47cbf13b49f6e588276` |

````markdown
# Installation

## Requirements

- Python `3.11+`
- Git and [`uv`](https://docs.astral.sh/uv/) (for source installs)
- `poppler` (`pdftotext`, `pdftoppm`, `pdftohtml`) on `PATH` (for text extraction and rendering)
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

Prefer this package over `uv tool install` if you also use the [Calibre plugin](calibre.md), because `pacman` installs `calpdf` into the system Python environment that Calibre imports from.

## Install verification

```bash
calpdf --version
calpdf info book.pdf
```
````

---

## Document 4: Calibre plugin

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/calibre.md` |
| Kind | Guide |
| Bytes | 2922 |
| SHA-256 | `61e978dc5b4b26f8e21977b45b1e3bef54e749b94f4ad9fba7d35b7a2e6a2297` |

```markdown
# Calibre plugin

Switching out of Calibre to a terminal just to swap a cover or fix a bookmark tree is tedious. [`calibre-calpdf`](https://github.com/athaurian/calibre-calpdf) wraps `calpdf` in a Calibre dialog so you can run the same operations directly on the selected book in your library.

<figure class="screenshot">
  <img src="https://raw.githubusercontent.com/athaurian/calibre-calpdf/main/docs/screenshots/contents.png" alt="The CalPDF dialog on the Contents tab, showing a book's bookmarks as a tree.">
</figure>

## Tab to CLI mapping

| Plugin tab   | Equivalent `calpdf` command                                                                         |
| :----------- | :-------------------------------------------------------------------------------------------------- |
| **Info**     | [`calpdf info`](commands/info.md)                                                                   |
| **Cover**    | [`calpdf replace-cover`](commands/replace-cover.md) and [`calpdf set-cover`](commands/set-cover.md) |
| **Contents** | [`calpdf export-toc`](commands/export-toc.md) and [`calpdf apply-toc`](commands/apply-toc.md)       |
| **Optimize** | [`calpdf optimize`](commands/optimize.md)                                                           |
| **Backup**   | [`calpdf restore`](commands/restore.md)                                                             |

<figure class="screenshot">
  <img src="https://raw.githubusercontent.com/athaurian/calibre-calpdf/main/docs/screenshots/info.png" alt="The CalPDF dialog on the Info tab, showing pages, page size, file size, version, and backup status.">
  <figcaption>The Info tab only reads the PDF and never writes to it.</figcaption>
</figure>

<figure class="screenshot">
  <img src="https://raw.githubusercontent.com/athaurian/calibre-calpdf/main/docs/screenshots/cover.png" alt="The CalPDF dialog on the Cover tab, with an image file selected and placement options.">
  <figcaption>The Cover tab shows a preview of the image before it replaces the first page or adds a new cover page.</figcaption>
</figure>

Both the plugin and the CLI share the same `book.pdf.bak` file. See [Backup behavior](reference/backup-behavior.md) for how `.bak` baselines work.

## Python environment requirement

The plugin imports `calpdf` inside Calibre's Python process:

- **Do not use `uv tool install` for plugin setups:** `uv tool install` places `calpdf` in an isolated virtual environment that Calibre cannot see. Install `calpdf` into the Python environment Calibre runs under (for example, with [`calpdf-git`](https://github.com/athaurian/forge#setup) on Arch Linux).
- **Linux only:** Windows and macOS Calibre builds bundle an isolated Python runtime without a documented way to install third-party libraries into it.

For build, installation, and development instructions, see the [`calibre-calpdf` repository](https://github.com/athaurian/calibre-calpdf).
```

---

## Document 5: Global options

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/global-options.md` |
| Kind | Reference |
| Bytes | 1515 |
| SHA-256 | `d778c29b8374c2ab19ddc12650b61cec866e829b247fb4dc7440f922a419eaa8` |

````markdown
# Global options

Pass global flags before the subcommand name:

```bash
calpdf [GLOBAL OPTIONS] COMMAND [ARGS]...
```

| Option            | Description                                                                                                                                                                                                             |
| :---------------- | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-q`, `--quiet`   | Suppress status messages and progress output. Warnings, errors, and machine-readable data written to stdout (`info --format json` and `export-toc` without `-o`) are still printed so shell pipelines continue to work. |
| `--no-color`      | Disable ANSI color formatting in terminal output.                                                                                                                                                                       |
| `-v`, `--version` | Print the `calpdf` version and exit.                                                                                                                                                                                    |

## Shell completion

Install or inspect tab-completion scripts for your current shell (`bash`, `zsh`, `fish`, or `powershell`):

```bash
calpdf --install-completion
calpdf --show-completion
```
````

---

## Document 6: Command: info

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/info.md` |
| Kind | Command reference |
| Bytes | 1115 |
| SHA-256 | `bdd7049c8fb2ba572afbf36665778fe52985102fed3dbea7c1376e75dfb5721f` |

````markdown
# `info`

Displays a PDF's page count, specification version, and file size, plus its bookmark count (total and top-level) and page dimensions.

```bash
calpdf info book.pdf
calpdf info book.pdf --format json -o info.json
```

## Options

| Option                  | Default | Description                                                                                                                                                                        |
| :---------------------- | :------ | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--format [text\|json]` | `text`  | `text` prints a summary with the first five page sizes plus the count of remaining pages. `json` outputs machine-readable metadata including individual dimensions for every page. |
| `-o`, `--output PATH`   | stdout  | Write JSON output to `PATH`. Has no effect (and prints a warning) when `--format text` is active.                                                                                  |
````

---

## Document 7: Command: dl-cover

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/dl-cover.md` |
| Kind | Command reference |
| Bytes | 1084 |
| SHA-256 | `682c0e19d9f1eecddc53d8ca3ed24a6a1aa7ccc733cc9766d6e8fd1b5594a2e2` |

````markdown
# `dl-cover`

Downloads a book cover by Amazon ASIN (`B08X92NRKV`), ISBN-10/13 (`9780387967875`), or Open Library ID (`OL123W`).

```bash
# Saves to 9780387967875_cover.jpg (or .png, matching the server's format)
calpdf dl-cover 9780387967875

# Write raw downloaded bytes to an explicit path
calpdf dl-cover B08X92NRKV -o cover.jpg
```

## Lookup order and filtering

`dl-cover` queries sources in order and stops at the first valid image:

1. Amazon (direct product image lookup)
2. Open Library (by ISBN, then by Open Library ID)

To avoid saving broken placeholders, `dl-cover` skips HTTP errors, non-JPEG/PNG responses, and tiny placeholder images (such as 1×1 tracking pixels).

## Output naming and `--output`

- **Default filename:** Validates the identifier (ASCII letters, digits, and dashes only), then appends `_cover.jpg` or `_cover.png` based on the image's actual header bytes.
- **`-o`, `--output PATH`:** Writes the downloaded bytes directly to `PATH` without transcoding. Make sure the extension you choose matches the downloaded format (most sources return JPEG).
````

---

## Document 8: Command: replace-cover

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/replace-cover.md` |
| Kind | Command reference |
| Bytes | 2971 |
| SHA-256 | `c1476e8bd4d1949831aef7f96252d61c29201d1e8976767f7440b402dd8d4aaf` |

````markdown
# `replace-cover`

Replaces the opening page(s) of a PDF, or prepends a new page 1, using a local PNG or JPEG image.

```bash
calpdf replace-cover book.pdf cover.jpg
calpdf replace-cover book.pdf cover.png --mode insert --fit fill -o output.pdf
```

For in-place editing without `-o` / `--output`, see [Backup behavior](../reference/backup-behavior.md).

## Options

| Option                           | Default       | Description                                                                                                                                                                                                  |
| :------------------------------- | :------------ | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-o`, `--output PATH`            | In place      | Write the modified PDF to `PATH` instead of overwriting the input file.                                                                                                                                      |
| `--mode [replace\|insert]`       | `replace`     | `replace` removes the first `--pages` pages before inserting the cover, **along with any bookmarks and internal links targeting those removed pages**. Use `insert` when page 1 is content you want to keep. |
| `--pages INTEGER`                | `1`           | Number of leading pages to remove in `replace` mode (1 to the PDF's page count). Ignored in `insert` mode.                                                                                                   |
| `--fit [match-width\|fill\|fit]` | `match-width` | How to adapt the cover image when its aspect ratio differs from the target page.                                                                                                                             |
| `--dpi INTEGER`                  | `300`         | Raster resolution (`72–1200` DPI) used to render the cover at the target page size.                                                                                                                          |

## Fit modes and page sizing

`calpdf` picks the target page width and height from the first page after the cover (for example, page 2 when replacing page 1). If no pages remain (for example, a single-page PDF in `replace` mode), the page size is taken from the last existing page.

- **`match-width` (default):** Scales the cover to match the target page width and adjusts the cover page's height to match the image's aspect ratio. Prevents cropping and margins while keeping page width consistent across the book.
- **`fill`:** Scales the image to completely fill the target width and height, cropping any excess on the top/bottom or left/right edges.
- **`fit`:** Scales the entire image to fit inside the target width and height, centering it with margins on the shorter axis.
````

---

## Document 9: Command: set-cover

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/set-cover.md` |
| Kind | Command reference |
| Bytes | 751 |
| SHA-256 | `a7e1391c40240bb7b71a1216640434555e15974e012b4a60bf002bb084d6eb02` |

````markdown
# `set-cover`

Downloads a cover by ASIN, ISBN, or Open Library ID and applies it to a PDF in one step. The downloaded image is stored in a temporary file and deleted as soon as the PDF is updated. Use [`dl-cover`](dl-cover.md) first if you want to keep a copy of the image on disk.

```bash
calpdf set-cover book.pdf 9780387967875
calpdf set-cover book.pdf B08X92NRKV --mode insert --fit fill -o output.pdf
```

## Options

`set-cover` uses the same lookup rules as [`dl-cover`](dl-cover.md) and accepts the same placement and sizing options as [`replace-cover`](replace-cover.md) (`-o` / `--output`, `--mode`, `--pages`, `--fit`, and `--dpi`).

For in-place editing without `-o` / `--output`, see [Backup behavior](../reference/backup-behavior.md).
````

---

## Document 10: Command: extract-cover

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/extract-cover.md` |
| Kind | Command reference |
| Bytes | 1758 |
| SHA-256 | `25aefc6a25a21f4fb9bdfba1ac924ff4535d95bd8822fff3bf60c2aeac992f90` |

````markdown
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

| Option                | Default                 | Description                                                                                                                               |
| :-------------------- | :---------------------- | :---------------------------------------------------------------------------------------------------------------------------------------- |
| `-o`, `--output PATH` | `BOOK_STEM_cover.<ext>` | Output file path. Unless `--raw` is set, the image is converted to match the `.jpg`/`.jpeg` or `.png` extension of `PATH`.                |
| `--page INTEGER`      | `1`                     | 1-indexed page number to inspect.                                                                                                         |
| `--raw`               | Off                     | Write the embedded image stream bytes straight to disk without re-encoding or checking that the file extension matches the stream format. |

## Extracted image in Calibre

If a PDF has a good cover on page 1 that is missing from Calibre's library metadata:

1. Run `calpdf extract-cover book.pdf`.
2. Open **Edit metadata** for the book in Calibre.
3. Drag `book_cover.jpg` (or `.png`) onto the cover preview pane.
````

---

## Document 11: Command: export-toc

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/export-toc.md` |
| Kind | Command reference |
| Bytes | 1664 |
| SHA-256 | `3986aa003908ed7e1e5cbf5bbaf15ca7205b1c417cbcc14cf4e3754f0eab4ac8` |

````markdown
# `export-toc`

Exports a PDF's bookmark tree as JSON (for editing and re-applying with [`apply-toc`](apply-toc.md)) or as an indented terminal tree.

```bash
# Write editable ToC JSON to a file
calpdf export-toc book.pdf -o toc.json

# Inspect the bookmark hierarchy in the terminal
calpdf export-toc book.pdf --format tree
```

## Options

| Option                  | Default | Description                                                                       |
| :---------------------- | :------ | :-------------------------------------------------------------------------------- |
| `-o`, `--output PATH`   | stdout  | Write JSON output to `PATH`. Ignored with a warning when `--format tree` is used. |
| `--format [json\|tree]` | `json`  | Output format. `apply-toc` accepts only `json`.                                   |

## Page numbers and broken bookmarks

- **1-indexed physical pages:** `pageNumber` always refers to the physical page index starting at `1`, regardless of Roman numerals or custom reader page labels (`i`, `ii`, `A-1`). See [ToC JSON format](../reference/toc-json-format.md).
- **Unlinked bookmarks (`pageNumber: null`)**: If the source PDF has a bookmark with no destination page, `export-toc` preserves it with `"pageNumber": null`. You must replace `null` with an integer page number before running [`apply-toc`](apply-toc.md).

## PDFs without bookmarks

Exporting from a PDF without bookmarks writes an empty JSON list (`[]`), which you can populate and apply:

```bash
calpdf export-toc book.pdf -o toc.json
# Edit toc.json to add {"title": "...", "pageNumber": 1, "children": []} entries
calpdf apply-toc book.pdf toc.json
```
````

---

## Document 12: Command: apply-toc

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/apply-toc.md` |
| Kind | Command reference |
| Bytes | 1228 |
| SHA-256 | `a9e2b2c6bd9754fc7bfde441d3421e63dd6542e1f687292f691086cae3d5c658` |

````markdown
# `apply-toc`

Replaces the entire bookmark tree of a PDF with the hierarchy defined in a ToC JSON file.

```bash
calpdf apply-toc book.pdf toc.json
calpdf apply-toc book.pdf toc.json -o book-toc.pdf
```

If `-o` / `--output` is omitted, `book.pdf` is modified in place (see [Backup behavior](../reference/backup-behavior.md)).

## Validation and page labels

Before modifying the PDF, `apply-toc` validates every entry against the [ToC JSON format](../reference/toc-json-format.md):

- `title` must be a non-empty string.
- `pageNumber` must be an integer between `1` and the document's physical page count. Entries exported with `"pageNumber": null` are rejected until you assign a valid page number.
- `children` must be a list of nested bookmark entries.

Replacing bookmarks only updates the outline tree. Existing custom page labels in the PDF (such as Roman numerals `i–xii` for front matter) are preserved intact.

## Demo

<div class="asciinema-demo" role="group" data-asciinema-cast="../../assets/casts/toc-round-trip.cast" data-asciinema-poster="npt:2" aria-label="Terminal recording of a table of contents round trip"></div>
<p class="asciinema-caption">The sample book is small, so the numbers are small too.</p>
````

---

## Document 13: Command: audit-toc

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/audit-toc.md` |
| Kind | Command reference |
| Bytes | 2649 |
| SHA-256 | `135f70dc0ffeaa0dd4763682b67141c4f88ab836c3264cddd757939353d4d106` |

````markdown
# `audit-toc`

Ranks PDFs by how well their bookmarks cover the document, so you can sort a whole library from the sparsest ToC to the richest in one run (see [Metrics](#metrics) for the scores).

```bash
calpdf audit-toc book.pdf
calpdf audit-toc ~/Library --min-coverage 0.1
calpdf audit-toc ~/Library --format json -o audit.json
```

Directories are searched recursively. Files below `--min-coverage` are flagged (`belowThreshold` in JSON) and listed by default in text output. Use `--all` to show every file.

## Metrics

| Metric   | Meaning                                                                                           |
| :------- | :------------------------------------------------------------------------------------------------ |
| `pages`  | Total pages in the PDF                                                                            |
| `bm`     | Bookmark entries, including nested ones                                                           |
| `top`    | Top-level bookmark entries                                                                        |
| `dep`    | Deepest nesting level                                                                             |
| `uniq`   | Distinct pages targeted by at least one bookmark                                                  |
| `cov%`   | `uniq / pages`, the share of pages a bookmark points at                                           |
| `/100p`  | Bookmark density, entries per hundred pages                                                       |
| `maxGap` | Largest distance between consecutive bookmark targets, with page 1 and the last page as sentinels |

## Options

| Option                  | Default | Description                                                                                         |
| :---------------------- | :------ | :-------------------------------------------------------------------------------------------------- |
| `--format [text\|json]` | `text`  | `text` prints a ranked table of flagged files. `json` outputs every file with a summary block.      |
| `-o`, `--output PATH`   | stdout  | Write JSON output to `PATH`. Has no effect (and prints a warning) when `--format text` is active.   |
| `--min-coverage FLOAT`  | `0.15`  | Flag files whose bookmarked pages cover less than this fraction (0-1) of the document.              |
| `--all`                 | off     | List every PDF in text output instead of only the flagged ones.                                     |
| `--jobs INTEGER`        | `1`     | Number of PDFs audited in parallel processes. The output ranks results by coverage, then file path. |
````

---

## Document 14: Command: enrich-toc

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/enrich-toc.md` |
| Kind | Command reference |
| Bytes | 18439 |
| SHA-256 | `28c320594083be73664b5c31a675111ed5842d283f90c04ad7eb4db2f064dad9` |

````markdown
# `enrich-toc`

Proposes a table of contents for a PDF from the PDF's own content. The command
reads the printed contents pages, maps their page numbers to physical pages,
finds headings in the text layout, and reconciles the two into a
confidence-scored ToC. The PDF is never modified.

```bash
# Propose a ToC as JSON on stdout
calpdf enrich-toc book.pdf

# Write the proposed ToC to a file, then apply it
calpdf enrich-toc book.pdf -o toc.json
calpdf apply-toc book.pdf toc.json

# Keep the existing outline and only fill in missing entries
calpdf enrich-toc book.pdf --only-missing -o toc.json

# Ignore the printed ToC and propose headings only
calpdf enrich-toc book.pdf --headings-only -o toc.json

# Human-readable report
calpdf enrich-toc book.pdf --format text
```

## Requirements

`poppler` (`pdftotext`, `pdftohtml`) must be on `PATH`. The command reports which
tool is missing instead of failing obscurely.

## Mechanism

1. Extract the text of every page with `pdftotext -layout`.
2. Detect the printed ToC pages in the first `--pages` pages. Entry-like line
   density and an aligned number column are the main signals, and dot leaders
   are optional. Continuation pages of a multi-page ToC are appended while they
   still carry a `Contents` header or continue the same page-number sequence.
   One roman-to-arabic page-number reset is allowed. A continuation page that
   opens a body section or a non-ToC list, or that reads like an index (comma
   separated multi-page lists or alphabetical non-monotonic entries), ends the
   run. On the scanned path, pages headed by a list of illustrations, plates,
   figures, tables, maps, diagrams, an index or errata are rejected because
   those lists look like a ToC to a density score. The scanned path also
   accepts a right-margin number column by its longest increasing subsequence
   coverage (at least 0.85 with four points, one roman-to-arabic reset
   allowed), and masks tokens outside that subsequence as OCR misreads.
3. Parse entries into title, printed page number, and nesting level. Multi-line
   entries are joined, and so are entries whose number is on its own line. A
   ToC page whose span geometry shows a vertical whitespace river or two
   separated right-aligned number columns is first split into its left and
   right text streams, and the left column is parsed before the right. Both
   halves must carry titles and page numbers, so a single-column page whose
   right half is only the number column is never split. On the scanned-book
   path, a trailing page range such as `1-33` or `iv-viii` is kept as one
   entry, with the range start used as the printed page and the end recorded.
   The global hierarchy pass below refines nesting levels.
4. Map printed page numbers to physical pages. The PDF's `/PageLabels` are
   preferred after a sampled check against margin numbers. A trivial identity
   map contradicted by a consistent non-zero shift, or labels contradicted by
   at least three sampled pages while none confirm, is ignored with a warning.
   Otherwise the offset is inferred from pages whose header or footer repeats
   the printed number. Offsets are clustered with a gap tolerance, which keeps
   a missing margin number from splitting a long segment, and each segment
   requires at least three supporting pages. Segments whose physical spans overlap
   must keep printed numbers increasing, with at most one roman-to-arabic
   front-matter transition. A chapter that restarts its numbering in a disjoint
   span keeps its own segment, which keeps roman front matter and restarted
   numbering consistent.
5. Extract heading candidates from `pdftohtml -xml` spans. Each candidate is
   scored from typographic and layout features.

   - font size against the body size
   - boldness
   - a locally maximal size
   - a numbering prefix
   - a short standalone line

6. Reconcile each ToC entry with the best heading using normalized title
   similarity (trigram Dice) plus page proximity. The matched entry then
   enters the provenance-tiered confidence model in the next section.

   A printed-ToC record that the confidence gate would drop receives one
   corroboration path before pruning. It is recovered only when all of these
   locks are satisfied:

   - Its target page is mapped through `/PageLabels` or a header/footer
     segment. Otherwise its printed page must lie strictly inside a monotonic
     bracket of two mapped, verbatim-confirmed sibling entries with a
     consistent offset, which makes the interpolation unique.
   - Three or more significant title tokens appear together in one line or a
     two-line window of the target page text. The two-token, containment 0.8
     form is the floor, and recovery requires the stricter form.
   - No already kept entry duplicates it on the same page.

   Merged multi-column rows, caption or environment labels, and metadata lines
   are never recovered. Recovered entries are raised to confidence 0.8 and
   carry an `evidence.recovery` block naming the origin and reason. A recovered
   structural container entry adopts the following sibling entries, nesting
   chapters that the printed ToC lists beside a part under it. Everything else
   stays dropped exactly as before.

### Provenance-tiered confidence

The confidence is not one linear score across every source. Entries are first
partitioned into provenance tiers, because their measured base rates differ by
two orders of magnitude, and each tier is calibrated separately.

| Tier                            | Evidence                                                                                                   |
| :------------------------------ | :--------------------------------------------------------------------------------------------------------- |
| `reconciled_confirmed`          | printed ToC, mapped page, and the title is confirmed on that page                                          |
| `reconciled_mapped`             | printed ToC with a verified page-label or printed-number mapping, without body confirmation                |
| `snapped_consistent`            | snapped line within two pages of the book's median ToC-to-body offset, or bracketed by consistent siblings |
| `snapped_isolated`              | snapped line with no consistent offset and no bracket                                                      |
| `heading_cohort_digital`        | born-digital typographic heading in a font tier at book cadence (0.02 to 0.5 headings per page)            |
| `heading_fallback_structured`   | degenerate text heading in a monotonic numbered run of three or more members                               |
| `heading_fallback_unstructured` | isolated degenerate heading, hard-capped below 0.5                                                         |

Inside a tier the model scores only features measured monotone in that tier,
in coarse buckets. Reconciled entries use title similarity, snapped entries use
offset residual and bracket status, and heading entries use cohort cadence and
sequence regularity. Each bucket carries an empirical precision estimate
shrunk toward the tier prior, fitted with five-fold book-grouped
cross-validation on the dev split by `tools/calibrate-confidence.py`. The
fitted table is frozen in `calpdf/confidence.py`, and no global regression is
fitted.

`levelConfidence` is high for explicit numbering or a global ToC skeleton,
medium for an indent or font tier, and low for a fallback or a level clamped by
`--max-depth`.

### Global hierarchy pass

The parser assigns levels one line at a time. When the parsed ToC has a global
skeleton, a second pass maps each entry signature to one depth and repairs the
sequence.

**Signature.** Each entry is reduced to five signals:

| Signal           | Values                                                                       |
| :--------------- | :--------------------------------------------------------------------------- |
| keyword class    | `Part`, `Book`, `Chapter`, `Section`, `Appendix`, front or back matter, none |
| numbering schema | roman, arabic, dotted two levels, dotted three levels, alphabetic, none      |
| letter case      | upper, title, lower                                                          |
| x band           | 1D gap cluster over span left edges on the ToC pages                         |
| font tier        | 1D gap cluster over span sizes                                               |

A missing edge is estimated from the character indent.

**Precedence.** Adjacent entries produce parent-child hints from the x band,
the structural order `Part > Chapter > two-level number > three-level number`
and container keywords. A class takes the majority of its local
levels when that majority is strong (at least five members and 90 percent
agreement) and keeps the per-entry level otherwise. A dotted `Section n.m`
label is always at least second level.

**Sentinels.** `Preface`, `Introduction`, `Appendix`, `Bibliography` and
`Index` at a document boundary are anchored to the top chapter level, so they
never nest under the last subsection of the final chapter. A sentinel inside
the body, such as an `Introduction` section under Chapter 1, is left where it
is.

**Monotonic levels.** The sequence is normalized to tree depths. No step
descends by more than one level, and an entry that pops back to a shallower
depth returns there instead of staying at a clamped level.

A ToC has a skeleton when its numbering implies at least two depths, or when
it has more than one x band and at least one observed parent-child hint.
Without a skeleton the per-entry levels are kept unchanged. Entries processed
by this pass report `levelSource` `toc-global` in the JSON evidence.

### Chapter-bounded subtree induction

On born-digital books with a parsed printed ToC, the proposed tree can be
extended with body sub-headings that the printed ToC omits. Each kept chapter
entry opens an interval `[P_k, P_{k+1})`, and a numbered heading is attached
beneath its chapter only when all three locks are satisfied:

- **One document-wide font tier.** The heading's font tier must sit strictly
  below the matched parent heading and strictly above body text, and the same
  tier must recur in at least three chapters. Only one tier is used per
  document.
- **Anchored, monotonic numbering.** The heading number must extend the
  parent's number (`k.1`, `k.2`, or `k.m.1`) and must increase through the
  interval. A `k.m.1` entry is accepted only when `k.m` exists or is accepted
  in the same chapter, and the printed ToC already shows three-level numbering
  there.
- **No caption or environment label.** Lines that name a caption or a
  numbered environment are rejected, and so are entries inside an exercises or
  problems block.

Accepted headings are attached as children of their parent entry. They
respect `--max-depth` and are skipped when the same number or the same title on
the same page is already proposed. Induced entries carry the subtree-numbering
calibration bucket (`confidence` 0.972) and an `evidence.subtree` block.

When no printed ToC is found, only headings are proposed, and a warning says
so. `--headings-only` selects that path explicitly.

### Scanned books and OCR text layers

Scanned books can carry an OCR text layer whose spans have no usable
typography: one span per word with a different size, a single font family, or
no bold runs at all. A PDF that yields no text spans from `pdftohtml` while
`pdftotext` still sees text takes the same path. When the span typography is
degenerate, three fallbacks take over automatically, so born-digital behavior is
unchanged:

- **Line matching for printed ToC entries.** The mapped page is only a hint.
  Every page within about ten pages of a candidate mapping is searched for a
  line, or a short run of lines, that contains the entry's significant words.
  Rare words count more than common ones, and both the `/PageLabels` mapping
  and the header or footer offset mapping are candidate centers. An entry is
  kept only when the best line scores high enough, and its page becomes that
  line's page. Weak entries are dropped, because a wrong page is worse than a
  missing entry.
- **Text-based heading candidates.** Headings are recognized from line text
  instead: chapter, part or section labels, numbered prefixes such as `1.2`,
  and short standalone all-caps lines. Repeated running margins (with their
  page number ignored), dotted ToC lines, and bare page numbers are excluded.
  Up to two following all-caps lines are joined, so a heading split over two
  or more lines stays whole. Joining stops at a standalone page number or at
  a new `CHAPTER`, `SECTION`, or `PART` prefix. That keeps a running header
  out of the heading.
- **Geometric ToC detection.** When the line-density detector finds no printed
  ToC, the analysis uses word geometry instead. Word boxes are read from the
  cached spans, or from `pdftotext -bbox` over the front-matter window when
  `pdftohtml` drops the invisible OCR text layer. A page is ToC evidence when right-aligned page
  numbers cluster on a common right edge and increase down the page. A fuzzy
  `Contents` heading, tolerant to OCR errors and letter-spaced forms such as
  `C O N T E N T S`, and increasing chapter ordinal runs strengthen the
  evidence. Consecutive pages continue the same ToC while the number sequence
  keeps increasing. Wrapped titles are grouped into one entry by hanging-indent
  left edges and vertical gaps instead of by newline alone.

### Heading-only mode

The heading path builds a tree from page order, font-size tiers and numbering
prefixes. Only the largest tiers, up to `--max-depth`, are used, with a
numbering prefix taking precedence when it fits.

Every entry is checked against the extracted text of its own page, and a
heading not found in it is dropped. One heading per page and level is kept,
the highest scoring one.

## Options

| Option                        | Default    | Description                                                              |
| :---------------------------- | :--------- | :----------------------------------------------------------------------- |
| `-o`, `--output PATH`         | stdout     | Write output to `PATH`. Ignored with a warning for `--format text`       |
| `-f`, `--format [json\|text]` | `json`     | `json` is apply-toc compatible, `text` is a readable report              |
| `--only-missing`              | off        | Keep the existing outline and add only entries it does not already cover |
| `--merge-tolerance INTEGER`   | `2`        | Page slack for deciding an entry is already covered by the outline       |
| `--headings-only`             | off        | Build the ToC from validated typographic headings only                   |
| `--min-confidence FLOAT`      | `0.8`      | Drop entries below this confidence (0-1)                                 |
| `--max-depth INTEGER`         | `3`        | Maximum nesting depth of the proposed ToC                                |
| `--pages INTEGER`             | `30`       | Size of the leading-page ToC search window                               |
| `--no-cache`                  | off        | Disable the extraction cache for page text and spans                     |
| `--cache-dir PATH`            | user cache | Store extraction artifacts in `PATH` instead of the default cache        |

## Caching

Page text, parsed spans and the word boxes used by geometric ToC detection are
cached by PDF content hash, poppler version and cache schema version, which
lets repeated runs over the same books skip extraction entirely. The default location is `$XDG_CACHE_HOME/calpdf` (or
`~/.cache/calpdf`), overridable with `CALPDF_CACHE_DIR` or `--cache-dir`. Use
`--no-cache` to bypass it.

## Output

JSON output is a list of ToC entries in the same format as
[`export-toc`](export-toc.md), with extra keys that `apply-toc` ignores:

```json
[
  {
    "title": "1 Fundamentals",
    "pageNumber": 17,
    "children": [],
    "confidence": 0.9898,
    "levelConfidence": 0.95,
    "evidence": {
      "printedPage": "3",
      "printedPageEnd": null,
      "pageMapping": "page-labels",
      "headingPage": 17,
      "pageDistance": 0,
      "titleSimilarity": 1.0,
      "levelSource": "toc-prefix",
      "provenance": "reconciled_confirmed",
      "calibrationBucket": 0,
      "bodyConfirmed": true
    }
  }
]
```

- `pageNumber` is always a physical page, counting from 1
- `confidence` is between 0 and 1. It estimates the precision of the entry's
  provenance tier and calibration bucket, and it is the only score
  `--min-confidence` gates
- `levelConfidence` is between 0 and 1. It estimates the reliability of the
  nesting depth and is never used to prune
- `evidence` records the printed page token, how it was mapped, the matched
  heading page, the page distance, and the title similarity
- `evidence.provenance` names the confidence tier and
  `evidence.calibrationBucket` its bucket inside that tier
- `evidence.levelSource` names the signal that set the level: `toc-global`,
  `toc-prefix`, `toc-indent`, `heading-tier`, `heading-only` or
  `subtree-numbering`
- `evidence.recovery` appears only on entries recovered after reconciliation
  and names the origin (`toc_matched` or `toc_unmatched`), the reason
  (`mapped-page` or `bracket-interpolation`), and the target page
- `evidence.subtree` appears only on induced sub-entries and names the parent
  title and page, the section number and the font tier

A printed-ToC entry that the threshold would drop can still be recovered when
its target page and verbatim title are corroborated, and it is then
re-classified by the provenance model.
The default threshold keeps the calibrated buckets whose measured precision
clears 0.8, which favors precision over recall. Lower thresholds admit buckets
with less reliable provenance.

### Existing outline merge

With `--only-missing`, existing entries are kept and rebuilt in page order.
Existing entries without a page target are dropped because the ToC JSON format
requires one. `--merge-tolerance` sets the number of pages of slack that count
as already covered, and `0` requires the exact page.

## Related

[`audit-toc`](audit-toc.md) ranks bookmark coverage, [`export-toc`](export-toc.md)
shows the current outline, and [`apply-toc`](apply-toc.md) writes a ToC back to
the PDF.
````

---

## Document 15: Command: link-refs

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/link-refs.md` |
| Kind | Command reference |
| Bytes | 7559 |
| SHA-256 | `3bbb5266075ede5bc89ed46639eae37fa2bc70648d3e7c65f4a5920a23965eea` |

````markdown
# `link-refs`

Turns textual cross-references in a PDF into internal link annotations. A
reference such as `page 42`, `chapter 3`, or `fig. 7` becomes clickable and
jumps to the top of its target page. The command favors precision. It links a
reference only when it can verify the target, and it drops anything ambiguous,
counting each drop in the report.

```bash
# Write an annotated copy
calpdf link-refs book.pdf -o book-linked.pdf

# Report the links without writing anything
calpdf link-refs book.pdf --dry-run

# Annotate the input in place, keeping a .bak backup
calpdf link-refs book.pdf --in-place
```

## Requirements

`poppler` (`pdftotext`, `pdftohtml`) must be on `PATH`.

## Detected references

- **Page references** such as `page 42`, with ranges like `pp. 12-15` and
  roman forms like `page iv`.
- **Chapter and section references** such as `chapter 3`, `section 2.1`, or
  `§ 2.1`.
- **Figure, plate, and table references** such as `fig. 7`, `plate IV`, or
  `table 2`.

Bare numbers are never treated as references. Lines that are themselves
headings or running margins are ignored, and the detected printed ToC pages are
skipped entirely, which keeps a table of contents from turning into a page full
of links.

## Mechanism

1. Extract the text of every page with `pdftotext -layout`.
2. Detect the printed ToC pages in the first `--pages` pages and skip them.
3. Resolve printed page numbers with the same mapping as
   [`enrich-toc`](enrich-toc.md).
   - The PDF's `/PageLabels` are preferred, otherwise the offset is inferred
     from numbers repeated in page margins.
   - A margin-based mapping is accepted only when the target page carries the
     mapped number.
   - Labels are checked against the margins of evenly spaced body pages first.
     An identity map contradicted by a consistent shift, or labels that no
     sampled page confirms while three or more sampled pages disagree, are
     treated as untrusted and fall back to per-target confirmation.
4. Resolve chapter and section references against the PDF outline first, then
   against heading candidates detected in the text.
   - The heading title must be found on the target page, matching wrapped and
     hyphenated lines.
   - Title confirmation folds ligatures and typographic punctuation (NFKC),
     joins a trailing hyphen before a lowercase continuation, and treats
     arabic, roman and English-word numbers as equivalent, so `Chapter 3`
     confirms a page that prints `CHAPTER III` or `CHAPTER THREE`.
   - A unique outline entry is also accepted when its number starts a line on
     the target page next to a word of its title.
   - For heading candidates, a chapter reference only matches a heading that
     names the chapter, which prevents `chapter 3` from pointing at an
     arbitrary numbered subsection. Outline entries match by number alone.
5. Resolve figure, plate, and table references only when exactly one matching
   caption line can be found.
   - A number repeated in more than one chapter is resolved when the source
     page and exactly one caption fall inside the same verified chapter
     interval.
   - A missing or duplicated caption is reported as unmatched, never guessed.
6. Locate each reference in the `pdftohtml` text spans to build its rectangle.
   On rotated pages the displayed coordinates are converted back to unrotated
   PDF user space.
7. Add one `/Link` annotation per reference, with a `/XYZ` destination at the
   visible top of the target page.

## Options

| Option                        | Default    | Description                                                 |
| :---------------------------- | :--------- | :---------------------------------------------------------- |
| `-o`, `--output PATH`         | none       | Write the annotated PDF to `PATH`                           |
| `--in-place`                  | off        | Annotate the input PDF, keeping a `.bak` backup             |
| `--dry-run`                   | off        | Report the links without writing a PDF                      |
| `-f`, `--format [json\|text]` | `json`     | `json` is machine-readable, `text` is a readable report     |
| `--max-links INTEGER`         | `500`      | Maximum number of link annotations to keep                  |
| `--pages INTEGER`             | `30`       | Leading-page window searched for ToC-like front matter      |
| `--no-cache`                  | off        | Disable the extraction cache for page text and spans        |
| `--cache-dir PATH`            | user cache | Store extraction artifacts in `PATH` instead of the default |

One of `--output`, `--in-place` or `--dry-run` is required, which keeps the
command from modifying a file by accident.

## Output

The JSON report is written to stdout and the annotated PDF is written to
the chosen destination. It lists every kept link and every drop reason:

```json
{
  "file": "book.pdf",
  "pages": 404,
  "tocPages": [3, 4, 5],
  "pageMapping": { "source": "page-labels", "segments": [] },
  "stats": {
    "detected": 220,
    "resolved": 67,
    "dropped": 153,
    "droppedByReason": { "ambiguous-section": 151, "unverified-page": 2 },
    "written": 67,
    "maxLinks": 500
  },
  "links": [
    {
      "page": 10,
      "target": 41,
      "kind": "section",
      "label": "chapter",
      "text": "Chapter 2",
      "printedPage": "2",
      "resolution": "outline",
      "rect": [61.2, 700.4, 121.8, 711.9]
    }
  ],
  "warnings": []
}
```

`page` is the page the reference is on and `target` is the physical page it
points to. The `resolution` field records the evidence behind a link:

| `resolution`      | Evidence                               |
| :---------------- | :------------------------------------- |
| `page-labels`     | The PDF's `/PageLabels`                |
| `printed-numbers` | Page numbers repeated in the margins   |
| `outline`         | A PDF outline entry                    |
| `heading`         | A heading detected in the text         |
| `caption`         | A figure, plate, or table caption line |

Every dropped reference is counted under one of these reasons:

| Reason               | Meaning                                                |
| :------------------- | :----------------------------------------------------- |
| `unmapped-page`      | The printed page number has no physical page           |
| `unverified-page`    | A page mapped, but its margin did not confirm it       |
| `self-reference`     | The link would point at its own page                   |
| `ambiguous-section`  | More than one heading shares the number                |
| `unverified-section` | The heading was not found on its target page           |
| `caption-not-found`  | No matching caption line                               |
| `ambiguous-caption`  | More than one page carries the same caption            |
| `malformed-rotation` | The page rotation is not a right angle                 |
| `no-position`        | No text rectangle was found for the reference          |
| `duplicate`          | The same rectangle and target already exist            |
| `max-links`          | The `--max-links` cap was reached                      |
| `unmapped-section`   | No heading carries that chapter or section number      |
| `unmapped-figure`    | The figure, plate, or table number could not be parsed |

## Related

[`enrich-toc`](enrich-toc.md) proposes a table of contents,
[`export-toc`](export-toc.md) shows the current outline, and
[`apply-toc`](apply-toc.md) writes bookmarks back to the PDF.
````

---

## Document 16: Command: ocr

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/ocr.md` |
| Kind | Command reference |
| Bytes | 2433 |
| SHA-256 | `bc2ef3184a0d0dbe3c4313a59a8037c498949c58f7f01aec782d185ffe878675` |

````markdown
# `ocr`

Extracts text from PDF pages that have no text layer, using `pdftoppm` to render
the page and `tesseract` to recognize it. The PDF is never modified.

```bash
# OCR every page without a text layer, JSON to stdout
calpdf ocr scanned-book.pdf

# Write the per-page text to a file
calpdf ocr scanned-book.pdf -o pages.json

# Human-readable output for a quick look
calpdf ocr scanned-book.pdf --format text

# Re-OCR everything, for example after changing the language
calpdf ocr scanned-book.pdf --force --lang eng
```

## Requirements

`poppler` (`pdftotext`, `pdftoppm`) and `tesseract` must be on `PATH`. The command
reports which one is missing instead of failing obscurely. Tesseract language data
is installed separately, and the language code is passed through with `--lang`.

## Options

| Option                  | Default | Description                                                        |
| :---------------------- | :------ | :----------------------------------------------------------------- |
| `-o`, `--output PATH`   | stdout  | Write output to `PATH`. Ignored with a warning for `--format text` |
| `--format [json\|text]` | `json`  | Output format                                                      |
| `--dpi INTEGER`         | `300`   | Render resolution. Higher is slower and more accurate              |
| `--lang TEXT`           | `eng`   | Tesseract language code                                            |
| `--force`               | off     | OCR every page, even pages that already have text                  |
| `-j`, `--jobs INTEGER`  | `2`     | Pages to OCR in parallel                                           |

## Output

JSON output has one record per page, in page order.

```json
{
  "file": "scanned-book.pdf",
  "pages": 320,
  "dpi": 300,
  "lang": "eng",
  "ocrPages": [1, 2, 3, 7],
  "pageText": [
    { "page": 1, "source": "ocr", "text": "Contents\n1 Introduction 1" },
    { "page": 4, "source": "text", "text": "Already has a text layer" }
  ]
}
```

- `ocrPages` lists the pages that were rendered and recognized
- `source` is `ocr` for recognized pages and `text` for pages whose existing text
  layer was kept

Text output prints each page under a `===== page N (source) =====` marker.

## Related

The output feeds ToC work: [`audit-toc`](audit-toc.md) ranks bookmark coverage, and
the recognized text can validate entries exported with [`export-toc`](export-toc.md).
````

---

## Document 17: Command: optimize

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/optimize.md` |
| Kind | Command reference |
| Bytes | 2447 |
| SHA-256 | `3ab7419d02ed9b1c8b93cc8e239cf0207ea47f1907de84d40616f9c73c5661da` |

````markdown
# `optimize`

Compresses streams, removes unreferenced objects, and linearizes a PDF using `qpdf`.

```bash
calpdf optimize book.pdf
calpdf optimize book.pdf --keep-metadata --strip-color-profiles -o book-opt.pdf
```

If `-o` / `--output` is omitted, `book.pdf` is modified in place (see [Backup behavior](../reference/backup-behavior.md)).

## Default removals

To shrink files as much as possible, `optimize` strips two structures unless configured otherwise:

- **Document metadata (title, author, subject, keywords):** Removed by default. Pass `--keep-metadata` to preserve these fields.
- **Document structure tree (accessibility tags):** Always removed, even when `--keep-metadata` is set. Tagged PDFs store large element trees that can account for a sizable fraction of the file, so do not run `optimize` on documents whose screen-reader tag trees you need to keep.

## Options

| Option                   | Default  | Description                                                                                                                    |
| :----------------------- | :------- | :----------------------------------------------------------------------------------------------------------------------------- |
| `-o`, `--output PATH`    | In place | Write the optimized PDF to `PATH` instead of overwriting the input file.                                                       |
| `--keep-metadata`        | Off      | Preserve document info/XMP metadata (does not preserve the structure tree).                                                    |
| `--strip-color-profiles` | Off      | Remove `OutputIntents` and `ICCBased` color spaces. Useful when embedded ICC profiles bloat a grayscale or standard sRGB book. |
| `--force`                | Off      | Keep the output even if `qpdf` exits with an error code other than `0` or `3`.                                                 |

## Size changes and `qpdf` warnings

- **When files do not shrink (or grow slightly):** PDFs dominated by already-compressed JPEG/JBIG2 scans have little stream redundancy left for `qpdf` to remove. Small PDFs can also grow because `qpdf` adds linearization tables for fast web/reader paging.
- **`qpdf` exit code 3 vs `--force`:** `qpdf` returns exit code `3` when it repairs minor spec violations and still produces a valid PDF, and `calpdf` accepts `3` automatically. Pass `--force` only for a harder failure when you want the partial output.
````

---

## Document 18: Command: restore

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/commands/restore.md` |
| Kind | Command reference |
| Bytes | 348 |
| SHA-256 | `b2be96d1cba7b99131d6454fefaa4fc2f9a3169735e372ee6f5c20aef78c7c8d` |

````markdown
# `restore`

Reverts an in-place edit by copying `book.pdf.bak` back over `book.pdf` and deleting `book.pdf.bak`.

```bash
calpdf restore book.pdf
```

You can pass either the PDF path (`book.pdf`) or the backup path (`book.pdf.bak`). For details on when `.bak` files are created and reused, see [Backup behavior](../reference/backup-behavior.md).
````

---

## Document 19: ToC JSON format

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/reference/toc-json-format.md` |
| Kind | Reference |
| Bytes | 1877 |
| SHA-256 | `04b194ac0c57ade247864d01547a2e7529e4be211d8b449f140762a85f8928ed` |

````markdown
# ToC JSON format

[`export-toc`](../commands/export-toc.md) and [`apply-toc`](../commands/apply-toc.md) use a UTF-8 JSON array of bookmark objects. Top-level array items are root bookmarks, and nested items are stored in each entry's `children` array.

```json
[
  {
    "title": "Preface",
    "pageNumber": 5,
    "children": []
  },
  {
    "title": "Chapter 1: Foundations",
    "pageNumber": 11,
    "children": [
      {
        "title": "1.1 Definitions",
        "pageNumber": 11,
        "children": []
      },
      {
        "title": "1.2 Examples",
        "pageNumber": 18,
        "children": []
      }
    ]
  }
]
```

## Field rules

| Field        | Type                | Rules                                                                                                                                       |
| :----------- | :------------------ | :------------------------------------------------------------------------------------------------------------------------------------------ |
| `title`      | `string`            | Required. Must be non-empty when passed to `apply-toc`.                                                                                     |
| `pageNumber` | `integer` or `null` | Required. 1-indexed physical page number (`1` to total pages). Always refers to the physical PDF page, not custom display labels like `iv`. |
| `children`   | `array`             | Required. List of child bookmark objects (`[]` when the bookmark has no children).                                                          |

### Null page numbers

A PDF can contain section header bookmarks without a page destination. `export-toc` exports these as `"pageNumber": null` so no hierarchy data is lost, but `apply-toc` requires every bookmark to point to a valid integer page. Assign a page number or remove the entry before running `apply-toc`.
````

---

## Document 20: Backup behavior

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/reference/backup-behavior.md` |
| Kind | Reference |
| Bytes | 2934 |
| SHA-256 | `224851dfa29b4a60e50ee7625e090dc73619d417d6724d67f275a16eb49aba02` |

````markdown
# Backup behavior

In-place commands ([`replace-cover`](../commands/replace-cover.md), [`set-cover`](../commands/set-cover.md), [`apply-toc`](../commands/apply-toc.md), [`optimize`](../commands/optimize.md) when run without `-o` / `--output`, and [`link-refs`](../commands/link-refs.md) with `--in-place`) share a single `book.pdf.bak` backup file alongside `book.pdf`. Passing `-o` with a different path writes to a new file and never creates or reads a `.bak` file. An `-o` path equal to the input is treated as in-place.

## The `.bak` input baseline

When you run an in-place command for the first time, `calpdf` copies `book.pdf` to `book.pdf.bak`.

```mermaid
flowchart TD
  A[In-place command] --> B{book.pdf.bak exists?}
  B -- no --> C[Create .bak from book.pdf]
  B -- yes --> D{Command reads the backup?}
  D -- "yes: cover, optimize, link-refs" --> E[Source is .bak]
  D -- "no: apply-toc" --> F[Source is book.pdf, .bak kept]
  C --> G[Write the result to book.pdf]
  E --> G
  F --> G
```

On any later in-place run while `book.pdf.bak` still exists, most in-place commands read from `book.pdf.bak` as their source instead of the already-modified `book.pdf`. This lets you re-run a command with different settings (for example, testing `--fit match-width` vs `--fit fill` on a cover) without stacking edits on top of an already-altered PDF.

[`apply-toc`](../commands/apply-toc.md) is the exception. It always edits `book.pdf` itself and keeps `book.pdf.bak` as the unmodified recovery copy, because a ToC write replaces the whole outline instead of stacking on it. A second in-place `apply-toc` run builds on the first run's result.

### Missing `book.pdf`

The commands differ. `replace-cover` continues from `book.pdf.bak`. `optimize` and `link-refs` validate `book.pdf` first and fail. `apply-toc` stops with an error that names the backup and suggests `calpdf restore`.

### Chained in-place edits

Because the cover and optimize commands start from `book.pdf.bak`, running a second such command (or editing `book.pdf` in an external program) while `book.pdf.bak` exists overwrites the changes in `book.pdf` with a fresh pass from `.bak`. If `book.pdf` was modified after `book.pdf.bak`, `calpdf` prints a warning before proceeding. `apply-toc` does not read the backup, so it never triggers that warning.

To chain operations (`set-cover`, then `apply-toc`, then `optimize`):

- **Commit the current state as the new baseline:** Delete `book.pdf.bak` between steps so the next `.bak`-reading command backs up your updated PDF.
- **Write to explicit output files:** Pass `-o` to each step.

Two cover commands in a row still need the delete between them. `apply-toc` itself does not require it, but a `.bak`-reading command after it does.

## Original PDF restore

To undo an in-place edit, run [`calpdf restore book.pdf`](../commands/restore.md) (or use the **Backup** tab in the [Calibre plugin](../calibre.md)).
````

---

## Document 21: Development

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/development.md` |
| Kind | Contributor guide |
| Bytes | 15546 |
| SHA-256 | `0b67e99df28c971a270fe1a30e198a1baabbca2a7c968a90ab3000fafc024b66` |

````markdown
# Development

## Requirements and setup

- Python `3.11+`, Git, `uv`, and `make`
- Node.js with `npx` (used by `make format` and `make lint` to run Prettier on Markdown files)
- `qpdf` on `PATH` (optional: `optimize` uses it at runtime, and its integration tests stub it)

Install dependencies into the project virtual environment:

```bash
uv sync --dev
```

## Common tasks

| Target            | Purpose                                                 |
| :---------------- | :------------------------------------------------------ |
| `make test`       | Run the `pytest` suite                                  |
| `make lint`       | Run Ruff checks, mypy, and Prettier format verification |
| `make format`     | Auto-format Python with Ruff and Markdown with Prettier |
| `make docs`       | Build the Zensical documentation site in strict mode    |
| `make docs-serve` | Serve the documentation locally with live reload        |
| `make check`      | Run `lint`, `test`, and strict `docs` build together    |

## Updating dependencies and shared assets

- **Dependencies**: After editing `pyproject.toml`, run `uv lock` and commit the updated `uv.lock` so CI builds remain reproducible.
- **Docs theme**: The Zensical theme assets in `docs/` are synced from [`docs-theme`](https://github.com/athaurian/docs-theme); do not hand-edit generated theme overrides in this repository.

## Benchmarks

The evaluation harness scores ToC extraction against human-made answer keys and link detection against the links arXiv authors wrote themselves. Higher is better. Precision takes priority, because a wrong entry is worse than a missing one.

<!-- benchmarks:start -->
<div class="benchmark-figure">
<svg xmlns:xlink="http://www.w3.org/1999/xlink" width="417.6pt" height="154.8pt" viewBox="0 0 417.6 154.8" xmlns="http://www.w3.org/2000/svg" version="1.1">
 <defs>
  </defs>
 <g id="figure_1">
  <g id="patch_1">
   <path d="M 0 154.8 
L 417.6 154.8 
L 417.6 0 
L 0 0 
L 0 154.8 
z
" fill="none"/>
  </g>
  <g id="axes_1">
   <g id="patch_2">
    <path d="M 29.232 111.456 
L 244.335396 111.456 
L 244.335396 18.576 
L 29.232 18.576 
L 29.232 111.456 
z
" fill="none"/>
   </g>
   <g id="matplotlib.axis_1">
    <g id="xtick_1">
     <g id="line2d_1"/>
     <g id="text_1">
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(55.676377 123.4985)">Calibre library</text>
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(62.25126 134.5485)">(70 books)</text>
     </g>
    </g>
    <g id="xtick_2">
     <g id="line2d_2"/>
     <g id="text_2">
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(167.880472 123.4985)">ICDAR 2013</text>
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(168.237738 134.5485)">(964 books)</text>
     </g>
    </g>
   </g>
   <g id="matplotlib.axis_2">
    <g id="ytick_1">
     <g id="line2d_3">
      <path d="M 29.232 111.456 
L 244.335396 111.456 
" clip-path="url(#p9ab66f3915)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_4"/>
     <g id="text_3">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="25.732" y="115.22475" transform="rotate(-0 25.732 115.22475)">0%</text>
     </g>
    </g>
    <g id="ytick_2">
     <g id="line2d_5">
      <path d="M 29.232 89.956 
L 244.335396 89.956 
" clip-path="url(#p9ab66f3915)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_6"/>
     <g id="text_4">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="25.732" y="93.72475" transform="rotate(-0 25.732 93.72475)">25%</text>
     </g>
    </g>
    <g id="ytick_3">
     <g id="line2d_7">
      <path d="M 29.232 68.456 
L 244.335396 68.456 
" clip-path="url(#p9ab66f3915)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_8"/>
     <g id="text_5">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="25.732" y="72.22475" transform="rotate(-0 25.732 72.22475)">50%</text>
     </g>
    </g>
    <g id="ytick_4">
     <g id="line2d_9">
      <path d="M 29.232 46.956 
L 244.335396 46.956 
" clip-path="url(#p9ab66f3915)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_10"/>
     <g id="text_6">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="25.732" y="50.72475" transform="rotate(-0 25.732 50.72475)">75%</text>
     </g>
    </g>
    <g id="ytick_5">
     <g id="line2d_11">
      <path d="M 29.232 25.456 
L 244.335396 25.456 
" clip-path="url(#p9ab66f3915)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_12"/>
     <g id="text_7">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="25.732" y="29.22475" transform="rotate(-0 25.732 29.22475)">100%</text>
     </g>
    </g>
   </g>
   <g id="patch_3">
    <path d="M 39.009427 111.456 
L 67.979581 111.456 
L 67.979581 29.498 
L 39.009427 29.498 
z
" clip-path="url(#p9ab66f3915)" fill="var(--bench-precision)"/>
   </g>
   <g id="patch_4">
    <path d="M 147.647506 111.456 
L 176.61766 111.456 
L 176.61766 69.918 
L 147.647506 69.918 
z
" clip-path="url(#p9ab66f3915)" fill="var(--bench-precision)"/>
   </g>
   <g id="patch_5">
    <path d="M 67.979581 111.456 
L 96.949736 111.456 
L 96.949736 73.616 
L 67.979581 73.616 
z
" clip-path="url(#p9ab66f3915)" fill="var(--bench-recall)"/>
   </g>
   <g id="patch_6">
    <path d="M 176.61766 111.456 
L 205.587815 111.456 
L 205.587815 78.346 
L 176.61766 78.346 
z
" clip-path="url(#p9ab66f3915)" fill="var(--bench-recall)"/>
   </g>
   <g id="patch_7">
    <path d="M 96.949736 111.456 
L 125.91989 111.456 
L 125.91989 59.684 
L 96.949736 59.684 
z
" clip-path="url(#p9ab66f3915)" fill="var(--bench-f1)"/>
   </g>
   <g id="patch_8">
    <path d="M 205.587815 111.456 
L 234.557969 111.456 
L 234.557969 74.562 
L 205.587815 74.562 
z
" clip-path="url(#p9ab66f3915)" fill="var(--bench-f1)"/>
   </g>
   <g id="patch_9">
    <path d="M 29.232 111.456 
L 244.335396 111.456 
" fill="none" stroke="var(--bench-grid)" stroke-width="0.8" stroke-linejoin="miter" stroke-linecap="square"/>
   </g>
   <g id="text_8">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="53.494504" y="25.9955" transform="rotate(-0 53.494504 25.9955)">95.3%</text>
   </g>
   <g id="text_9">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="162.132583" y="66.4155" transform="rotate(-0 162.132583 66.4155)">48.3%</text>
   </g>
   <g id="text_10">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="82.464659" y="70.1135" transform="rotate(-0 82.464659 70.1135)">44.0%</text>
   </g>
   <g id="text_11">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="191.102738" y="74.8435" transform="rotate(-0 191.102738 74.8435)">38.5%</text>
   </g>
   <g id="text_12">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="111.434813" y="56.1815" transform="rotate(-0 111.434813 56.1815)">60.2%</text>
   </g>
   <g id="text_13">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="220.072892" y="71.0595" transform="rotate(-0 220.072892 71.0595)">42.9%</text>
   </g>
   <g id="line2d_13">
    <path d="M 29.232 60.2086 
L 244.335396 60.2086 
" clip-path="url(#p9ab66f3915)" fill="none" stroke-dasharray="4,3" stroke-dashoffset="0" stroke="var(--bench-muted)"/>
   </g>
   <g id="text_14">
    <text font-style="italic" font-size="7px" text-anchor="end" fill="var(--bench-muted)" x="247.561947" y="58.1436" transform="rotate(-0 247.561947 58.1436)">59.6%</text>
   </g>
   <g id="text_15">
    <text font-size="9px" text-anchor="start" fill="var(--bench-muted)" x="29.232" y="12.576" transform="rotate(-0 29.232 12.576)">ToC title-level metrics</text>
   </g>
  </g>
  <g id="axes_2">
   <g id="patch_10">
    <path d="M 265.845736 111.456 
L 409.248 111.456 
L 409.248 18.576 
L 265.845736 18.576 
L 265.845736 111.456 
z
" fill="none"/>
   </g>
   <g id="matplotlib.axis_3">
    <g id="xtick_3">
     <g id="line2d_14"/>
     <g id="text_16">
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(291.593706 123.4985)">arXiv</text>
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(277.325659 134.5485)">(100 papers)</text>
     </g>
    </g>
    <g id="xtick_4">
     <g id="line2d_15"/>
     <g id="text_17">
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(353.240694 123.4985)">book audit</text>
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(354.370264 134.5485)">(12 books)</text>
     </g>
    </g>
   </g>
   <g id="matplotlib.axis_4">
    <g id="ytick_6">
     <g id="line2d_16">
      <path d="M 265.845736 111.456 
L 409.248 111.456 
" clip-path="url(#p5129639a74)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_17"/>
     <g id="text_18">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="262.345736" y="115.22475" transform="rotate(-0 262.345736 115.22475)">0%</text>
     </g>
    </g>
    <g id="ytick_7">
     <g id="line2d_18">
      <path d="M 265.845736 89.956 
L 409.248 89.956 
" clip-path="url(#p5129639a74)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_19"/>
     <g id="text_19">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="262.345736" y="93.72475" transform="rotate(-0 262.345736 93.72475)">25%</text>
     </g>
    </g>
    <g id="ytick_8">
     <g id="line2d_20">
      <path d="M 265.845736 68.456 
L 409.248 68.456 
" clip-path="url(#p5129639a74)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_21"/>
     <g id="text_20">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="262.345736" y="72.22475" transform="rotate(-0 262.345736 72.22475)">50%</text>
     </g>
    </g>
    <g id="ytick_9">
     <g id="line2d_22">
      <path d="M 265.845736 46.956 
L 409.248 46.956 
" clip-path="url(#p5129639a74)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_23"/>
     <g id="text_21">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="262.345736" y="50.72475" transform="rotate(-0 262.345736 50.72475)">75%</text>
     </g>
    </g>
    <g id="ytick_10">
     <g id="line2d_24">
      <path d="M 265.845736 25.456 
L 409.248 25.456 
" clip-path="url(#p5129639a74)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_25"/>
     <g id="text_22">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="262.345736" y="29.22475" transform="rotate(-0 262.345736 29.22475)">100%</text>
     </g>
    </g>
   </g>
   <g id="patch_11">
    <path d="M 272.364021 111.456 
L 301.334175 111.456 
L 301.334175 26.058 
L 272.364021 26.058 
z
" clip-path="url(#p5129639a74)" fill="var(--bench-precision)"/>
   </g>
   <g id="patch_12">
    <path d="M 344.789407 111.456 
L 373.759561 111.456 
L 373.759561 27.262 
L 344.789407 27.262 
z
" clip-path="url(#p5129639a74)" fill="var(--bench-precision)"/>
   </g>
   <g id="patch_13">
    <path d="M 301.334175 111.456 
L 330.304329 111.456 
L 330.304329 95.03 
L 301.334175 95.03 
z
" clip-path="url(#p5129639a74)" fill="var(--bench-recall)"/>
   </g>
   <g id="patch_14">
    <path d="M 373.759561 111.456 
L 402.729715 111.456 
L 402.729715 111.456 
L 373.759561 111.456 
z
" clip-path="url(#p5129639a74)" fill="var(--bench-recall)"/>
   </g>
   <g id="patch_15">
    <path d="M 265.845736 111.456 
L 409.248 111.456 
" fill="none" stroke="var(--bench-grid)" stroke-width="0.8" stroke-linejoin="miter" stroke-linecap="square"/>
   </g>
   <g id="text_23">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="286.849098" y="22.5555" transform="rotate(-0 286.849098 22.5555)">99.3%</text>
   </g>
   <g id="text_24">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="359.274484" y="23.7595" transform="rotate(-0 359.274484 23.7595)">97.9%</text>
   </g>
   <g id="text_25">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="315.819252" y="91.5275" transform="rotate(-0 315.819252 91.5275)">19.1%</text>
   </g>
   <g id="text_26">
    <text font-size="9px" text-anchor="start" fill="var(--bench-muted)" x="265.845736" y="12.576" transform="rotate(-0 265.845736 12.576)">link-refs</text>
   </g>
  </g>
  <g id="legend_1">
   <g id="patch_16">
    <path d="M 81.186914 148.9335 
L 93.186914 148.9335 
L 93.186914 143.6835 
L 81.186914 143.6835 
z
" fill="var(--bench-precision)" stroke="var(--bench-precision)" stroke-linejoin="miter"/>
   </g>
   <g id="text_27">
    <text font-size="7.5px" text-anchor="start" fill="var(--bench-muted)" x="99.186914" y="148.9335" transform="rotate(-0 99.186914 148.9335)">Precision</text>
   </g>
   <g id="patch_17">
    <path d="M 141.09668 148.9335 
L 153.09668 148.9335 
L 153.09668 143.6835 
L 141.09668 143.6835 
z
" fill="var(--bench-recall)" stroke="var(--bench-recall)" stroke-linejoin="miter"/>
   </g>
   <g id="text_28">
    <text font-size="7.5px" text-anchor="start" fill="var(--bench-muted)" x="159.09668" y="148.9335" transform="rotate(-0 159.09668 148.9335)">Recall</text>
   </g>
   <g id="patch_18">
    <path d="M 190.791211 148.9335 
L 202.791211 148.9335 
L 202.791211 143.6835 
L 190.791211 143.6835 
z
" fill="var(--bench-f1)" stroke="var(--bench-f1)" stroke-linejoin="miter"/>
   </g>
   <g id="text_29">
    <text font-size="7.5px" text-anchor="start" fill="var(--bench-muted)" x="208.791211" y="148.9335" transform="rotate(-0 208.791211 148.9335)">F1</text>
   </g>
   <g id="patch_19">
    <path d="M 226.59668 148.9335 
L 238.59668 148.9335 
L 238.59668 143.6835 
L 226.59668 143.6835 
L 226.59668 148.9335 
z
" fill="none" stroke-dasharray="4,3" stroke-dashoffset="0" stroke="var(--bench-muted)" stroke-linejoin="miter"/>
   </g>
   <g id="text_30">
    <text font-size="7.5px" text-anchor="start" fill="var(--bench-muted)" x="244.59668" y="148.9335" transform="rotate(-0 244.59668 148.9335)">ICDAR 2013 winner, title F1</text>
   </g>
  </g>
 </g>
 <defs>
  <clipPath id="p9ab66f3915">
   <rect x="29.232" y="18.576" width="215.103396" height="92.88"/>
  </clipPath>
  <clipPath id="p5129639a74">
   <rect x="265.845736" y="18.576" width="143.402264" height="92.88"/>
  </clipPath>
 </defs>
</svg>
<p class="benchmark-caption">Title-level precision, recall, and F1 for ToC enrichment on the Calibre library and the full ICDAR 2013 set, and precision and recall for link-refs on the arXiv sample and the library audit. The dashed line is the ICDAR 2013 competition winner's title F1 (59.6%), for context only, since it uses a different title matcher and per-book macro-averaging. Its complete-entry F1, which also requires correct depth, and page, is 43.6%. No public baseline exists for internal cross-reference link detection, and the nearest published work reports on footnotes and figure captions instead.</p>
</div>
<!-- benchmarks:end -->
````

---

## Document 22: Showcase

| Field | Value |
| --- | --- |
| Source | `/data/projects/github/athaurian/calpdf/docs/showcase.md` |
| Kind | Guide |
| Bytes | 382 |
| SHA-256 | `74a7f5e04ac0b3034ad0c1424d719862ea12bff7dd94651eaa7e51924924ab5c` |

```markdown
# Showcase

This recording runs [`info`](commands/info.md), [`replace-cover`](commands/replace-cover.md), and [`restore`](commands/restore.md) on a small sample book.

<div class="asciinema-demo" role="group" data-asciinema-cast="../assets/casts/cover-and-restore.cast" data-asciinema-poster="npt:2" aria-label="Terminal recording of a cover replacement and restore session"></div>
```
