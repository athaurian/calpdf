import json
import threading
import time
from pathlib import Path

import pikepdf
import pytest
import typer
from typer.testing import CliRunner

from calpdf import pages
from calpdf.common import lock_file_for
from calpdf.errors import CalpdfError
from calpdf.pages import parse_page_spec, parse_page_spec_groups

runner = CliRunner()

# Register only the page commands. The real registration is in cli.py,
# and this keeps the tests independent of concurrent edits there.
app = typer.Typer()
app.command("extract-pages")(pages.extract_pages)
app.command("merge-pages")(pages.merge_pages)
app.command("split-pages")(pages.split_pages)
app.command("rotate-pages")(pages.rotate_pages)
app.command("crop-pages")(pages.crop_pages)


def _make_pdf(
    path: Path,
    widths: list[float],
    *,
    height: float = 200,
    title: str | None = None,
    outline: list[tuple[str, int]] | None = None,
    labels: list[tuple[int, dict]] | None = None,
) -> Path:
    """Create a PDF whose page widths identify each page."""
    pdf = pikepdf.Pdf.new()
    for width in widths:
        pdf.add_blank_page(page_size=(width, height))
    if title is not None:
        pdf.docinfo["/Title"] = title
    if labels is not None:
        nums = pikepdf.Array()
        for index, entry in labels:
            nums.append(index)
            nums.append(pikepdf.Dictionary(entry))
        pdf.Root["/PageLabels"] = pikepdf.Dictionary({"/Nums": nums})
    if outline:
        with pdf.open_outline() as tree:
            for text, page_index in outline:
                tree.root.append(
                    pikepdf.OutlineItem(
                        text,
                        pikepdf.Array(
                            [pdf.pages[page_index].obj, pikepdf.Name("/Fit")]
                        ),
                    )
                )
    pdf.save(path)
    pdf.close()
    return path


def _make_encrypted(path: Path) -> Path:
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page(page_size=(100, 100))
    pdf.save(
        path,
        encryption=pikepdf.Encryption(owner="owner", user="user", R=6),
    )
    pdf.close()
    return path


def _widths(path: Path) -> list[float]:
    with pikepdf.open(path) as pdf:
        return [float(page.MediaBox[2]) - float(page.MediaBox[0]) for page in pdf.pages]


def _page_count(path: Path) -> int:
    with pikepdf.open(path) as pdf:
        return len(pdf.pages)


def _outline_page_numbers(path: Path) -> list[int]:
    with pikepdf.open(path) as pdf:
        page_map = {page.obj.objgen: index for index, page in enumerate(pdf.pages)}
        with pdf.open_outline() as outline:
            return [
                page_map[item.destination[0].objgen] + 1
                for item in outline.root
                if item.destination is not None
            ]


def _effective_labels(path: Path) -> list[tuple[str | None, str, int]]:
    with pikepdf.open(path) as pdf:
        return [
            (label.style, label.prefix, label.number)
            for label in pages.effective_page_labels(pdf)
        ]


def _rotations(path: Path) -> list[int]:
    with pikepdf.open(path) as pdf:
        return [int(page.obj.get("/Rotate", 0)) for page in pdf.pages]


def _crop_box(path: Path, index: int = 0) -> list[float]:
    with pikepdf.open(path) as pdf:
        return [float(value) for value in pdf.pages[index].obj["/CropBox"]]


class TestPageSpec:
    def test_ordered_list(self):
        assert parse_page_spec("3,1,2", 5) == [3, 1, 2]

    def test_closed_range_and_single(self):
        assert parse_page_spec("1-3,5", 6) == [1, 2, 3, 5]

    def test_open_range(self):
        assert parse_page_spec("4-", 6) == [4, 5, 6]

    def test_duplicates_are_kept(self):
        assert parse_page_spec("2,2,1", 3) == [2, 2, 1]

    def test_groups(self):
        assert parse_page_spec_groups("1-2,4", 5) == [[1, 2], [4]]

    @pytest.mark.parametrize("spec", ["", "x", "0", "6-4", "1,,2", "5"])
    def test_rejects_invalid_specs(self, spec: str):
        with pytest.raises(CalpdfError):
            parse_page_spec(spec, 4)


