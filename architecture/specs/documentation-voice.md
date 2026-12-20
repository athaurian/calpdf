# Documentation voice

Status: review
Date: 2026-12-20
Owners: athaurian
Related ADRs: none yet

## Scope

The published documentation in `docs/` and `README.md`. This spec covers page
types, the register each one uses, sentence and paragraph rules, terminology,
and where personality is allowed. It applies to every page rewritten under
it.

## Non-goals

- Replacing the mechanical checker. `check-doc-style.py` keeps catching surface
  tics. This spec covers what the checker cannot judge, such as whether a page
  explains anything.
- Changing the CLI, the JSON contract, or the error codes.
- Enforcing one template on every page.

## Interfaces

Every page has one type, and the type sets its register.

| Page type | Pages | Register |
| :--- | :--- | :--- |
| Orientation | `index.md`, `README.md`, `calibre.md` | Second person, narrative, problem first |
| Command reference | `docs/commands/*.md` | A connected lede, then strict reference sections |
| Concept | New pages for the document model, cascade, patch chain, and library loop | Explanatory, with worked examples |
| Contract | `json-contracts.md`, `toc-json-format.md`, `errors.md` | Normative and terse |
| Glossary | `glossary.md` | One-sentence definitions, lookup only |

Within a command page, the lede and any explanatory section (Mechanism,
Routing, Caching, Known limitations) are prose. Option tables, payload tables,
code blocks, and JSON are reference.

## Data model

The term register. One canonical name per concept, with aliases listed so they
can be replaced.

| Canonical term | Aliases in use | Defined today |
| :--- | :--- | :--- |
| outline | bookmark, bookmark tree | Glossary |
| in-place command | in place | Glossary |
| text layer | text-layer | Glossary |
| printed page, physical page | none | Glossary |
| page label | none | Glossary |
| page commands | page operations | Command page title |
| ledger | none | Glossary |
| manifest | none | Glossary |
| manifest pin | pin | Glossary |
| snapshot | none | Glossary |
| routing tier | tier | Glossary |
| provenance tier | tier | Glossary (under provenance) |
| patch | none | Glossary |
| patch chain | chain | Glossary |
| correction workdir | workdir, work dir, work directory | Glossary |
| staging directory | staging | Glossary |
| span | text span | Not defined |

System terms with no definition need a concept page or a glossary entry before
they appear again. PDF terms stay in the glossary.

## Behavior

### 1. Purpose before mechanics

A command page opens with three to six sentences that answer, in order: what
the reader is trying to do, why it is hard (what costs time, money, or
attention), what the command does about it, and where it fits among the other
commands. The bash example follows the lede, not the other way around.

Open with a concrete contrast when the command exists because two cases
differ: a page with a text layer can be read directly, whereas a scanned page
has to go through OCR. The reader should recognize their own document in the
first paragraph.

When the command's name encodes an idea, use it as a common noun while
explaining: the cascade goes further only when the content calls for it.

Before:

> Replaces the opening page(s) of a PDF, or prepends a new page 1, using a
> local PNG or JPEG image.

After:

> When a book's cover is a scanned page, page 1 carries it at the wrong size
> or the wrong aspect ratio. `replace-cover` swaps those opening
> pages for a clean image, or inserts a new page 1 when the original cover is
> content you want to keep.

The lede states only what the page can support. Do not promise a workflow the
command does not have.

### 2. Sentence variety

The corpus averages 14.8 words per sentence, with almost nothing above 25.
Alternate short declaratives with longer sentences that develop a
qualification. A paragraph of five sentences should not have five subjects of
the same shape.

Avoid runs of article openers ("The X. A Y. The Z."). If two consecutive
sentences start the same way, rewrite the second to start from the thing they
share, from a condition, or from a verb.

### 3. Named relations

Connect sentences with the relation between them: because, so, which means,
unless, after, instead. Do not add a connective that is not true to the
content, and do not append one mechanically.

Before:

> Encrypted input is refused. Signed input is refused unless
> `--invalidate-signatures` is set.

After:

> Encrypted input is refused outright, and signed input is refused too unless
> `--invalidate-signatures` is set, because the write invalidates the
> signature.

### 4. Actors and verbs

Prefer a human or a component as the subject over an abstract noun. Say who
does what.

