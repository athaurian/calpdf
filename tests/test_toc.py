import json
import tempfile
from pathlib import Path

import pikepdf
import pytest
from typer.testing import CliRunner

from calpdf.cli import app
from calpdf.common import AppError
from calpdf.toc import (
    TocValidationError,
    build_outline_items,
    extract_outline,
    read_toc,
    read_toc_file,
    read_toc_from_pdf,
    validate_toc,
    write_toc,
    write_toc_result,
)

runner = CliRunner()


class TestValidateToc:
    def test_valid(self):
        data = [
            {"title": "Ch 1", "page_number": 1, "children": []},
            {
                "title": "Ch 2",
                "page_number": 3,
                "children": [{"title": "Sec 2.1", "page_number": 4, "children": []}],
            },
        ]
        assert validate_toc(data, total_pages=10) == []

    def test_missing_title(self):
        data = [{"page_number": 1, "children": []}]
        errors = validate_toc(data, total_pages=5)
        assert any("title" in e for e in errors)

    def test_empty_title(self):
        data = [{"title": "  ", "page_number": 1, "children": []}]
        errors = validate_toc(data, total_pages=5)
        assert any("empty" in e for e in errors)

    def test_missing_page_number(self):
        data = [{"title": "Ch", "children": []}]
        errors = validate_toc(data, total_pages=5)
        assert any("page_number" in e for e in errors)

    def test_page_number_zero(self):
        data = [{"title": "Ch", "page_number": 0, "children": []}]
        errors = validate_toc(data, total_pages=5)
        assert any(">= 1" in e for e in errors)

    def test_page_number_exceeds_total(self):
        data = [{"title": "Ch", "page_number": 99, "children": []}]
        errors = validate_toc(data, total_pages=5)
        assert any("exceeds" in e for e in errors)

    def test_missing_children(self):
        data = [{"title": "Ch", "page_number": 1}]
        errors = validate_toc(data, total_pages=5)
        assert any("children" in e for e in errors)

    def test_not_a_list(self):
        errors = validate_toc({"title": "oops"}, total_pages=5)
        assert any("list" in e for e in errors)

    def test_page_number_wrong_type(self):
        data = [{"title": "Ch", "page_number": "one", "children": []}]
        errors = validate_toc(data, total_pages=5)
        assert any("integer" in e for e in errors)

    def test_depth_ten_is_allowed(self):
        data: list[dict] = []
        node = data
        for index in range(10):
            children: list[dict] = []
            entry = {"title": f"Level {index}", "page_number": 1, "children": children}
            node.append(entry)
            node = children
        assert validate_toc(data, total_pages=5) == []

    def test_depth_eleven_is_rejected(self):
        data: list[dict] = []
        node = data
        for index in range(11):
            children: list[dict] = []
            entry = {"title": f"Level {index}", "page_number": 1, "children": children}
            node.append(entry)
            node = children
        errors = validate_toc(data, total_pages=5)
        assert any(
            "nesting depth 11 exceeds the maximum of 10" in error for error in errors
        )
        assert any("root[0].children" in error for error in errors)


class TestExtractOutline:
    def test_roundtrip(self, sample_pdf_with_toc: Path):
        with pikepdf.open(sample_pdf_with_toc) as pdf:
            page_map = {page.obj.objgen: i for i, page in enumerate(pdf.pages)}
            with pdf.open_outline() as outline:
                toc = extract_outline(outline.root, pdf, page_map)

        assert len(toc) == 2
        assert toc[0]["title"] == "Chapter 1"
        assert toc[0]["page_number"] == 1
        assert toc[1]["title"] == "Chapter 2"
        assert toc[1]["page_number"] == 3
        assert len(toc[1]["children"]) == 1
        assert toc[1]["children"][0]["title"] == "Section 2.1"
        assert toc[1]["children"][0]["page_number"] == 4

    def test_resolves_goto_action_named_dest(self, tmp_path: Path):
        pdf_path = tmp_path / "goto.pdf"
        pdf = pikepdf.Pdf.new()
        for _ in range(2):
            pdf.add_blank_page(page_size=(612, 792))
        pdf.Root["/Dests"] = pikepdf.Dictionary(
            {"/target": pikepdf.Array([pdf.pages[1].obj, pikepdf.Name("/Fit")])}
        )
        action = pikepdf.Dictionary(
            {"/S": pikepdf.Name("/GoTo"), "/D": pikepdf.Name("/target")}
        )
        with pdf.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("Jump", action=action))
        pdf.save(pdf_path)
        pdf.close()

        with pikepdf.open(pdf_path) as pdf:
            page_map = {page.obj.objgen: i for i, page in enumerate(pdf.pages)}
            with pdf.open_outline() as outline:
                toc = extract_outline(outline.root, pdf, page_map)
        assert toc[0]["title"] == "Jump"
        assert toc[0]["page_number"] == 2