class TestExtractPages:
    def test_subset_in_order_with_duplicates(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "in.pdf", [101, 102, 103, 104])
        out = tmp_path / "out.pdf"
        result = runner.invoke(
            app,
            [
                "extract-pages",
                str(source),
                "--pages",
                "3,1,1",
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 0, result.output
        assert _widths(out) == [103, 101, 101]

    def test_extract_all(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "in.pdf", [101, 102, 103, 104])
        out = tmp_path / "all.pdf"
        result = runner.invoke(
            app,
            [
                "extract-pages",
                str(source),
                "--pages",
                "1-4",
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 0, result.output
        assert _widths(out) == [101, 102, 103, 104]

    def test_json_output(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "in.pdf", [101, 102])
        out = tmp_path / "out.pdf"
        result = runner.invoke(
            app,
            [
                "extract-pages",
                str(source),
                "--pages",
                "2,1",
                "--output",
                str(out),
                "--format",
                "json",
            ],
        )
        assert result.exit_code == 0, result.output
        payload = json.loads(result.stdout)
        assert payload["schema_version"] == 1
        assert payload["command"] == "extract-pages"
        assert payload["input"] == str(source)
        assert payload["output"] == str(out)
        assert payload["pages"] == 2
        assert payload["page_numbers"] == [2, 1]

    def test_missing_output_directory(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "in.pdf", [101])
        out = tmp_path / "missing" / "out.pdf"
        result = runner.invoke(
            app,
            [
                "extract-pages",
                str(source),
                "--pages",
                "1",
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 1
        assert "does not exist" in " ".join(result.output.split())

    def test_refuses_an_existing_output(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "in.pdf", [101, 102])
        out = tmp_path / "out.pdf"
        out.write_bytes(b"existing bytes")
        result = runner.invoke(
            app,
            ["extract-pages", str(source), "--pages", "1", "-o", str(out)],
        )
        assert result.exit_code == 1
        compact = " ".join(result.output.split())
        assert "already exists" in compact
        assert "--overwrite" in compact
        assert out.read_bytes() == b"existing bytes"

    def test_overwrites_with_the_flag(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "in.pdf", [101, 102])
        out = tmp_path / "out.pdf"
        out.write_bytes(b"existing bytes")
        result = runner.invoke(
            app,
            [
                "extract-pages",
                str(source),
                "--pages",
                "2",
                "-o",
                str(out),
                "--overwrite",
            ],
        )
        assert result.exit_code == 0, result.output
        assert _widths(out) == [102]

    def test_encrypted_input(self, tmp_path: Path):
        source = _make_encrypted(tmp_path / "locked.pdf")
        out = tmp_path / "out.pdf"
        result = runner.invoke(
            app,
            [
                "extract-pages",
                str(source),
                "--pages",
                "1",
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 1
        assert "encrypted" in result.output.lower()
        assert not out.exists()


class TestMergePages:
    def test_merges_pages_outlines_and_labels(self, tmp_path: Path):
        first = _make_pdf(
            tmp_path / "a.pdf",
            [101, 102, 103],
            title="Doc A",
            outline=[("A2", 1)],
            labels=[
                (0, {"/S": pikepdf.Name("/r")}),
                (2, {"/S": pikepdf.Name("/D"), "/St": 1}),
            ],
        )
        second = _make_pdf(
            tmp_path / "b.pdf",
            [201, 202],
            title="Doc B",
            outline=[("B1", 0)],
            labels=[(0, {"/S": pikepdf.Name("/r")})],
        )
        out = tmp_path / "merged.pdf"

        result = runner.invoke(
            app,
            [
                "merge-pages",
                str(first),
                str(second),
                "--output",
                str(out),
            ],
        )

        assert result.exit_code == 0, result.output
        assert _page_count(out) == 5
        with pikepdf.open(out) as pdf:
            assert str(pdf.docinfo["/Title"]) == "Doc A"
        assert _outline_page_numbers(out) == [2, 4]
        assert _effective_labels(out) == [
            ("/r", "", 1),
            ("/r", "", 2),
            ("/D", "", 1),
            ("/r", "", 1),
            ("/r", "", 2),
        ]

    def test_merge_one_input(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "a.pdf", [101, 102], title="Only")
        out = tmp_path / "copy.pdf"
        result = runner.invoke(app, ["merge-pages", str(source), "--output", str(out)])
        assert result.exit_code == 0, result.output
        assert _page_count(out) == 2
        with pikepdf.open(out) as pdf:
            assert str(pdf.docinfo["/Title"]) == "Only"

    def test_merge_drops_forms_and_widget_annotations(
        self, forms_pdf: Path, sample_pdf: Path, tmp_path: Path
    ):
        out = tmp_path / "merged.pdf"
        result = runner.invoke(
            app,
            ["merge-pages", str(forms_pdf), str(sample_pdf), "--output", str(out)],
        )

        assert result.exit_code == 0, result.output
        assert "Interactive forms were dropped during merge." in result.output
        assert "PageCopyWarning" not in result.output
        with pikepdf.open(out) as pdf:
            assert "/AcroForm" not in pdf.Root
            widgets = [
                annot
                for page in pdf.pages
                for annot in page.obj.get("/Annots", [])
                if annot.get("/Subtype") == pikepdf.Name("/Widget")
            ]
            assert widgets == []

    def test_zero_inputs_is_an_error(self, tmp_path: Path):
        with pytest.raises(CalpdfError):
            pages.run_merge_pages([], tmp_path / "out.pdf")

    def test_encrypted_input(self, tmp_path: Path):
        encrypted = _make_encrypted(tmp_path / "locked.pdf")
        plain = _make_pdf(tmp_path / "plain.pdf", [101])
        out = tmp_path / "merged.pdf"
        result = runner.invoke(
            app,
            [
                "merge-pages",
                str(encrypted),
                str(plain),
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 1
        assert "encrypted" in result.output.lower()
        assert not out.exists()


class TestSplitPages:
    def test_every_chunks(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [101, 102, 103, 104, 105])
        out_dir = tmp_path / "parts"
        result = runner.invoke(
            app,
            [
                "split-pages",
                str(source),
                "--every",
                "2",
                "--output-dir",
                str(out_dir),
            ],
        )
        assert result.exit_code == 0, result.output
        parts = sorted(out_dir.glob("*.pdf"))
        assert len(parts) == 3
        assert [_widths(part) for part in parts] == [
            [101, 102],
            [103, 104],
            [105],
        ]

    def test_ranges(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [101, 102, 103, 104])
        out_dir = tmp_path / "parts"
        result = runner.invoke(
            app,
            [
                "split-pages",
                str(source),
                "--ranges",
                "1-2,4",
                "--output-dir",
                str(out_dir),
            ],
        )
        assert result.exit_code == 0, result.output
        parts = sorted(out_dir.glob("*.pdf"))
        assert len(parts) == 2
        assert [_widths(part) for part in parts] == [[101, 102], [104]]

    def test_refuses_existing_then_overwrites(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [101, 102, 103])
        out_dir = tmp_path / "parts"
        out_dir.mkdir()
        marker = out_dir / "keep.txt"
        marker.write_text("keep")

        refused = runner.invoke(
            app,
            [
                "split-pages",
                str(source),
                "--every",
                "2",
                "--output-dir",
                str(out_dir),
            ],
        )
        assert refused.exit_code == 1
        assert "already exists" in refused.output
        assert marker.exists()

        replaced = runner.invoke(
            app,
            [
                "split-pages",
                str(source),
                "--every",
                "2",
                "--output-dir",
                str(out_dir),
                "--overwrite",
            ],
        )
        assert replaced.exit_code == 0, replaced.output
        assert not marker.exists()
        assert len(list(out_dir.glob("*.pdf"))) == 2

    def test_overwrite_keeps_the_old_output_when_rename_fails(
        self, tmp_path: Path, monkeypatch
    ):
        source = _make_pdf(tmp_path / "book.pdf", [101, 102, 103])
        out_dir = tmp_path / "parts"
        out_dir.mkdir()
        old = out_dir / "old.pdf"
        old.write_bytes(b"old output")
        real_rename = Path.rename

        def failing_rename(self: Path, target: Path) -> Path:
            name = self.name
            if name.startswith(".calpdf-split-") and not name.startswith(
                ".calpdf-split-old-"
            ):
                raise OSError("simulated rename failure")
            return real_rename(self, target)

        monkeypatch.setattr(Path, "rename", failing_rename)

        with pytest.raises(OSError, match="simulated rename failure"):
            pages.run_split_pages(source, out_dir, every=1, overwrite=True)

        assert old.read_bytes() == b"old output"
        assert [
            entry
            for entry in tmp_path.iterdir()
            if entry.name.startswith(".calpdf-split")
        ] == []

    def test_every_zero_is_an_error(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [101, 102])
        result = runner.invoke(
            app,
            [
                "split-pages",
                str(source),
                "--every",
                "0",
                "--output-dir",
                str(tmp_path / "parts"),
            ],
        )
        assert result.exit_code == 1
        assert "at least 1" in result.output

    def test_requires_exactly_one_mode(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [101, 102])
        result = runner.invoke(
            app,
            [
                "split-pages",
                str(source),
                "--output-dir",
                str(tmp_path / "parts"),
            ],
        )
        assert result.exit_code == 1
        assert "exactly one" in result.output


class TestRotatePages:
    def test_rotates_selected_page(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [100, 100, 100])
        out = tmp_path / "rotated.pdf"
        result = runner.invoke(
            app,
            [
                "rotate-pages",
                str(source),
                "--degrees",
                "90",
                "--pages",
                "2",
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 0, result.output
        assert _rotations(out) == [0, 90, 0]

    def test_rejects_non_right_angle(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [100])
        result = runner.invoke(
            app,
            [
                "rotate-pages",
                str(source),
                "--degrees",
                "45",
                "--pages",
                "1",
                "--output",
                str(tmp_path / "out.pdf"),
            ],
        )
        assert result.exit_code == 1
        assert "90, 180, or 270" in result.output

    def test_requires_output_or_in_place(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [100])
        result = runner.invoke(
            app,
            ["rotate-pages", str(source), "--degrees", "90", "--pages", "1"],
        )
        assert result.exit_code == 1
        assert "One of --output or --in-place" in result.output

    def test_in_place_keeps_backup(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [100, 100, 100])
        result = runner.invoke(
            app,
            [
                "rotate-pages",
                str(source),
                "--degrees",
                "90",
                "--pages",
                "2",
                "--in-place",
            ],
        )
        assert result.exit_code == 0, result.output
        backup = source.with_name("book.pdf.bak")
        assert backup.is_file()
        assert _rotations(source) == [0, 90, 0]
        assert _rotations(backup) == [0, 0, 0]

    def test_in_place_through_a_symlink_edits_the_real_file(self, tmp_path: Path):
        real = _make_pdf(tmp_path / "real.pdf", [100, 100])
        link = tmp_path / "link.pdf"
        link.symlink_to(real)

        result = runner.invoke(
            app,
            [
                "rotate-pages",
                str(link),
                "--degrees",
                "90",
                "--pages",
                "1",
                "--in-place",
            ],
        )

        assert result.exit_code == 0, result.output
        assert link.is_symlink()
        assert _rotations(real) == [90, 0]
        assert (tmp_path / "real.pdf.bak").is_file()

    def test_in_place_rerun_keeps_the_first_backup(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [100])
        pages.run_rotate_pages(source, "1", 90, in_place=True)
        backup = tmp_path / "book.pdf.bak"
        first_backup = backup.read_bytes()

        pages.run_rotate_pages(source, "1", 90, in_place=True)

        assert backup.read_bytes() == first_backup
        assert _rotations(source) == [180]

    def test_concurrent_in_place_writes_serialize(self, tmp_path: Path, monkeypatch):
        source = _make_pdf(tmp_path / "book.pdf", [100])
        real_open = pages._open_pdf

        def slow_open(path: Path):
            pdf = real_open(path)
            # Wait long enough for a second writer to read the same original
            # when the write is not serialized.
            time.sleep(0.2)
            return pdf

        monkeypatch.setattr(pages, "_open_pdf", slow_open)
        failures: list[BaseException] = []

        def worker() -> None:
            try:
                pages.run_rotate_pages(source, "1", 90, in_place=True)
            except BaseException as exc:  # pragma: no cover - reported below
                failures.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert failures == []
        # Without the lock both writers read 0 and the final value is 90.
        assert _rotations(source) == [180]
        lock_file_for(source).unlink(missing_ok=True)

    def test_signed_input_is_refused(self, signed_pdf: Path, tmp_path: Path):
        out = tmp_path / "out.pdf"
        result = runner.invoke(
            app,
            [
                "rotate-pages",
                str(signed_pdf),
                "--degrees",
                "90",
                "--pages",
                "1",
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 1
        assert "digitally signed" in result.output
        assert not out.exists()

    def test_signed_input_with_opt_in(self, signed_pdf: Path, tmp_path: Path):
        out = tmp_path / "out.pdf"
        result = runner.invoke(
            app,
            [
                "rotate-pages",
                str(signed_pdf),
                "--degrees",
                "90",
                "--pages",
                "1",
                "--output",
                str(out),
                "--invalidate-signatures",
            ],
        )
        assert result.exit_code == 0, result.output
        assert out.exists()

    def test_missing_input_with_backup_suggests_restore(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [100])
        source.rename(tmp_path / "book.pdf.bak")

        result = runner.invoke(
            app,
            [
                "rotate-pages",
                str(source),
                "--degrees",
                "90",
                "--pages",
                "1",
                "--in-place",
            ],
        )

        assert result.exit_code == 1
        assert "restore" in result.output.lower()
        assert "book.pdf.bak" in result.output


class TestCropPages:
    def test_crop_inside_media_box(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [612], height=792)
        out = tmp_path / "cropped.pdf"
        result = runner.invoke(
            app,
            [
                "crop-pages",
                str(source),
                "--box",
                "10,20,300,400",
                "--pages",
                "1",
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 0, result.output
        assert _crop_box(out) == [10.0, 20.0, 300.0, 400.0]

    def test_crop_outside_is_clamped_with_warning(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [612], height=792)
        out = tmp_path / "cropped.pdf"
        result = runner.invoke(
            app,
            [
                "crop-pages",
                str(source),
                "--box",
                "0,0,700,900",
                "--pages",
                "1",
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 0, result.output
        assert _crop_box(out) == [0.0, 0.0, 612.0, 792.0]
        assert "clamped" in result.output.lower()

    def test_rejects_negative_size(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [612], height=792)
        result = runner.invoke(
            app,
            [
                "crop-pages",
                str(source),
                "--box",
                "100,100,10,10",
                "--pages",
                "1",
                "--output",
                str(tmp_path / "out.pdf"),
            ],
        )
        assert result.exit_code == 1
        assert "positive width" in result.output

    def test_signed_input_is_refused(self, signed_pdf: Path, tmp_path: Path):
        out = tmp_path / "out.pdf"
        result = runner.invoke(
            app,
            [
                "crop-pages",
                str(signed_pdf),
                "--box",
                "10,20,300,400",
                "--pages",
                "1",
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 1
        assert "digitally signed" in result.output
        assert not out.exists()

    def test_signed_input_with_opt_in(self, signed_pdf: Path, tmp_path: Path):
        out = tmp_path / "out.pdf"
        result = runner.invoke(
            app,
            [
                "crop-pages",
                str(signed_pdf),
                "--box",
                "10,20,300,400",
                "--pages",
                "1",
                "--output",
                str(out),
                "--invalidate-signatures",
            ],
        )
        assert result.exit_code == 0, result.output
        assert out.exists()

    def test_missing_input_with_backup_suggests_restore(self, tmp_path: Path):
        source = _make_pdf(tmp_path / "book.pdf", [612], height=792)
        source.rename(tmp_path / "book.pdf.bak")

        result = runner.invoke(
            app,
            [
                "crop-pages",
                str(source),
                "--box",
                "10,20,300,400",
                "--pages",
                "1",
                "--in-place",
            ],
        )

        assert result.exit_code == 1
        assert "restore" in result.output.lower()
        assert "book.pdf.bak" in result.output
