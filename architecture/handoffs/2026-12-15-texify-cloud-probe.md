# Texify cloud probe record

Date: 2026-12-15. Scope: calpdf backlog TEXIFY-1 and ecosystem ledger LF-01 in `~/Documents/architecture/assessments/2026-12-15-lemma-reconstruction-full/ledger.md`. Question: can a hosted vision model replace texify for single-formula crops in `math-ocr`?

## Method

Two formula crops came from the lemma reconstruction experiment inputs. Gold LaTeX was read from the rendered crops by the operator before any hosted call. Both crops were rendered at 300 dpi through `pdf_render`.

| Crop | Source | Gold LaTeX |
| --- | --- | --- |
| barisan-p3-an | `slides-barisan.pdf` page 3, bbox `[270, 85, 360, 140]` | `a_n = \frac{1}{n}` |
| integral-tentu-p5-i | `slides-integral-tentu.pdf` page 5, bbox `[108, 159, 403, 214]` | `(i) \sum_{i=1}^{n} c a_i = c \sum_{i=1}^{n} a_i ;` |

Both routes ran through the shared `nim-client` package with the harness local key file. No key value is recorded here. Route A sent each crop as a chat image part with the harness formula prompt to model `nvidia/nemotron-3.5-super-vl-120b-a12b` at temperature 0.0 and an output cap of 32768 tokens. Route B sent each crop to the default Nemotron Parse endpoint through `parse_page`. A model listing call checked chat model availability before the probe calls.

## Results

| Crop | Chat vision model | Parse endpoint |
| --- | --- | --- |
| barisan-p3-an | Exact after whitespace normalization. Reply: `a_n = \frac{1}{n}` in 2.2 seconds. | Wrong. Reply mangled the fraction, displaced the denominator `n` outside the math delimiters, and contained position tags around the fragment. |
| integral-tentu-p5-i | Exact after whitespace normalization. Reply matched the gold equation in 4.7 seconds. | Content correct with `^n` instead of `^{n}` and position tags around the fragment. |

The model listing returned no chat model with `ocr` or `parse` in the identifier. The vision chat model used in route A was present in the listing. An `nvidia/nemotron-ocr-v2` chat route was not available to probe through the listing.

Texify produced no baseline in this probe because the optional math extra is not installed. The comparison baseline is the operator gold transcription from the renders.

## Decision

Route A passes this probe as the texify replacement candidate for single-formula crops. Route B does not pass as a direct single-formula route. The owner approved the swap on 2026-12-15 and the swap shipped the same day. `math-ocr` now uses route A with backend value `nvidia-nim-chat`. A missing `NVIDIA_API_KEY` environment variable maps to `CALPDF-E005`. A hosted failure maps to `CALPDF-E006`. The optional `math` extra and the texify dependency are removed.

Limits of this evidence follow. The sample contains two formulas from two slide decks. No harness formula gold set exists yet for a larger comparison. Gold came from operator reading of renders, not from a human authored gold file.

## Swap design as implemented

1. `collect_math_ocr` gains an injected document client with a `chat` method. Tests pass a fake client and make no network calls.
2. The CLI builds the shared client from `NVIDIA_API_KEY` in the environment and a fixed NVIDIA base URL. A missing key maps to the existing tool-missing error code with a hint that names the environment variable.
3. A hosted request failure maps to the existing tool-failed error code. The report `backend` field changes from `texify` to a new value that names the hosted route.
4. The optional `math` extra and the texify dependency are removed from the package in the same contract change. The plugin `pdf_ocr_region` formula description follows the calpdf decision.
5. A wider probe on a larger operator gold set remains available as follow-up evidence when the owner requests it.
