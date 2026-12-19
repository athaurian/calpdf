# Errors

calpdf reports failures with an exit code and, in JSON mode, one error envelope. Every error has a stable code, and some codes carry a `detail.reason` that names the condition more precisely.

## Exit codes

| Code | Meaning                                                              |
| :--- | :------------------------------------------------------------------- |
| `0`  | Success.                                                             |
| `1`  | calpdf error. The error envelope is written when JSON errors are on. |
| `2`  | Typer usage error, such as an unknown option or a missing argument.  |

With `--json-errors` or `CALPDF_JSON_ERRORS=1`, both calpdf errors and usage errors write an envelope. A usage error keeps exit code `2` and uses `CALPDF-E002`. Without that mode, Typer reports usage errors as plain text.

`qpdf` also returns exit code `3` for a PDF it repaired and still wrote. calpdf accepts that code, and `--force` covers other errors.

## Error envelope

On failure, `--json-errors` (or the `CALPDF_JSON_ERRORS` environment variable set to `1`) writes one JSON object to stderr. The environment variable works without the CLI flag.

```json
{
  "schema_version": 2,
  "error": {
    "code": "CALPDF-E006",
    "message": "'qpdf' exited with status 8: damaged xref",
    "detail": { "exit_code": 8 }
  }
}
```

| Field            | Type    | Meaning                                  |
| :--------------- | :------ | :--------------------------------------- |
| `schema_version` | integer | Envelope version. `2` for this contract. |
| `error.code`     | string  | Stable code from the table below.        |
| `error.message`  | string  | Short human-readable description.        |
| `error.detail`   | object  | Context. May be empty.                   |

`error.detail` carries contextual information such as the file path, the tool name, and the tool exit code. For example, a timeout adds `timed_out`, while a refused overwrite produces a `CALPDF-E007` error with `detail.path` set to the existing file, `detail.overwrite` set to `false`, and `detail.reason` set to `exists`. Any unknown keys should be treated as additional context.

## Error codes

| Code          | Meaning                                                                          |
| :------------ | :------------------------------------------------------------------------------- |
| `CALPDF-E000` | Unclassified failure                                                             |
| `CALPDF-E001` | Input not found or not a file                                                    |
| `CALPDF-E002` | Invalid argument or page range                                                   |
| `CALPDF-E003` | Invalid or unreadable PDF                                                        |
| `CALPDF-E004` | Encrypted PDF: password required, wrong password, or encryption would be removed |
| `CALPDF-E005` | External tool missing                                                            |
| `CALPDF-E006` | External tool failed                                                             |
| `CALPDF-E007` | Write refused or write failed                                                    |
| `CALPDF-E008` | Validation error (ToC, form values)                                              |
| `CALPDF-E009` | Timeout or cancellation                                                          |

The document model, extraction cascade, and correction workflow map their domain codes to these wire codes. See [Domain code mapping](json-contracts.md#domain-code-mapping).

## `detail.reason`

Overloaded codes carry a `detail.reason` string so a front end can branch without parsing the message.

| Code          | `reason` values                                                                                                                                                                                                                                                                                                                                                                                                           |
| :------------ | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `CALPDF-E001` | `source_unreadable`                                                                                                                                                                                                                                                                                                                                                                                                       |
| `CALPDF-E002` | `page_range`, `usage`                                                                                                                                                                                                                                                                                                                                                                                                     |
| `CALPDF-E003` | `source_unsupported_mime`, `invalid_pdf`, `page_unreadable`                                                                                                                                                                                                                                                                                                                                                               |
| `CALPDF-E004` | `password_required`, `wrong_password`, `encryption_would_be_removed`                                                                                                                                                                                                                                                                                                                                                      |
| `CALPDF-E006` | `tool_failed`, `missing_language`                                                                                                                                                                                                                                                                                                                                                                                         |
| `CALPDF-E007` | `exists`, `signed`, `concurrent_modification`, `io_error`                                                                                                                                                                                                                                                                                                                                                                 |
| `CALPDF-E008` | `model_invalid`, `cascade_stage_failed`, `cascade_budget_exhausted`, `cascade_model_unavailable`, `cascade_ocr_unavailable`, `cascade_cache_corrupt`, `cascade_ledger_locked`, `cascade_plan_empty`, `patch_invalid`, `patch_stale_operation`, `patch_target_missing`, `patch_operation_invalid`, `patch_order_invalid`, `patch_chain_corrupt`, `model_base_mismatch`, `model_state_invalid`, `model_version_unsupported` |
| `CALPDF-E009` | `timeout`                                                                                                                                                                                                                                                                                                                                                                                                                 |

A missing value means the reason was not classified, so treat `reason` as optional.

## Library codes

The [`library`](../commands/library.md) group reports its own codes in the same envelope.

| Code                        | Condition                                                                                                                               |
| :-------------------------- | :-------------------------------------------------------------------------------------------------------------------------------------- |
| `LIBRARY_OUTSIDE_ROOT`      | A format path resolves outside the library root                                                                                         |
| `LIBRARY_MANIFEST_STALE`    | The library changed since the snapshot, or a re-pin failed                                                                              |
| `LIBRARY_DB_LOCKED`         | `calibre-server` or the GUI holds the database, or service consent is unavailable                                                       |
| `LIBRARY_NOT_FOUND`         | Book, finding, or file not found. The manifest or snapshot file is missing                                                              |
| `LIBRARY_INVALID_INPUT`     | Manifest or snapshot has unreadable JSON, an unsupported `schema_version`, or a malformed structure                                     |
| `LIBRARY_INVALID_ARGS`      | Invalid apply selection, such as `--all` with `--id` or signature invalidation without explicit finding IDs                             |
| `LIBRARY_CALIBREDB_FAILED`  | `calibredb` could not run or returned a failure outside `check_library`                                                                 |
| `LIBRARY_BATCH_FAILED`      | One or more findings failed during a batch apply                                                                                        |
| `LIBRARY_CALIBREDB_MISSING` | `calibredb` is not available for a metadata or cover write                                                                              |
| `LIBRARY_CHECK_FAILED`      | `calibredb check_library` reported errors, a `calibredb` field key or value contains a comma or colon, or an unreadable PDF was flagged |
| `LIBRARY_VERIFY_FAILED`     | The re-read record differs from the proposal                                                                                            |
| `LIBRARY_FORMAT_MISSING`    | A stored format file is missing                                                                                                         |
| `LIBRARY_DUPLICATE`         | Two books share a format hash                                                                                                           |
