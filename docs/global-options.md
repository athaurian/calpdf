# Global options

Pass global flags before the subcommand name:

```bash
calpdf [GLOBAL OPTIONS] COMMAND [ARGS]...
```

| Option            | Description                                                                                                                                                                                                                                                                            |
| :---------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-q`, `--quiet`   | Suppress status messages and progress output. Warnings and errors are still printed, as is machine-readable JSON written to stdout (such as `info --format json`, `export-toc`, `audit-toc --format json`, `enrich-toc`, `link-refs`, and `ocr`), so shell pipelines continue to work. |
| `--no-color`      | Disable ANSI color formatting in terminal output.                                                                                                                                                                                                                                      |
| `-v`, `--version` | Print the `calpdf` version and exit.                                                                                                                                                                                                                                                   |

## Shell completion

Install or inspect tab-completion scripts for your current shell (`bash`, `zsh`, `fish`, or `powershell`):

```bash
calpdf --install-completion
calpdf --show-completion
```
