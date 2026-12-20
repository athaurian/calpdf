# `library`

Reconciles a Calibre library so every book gets complete metadata, a real cover, and a structured table of contents that matches the PDF.

This page assumes you already have a Calibre library. A Calibre library is a directory Calibre manages, containing `metadata.db` and one subdirectory per book. If you are new to Calibre, start with the [Calibre plugin](../calibre.md) page.

The library is the authority for curated metadata. A non-empty Calibre field is never overwritten by the PDF's embedded metadata.

```bash
calpdf library scan --root /path/to/calibre --out snapshot.json
calpdf library plan --snapshot snapshot.json --out manifest.json
calpdf library apply --manifest manifest.json --id 42 --dry-run
calpdf library apply --manifest manifest.json --id 42
calpdf library report --manifest manifest.json
calpdf library report --manifest manifest.json --json --out report.json
```

The four commands run one loop:

- **`scan`** is read-only.
- **`plan`** reads the library and writes only its manifest and staged covers. It is offline by default, and `--fetch-covers` is the only network access.
- **`apply`** is the only writer to the library.
- **`report`** prints a terminal table, or a JSON document with `--json`.

## Scan

`scan` opens `metadata.db` read-only and records one book record per book:

- Calibre metadata.
- Each stored format with its hash and page count.
- The encryption state, signed state, and embedded PDF metadata of each format.
- `cover.jpg` when present.
- Outline statistics from the same fields `audit-toc` reports, including sorted outline target pages.

A missing format file records `file missing` as its read error, and scan captures embedded metadata in that same parse instead of parsing each PDF twice for the outline statistics.

A format path that resolves outside the library root stops the scan with `LIBRARY_OUTSIDE_ROOT`. That is a safety boundary, not a data-quality issue.

## Plan

`plan` turns a snapshot into findings. Each finding records:

- The current value.
- The proposed value.
- A confidence.
- Evidence.
- A reversible action.

| Dimension | Condition                                                                                                            | Action            | Confidence |
| --------- | -------------------------------------------------------------------------------------------------------------------- | ----------------- | ---------- |
| metadata  | Title is empty                                                                                                       | `set_metadata`    | 0.9        |
| metadata  | Author list is empty                                                                                                 | `set_metadata`    | 0.8        |
| metadata  | Series is empty in Calibre but present in the PDF                                                                    | `set_metadata`    | 0.6        |
| metadata  | Series is set and its index is empty                                                                                 | `set_metadata`    | 0.5        |
| metadata  | No ISBN identifier in Calibre but present in the PDF                                                                 | `set_metadata`    | 0.6        |
| cover     | The stored cover is missing                                                                                          | `replace_cover`   | 0.9        |
| cover     | Stored cover is below the minimum and the candidate meets it or strictly improves the min-side with a different hash | `replace_cover`   | 0.7        |
| toc       | No outline and more than one page                                                                                    | `apply_toc`       | 0.7        |
| toc       | Low coverage or too few entries                                                                                      | `apply_toc`       | 0.5        |
| toc       | An outline with valid targets                                                                                        | `link_refs`       | 0.4        |
| integrity | A format file is missing                                                                                             | `flag_missing`    | 1.0        |
| integrity | Two books share a format hash                                                                                        | `flag_duplicate`  | 1.0        |
| integrity | The PDF is encrypted or has zero pages                                                                               | `flag_unreadable` | 1.0        |

### Snapshot input

`plan` reads the snapshot data before it touches a live PDF:

| Aspect       | Behavior                                                                                                                                                                                                                                                                                |
| :----------- | :-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Metadata     | `plan` uses embedded metadata captured at scan time as a signal. Older snapshots without it fall back to a live read after a sha256 check, which runs before any live PDF read for covers, outlines, or links.                                                                          |
| Field order  | Document info is checked first, then XMP fields. XMP elements match by local name, so the namespace prefix does not matter.                                                                                                                                                             |
| `--formats`  | Output-only filtering. Every stored format is still read and hashed for the record hash, and only the stored format records are filtered.                                                                                                                                               |
| Manifest pin | The snapshot is pinned by a hash of the database and every book record. A manifest keeps that hash, so a later library change makes `apply` refuse with `LIBRARY_MANIFEST_STALE`. After a verified write, `apply` re-pins the manifest itself, as step 10 in [Apply](#apply) describes. |

### Policy

- **Confidence gate:** findings below `--min-confidence` (default 0.5) are dropped and counted. Because `link_refs` reports confidence 0.4, its findings are dropped by default.
- **ToC thresholds:** `toc_min_coverage` defaults to 0.15 and `toc_min_entries` to 3.
- **Cover threshold:** `cover_min_pixels` defaults to 200.
- **Coverage:** unique outline targets divided by page count.
- **Metadata fields:** title and authors. Series and identifiers are included too.
- **Duplicate checking:** on by default.
- **Link detection during plan:** off by default.
- **ToC proposal:** outline statistics alone, through the internal enrich collector.

Only an empty title is filled. A file-stem title with a non-empty curated value is never overwritten.

### Links

- **Default:** link findings store the outline target count and target pages from the scan snapshot.
- **`--plan-links`:** runs the expensive text detection during plan and stores the exact resolved links in the finding. Apply then installs exactly those stored links.

### Covers

Plan stages cover candidates from page 1.

- **`--fetch-covers`:** plan fetches an online candidate with the Calibre `fetch-ebook-metadata` command first and uses the page 1 candidate as the fallback.
- **Embedded-image extraction:** takes the largest embedded image, or a render of page 1 when extraction fails.
- **Suppression:** equal or undersized candidates are suppressed.
- **Staged record:** the finding records the staged path and hash, so `apply` installs exactly the file that was reviewed.

## Apply

`apply` follows the ten steps below, and it requires an explicit selection of `--id` or `--all --yes`.

1. A lock keyed by the library root serializes concurrent runs. `library apply` holds one lock and scans once for a bulk run.
2. The manifest's snapshot hash is checked inside the lock against the scan taken under that lock. After each verified write the pin moves with the write, as step 10 describes.
3. A running `calibre-server` or Calibre GUI refuses the run with `LIBRARY_DB_LOCKED`. `--manage-service` asks for consent first. Stop sends SIGTERM to the captured server pids only and waits up to 30 seconds before SIGKILL with a 5 second wait. It does not run `systemctl stop`. Restart runs in a `finally` block through its `calibre-server` user unit when systemd runs it, with a health check until the unit reports active.
4. `calibredb check_library` runs before any write when `calibredb` is installed. Without `calibredb`, a metadata or cover write fails, and a ToC or link write proceeds with a warning that the check was skipped.
5. `metadata.db` is backed up from a read-only connection with the SQLite backup API and an integrity check, and the affected book file and cover get `.bak` copies under the scratch root.
6. The book must still match the recorded current value.
7. Metadata and cover writes use `calibredb`, and covers verify as decoded pictures against the staged candidate. ToC verification compares the staged outline with the plan before the atomic replace, and link verification compares final annotations with planned links after it.
8. The record is re-read and compared with the proposal, and a mismatch is `LIBRARY_VERIFY_FAILED`.
9. The database diff against the backup is recorded.
10. The result is appended to `applied.jsonl` beside the manifest. The manifest is re-pinned after a verified write.

### Signed PDFs

A digitally signed PDF refuses ToC and link writes by default. `--invalidate-signatures` allows the write and records `signature_invalidated` on the result.

Invalidating a signature is irreversible in the library file, so verify that an originals copy exists before using the flag. Apply checks a hash-verified backup copy of the signed file before replacement. The flag also requires explicit `find-*` `--id` selection and cannot combine with `--all`.

### Dry run

`--dry-run` runs read-only preflight instead, checking the manifest pin and the per-book current state, a staged cover hash, and signed or encrypted PDFs. It warns when `calibredb` is missing, when Calibre is running, and when a signed PDF with `--invalidate-signatures` would have its signature irreversibly invalidated. It writes nothing. It also takes no lock, never stops `calibre-server`, and never calls `calibredb`, even with `--manage-service`.

The `identifiers` field is merged, never replaced wholesale. `calibredb` treats the value as the whole dictionary, so apply reads the current map and merges before writing.

## Report

The terminal table groups findings by book and sorts by book and finding id, with current and proposed values, confidence, evidence, and status. Lines clip to the terminal width, and a truncation footer reports the clipped count, so the table stays readable on a narrow session. For JSON output, `--json` emits one document to stdout, while `--out FILE` forces JSON and writes it atomically to the file instead, and neither flag prints the table. The JSON document has `report_schema_version` 1 plus the manifest fields, with no duplicated rows array.

## Options and errors

Option defaults:

| Command  | Option                    | Default                                                          |
| -------- | ------------------------- | ---------------------------------------------------------------- |
| `scan`   | `--root`                  | `/data/media/calibre`, so pass your own library path             |
| `scan`   | `--out`                   | `library-snapshot.json`                                          |
| `scan`   | `--formats`               | all stored formats                                               |
| `plan`   | `--snapshot`              | required                                                         |
| `plan`   | `--out`                   | required                                                         |
| `plan`   | `--min-confidence`        | 0.5                                                              |
| `plan`   | `--fetch-covers`          | off                                                              |
| `plan`   | `--plan-links`            | off. Stores exact links for apply when on                        |
| `apply`  | `--manifest`              | required                                                         |
| `apply`  | `--id`                    | one finding per use, or `--all --yes` for bulk                   |
| `apply`  | `--dry-run`               | off                                                              |
| `apply`  | `--manage-service`        | off                                                              |
| `apply`  | `--invalidate-signatures` | off, requires explicit `--id` findings                           |
| `report` | `--json`                  | off                                                              |
| `report` | `--out`                   | stdout unless set. Forces JSON and writes atomically to the file |

Backups and staged files go under a scratch root outside the library. Set `CALPDF_SCRATCH` to store them elsewhere.

Error codes are documented in [Errors](../reference/errors.md#library-codes).