class TestNamedDestinations:
    def test_bulk_maps_keep_name_tree_precedence(self, tmp_path: Path):
        pdf_path = tmp_path / "named.pdf"
        pdf = pikepdf.Pdf.new()
        for _ in range(5):
            pdf.add_blank_page(page_size=(612, 792))
        modern_tree = pikepdf.Dictionary(
            {
                "/Names": pikepdf.Array(
                    [
                        pikepdf.String("modern"),
                        pikepdf.Array([pdf.pages[0].obj, pikepdf.Name("/Fit")]),
                    ]
                ),
                "/Kids": pikepdf.Array(
                    [
                        pikepdf.Dictionary(
                            {
                                "/Names": pikepdf.Array(
                                    [
                                        pikepdf.String("nested"),
                                        pikepdf.Array(
                                            [pdf.pages[2].obj, pikepdf.Name("/Fit")]
                                        ),
                                    ]
                                )
                            }
                        )
                    ]
                ),
            }
        )
        pdf.Root["/Names"] = pikepdf.Dictionary({"/Dests": modern_tree})
        pdf.Root["/Dests"] = pikepdf.Dictionary(
            {
                "/modern": pikepdf.Array([pdf.pages[4].obj, pikepdf.Name("/Fit")]),
                "/legacy": pikepdf.Array([pdf.pages[3].obj, pikepdf.Name("/Fit")]),
            }
        )

        def jump(title: str, name: str) -> pikepdf.OutlineItem:
            action = pikepdf.Dictionary(
                {"/S": pikepdf.Name("/GoTo"), "/D": pikepdf.Name(name)}
            )
            return pikepdf.OutlineItem(title, action=action)

        with pdf.open_outline() as outline:
            outline.root.append(jump("Modern", "/modern"))
            outline.root.append(jump("Nested", "/nested"))
            outline.root.append(jump("Legacy", "/legacy"))
        pdf.save(pdf_path)
        pdf.close()

        toc = read_toc(pdf_path)
        assert [(entry["title"], entry["page_number"]) for entry in toc] == [
            ("Modern", 1),
            ("Nested", 3),
            ("Legacy", 4),
        ]
        with pikepdf.open(pdf_path) as pdf:
            assert read_toc_from_pdf(pdf) == toc


class TestBuildOutlineItems:
    def test_builds_items(self, sample_pdf: Path):
        entries = [
            {"title": "First", "page_number": 1, "children": []},
            {
                "title": "Second",
                "page_number": 2,
                "children": [{"title": "Sub", "page_number": 3, "children": []}],
            },
        ]
        with pikepdf.open(sample_pdf) as pdf:
            items = build_outline_items(pdf, entries)
            assert len(items) == 2
            assert items[0].title == "First"
            assert items[1].title == "Second"
            assert len(items[1].children) == 1
            assert items[1].children[0].title == "Sub"


