import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pikepdf
import pytest
from PIL import Image
from typer.testing import CliRunner

from apps.library import apply as _lib_apply
from apps.library import calibre as _lib_calibre
from apps.library import planning as _lib_planning
from apps.library import records as _lib_records
from apps.library import report as _lib_report
from apps.library import snapshot as _lib_snapshot
from calpdf.library import (
    ApplyResult,
    BookFinding,
    BookRecord,
    CoverRecord,
    FormatRecord,
    LibraryError,
    Manifest,
    ManifestSummary,
    ReconcilePolicy,
    _ApplySession,
    _calibre_env,
    _calibre_kind,
    _calibre_processes,
    _calibredb,
    _cover_findings,
    _first_pdf,
    _images_match,
    _links_from_proposed,
    _live_pdf_matches_snapshot,
    _lock_file,
    _read_pdf_parse,
    _require_current,
    _Service,
    _snapshot_from_json,
    _split_authors,
    _sqldiff,
    _toc_findings,
    _verified_backup,
    finding_id,
    is_verified_result,
    library_app,
    load_manifest,
    plan_findings,
    render_report_table,
    save_manifest,
    scan_library,
    select_findings,
    snapshot_hash,
    verify_finding,
)
from calpdf.library import apply_finding as _library_apply_finding


def _patch_library(monkeypatch, target, value):
    """Patch a library name in every apps.library module that imported it."""
    parts = target.split(".")
    for mod in (
        _lib_records,
        _lib_snapshot,
        _lib_planning,
        _lib_calibre,
        _lib_apply,
        _lib_report,
    ):
        obj = mod
        for part in parts[:-1]:
            obj = getattr(obj, part, None)
            if obj is None:
                break
        if obj is not None and hasattr(obj, parts[-1]):
            monkeypatch.setattr(obj, parts[-1], value)


def apply_finding(finding, **kwargs):  # type: ignore[no-untyped-def]
    """Route legacy direct calls through a fresh pinned manifest.

    Non-dry apply now requires a manifest and manifest path (G3-34). Tests
    that call apply_finding directly with only a root get a manifest pinned
    to a scan taken at call time. Tests that pass a manifest are unchanged.
    The G3-34 test calls _library_apply_finding directly.
    """
    if (
        not kwargs.get("dry_run", True)
        and kwargs.get("manifest") is None
        and kwargs.get("manifest_path") is None
        and kwargs.get("root") is not None
    ):
        root = Path(kwargs["root"])
        manifest = Manifest(
            run="test-direct",
            library=str(root),
            snapshot_hash=snapshot_hash(scan_library(root)),
            policy=ReconcilePolicy(),
            findings=[finding],
            summary=ManifestSummary(
                books=3, findings=1, filtered=0, by_action={}, by_dimension={}
            ),
        )
        path = root.parent / "manifest.json"
        save_manifest(manifest, path)
        kwargs["manifest"] = manifest
        kwargs["manifest_path"] = path
    return _library_apply_finding(finding, **kwargs)


SCHEMA = """
CREATE TABLE books (
  id INTEGER PRIMARY KEY,
  title TEXT,
  path TEXT,
  series_index REAL
);
CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE books_authors_link (id INTEGER PRIMARY KEY, book INTEGER, author INTEGER);
CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE books_series_link (book INTEGER, series INTEGER);
CREATE TABLE data (book INTEGER, format TEXT, name TEXT);
CREATE TABLE identifiers (id INTEGER PRIMARY KEY, book INTEGER, type TEXT, val TEXT);
"""


