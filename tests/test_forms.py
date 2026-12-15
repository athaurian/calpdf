"""AcroForm inventory, filling, and flattening."""

import json
from pathlib import Path

import pikepdf
import pytest
import typer
from typer.testing import CliRunner

from calpdf import forms
from calpdf.errors import CalpdfError, ErrorCode


def _appearance(pdf: pikepdf.Pdf, content: bytes = b"") -> pikepdf.Object:
    return pdf.make_stream(
        content,
        Type=pikepdf.Name("/XObject"),
        Subtype=pikepdf.Name("/Form"),
        BBox=pikepdf.Array([0, 0, 20, 20]),
    )


def _build_form(path: Path, *, with_signature: bool = True) -> Path:
    """Build a small AcroForm PDF with one field of every common type."""
    pdf = pikepdf.Pdf.new()
    first = pdf.add_blank_page(page_size=(612, 792))
    second = pdf.add_blank_page(page_size=(612, 792))
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
            }
        )
    )

    def widget(entries: dict) -> pikepdf.Object:
        base = {
            "/Type": pikepdf.Name("/Annot"),
            "/Subtype": pikepdf.Name("/Widget"),
            "/F": 4,
        }
        base.update(entries)
        return pdf.make_indirect(pikepdf.Dictionary(base))

    name_field = widget(
        {
            "/FT": pikepdf.Name("/Tx"),
            "/T": pikepdf.String("name"),
            "/V": pikepdf.String("Alice"),
            "/DV": pikepdf.String(""),
            "/Ff": 2,
            "/Rect": pikepdf.Array([100, 700, 300, 720]),
            "/P": first.obj,
            "/DA": pikepdf.String("/Helv 12 Tf 0 g"),
        }
    )
    agree = widget(
        {
            "/FT": pikepdf.Name("/Btn"),
            "/T": pikepdf.String("agree"),
            "/V": pikepdf.Name("/Off"),
            "/AS": pikepdf.Name("/Off"),
            "/Rect": pikepdf.Array([100, 650, 120, 670]),
            "/P": first.obj,
            "/AP": pikepdf.Dictionary(
                {
                    "/N": pikepdf.Dictionary(
                        {
                            "/Off": _appearance(pdf),
                            "/Yes": _appearance(pdf, b"q 1 0 0 RG 2 2 16 16 re S Q"),
                        }
                    )
                }
            ),
        }
    )
    color = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/FT": pikepdf.Name("/Btn"),
                "/Ff": 1 << 15,
                "/T": pikepdf.String("color"),
                "/V": pikepdf.Name("/Red"),
            }
        )
    )
    red = widget(
        {
            "/Parent": color,
            "/AS": pikepdf.Name("/Red"),
            "/Rect": pikepdf.Array([100, 600, 120, 620]),
            "/P": first.obj,
            "/AP": pikepdf.Dictionary(
                {
                    "/N": pikepdf.Dictionary(
                        {
                            "/Off": _appearance(pdf),
                            "/Red": _appearance(pdf, b"q 1 0 0 RG 2 2 16 16 re S Q"),
                        }
                    )
                }
            ),
        }
    )
    blue = widget(
        {
            "/Parent": color,
            "/AS": pikepdf.Name("/Off"),
            "/Rect": pikepdf.Array([130, 600, 150, 620]),
            "/P": first.obj,
            "/AP": pikepdf.Dictionary(
                {
                    "/N": pikepdf.Dictionary(
                        {
                            "/Off": _appearance(pdf),
                            "/Blue": _appearance(pdf, b"q 0 0 1 RG 2 2 16 16 re S Q"),
                        }
                    )
                }
            ),
        }
    )
    color["/Kids"] = pikepdf.Array([red, blue])
    country = widget(
        {
            "/FT": pikepdf.Name("/Ch"),
            "/T": pikepdf.String("country"),
            "/Opt": pikepdf.Array([pikepdf.String("USA"), pikepdf.String("Canada")]),
            "/V": pikepdf.String("USA"),
            "/Rect": pikepdf.Array([100, 550, 220, 570]),
            "/P": first.obj,
            "/DA": pikepdf.String("/Helv 12 Tf 0 g"),
        }
    )
    locked = widget(
        {
            "/FT": pikepdf.Name("/Tx"),
            "/T": pikepdf.String("locked"),
            "/V": pikepdf.String("fixed"),
            "/Ff": 1,
            "/Rect": pikepdf.Array([100, 500, 300, 520]),
            "/P": first.obj,
            "/DA": pikepdf.String("/Helv 12 Tf 0 g"),
        }
    )
    signature = widget(
        {
            "/FT": pikepdf.Name("/Sig"),
            "/T": pikepdf.String("signature"),
            "/Rect": pikepdf.Array([100, 700, 300, 750]),
            "/P": second.obj,
        }
    )

    fields = [name_field, agree, color, country, locked]
    first_annots = [name_field, agree, red, blue, country, locked]
    second_annots = []
    if with_signature:
        fields.append(signature)
        second_annots.append(signature)

    acro_form = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Fields": pikepdf.Array(fields),
                "/DA": pikepdf.String("/Helv 12 Tf 0 g"),
                "/DR": pikepdf.Dictionary(
                    {"/Font": pikepdf.Dictionary({"/Helv": font})}
                ),
                "/NeedAppearances": True,
            }
        )
    )
    pdf.Root["/AcroForm"] = acro_form
    first.obj["/Annots"] = pikepdf.Array(first_annots)
    if second_annots:
        second.obj["/Annots"] = pikepdf.Array(second_annots)
    pdf.save(path)
    pdf.close()
    return path