class TestExportTocCLI:
    def test_export_stdout(self, sample_pdf_with_toc: Path):
        result = runner.invoke(app, ["export-toc", str(sample_pdf_with_toc)])
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert len(data) == 2

    def test_export_to_file(self, sample_pdf_with_toc: Path, tmp_path: Path):
        out = tmp_path / "toc.json"
        result = runner.invoke(
            app, ["export-toc", str(sample_pdf_with_toc), "-o", str(out)]
        )
        assert result.exit_code == 0
        data = json.loads(out.read_text())
        assert len(data) == 2

    def test_export_missing_pdf(self, tmp_path: Path):
        result = runner.invoke(app, ["export-toc", str(tmp_path / "nope.pdf")])
        assert result.exit_code == 1
        assert "error:" in result.output.lower()

    def test_export_empty_toc(self, sample_pdf: Path):
        result = runner.invoke(app, ["export-toc", str(sample_pdf)])
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert data == []

    def test_export_tree_format(self, sample_pdf_with_toc: Path):
        result = runner.invoke(
            app, ["export-toc", str(sample_pdf_with_toc), "--format", "tree"]
        )
        assert result.exit_code == 0, result.stdout
        assert "Chapter 1" in result.output
        assert "Section 2.1" in result.output
        assert "(p. 1)" in result.output

    def test_export_tree_ignores_output_file(
        self, sample_pdf_with_toc: Path, tmp_path: Path
    ):
        out = tmp_path / "toc.txt"
        result = runner.invoke(
            app,
            [
                "export-toc",
                str(sample_pdf_with_toc),
                "--format",
                "tree",
                "-o",
                str(out),
            ],
        )
        assert result.exit_code == 0
        assert "ignored" in result.output.lower()
        assert not out.exists()


