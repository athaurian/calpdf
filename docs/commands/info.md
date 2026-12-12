# `info`

Displays a PDF's page count, specification version, and file size, plus its [bookmark count](../glossary.md#outline) (total and top-level) and page dimensions.

```bash
calpdf info book.pdf
calpdf info book.pdf --format json -o info.json
```

## Options

| Option                        | Default | Description                                                                                                                                                                        |
| :---------------------------- | :------ | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-f`, `--format [text\|json]` | `text`  | `text` prints a summary with the first five page sizes plus the count of remaining pages. `json` outputs machine-readable metadata including individual dimensions for every page. |
| `-o`, `--output PATH`         | stdout  | Write JSON output to `PATH`. Has no effect (and prints a warning) when `--format text` is active.                                                                                  |
