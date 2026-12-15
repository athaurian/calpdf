"""Library record types, constants, hashing, and snapshot/manifest persistence."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version
from pathlib import Path
from typing import Any

from calpdf.common import AppError, atomic_replace

LIBRARY_ROOT = Path("/data/media/calibre")
SCHEMA_VERSION = 2
REPORT_SCHEMA_VERSION = 1
PDF_MUTATING_ACTIONS = frozenset({"apply_toc", "link_refs"})
ACTION_NAMES = (
    "set_metadata",
    "replace_cover",
    "apply_toc",
    "link_refs",
    "flag_duplicate",
    "flag_missing",
    "flag_unreadable",
)
DIMENSION_NAMES = ("metadata", "cover", "toc", "integrity")


class LibraryError(AppError):
    """A library failure with a LIBRARY_* code."""

    def __init__(
        self,
        code: str,
        text: str,
        detail: dict[str, object] | None = None,
    ) -> None:
        super().__init__(text, code, detail)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _calpdf_version() -> str:
    """Installed calpdf version recorded on snapshots and manifests."""
    try:
        return _package_version("calpdf")
    except PackageNotFoundError:
        return "unknown"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _hash_json(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _flatten_toc(
    entries: list[dict[str, Any]], depth: int = 1
) -> list[tuple[Any, int]]:
    flat: list[tuple[Any, int]] = []
    for entry in entries:
        flat.append((entry.get("page_number"), depth))
        flat.extend(_flatten_toc(entry.get("children") or [], depth + 1))
    return flat


@dataclass
class DbRecord:
    path: str
    sha256: str
    size_bytes: int
    mtime: str


@dataclass
class FormatRecord:
    format: str
    path: str
    sha256: str
    size_bytes: int
    pages: int
    encrypted: bool
    signed: bool = False
    read_error: str | None = None
    pdf_metadata: dict[str, str] = field(default_factory=dict)


@dataclass
class CoverRecord:
    path: str | None
    sha256: str | None
    width: int | None
    height: int | None


@dataclass
class TocRecord:
    entries: int
    top_level: int
    max_depth: int
    unique_targets: int
    coverage: float
    targets: list[int] = field(default_factory=list)


@dataclass
class BookRecord:
    id: int
    title: str
    authors: list[str]
    series: str | None
    series_index: float | None
    identifiers: dict[str, str]
    formats: list[FormatRecord]
    cover: CoverRecord | None
    toc: TocRecord | None
    record_hash: str

    def metadata(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "authors": self.authors,
            "series": self.series,
            "series_index": self.series_index,
            "identifiers": self.identifiers,
        }


@dataclass
class LibrarySnapshot:
    root: str
    generated_at: str
    calibre_version: str | None
    metadata_db: DbRecord
    books: list[BookRecord]
    schema_version: int = SCHEMA_VERSION
    calpdf_version: str | None = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BookFinding:
    id: str
    book_id: int
    dimension: str
    action: str
    current: Any
    proposed: Any
    confidence: float
    evidence: list[str]
    status: str = "proposed"
    reason: str | None = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReconcilePolicy:
    min_confidence: float = 0.5
    toc_min_coverage: float = 0.15
    toc_min_entries: int = 3
    cover_min_pixels: int = 200
    metadata_fields: list[str] = field(
        default_factory=lambda: ["title", "authors", "series", "identifiers"]
    )
    duplicate_check: bool = True
    plan_links: bool = False

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ManifestSummary:
    books: int
    findings: int
    filtered: int
    by_action: dict[str, int]
    by_dimension: dict[str, int]


@dataclass
class Manifest:
    run: str
    library: str
    snapshot_hash: str
    policy: ReconcilePolicy
    findings: list[BookFinding]
    summary: ManifestSummary
    schema_version: int = SCHEMA_VERSION
    calibre_version: str | None = None
    calpdf_version: str | None = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    def finding(self, finding_id: str) -> BookFinding | None:
        return next((entry for entry in self.findings if entry.id == finding_id), None)


@dataclass
class ApplyResult:
    finding: str
    book_id: int
    action: str
    dry_run: bool
    backup: str | None
    before_hash: str
    after_hash: str | None
    verified: bool
    error: str | None = None
    db_diff: str | None = None
    signature_invalidated: bool = False

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

    def writer(temporary: Path) -> None:
        temporary.write_text(text, encoding="utf-8")

    atomic_replace(path, writer)


def save_snapshot(snapshot: LibrarySnapshot, path: Path) -> None:
    _write_json(path, snapshot.to_json())


def save_manifest(manifest: Manifest, path: Path) -> None:
    _write_json(path, manifest.to_json())


def load_manifest(path: Path) -> Manifest:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise LibraryError(
            "LIBRARY_NOT_FOUND",
            f"cannot read manifest {path}: {exc}",
            {"path": str(path)},
        ) from exc
    except json.JSONDecodeError as exc:
        raise LibraryError(
            "LIBRARY_INVALID_INPUT",
            f"invalid manifest {path}: {exc}",
            {"path": str(path)},
        ) from exc
    if not isinstance(data, dict):
        raise LibraryError(
            "LIBRARY_INVALID_INPUT",
            f"invalid manifest {path}: expected a JSON object, "
            f"got {type(data).__name__}",
            {"path": str(path)},
        )
    # A missing schema_version is legacy schema 2. A present value must be
    # exactly the supported schema, otherwise required fields may be absent.
    manifest_schema = data.get("schema_version", SCHEMA_VERSION)
    if manifest_schema != SCHEMA_VERSION:
        raise LibraryError(
            "LIBRARY_INVALID_INPUT",
            f"invalid manifest {path}: unsupported schema_version "
            f"{manifest_schema!r}, expected {SCHEMA_VERSION}",
            {"path": str(path), "schema_version": manifest_schema},
        )
    try:
        policy_data = data.get("policy") or {}
        summary_data = data.get("summary") or {}
        return Manifest(
            run=str(data["run"]),
            library=str(data["library"]),
            snapshot_hash=str(data["snapshot_hash"]),
            policy=ReconcilePolicy(
                min_confidence=float(policy_data.get("min_confidence", 0.5)),
                toc_min_coverage=float(policy_data.get("toc_min_coverage", 0.15)),
                toc_min_entries=int(policy_data.get("toc_min_entries", 3)),
                cover_min_pixels=int(policy_data.get("cover_min_pixels", 200)),
                metadata_fields=list(
                    policy_data.get(
                        "metadata_fields",
                        ["title", "authors", "series", "identifiers"],
                    )
                ),
                duplicate_check=bool(policy_data.get("duplicate_check", True)),
                plan_links=bool(policy_data.get("plan_links", False)),
            ),
            findings=[
                BookFinding(
                    id=str(entry["id"]),
                    book_id=int(entry["book_id"]),
                    dimension=str(entry["dimension"]),
                    action=str(entry["action"]),
                    current=entry.get("current"),
                    proposed=entry.get("proposed"),
                    confidence=float(entry["confidence"]),
                    evidence=[str(item) for item in entry.get("evidence") or []],
                    status=str(entry.get("status") or "proposed"),
                    reason=entry.get("reason"),
                )
                for entry in data.get("findings") or []
            ],
            summary=ManifestSummary(
                books=int(summary_data.get("books", 0)),
                findings=int(summary_data.get("findings", 0)),
                filtered=int(summary_data.get("filtered", 0)),
                by_action=dict(summary_data.get("by_action") or {}),
                by_dimension=dict(summary_data.get("by_dimension") or {}),
            ),
            schema_version=int(data.get("schema_version", SCHEMA_VERSION)),
            calibre_version=data.get("calibre_version"),
            calpdf_version=data.get("calpdf_version"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise LibraryError(
            "LIBRARY_INVALID_INPUT",
            f"invalid manifest {path}: {exc}",
            {"path": str(path)},
        ) from exc