class TestApplyTocCLI:
    def test_apply_in_place(self, sample_pdf: Path, tmp_path: Path):
        toc_data = [
            {"title": "Intro", "page_number": 1, "children": []},
            {"title": "Body", "page_number": 2, "children": []},
        ]
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(json.dumps(toc_data))

        result = runner.invoke(app, ["apply-toc", str(sample_pdf), str(toc_file)])
        assert result.exit_code == 0
        assert any(
            line.lower().startswith("success:") for line in result.stdout.splitlines()
        )

        with pikepdf.open(sample_pdf) as pdf:
            page_map = {page.obj.objgen: i for i, page in enumerate(pdf.pages)}
            with pdf.open_outline() as outline:
                toc = extract_outline(outline.root, pdf, page_map)
            assert len(toc) == 2
            assert toc[0]["title"] == "Intro"

    def test_apply_reports_entry_count(self, sample_pdf: Path, tmp_path: Path):
        toc_data = [
            {"title": "Intro", "page_number": 1, "children": []},
            {
                "title": "Body",
                "page_number": 2,
                "children": [{"title": "Detail", "page_number": 3, "children": []}],
            },
        ]
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(json.dumps(toc_data))

        result = runner.invoke(app, ["apply-toc", str(sample_pdf), str(toc_file)])
        assert result.exit_code == 0
        assert "3 bookmarks (2 top-level)." in result.output

    def test_apply_to_output(self, sample_pdf: Path, tmp_path: Path):
        toc_data = [{"title": "Only", "page_number": 1, "children": []}]
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(json.dumps(toc_data))
        out = tmp_path / "output.pdf"

        result = runner.invoke(
            app, ["apply-toc", str(sample_pdf), str(toc_file), "-o", str(out)]
        )
        assert result.exit_code == 0
        assert out.exists()

    def test_apply_invalid_json(self, sample_pdf: Path, tmp_path: Path):
        toc_file = tmp_path / "bad.json"
        toc_file.write_text("{not valid json")
        result = runner.invoke(app, ["apply-toc", str(sample_pdf), str(toc_file)])
        assert result.exit_code == 1

    def test_apply_missing_pdf(self, tmp_path: Path):
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(json.dumps([]))
        result = runner.invoke(
            app, ["apply-toc", str(tmp_path / "nope.pdf"), str(toc_file)]
        )
        assert result.exit_code == 1
        assert "error:" in result.output.lower()

    def test_apply_invalid_toc_structure(self, sample_pdf: Path, tmp_path: Path):
        toc_data = [{"title": "Ch", "page_number": 999, "children": []}]
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(json.dumps(toc_data))
        result = runner.invoke(app, ["apply-toc", str(sample_pdf), str(toc_file)])
        assert result.exit_code == 1

    def test_dry_run_writes_nothing_and_reports_the_count(
        self, sample_pdf: Path, tmp_path: Path
    ):
        before = sample_pdf.read_bytes()
        toc_data = [
            {"title": "Intro", "page_number": 1, "children": []},
            {
                "title": "Body",
                "page_number": 2,
                "children": [{"title": "Detail", "page_number": 3, "children": []}],
            },
        ]
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(json.dumps(toc_data))

        result = runner.invoke(
            app, ["apply-toc", str(sample_pdf), str(toc_file), "--dry-run"]
        )

        assert result.exit_code == 0, result.output
        assert sample_pdf.read_bytes() == before
        assert not (tmp_path / "sample.pdf.bak").exists()
        compact = " ".join(result.output.split())
        assert "Dry run: no file was written." in compact
        assert "Validated 3 bookmarks (2 top-level)" in compact

    def test_dry_run_rejects_a_page_beyond_the_document(
        self, sample_pdf: Path, tmp_path: Path
    ):
        toc_data = [{"title": "Too far", "page_number": 99, "children": []}]
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(json.dumps(toc_data))

        result = runner.invoke(
            app, ["apply-toc", str(sample_pdf), str(toc_file), "--dry-run"]
        )

        assert result.exit_code == 1
        assert "root[0].page_number" in result.output
        assert "exceeds total pages" in result.output

    def test_empty_entries_clear_the_outline(
        self, sample_pdf_with_toc: Path, tmp_path: Path
    ):
        assert read_toc(sample_pdf_with_toc)
        toc_file = tmp_path / "toc.json"
        toc_file.write_text("[]")

        result = runner.invoke(
            app, ["apply-toc", str(sample_pdf_with_toc), str(toc_file)]
        )

        assert result.exit_code == 0, result.output
        assert read_toc(sample_pdf_with_toc) == []
        assert "Cleared the outline" in result.output

    def test_dry_run_empty_entries_report_clearing(
        self, sample_pdf_with_toc: Path, tmp_path: Path
    ):
        before = sample_pdf_with_toc.read_bytes()
        toc_file = tmp_path / "toc.json"
        toc_file.write_text("[]")

        result = runner.invoke(
            app, ["apply-toc", str(sample_pdf_with_toc), str(toc_file), "--dry-run"]
        )

        assert result.exit_code == 0, result.output
        assert sample_pdf_with_toc.read_bytes() == before
        assert "clear the outline" in " ".join(result.output.split())

    def test_refuses_existing_output(self, sample_pdf: Path, tmp_path: Path):
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(
            json.dumps([{"title": "Intro", "page_number": 1, "children": []}])
        )
        out = tmp_path / "out.pdf"
        out.write_bytes(b"existing")

        result = runner.invoke(
            app,
            ["apply-toc", str(sample_pdf), str(toc_file), "-o", str(out)],
        )

        assert result.exit_code == 1
        assert "already exists" in result.output
        assert "--overwrite" in result.output
        assert out.read_bytes() == b"existing"

    def test_overwrites_existing_output_with_the_flag(
        self, sample_pdf: Path, tmp_path: Path
    ):
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(
            json.dumps([{"title": "Intro", "page_number": 1, "children": []}])
        )
        out = tmp_path / "out.pdf"
        out.write_bytes(b"existing")

        result = runner.invoke(
            app,
            [
                "apply-toc",
                str(sample_pdf),
                str(toc_file),
                "-o",
                str(out),
                "--overwrite",
            ],
        )

        assert result.exit_code == 0, result.output
        assert read_toc(out) == [{"title": "Intro", "page_number": 1, "children": []}]

    def test_apply_rejects_depth_eleven(self, sample_pdf: Path, tmp_path: Path):
        entry: dict = {"title": "Leaf", "page_number": 1, "children": []}
        for index in range(10):
            entry = {
                "title": f"Level {index}",
                "page_number": 1,
                "children": [entry],
            }
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(json.dumps([entry]))

        result = runner.invoke(app, ["apply-toc", str(sample_pdf), str(toc_file)])

        assert result.exit_code == 1
        assert "nesting depth 11" in result.output

    def test_json_errors_report_an_out_of_range_top_level_entry(
        self, sample_pdf: Path, tmp_path: Path
    ):
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(
            json.dumps([{"title": "Too far", "page_number": 99, "children": []}])
        )

        result = runner.invoke(
            app,
            ["--json-errors", "apply-toc", str(sample_pdf), str(toc_file)],
        )

        assert result.exit_code == 1
        payload = json.loads(result.output.strip())
        assert payload["schema_version"] == 2
        assert payload["error"]["code"] == "CALPDF-E008"
        assert payload["error"]["detail"]["path"] == "root[0].page_number"
        assert "exceeds total pages" in payload["error"]["message"]

    def test_json_errors_report_an_out_of_range_nested_child(
        self, sample_pdf: Path, tmp_path: Path
    ):
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(
            json.dumps(
                [
                    {
                        "title": "Parent",
                        "page_number": 1,
                        "children": [
                            {"title": "Child", "page_number": 99, "children": []}
                        ],
                    }
                ]
            )
        )

        result = runner.invoke(
            app,
            ["--json-errors", "apply-toc", str(sample_pdf), str(toc_file)],
        )

        assert result.exit_code == 1
        payload = json.loads(result.output.strip())
        assert payload["error"]["code"] == "CALPDF-E008"
        assert payload["error"]["detail"]["path"] == "root[0].children[0].page_number"
        assert any(
            "root[0].children[0].page_number" in message
            for message in payload["error"]["detail"]["errors"]
        )

    def test_full_roundtrip(self, sample_pdf_with_toc: Path, tmp_path: Path):
        result = runner.invoke(app, ["export-toc", str(sample_pdf_with_toc)])
        assert result.exit_code == 0
        original_toc = json.loads(result.stdout)

        fresh = tmp_path / "fresh.pdf"
        with pikepdf.open(sample_pdf_with_toc) as pdf:
            fresh_pdf = pikepdf.Pdf.new()
            for _ in range(len(pdf.pages)):
                fresh_pdf.add_blank_page(page_size=(612, 792))
            fresh_pdf.save(fresh)
            fresh_pdf.close()

        toc_file = tmp_path / "toc.json"
        toc_file.write_text(json.dumps(original_toc))
        result = runner.invoke(app, ["apply-toc", str(fresh), str(toc_file)])
        assert result.exit_code == 0

        result = runner.invoke(app, ["export-toc", str(fresh)])
        assert result.exit_code == 0
        roundtrip_toc = json.loads(result.stdout)

        assert len(roundtrip_toc) == len(original_toc)
        for orig, rt in zip(original_toc, roundtrip_toc, strict=True):
            assert orig["title"] == rt["title"]
            assert orig["page_number"] == rt["page_number"]
            assert len(orig["children"]) == len(rt["children"])


