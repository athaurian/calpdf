# calpdf documentation set - external review request (round 6)

## What this is

calpdf is a Python command-line toolkit for sanitizing and repairing PDFs:
covers, bookmark trees (ToC), internal cross-reference links, OCR, qpdf
optimization, and backups. This packet contains the complete user-facing
documentation set, which is the project README and every Markdown page of the
documentation site (Zensical, MkDocs-Material compatible), published at
https://athaurian.github.io/calpdf.

The docs were just overhauled:

- Style pass and noun-phrase headings
- Removal of passages that repeated the code
- A glossary of shared terms
- A generated benchmark figure on the development page

I want an independent review of the result, from correctness and clarity to
structure and tone.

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
- A glossary page (`docs/glossary.md`) defines shared terms, and other pages
  link into its anchors. Review the definitions and the links like any other
  content.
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
