# Glossary

This page defines terms the guides use but don't explain. Each definition stands
on its own. The reference column links to a reliable external source or to the
calpdf page that covers the term in context.

## PDF structure and pages

| Term                                        | Meaning                                                                                                                                                 | Reference                                                                      |
| :------------------------------------------ | :------------------------------------------------------------------------------------------------------------------------------------------------------ | :----------------------------------------------------------------------------- |
| <a id="physical-page"></a>physical page     | The 1-indexed position of a page in the PDF file, independent of the number printed on it.                                                              | [export-toc](../commands/export-toc.md)                                           |
| <a id="printed-page"></a>printed page       | The page number printed in a book's margin or table of contents. It can use roman numerals, restart per chapter, or lag the physical page by an offset. | [enrich-toc](../commands/enrich-toc.md)                                           |
| <a id="page-label"></a>page label           | A PDF display number assigned to a page range through `/PageLabels`, such as `i`-`xii` for front matter and `1`-`n` for the body.                       | [Page numbering](https://en.wikipedia.org/wiki/Page_numbering)                 |
| <a id="mediabox"></a>MediaBox               | The page boundary that defines the full physical page size.                                                                                             | [Page commands](../commands/pages.md)                                             |
| <a id="cropbox"></a>CropBox                 | The visible page region, usually equal to or smaller than the MediaBox.                                                                                 | [Page commands](../commands/pages.md)                                             |
| <a id="pdf-point"></a>PDF point             | The PDF coordinate unit, 1/72 inch. A US Letter page is 612 by 792 points.                                                                              | [Point (typography)](https://en.wikipedia.org/wiki/Point_%28typography%29)     |
| <a id="outline"></a>outline                 | The PDF's hierarchical bookmark tree, stored separately from the page text. `export-toc` reads it and `apply-toc` replaces it.                          | [export-toc](../commands/export-toc.md)                                           |
| <a id="link-annotation"></a>link annotation | A PDF object that makes a rectangle on a page clickable and points at a destination.                                                                    | [link-refs](../commands/link-refs.md)                                             |
| <a id="destination"></a>destination         | The target of a link or bookmark, such as a page plus view coordinates (`/XYZ`).                                                                        | [link-refs](../commands/link-refs.md)                                             |
| <a id="linearization"></a>linearization     | A PDF layout that lets a reader show the first page before the whole file arrives.                                                                      | [qpdf linearization](https://qpdf.readthedocs.io/en/stable/linearization.html) |
| <a id="icc-profile"></a>ICC profile         | An embedded description of a color space, used to reproduce colors on another device.                                                                   | [ICC profile](https://en.wikipedia.org/wiki/ICC_profile)                       |
| <a id="structure-tree"></a>structure tree   | The accessibility tag tree in a tagged PDF, which screen readers use to expose reading order and roles.                                                 | [PDF/UA](https://en.wikipedia.org/wiki/PDF/UA)                                 |
| <a id="xmp"></a>XMP metadata                | XML metadata embedded in a PDF, containing title, author, and keyword fields among others.                                                              | [XMP](https://en.wikipedia.org/wiki/Extensible_Metadata_Platform)              |

## Table of contents extraction

| Term                                                    | Meaning                                                                                                                                         | Reference                                                                                      |
| :------------------------------------------------------ | :---------------------------------------------------------------------------------------------------------------------------------------------- | :--------------------------------------------------------------------------------------------- |
| <a id="printed-toc"></a>printed ToC                     | The table of contents printed in the book itself, as opposed to the PDF outline.                                                                | [enrich-toc](../commands/enrich-toc.md)                                                           |
| <a id="dot-leader"></a>dot leader                       | The row of dots between a ToC title and its page number.                                                                                        | [Leader](https://en.wikipedia.org/wiki/Leader_%28typography%29)                                |
| <a id="running-margin"></a>running margin               | A header or footer repeated on each page, which can carry the page number.                                                                      | [Running head](https://en.wikipedia.org/wiki/Running_head)                                     |
| <a id="front-matter"></a>front matter                   | The pages before the body, numbered with roman numerals when the book keeps a separate front-matter sequence.                                   | [Front matter](https://en.wikipedia.org/wiki/Front_matter)                                     |
| <a id="roman-to-arabic-reset"></a>roman-to-arabic reset | The point where front-matter numbering (`i`, `ii`) switches to body numbering (`1`, `2`).                                                       | [enrich-toc](../commands/enrich-toc.md)                                                           |
| <a id="page-mapping"></a>page mapping                   | The function from printed page numbers to physical pages, built from page labels or margin numbers.                                             | [enrich-toc](../commands/enrich-toc.md)                                                           |
| <a id="offset-segment"></a>offset segment               | A contiguous set of pages that share one printed-to-physical offset.                                                                            | [enrich-toc](../commands/enrich-toc.md)                                                           |
| <a id="lis"></a>longest increasing subsequence          | The longest run of entries that keeps increasing in order, used here to find the real page-number column among OCR noise.                       | [Longest increasing subsequence](https://en.wikipedia.org/wiki/Longest_increasing_subsequence) |
| <a id="dice"></a>Dice similarity                        | A string-similarity score over shared character trigrams, used to match a printed ToC title to a heading.                                       | [Dice coefficient](https://en.wikipedia.org/wiki/S%C3%B8rensen%E2%80%93Dice_coefficient)       |
| <a id="skeleton"></a>skeleton                           | The part of a ToC's structure implied by its numbering and indent bands, from which the global hierarchy pass repairs levels.                   | [enrich-toc](../commands/enrich-toc.md)                                                           |
| <a id="sentinel"></a>sentinel                           | A structural entry such as `Preface` or `Index` at a document boundary, anchored to the top chapter level so it never nests under a subsection. | [enrich-toc](../commands/enrich-toc.md)                                                           |

## Confidence and calibration

| Term                                              | Meaning                                                                                                                                                                                                          | Reference                                                                           |
| :------------------------------------------------ | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------------------- |
| <a id="provenance"></a>provenance                 | The source evidence behind a proposed entry, such as a reconciled printed ToC line, a line-matched (snapped) ToC entry, or a detected body heading. Entries are grouped into tiers by provenance before scoring. | [enrich-toc](../commands/enrich-toc.md)                                                |
| <a id="calibration-bucket"></a>calibration bucket | A coarse feature bucket inside a provenance tier, carrying an empirical precision estimate.                                                                                                                      | [enrich-toc](../commands/enrich-toc.md)                                                |
| <a id="confidence"></a>confidence                 | The estimated precision of an entry, between 0 and 1, used by `--min-confidence` to prune.                                                                                                                       | [enrich-toc](../commands/enrich-toc.md)                                                |
| <a id="level-confidence"></a>level confidence     | The estimated reliability of an entry's nesting depth, between 0 and 1, never used to prune.                                                                                                                     | [enrich-toc](../commands/enrich-toc.md)                                                |
| <a id="dev-split"></a>dev split                   | The subset of evaluation books used to fit and compare models. Published benchmark numbers use the full corpus instead.                                                                                          | [enrich-toc](../commands/enrich-toc.md)                                                |
| <a id="cross-validation"></a>cross-validation     | Fitting a model on part of the data and scoring it on the part left out, repeated over folds.                                                                                                                    | [Cross-validation](https://en.wikipedia.org/wiki/Cross-validation_%28statistics%29) |

## Text extraction and OCR

| Term                                    | Meaning                                                                                                              | Reference                                                                                    |
| :-------------------------------------- | :------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------------- |
| <a id="text-layer"></a>text layer       | The text stored inside a PDF alongside the page images. Scanned books can lack one or carry an OCR-generated one.    | [ocr](../commands/ocr.md)                                                                       |
| <a id="ocr"></a>OCR                     | Optical character recognition, turning a rendered page image into text.                                              | [Optical character recognition](https://en.wikipedia.org/wiki/Optical_character_recognition) |
| <a id="dpi"></a>DPI                     | Dots per inch, the raster render resolution used for cover images (`replace-cover`) or PDF pages before OCR (`ocr`). | [Dots per inch](https://en.wikipedia.org/wiki/Dots_per_inch)                                 |
| <a id="language-data"></a>language data | The trained recognition files for a language, installed separately from `tesseract` and selected with `--lang`.      | [Tesseract data files](https://tesseract-ocr.github.io/tessdoc/Data-Files.html)              |

## Forms

| Term                          | Meaning                                                                                                | Reference                  |
| :---------------------------- | :----------------------------------------------------------------------------------------------------- | :------------------------- |
| <a id="acroform"></a>AcroForm | The PDF form dictionary that holds interactive field definitions and values.                           | [Forms](../commands/forms.md) |
| <a id="xfa"></a>XFA           | XML Forms Architecture, an XML-based form format inside a PDF. calpdf reports it but does not fill it. | [Forms](../commands/forms.md) |

## Book identifiers

| Term                                        | Meaning                                                                   | Reference                                                                                                    |
| :------------------------------------------ | :------------------------------------------------------------------------ | :----------------------------------------------------------------------------------------------------------- |
| <a id="asin"></a>ASIN                       | Amazon Standard Identification Number, used to look up a cover on Amazon. | [Amazon Standard Identification Number](https://en.wikipedia.org/wiki/Amazon_Standard_Identification_Number) |
| <a id="isbn"></a>ISBN                       | International Standard Book Number, used to look up a cover by edition.   | [ISBN](https://en.wikipedia.org/wiki/ISBN)                                                                   |
| <a id="open-library-id"></a>Open Library ID | An identifier for a work or edition in Open Library, such as `OL123W`.    | [Open Library API](https://openlibrary.org/developers/api)                                                   |

## Command-line conventions

| Term                                          | Meaning                                                                                                                                                                                                                                                                                                  | Reference                                       |
| :-------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :---------------------------------------------- |
| <a id="in-place-command"></a>in-place command | A command that writes its result over the input file instead of a new path: `replace-cover`, `set-cover`, `apply-toc`, and `optimize` without `-o`, plus `link-refs`, `ocr`, `rotate-pages`, `crop-pages`, and `fill-form` with `--in-place` (or with `-o` / `--pdf-output` pointing to the input file). | [Backup behavior](backup-behavior.md) |
| <a id="error-code"></a>error code             | A stable `CALPDF-Exxx` identifier in an error envelope, such as `CALPDF-E002`.                                                                                                                                                                                                                           | [Errors](errors.md)                   |
| <a id="bak-baseline"></a>`.bak` baseline      | The backup file that `--from-backup` reads in `replace-cover`, `set-cover`, `optimize`, and `link-refs`, so an experiment starts from the unmodified original.                                                                                                                                           | [Backup behavior](backup-behavior.md) |

## calpdf workflow terms

| Term | Meaning | Reference |
| :--- | :--- | :--- |
| <a id="ledger"></a>ledger | In `cascade`, an append-only JSON Lines record of completed stages, appended under a lock. It records what has finished, while the cache stores the outputs, so `--resume` can continue an interrupted run. | [cascade](../commands/cascade.md) |
| <a id="manifest"></a>manifest | In `library`, the planned findings for a snapshot. It carries the hash that `apply` re-checks before writing and re-pins after a verified write. | [library](../commands/library.md) |
| <a id="snapshot"></a>snapshot | In `library`, the read-only capture of a Calibre library that `scan` writes: one record per book with metadata, formats, hashes, and outline statistics. | [library](../commands/library.md) |
| <a id="manifest-pin"></a>manifest pin | The hash in a library manifest that ties it to the snapshot it was planned from. | [library](../commands/library.md#apply) |
| <a id="routing-tier"></a>routing tier | The ceiling on the stages a `cascade` run may use: `local`, `balanced`, or `cloud`. | [cascade](../commands/cascade.md) |
| <a id="correction-workdir"></a>correction workdir | The `.calpdf/<stem>/` directory beside a PDF that contains its correction history: the base extraction, the current document, the patch and event logs, and the chain snapshot. | [Corrections](../commands/corrections.md) |
| <a id="patch"></a>patch | An immutable JSON record of typed operations with exact before and after values. Applying one produces a new document state. | [Corrections](../commands/corrections.md) |
| <a id="patch-chain"></a>patch chain | The ordered history of applied patches and status events, rebuilt from the logs and snapshotted in `chain.json`. | [Corrections](../commands/corrections.md) |
| <a id="staging-directory"></a>staging directory | The temporary directory where `split-pages` writes every part before renaming it into place. | [Page commands](../commands/pages.md#split-pages) |

## Calibre

| Term                                        | Meaning                                                                        | Reference                                       |
| :------------------------------------------ | :----------------------------------------------------------------------------- | :---------------------------------------------- |
| <a id="calibre"></a>Calibre                 | A free ebook manager for organizing a book collection.                         | [calibre-ebook.com](https://calibre-ebook.com/) |
| <a id="calibre-library"></a>Calibre library | A directory Calibre manages, containing `metadata.db` and one subdirectory per book. | [Calibre plugin](../calibre.md)                    |