class TestLibraryAPI:
    def test_read_toc(self, sample_pdf_with_toc: Path):
        toc = read_toc(sample_pdf_with_toc)

        assert [entry["title"] for entry in toc] == ["Chapter 1", "Chapter 2"]
        assert toc[1]["children"][0]["title"] == "Section 2.1"
        assert toc[1]["children"][0]["page_number"] == 4

    def test_write_toc_in_place_keeps_a_backup(self, sample_pdf: Path, tmp_path: Path):
        entries = [
            {"title": "Intro", "page_number": 1, "children": []},
            {
                "title": "Body",
                "page_number": 2,
                "children": [{"title": "Detail", "page_number": 3, "children": []}],
            },
        ]

        count = write_toc(sample_pdf, entries)

        assert count == 3
        assert read_toc(sample_pdf)[0]["title"] == "Intro"
        assert (tmp_path / "sample.pdf.bak").is_file()

    def test_write_toc_in_place_validates_the_current_file(
        self, sample_pdf: Path, tmp_path: Path
    ):
        write_toc(sample_pdf, [{"title": "First", "page_number": 1, "children": []}])
        backup = tmp_path / "sample.pdf.bak"
        assert backup.is_file()
        backup_bytes = backup.read_bytes()
        # Shrink the current file below the backup's page count. The last
        # original page exists only in the backup, so it must fail validation
        # and prove the current file is the source.
        with pikepdf.open(sample_pdf) as pdf:
            original_pages = len(pdf.pages)
            while len(pdf.pages) > 2:
                del pdf.pages[-1]
            with tempfile.TemporaryDirectory(dir=str(tmp_path)) as tmp:
                shrunken = Path(tmp) / "shrunken.pdf"
                pdf.save(shrunken)
                shrunken.replace(sample_pdf)

        with pytest.raises(TocValidationError, match="exceeds total pages"):
            write_toc(
                sample_pdf,
                [{"title": "Too far", "page_number": original_pages, "children": []}],
            )
        assert backup.read_bytes() == backup_bytes

    def test_write_toc_in_place_reports_a_missing_current_file(
        self, sample_pdf: Path, tmp_path: Path
    ):
        write_toc(sample_pdf, [{"title": "First", "page_number": 1, "children": []}])
        backup = tmp_path / "sample.pdf.bak"
        assert backup.is_file()
        sample_pdf.unlink()

        with pytest.raises(AppError, match="A backup exists"):
            write_toc(sample_pdf, [{"title": "X", "page_number": 1, "children": []}])
        with pytest.raises(AppError, match="A backup exists"):
            write_toc(backup, [{"title": "X", "page_number": 1, "children": []}])

    def test_write_toc_rejects_bad_page_without_touching_files(
        self, sample_pdf: Path, tmp_path: Path
    ):
        before = sample_pdf.read_bytes()
        entries = [{"title": "Too far", "page_number": 99, "children": []}]

        with pytest.raises(TocValidationError, match="exceeds total pages"):
            write_toc(sample_pdf, entries)

        assert sample_pdf.read_bytes() == before
        assert not (tmp_path / "sample.pdf.bak").exists()

    def test_write_toc_to_output_leaves_the_input_alone(
        self, sample_pdf: Path, tmp_path: Path
    ):
        before = sample_pdf.read_bytes()
        out = tmp_path / "out.pdf"

        write_toc(
            sample_pdf, [{"title": "Only", "page_number": 2, "children": []}], out
        )

        assert sample_pdf.read_bytes() == before
        assert read_toc(out)[0]["title"] == "Only"
        assert not (tmp_path / "sample.pdf.bak").exists()

    def test_write_toc_result_reports_the_targets(
        self, sample_pdf: Path, tmp_path: Path
    ):
        entries = [{"title": "Intro", "page_number": 1, "children": []}]

        result = write_toc_result(sample_pdf, entries)

        assert result.pages == 3
        assert result.bookmarks == 1
        assert result.in_place is True
        assert result.output_file == sample_pdf
        assert result.backup_file == tmp_path / "sample.pdf.bak"

    def test_write_toc_refuses_a_signed_input(self, signed_pdf: Path, tmp_path: Path):
        with pytest.raises(AppError, match="digitally signed"):
            write_toc(signed_pdf, [{"title": "X", "page_number": 1, "children": []}])

        assert not (tmp_path / "signed.pdf.bak").exists()

    def test_write_toc_allows_a_signed_input_with_opt_in(self, signed_pdf: Path):
        count = write_toc(
            signed_pdf,
            [{"title": "X", "page_number": 1, "children": []}],
            invalidate_signatures=True,
        )

        assert count == 1

    def test_apply_toc_json_output(self, sample_pdf: Path, tmp_path: Path):
        toc_file = tmp_path / "toc.json"
        toc_file.write_text(
            json.dumps([{"title": "Only", "page_number": 1, "children": []}]),
            encoding="utf-8",
        )

        result = runner.invoke(
            app,
            ["apply-toc", str(sample_pdf), str(toc_file), "--format", "json"],
        )

        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["schema_version"] == 1
        assert payload["bookmarks"] == 1
        assert payload["cleared"] is False
        assert payload["in_place"] is True
        assert payload["backup"] == str(tmp_path / "sample.pdf.bak")
        assert payload["output"] == str(sample_pdf)

    def test_read_toc_file_reports_invalid_json(self, tmp_path: Path):
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")

        with pytest.raises(AppError, match="Invalid JSON"):
            read_toc_file(bad)

    def test_read_toc_file_reports_a_missing_file(self, tmp_path: Path):
        with pytest.raises(AppError):
            read_toc_file(tmp_path / "nope.json")
