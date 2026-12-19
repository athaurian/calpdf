# Contributing

This page covers the development workflow, benchmarks, and evaluation harness for people working on calpdf itself. It is not part of the user documentation site.

## Requirements and setup

- Python `3.11+` and the dev tooling (`uv`, `make`, Git)
- Node.js with `npx` (used by `make format` and `make lint` to run Prettier on Markdown files)
- `qpdf`, `poppler`, `ocrmypdf`, and `tesseract` (plus optional `gs`) on `PATH` for the commands that use them (the tests fake or stub them)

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

## Dependency and asset updates

- **Dependencies:** After editing `pyproject.toml`, run `uv lock` and commit the updated `uv.lock` so CI builds remain reproducible.
- **Docs theme:** The Zensical theme assets in `docs/` are synced from [`docs-theme`](https://github.com/athaurian/docs-theme). Do not hand-edit generated theme overrides in this repository.

## Benchmarks

The evaluation harness scores ToC extraction against human-made answer keys and link detection against the links arXiv authors wrote themselves, while the book audit reports precision only. Higher is better, and precision takes priority because a wrong entry is worse than a missing one.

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
L 229.240421 111.456 
L 229.240421 18.576 
L 29.232 18.576 
L 29.232 111.456 
z
" fill="none"/>
   </g>
   <g id="matplotlib.axis_1">
    <g id="xtick_1">
     <g id="line2d_1"/>
     <g id="text_1">
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(51.940752 123.4985)">Calibre library</text>
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(58.515635 134.5485)">(70 books)</text>
     </g>
    </g>
    <g id="xtick_2">
     <g id="line2d_2"/>
     <g id="text_2">
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(156.521122 123.4985)">ICDAR 2013</text>
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(156.878388 134.5485)">(964 books)</text>
     </g>
    </g>
   </g>
   <g id="matplotlib.axis_2">
    <g id="ytick_1">
     <g id="line2d_3">
      <path d="M 29.232 111.456 
L 229.240421 111.456 
" clip-path="url(#pe9a8b5fe9a)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_4"/>
     <g id="text_3">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="25.732" y="115.22475" transform="rotate(-0 25.732 115.22475)">0%</text>
     </g>
    </g>
    <g id="ytick_2">
     <g id="line2d_5">
      <path d="M 29.232 89.956 
L 229.240421 89.956 
" clip-path="url(#pe9a8b5fe9a)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_6"/>
     <g id="text_4">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="25.732" y="93.72475" transform="rotate(-0 25.732 93.72475)">25%</text>
     </g>
    </g>
    <g id="ytick_3">
     <g id="line2d_7">
      <path d="M 29.232 68.456 
L 229.240421 68.456 
" clip-path="url(#pe9a8b5fe9a)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_8"/>
     <g id="text_5">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="25.732" y="72.22475" transform="rotate(-0 25.732 72.22475)">50%</text>
     </g>
    </g>
    <g id="ytick_4">
     <g id="line2d_9">
      <path d="M 29.232 46.956 
L 229.240421 46.956 
" clip-path="url(#pe9a8b5fe9a)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_10"/>
     <g id="text_6">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="25.732" y="50.72475" transform="rotate(-0 25.732 50.72475)">75%</text>
     </g>
    </g>
    <g id="ytick_5">
     <g id="line2d_11">
      <path d="M 29.232 25.456 
L 229.240421 25.456 
" clip-path="url(#pe9a8b5fe9a)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_12"/>
     <g id="text_7">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="25.732" y="29.22475" transform="rotate(-0 25.732 29.22475)">100%</text>
     </g>
    </g>
   </g>
   <g id="patch_3">
    <path d="M 38.323292 111.456 
L 65.260453 111.456 
L 65.260453 29.498 
L 38.323292 29.498 
z
" clip-path="url(#pe9a8b5fe9a)" fill="var(--bench-precision)"/>
   </g>
   <g id="patch_4">
    <path d="M 139.337646 111.456 
L 166.274807 111.456 
L 166.274807 69.918 
L 139.337646 69.918 
z
" clip-path="url(#pe9a8b5fe9a)" fill="var(--bench-precision)"/>
   </g>
   <g id="patch_5">
    <path d="M 65.260453 111.456 
L 92.197614 111.456 
L 92.197614 73.616 
L 65.260453 73.616 
z
" clip-path="url(#pe9a8b5fe9a)" fill="var(--bench-recall)"/>
   </g>
   <g id="patch_6">
    <path d="M 166.274807 111.456 
L 193.211968 111.456 
L 193.211968 78.346 
L 166.274807 78.346 
z
" clip-path="url(#pe9a8b5fe9a)" fill="var(--bench-recall)"/>
   </g>
   <g id="patch_7">
    <path d="M 92.197614 111.456 
L 119.134775 111.456 
L 119.134775 59.684 
L 92.197614 59.684 
z
" clip-path="url(#pe9a8b5fe9a)" fill="var(--bench-f1)"/>
   </g>
   <g id="patch_8">
    <path d="M 193.211968 111.456 
L 220.149129 111.456 
L 220.149129 74.562 
L 193.211968 74.562 
z
" clip-path="url(#pe9a8b5fe9a)" fill="var(--bench-f1)"/>
   </g>
   <g id="patch_9">
    <path d="M 29.232 111.456 
L 229.240421 111.456 
" fill="none" stroke="var(--bench-grid)" stroke-width="0.8" stroke-linejoin="miter" stroke-linecap="square"/>
   </g>
   <g id="text_8">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="51.791872" y="25.9955" transform="rotate(-0 51.791872 25.9955)">95.3%</text>
   </g>
   <g id="text_9">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="152.806226" y="66.4155" transform="rotate(-0 152.806226 66.4155)">48.3%</text>
   </g>
   <g id="text_10">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="78.729033" y="70.1135" transform="rotate(-0 78.729033 70.1135)">44.0%</text>
   </g>
   <g id="text_11">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="179.743388" y="74.8435" transform="rotate(-0 179.743388 74.8435)">38.5%</text>
   </g>
   <g id="text_12">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="105.666195" y="56.1815" transform="rotate(-0 105.666195 56.1815)">60.2%</text>
   </g>
   <g id="text_13">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="206.680549" y="71.0595" transform="rotate(-0 206.680549 71.0595)">42.9%</text>
   </g>
   <g id="line2d_13">
    <path d="M 29.232 60.2086 
L 229.240421 60.2086 
" clip-path="url(#pe9a8b5fe9a)" fill="none" stroke-dasharray="4,3" stroke-dashoffset="0" stroke="var(--bench-muted)"/>
   </g>
   <g id="text_14">
    <text font-style="italic" font-size="7px" text-anchor="end" fill="var(--bench-muted)" x="232.240547" y="58.1436" transform="rotate(-0 232.240547 58.1436)">59.6%</text>
   </g>
   <g id="text_15">
    <text font-size="9px" text-anchor="start" fill="var(--bench-muted)" x="29.232" y="12.576" transform="rotate(-0 29.232 12.576)">ToC title-level metrics</text>
   </g>
  </g>
  <g id="axes_2">
   <g id="patch_10">
    <path d="M 275.909053 111.456 
L 409.248 111.456 
L 409.248 18.576 
L 275.909053 18.576 
L 275.909053 111.456 
z
" fill="none"/>
   </g>
   <g id="matplotlib.axis_3">
    <g id="xtick_3">
     <g id="line2d_14"/>
     <g id="text_16">
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(299.166606 123.4985)">arXiv</text>
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(284.898559 134.5485)">(100 papers)</text>
     </g>
    </g>
    <g id="xtick_4">
     <g id="line2d_15"/>
     <g id="text_17">
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(355.73111 123.4985)">book audit</text>
      <text font-size="8.5px" fill="var(--bench-muted)" transform="translate(356.860681 134.5485)">(12 books)</text>
     </g>
    </g>
   </g>
   <g id="matplotlib.axis_4">
    <g id="ytick_6">
     <g id="line2d_16">
      <path d="M 275.909053 111.456 
L 409.248 111.456 
" clip-path="url(#p5b490909b7)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_17"/>
     <g id="text_18">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="272.409053" y="115.22475" transform="rotate(-0 272.409053 115.22475)">0%</text>
     </g>
    </g>
    <g id="ytick_7">
     <g id="line2d_18">
      <path d="M 275.909053 89.956 
L 409.248 89.956 
" clip-path="url(#p5b490909b7)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_19"/>
     <g id="text_19">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="272.409053" y="93.72475" transform="rotate(-0 272.409053 93.72475)">25%</text>
     </g>
    </g>
    <g id="ytick_8">
     <g id="line2d_20">
      <path d="M 275.909053 68.456 
L 409.248 68.456 
" clip-path="url(#p5b490909b7)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_21"/>
     <g id="text_20">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="272.409053" y="72.22475" transform="rotate(-0 272.409053 72.22475)">50%</text>
     </g>
    </g>
    <g id="ytick_9">
     <g id="line2d_22">
      <path d="M 275.909053 46.956 
L 409.248 46.956 
" clip-path="url(#p5b490909b7)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_23"/>
     <g id="text_21">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="272.409053" y="50.72475" transform="rotate(-0 272.409053 50.72475)">75%</text>
     </g>
    </g>
    <g id="ytick_10">
     <g id="line2d_24">
      <path d="M 275.909053 25.456 
L 409.248 25.456 
" clip-path="url(#p5b490909b7)" fill="none" stroke="var(--bench-grid)" stroke-width="0.7" stroke-linecap="square"/>
     </g>
     <g id="line2d_25"/>
     <g id="text_22">
      <text font-size="7.5px" text-anchor="end" fill="var(--bench-muted)" x="272.409053" y="29.22475" transform="rotate(-0 272.409053 29.22475)">100%</text>
     </g>
    </g>
   </g>
   <g id="patch_11">
    <path d="M 281.969914 111.456 
L 308.907075 111.456 
L 308.907075 26.058 
L 281.969914 26.058 
z
" clip-path="url(#p5b490909b7)" fill="var(--bench-precision)"/>
   </g>
   <g id="patch_12">
    <path d="M 349.312817 111.456 
L 376.249978 111.456 
L 376.249978 27.262 
L 349.312817 27.262 
z
" clip-path="url(#p5b490909b7)" fill="var(--bench-precision)"/>
   </g>
   <g id="patch_13">
    <path d="M 308.907075 111.456 
L 335.844236 111.456 
L 335.844236 95.03 
L 308.907075 95.03 
z
" clip-path="url(#p5b490909b7)" fill="var(--bench-recall)"/>
   </g>
   <g id="patch_14">
    <path d="M 376.249978 111.456 
L 403.187139 111.456 
L 403.187139 111.456 
L 376.249978 111.456 
z
" clip-path="url(#p5b490909b7)" fill="var(--bench-recall)"/>
   </g>
   <g id="patch_15">
    <path d="M 275.909053 111.456 
L 409.248 111.456 
" fill="none" stroke="var(--bench-grid)" stroke-width="0.8" stroke-linejoin="miter" stroke-linecap="square"/>
   </g>
   <g id="text_23">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="295.438494" y="22.5555" transform="rotate(-0 295.438494 22.5555)">99.3%</text>
   </g>
   <g id="text_24">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="362.781397" y="23.7595" transform="rotate(-0 362.781397 23.7595)">97.9%</text>
   </g>
   <g id="text_25">
    <text font-size="7.5px" text-anchor="middle" fill="var(--bench-muted)" x="322.375656" y="91.5275" transform="rotate(-0 322.375656 91.5275)">19.1%</text>
   </g>
   <g id="text_26">
    <text font-size="9px" text-anchor="start" fill="var(--bench-muted)" x="275.909053" y="12.576" transform="rotate(-0 275.909053 12.576)">link-refs</text>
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
  <clipPath id="pe9a8b5fe9a">
   <rect x="29.232" y="18.576" width="200.008421" height="92.88"/>
  </clipPath>
  <clipPath id="p5b490909b7">
   <rect x="275.909053" y="18.576" width="133.338947" height="92.88"/>
  </clipPath>
 </defs>
</svg>
<p class="benchmark-caption">Title-level precision, recall, and F1 for ToC enrichment on the Calibre library and the full ICDAR 2013 Book Structure Extraction set, and precision and recall for link-refs on the arXiv sample, and precision on the book audit. The dashed line is the ICDAR 2013 competition winner's title F1 (59.6%), for context only, since it uses a different title matcher and per-book macro-averaging. Its complete-entry F1, which also requires correct depth and page, is 43.6%. No public baseline exists for internal cross-reference link detection, and the nearest published work reports on footnotes and figure captions instead.</p>
</div>
<!-- benchmarks:end -->

## Extraction quality (WER/CER)

`scripts/wer.py` measures how close one extraction stage is to another. It
reports word and character error rates from a Levenshtein distance and writes a
Markdown table plus an optional JSON report.

| Command              | Reference                                          | Hypothesis                          | Measurement                                                |
| :------------------- | :------------------------------------------------- | :---------------------------------- | :--------------------------------------------------------- |
| `compare`            | `pdftotext` text layer                             | `calpdf ocr --mode force`           | Agreement between OCR and the existing text layer          |
| `compare --render`   | Born-digital text layer                            | OCR of pages rendered by `pdftoppm` | True OCR accuracy when the text layer is reliable          |
| `compare --gold alt` | `calpdf structure` `/Alt` and `/ActualText`        | Text layer by default               | Cross-notation similarity between LaTeX and plain text     |
| `icdar`              | Internet Archive text layer of sampled ICDAR books | OCR of the same pages               | Agreement between two OCR engines, plus ToC title recovery |

Run one document:

```bash
uv run python scripts/wer.py compare path/to/exam.pdf --pages 1-4 \
    --json /tmp/opencode/exam-wer.json
```

Run the true-gold path on a born-digital PDF:

```bash
uv run python scripts/wer.py compare path/to/build/paper.pdf --render \
    --pages 1-3 --json /tmp/opencode/paper-render-wer.json
```

Run the ICDAR sample:

```bash
systemd-run --user --scope -p CPUQuota=$(( $(nproc) * 75 ))% \
    uv run python scripts/wer.py icdar --sample 40 --pages-per-book 3 \
    --json /tmp/opencode/icdar-wer.json
```

### Measurement kinds

Every report names the kind of number it contains.

| Kind           | Meaning                                                     |
| :------------- | :---------------------------------------------------------- |
| agreement      | Two extractors are compared and neither is ground truth.    |
| accuracy       | OCR is compared with a reliable born-digital text layer.    |
| cross-notation | LaTeX `/Alt` text is compared with a plain-text extraction. |

- `compare` and `icdar` score OCR against a text layer that is itself
  extractor output. The ICDAR text layer is Internet Archive OCR (its producer
  is "Recoded by LuraDocument PDF"), so the full-text numbers are OCR-vs-OCR
  **agreement**. A lower number means the two engines agree more, not that
  either is closer to the printed page.
- `compare --render` renders the selected pages to images with `pdftoppm`,
  rebuilds an image-only PDF, and OCRs that, so the recognizer sees exactly a
  rasterized page. Against a born-digital text layer (LaTeX, Word, or a
  publisher PDF) this is true OCR error. It is not a scan simulation. Because
  it skips scanner noise, skew, and paper texture, real scans remain harder.
  When the producer metadata looks OCR generated, the report warns and
  downgrades the measurement to agreement.
- `compare --gold alt` compares LaTeX `/Alt` text with a plain-text
  extraction. Differences include notation that no extractor got wrong, so it
  is a notation check, not an accuracy number.
- The ICDAR ToC title metric compares recovered titles with the ideal ToC
  entries. It is a title-recovery bound, not full-text WER, because the ground
  truth contains only ToC entries.

### Comparability

- Dehyphenation is on by default (`--no-dehyphenate` disables it), because both
  text layers and OCR break words at line ends.
- The harness strips repeated running headers and footers by default with a
  repeated-edge-line heuristic. Only the first and last two lines of a page
  are candidates. Digits and roman numerals are normalized so page numbers
  match, and a line is removed when it occurs at the edge of at least three
  pages and at least half of the pages. `--keep-running-lines` disables it.
- Reference and hypothesis lines are aligned monotonically in reading order,
  so each error is attributed to the line that caused it.
- Each page is split into a prose bucket and a math-heavy bucket. A line is
  math-heavy when at least 20 percent of its non-space characters are math
  symbols (`MATH_DENSITY_THRESHOLD`). WER and CER are reported for both
  buckets next to the page totals.
- The JSON report records the full normalization set, the bucket threshold,
  and the running lines that were removed.

### Measurement limits

- Reading order after alignment is approximate. The Levenshtein distance
  hides swapped blocks that contain the same tokens.
- Layout structure (tables, columns, and figure captions) is flattened into
  one token stream per page.
- Math is unreliable on both sides. OCR flattens notation, and a text layer
  may encode formulas as embedded fonts or garbage.
- Bucket rates are separate measurements. Splitting a page into buckets
  changes the alignment context, so prose and math rates do not add up to the
  page rate.
- `icdar` scores only the sampled pages (three interior pages per book by
  default), so it is not a whole-book number.
- Two OCR engines that agree can both be wrong. Only `--render` against a
  born-digital layer measures one engine against text no OCR produced.
