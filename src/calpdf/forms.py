"""AcroForm field inventory and filling.

``form-fields`` traverses the AcroForm field tree and reports every field with
its inherited type, value, flags, options, and page. ``fill-form`` validates a
JSON object of field values, fills them with pypdf (which regenerates text and
choice appearances), and writes the result atomically.
"""

from __future__ import annotations

import io
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, NoReturn, Optional

import pikepdf
import typer
from pypdf import PdfReader, PdfWriter

from calpdf import document, errors, output
from calpdf.common import (
    AppError,
    atomic_write,
    create_backup,
    locked_paths,
    message,
    same_path,
    validate_input_file,
    validate_output_dir,
    warn_about_recovery,
)
from calpdf.errors import CalpdfError, ErrorCode

_SCHEMA_VERSION = 1
_MAX_FIELD_DEPTH = 32

# Field flags (/Ff), numbered from 1 in the PDF specification.
_FF_READ_ONLY = 1 << 0
_FF_REQUIRED = 1 << 1
_FF_RADIO = 1 << 15
_FF_PUSHBUTTON = 1 << 16
_FF_COMBO = 1 << 17
_FF_EDIT = 1 << 18
_FF_MULTISELECT = 1 << 21

# Annotation flag bit 7 (ReadOnly) on a widget annotation.
_ANNOT_READ_ONLY = 1 << 6


class OutputFormat(str, Enum):
    json = "json"
    text = "text"


# ---------------------------------------------------------------------------
# Small PDF object helpers
# ---------------------------------------------------------------------------


def _entry(node: Any, key: str, default: Any = None) -> Any:
    """Read *key* from a pikepdf object, returning *default* when absent."""
    try:
        return node.get(key, default)
    except (AttributeError, TypeError):
        return default


def _plain(value: Any) -> Any:
    """Convert a pikepdf value into a JSON-serializable Python value."""
    if value is None:
        return None
    if isinstance(value, pikepdf.Array):
        return [_plain(item) for item in value]
    if isinstance(value, pikepdf.Dictionary):
        return None
    if isinstance(value, pikepdf.Stream):
        return None
    if isinstance(value, (pikepdf.String, pikepdf.Name)):
        return str(value)
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    return str(value)


