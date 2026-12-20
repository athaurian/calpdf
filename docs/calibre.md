# Calibre plugin

[Calibre](https://calibre-ebook.com/) is a free ebook manager that organizes books inside a [Calibre library](reference/glossary.md#calibre-library), a managed directory containing `metadata.db` alongside one subdirectory per book.

If you manage your PDFs in Calibre, leaving the application for a terminal every time you want to replace a cover or repair a [bookmark tree](reference/glossary.md#outline) is tedious. [`calibre-calpdf`](https://github.com/athaurian/calibre-calpdf) brings `calpdf` into Calibre as a dialog, letting you run those operations directly on whichever book is selected in your library.

Rather than reimplementing `calpdf`'s logic, the plugin acts as a graphical front end over the same underlying commands. Edits behave the same way whether you trigger them from the dialog or from the terminal.

<figure class="screenshot">
  <img src="https://raw.githubusercontent.com/athaurian/calibre-calpdf/main/docs/screenshots/contents.png" alt="The CalPDF dialog on the Contents tab, showing a book's bookmarks as a tree.">
</figure>

## Dialog to CLI mapping

Each tab in the plugin corresponds to one or more `calpdf` commands:

| Plugin tab   | Equivalent `calpdf` command                                                                                                            |
| :----------- | :------------------------------------------------------------------------------------------------------------------------------------- |
| **Info**     | [`calpdf info`](commands/info.md)                                                                                                      |
| **Cover**    | [`calpdf replace-cover`](commands/replace-cover.md) and [`calpdf set-cover`](commands/replace-cover.md#download-and-apply-in-one-step) |
| **Contents** | [`calpdf export-toc`](commands/export-toc.md) and [`calpdf apply-toc`](commands/apply-toc.md)                                          |
| **Optimize** | [`calpdf optimize`](commands/optimize.md)                                                                                              |
| **Backup**   | [`calpdf restore`](commands/restore.md)                                                                                                |

The dialog separates read-only inspection from actions that modify the file. For example, the **Info** tab displays document metadata and backup status without touching the PDF:

<figure class="screenshot">
  <img src="https://raw.githubusercontent.com/athaurian/calibre-calpdf/main/docs/screenshots/info.png" alt="The CalPDF dialog on the Info tab, showing pages, page size, file size, version, and backup status.">
  <figcaption>The Info tab only reads the PDF and never writes to it.</figcaption>
</figure>

The **Cover** tab lets you review a change before it lands: you can preview the selected image and choose whether it replaces the first page or inserts a new cover page ahead of it:

<figure class="screenshot">
  <img src="https://raw.githubusercontent.com/athaurian/calibre-calpdf/main/docs/screenshots/cover.png" alt="The CalPDF dialog on the Cover tab, with an image file selected and placement options.">
  <figcaption>The Cover tab shows a preview of the image before it replaces the first page or adds a new cover page.</figcaption>
</figure>

## Shared backups

Because the plugin delegates directly to `calpdf`, both interfaces share the same `book.pdf.bak` backup file. A change made through Calibre can be undone from the CLI with `calpdf restore`, and an edit made from the terminal can be restored from the **Backup** tab without creating competing backup files.

See [Backup behavior](reference/backup-behavior.md) for details on how [`.bak` baselines](reference/glossary.md#bak-baseline) work.

## Python environment and platform requirements

Unlike wrappers that invoke a standalone executable from your `PATH`, the plugin imports `calpdf` directly inside Calibre's own Python process. This architecture imposes two setup constraints:

- **Do not install `calpdf` with `uv tool install`:** `uv tool install` places the package inside an isolated virtual environment that Calibre's Python runtime cannot see. Instead, install `calpdf` into the same Python environment that Calibre uses (for example, through [`calpdf-git`](https://github.com/athaurian/forge#setup) on Arch Linux, as described in [Installation](installation.md)).
- **Linux only:** Calibre builds for Windows and macOS bundle an isolated Python runtime with no documented way to install third-party packages into it.

For build, installation, and development instructions, see the [`calibre-calpdf` repository](https://github.com/athaurian/calibre-calpdf).
