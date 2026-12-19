# Forms

Two commands read and fill the [AcroForm](../reference/glossary.md#acroform) fields of a PDF. `form-fields` lists
every field with its type, value, and page, plus any options and child widgets.
`fill-form` applies a JSON object of values and writes a new PDF or replaces the
input in place.

[XFA](../reference/glossary.md#xfa) forms are not supported. `form-fields` reports them, and `fill-form`
refuses them.

```bash
# List fields as JSON
calpdf form-fields forms.pdf

# Human-readable field list
calpdf form-fields forms.pdf --format text

# Fill fields into a new file
calpdf fill-form forms.pdf --data values.json --output filled.pdf

# Fill in place, keeping forms.pdf.bak
calpdf fill-form forms.pdf --data values.json --in-place

# Fill and remove the form, stamping each appearance onto the page
calpdf fill-form forms.pdf --data values.json --output flat.pdf --flatten
```

## Field types

| Type        | PDF name | Value in JSON                                      |
| :---------- | :------- | :------------------------------------------------- |
| `text`      | `/Tx`    | String                                             |
| `checkbox`  | `/Btn`   | `true`, `false`, or a state name such as `/Yes`    |
| `radio`     | `/Btn`   | A state name such as `/Yes` (leading `/` optional) |
| `choice`    | `/Ch`    | String, or a list of strings when multi-select     |
| `signature` | `/Sig`   | Not fillable                                       |
| `button`    | `/Btn`   | Not fillable                                       |
| `unknown`   | Other    | Not fillable                                       |

A radio group is reported as one field. Its `kids` entry lists the widget
states, and `options` lists every state including `/Off`.

## Options

`form-fields`:

| Option                        | Default | Description                                       |
| :---------------------------- | :------ | :------------------------------------------------ |
| `-f`, `--format [json\|text]` | `json`  | Output format                                     |
| `--password-file PATH`        | None    | File containing the password for an encrypted PDF |

`fill-form`:

| Option                        | Default  | Description                                       |
| :---------------------------- | :------- | :------------------------------------------------ |
| `--data PATH`                 | Required | JSON object mapping field names to values         |
| `-o`, `--output PATH`         | None     | Write the filled PDF to this path                 |
| `--overwrite`                 | Off      | Replace an existing output file.                  |
| `--decrypt-in-place`          | off      | Write in place to an encrypted PDF                |
| `--invalidate-signatures`     | off      | Fill a signed PDF, invalidating its signatures    |
| `--in-place`                  | off      | Replace the input file and keep a `.bak` backup   |
| `--flatten`                   | off      | Stamp appearances and remove the form             |
| `--password-file PATH`        | None     | File containing the password for an encrypted PDF |
| `-f`, `--format [json\|text]` | `json`   | Output format                                     |

Pass either `--output` or `--in-place`, not both, and an `--output` that names
the input file is treated as an in-place write. An existing output file is
refused unless `--overwrite` is passed or the path is the input file.

An encrypted input is decrypted on read. Writing to `--output` is allowed and
produces an unencrypted copy. An in-place write would replace the encrypted PDF
with an unencrypted one, so it is refused unless `--decrypt-in-place` is
passed. The `.bak` backup keeps the encrypted original. A digitally signed
input is refused unless `--invalidate-signatures` is passed, because filling
the form changes the signed bytes.

## Filling rules

`fill-form` validates the whole data file before it writes anything:

- Every name must match a field in the PDF.
- Every value must match the field type. Text and choice fields take strings,
  checkboxes take booleans or state names, and radio groups take a state name
  that exists in the group.
- Choice values have to be present in `/Opt`, unless the field is an editable
  combo box.
- Signature fields are refused.
- Read-only fields are skipped with a warning.
- Required fields that are left empty produce a warning, not an error.

The values are written with `pypdf`, which regenerates the appearance streams
for text and choice fields. The file is then saved atomically through a
temporary file in the destination directory.

`--flatten` stamps each widget appearance onto its page and removes the widget
annotations and the `/AcroForm` entry. It refuses when a widget has no
appearance stream, which is common for signature fields. Fill or remove those
fields first.

## Encryption

Both commands accept `--password-file`, a file that contains the password with
an optional trailing newline. No option takes a literal password on the
command line, and `fill-form` writes the filled output without encryption and
reports that in `warnings`.

## Output

`form-fields` prints one record per field:

```json
{
  "schema_version": 1,
  "file": "/abs/forms.pdf",
  "pages": 2,
  "xfa": false,
  "fields": [
    {
      "name": "name",
      "type": "text",
      "value": "Alice",
      "default_value": "",
      "options": [],
      "read_only": false,
      "required": true,
      "page": 1,
      "kids": [],
      "flags": 2
    },
    {
      "name": "color",
      "type": "radio",
      "value": "/Red",
      "default_value": null,
      "options": ["/Off", "/Red", "/Blue"],
      "read_only": false,
      "required": false,
      "page": 1,
      "kids": [
        { "name": "/Red", "page": 1, "value": "/Red" },
        { "name": "/Blue", "page": 1, "value": "/Off" }
      ],
      "flags": 32768
    }
  ],
  "warnings": []
}
```

`fill-form` prints the applied values and skipped fields. Warnings and write
details follow:

```json
{
  "schema_version": 1,
  "file": "/abs/forms.pdf",
  "applied": { "name": "Bob", "agree": "/Yes" },
  "skipped": [{ "name": "locked", "reason": "read-only" }],
  "warnings": ["Field 'locked' is read-only and was skipped."],
  "output": "/abs/filled.pdf",
  "in_place": false,
  "backup": null,
  "flattened": false,
  "encrypted": false
}
```

`applied` reports the PDF value that was written, not the JSON input. A
checkbox set to `true` is reported as its on state, such as `/Yes`. For an
in-place write, `backup` is the path to the `.bak` file (see
[Backup behavior](../reference/backup-behavior.md)).

## Related

Use [`info`](info.md) to check the page count before filling, and
[`apply-toc`](apply-toc.md) to edit bookmarks in the same file.