def _flag(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _join_name(prefix: str, name: str) -> str:
    if prefix and name:
        return f"{prefix}.{name}"
    return prefix or name


def _normalize_options(options: Any) -> list[Any]:
    result: list[Any] = []
    if not isinstance(options, pikepdf.Array):
        return result
    for item in options:
        if isinstance(item, pikepdf.Array) and len(item) >= 2:
            result.append([_plain(item[0]), _plain(item[1])])
        else:
            result.append(_plain(item))
    return result


def _option_values(options: list[Any]) -> list[str]:
    values: list[str] = []
    for option in options:
        if isinstance(option, list) and len(option) >= 2:
            values.extend(str(part) for part in option[:2])
        elif option is not None:
            values.append(str(option))
    return values


# ---------------------------------------------------------------------------
# Field tree traversal
# ---------------------------------------------------------------------------


@dataclass
class _Inherited:
    """Values a field inherits from its ancestors in the field tree."""

    field_type: Any = None
    flags: int = 0
    value: Any = None
    default: Any = None
    options: Any = None


@dataclass
class _PageContext:
    by_annotation: dict[tuple[int, int], int]
    by_page: dict[tuple[int, int], int]


def _object_key(node: Any) -> tuple[int, int]:
    try:
        return tuple(node.objgen)
    except (AttributeError, TypeError):
        return (0, 0)


def _page_context(pdf: pikepdf.Pdf) -> _PageContext:
    by_annotation: dict[tuple[int, int], int] = {}
    by_page: dict[tuple[int, int], int] = {}
    for number, page in enumerate(pdf.pages, start=1):
        by_page[_object_key(page.obj)] = number
        annotations = _entry(page.obj, "/Annots")
        if not isinstance(annotations, pikepdf.Array):
            continue
        for annotation in annotations:
            key = _object_key(annotation)
            if key != (0, 0):
                by_annotation[key] = number
    return _PageContext(by_annotation=by_annotation, by_page=by_page)


def _widget_page(widget: Any, context: _PageContext) -> Optional[int]:
    page = context.by_annotation.get(_object_key(widget))
    if page is not None:
        return page
    parent = _entry(widget, "/P")
    if parent is not None:
        return context.by_page.get(_object_key(parent))
    return None


def _widget_states(widget: Any) -> list[str]:
    """Return the appearance state names of one widget, such as /Off and /Yes."""
    appearance = _entry(widget, "/AP")
    normal = _entry(appearance, "/N") if appearance is not None else None
    if isinstance(normal, pikepdf.Dictionary):
        return [str(key) for key in normal]
    return []


def _widget_read_only(widget: Any) -> bool:
    return bool(_flag(_entry(widget, "/F", 0)) & _ANNOT_READ_ONLY)


def _split_kids(node: Any) -> tuple[list[Any], list[Any]]:
    """Split /Kids into child fields and widget annotations."""
    children: list[Any] = []
    widgets: list[Any] = []
    kids = _entry(node, "/Kids")
    if isinstance(kids, pikepdf.Array):
        for kid in kids:
            if (
                _entry(kid, "/Subtype") == pikepdf.Name("/Widget")
                and _entry(kid, "/T") is None
            ):
                widgets.append(kid)
            else:
                children.append(kid)
    if _entry(node, "/Subtype") == pikepdf.Name("/Widget"):
        widgets.insert(0, node)
    return children, widgets


def _field_type(field_type: Any, flags: int) -> str:
    if field_type == pikepdf.Name("/Tx"):
        return "text"
    if field_type == pikepdf.Name("/Ch"):
        return "choice"
    if field_type == pikepdf.Name("/Sig"):
        return "signature"
    if field_type == pikepdf.Name("/Btn"):
        if flags & _FF_PUSHBUTTON:
            return "button"
        if flags & _FF_RADIO:
            return "radio"
        return "checkbox"
    return "unknown"


def _field_options(
    field_type: Any, flags: int, options: Any, widgets: list[Any]
) -> list[Any]:
    if field_type == pikepdf.Name("/Ch"):
        return _normalize_options(options)
    if field_type == pikepdf.Name("/Btn") and not flags & _FF_PUSHBUTTON:
        states: list[str] = []
        for widget in widgets:
            for state in _widget_states(widget):
                if state not in states:
                    states.append(state)
        return states
    return []


def _widget_kids(widgets: list[Any], context: _PageContext) -> list[dict[str, Any]]:
    result = []
    for widget in widgets:
        states = _widget_states(widget)
        if not states:
            continue
        state = _plain(_entry(widget, "/AS"))
        on_states = [item for item in states if item != "/Off"]
        result.append(
            {
                "name": (on_states[0] if on_states else state) or "",
                "page": _widget_page(widget, context),
                "value": state,
            }
        )
    return result


def _record(
    full_name: str,
    field_type: Any,
    flags: int,
    value: Any,
    default: Any,
    options: Any,
    widgets: list[Any],
    context: _PageContext,
    kids: list[dict[str, Any]],
) -> dict[str, Any]:
    pages = sorted(
        {
            page
            for page in (_widget_page(widget, context) for widget in widgets)
            if page is not None
        }
    )
    read_only = bool(flags & _FF_READ_ONLY) or any(
        _widget_read_only(widget) for widget in widgets
    )
    return {
        "name": full_name,
        "type": _field_type(field_type, flags),
        "value": _plain(value),
        "defaultValue": _plain(default),
        "options": _field_options(field_type, flags, options, widgets),
        "readOnly": read_only,
        "required": bool(flags & _FF_REQUIRED),
        "page": pages[0] if pages else None,
        "kids": kids,
        "flags": flags,
    }


def _visit_field(
    node: Any,
    prefix: str,
    inherited: _Inherited,
    context: _PageContext,
    depth: int = 0,
) -> list[dict[str, Any]]:
    if depth > _MAX_FIELD_DEPTH:
        return []

    raw_name = _entry(node, "/T")
    name = str(_plain(raw_name)) if raw_name is not None else ""
    full_name = _join_name(prefix, name)

    field_type = _entry(node, "/FT")
    if field_type is None:
        field_type = inherited.field_type

    raw_flags = _entry(node, "/Ff")
    flags = _flag(raw_flags) if raw_flags is not None else inherited.flags

    value = _entry(node, "/V")
    if value is None:
        value = inherited.value

    default = _entry(node, "/DV")
    if default is None:
        default = inherited.default

    options = _entry(node, "/Opt")
    if options is None:
        options = inherited.options

    passed_down = _Inherited(
        field_type=field_type,
        flags=flags,
        value=value,
        default=default,
        options=options,
    )

    children, widgets = _split_kids(node)
    records: list[dict[str, Any]] = []
    kids: list[dict[str, Any]] = []
    for child in children:
        child_records = _visit_field(child, full_name, passed_down, context, depth + 1)
        records.extend(child_records)
        if child_records:
            first = child_records[0]
            kids.append(
                {
                    "name": first["name"],
                    "page": first["page"],
                    "value": first["value"],
                }
            )
    if widgets and not children:
        kids = _widget_kids(widgets, context)

    own = _record(
        full_name,
        field_type,
        flags,
        value,
        default,
        options,
        widgets,
        context,
        kids,
    )
    return [own, *records]


def _read_field_records(pdf: pikepdf.Pdf) -> list[dict[str, Any]]:
    acro_form = _entry(pdf.Root, "/AcroForm")
    if acro_form is None:
        return []
    fields = _entry(acro_form, "/Fields")
    if not isinstance(fields, pikepdf.Array):
        return []
    context = _page_context(pdf)
    records: list[dict[str, Any]] = []
    for node in fields:
        records.extend(_visit_field(node, "", _Inherited(), context))
    return records


def _has_xfa(pdf: pikepdf.Pdf) -> bool:
    acro_form = _entry(pdf.Root, "/AcroForm")
    return acro_form is not None and _entry(acro_form, "/XFA") is not None


# ---------------------------------------------------------------------------
# Opening encrypted input
# ---------------------------------------------------------------------------


def _open_pdf(path: Path, password: Optional[str] = None) -> pikepdf.Pdf:
    try:
        pdf = pikepdf.open(path, password=password or "")
    except pikepdf.PasswordError as exc:
        raise CalpdfError(
            f"'{path}' is encrypted. Provide the password with --password-file.",
            code=ErrorCode.ENCRYPTED,
            detail={"path": str(path), "reason": "password_required"},
        ) from exc
    except pikepdf.PdfError as exc:
        raise CalpdfError(
            f"Could not read '{path}': {message(exc)}",
            code=ErrorCode.INVALID_PDF,
            detail={"path": str(path)},
        ) from exc
    warn_about_recovery(pdf)
    return pdf


def _read_password(password_file: Optional[Path]) -> Optional[str]:
    """Read a password from a file. Passwords never appear on argv."""
    if password_file is None:
        return None
    try:
        text = password_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise AppError(
            f"Could not read password file '{password_file}': {message(exc)}"
        ) from exc
    return text.rstrip("\r\n")


# ---------------------------------------------------------------------------
# Library API: field inventory
# ---------------------------------------------------------------------------


def read_form_fields(input_pdf: Path, password: Optional[str] = None) -> dict[str, Any]:
    """Return the AcroForm inventory of *input_pdf* as a JSON-ready object."""
    validate_input_file(input_pdf, label="Input PDF")
    with _open_pdf(input_pdf, password) as pdf:
        if len(pdf.pages) == 0:
            raise CalpdfError(
                "Input PDF has no pages.",
                code=ErrorCode.INVALID_PDF,
                detail={"path": str(input_pdf)},
            )
        records = _read_field_records(pdf)
        payload: dict[str, Any] = {
            "schemaVersion": _SCHEMA_VERSION,
            "file": str(input_pdf.expanduser().resolve()),
            "pages": len(pdf.pages),
            "xfa": _has_xfa(pdf),
            "fields": records,
        }
    if payload["xfa"]:
        payload["warnings"] = [
            "This PDF contains an XFA form. XFA forms cannot be filled by calpdf."
        ]
    else:
        payload["warnings"] = []
    return payload


# ---------------------------------------------------------------------------
# Library API: filling
# ---------------------------------------------------------------------------


def _group_by_name(
    records: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        grouped.setdefault(record["name"], []).append(record)
    return grouped


def _validation(message_text: str, detail: Optional[dict[str, Any]] = None) -> NoReturn:
    raise CalpdfError(message_text, code=ErrorCode.VALIDATION, detail=detail or {})


def _on_states(record: dict[str, Any]) -> list[str]:
    return [state for state in record["options"] if state != "/Off"]


def _normalize_state(value: str) -> str:
    return value if value.startswith("/") else f"/{value}"


def _validate_value(record: dict[str, Any], value: Any) -> Any:
    name = record["name"]
    field_type = record["type"]

    if field_type == "text":
        if not isinstance(value, str):
            _validation(f"Field '{name}' expects a string, got {type(value).__name__}.")
        return value

    if field_type == "checkbox":
        states = _on_states(record)
        if isinstance(value, bool):
            if value:
                if not states:
                    _validation(f"Checkbox '{name}' has no on state to select.")
                return states[0]
            return "/Off"
        if isinstance(value, str):
            state = _normalize_state(value)
            if state in record["options"]:
                return state
        _validation(
            f"Checkbox '{name}' expects true, false, or one of "
            f"{record['options']}, got {value!r}."
        )

    if field_type == "radio":
        if not isinstance(value, str):
            _validation(
                f"Radio field '{name}' expects a string, got {type(value).__name__}."
            )
        state = _normalize_state(value)
        if state not in record["options"]:
            _validation(
                f"Radio field '{name}' has no option '{state}'. "
                f"Available options: {record['options']}."
            )
        return state

    if field_type == "choice":
        options = _option_values(record["options"])
        editable = bool(record["flags"] & _FF_EDIT)
        if isinstance(value, list):
            if not record["flags"] & _FF_MULTISELECT:
                _validation(f"Choice field '{name}' does not accept a list of values.")
            if not all(isinstance(item, str) for item in value):
                _validation(f"Choice field '{name}' expects a list of strings.")
            for item in value:
                if options and item not in options and not editable:
                    _validation(
                        f"'{item}' is not an option of choice field '{name}'. "
                        f"Available options: {options}."
                    )
            return value
        if not isinstance(value, str):
            _validation(
                f"Choice field '{name}' expects a string, got {type(value).__name__}."
            )
        if options and value not in options and not editable:
            _validation(
                f"'{value}' is not an option of choice field '{name}'. "
                f"Available options: {options}."
            )
        return value

    if field_type == "signature":
        _validation(f"Field '{name}' is a signature field and cannot be filled.")

    _validation(f"Field '{name}' has type '{field_type}' and cannot be filled.")


def _validate_data(
    data: Any, grouped: dict[str, list[dict[str, Any]]]
) -> dict[str, Any]:
    if not isinstance(data, dict):
        _validation("Form data must be a JSON object mapping field names to values.")
    normalized: dict[str, Any] = {}
    for name, value in data.items():
        if not isinstance(name, str):
            _validation("Form data keys must be field name strings.")
        matches = grouped.get(name, [])
        if not matches:
            _validation(f"Unknown form field '{name}'.")
        if any(record["type"] == "signature" for record in matches):
            _validation(f"Field '{name}' is a signature field and cannot be filled.")
        if len(matches) > 1:
            _validation(
                f"Field name '{name}' is ambiguous: it occurs {len(matches)} times."
            )
        normalized[name] = _validate_value(matches[0], value)
    return normalized


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == "/Off" or value == []


def _current_writer_value(record: dict[str, Any]) -> Any:
    """A pypdf-compatible value for the field's current state."""
    value = record["value"]
    if record["type"] in ("checkbox", "radio"):
        return value if isinstance(value, str) and value else "/Off"
    if record["type"] == "choice":
        if isinstance(value, list):
            return value
        return "" if value is None else str(value)
    if record["type"] == "text":
        return "" if value is None else str(value)
    return None


def _annotation_field_name(annotation: Any) -> str:
    names: list[str] = []
    node: Any = annotation
    for _ in range(_MAX_FIELD_DEPTH):
        if node is None:
            break
        part = node.get("/T")
        if part:
            names.append(str(part))
        parent = node.get("/Parent")
        node = parent.get_object() if parent is not None else None
    return ".".join(reversed(names)) or "(unnamed)"


def _missing_appearances(writer: PdfWriter) -> list[str]:
    missing: set[str] = set()
    for page in writer.pages:
        annotations = page.get("/Annots")
        if not annotations:
            continue
        for reference in annotations:
            annotation = reference.get_object()
            if annotation.get("/Subtype") != "/Widget":
                continue
            appearance = annotation.get("/AP")
            normal = appearance.get("/N") if appearance else None
            if normal is None:
                missing.add(_annotation_field_name(annotation))
    return sorted(missing)


def _ensure_resources(page: pikepdf.Page) -> None:
    """Give *page* its own /Resources before adding an XObject to them."""
    obj = page.obj
    if "/Resources" in obj:
        return
    inherited = None
    node: Any = obj
    for _ in range(_MAX_FIELD_DEPTH):
        parent = _entry(node, "/Parent")
        if parent is None:
            break
        if "/Resources" in parent:
            inherited = parent["/Resources"]
            break
        node = parent
    resources = pikepdf.Dictionary()
    if isinstance(inherited, pikepdf.Dictionary):
        for key in inherited:
            name = str(key)
            resources[name] = inherited[name]
        xobjects = _entry(resources, "/XObject")
        if isinstance(xobjects, pikepdf.Dictionary):
            copy = pikepdf.Dictionary()
            for key in xobjects:
                name = str(key)
                copy[name] = xobjects[name]
            resources["/XObject"] = copy
    obj["/Resources"] = resources


def _appearance_stream(annotation: Any) -> Any:
    appearance = _entry(annotation, "/AP")
    normal = _entry(appearance, "/N") if appearance is not None else None
    if isinstance(normal, pikepdf.Stream):
        return normal
    if not isinstance(normal, pikepdf.Dictionary):
        return None
    state = _entry(annotation, "/AS")
    if state is None:
        parent = _entry(annotation, "/Parent")
        state = _entry(parent, "/V") if parent is not None else None
    if state is not None:
        for key in normal:
            if str(key) == str(state):
                candidate = normal[str(key)]
                if isinstance(candidate, pikepdf.Stream):
                    return candidate
    for key in normal:
        candidate = normal[str(key)]
        if isinstance(candidate, pikepdf.Stream):
            return candidate
    return None


def _stamp_appearance(page: pikepdf.Page, annotation: Any, appearance: Any) -> None:
    rect = [float(item) for item in _entry(annotation, "/Rect", [])]
    bbox = [float(item) for item in _entry(appearance, "/BBox", [0, 0, 1, 1])]
    if len(rect) < 4 or len(bbox) < 4:
        raise CalpdfError(
            "Cannot flatten: a widget has no usable /Rect or appearance /BBox.",
            code=ErrorCode.VALIDATION,
        )
    width = bbox[2] - bbox[0]
    height = bbox[3] - bbox[1]
    scale_x = (rect[2] - rect[0]) / width if width else 1.0
    scale_y = (rect[3] - rect[1]) / height if height else 1.0
    translate_x = rect[0] - bbox[0] * scale_x
    translate_y = rect[1] - bbox[1] * scale_y
    _ensure_resources(page)
    name = page.add_resource(appearance, pikepdf.Name("/XObject"), prefix="Fm")
    content = (
        f"q {scale_x:.4f} 0 0 {scale_y:.4f} "
        f"{translate_x:.4f} {translate_y:.4f} cm {name} Do Q"
    ).encode()
    page.contents_add(content)


def _flatten_pdf(pdf: pikepdf.Pdf) -> None:
    for page in pdf.pages:
        annotations = _entry(page.obj, "/Annots")
        if not isinstance(annotations, pikepdf.Array):
            continue
        kept = []
        for annotation in annotations:
            if _entry(annotation, "/Subtype") != pikepdf.Name("/Widget"):
                kept.append(annotation)
                continue
            appearance = _appearance_stream(annotation)
            if appearance is None:
                name = _annotation_field_name(annotation)
                raise CalpdfError(
                    f"Cannot flatten: field '{name}' has no appearance stream. "
                    "Fill the field first or omit --flatten.",
                    code=ErrorCode.VALIDATION,
                )
            _stamp_appearance(page, annotation, appearance)
        if kept:
            page.obj["/Annots"] = pikepdf.Array(kept)
        else:
            del page.obj["/Annots"]
    if "/AcroForm" in pdf.Root:
        del pdf.Root["/AcroForm"]


def _atomic_write(
    target: Path, data: bytes, *, expected: Optional[os.stat_result] = None
) -> None:
    atomic_write(
        target,
        lambda path: path.write_bytes(data),
        expected_stat=expected,
    )


def _write_output(
    target: Path,
    data: bytes,
    in_place: bool,
    *,
    expected: Optional[os.stat_result] = None,
) -> Optional[Path]:
    backup: Optional[Path] = None
    if in_place:
        backup = target.with_name(target.name + ".bak")
        create_backup(target, backup)
    try:
        _atomic_write(target, data, expected=expected)
    except OSError as exc:
        raise CalpdfError(
            f"Could not write '{target}': {message(exc)}",
            code=ErrorCode.WRITE,
            detail={"path": str(target), "reason": "io_error"},
        ) from exc
    return backup


def fill_form_data(
    input_pdf: Path,
    data: Any,
    output_pdf: Optional[Path] = None,
    in_place: bool = False,
    flatten: bool = False,
    password: Optional[str] = None,
    overwrite: bool = False,
    decrypt_in_place: bool = False,
    invalidate_signatures: bool = False,
) -> dict[str, Any]:
    """Fill *input_pdf* with *data* and return a JSON-ready result object."""
    validate_input_file(input_pdf, label="Input PDF")
    if output_pdf is not None and in_place:
        raise CalpdfError(
            "Use either --output or --in-place, not both.",
            code=ErrorCode.ARGUMENT,
        )
    if output_pdf is None and not in_place:
        raise CalpdfError(
            "Provide --output or --in-place.",
            code=ErrorCode.ARGUMENT,
        )
    target_in_place = in_place or (
        output_pdf is not None and same_path(input_pdf, output_pdf)
    )
    target = input_pdf.resolve() if target_in_place else output_pdf
    assert target is not None  # guaranteed by the checks above
    if not target_in_place:
        validate_output_dir(target)
        if target.exists() and not overwrite:
            raise CalpdfError(
                f"Output '{target}' already exists. Choose another path or "
                "pass --overwrite.",
                code=ErrorCode.WRITE,
                detail={"path": str(target), "overwrite": False},
            )

    with locked_paths(target):
        expected = target.stat() if target_in_place and target.exists() else None
        encrypted = False
        with _open_pdf(input_pdf, password) as pdf:
            encrypted = pdf.is_encrypted
            signed = document.signature_names(pdf)
            if signed and not invalidate_signatures:
                raise CalpdfError(
                    f"'{input_pdf}' is digitally signed ({', '.join(signed)}). "
                    "Filling the form invalidates the signature. Pass "
                    "--invalidate-signatures to proceed anyway.",
                    code=ErrorCode.WRITE,
                    detail={"path": str(input_pdf), "reason": "signed"},
                )
            if _has_xfa(pdf):
                raise CalpdfError(
                    "This PDF contains an XFA form. XFA forms cannot be filled.",
                    code=ErrorCode.VALIDATION,
                    detail={"path": str(input_pdf)},
                )
            records = _read_field_records(pdf)

        if not records:
            raise CalpdfError(
                "This PDF has no AcroForm fields to fill.",
                code=ErrorCode.VALIDATION,
                detail={"path": str(input_pdf)},
            )

        grouped = _group_by_name(records)
        normalized = _validate_data(data, grouped)

        applied: dict[str, Any] = {}
        skipped: list[dict[str, str]] = []
        warnings: list[str] = []
        for name, value in normalized.items():
            if grouped[name][0]["readOnly"]:
                skipped.append({"name": name, "reason": "read-only"})
                warnings.append(f"Field '{name}' is read-only and was skipped.")
                continue
            applied[name] = value

        for record in records:
            if not record["required"] or record["type"] == "signature":
                continue
            name = record["name"]
            current = applied.get(name, record["value"])
            if _is_empty(current):
                warnings.append(f"Required field '{name}' is left empty.")

        reader = PdfReader(str(input_pdf))
        if reader.is_encrypted:
            if password is None:
                raise CalpdfError(
                    f"'{input_pdf}' is encrypted. Provide the password with "
                    "--password-file.",
                    code=ErrorCode.ENCRYPTED,
                    detail={"path": str(input_pdf), "reason": "password_required"},
                )
            if not reader.decrypt(password):
                raise CalpdfError(
                    f"Could not decrypt '{input_pdf}' with the provided password.",
                    code=ErrorCode.ENCRYPTED,
                    detail={"path": str(input_pdf), "reason": "wrong_password"},
                )
            warnings.append("The filled output is written without encryption.")
            if target_in_place and not decrypt_in_place:
                raise CalpdfError(
                    f"'{input_pdf}' is encrypted and an in-place write would "
                    "replace it with an unencrypted PDF. Pass "
                    "--decrypt-in-place to allow that, or write to --output.",
                    code=ErrorCode.ENCRYPTED,
                    detail={
                        "path": str(input_pdf),
                        "reason": "encryption_would_be_removed",
                    },
                )

        writer = PdfWriter()
        writer.append(reader)
        writer.set_need_appearances_writer(True)

        mapping = dict(applied)
        if flatten:
            for name, matches in grouped.items():
                if name in mapping:
                    continue
                record = matches[0]
                if record["type"] == "signature":
                    continue
                current = _current_writer_value(record)
                if current is not None:
                    mapping[name] = current

        writer.update_page_form_field_values(None, mapping, auto_regenerate=True)

        if flatten:
            missing = _missing_appearances(writer)
            if missing:
                raise CalpdfError(
                    "Cannot flatten: no appearance stream for field(s): "
                    f"{', '.join(missing)}. Fill the fields first or omit --flatten.",
                    code=ErrorCode.VALIDATION,
                    detail={"fields": missing},
                )

        buffer = io.BytesIO()
        writer.write(buffer)
        data_bytes = buffer.getvalue()

        if flatten:
            with pikepdf.open(io.BytesIO(data_bytes)) as filled:
                _flatten_pdf(filled)
                flattened_buffer = io.BytesIO()
                filled.save(flattened_buffer)
                data_bytes = flattened_buffer.getvalue()

        backup = _write_output(target, data_bytes, target_in_place, expected=expected)
        return {
            "schemaVersion": _SCHEMA_VERSION,
            "file": str(input_pdf.expanduser().resolve()),
            "applied": applied,
            "skipped": skipped,
            "warnings": warnings,
            "output": str(target.expanduser().resolve()),
            "inPlace": target_in_place,
            "backup": str(backup) if backup is not None else None,
            "flattened": flatten,
            "encrypted": encrypted,
        }


# ---------------------------------------------------------------------------
# CLI commands
# ---------------------------------------------------------------------------


def _run(action: Callable[[], None]) -> None:
    try:
        action()
    except typer.Exit:
        raise
    except AppError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:  # noqa: BLE001 - the CLI boundary reports everything
        errors.emit(exc)
        raise typer.Exit(1) from None


def _render_fields_text(payload: dict[str, Any]) -> None:
    output.info(f"File: {payload['file']}")
    if payload["xfa"]:
        output.warning("This PDF contains an XFA form.")
    fields = payload["fields"]
    if not fields:
        output.info("No AcroForm fields.")
        return
    for field in fields:
        tags = []
        if field["readOnly"]:
            tags.append("read-only")
        if field["required"]:
            tags.append("required")
        suffix = f" [{', '.join(tags)}]" if tags else ""
        page = f"page {field['page']}" if field["page"] else "no page"
        output.info(f"{field['name'] or '(unnamed)'}: {field['type']} ({page}){suffix}")
        if field["value"] is not None:
            output.detail(f"  value: {field['value']}")
        if field["defaultValue"] is not None:
            output.detail(f"  default: {field['defaultValue']}")
        if field["options"]:
            output.detail(f"  options: {field['options']}")
        for kid in field["kids"]:
            output.detail(
                f"  kid: {kid['name']} (page {kid['page']}, value {kid['value']})"
            )


def _render_fill_text(payload: dict[str, Any]) -> None:
    for warning in payload["warnings"]:
        output.warning(warning)
    target = payload["output"]
    backup = f" (backup: '{payload['backup']}')" if payload["backup"] else ""
    output.success(
        f"Success: Filled {len(payload['applied'])} field(s) in '{target}'{backup}."
    )
    if payload["flattened"]:
        output.detail("The form was flattened.")


def form_fields(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    fmt: OutputFormat = typer.Option(
        OutputFormat.json,
        "--format",
        "-f",
        help="Output format: 'json' (default) or 'text'.",
    ),
    password_file: Optional[Path] = typer.Option(
        None,
        "--password-file",
        help="File containing the password for an encrypted PDF.",
    ),
) -> None:
    """List the AcroForm fields of a PDF."""

    def action() -> None:
        payload = read_form_fields(input_pdf, password=_read_password(password_file))
        if fmt == OutputFormat.json:
            output.raw(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            _render_fields_text(payload)

    _run(action)


def fill_form(
    input_pdf: Path = typer.Argument(..., help="Path to the input PDF file"),
    data_file: Path = typer.Option(
        ...,
        "--data",
        help="JSON object mapping field names to values.",
    ),
    output_pdf: Optional[Path] = typer.Option(
        None,
        "--output",
        "-o",
        help="Write the filled PDF to this path.",
    ),
    in_place: bool = typer.Option(
        False,
        "--in-place",
        help="Replace the input file, keeping a .bak backup.",
    ),
    flatten: bool = typer.Option(
        False,
        "--flatten",
        help="Stamp appearances and remove the form after filling.",
    ),
    password_file: Optional[Path] = typer.Option(
        None,
        "--password-file",
        help="File containing the password for an encrypted PDF.",
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing output file"
    ),
    decrypt_in_place: bool = typer.Option(
        False,
        "--decrypt-in-place",
        help="Allow an in-place write to replace an encrypted PDF with a plain one.",
    ),
    invalidate_signatures: bool = typer.Option(
        False,
        "--invalidate-signatures",
        help="Allow filling a digitally signed PDF, invalidating its signatures.",
    ),
    fmt: OutputFormat = typer.Option(
        OutputFormat.json,
        "--format",
        "-f",
        help="Output format: 'json' (default) or 'text'.",
    ),
) -> None:
    """Fill AcroForm fields from a JSON file."""

    def action() -> None:
        validate_input_file(data_file, label="Data file")
        try:
            data = json.loads(data_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CalpdfError(
                f"Invalid JSON in '{data_file}': {exc}",
                code=ErrorCode.VALIDATION,
                detail={"path": str(data_file)},
            ) from exc
        payload = fill_form_data(
            input_pdf,
            data,
            output_pdf=output_pdf,
            in_place=in_place,
            flatten=flatten,
            password=_read_password(password_file),
            overwrite=overwrite,
            decrypt_in_place=decrypt_in_place,
            invalidate_signatures=invalidate_signatures,
        )
        if fmt == OutputFormat.json:
            output.raw(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            _render_fill_text(payload)

    _run(action)