Before:

> Table detection can be slow on large pages, so `--no-tables` skips it.

After:

> On large pages table detection can be slow, so `--no-tables` tells the
> command to skip it.

Avoid attributing intent to a command. "The command favors precision" is a
rare case that earns it because the page then shows what precision means.

### 5. Paragraph topics

A paragraph makes one point and develops it. The first sentence states the
point, and the sentences after it explain what follows, give an instance, or
qualify it. Do not serialize unrelated facts into consecutive sentences just
because they are true. If a paragraph has no subject beyond "facts about this
command", split it into a list.

### 6. Table discipline

A table cell holds one lookup value: a definition, a type, or a default.
Arguments, warnings, and multi-sentence reasoning belong in prose below the
table, not inside a cell.

Use parallel phrasing across rows. Every row answers the same question as its
header.

### 7. Single source per fact

Each payload has one home. Schemas, field tables, and the canonical JSON
examples are in `json-contracts.md`. A command page shows one usage example and links
to the contract for the full shape. Do not repeat a boilerplate sentence on
six pages when one reference page can own it.

### 8. Term definitions

The first use of a term on a page either links to its definition or carries a
short gloss. A page that never links the glossary must not use its terms.
A coined system term gets a concept page, and the glossary links to it.
Ledger, manifest, and snapshot are examples.

A gloss is not a definition until it says what the thing is, what it contains,
and why it exists. Naming the storage format is not enough.

Before:

> The ledger is JSON Lines and is appended under a lock.

After:

> The ledger is the run's record of completed stages: an append-only JSON
> Lines file, one record per stage, appended under a lock. `--resume` reads it
> to skip work that is done, while the cache stores the outputs it rebuilds
> from.

### 9. Voice boundaries

| Place | Allowed |
| :--- | :--- |
| Index and README | Warm, direct, a wry aside |
| Page ledes | A concrete image or a dry aside, one per page at most |
| Section intros | Plain explanation, occasional humor when it clarifies |
| Example captions | Light |
| Option and payload tables | None. Strict reference |
| Error and contract pages | None, except a human sentence in the intro |

The cure for dryness is explanation, not jokes. A page that feels dry is
withholding context, and a joke cannot replace it. Whimsy is a seasoning. A joke
that costs precision or adds a sentence of no information is cut.

### 10. Sections for the reader

Name a section after the question it answers, not after the component
involved. "Resuming interrupted work" is a better heading than "Budget and
ledger". Keep one purpose per section, and let the mechanism follow the purpose
instead of organizing the page.

## Errors

A page fails the standard when any of these is true.

- A term is used with no definition or link on first use.
- A coined term's definition stops at its file format.
- A payload is duplicated from the contract.
- The page opens with a definition instead of a problem.
- The command's name is never connected to the concept it names.
- Three or more sentences of the same shape run together in one paragraph.
- An argument appears inside a table cell.

## Edge cases

- Legacy JSON keys (`output_file`, `lang`, `input`) are contract names. Quote
  them exactly and do not "fix" them in prose.
- Command names, flags, and file paths stay in code font inside sentences.
- Quoted material keeps its original punctuation.
- A page that must be short (a one-command page like `restore`) still gets a
  full lede. Length is not an excuse for a fragment.

## Test plan

1. `check-doc-style.py` reports no blocking findings on the changed pages.
2. The review checklist below, applied by a second reader.
3. The benchmark page (`cascade.md`) is approved before the rest is rewritten.
4. `zensical build --strict` passes.

### Review checklist

- Does the lede start from a reader problem?
- Is every coined term defined or linked at first use?
- Does any paragraph run three sentences of the same shape?
- Is any fact stated twice on the page, or once here and once in the contract?
- Does every table cell stay a lookup entry?
- Is there at least one sentence longer than 25 words that earns its length?
- Does a first-time reader learn what the command is for, what its name
  means, and what each coined term contains and why it exists?
- Would a reader who has never seen calpdf follow the page?

## Open questions

- Canonical name for the outline: is "outline" right, with "bookmark" as the
  alias, or the reverse?
- Where do concept pages live: `docs/concepts/` on the site, or inside the
  glossary as longer entries?
- Which pages carry the first concept pages: model, cascade, corrections,
  library?