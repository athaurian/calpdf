# Contributing

This guide is for people working on `calpdf` itself rather than using it as an end user. It covers setting up a development environment, running the project's checks, and working with the benchmarks and extraction evaluation harness. Because it documents repository internals, it is intentionally excluded from the published documentation site.

## Setting up a development environment

Working on `calpdf` draws on three groups of tools, though not all of them are needed for every task:

- **Python and project tooling:** Python `3.11+` and `uv`. `make` runs the project targets, and Git tracks the changes.
- **Documentation and Markdown formatting:** Node.js with `npx`, which `make format` and `make lint` use to run Prettier on Markdown files.
- **PDF and OCR binaries:** `qpdf`, `poppler`, and `ocrmypdf` on `PATH`. OCR also needs `tesseract`, and `gs` is optional.

The test suite fakes or stubs the external PDF and OCR binaries, so you can run unit tests without them. You will need them installed on `PATH` only when exercising the commands that invoke them directly.

To create the project virtual environment and install all development dependencies, run:

```bash
uv sync --dev
```

## Common tasks

Routine checks, formatting, and documentation builds are wrapped in `Makefile` targets so local runs match CI:

| Target            | Purpose                                                             |
| :---------------- | :------------------------------------------------------------------ |
| `make test`       | Run the `pytest` suite                                              |
| `make lint`       | Run Ruff checks, `mypy`, and Prettier format verification           |
| `make format`     | Auto-format Python files with Ruff and Markdown files with Prettier |
| `make docs`       | Build the Zensical documentation site in strict mode                |
| `make docs-serve` | Serve the documentation locally with live reload                    |
| `make check`      | Run `lint`, `test`, and the strict `docs` build together            |

## Keeping dependencies and theme assets in sync

Two parts of the repository are derived from external inputs and should not drift out of sync with their sources:

- **Dependencies:** Whenever you change `pyproject.toml`, run `uv lock` and commit the updated `uv.lock` alongside it so CI builds stay reproducible.
- **Documentation theme:** The Zensical theme assets under `docs/` are synced from [`docs-theme`](https://github.com/athaurian/docs-theme). Do not hand-edit generated theme overrides in this repository. Make theme changes upstream instead.

## Benchmarks

Changes to heuristics, parsers, or link detection can easily fix one book while quietly degrading dozens of others. The evaluation harness tracks quality across fixed corpora so regressions are visible before changes land:

- **Table of Contents (ToC) extraction** is scored against human-made answer keys.
- **Internal link detection (`link-refs`)** is scored against the cross-reference links that arXiv authors wrote in their own papers.
- **Book audit** reports precision only, without a recall denominator.

Higher scores are better, and **precision takes priority over recall**. A missing bookmark or an unlinked reference merely leaves the document as it was, whereas a wrong entry or misdirected link actively degrades it.

Regenerate the figure with:

```bash
uv run --with matplotlib --with fonttools --with brotli tools/make-benchmark-chart.py
```

<!-- benchmarks:start -->
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/benchmark-dark.svg">
    <img src="docs/assets/benchmark.svg" alt="Benchmark chart for ToC enrichment and link-refs, with the ICDAR 2013 winner baseline.">
  </picture>
</p>
<p class="benchmark-caption">Title-level precision, recall, and F1 for ToC enrichment on the Calibre library and the full ICDAR 2013 Book Structure Extraction set, and precision and recall for link-refs on the arXiv sample, and precision on the book audit. The dashed line is the ICDAR 2013 competition winner's title F1 (59.6%), for context only, since it uses a different title matcher and per-book macro-averaging. Its complete-entry F1, which also requires correct depth and page, is 43.6%. No public baseline exists for internal cross-reference link detection, and the nearest published work reports on footnotes and figure captions instead.</p>
<!-- benchmarks:end -->

## Measuring extraction quality (WER and CER)

Evaluating PDF text extraction is easy to misread because an existing text layer is not always ground truth. On a born-digital document, the text layer was produced directly by the authoring tool and can serve as a reliable reference. On a scanned book, however, the text layer is usually the output of another OCR engine, so comparing against it tells you how closely two engines agree, not how close either is to the printed page.

`scripts/wer.py` measures the distance between two extraction outputs using Levenshtein distance and reports word error rate (WER) and character error rate (CER). Each run prints a Markdown summary table and can optionally write a detailed JSON report.

The script supports four comparison modes, depending on what reference is available:

| Command              | Reference                                          | Hypothesis                          | Measurement                                                |
| :------------------- | :------------------------------------------------- | :---------------------------------- | :--------------------------------------------------------- |
| `compare`            | `pdftotext` text layer                             | `calpdf ocr --mode force`           | Agreement between OCR and the existing text layer          |
| `compare --render`   | Born-digital text layer                            | OCR of pages rendered by `pdftoppm` | True OCR accuracy when the text layer is reliable          |
| `compare --gold alt` | `calpdf structure` `/Alt` and `/ActualText`        | Text layer by default               | Cross-notation similarity between LaTeX and plain text     |
| `icdar`              | Internet Archive text layer of sampled ICDAR books | OCR of the same pages               | Agreement between two OCR engines, plus ToC title recovery |

Override the hypothesis source with `--hypothesis`. The ICDAR corpus path is set with `--corpus`, which defaults to `/data/media/datasets/icdar-book-structure`.

To compare OCR against an existing text layer on a single document:

```bash
uv run python scripts/wer.py compare path/to/exam.pdf --pages 1-4 \
    --json /tmp/opencode/exam-wer.json
```

To measure true OCR accuracy against a born-digital PDF:

```bash
uv run python scripts/wer.py compare path/to/build/paper.pdf --render \
    --pages 1-3 --json /tmp/opencode/paper-render-wer.json
```

To run the sampled ICDAR evaluation with a CPU cap:

```bash
systemd-run --user --scope -p CPUQuota=$(( $(nproc) * 75 ))% \
    uv run python scripts/wer.py icdar --sample 40 --pages-per-book 3 \
    --json /tmp/opencode/icdar-wer.json
```

### Kinds of measurements

Because an error rate means very different things depending on the reference, every report explicitly labels the kind of measurement it produced:

| Kind             | Meaning                                                    |
| :--------------- | :--------------------------------------------------------- |
| `agreement`      | Two extractors are compared and neither is ground truth    |
| `accuracy`       | OCR is compared against a reliable born-digital text layer |
| `cross-notation` | LaTeX `/Alt` text is compared with a plain-text extraction |

Understanding which kind applies prevents reading too much into a low (or high) error rate:

- **`compare` and `icdar` report `agreement`.** Both score OCR against a text layer that was itself produced by an extractor. The ICDAR text layer comes from Internet Archive OCR (its producer is `"Recoded by LuraDocument PDF"`), so the full-text numbers reflect OCR-versus-OCR agreement. A lower number means the two engines made similar decisions, not that either is closer to the printed page.
- **`compare --render` reports `accuracy`, with a safeguard.** It renders the selected pages to images with `pdftoppm`, rebuilds an image-only PDF, and runs OCR on that rasterized input. Against a born-digital text layer (from LaTeX, Word, or a publisher PDF), this measures true OCR error. It is _not_ a scan simulation, however: because rendering omits scanner noise, skew, and paper texture, real scans remain harder. If the PDF's producer metadata appears OCR-generated, the script warns and downgrades the measurement to `agreement`.
- **`compare --gold alt` reports `cross-notation`.** Comparing LaTeX `/Alt` text with plain-text extraction surfaces notation differences that neither extractor got wrong. Treat it as a notation check rather than an accuracy score.
- **The ICDAR ToC title metric is separate from full-text WER.** It compares recovered titles against ideal ToC entries and acts as a title-recovery bound, since the ground truth covers ToC entries only.

### Normalization and bucketing

Raw text comparisons are noisy: line-end hyphenation, repeated headers, and dense formulas can swamp real differences in prose quality. To keep runs comparable, the harness applies a fixed normalization and bucketing pipeline:

- **Dehyphenation:** Enabled by default (`--no-dehyphenate` disables it), since both text layers and OCR split words across line breaks.
- **Running header and footer removal:** Enabled by default using a repeated-edge-line heuristic (`--keep-running-lines` disables it). Only the first two and last two lines of each page are considered. Digits and Roman numerals are normalized so changing page numbers still match, and a line is stripped when it appears at the edge of at least three pages and at least half of all pages in the run.
- **Line alignment:** Reference and hypothesis lines are aligned monotonically in reading order so each error is attributed to the line that introduced it.
- **Prose and math bucketing:** Each page is split into a prose bucket and a math-heavy bucket. A line is classified as math-heavy when at least 20 percent of its non-space characters are math symbols (`MATH_DENSITY_THRESHOLD`). WER and CER are reported for both buckets alongside the overall page totals.

The JSON report records the full normalization configuration, the bucket threshold, and every running line removed, so two reports can always be checked for comparability.

### Measurement limits

Even with careful labeling and normalization, WER and CER leave certain classes of errors invisible or distorted:

- **Approximate reading order:** Monotonic alignment is only an approximation, and Levenshtein distance can mask swapped blocks that contain the same tokens.
- **Flattened layout:** Structural features such as tables, multi-column layouts, and figure captions are collapsed into a single token stream per page.
- **Unreliable math on both sides:** OCR flattens mathematical notation, while existing text layers often encode formulas as custom embedded fonts or garbled character mappings.
- **Non-additive bucket rates:** Splitting a page into prose and math-heavy buckets changes the alignment context, so the two bucket rates are independent measurements and do not add up to the overall page rate.
- **Sampled coverage in `icdar`:** By default, `icdar` evaluates only three interior pages per book, so its output is a sample estimate rather than a whole-book figure.
- **Shared blind spots:** Two OCR engines that agree closely can still both be wrong. Only `--render` run against a born-digital text layer evaluates an OCR engine against text that no OCR produced.
