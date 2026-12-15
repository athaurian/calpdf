# Backlog

Deferred work for this repository. Each entry records what, why it was deferred, and what would make it worth doing.

| ID | Item | Reason | Revisit when |
| --- | --- | --- | --- |
| TEXIFY-1 | Evaluate removing texify entirely and prefer cloud formula transcription with newer models | Texify 0.2.1 (2024-10-31) is the last release. The repository was archived on 2025-01-29 with functionality migrated to surya. Texify pins transformers and torch and pypdfium2 below 5, which forces version workarounds in `pyproject.toml`. The math extra is absent from default, venv, system, and Forge installs, so `math-ocr` is an error path in practice. Candidates to probe: Nemotron Parse through the shared NIM client, NIM vision-language chat models on single-formula crops, and `nvidia/nemotron-ocr-v2` if a NIM endpoint is available. Surya is the maintained local successor and stays a fallback only if cloud probes fail, since it keeps the local torch footprint this item removes | Next contract major, or the next change to `math-ocr`, whichever comes first. A probe must compare cloud transcription against texify output on the pdf-eval-harness formula gold set before any backend swap. The plugin `pdf_ocr_region` formula mode contract follows the calpdf decision |
No other open items. QA-5 closed on 2026-12-15 after two identical live-library plans with zero findings. Evidence is recorded in the ecosystem ledger at `~/Documents/architecture/assessments/2026-12-15-full-ecosystem-review/ledger.md`.