@pytest.fixture
def form_pdf(tmp_path: Path) -> Path:
    return _build_form(tmp_path / "forms.pdf")


@pytest.fixture
def plain_form_pdf(tmp_path: Path) -> Path:
    return _build_form(tmp_path / "plain-forms.pdf", with_signature=False)


@pytest.fixture
def xfa_pdf(form_pdf: Path, tmp_path: Path) -> Path:
    path = tmp_path / "xfa.pdf"
    with pikepdf.open(form_pdf) as pdf:
        pdf.Root["/AcroForm"]["/XFA"] = pdf.make_stream(b"<xdp:xdp/>")
        pdf.save(path)
    return path


@pytest.fixture
def duplicate_pdf(form_pdf: Path, tmp_path: Path) -> Path:
    path = tmp_path / "duplicate.pdf"
    with pikepdf.open(form_pdf) as pdf:
        second = pdf.pages[1]
        duplicate = pdf.make_indirect(
            pikepdf.Dictionary(
                {
                    "/Type": pikepdf.Name("/Annot"),
                    "/Subtype": pikepdf.Name("/Widget"),
                    "/FT": pikepdf.Name("/Tx"),
                    "/T": pikepdf.String("name"),
                    "/V": pikepdf.String("Second"),
                    "/Rect": pikepdf.Array([100, 600, 300, 620]),
                    "/F": 4,
                    "/P": second.obj,
                }
            )
        )
        pdf.Root["/AcroForm"]["/Fields"].append(duplicate)
        second.obj["/Annots"].append(duplicate)
        pdf.save(path)
    return path


@pytest.fixture
def encrypted_pdf(form_pdf: Path, tmp_path: Path) -> Path:
    path = tmp_path / "encrypted.pdf"
    with pikepdf.open(form_pdf) as pdf:
        pdf.save(
            path,
            encryption=pikepdf.Encryption(owner="owner", user="secret", R=6),
        )
    return path


