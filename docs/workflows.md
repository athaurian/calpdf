# Workflows

A command reference explains what each command does in isolation, but working with a PDF rarely begins and ends with a single command. Most tasks follow a cycle that looks something like this:

1. Inspect the document.
2. Produce or edit an intermediate artifact.
3. Verify the result.
4. Write the changes back to disk only after that.

The workflows below bring `calpdf` commands together into practical sequences, arranged in the order you would typically execute them.

## Repairing a book's bookmarks

Before editing a PDF's outline, check how much of it is usable. `audit-toc` measures bookmark coverage and helps you decide whether the outline needs to be rebuilt or merely adjusted.

If coverage is sparse or missing altogether, generate a candidate outline with `enrich-toc`. Review and adjust the resulting JSON, then write it back to the PDF:

```bash
calpdf audit-toc book.pdf
calpdf enrich-toc book.pdf -o toc.json
# inspect and edit toc.json as needed
calpdf apply-toc book.pdf toc.json
```

If the existing outline is mostly accurate and only needs targeted fixes, export it directly instead of rebuilding it from scratch:

```bash
calpdf export-toc book.pdf -o toc.json
# edit toc.json
calpdf apply-toc book.pdf toc.json
```

In both paths, `apply-toc` validates every entry before writing, so a malformed edit fails without modifying the PDF.

Separately, `link-refs` turns page and chapter references inside the body text into clickable internal links. It resolves them against the outline first, then against detected headings, and writes only with `-o` or `--in-place`.

## Making a scanned book searchable

By default, `ocr` reads a scanned PDF and reports the recognized text per page without modifying the file. While useful for quick inspection, downstream commands cannot use that text until it lives inside the PDF itself.

Writing a searchable PDF with `--pdf-output` embeds the recognized text layer so the document can be searched and linked like a native PDF:

```bash
calpdf ocr scanned.pdf --pdf-output searchable.pdf

calpdf search searchable.pdf --query "chapter"
calpdf link-refs searchable.pdf -o linked.pdf
```

If you need page geometry or a typed document structure rather than raw text, `layout` and `model` can inspect the resulting file:

```bash
calpdf layout searchable.pdf
calpdf model searchable.pdf
```

## Reconciling a Calibre library

A Calibre library is a live directory managed by another application, so making unverified batch modifications is risky. `calpdf`'s library commands therefore separate observation from execution through a four-stage loop: **scan** and **plan** first, then **apply** and **report**.

Nothing is written to the library until `apply` runs. Even then, `apply` checks that the library still matches the snapshot used to build the manifest. If the library has changed in the meantime, `apply` refuses the stale manifest rather than acting on outdated assumptions.

```bash
# 1. Capture the current library state and generate a change plan
calpdf library scan --root /path/to/calibre --out snapshot.json
calpdf library plan --snapshot snapshot.json --out manifest.json

# 2. Preview a single book before applying changes
calpdf library apply --manifest manifest.json --id 42 --dry-run
calpdf library apply --manifest manifest.json --id 42

# 3. Summarize the results
calpdf library report --manifest manifest.json
```

`--id` takes a finding id or a Calibre book id, and it can be repeated. `report` reads the manifest, which `apply` re-pins after each verified write.

## Reviewing and correcting an extraction

Corrections in `calpdf` are stored as an immutable history of patches in a work directory beside the PDF, leaving the original extraction intact.

A typical correction cycle starts by inspecting the current state of the document, recording a patch, and applying it. If the patch was authored by a model rather than a human, it must be accepted through `review` before `patch --apply` will execute it. Once the document is in its final state, mark it as approved:

```bash
calpdf patch book.pdf --diff
calpdf patch book.pdf --patch fix.json

calpdf review .calpdf/book --accept patch-0002-9b1c0d2e
calpdf patch book.pdf --apply patch-0002-9b1c0d2e

calpdf review .calpdf/book --approve
```

`patch` takes the PDF, or an existing workdir, while `review` takes the workdir itself at `.calpdf/<stem>`.

## Adding or replacing a cover

Cover management can be handled as separate steps or as a single combined operation, depending on where the cover image comes from.

To fetch a cover by identifier (such as an ISBN), pull an existing cover out of a PDF, or apply a local image file, use the individual commands:

```bash
calpdf dl-cover 9780387967875
calpdf extract-cover book.pdf
calpdf replace-cover book.pdf cover.jpg
```

Both cover commands choose `.jpg` or `.png` from the image data, and `dl-cover` accepts an ASIN, an ISBN-10 or ISBN-13, or an Open Library ID.

If you want to download a cover by identifier and apply it to the book without managing an intermediate image file, `set-cover` handles both steps at once:

```bash
calpdf set-cover book.pdf 9780387967875
```

## Undoing an in-place edit

Whenever a `calpdf` command modifies a PDF in place, it preserves a `.bak` backup beside the file. If an edit does not turn out as expected, `restore` reverts the PDF to that baseline.

Run a dry run first to confirm what will be restored, then apply the restore:

```bash
calpdf restore book.pdf --dry-run
calpdf restore book.pdf
```