def make_pdf(path: Path, *, pages: int = 2, title: str = "", author: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with pikepdf.new() as pdf:
        for _ in range(pages):
            pdf.add_blank_page(page_size=(200, 200))
        if title:
            pdf.docinfo["/Title"] = title
        if author:
            pdf.docinfo["/Author"] = author
        pdf.save(path)
    return path


def make_library(root: Path) -> dict[str, Path]:
    """A tiny Calibre library: a good book, a missing cover, and a sparse ToC."""
    root.mkdir(parents=True, exist_ok=True)
    files = {
        "good": make_pdf(
            root / "Good Author" / "Good Book (1)" / "Good Book.pdf",
            title="The Good Book",
            author="Good Author",
        ),
        "nocover": make_pdf(
            root / "No Cover" / "No Cover (2)" / "No Cover.pdf",
            pages=3,
            title="No Cover",
            author="No Cover Author",
        ),
        "sparse": make_pdf(
            root / "Sparse" / "Sparse (3)" / "Sparse.pdf",
            pages=4,
            title="Sparse",
            author="Sparse Author",
        ),
    }
    # A real cover for the good book.
    from PIL import Image

    Image.new("RGB", (400, 600), "white").save(
        root / "Good Author" / "Good Book (1)" / "cover.jpg"
    )
    database = sqlite3.connect(root / "metadata.db")
    try:
        database.executescript(SCHEMA)
        rows = [
            # Book 1 starts with an empty curated title. Only empty titles
            # are filled from PDF metadata, so plan finds a title proposal.
            (1, "", "Good Author/Good Book (1)", None),
            (2, "No Cover", "No Cover/No Cover (2)", None),
            (3, "Sparse", "Sparse/Sparse (3)", None),
        ]
        database.executemany("INSERT INTO books VALUES (?, ?, ?, ?)", rows)
        database.executemany(
            "INSERT INTO authors VALUES (?, ?)",
            [(1, "Good Author"), (2, "No Cover Author"), (3, "Sparse Author")],
        )
        database.executemany(
            "INSERT INTO books_authors_link (book, author) VALUES (?, ?)",
            [(1, 1), (2, 2), (3, 3)],
        )
        database.executemany(
            "INSERT INTO data VALUES (?, ?, ?)",
            [
                (1, "PDF", "Good Book"),
                (2, "PDF", "No Cover"),
                (3, "PDF", "Sparse"),
            ],
        )
        database.execute(
            "INSERT INTO identifiers (book, type, val) VALUES (1, 'isbn', '978')"
        )
        database.commit()
    finally:
        database.close()
    return files


@pytest.fixture(autouse=True)
def isolated_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real calibre-server may run on this host, so the tests hide it."""
    _patch_library(monkeypatch, "_calibre_processes", lambda: [])


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CALPDF_SCRATCH", str(tmp_path / "scratch"))
    root = tmp_path / "calibre"
    make_library(root)
    return root


def test_two_scans_have_the_same_hash(library: Path) -> None:
    first = scan_library(library)
    second = scan_library(library)
    assert snapshot_hash(first) == snapshot_hash(second)
    assert first.generated_at != "" and second.root == first.root


def test_scan_reads_formats_covers_and_toc(library: Path) -> None:
    snapshot = scan_library(library)
    by_id = {book.id: book for book in snapshot.books}
    assert len(by_id) == 3
    assert by_id[1].cover is not None
    assert by_id[1].cover.width == 400
    assert by_id[2].cover is None
    assert by_id[1].formats[0].pages == 2
    assert by_id[1].identifiers == {"isbn": "978"}
    assert by_id[1].toc is None


def test_scan_missing_root_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(LibraryError) as caught:
        scan_library(tmp_path / "nowhere")
    assert caught.value.code == "LIBRARY_NOT_FOUND"


def test_scan_refuses_a_symlink_escape(library: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    escaped = make_pdf(outside / "escaped.pdf")
    link = library / "Sparse" / "Sparse (3)" / "escaped.pdf"
    link.symlink_to(escaped)
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("INSERT INTO data VALUES (3, 'PDF', 'escaped')")
        database.commit()
    finally:
        database.close()
    with pytest.raises(LibraryError) as caught:
        scan_library(library)
    assert caught.value.code == "LIBRARY_OUTSIDE_ROOT"


def test_plan_rules(library: Path, tmp_path: Path) -> None:
    # An empty title on the first book and no authors on the second book.
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("UPDATE books SET title = '' WHERE id = 1")
        database.execute("DELETE FROM books_authors_link WHERE book = 2")
        database.commit()
    finally:
        database.close()
    manifest = plan_findings(
        scan_library(library),
        ReconcilePolicy(),
        cover_dir=tmp_path / "covers",
    )
    actions = {(finding.book_id, finding.action) for finding in manifest.findings}
    assert (1, "set_metadata") in actions  # empty title is filled
    assert (2, "set_metadata") in actions  # empty author list, PDF author exists
    assert (2, "replace_cover") in actions  # cover.jpg is missing
    assert manifest.summary.books == 3
    assert manifest.summary.by_action["set_metadata"] == 2


def test_plan_is_filtered_by_min_confidence(library: Path, tmp_path: Path) -> None:
    manifest = plan_findings(
        scan_library(library),
        ReconcilePolicy(min_confidence=0.95),
        cover_dir=tmp_path / "covers",
    )
    assert manifest.findings == []
    assert manifest.summary.filtered > 0


def test_plan_flags_duplicates(library: Path, tmp_path: Path) -> None:
    duplicate = library / "Sparse" / "Sparse (3)" / "copy.pdf"
    duplicate.write_bytes(
        (library / "Good Author" / "Good Book (1)" / "Good Book.pdf").read_bytes()
    )
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("INSERT INTO data VALUES (3, 'PDF', 'copy')")
        database.commit()
    finally:
        database.close()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    flagged = [
        finding for finding in manifest.findings if finding.action == "flag_duplicate"
    ]
    assert {finding.book_id for finding in flagged} == {1, 3}
    assert all(finding.confidence == 1.0 for finding in flagged)


def test_plan_flags_missing_and_unreadable(library: Path, tmp_path: Path) -> None:
    (library / "Good Author" / "Good Book (1)" / "Good Book.pdf").unlink()
    encrypted = library / "Sparse" / "Sparse (3)" / "encrypted.pdf"
    with pikepdf.new() as pdf:
        pdf.add_blank_page(page_size=(200, 200))
        pdf.save(
            encrypted,
            encryption=pikepdf.Encryption(owner="owner", user="user", R=6),
        )
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("INSERT INTO data VALUES (3, 'PDF', 'encrypted')")
        database.commit()
    finally:
        database.close()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    actions = {(finding.book_id, finding.action) for finding in manifest.findings}
    assert (1, "flag_missing") in actions
    assert (3, "flag_unreadable") in actions


def _fake_calibredb(directory: Path, log: Path) -> Path:
    script = directory / "calibredb"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "$@" >> {log}\n'
        'if [ "$1" = "check_library" ]; then exit 0; fi\n'
        "exit 0\n"
    )
    script.chmod(0o755)
    return script


def _finding(manifest: Manifest, finding_id: str) -> BookFinding:
    found = manifest.finding(finding_id)
    assert found is not None
    return found


def _metadata_finding(manifest: Manifest, book_id: int) -> BookFinding:
    return next(
        finding
        for finding in manifest.findings
        if finding.book_id == book_id
        and finding.action == "set_metadata"
        and "title" in (finding.proposed or {})
    )


def test_apply_dry_run_writes_nothing(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "calibredb.log"
    _fake_calibredb(tmp_path / "bin", log)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    finding = _metadata_finding(manifest, 1)
    result = apply_finding(finding, dry_run=True, root=library)
    assert result.dry_run
    assert result.error is None, result.error
    assert result.after_hash is None
    assert not log.exists()
    assert not (tmp_path / "scratch").exists()


def test_apply_refuses_a_stale_manifest(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("UPDATE books SET title = 'Changed' WHERE id = 1")
        database.commit()
    finally:
        database.close()
    finding = _metadata_finding(manifest, 1)
    with pytest.raises(LibraryError) as caught:
        apply_finding(
            finding,
            dry_run=False,
            manifest=manifest,
            manifest_path=manifest_path,
        )
    assert caught.value.code == "LIBRARY_MANIFEST_STALE"


def test_apply_metadata_merges_identifiers(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "calibredb.log"
    _fake_calibredb(tmp_path / "bin", log)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    finding = _metadata_finding(manifest, 1)
    finding.proposed = {"identifiers": {"doi": "10.1/x"}}
    finding.current = {}
    result = apply_finding(finding, dry_run=False, root=library)
    recorded = log.read_text()
    assert "identifiers:doi:10.1/x,isbn:978" in recorded
    # Merged identifiers stay local to the calibredb call (G3-46).
    assert finding.proposed == {"identifiers": {"doi": "10.1/x"}}
    # The fake calibredb does not change the database, so verification fails.
    assert result.verified is False
    assert result.error is not None and "LIBRARY_VERIFY_FAILED" in result.error
    assert result.backup is not None and (Path(result.backup) / "metadata.db").exists()


def test_apply_toc_stages_and_replaces(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CALPDF_SCRATCH", str(tmp_path / "scratch"))
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    finding = BookFinding(
        id=finding_id(3, "toc", "apply_toc", {}, {"entries": 2}),
        book_id=3,
        dimension="toc",
        action="apply_toc",
        current={"entries": 0},
        proposed={
            "entries": [
                {"title": "One", "page_number": 1, "children": []},
                {"title": "Two", "page_number": 2, "children": []},
            ]
        },
        confidence=0.7,
        evidence=["test"],
    )
    manifest.findings.append(finding)
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.verified is True, result.error
    after = hashlib.sha256(source.read_bytes()).hexdigest()
    assert after != before
    with pikepdf.open(source) as pdf:
        titles = [entry.title for entry in pdf.open_outline().root]
    assert titles == ["One", "Two"]
    assert result.backup is not None


def test_manifest_round_trip(library: Path, tmp_path: Path) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    path = tmp_path / "manifest.json"
    save_manifest(manifest, path)
    loaded = load_manifest(path)
    assert loaded.run == manifest.run
    assert loaded.snapshot_hash == manifest.snapshot_hash
    assert [finding.to_json() for finding in loaded.findings] == [
        finding.to_json() for finding in manifest.findings
    ]
    assert loaded.policy == manifest.policy


def test_report_table_is_narrow(library: Path, tmp_path: Path) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    table = render_report_table(manifest)
    assert f"book {manifest.findings[0].book_id}" in table
    assert all(len(line) <= 100 for line in table.splitlines())


def test_calibre_env_drops_the_venv_bin(monkeypatch: pytest.MonkeyPatch) -> None:
    venv_bin = str(Path(sys.executable).parent)
    monkeypatch.setenv("PATH", f"{venv_bin}:/usr/bin")
    parts = _calibre_env()["PATH"].split(":")
    assert venv_bin not in parts
    assert "/usr/bin" in parts


def test_calibre_processes_reads_proc() -> None:
    child = subprocess.Popen(["bash", "-c", "exec -a calibre-server sleep 30"])
    try:
        found = _calibre_processes()
        assert any(pid == child.pid for pid, _ in found)
    finally:
        child.kill()
        child.wait()


def test_apply_refuses_while_calibre_runs(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_library(
        monkeypatch,
        "_calibre_processes",
        lambda: [(4321, ["calibre-server", "/data/media/calibre"])],
    )
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=library.parent / "covers"
    )
    finding = _metadata_finding(manifest, 1)
    with pytest.raises(LibraryError) as caught:
        apply_finding(finding, dry_run=False, root=library)
    assert caught.value.code == "LIBRARY_DB_LOCKED"
    assert "calibre-server" in str(caught.value)


def test_verify_finding_requires_a_verified_write() -> None:
    result = ApplyResult(
        finding="find-00000000",
        book_id=1,
        action="set_metadata",
        dry_run=False,
        backup="/tmp/backup",
        before_hash="a",
        after_hash="b",
        verified=True,
    )
    assert is_verified_result(result)
    assert verify_finding(result) is True
    result.verified = False
    assert not is_verified_result(result)
    result.verified = True
    result.error = "LIBRARY_VERIFY_FAILED"
    assert not is_verified_result(result)


def test_report_json_payload(library: Path, tmp_path: Path) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    payload = json.loads(json.dumps(manifest.to_json()))
    assert payload["schema_version"] == 2
    assert payload["calpdf_version"]
    assert "calibre_version" in payload
    assert payload["summary"]["findings"] == len(manifest.findings)


# ---------------------------------------------------------------------------
# Regression tests for the library reconciliation review
# ---------------------------------------------------------------------------


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dummy_finding(
    action: str = "set_metadata",
    *,
    book_id: int = 1,
    current: object = None,
    proposed: object = None,
) -> BookFinding:
    return BookFinding(
        id=f"find-{action[:8]}",
        book_id=book_id,
        dimension="metadata" if action == "set_metadata" else "toc",
        action=action,
        current={} if current is None else current,
        proposed={"title": "Dummy"} if proposed is None else proposed,
        confidence=0.9,
        evidence=["test"],
    )


def _writing_calibredb(directory: Path, log: Path) -> Path:
    """A calibredb stub that really updates metadata.db, like Calibre would."""
    script = directory / "calibredb"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"""#!{sys.executable}
import sqlite3
import sys
from pathlib import Path

args = sys.argv[1:]
with open({str(log)!r}, "a") as log:
    log.write(" ".join(args) + "\\n")
if args and args[0] == "check_library":
    sys.exit(0)
book_id = int(args[1])
root = Path(args[args.index("--library-path") + 1])
fields = [args[i + 1] for i, arg in enumerate(args) if arg == "--field"]
connection = sqlite3.connect(root / "metadata.db")
try:
    for entry in fields:
        key, value = entry.split(":", 1)
        if key == "title":
            # Deliberately normalize case, as Calibre may.
            connection.execute(
                "UPDATE books SET title = ? WHERE id = ?", (value.title(), book_id)
            )
        elif key == "authors":
            names = [part.strip() for part in value.split("&") if part.strip()]
            connection.execute(
                "DELETE FROM books_authors_link WHERE book = ?", (book_id,)
            )
            next_id = connection.execute(
                "SELECT COALESCE(MAX(id), 0) + 1 FROM authors"
            ).fetchone()[0]
            for name in names:
                connection.execute(
                    "INSERT INTO authors (id, name) VALUES (?, ?)", (next_id, name)
                )
                connection.execute(
                    "INSERT INTO books_authors_link (book, author) VALUES (?, ?)",
                    (book_id, next_id),
                )
                next_id += 1
        elif key == "identifiers":
            connection.execute("DELETE FROM identifiers WHERE book = ?", (book_id,))
            for part in value.split(","):
                name, item = part.split(":", 1)
                connection.execute(
                    "INSERT INTO identifiers (book, type, val) VALUES (?, ?, ?)",
                    (book_id, name, item),
                )
        elif key == "series":
            connection.execute(
                "INSERT INTO series (id, name) VALUES (1, ?)", (value,)
            )
            connection.execute(
                "INSERT INTO books_series_link (book, series) VALUES (?, 1)",
                (book_id,),
            )
        elif key == "series_index":
            connection.execute(
                "UPDATE books SET series_index = ? WHERE id = ?",
                (float(value), book_id),
            )
        elif key == "cover":
            from PIL import Image

            row = connection.execute(
                "SELECT path FROM books WHERE id = ?", (book_id,)
            ).fetchone()
            target = root / row[0] / "cover.jpg"
            with Image.open(value) as image:
                image.convert("RGB").save(target, "JPEG", quality=80)
    connection.commit()
finally:
    connection.close()
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def test_changed_book_file_changes_the_snapshot_hash(library: Path) -> None:
    before = snapshot_hash(scan_library(library))
    make_pdf(
        library / "Good Author" / "Good Book (1)" / "Good Book.pdf",
        pages=3,
        title="The Good Book",
        author="Good Author",
    )
    assert snapshot_hash(scan_library(library)) != before


def test_changed_cover_changes_the_snapshot_hash(library: Path) -> None:
    before = snapshot_hash(scan_library(library))
    Image.new("RGB", (400, 600), "black").save(
        library / "Good Author" / "Good Book (1)" / "cover.jpg"
    )
    assert snapshot_hash(scan_library(library)) != before


def test_manifest_is_stale_after_a_book_file_changes(
    library: Path, tmp_path: Path
) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    finding = _metadata_finding(manifest, 1)
    make_pdf(
        library / "Good Author" / "Good Book (1)" / "Good Book.pdf",
        pages=3,
        title="The Good Book",
        author="Good Author",
    )
    with pytest.raises(LibraryError) as caught:
        apply_finding(
            finding,
            dry_run=False,
            manifest=manifest,
            manifest_path=manifest_path,
        )
    assert caught.value.code == "LIBRARY_MANIFEST_STALE"


def test_scan_refuses_a_cover_symlink_escape(library: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.jpg"
    Image.new("RGB", (10, 10), "red").save(outside)
    cover = library / "Sparse" / "Sparse (3)" / "cover.jpg"
    cover.symlink_to(outside)
    with pytest.raises(LibraryError) as caught:
        scan_library(library)
    assert caught.value.code == "LIBRARY_OUTSIDE_ROOT"


def test_scan_refuses_a_metadata_db_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    real_db = outside / "metadata.db"
    sqlite3.connect(real_db).close()
    root = tmp_path / "library"
    root.mkdir()
    (root / "metadata.db").symlink_to(real_db)
    with pytest.raises(LibraryError) as caught:
        scan_library(root)
    assert caught.value.code == "LIBRARY_OUTSIDE_ROOT"


def test_load_manifest_rejects_a_json_array(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(LibraryError) as caught:
        load_manifest(path)
    assert caught.value.code == "LIBRARY_INVALID_INPUT"


def test_load_manifest_rejects_bad_json_and_keeps_missing_as_not_found(
    tmp_path: Path,
) -> None:
    path = tmp_path / "manifest.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(LibraryError) as caught:
        load_manifest(path)
    assert caught.value.code == "LIBRARY_INVALID_INPUT"
    with pytest.raises(LibraryError) as missing:
        load_manifest(tmp_path / "absent.json")
    assert missing.value.code == "LIBRARY_NOT_FOUND"
    with pytest.raises(LibraryError) as snapshot_caught:
        _snapshot_from_json({"schema_version": 2})
    assert snapshot_caught.value.code == "LIBRARY_INVALID_INPUT"


def test_summary_counts_books_without_findings(library: Path, tmp_path: Path) -> None:
    manifest = plan_findings(
        scan_library(library),
        ReconcilePolicy(min_confidence=0.95),
        cover_dir=tmp_path / "covers",
    )
    assert manifest.findings == []
    assert manifest.summary.books == 3


def test_series_without_index_proposes_one(library: Path, tmp_path: Path) -> None:
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("INSERT INTO series (id, name) VALUES (1, 'My Series')")
        database.execute("INSERT INTO books_series_link (book, series) VALUES (1, 1)")
        database.commit()
    finally:
        database.close()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    finding = next(
        entry
        for entry in manifest.findings
        if entry.book_id == 1
        and entry.action == "set_metadata"
        and "series_index" in (entry.proposed or {})
    )
    assert finding.proposed == {"series_index": 1.0}
    assert finding.confidence == 0.5


def test_metadata_fields_policy_gates_rules(library: Path, tmp_path: Path) -> None:
    manifest = plan_findings(
        scan_library(library),
        ReconcilePolicy(metadata_fields=[]),
        cover_dir=tmp_path / "covers",
    )
    assert all(finding.dimension != "metadata" for finding in manifest.findings)


def test_xmp_series_is_proposed(library: Path, tmp_path: Path) -> None:
    path = library / "Good Author" / "Good Book (1)" / "Good Book.pdf"
    xmp = (
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description xmlns:calibre="http://calibre.kovidgoyal.net/2009/metadata">'
        b"<calibre:series>My Series</calibre:series>"
        b"<calibre:series_index>2.5</calibre:series_index>"
        b"</rdf:Description></rdf:RDF></x:xmpmeta>"
    )
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        pdf.Root["/Metadata"] = pdf.make_stream(xmp)
        pdf.save()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    finding = next(
        entry
        for entry in manifest.findings
        if entry.book_id == 1
        and entry.action == "set_metadata"
        and "series" in (entry.proposed or {})
    )
    assert finding.proposed == {"series": "My Series", "series_index": 2.5}
    assert finding.confidence == 0.6


def test_author_with_comma_is_one_author() -> None:
    assert _split_authors("Smith, John") == ["Smith, John"]
    assert _split_authors("Smith, John; Doe, Jane") == ["Smith, John", "Doe, Jane"]
    assert _split_authors("A & B and C") == ["A", "B", "C"]


def test_cover_candidate_path_is_absolute(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=Path("covers")
    )
    finding = next(
        entry
        for entry in manifest.findings
        if entry.action == "replace_cover" and entry.book_id == 2
    )
    assert Path(finding.proposed["path"]).is_absolute()


def test_fetch_covers_uses_the_online_candidate(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = scan_library(library)
    real_which = shutil.which

    def fake_which(name: str) -> str | None:
        if name == "fetch-ebook-metadata":
            return "/usr/bin/fetch-ebook-metadata"
        return real_which(name)

    def fake_run(command, *args, **kwargs):
        if command and Path(command[0]).name == "fetch-ebook-metadata":
            target = Path(command[command.index("--cover") + 1])
            Image.new("RGB", (300, 450), "red").save(target)
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(f"unexpected command {command}")

    monkeypatch.setattr("shutil.which", fake_which)
    monkeypatch.setattr("subprocess.run", fake_run)
    manifest = plan_findings(
        snapshot,
        ReconcilePolicy(),
        cover_dir=tmp_path / "covers",
        fetch_covers=True,
    )
    finding = next(
        entry
        for entry in manifest.findings
        if entry.action == "replace_cover" and entry.book_id == 2
    )
    assert finding.proposed["source"] == "online"
    assert Path(finding.proposed["path"]).parent == (tmp_path / "covers").resolve()


def test_fetch_covers_falls_back_with_a_warning(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = scan_library(library)
    real_which = shutil.which
    real_run = subprocess.run
    warnings: list[str] = []

    def fake_which(name: str) -> str | None:
        if name == "fetch-ebook-metadata":
            return "/usr/bin/fetch-ebook-metadata"
        return real_which(name)

    def fake_run(command, *args, **kwargs):
        if command and Path(command[0]).name == "fetch-ebook-metadata":
            return subprocess.CompletedProcess(command, 1, "", "no network")
        return real_run(command, *args, **kwargs)

    monkeypatch.setattr("shutil.which", fake_which)
    monkeypatch.setattr("subprocess.run", fake_run)
    monkeypatch.setattr("calpdf.output.warning", warnings.append)
    manifest = plan_findings(
        snapshot,
        ReconcilePolicy(),
        cover_dir=tmp_path / "covers",
        fetch_covers=True,
    )
    finding = next(
        entry
        for entry in manifest.findings
        if entry.action == "replace_cover" and entry.book_id == 2
    )
    assert finding.proposed["source"] == "pdf-page-1"
    assert any("no network" in warning for warning in warnings)


def test_toc_coverage_rule_requires_strict_improvement(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    from calpdf.toc import write_toc_result

    entries = [
        {"title": f"Entry {index}", "page_number": 1, "children": []}
        for index in range(1, 6)
    ]
    write_toc_result(source, entries, overwrite=True)
    _patch_library(
        monkeypatch,
        "_proposed_toc",
        lambda path, min_confidence=0.5: [
            {"title": "Only", "page_number": 1, "children": []}
        ],
    )
    manifest = plan_findings(
        scan_library(library),
        ReconcilePolicy(toc_min_coverage=0.9),
        cover_dir=tmp_path / "covers",
    )
    # One proposed entry against five current entries is not an improvement.
    assert not any(
        entry.book_id == 3 and entry.action == "apply_toc"
        for entry in manifest.findings
    )


def test_enrich_failure_warns(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    warnings: list[str] = []

    def fail(*args, **kwargs):
        raise RuntimeError("no enrich")

    _patch_library(monkeypatch, "collect_enrich", fail)
    monkeypatch.setattr("calpdf.output.warning", warnings.append)
    plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    assert any("enrich-toc failed" in warning for warning in warnings)


def test_duplicate_format_files_get_distinct_finding_ids(
    library: Path, tmp_path: Path
) -> None:
    good = library / "Good Author" / "Good Book (1)" / "Good Book.pdf"
    for name in ("copy", "copy2"):
        (library / "Sparse" / "Sparse (3)" / f"{name}.pdf").write_bytes(
            good.read_bytes()
        )
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("INSERT INTO data VALUES (3, 'PDF', 'copy')")
        database.execute("INSERT INTO data VALUES (3, 'PDF', 'copy2')")
        database.commit()
    finally:
        database.close()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    ids = [
        finding.id
        for finding in manifest.findings
        if finding.action == "flag_duplicate" and finding.book_id == 3
    ]
    assert len(ids) == 2
    assert len(set(ids)) == 2


def test_multi_format_book_scans_pdf_and_epub(library: Path) -> None:
    epub = library / "Good Author" / "Good Book (1)" / "Good Book.epub"
    epub.write_bytes(b"not really an epub")
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("INSERT INTO data VALUES (1, 'EPUB', 'Good Book')")
        database.commit()
    finally:
        database.close()
    snapshot = scan_library(library)
    book = next(entry for entry in snapshot.books if entry.id == 1)
    formats = {record.format: record for record in book.formats}
    assert set(formats) == {"PDF", "EPUB"}
    assert formats["PDF"].pages == 2
    assert formats["EPUB"].pages == 0
    # The ToC is still read from the PDF.
    assert book.toc is None


def test_formats_filter_does_not_change_the_snapshot_hash(library: Path) -> None:
    epub = library / "Good Author" / "Good Book (1)" / "Good Book.epub"
    epub.write_bytes(b"not really an epub")
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("INSERT INTO data VALUES (1, 'EPUB', 'Good Book')")
        database.commit()
    finally:
        database.close()
    full = scan_library(library)
    filtered = scan_library(library, formats={"PDF"})
    assert snapshot_hash(full) == snapshot_hash(filtered)
    book = next(entry for entry in filtered.books if entry.id == 1)
    assert {record.format for record in book.formats} == {"PDF"}


def test_metadata_apply_merges_identifiers_through_a_real_write(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _writing_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    finding = _dummy_finding(current={}, proposed={"identifiers": {"doi": "10.1/x"}})
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.verified is True, result.error
    database = sqlite3.connect(library / "metadata.db")
    try:
        rows = dict(
            database.execute("SELECT type, val FROM identifiers WHERE book = 1")
        )
    finally:
        database.close()
    assert rows == {"isbn": "978", "doi": "10.1/x"}
    if shutil.which("sqldiff"):
        assert result.db_diff is not None
        assert "doi" in result.db_diff
        assert "10.1/x" in result.db_diff


def test_metadata_apply_accepts_calibre_normalization(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _writing_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    before = next(book for book in scan_library(library).books if book.id == 1)
    finding = _dummy_finding(current={}, proposed={"title": "THE GOOD BOOK"})
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.verified is True, result.error
    # Both hashes describe the whole book record, so they are comparable.
    assert result.before_hash == before.record_hash
    assert result.after_hash is not None
    assert result.after_hash != result.before_hash
    database = sqlite3.connect(library / "metadata.db")
    try:
        title = database.execute("SELECT title FROM books WHERE id = 1").fetchone()[0]
    finally:
        database.close()
    # The stub normalizes the case, and verification must accept that.
    assert title == "The Good Book"


def test_metadata_backup_is_integrity_checked_and_restorable(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _writing_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    finding = _dummy_finding(current={}, proposed={"title": "Changed Title"})
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.verified is True, result.error
    assert result.backup is not None
    backup = Path(result.backup) / "metadata.db"
    connection = sqlite3.connect(backup)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        title = connection.execute("SELECT title FROM books WHERE id = 1").fetchone()[0]
    finally:
        connection.close()
    assert title == ""
    shutil.copy2(backup, library / "metadata.db")
    connection = sqlite3.connect(library / "metadata.db")
    try:
        restored = connection.execute(
            "SELECT title FROM books WHERE id = 1"
        ).fetchone()[0]
    finally:
        connection.close()
    assert restored == ""


def test_bulk_apply_repins_the_manifest_after_a_write(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _writing_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("DELETE FROM books_authors_link WHERE book = 2")
        database.commit()
    finally:
        database.close()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    title = _metadata_finding(manifest, 1)
    authors = next(
        entry
        for entry in manifest.findings
        if entry.book_id == 2
        and entry.action == "set_metadata"
        and "authors" in (entry.proposed or {})
    )
    first = apply_finding(
        title, dry_run=False, manifest=manifest, manifest_path=manifest_path
    )
    assert first.verified is True, first.error
    second = apply_finding(
        authors, dry_run=False, manifest=manifest, manifest_path=manifest_path
    )
    assert second.verified is True, second.error
    assert manifest.snapshot_hash == snapshot_hash(scan_library(library))
    saved = load_manifest(manifest_path)
    assert _finding(saved, title.id).status == "applied"
    assert _finding(saved, authors.id).status == "applied"


def test_repin_failure_still_saves_the_manifest_status(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _writing_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    planned_pin = manifest.snapshot_hash
    finding = _metadata_finding(manifest, 1)
    real_scan = scan_library
    calls: list[Path] = []

    def flaky_scan(root, formats=None):
        calls.append(Path(root))
        if len(calls) > 1:
            raise OSError("scan exploded during re-pin")
        if formats is None:
            return real_scan(root)
        return real_scan(root, formats=formats)

    _patch_library(monkeypatch, "scan_library", flaky_scan)
    result = apply_finding(
        finding, dry_run=False, manifest=manifest, manifest_path=manifest_path
    )
    assert result.verified is True, result.error
    assert manifest.snapshot_hash == planned_pin
    saved = load_manifest(manifest_path)
    assert _finding(saved, finding.id).status == "applied"


def test_cover_apply_accepts_calibre_reencoding(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _writing_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    finding = next(
        entry
        for entry in manifest.findings
        if entry.action == "replace_cover" and entry.book_id == 2
    )
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.verified is True, result.error
    cover = library / "No Cover" / "No Cover (2)" / "cover.jpg"
    assert cover.is_file()
    with Image.open(cover) as image:
        assert image.format == "JPEG"
        assert image.size == (finding.proposed["width"], finding.proposed["height"])


def test_dry_run_takes_no_lock_and_never_prompts_for_the_service(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    finding = _metadata_finding(manifest, 1)
    _patch_library(
        monkeypatch,
        "_calibre_processes",
        lambda: [(1, ["calibre-server", "/lib"])],
    )

    def refuse(*args, **kwargs):
        raise AssertionError("a dry run must not prompt")

    monkeypatch.setattr("typer.confirm", refuse)
    result = apply_finding(
        finding,
        dry_run=True,
        manifest=manifest,
        manifest_path=manifest_path,
        manage_service=True,
    )
    assert result.dry_run is True
    assert result.after_hash is None
    assert not (tmp_path / "manifest.json.lock").exists()


def test_toc_verification_failure_leaves_the_library_file_unchanged(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from calpdf.toc import write_toc_result as real_write

    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    before = _sha(source)

    def bad_write(path, entries, **kwargs):
        return real_write(
            path, [{"title": "Wrong", "page_number": 1, "children": []}], **kwargs
        )

    _patch_library(monkeypatch, "write_toc_result", bad_write)
    finding = _dummy_finding(
        "apply_toc",
        book_id=3,
        current={"entries": 0},
        proposed={
            "entries": [
                {"title": "One", "page_number": 1, "children": []},
                {"title": "Two", "page_number": 2, "children": []},
            ]
        },
    )
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.verified is False
    assert result.error is not None
    assert _sha(source) == before


def test_toc_apply_refuses_a_file_changed_since_planning(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    before = _sha(source)
    finding = _dummy_finding(
        "apply_toc",
        book_id=3,
        current={"entries": 0, "sha256": "0" * 64},
        proposed={"entries": [{"title": "One", "page_number": 1, "children": []}]},
    )
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.error is not None
    assert "LIBRARY_MANIFEST_STALE" in result.error
    assert _sha(source) == before


def _link_finding() -> BookFinding:
    return _dummy_finding(
        "link_refs",
        book_id=3,
        current={},
        proposed={"action": "link cross references"},
    )


def test_link_apply_verifies_written_annotations(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")

    def fake_write(
        source, links, output, in_place, *, overwrite=False, invalidate_signatures=False
    ):
        with pikepdf.open(source) as pdf:
            annotation = pdf.make_indirect(
                pikepdf.Dictionary(
                    {
                        "/Type": pikepdf.Name("/Annot"),
                        "/Subtype": pikepdf.Name("/Link"),
                        "/Rect": pikepdf.Array([1, 2, 3, 4]),
                        "/Border": pikepdf.Array([0, 0, 0]),
                        "/F": 4,
                        "/Dest": pikepdf.Array(
                            [pdf.pages[1].obj, pikepdf.Name("/XYZ"), 0, 0, None]
                        ),
                    }
                )
            )
            pdf.pages[0].obj["/Annots"] = pdf.make_indirect(pikepdf.Array([annotation]))
            pdf.save(output)
        return output, None, 1

    from calpdf.linkrefs import Link

    planned = Link(
        source_page=1,
        target_page=2,
        kind="chapter",
        label="Chapter 1",
        text="Chapter 1",
        number="1",
        number_end=None,
        resolution="test",
        rect=(1.0, 2.0, 3.0, 4.0),
    )
    _patch_library(monkeypatch, "plan_links", lambda path: ({}, [planned]))
    _patch_library(monkeypatch, "write_links", fake_write)
    result = apply_finding(_link_finding(), dry_run=False, root=library)
    assert result.verified is True, result.error
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    with pikepdf.open(source) as pdf:
        assert pdf.pages[0].obj.get("/Annots") is not None


def test_link_apply_fails_when_the_write_adds_nothing(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    before = _sha(source)

    def fake_write(
        source_path,
        links,
        output,
        in_place,
        *,
        overwrite=False,
        invalidate_signatures=False,
    ):
        shutil.copy2(source_path, output)
        return output, None, 1

    _patch_library(monkeypatch, "plan_links", lambda path: ({}, [object()]))
    _patch_library(monkeypatch, "write_links", fake_write)
    result = apply_finding(_link_finding(), dry_run=False, root=library)
    assert result.verified is False
    assert _sha(source) == before


def test_link_apply_already_present_links_verify_without_a_write(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    with pikepdf.open(source, allow_overwriting_input=True) as pdf:
        annotation = pdf.make_indirect(
            pikepdf.Dictionary(
                {
                    "/Type": pikepdf.Name("/Annot"),
                    "/Subtype": pikepdf.Name("/Link"),
                    "/Rect": pikepdf.Array([1, 2, 3, 4]),
                    "/Border": pikepdf.Array([0, 0, 0]),
                    "/F": 4,
                    "/Dest": pikepdf.Array(
                        [pdf.pages[1].obj, pikepdf.Name("/XYZ"), 0, 0, None]
                    ),
                }
            )
        )
        pdf.pages[0].obj["/Annots"] = pdf.make_indirect(pikepdf.Array([annotation]))
        pdf.save()
    before = _sha(source)

    def fake_write(
        source_path,
        links,
        output,
        in_place,
        *,
        overwrite=False,
        invalidate_signatures=False,
    ):
        shutil.copy2(source_path, output)
        return output, None, 0

    from calpdf.linkrefs import Link

    planned = Link(
        source_page=1,
        target_page=2,
        kind="chapter",
        label="Chapter 1",
        text="Chapter 1",
        number="1",
        number_end=None,
        resolution="test",
        rect=(1.0, 2.0, 3.0, 4.0),
    )
    _patch_library(monkeypatch, "plan_links", lambda path: ({}, [planned]))
    _patch_library(monkeypatch, "write_links", fake_write)
    result = apply_finding(_link_finding(), dry_run=False, root=library)
    assert result.verified is True, result.error
    assert _sha(source) == before


def _sign_pdf(path: Path) -> None:
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        pdf.Root["/Perms"] = pdf.make_indirect(
            pikepdf.Dictionary(
                {
                    "/DocMDP": pdf.make_indirect(
                        pikepdf.Dictionary({"/Type": pikepdf.Name("/Sig")})
                    )
                }
            )
        )
        pdf.save()


def test_signed_toc_is_refused_without_the_opt_in(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    _sign_pdf(source)
    before = _sha(source)
    finding = _dummy_finding(
        "apply_toc",
        book_id=3,
        current={"entries": 0},
        proposed={"entries": [{"title": "One", "page_number": 1, "children": []}]},
    )
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.verified is False
    assert result.error is not None
    assert "digitally signed" in result.error
    assert result.signature_invalidated is False
    assert _sha(source) == before


def test_signed_toc_applies_with_the_opt_in_and_records_it(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    _sign_pdf(source)
    finding = _dummy_finding(
        "apply_toc",
        book_id=3,
        current={"entries": 0},
        proposed={"entries": [{"title": "One", "page_number": 1, "children": []}]},
    )
    result = apply_finding(
        finding, dry_run=False, root=library, invalidate_signatures=True
    )
    assert result.verified is True, result.error
    assert result.signature_invalidated is True
    assert result.to_json()["signature_invalidated"] is True


def test_cli_invalidate_signatures_refuses_all(library: Path, tmp_path: Path) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    result = CliRunner().invoke(
        library_app,
        [
            "apply",
            "--manifest",
            str(manifest_path),
            "--all",
            "--yes",
            "--invalidate-signatures",
        ],
    )
    assert result.exit_code != 0
    assert "invalidate-signatures" in (result.output + str(result.exception))


def test_flag_finding_is_refused_and_recorded(library: Path, tmp_path: Path) -> None:
    good = library / "Good Author" / "Good Book (1)" / "Good Book.pdf"
    duplicate = library / "Sparse" / "Sparse (3)" / "copy.pdf"
    duplicate.write_bytes(good.read_bytes())
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("INSERT INTO data VALUES (3, 'PDF', 'copy')")
        database.commit()
    finally:
        database.close()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    flag = next(
        entry for entry in manifest.findings if entry.action == "flag_duplicate"
    )
    result = apply_finding(
        flag, dry_run=False, manifest=manifest, manifest_path=manifest_path
    )
    assert result.error is not None
    assert "LIBRARY_DUPLICATE" in result.error
    assert result.verified is False
    lines = (tmp_path / "applied.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert "LIBRARY_DUPLICATE" in json.loads(lines[0])["error"]
    loaded = load_manifest(manifest_path)
    assert _finding(loaded, flag.id).status == "failed"


def test_apply_failure_is_recorded_in_applied_jsonl_and_manifest(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    finding = _metadata_finding(manifest, 1)
    result = apply_finding(
        finding, dry_run=False, manifest=manifest, manifest_path=manifest_path
    )
    assert result.verified is False
    assert result.error is not None
    lines = (tmp_path / "applied.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["error"] == result.error
    loaded = load_manifest(manifest_path)
    assert _finding(loaded, finding.id).status == "failed"
    assert _finding(loaded, finding.id).reason == result.error


def test_backup_failure_is_a_handled_library_error(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    finding = _metadata_finding(manifest, 1)

    def fail(root, directory):
        raise sqlite3.OperationalError("disk I/O error")

    _patch_library(monkeypatch, "_backup_metadata_db", fail)
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.error is not None
    assert "LIBRARY_CHECK_FAILED" in result.error
    assert "disk I/O error" in result.error


def test_service_stop_waits_only_for_server_pids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_library(
        monkeypatch,
        "_calibre_processes",
        lambda: [
            (10, ["calibre-server", "/lib"]),
            (20, ["calibre-gui"]),
        ],
    )
    _patch_library(monkeypatch, "_pid_alive", lambda pid: False)
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr("os.kill", lambda pid, sig: killed.append((pid, sig)))
    service = _Service()
    service.stop()
    assert killed == [(10, 15)]
    assert service.commands == [["calibre-server", "/lib"]]


def test_service_start_preserves_argv_and_runs_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[list[str]] = []
    monkeypatch.setattr(
        "subprocess.Popen",
        lambda command, **kwargs: started.append(command),
    )
    service = _Service()
    service.commands = [["calibre-server", "/path with space"]]
    service.start()
    service.start()
    assert started == [["calibre-server", "/path with space"]]


def test_manage_service_restarts_the_server_after_a_failed_stop(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_library(
        monkeypatch,
        "_calibre_processes",
        lambda: [(10, ["calibre-server", "/lib"])],
    )
    _patch_library(monkeypatch, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr("typer.confirm", lambda *args, **kwargs: True)

    def failing_stop(self: _Service) -> None:
        self.commands = [["calibre-server", "/lib"]]
        raise RuntimeError("stop failed")

    _patch_library(monkeypatch, "_Service.stop", failing_stop)
    finding = _dummy_finding()
    manifest = Manifest(
        run="test-direct",
        library=str(library),
        snapshot_hash=snapshot_hash(scan_library(library)),
        policy=ReconcilePolicy(),
        findings=[finding],
        summary=ManifestSummary(
            books=3, findings=1, filtered=0, by_action={}, by_dimension={}
        ),
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    started: list[list[str]] = []
    real_popen = subprocess.Popen

    class FakeProcess:
        def poll(self) -> None:
            return None

    def fake_popen(command, **kwargs):  # type: ignore[no-untyped-def]
        if command and Path(command[0]).name == "calibre-server":
            started.append(command)
            return FakeProcess()
        return real_popen(command, **kwargs)

    monkeypatch.setattr("subprocess.Popen", fake_popen)
    with pytest.raises(RuntimeError):
        apply_finding(
            finding,
            dry_run=False,
            manage_service=True,
            root=library,
            manifest=manifest,
            manifest_path=manifest_path,
        )
    assert started == [["calibre-server", "/lib"]]


def test_manage_service_without_consent_changes_nothing(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_library(
        monkeypatch,
        "_calibre_processes",
        lambda: [(10, ["calibre-server", "/lib"])],
    )
    _patch_library(monkeypatch, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr("typer.confirm", lambda *args, **kwargs: False)
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr("os.kill", lambda pid, sig: killed.append((pid, sig)))
    with pytest.raises(LibraryError) as caught:
        apply_finding(
            _dummy_finding(), dry_run=False, manage_service=True, root=library
        )
    assert caught.value.code == "LIBRARY_DB_LOCKED"
    assert killed == []


def test_gui_blocks_even_with_manage_service(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_library(monkeypatch, "_calibre_processes", lambda: [(20, ["calibre-gui"])])

    def refuse(*args, **kwargs):
        raise AssertionError("the GUI is never stopped, so no prompt is allowed")

    monkeypatch.setattr("typer.confirm", refuse)
    with pytest.raises(LibraryError) as caught:
        apply_finding(
            _dummy_finding(), dry_run=False, manage_service=True, root=library
        )
    assert caught.value.code == "LIBRARY_DB_LOCKED"
    assert "GUI" in str(caught.value)


def test_lock_file_serializes(tmp_path: Path) -> None:
    target = tmp_path / "library"
    first = _lock_file(target)
    acquired = threading.Event()

    def second() -> None:
        handle = _lock_file(target)
        acquired.set()
        handle.close()

    thread = threading.Thread(target=second)
    thread.start()
    try:
        assert not acquired.wait(0.2)
    finally:
        first.close()
    assert acquired.wait(5)
    thread.join(5)
    assert not thread.is_alive()


def test_sqldiff_without_the_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*args, **kwargs):
        raise FileNotFoundError("sqldiff")

    monkeypatch.setattr("subprocess.run", missing)
    assert _sqldiff(Path("a.db"), Path("b.db")) is None

    class Completed:
        stdout = "UPDATE books SET title = 'x';\n"

    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: Completed())
    assert _sqldiff(Path("a.db"), Path("b.db")) == "UPDATE books SET title = 'x';"


def test_select_findings_by_finding_and_book_id(library: Path, tmp_path: Path) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    first = manifest.findings[0]
    assert select_findings(manifest, [first.id]) == [first]
    by_book = select_findings(manifest, [str(first.book_id)])
    assert by_book
    assert all(finding.book_id == first.book_id for finding in by_book)
    assert len(select_findings(manifest, [])) == len(manifest.findings)


def test_cli_apply_dry_run_selects_one_finding(library: Path, tmp_path: Path) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    finding = _metadata_finding(manifest, 1)
    result = CliRunner().invoke(
        library_app,
        [
            "apply",
            "--manifest",
            str(manifest_path),
            "--id",
            finding.id,
            "--dry-run",
        ],
    )
    assert result.exit_code == 0, result.output
    assert finding.id in result.output


def test_calibredb_missing_fails_metadata_and_allows_toc(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    warnings: list[str] = []
    monkeypatch.setattr("calpdf.output.warning", warnings.append)
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    metadata = _metadata_finding(manifest, 1)
    with pytest.raises(LibraryError) as caught:
        apply_finding(metadata, dry_run=False, root=library)
    assert caught.value.code == "LIBRARY_CALIBREDB_MISSING"
    toc = _dummy_finding(
        "apply_toc",
        book_id=3,
        current={"entries": 0},
        proposed={"entries": [{"title": "One", "page_number": 1, "children": []}]},
    )
    toc_result = apply_finding(toc, dry_run=False, root=library)
    assert toc_result.verified is True, toc_result.error
    assert any("check_library was skipped" in warning for warning in warnings)


def test_toc_replace_refuses_a_concurrent_change(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from calpdf.toc import write_toc_result as real_write

    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"

    def changing_write(path, entries, **kwargs):
        result = real_write(path, entries, **kwargs)
        with source.open("ab") as handle:
            handle.write(b"\n% concurrent change\n")
        return result

    _patch_library(monkeypatch, "write_toc_result", changing_write)
    finding = _dummy_finding(
        "apply_toc",
        book_id=3,
        current={"entries": 0},
        proposed={"entries": [{"title": "One", "page_number": 1, "children": []}]},
    )
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.verified is False
    assert result.error is not None
    assert "changed during the operation" in result.error


def test_action_error_keeps_its_code(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "bin" / "calibredb"
    script.parent.mkdir(parents=True)
    script.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "$1" = "check_library" ]; then exit 0; fi\n'
        "echo boom >&2\n"
        "exit 1\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    result = apply_finding(
        _dummy_finding(current={}, proposed={"title": "New"}),
        dry_run=False,
        root=library,
    )
    assert result.verified is False
    assert result.error is not None
    assert "LIBRARY_CALIBREDB_FAILED" in result.error


def test_calibredb_failure_code_depends_on_the_subcommand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "bin" / "calibredb"
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env bash\necho boom >&2\nexit 1\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    with pytest.raises(LibraryError) as caught:
        _calibredb("set_metadata", "1")
    assert caught.value.code == "LIBRARY_CALIBREDB_FAILED"
    with pytest.raises(LibraryError) as check_caught:
        _calibredb("check_library", "--library-path", str(tmp_path))
    assert check_caught.value.code == "LIBRARY_CHECK_FAILED"


def test_toc_replace_works_across_filesystems(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shm = Path("/dev/shm")
    if not shm.is_dir() or shm.stat().st_dev == tmp_path.stat().st_dev:
        pytest.skip("no second filesystem available")
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    scratch = shm / f"calpdf-test-{os.getpid()}"
    monkeypatch.setenv("CALPDF_SCRATCH", str(scratch))
    finding = _dummy_finding(
        "apply_toc",
        book_id=3,
        current={"entries": 0},
        proposed={"entries": [{"title": "One", "page_number": 1, "children": []}]},
    )
    try:
        result = apply_finding(finding, dry_run=False, root=library)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    assert result.verified is True, result.error


def test_cli_scan_plan_and_report(library: Path, tmp_path: Path) -> None:
    runner = CliRunner()
    snapshot_path = tmp_path / "snapshot.json"
    result = runner.invoke(
        library_app,
        ["scan", "--root", str(library), "--out", str(snapshot_path)],
    )
    assert result.exit_code == 0, result.output
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    assert snapshot["schema_version"] == 2
    assert snapshot["calpdf_version"]
    assert len(snapshot["books"]) == 3
    manifest_path = tmp_path / "manifest.json"
    result = runner.invoke(
        library_app,
        ["plan", "--snapshot", str(snapshot_path), "--out", str(manifest_path)],
    )
    assert result.exit_code == 0, result.output
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["summary"]["books"] == 3
    assert manifest["summary"]["findings"] >= 1
    result = runner.invoke(library_app, ["report", "--manifest", str(manifest_path)])
    assert result.exit_code == 0, result.output
    assert "findings" in result.output
    result = runner.invoke(
        library_app, ["report", "--manifest", str(manifest_path), "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["summary"]["books"] == 3
    assert payload["report_schema_version"] == 1
    assert payload["findings"]
    assert "rows" not in payload


def test_fetch_covers_missing_executable_falls_back(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    warnings: list[str] = []
    real_which = shutil.which

    def fake_which(name: str) -> str | None:
        if name == "fetch-ebook-metadata":
            return None
        return real_which(name)

    monkeypatch.setattr("shutil.which", fake_which)
    monkeypatch.setattr("calpdf.output.warning", warnings.append)
    manifest = plan_findings(
        scan_library(library),
        ReconcilePolicy(),
        cover_dir=tmp_path / "covers",
        fetch_covers=True,
    )
    finding = next(
        entry
        for entry in manifest.findings
        if entry.action == "replace_cover" and entry.book_id == 2
    )
    assert finding.proposed["source"] == "pdf-page-1"
    assert any(
        "fetch-ebook-metadata is not installed" in warning for warning in warnings
    )


def test_xmp_series_with_renamed_prefixes(library: Path, tmp_path: Path) -> None:
    path = library / "Good Author" / "Good Book (1)" / "Good Book.pdf"
    xmp = (
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description xmlns:c="http://calibre.kovidgoyal.net/2009/metadata" '
        b'xmlns:d="http://purl.org/dc/elements/1.1/">'
        b"<c:series>Alt Series</c:series>"
        b"<c:series_index>3.5</c:series_index>"
        b"<d:title><rdf:Alt><rdf:li>Other Title</rdf:li></rdf:Alt></d:title>"
        b"</rdf:Description></rdf:RDF></x:xmpmeta>"
    )
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        pdf.Root["/Metadata"] = pdf.make_stream(xmp)
        pdf.save()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    finding = next(
        entry
        for entry in manifest.findings
        if entry.book_id == 1
        and entry.action == "set_metadata"
        and "series" in (entry.proposed or {})
    )
    assert finding.proposed["series"] == "Alt Series"
    assert finding.proposed["series_index"] == 3.5


def test_cover_apply_rejects_a_different_picture(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "bin" / "calibredb"
    script.parent.mkdir(parents=True)
    script.write_text(
        f"""#!{sys.executable}
import sqlite3
import sys
from pathlib import Path
from PIL import Image

args = sys.argv[1:]
if args and args[0] == "check_library":
    sys.exit(0)
root = Path(args[args.index("--library-path") + 1])
field = [args[i + 1] for i, arg in enumerate(args) if arg == "--field"][0]
candidate = field.split(":", 1)[1]
connection = sqlite3.connect(root / "metadata.db")
row = connection.execute(
    "SELECT path FROM books WHERE id = ?", (int(args[1]),)
).fetchone()
connection.close()
with Image.open(candidate) as image:
    size = image.size
target = root / row[0] / "cover.jpg"
Image.new("RGB", size, (0, 0, 255)).save(target, "JPEG", quality=80)
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    finding = next(
        entry
        for entry in manifest.findings
        if entry.action == "replace_cover" and entry.book_id == 2
    )
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.verified is False
    assert result.error is not None
    assert "LIBRARY_VERIFY_FAILED" in result.error


def test_bulk_session_scans_once_and_repins(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _writing_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("DELETE FROM books_authors_link WHERE book = 2")
        database.commit()
    finally:
        database.close()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    title = _metadata_finding(manifest, 1)
    authors = next(
        entry
        for entry in manifest.findings
        if entry.book_id == 2
        and entry.action == "set_metadata"
        and "authors" in (entry.proposed or {})
    )
    real_scan = scan_library
    session = _ApplySession.from_snapshot(real_scan(library))
    calls: list[Path] = []

    def counting_scan(root, formats=None):
        calls.append(Path(root))
        if formats is None:
            return real_scan(root)
        return real_scan(root, formats=formats)

    _patch_library(monkeypatch, "scan_library", counting_scan)
    first = apply_finding(
        title,
        dry_run=False,
        manifest=manifest,
        manifest_path=manifest_path,
        session=session,
    )
    assert first.verified is True, first.error
    second = apply_finding(
        authors,
        dry_run=False,
        manifest=manifest,
        manifest_path=manifest_path,
        session=session,
    )
    assert second.verified is True, second.error
    assert calls == []
    assert manifest.snapshot_hash == snapshot_hash(real_scan(library))
    saved = load_manifest(manifest_path)
    assert _finding(saved, title.id).status == "applied"
    assert _finding(saved, authors.id).status == "applied"


def test_stale_manifest_check_waits_for_the_library_lock(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    finding = _metadata_finding(manifest, 1)
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute(
            "UPDATE books SET title = 'Changed After Planning' WHERE id = 1"
        )
        database.commit()
    finally:
        database.close()
    lock = _lock_file(library)
    outcome: dict[str, object] = {}
    finished = threading.Event()

    def run_apply() -> None:
        try:
            outcome["result"] = apply_finding(
                finding,
                dry_run=False,
                manifest=manifest,
                manifest_path=manifest_path,
            )
        except BaseException as exc:
            outcome["error"] = exc
        finally:
            finished.set()

    thread = threading.Thread(target=run_apply)
    thread.start()
    try:
        assert not finished.wait(0.3)
    finally:
        lock.close()
    thread.join(5)
    assert not thread.is_alive()
    error = outcome.get("error")
    assert isinstance(error, LibraryError)
    assert error.code == "LIBRARY_MANIFEST_STALE"


def test_service_stop_detects_systemd_management(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_library(
        monkeypatch,
        "_calibre_processes",
        lambda: [
            (10, ["calibre-server", "/lib"]),
            (20, ["calibre-gui"]),
        ],
    )
    _patch_library(monkeypatch, "_service_is_systemd_managed", lambda pid: pid == 10)
    _patch_library(monkeypatch, "_pid_alive", lambda pid: False)
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr("os.kill", lambda pid, sig: killed.append((pid, sig)))
    service = _Service()
    service.stop()
    assert killed == [(10, 15)]
    assert service.systemd is True


def test_service_start_restarts_the_user_unit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    class Completed:
        returncode = 0

    def fake_run(command, **kwargs):
        calls.append(list(command))
        return Completed()

    def fail_popen(*args, **kwargs):
        raise AssertionError("a systemd server must not be spawned directly")

    monkeypatch.setattr("subprocess.run", fake_run)
    monkeypatch.setattr("subprocess.Popen", fail_popen)
    service = _Service()
    service.commands = [["calibre-server", "/lib"]]
    service.systemd = True
    assert service.start() is True
    assert calls[0] == ["systemctl", "--user", "restart", "calibre-server.service"]
    assert calls[1][:4] == ["systemctl", "--user", "is-active", "--quiet"]
    assert service.start() is False
    assert len(calls) == 2


# ---------------------------------------------------------------------------
# Group 3 ledger regression tests
# ---------------------------------------------------------------------------


def _bare_book(formats: list[FormatRecord]) -> BookRecord:
    return BookRecord(
        id=9,
        title="Bare",
        authors=[],
        series=None,
        series_index=None,
        identifiers={},
        formats=formats,
        cover=None,
        toc=None,
        record_hash="hash",
    )


def test_first_pdf_returns_only_a_pdf_record() -> None:
    epub = FormatRecord("EPUB", "/lib/x.epub", "", 0, 0, False)
    pdf = FormatRecord("PDF", "/lib/x.pdf", "abc", 10, 2, False)
    assert _first_pdf(_bare_book([epub, pdf])) is pdf
    assert _first_pdf(_bare_book([epub])) is None
    assert _first_pdf(_bare_book([])) is None


def test_require_current_uses_exact_equality(library: Path) -> None:
    book = next(entry for entry in scan_library(library).books if entry.id == 1)
    book.title = "Good Book"
    finding = _dummy_finding(current={"title": book.title})
    _require_current(finding, book)
    finding_case = _dummy_finding(current={"title": book.title.casefold()})
    with pytest.raises(LibraryError) as caught:
        _require_current(finding_case, book)
    assert caught.value.code == "LIBRARY_MANIFEST_STALE"


def test_non_dry_apply_requires_a_manifest(library: Path) -> None:
    with pytest.raises(LibraryError) as caught:
        _library_apply_finding(_dummy_finding(), dry_run=False, root=library)
    assert caught.value.code == "LIBRARY_INVALID_ARGS"


def test_dry_run_does_not_stop_the_service(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    finding = _metadata_finding(manifest, 1)
    stops: list[int] = []
    _patch_library(
        monkeypatch,
        "_calibre_processes",
        lambda: [(10, ["calibre-server", "/lib"])],
    )
    _patch_library(monkeypatch, "_Service.stop", lambda self: stops.append(1))

    def refuse(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("a dry run must not prompt")

    monkeypatch.setattr("typer.confirm", refuse)
    result = _library_apply_finding(
        finding, dry_run=True, root=library, manage_service=True
    )
    assert result.dry_run is True
    assert result.error is None, result.error
    assert stops == []


def test_cli_rejects_all_with_id_and_book_id_signature_opt_in(
    library: Path, tmp_path: Path
) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    runner = CliRunner()
    result = runner.invoke(
        library_app,
        [
            "apply",
            "--manifest",
            str(manifest_path),
            "--all",
            "--yes",
            "--id",
            "find-00000000",
        ],
    )
    assert result.exit_code != 0
    assert "--all" in result.output + str(result.exception)
    assert "--id" in result.output + str(result.exception)
    assert getattr(result.exception, "code", None) == "LIBRARY_INVALID_ARGS"
    result_book = runner.invoke(
        library_app,
        [
            "apply",
            "--manifest",
            str(manifest_path),
            "--id",
            "1",
            "--invalidate-signatures",
        ],
    )
    assert result_book.exit_code != 0
    assert "find-*" in result_book.output + str(result_book.exception)
    assert getattr(result_book.exception, "code", None) == "LIBRARY_INVALID_ARGS"


def test_batch_apply_failure_raises_batch_failed(library: Path, tmp_path: Path) -> None:
    good = library / "Good Author" / "Good Book (1)" / "Good Book.pdf"
    duplicate = library / "Sparse" / "Sparse (3)" / "copy.pdf"
    duplicate.write_bytes(good.read_bytes())
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("INSERT INTO data VALUES (3, 'PDF', 'copy')")
        database.commit()
    finally:
        database.close()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    flag = next(
        entry for entry in manifest.findings if entry.action == "flag_duplicate"
    )
    result = CliRunner().invoke(
        library_app,
        [
            "apply",
            "--manifest",
            str(manifest_path),
            "--id",
            flag.id,
        ],
    )
    assert result.exit_code != 0
    assert getattr(result.exception, "code", None) == "LIBRARY_BATCH_FAILED"
    assert "failed to apply" in str(result.exception)


def test_batch_apply_stops_and_checks_the_service_once(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _writing_calibredb(tmp_path / "bin", tmp_path / "calibredb.log")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("DELETE FROM books_authors_link WHERE book = 2")
        database.commit()
    finally:
        database.close()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    title = _metadata_finding(manifest, 1)
    authors = next(
        entry
        for entry in manifest.findings
        if entry.book_id == 2
        and entry.action == "set_metadata"
        and "authors" in (entry.proposed or {})
    )
    stops: list[int] = []
    starts: list[int] = []

    def fake_stop(self: _Service) -> None:
        stops.append(1)
        self.commands = [["calibre-server", "/lib"]]

    def fake_start(self: _Service) -> bool:
        starts.append(1)
        self.commands = []
        return True

    _patch_library(
        monkeypatch,
        "_calibre_processes",
        lambda: [(10, ["calibre-server", "/lib"])],
    )
    _patch_library(monkeypatch, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr("typer.confirm", lambda *a, **k: True)
    _patch_library(monkeypatch, "_Service.stop", fake_stop)
    _patch_library(monkeypatch, "_Service.start", fake_start)
    result = CliRunner().invoke(
        library_app,
        [
            "apply",
            "--manifest",
            str(manifest_path),
            "--id",
            title.id,
            "--id",
            authors.id,
            "--manage-service",
        ],
    )
    assert result.exit_code == 0, result.output + str(result.exception)
    assert stops == [1]
    assert starts == [1]
    log = (tmp_path / "calibredb.log").read_text(encoding="utf-8")
    assert log.count("check_library") == 1


def test_signed_pdf_is_recorded_in_scan_and_plan_evidence(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    _sign_pdf(source)
    snapshot = scan_library(library)
    book = next(entry for entry in snapshot.books if entry.id == 3)
    pdf = _first_pdf(book)
    assert pdf is not None and pdf.signed is True
    assert pdf.read_error is None
    _patch_library(
        monkeypatch,
        "_proposed_toc",
        lambda path, min_confidence=0.5: [
            {"title": "One", "page_number": 1, "children": []}
        ],
    )
    findings = _toc_findings(book, ReconcilePolicy())
    toc_finding = next(entry for entry in findings if entry.action == "apply_toc")
    assert any("digitally signed" in evidence for evidence in toc_finding.evidence)


def test_corrupt_pdf_records_a_read_error(library: Path) -> None:
    (library / "Sparse" / "Sparse (3)" / "Sparse.pdf").write_bytes(b"not a pdf")
    book = next(entry for entry in scan_library(library).books if entry.id == 3)
    pdf = _first_pdf(book)
    assert pdf is not None
    assert pdf.pages == 0
    assert pdf.read_error


def test_sqldiff_warns_on_timeout_and_non_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    warnings: list[str] = []
    monkeypatch.setattr("calpdf.output.warning", warnings.append)

    def timed_out(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise subprocess.TimeoutExpired("sqldiff", 120)

    monkeypatch.setattr("subprocess.run", timed_out)
    assert _sqldiff(Path("a.db"), Path("b.db")) is None
    assert any("timed out" in warning for warning in warnings)

    class Failed:
        returncode = 3
        stdout = ""
        stderr = "bad db"

    monkeypatch.setattr("subprocess.run", lambda *a, **k: Failed())
    assert _sqldiff(Path("a.db"), Path("b.db")) is None
    assert any("sqldiff failed" in warning for warning in warnings)


# ---------------------------------------------------------------------------
# Second pass Group 3 regression tests
# ---------------------------------------------------------------------------


def test_stem_title_never_overwrites_a_nonempty_curated_title(
    library: Path, tmp_path: Path
) -> None:
    database = sqlite3.connect(library / "metadata.db")
    try:
        database.execute("UPDATE books SET title = 'Good Book' WHERE id = 1")
        database.commit()
    finally:
        database.close()
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    assert not any(
        finding.book_id == 1
        and finding.action == "set_metadata"
        and "title" in (finding.proposed or {})
        for finding in manifest.findings
    )


def test_scan_captures_pdf_metadata_signed_and_missing_state(
    library: Path,
) -> None:
    snapshot = scan_library(library)
    book1 = next(book for book in snapshot.books if book.id == 1)
    pdf1 = _first_pdf(book1)
    assert pdf1 is not None
    assert pdf1.pdf_metadata.get("title") == "The Good Book"
    assert pdf1.signed is False
    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    _sign_pdf(source)
    book3 = next(book for book in scan_library(library).books if book.id == 3)
    pdf3 = _first_pdf(book3)
    assert pdf3 is not None and pdf3.signed is True
    source.unlink()
    book3_missing = next(book for book in scan_library(library).books if book.id == 3)
    missing = _first_pdf(book3_missing)
    assert missing is not None
    assert missing.read_error == "file missing"
    assert missing.pdf_metadata == {}


def test_plan_metadata_comes_from_the_snapshot(library: Path, tmp_path: Path) -> None:
    snapshot = scan_library(library)
    (library / "Good Author" / "Good Book (1)" / "Good Book.pdf").unlink()
    manifest = plan_findings(snapshot, ReconcilePolicy(), cover_dir=tmp_path / "covers")
    finding = _metadata_finding(manifest, 1)
    assert finding.proposed == {"title": "The Good Book"}


def test_scan_parses_each_pdf_once(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_parse = _read_pdf_parse
    calls: list[Path] = []

    def counting_parse(path):  # type: ignore[no-untyped-def]
        calls.append(Path(path))
        return real_parse(path)

    _patch_library(monkeypatch, "_read_pdf_parse", counting_parse)
    snapshot = scan_library(library)
    assert len(calls) == 3
    assert len(snapshot.books) == 3


def test_calibre_kind_python_forms() -> None:
    assert (
        _calibre_kind(["python3", "-s", "/usr/bin/calibre-server", "/lib"]) == "server"
    )
    assert _calibre_kind(["python3", "-m", "calibre.server"]) == "server"
    assert _calibre_kind(["python3", "-mcalibre-server"]) == "server"
    assert _calibre_kind(["python3", "-m", "calibre"]) == "gui"
    assert _calibre_kind(["python3", "/usr/bin/calibre-gui"]) == "gui"
    assert _calibre_kind(["python3", "-m", "http.server"]) is None
    assert _calibre_kind(["calibre-server", "/lib"]) == "server"
    assert _calibre_kind(["sleep", "30"]) is None


def test_images_match_zero_size_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeImage:
        def __init__(self, size):  # type: ignore[no-untyped-def]
            self.size = size

        def __enter__(self):  # type: ignore[no-untyped-def]
            return self

        def __exit__(self, *args):  # type: ignore[no-untyped-def]
            return False

        def convert(self, mode):  # type: ignore[no-untyped-def]
            return self

    def fake_open(path):  # type: ignore[no-untyped-def]
        return FakeImage((0, 10) if str(path) == "candidate" else (10, 10))

    monkeypatch.setattr("PIL.Image.open", fake_open)
    assert _images_match(Path("candidate"), Path("stored")) is False


def test_cover_suppressed_unless_it_meets_minimum_or_improves_min_side(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = next(book for book in scan_library(library).books if book.id == 2)
    book.cover = CoverRecord(
        path="/lib/cover.jpg", sha256="existing", width=100, height=100
    )
    candidate: dict[str, object] = {
        "path": "/tmp/candidate.jpg",
        "sha256": "different",
        "width": 100,
        "height": 200,
        "source": "pdf-page-1",
    }
    _patch_library(
        monkeypatch,
        "_cover_candidate",
        lambda *args, **kwargs: dict(candidate),
    )
    policy = ReconcilePolicy()
    # Equal min-side and below the minimum: suppressed.
    assert _cover_findings(book, policy, tmp_path / "covers") == []
    # Strictly improves the min-side with a different hash: proposed.
    candidate.update({"width": 150, "height": 150})
    assert len(_cover_findings(book, policy, tmp_path / "covers")) == 1
    # Same hash as the stored cover: suppressed even when larger.
    candidate.update({"sha256": "existing", "width": 300, "height": 400})
    assert _cover_findings(book, policy, tmp_path / "covers") == []


def test_plan_links_opt_in_stores_exact_links(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from calpdf.linkrefs import Link
    from calpdf.toc import write_toc_result

    source = library / "Sparse" / "Sparse (3)" / "Sparse.pdf"
    write_toc_result(
        source,
        [
            {"title": "One", "page_number": 1, "children": []},
            {"title": "Two", "page_number": 2, "children": []},
            {"title": "Three", "page_number": 3, "children": []},
        ],
        overwrite=True,
    )
    book = next(book for book in scan_library(library).books if book.id == 3)
    assert book.toc is not None
    assert book.toc.targets == [1, 2, 3]

    planned = Link(
        source_page=1,
        target_page=2,
        kind="chapter",
        label="Chapter 1",
        text="Chapter 1",
        number="1",
        number_end=None,
        resolution="test",
        rect=(1.0, 2.0, 3.0, 4.0),
    )
    _patch_library(monkeypatch, "plan_links", lambda path: ({}, [planned]))
    findings = _toc_findings(book, ReconcilePolicy(plan_links=True))
    link_finding = next(entry for entry in findings if entry.action == "link_refs")
    assert link_finding.proposed["count"] == 1
    assert link_finding.proposed["targets"] == [2]
    assert link_finding.proposed["links"][0]["source_page"] == 1
    rebuilt = _links_from_proposed(link_finding.proposed)
    assert rebuilt is not None and len(rebuilt) == 1
    assert rebuilt[0].target_page == 2
    assert rebuilt[0].rect == (1.0, 2.0, 3.0, 4.0)

    def refuse(path):  # type: ignore[no-untyped-def]
        raise AssertionError("default planning must not run text link detection")

    _patch_library(monkeypatch, "plan_links", refuse)
    default_findings = _toc_findings(book, ReconcilePolicy())
    default_link = next(
        entry for entry in default_findings if entry.action == "link_refs"
    )
    assert default_link.proposed["count"] == 3
    assert default_link.proposed["targets"] == [1, 2, 3]
    assert "links" not in default_link.proposed


def test_links_from_proposed_rejects_a_non_numeric_rect() -> None:
    proposed = {
        "links": [
            {
                "source_page": 1,
                "target_page": 2,
                "kind": "reference",
                "rect": ["x", 2.0, 3.0, 4.0],
            }
        ]
    }
    assert _links_from_proposed(proposed) is None


def test_live_pdf_without_snapshot_sha_never_matches(tmp_path: Path) -> None:
    path = tmp_path / "book.pdf"
    path.write_bytes(b"appeared after scan")
    record = FormatRecord("PDF", str(path), "", 1, 1, False)
    assert _live_pdf_matches_snapshot(record) is False


def test_verified_backup_refuses_a_hash_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "signed.pdf"
    source.write_bytes(b"signed original")

    def corrupt_copy(src, dst):  # type: ignore[no-untyped-def]
        Path(dst).write_bytes(b"different bytes")

    monkeypatch.setattr("shutil.copy2", corrupt_copy)
    with pytest.raises(LibraryError) as caught:
        _verified_backup(source, tmp_path / "backup")
    assert caught.value.code == "LIBRARY_CHECK_FAILED"
    assert "verified backup" in str(caught.value)


def test_load_manifest_and_snapshot_reject_unsupported_schema(
    library: Path, tmp_path: Path
) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    path = tmp_path / "manifest.json"
    save_manifest(manifest, path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["schema_version"] = 99
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(LibraryError) as caught:
        load_manifest(path)
    assert caught.value.code == "LIBRARY_INVALID_INPUT"
    assert "unsupported schema_version" in str(caught.value)
    with pytest.raises(LibraryError) as snapshot_caught:
        _snapshot_from_json({"schema_version": 99})
    assert snapshot_caught.value.code == "LIBRARY_INVALID_INPUT"
    assert "unsupported schema_version" in str(snapshot_caught.value)


def test_report_table_sorted_by_book_and_id_with_truncation_footer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def finding(book_id: int, finding_id_value: str) -> BookFinding:
        return BookFinding(
            id=finding_id_value,
            book_id=book_id,
            dimension="metadata",
            action="set_metadata",
            current={"title": "x" * 120},
            proposed={"title": "y" * 120},
            confidence=0.9,
            evidence=["long evidence " + "z" * 120],
        )

    manifest = Manifest(
        run="test-run",
        library="/lib",
        snapshot_hash="hash",
        policy=ReconcilePolicy(),
        findings=[
            finding(2, "find-bbbbbbbb"),
            finding(1, "find-zzzzzzzz"),
            finding(1, "find-aaaaaaaa"),
        ],
        summary=ManifestSummary(
            books=2, findings=3, filtered=0, by_action={}, by_dimension={}
        ),
    )
    monkeypatch.setattr(
        "shutil.get_terminal_size",
        lambda *args, **kwargs: type("Size", (), {"columns": 50, "lines": 20})(),
    )
    table = render_report_table(manifest)
    lines = table.splitlines()
    assert all(len(line) <= 50 for line in lines)
    assert lines.index("book 1") < lines.index("book 2")
    assert "truncated" in lines[-1]
    # Within book 1 the aaaaaaaa finding precedes zzzzzzzz in sorted order.
    # The table does not print finding ids, so check ordering via rows.
    from calpdf.library import report_rows

    rows = report_rows(manifest)
    assert [row["book"] for row in rows] == [1, 1, 2]


def test_calibredb_comma_or_colon_values_are_rejected(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "calibredb.log"
    _writing_calibredb(tmp_path / "bin", log)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{Path('/usr/bin')}")
    finding = _dummy_finding(current={}, proposed={"title": "Bad, Title"})
    result = apply_finding(finding, dry_run=False, root=library)
    assert result.verified is False
    assert result.error is not None and "comma or colon" in result.error
    recorded = log.read_text(encoding="utf-8") if log.exists() else ""
    assert "set_metadata" not in recorded


def test_report_out_forces_json_without_rows(library: Path, tmp_path: Path) -> None:
    manifest = plan_findings(
        scan_library(library), ReconcilePolicy(), cover_dir=tmp_path / "covers"
    )
    manifest_path = tmp_path / "manifest.json"
    save_manifest(manifest, manifest_path)
    out = tmp_path / "report.json"
    result = CliRunner().invoke(
        library_app,
        ["report", "--manifest", str(manifest_path), "--out", str(out)],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["report_schema_version"] == 1
    assert payload["schema_version"] == 2
    assert "rows" not in payload
    assert "findings" in payload


def test_scan_default_out_writes_library_snapshot(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(library_app, ["scan", "--root", str(library)])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "library-snapshot.json").is_file()