class TestFieldInventory:
    def test_reports_types_values_and_pages(self, form_pdf: Path):
        payload = forms.read_form_fields(form_pdf)

        assert payload["schema_version"] == 1
        assert payload["xfa"] is False
        fields = {field["name"]: field for field in payload["fields"]}

        assert fields["name"]["type"] == "text"
        assert fields["name"]["value"] == "Alice"
        assert fields["name"]["default_value"] == ""
        assert fields["name"]["page"] == 1
        assert fields["name"]["required"] is True
        assert fields["name"]["read_only"] is False

        assert fields["agree"]["type"] == "checkbox"
        assert fields["agree"]["value"] == "/Off"
        assert fields["agree"]["page"] == 1
        assert fields["agree"]["options"] == ["/Off", "/Yes"]

        assert fields["color"]["type"] == "radio"
        assert fields["color"]["value"] == "/Red"
        assert {kid["name"] for kid in fields["color"]["kids"]} == {
            "/Red",
            "/Blue",
        }

        assert fields["country"]["type"] == "choice"
        assert fields["country"]["options"] == ["USA", "Canada"]
        assert fields["country"]["value"] == "USA"

        assert fields["locked"]["read_only"] is True
        assert fields["signature"]["type"] == "signature"
        assert fields["signature"]["page"] == 2

    def test_no_acroform_returns_empty_fields(self, tmp_path: Path):
        path = tmp_path / "plain.pdf"
        pdf = pikepdf.Pdf.new()
        pdf.add_blank_page(page_size=(612, 792))
        pdf.save(path)
        pdf.close()

        payload = forms.read_form_fields(path)

        assert payload["fields"] == []
        assert payload["xfa"] is False

    def test_zero_pages_is_an_error(self, tmp_path: Path):
        path = tmp_path / "empty.pdf"
        pdf = pikepdf.Pdf.new()
        pdf.save(path)
        pdf.close()

        with pytest.raises(CalpdfError, match="no pages"):
            forms.read_form_fields(path)

    def test_detects_xfa_form(self, xfa_pdf: Path):
        payload = forms.read_form_fields(xfa_pdf)

        assert payload["xfa"] is True
        assert any("XFA" in warning for warning in payload["warnings"])

    def test_lists_duplicate_names_with_each_page(self, duplicate_pdf: Path):
        payload = forms.read_form_fields(duplicate_pdf)

        duplicates = [field for field in payload["fields"] if field["name"] == "name"]
        assert len(duplicates) == 2
        assert sorted(field["page"] for field in duplicates) == [1, 2]


