# Global options

Pass global flags before the subcommand name:

```bash
calpdf [GLOBAL OPTIONS] COMMAND [ARGS]...
```

| Option            | Description                                                                                                                                                                                                                                                                            |
| :---------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-q`, `--quiet`   | Suppress status messages and progress output. Warnings and errors are still printed, and machine-readable JSON written to stdout is never suppressed, so shell pipelines continue to work. |
| `--json-errors`   | Emit failures as a single JSON error envelope on stderr (see [JSON contracts](reference/json-contracts.md#error-envelope)). Can also be enabled with `CALPDF_JSON_ERRORS=1`. |
| `--no-color`      | Disable ANSI color formatting in terminal output.                                                                                                                                                                                                                                      |
| `-v`, `--version` | Print the `calpdf` version and exit.                                                                                                                                                                                                                                                   |

## Shell completion

Install or inspect tab-completion scripts for your current shell (`bash`, `zsh`, `fish`, or `powershell`):

```bash
calpdf --install-completion
calpdf --show-completion
```