class TestFill:
    def test_rejects_a_pdf_without_acroform(self, tmp_path: Path):
        source = tmp_path / "plain.pdf"
        pdf = pikepdf.Pdf.new()
        pdf.add_blank_page(page_size=(612, 792))
        pdf.save(source)
        pdf.close()

        with pytest.raises(CalpdfError, match="no AcroForm fields"):
            forms.fill_form_data(source, {}, output_pdf=tmp_path / "out.pdf")

        assert not (tmp_path / "out.pdf").exists()

    def test_fills_text_and_checkbox_with_appearances(
        self, form_pdf: Path, tmp_path: Path
    ):
        output_path = tmp_path / "filled.pdf"
        payload = forms.fill_form_data(
            form_pdf, {"name": "Bob", "agree": True}, output_pdf=output_path
        )

        assert payload["applied"] == {"name": "Bob", "agree": "/Yes"}
        assert payload["in_place"] is False
        assert payload["backup"] is None
        assert payload["output"] == str(output_path.resolve())

        with pikepdf.open(output_path) as pdf:
            fields = {
                str(field["/T"]): field
                for field in pdf.Root["/AcroForm"]["/Fields"]
                if "/T" in field
            }
            assert str(fields["name"]["/V"]) == "Bob"
            assert fields["name"]["/AP"]["/N"] is not None
            assert str(fields["agree"]["/V"]) == "/Yes"
            assert str(fields["agree"]["/AS"]) == "/Yes"

    def test_fills_radio_and_choice(self, form_pdf: Path, tmp_path: Path):
        output_path = tmp_path / "filled.pdf"
        payload = forms.fill_form_data(
            form_pdf,
            {"color": "Blue", "country": "Canada"},
            output_pdf=output_path,
        )

        assert payload["applied"]["color"] == "/Blue"
        with pikepdf.open(output_path) as pdf:
            color = next(
                field
                for field in pdf.Root["/AcroForm"]["/Fields"]
                if str(field.get("/T")) == "color"
            )
            states = [str(kid.get("/AS")) for kid in color["/Kids"]]
            assert states == ["/Off", "/Blue"]

    def test_rejects_unknown_field(self, form_pdf: Path, tmp_path: Path):
        with pytest.raises(CalpdfError, match="Unknown form field 'nope'"):
            forms.fill_form_data(
                form_pdf, {"nope": "x"}, output_pdf=tmp_path / "out.pdf"
            )

    def test_rejects_wrong_value_type(self, form_pdf: Path, tmp_path: Path):
        with pytest.raises(CalpdfError, match="expects a string"):
            forms.fill_form_data(
                form_pdf, {"name": 123}, output_pdf=tmp_path / "out.pdf"
            )

    def test_rejects_signature_field(self, form_pdf: Path, tmp_path: Path):
        with pytest.raises(CalpdfError, match="signature field"):
            forms.fill_form_data(
                form_pdf, {"signature": "x"}, output_pdf=tmp_path / "out.pdf"
            )

    def test_rejects_xfa_form(self, xfa_pdf: Path, tmp_path: Path):
        with pytest.raises(CalpdfError, match="XFA"):
            forms.fill_form_data(
                xfa_pdf, {"name": "Bob"}, output_pdf=tmp_path / "out.pdf"
            )

    def test_rejects_invalid_radio_option(self, form_pdf: Path, tmp_path: Path):
        with pytest.raises(CalpdfError, match="no option"):
            forms.fill_form_data(
                form_pdf, {"color": "Green"}, output_pdf=tmp_path / "out.pdf"
            )

    def test_skips_read_only_field_with_warning(self, form_pdf: Path, tmp_path: Path):
        payload = forms.fill_form_data(
            form_pdf, {"locked": "changed"}, output_pdf=tmp_path / "out.pdf"
        )

        assert payload["applied"] == {}
        assert payload["skipped"] == [{"name": "locked", "reason": "read-only"}]
        assert any("read-only" in warning for warning in payload["warnings"])

    def test_warns_about_required_field_left_empty(
        self, form_pdf: Path, tmp_path: Path
    ):
        empty_required = tmp_path / "empty-required.pdf"
        with pikepdf.open(form_pdf) as pdf:
            for field in pdf.Root["/AcroForm"]["/Fields"]:
                if str(field.get("/T")) == "name":
                    field["/V"] = pikepdf.String("")
            pdf.save(empty_required)

        payload = forms.fill_form_data(
            empty_required, {"agree": True}, output_pdf=tmp_path / "out.pdf"
        )

        assert any(
            "Required field 'name'" in warning for warning in payload["warnings"]
        )

    def test_in_place_keeps_backup(self, form_pdf: Path):
        original = form_pdf.read_bytes()
        backup = form_pdf.with_name(form_pdf.name + ".bak")

        payload = forms.fill_form_data(form_pdf, {"name": "InPlace"}, in_place=True)

        assert payload["in_place"] is True
        assert payload["backup"] == str(backup)
        assert backup.read_bytes() == original
        assert form_pdf.read_bytes() != original
        with pikepdf.open(form_pdf) as pdf:
            name_field = next(
                field
                for field in pdf.Root["/AcroForm"]["/Fields"]
                if str(field.get("/T")) == "name"
            )
            assert str(name_field["/V"]) == "InPlace"

    def test_refuses_existing_output(self, form_pdf: Path, tmp_path: Path):
        output_path = tmp_path / "exists.pdf"
        output_path.write_bytes(b"not a pdf")

        with pytest.raises(CalpdfError, match="already exists"):
            forms.fill_form_data(form_pdf, {"name": "X"}, output_pdf=output_path)

    def test_overwrites_existing_output_with_the_flag(
        self, form_pdf: Path, tmp_path: Path
    ):
        output_path = tmp_path / "exists.pdf"
        output_path.write_bytes(b"not a pdf")

        payload = forms.fill_form_data(
            form_pdf, {"name": "X"}, output_pdf=output_path, overwrite=True
        )

        assert payload["output"] == str(output_path.resolve())
        with pikepdf.open(output_path) as pdf:
            fields = {
                str(field["/T"]): field
                for field in pdf.Root["/AcroForm"]["/Fields"]
                if "/T" in field
            }
            assert str(fields["name"]["/V"]) == "X"

    def test_rejects_both_output_and_in_place(self, form_pdf: Path, tmp_path: Path):
        with pytest.raises(CalpdfError, match="not both"):
            forms.fill_form_data(
                form_pdf,
                {"name": "X"},
                output_pdf=tmp_path / "out.pdf",
                in_place=True,
            )

    def test_requires_a_write_target(self, form_pdf: Path):
        with pytest.raises(CalpdfError, match="Provide --output or --in-place"):
            forms.fill_form_data(form_pdf, {"name": "X"})

    def test_encrypted_input_requires_password(self, encrypted_pdf: Path):
        with pytest.raises(CalpdfError) as info:
            forms.read_form_fields(encrypted_pdf)

        assert info.value.code == ErrorCode.ENCRYPTED

    def test_encrypted_input_opens_with_password(
        self, encrypted_pdf: Path, tmp_path: Path
    ):
        payload = forms.read_form_fields(encrypted_pdf, password="secret")
        assert any(field["name"] == "name" for field in payload["fields"])

        result = forms.fill_form_data(
            encrypted_pdf,
            {"name": "Eve"},
            output_pdf=tmp_path / "decrypted-filled.pdf",
            password="secret",
        )
        assert any("without encryption" in warning for warning in result["warnings"])


class TestFlatten:
    def test_flatten_removes_fields_and_keeps_appearances(
        self, plain_form_pdf: Path, tmp_path: Path
    ):
        output_path = tmp_path / "flat.pdf"
        payload = forms.fill_form_data(
            plain_form_pdf,
            {"name": "Flat"},
            output_pdf=output_path,
            flatten=True,
        )

        assert payload["flattened"] is True
        with pikepdf.open(output_path) as pdf:
            assert "/AcroForm" not in pdf.Root
            for page in pdf.pages:
                annotations = page.obj.get("/Annots", pikepdf.Array())
                assert all(
                    annotation.get("/Subtype") != pikepdf.Name("/Widget")
                    for annotation in annotations
                )
            page = pdf.pages[0]
            page.contents_coalesce()
            contents = page.obj["/Contents"].read_bytes()
            assert b"Do" in contents

    def test_flatten_refuses_missing_appearance(self, form_pdf: Path, tmp_path: Path):
        with pytest.raises(CalpdfError, match="Cannot flatten") as info:
            forms.fill_form_data(
                form_pdf,
                {"name": "X"},
                output_pdf=tmp_path / "flat.pdf",
                flatten=True,
            )

        assert "signature" in str(info.value)


cli_app = typer.Typer()
cli_app.command("form-fields")(forms.form_fields)
cli_app.command("fill-form")(forms.fill_form)
runner = CliRunner()


class TestCLI:
    def test_form_fields_json(self, form_pdf: Path):
        result = runner.invoke(cli_app, ["form-fields", str(form_pdf)])

        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["fields"]

    def test_form_fields_text(self, form_pdf: Path):
        result = runner.invoke(
            cli_app, ["form-fields", str(form_pdf), "--format", "text"]
        )

        assert result.exit_code == 0, result.output
        assert "name: text" in result.output

    def test_fill_form_from_data_file(self, form_pdf: Path, tmp_path: Path):
        data_file = tmp_path / "data.json"
        data_file.write_text(json.dumps({"name": "Cli"}), encoding="utf-8")
        output_path = tmp_path / "cli.pdf"

        result = runner.invoke(
            cli_app,
            [
                "fill-form",
                str(form_pdf),
                "--data",
                str(data_file),
                "--output",
                str(output_path),
            ],
        )

        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["applied"] == {"name": "Cli"}
        assert output_path.is_file()

    def test_password_file(self, encrypted_pdf: Path, tmp_path: Path):
        password_file = tmp_path / "password.txt"
        password_file.write_text("secret\n", encoding="utf-8")

        result = runner.invoke(
            cli_app,
            [
                "form-fields",
                str(encrypted_pdf),
                "--password-file",
                str(password_file),
            ],
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["fields"]

    def test_encrypted_in_place_requires_opt_in(self, form_pdf: Path, tmp_path: Path):
        encrypted = tmp_path / "encrypted-form.pdf"
        with pikepdf.open(form_pdf) as pdf:
            pdf.save(
                encrypted,
                encryption=pikepdf.Encryption(owner="owner", user="secret", R=6),
            )
        data_file = tmp_path / "data.json"
        data_file.write_text(json.dumps({"name": "Cli"}), encoding="utf-8")
        password_file = tmp_path / "password.txt"
        password_file.write_text("secret\n", encoding="utf-8")
        args = [
            "fill-form",
            str(encrypted),
            "--data",
            str(data_file),
            "--password-file",
            str(password_file),
            "--in-place",
        ]

        refused = runner.invoke(cli_app, args)

        assert refused.exit_code == 1
        assert "decrypt-in-place" in refused.output

        allowed = runner.invoke(cli_app, [*args, "--decrypt-in-place"])

        assert allowed.exit_code == 0, allowed.output
        assert json.loads(allowed.output)["in_place"] is True

    def test_signed_input_is_refused(self, signed_pdf: Path, tmp_path: Path):
        data_file = tmp_path / "data.json"
        data_file.write_text(json.dumps({"name": "Cli"}), encoding="utf-8")

        result = runner.invoke(
            cli_app,
            [
                "fill-form",
                str(signed_pdf),
                "--data",
                str(data_file),
                "--output",
                str(tmp_path / "out.pdf"),
            ],
        )

        assert result.exit_code == 1
        assert "digitally signed" in result.output
