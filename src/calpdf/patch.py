"""Correction workflow: auditable patches over the document model.

A patch is an immutable JSON record of typed operations with exact before and
after values. Patches append to ``patches.jsonl``, status transitions append
to ``events.jsonl``, and ``chain.json`` is a rebuildable snapshot. The
document itself is never edited in place: applying a patch returns a new
document.

A workdir holds ``base.json`` (the extracted document), ``document.json``
(current), ``patches.jsonl``, ``events.jsonl`` and ``chain.json``. ``base.json``
is the replay origin needed to reconstruct the chain after a crash.

The contract is the correction-workflow specification in the ecosystem
architecture record.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import typer

from calpdf import errors, output
from calpdf.common import (
    atomic_write,
    locked_paths,
    validate_input_file,
)
from calpdf.errors import CalpdfError, ErrorCode
from calpdf.model import (
    Block,
    BlockKind,
    Document,
    DocumentState,
    Formula,
    Line,
    Page,
    ValidationIssue,
    canonical_json_value,
    document_hash,
    extract_text_layer,
    validate,
)

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class PatchError(CalpdfError):
    """A correction-workflow failure carrying its specification code."""

    def __init__(
        self,
        code: str,
        message: str,
        detail: dict[str, Any] | None = None,
        reason: str | None = None,
    ):
        super().__init__(
            message,
            ErrorCode.VALIDATION,
            {
                "patch_code": code,
                "reason": reason or code.lower(),
                **(detail or {}),
            },
        )
        self.patch_code = code


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


AUTHOR_KINDS = ("human", "model", "stage")
PATCH_STATUSES = ("proposed", "accepted", "rejected", "reverted")
EVENT_STATUSES = ("accepted", "rejected", "reverted", "approved", "reopened")


@dataclass(frozen=True)
class Author:
    kind: str
    name: str

    def to_json(self) -> dict[str, str]:
        return {"kind": self.kind, "name": self.name}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Author:
        kind = str(data.get("kind", "human"))
        if kind not in AUTHOR_KINDS:
            raise PatchError("PATCH_INVALID", f"invalid author kind '{kind}'")
        return cls(kind=kind, name=str(data.get("name", "")))

    @classmethod
    def current_user(cls) -> Author:
        try:
            name = getpass.getuser()
        except OSError:
            name = "unknown"
        return cls(kind="human", name=name)


_OPERATION_FIELDS: dict[str, tuple[str, ...]] = {
    "replace_text": ("target", "before", "after"),
    "set_kind": ("target", "before", "after"),
    "set_bbox": ("target", "before", "after"),
    "set_formula": ("target", "before", "after"),
    "delete_block": ("target", "before"),
    "insert_block": ("target", "after", "index"),
    "move_block": ("target", "before", "after"),
}


@dataclass
class Operation:
    op: str
    target: str
    before: Any = None
    after: Any = None
    index: int | None = None

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"op": self.op, "target": self.target}
        if self.op == "insert_block":
            data["after"] = self.after
            data["index"] = self.index
            return data
        if self.op in ("delete_block", "move_block"):
            data["before"] = self.before
            if self.op == "move_block":
                data["after"] = self.after
            else:
                data["index"] = self.index
            return data
        data["before"] = self.before
        data["after"] = self.after
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Operation:
        op = str(data.get("op", ""))
        if op not in _OPERATION_FIELDS:
            raise PatchError("PATCH_INVALID", f"unknown operation '{op}'")
        for name in _OPERATION_FIELDS[op]:
            if name not in data:
                raise PatchError("PATCH_INVALID", f"{op} is missing '{name}'")
        return cls(
            op=op,
            target=str(data["target"]),
            before=data.get("before"),
            after=data.get("after"),
            index=None if data.get("index") is None else int(data["index"]),
        )


@dataclass
class Patch:
    id: str
    seq: int
    document_id: str
    parent: str | None
    base_hash: str
    author: Author
    reason: str
    created_at: str
    operations: list[Operation]
    schema_version: int = 1

    def to_json(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "id": self.id,
            "seq": self.seq,
            "document_id": self.document_id,
            "parent": self.parent,
            "base_hash": self.base_hash,
            "author": self.author.to_json(),
            "reason": self.reason,
            "created_at": self.created_at,
            "operations": [operation.to_json() for operation in self.operations],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Patch:
        return cls(
            schema_version=int(data.get("schema_version", 1)),
            id=str(data["id"]),
            seq=int(data["seq"]),
            document_id=str(data["document_id"]),
            parent=data.get("parent"),
            base_hash=str(data["base_hash"]),
            author=Author.from_json(data["author"]),
            reason=str(data.get("reason", "")),
            created_at=str(data["created_at"]),
            operations=[Operation.from_json(op) for op in data["operations"]],
        )


@dataclass
class ChainEntry:
    id: str
    status: str
    result_hash: str | None = None
    decided_at: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "status": self.status,
            "result_hash": self.result_hash,
            "decided_at": self.decided_at,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ChainEntry:
        return cls(
            id=str(data["id"]),
            status=str(data["status"]),
            result_hash=data.get("result_hash"),
            decided_at=data.get("decided_at"),
        )


@dataclass
class Chain:
    document_id: str
    base_hash: str
    head_patch: str | None
    head_hash: str
    entries: list[ChainEntry] = field(default_factory=list)
    schema_version: int = 1

    def entry(self, patch_id: str) -> ChainEntry | None:
        for entry in self.entries:
            if entry.id == patch_id:
                return entry
        return None

    def to_json(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "document_id": self.document_id,
            "base_hash": self.base_hash,
            "head_patch": self.head_patch,
            "head_hash": self.head_hash,
            "entries": [entry.to_json() for entry in self.entries],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Chain:
        return cls(
            schema_version=int(data.get("schema_version", 1)),
            document_id=str(data["document_id"]),
            base_hash=str(data["base_hash"]),
            head_patch=data.get("head_patch"),
            head_hash=str(data["head_hash"]),
            entries=[ChainEntry.from_json(entry) for entry in data.get("entries", [])],
        )


@dataclass
class StatusEvent:
    patch_id: str | None
    status: str
    actor: Author
    reason: str
    at: str
    result_hash: str | None
    schema_version: int = 1

    def to_json(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "patch_id": self.patch_id,
            "status": self.status,
            "actor": self.actor.to_json(),
            "reason": self.reason,
            "at": self.at,
            "result_hash": self.result_hash,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> StatusEvent:
        status = str(data["status"])
        if status not in EVENT_STATUSES:
            raise PatchError("PATCH_CHAIN_CORRUPT", f"unknown event status {status}")
        return cls(
            schema_version=int(data.get("schema_version", 1)),
            patch_id=data.get("patch_id"),
            status=status,
            actor=Author.from_json(data["actor"]),
            reason=str(data.get("reason", "")),
            at=str(data["at"]),
            result_hash=data.get("result_hash"),
        )


@dataclass
class PatchLog:
    patches: list[Patch] = field(default_factory=list)

    def by_id(self, patch_id: str) -> Patch | None:
        for patch in self.patches:
            if patch.id == patch_id:
                return patch
        return None


@dataclass
class EventLog:
    events: list[StatusEvent] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Operation application
# ---------------------------------------------------------------------------


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _find_page(document: Document, page_id: str) -> Page:
    for page in document.pages:
        if page.id == page_id:
            return page
    raise PatchError("PATCH_TARGET_MISSING", f"page '{page_id}' is absent")


def _find_block(document: Document, target: str) -> tuple[Page, Block]:
    page_id, _, block_id = target.partition("/")
    if not block_id:
        raise PatchError("PATCH_INVALID", f"target '{target}' needs <page>/<block>")
    page = _find_page(document, page_id)
    for block in page.blocks:
        if block.id == block_id:
            return page, block
    raise PatchError("PATCH_TARGET_MISSING", f"block '{block_id}' is absent")


def _recompute_text(page: Page) -> None:
    page.text = "\n\n".join(
        block.text
        for block in page.blocks
        if block.kind not in (BlockKind.HEADER, BlockKind.FOOTER)
    )


def _block_json(block: Block) -> dict[str, Any]:
    return block.to_json()


def _apply_operation(document: Document, operation: Operation, index: int) -> None:
    if operation.op == "insert_block":
        page = _find_page(document, operation.target)
        if operation.index is None or not 0 <= operation.index <= len(page.blocks):
            raise PatchError(
                "PATCH_OPERATION_INVALID",
                f"insert index {operation.index} is outside the page",
                {"operation": index},
            )
        block = Block.from_json(operation.after)
        if any(existing.id == block.id for existing in page.blocks):
            raise PatchError(
                "PATCH_OPERATION_INVALID",
                f"inserted id '{block.id}' already exists",
                {"operation": index},
            )
        page.blocks.insert(operation.index, block)
        _recompute_text(page)
        return

    page, block = _find_block(document, operation.target)

    if operation.op == "replace_text":
        if block.text != operation.before:
            raise PatchError(
                "PATCH_STALE_OPERATION",
                "the current text differs from 'before'",
                {"operation": index, "before": operation.before, "current": block.text},
            )
        block.text = str(operation.after)
        if block.lines is not None:
            block.lines = [
                Line(
                    text=block.text,
                    bbox=block.bbox,
                    baseline_y=block.bbox[3],
                    span_start=0,
                    span_end=0,
                )
            ]
    elif operation.op == "set_kind":
        if str(block.kind) != operation.before:
            raise PatchError(
                "PATCH_STALE_OPERATION",
                "the current kind differs from 'before'",
                {
                    "operation": index,
                    "before": operation.before,
                    "current": str(block.kind),
                },
            )
        block.kind = BlockKind(operation.after)
    elif operation.op == "set_bbox":
        current = list(block.bbox)
        if current != list(operation.before):
            raise PatchError(
                "PATCH_STALE_OPERATION",
                "the current bbox differs from 'before'",
                {
                    "operation": index,
                    "before": operation.before,
                    "current": current,
                },
            )
        block.bbox = (
            float(operation.after[0]),
            float(operation.after[1]),
            float(operation.after[2]),
            float(operation.after[3]),
        )
    elif operation.op == "set_formula":
        current_formula = None if block.formula is None else block.formula.to_json()
        if current_formula != operation.before:
            raise PatchError(
                "PATCH_STALE_OPERATION",
                "the current formula differs from 'before'",
                {
                    "operation": index,
                    "before": operation.before,
                    "current": current_formula,
                },
            )
        block.formula = Formula.from_json(operation.after)
    elif operation.op == "delete_block":
        if _block_json(block) != operation.before:
            raise PatchError(
                "PATCH_STALE_OPERATION",
                "the current block differs from 'before'",
                {"operation": index},
            )
        operation.index = page.blocks.index(block)
        page.blocks = [item for item in page.blocks if item.id != block.id]
    elif operation.op == "move_block":
        if operation.before is None or not 0 <= operation.before < len(page.blocks):
            raise PatchError(
                "PATCH_OPERATION_INVALID", "move source is outside the page"
            )
        if page.blocks[operation.before].id != block.id:
            raise PatchError(
                "PATCH_STALE_OPERATION",
                "'before' index does not hold the target block",
                {"operation": index},
            )
        moved = page.blocks.pop(operation.before)
        target = int(operation.after)
        if not 0 <= target <= len(page.blocks):
            page.blocks.insert(operation.before, moved)
            raise PatchError(
                "PATCH_OPERATION_INVALID", "move target is outside the page"
            )
        page.blocks.insert(target, moved)
    else:
        raise PatchError("PATCH_INVALID", f"unknown operation '{operation.op}'")
    _recompute_text(page)


def _apply_operations(document: Document, operations: list[Operation]) -> Document:
    work = Document.from_json(document.to_json())
    for index, operation in enumerate(operations):
        _apply_operation(work, operation, index)
    return work


# ---------------------------------------------------------------------------
# Patch lifecycle
# ---------------------------------------------------------------------------


def make_patch(
    document: Document,
    operations: list[Operation],
    *,
    author: Author,
    reason: str = "",
    chain: Chain | None = None,
    seq: int | None = None,
) -> Patch:
    """Build a patch from operations whose before values match *document*."""
    if not operations:
        raise PatchError("PATCH_INVALID", "a patch needs at least one operation")
    _apply_operations(document, operations)
    next_seq = (
        seq if seq is not None else (len(chain.entries) + 1 if chain is not None else 1)
    )
    parent = chain.head_patch if chain is not None else None
    created_at = _now()
    digest = hashlib.sha256(
        canonical_json_value(
            {
                "document_id": document.id,
                "parent": parent,
                "operations": [operation.to_json() for operation in operations],
                "created_at": created_at,
            }
        ).encode("utf-8")
    ).hexdigest()[:8]
    return Patch(
        id=f"patch-{next_seq:04d}-{digest}",
        seq=next_seq,
        document_id=document.id,
        parent=parent,
        base_hash=document_hash(document),
        author=author,
        reason=reason,
        created_at=created_at,
        operations=operations,
    )


def validate_patch(document: Document, patch: Patch) -> list[ValidationIssue]:
    """Check a patch against a document without applying it."""
    issues: list[ValidationIssue] = []
    if patch.schema_version != 1:
        issues.append(
            ValidationIssue("/schema_version", "PATCH_VERSION", "unsupported")
        )
    if patch.document_id != document.id:
        issues.append(
            ValidationIssue("/document_id", "PATCH_INVALID", "document id differs")
        )
    if patch.base_hash != document_hash(document):
        issues.append(
            ValidationIssue("/base_hash", "MODEL_BASE_MISMATCH", "base hash differs")
        )
    if not patch.operations:
        issues.append(
            ValidationIssue("/operations", "PATCH_INVALID", "empty operation list")
        )
        return issues
    try:
        work = _apply_operations(document, patch.operations)
    except PatchError as exc:
        issues.append(ValidationIssue("/operations", exc.patch_code, str(exc)))
        return issues
    issues.extend(validate(work))
    return issues


def _is_applied(patch_id: str, chain: Chain, log: PatchLog) -> bool:
    """True when *patch_id* is in the ancestry of the head patch."""
    seen: set[str] = set()
    current = chain.head_patch
    while current is not None and current not in seen:
        if current == patch_id:
            return True
        seen.add(current)
        patch = log.by_id(current)
        current = patch.parent if patch is not None else None
    return False


def apply_patch(
    document: Document, patch: Patch, chain: Chain, log: PatchLog | None = None
) -> tuple[Document, Chain]:
    """Apply one patch and return the new document and chain."""
    if patch.document_id != document.id:
        raise PatchError("PATCH_INVALID", "patch targets another document")
    if patch.base_hash != document_hash(document):
        raise PatchError(
            "MODEL_BASE_MISMATCH",
            "the patch base differs from the document",
            {"base": patch.base_hash, "current": document_hash(document)},
        )
    if document.state is DocumentState.APPROVED:
        raise PatchError(
            "MODEL_STATE_INVALID",
            "the document is approved, reopen it first",
            {"state": str(document.state), "action": "apply"},
        )
    entry = chain.entry(patch.id)
    if entry is not None and entry.status in ("rejected", "reverted"):
        raise PatchError(
            "PATCH_ORDER_INVALID",
            f"patch is {entry.status}",
            {"patch": patch.id, "status": entry.status},
        )
    if patch.author.kind == "model" and (entry is None or entry.status == "proposed"):
        raise PatchError(
            "MODEL_STATE_INVALID",
            "a model patch needs acceptance before it applies",
            {"state": "proposed", "action": "apply"},
        )
    if log is not None and _is_applied(patch.id, chain, log):
        raise PatchError(
            "PATCH_ORDER_INVALID",
            "the patch is already applied",
            {"patch": patch.id},
        )
    work = _apply_operations(document, patch.operations)
    issues = validate(work)
    if issues:
        raise PatchError(
            "PATCH_INVALID",
            "the patched document is invalid",
            {"issues": [issue.to_json() for issue in issues[:10]]},
            reason=(
                "model_version_unsupported"
                if any(issue.code == "MODEL_VERSION" for issue in issues)
                else "model_invalid"
            ),
        )
    work.revision += 1
    work.state = DocumentState.CORRECTED
    new_chain = Chain.from_json(chain.to_json())
    if entry is None:
        new_chain.entries.append(
            ChainEntry(
                id=patch.id,
                status="accepted",
                result_hash=document_hash(work),
                decided_at=_now(),
            )
        )
    else:
        entry.status = "accepted"
        entry.result_hash = document_hash(work)
        entry.decided_at = _now()
    new_chain.head_patch = patch.id
    new_chain.head_hash = document_hash(work)
    return work, new_chain


def _undo_operation(document: Document, operation: Operation, index: int) -> None:
    if operation.op == "insert_block":
        page = _find_page(document, operation.target)
        block_id = operation.after["id"]
        for position, block in enumerate(page.blocks):
            if block.id == block_id:
                page.blocks.pop(position)
                _recompute_text(page)
                return
        raise PatchError(
            "PATCH_TARGET_MISSING", f"inserted block '{block_id}' is absent"
        )
    if operation.op == "delete_block":
        page = _find_page(document, operation.target.partition("/")[0])
        position = operation.index if operation.index is not None else len(page.blocks)
        page.blocks.insert(position, Block.from_json(operation.before))
        _recompute_text(page)
        return
    page, block = _find_block(document, operation.target)
    if operation.op == "replace_text":
        if block.text != operation.after:
            raise PatchError("PATCH_STALE_OPERATION", "text changed outside the chain")
        block.text = str(operation.before)
        if block.lines is not None:
            block.lines = [
                Line(
                    text=block.text,
                    bbox=block.bbox,
                    baseline_y=block.bbox[3],
                    span_start=0,
                    span_end=0,
                )
            ]
    elif operation.op == "set_kind":
        block.kind = BlockKind(operation.before)
    elif operation.op == "set_bbox":
        block.bbox = (
            float(operation.before[0]),
            float(operation.before[1]),
            float(operation.before[2]),
            float(operation.before[3]),
        )
    elif operation.op == "set_formula":
        block.formula = (
            None if operation.before is None else Formula.from_json(operation.before)
        )
    elif operation.op == "delete_block":
        position = operation.index if operation.index is not None else len(page.blocks)
        page.blocks.insert(position, Block.from_json(operation.before))
    elif operation.op == "move_block":
        moved = page.blocks.pop(int(operation.after))
        page.blocks.insert(int(operation.before), moved)
    else:
        raise PatchError("PATCH_INVALID", f"unknown operation '{operation.op}'")
    _recompute_text(page)


def revert_patch(
    document: Document,
    patch_id: str,
    chain: Chain,
    log: PatchLog,
) -> tuple[Document, Chain]:
    """Revert the head patch and return the new document and chain."""
    if chain.head_patch != patch_id:
        raise PatchError(
            "PATCH_ORDER_INVALID",
            "only the head patch can be reverted",
            {"patch": patch_id, "head": chain.head_patch},
        )
    patch = log.by_id(patch_id)
    if patch is None:
        raise PatchError(
            "PATCH_CHAIN_CORRUPT", f"patch '{patch_id}' is absent from the log"
        )
    work = Document.from_json(document.to_json())
    for index in reversed(range(len(patch.operations))):
        _undo_operation(work, patch.operations[index], index)
    issues = validate(work)
    if issues:
        raise PatchError(
            "PATCH_INVALID",
            "the reverted document is invalid",
            {"issues": [issue.to_json() for issue in issues[:10]]},
            reason=(
                "model_version_unsupported"
                if any(issue.code == "MODEL_VERSION" for issue in issues)
                else "model_invalid"
            ),
        )
    work.revision += 1
    work.state = DocumentState.CORRECTED
    new_chain = Chain.from_json(chain.to_json())
    entry = new_chain.entry(patch_id)
    if entry is not None:
        entry.status = "reverted"
        entry.decided_at = _now()
    new_chain.head_patch = patch.parent
    new_chain.head_hash = document_hash(work)
    return work, new_chain


def replay(base: Document, log: PatchLog, events: EventLog) -> Document:
    """Rebuild the current document from the base and the two logs."""
    statuses: dict[str, str] = {}
    for event in events.events:
        if event.patch_id is not None:
            statuses[event.patch_id] = event.status
    document = Document.from_json(base.to_json())
    applied = 0
    for patch in sorted(log.patches, key=lambda item: item.seq):
        if statuses.get(patch.id) == "accepted":
            document = _apply_operations(document, patch.operations)
            applied += 1
    head = document_hash(base)
    revision = base.revision
    for event in events.events:
        if event.status == "accepted" and event.patch_id is not None:
            if event.result_hash is not None and event.result_hash != head:
                revision += 1
                head = event.result_hash
        elif event.status == "reverted":
            revision += 1
            head = event.result_hash or head
    document.revision = revision
    if applied:
        document.state = DocumentState.CORRECTED
    last_document_event = next(
        (event.status for event in reversed(events.events) if event.patch_id is None),
        None,
    )
    if last_document_event == "approved":
        document.state = DocumentState.APPROVED
    elif last_document_event == "reopened":
        document.state = DocumentState.CORRECTED
    return document


# ---------------------------------------------------------------------------
# Workdir persistence
# ---------------------------------------------------------------------------


WORKDIR_FILES = (
    "base.json",
    "document.json",
    "patches.jsonl",
    "events.jsonl",
    "chain.json",
)


def _read_jsonl(path: Path, kind: str) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    records: list[dict[str, Any]] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            truncated_tail = number == len(lines) and not text.endswith("\n")
            if truncated_tail:
                continue
            raise PatchError(
                "PATCH_CHAIN_CORRUPT",
                f"{path.name} line {number} is unreadable",
                {"file": str(path), "line": number},
            ) from None
    return records


def load_log(path: Path) -> PatchLog:
    return PatchLog(
        patches=[Patch.from_json(record) for record in _read_jsonl(path, "patch")]
    )


def load_events(path: Path) -> EventLog:
    return EventLog(
        events=[StatusEvent.from_json(record) for record in _read_jsonl(path, "event")]
    )


def rebuild_chain(
    document_id: str,
    base_hash: str,
    log: PatchLog,
    events: EventLog,
) -> Chain:
    """Fold events over patches into the current chain state."""
    entries = {
        patch.id: ChainEntry(id=patch.id, status="proposed") for patch in log.patches
    }
    head_patch: str | None = None
    head_hash = base_hash
    for event in events.events:
        if event.patch_id is None:
            if event.status in ("approved", "reopened") and event.result_hash:
                head_hash = event.result_hash
            continue
        entry = entries.get(event.patch_id)
        if entry is None:
            raise PatchError(
                "PATCH_CHAIN_CORRUPT",
                f"event names unknown patch '{event.patch_id}'",
            )
        entry.status = event.status
        entry.result_hash = event.result_hash
        entry.decided_at = event.at
        if event.status == "accepted":
            if event.result_hash and event.result_hash != head_hash:
                head_patch = event.patch_id
                head_hash = event.result_hash
        elif event.status == "reverted":
            patch = log.by_id(event.patch_id)
            head_patch = patch.parent if patch is not None else None
            head_hash = event.result_hash or head_hash
    return Chain(
        document_id=document_id,
        base_hash=base_hash,
        head_patch=head_patch,
        head_hash=head_hash,
        entries=[entries[patch.id] for patch in log.patches],
    )


@dataclass
class Workdir:
    root: Path

    @property
    def base_path(self) -> Path:
        return self.root / "base.json"

    @property
    def document_path(self) -> Path:
        return self.root / "document.json"

    @property
    def patches_path(self) -> Path:
        return self.root / "patches.jsonl"

    @property
    def events_path(self) -> Path:
        return self.root / "events.jsonl"

    @property
    def chain_path(self) -> Path:
        return self.root / "chain.json"

    def exists(self) -> bool:
        return self.document_path.exists() and self.base_path.exists()

    def create(self, document: Document) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.base_path.write_text(
            json.dumps(document.to_json(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        self.document_path.write_text(
            json.dumps(document.to_json(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        self.patches_path.touch()
        self.events_path.touch()
        chain = Chain(
            document_id=document.id,
            base_hash=document_hash(document),
            head_patch=None,
            head_hash=document_hash(document),
        )
        self.chain_path.write_text(
            json.dumps(chain.to_json(), indent=2) + "\n", encoding="utf-8"
        )

    def load_document(self) -> Document:
        if not self.document_path.exists():
            raise PatchError("PATCH_CHAIN_CORRUPT", f"{self.document_path} is missing")
        return Document.from_json(
            json.loads(self.document_path.read_text(encoding="utf-8"))
        )

    def load_base(self) -> Document:
        if not self.base_path.exists():
            raise PatchError("PATCH_CHAIN_CORRUPT", f"{self.base_path} is missing")
        return Document.from_json(
            json.loads(self.base_path.read_text(encoding="utf-8"))
        )

    def load_chain(self) -> Chain | None:
        if not self.chain_path.exists():
            return None
        return Chain.from_json(json.loads(self.chain_path.read_text(encoding="utf-8")))

    def write_chain(self, chain: Chain) -> None:
        atomic_write(
            self.chain_path,
            lambda temp: temp.write_text(
                json.dumps(chain.to_json(), indent=2) + "\n", encoding="utf-8"
            ),
        )

    def write_document(self, document: Document) -> None:
        atomic_write(
            self.document_path,
            lambda temp: temp.write_text(
                json.dumps(document.to_json(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            ),
        )

    def reconcile(self) -> tuple[Document, Chain, PatchLog, EventLog]:
        """Load the workdir, repairing the chain and document from the logs."""
        base = self.load_base()
        log = load_log(self.patches_path)
        events = load_events(self.events_path)
        chain = rebuild_chain(base.id, document_hash(base), log, events)
        document = self.load_document()
        stored = self.load_chain()
        if stored is not None and stored.to_json() != chain.to_json():
            self.write_chain(chain)
        if document_hash(document) != chain.head_hash:
            document = replay(base, log, events)
            self.write_document(document)
        return document, chain, log, events

    def append_patch(self, patch: Patch) -> None:
        line = json.dumps(patch.to_json(), ensure_ascii=False) + "\n"
        with (
            locked_paths(self.patches_path),
            self.patches_path.open("a", encoding="utf-8") as handle,
        ):
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())

    def append_event(self, event: StatusEvent) -> None:
        line = json.dumps(event.to_json(), ensure_ascii=False) + "\n"
        with (
            locked_paths(self.events_path),
            self.events_path.open("a", encoding="utf-8") as handle,
        ):
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())

    def refresh_chain(self) -> Chain:
        base = self.load_base()
        chain = rebuild_chain(
            base.id,
            document_hash(base),
            load_log(self.patches_path),
            load_events(self.events_path),
        )
        self.write_chain(chain)
        return chain


def default_workdir(pdf: Path) -> Path:
    return pdf.parent / ".calpdf" / pdf.stem


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _resolve_workdir(target: Path) -> Workdir:
    if target.is_dir():
        return Workdir(target)
    validate_input_file(target, label="Input PDF")
    workdir = Workdir(default_workdir(target))
    if not workdir.exists():
        document = extract_text_layer(target)
        workdir.create(document)
        output.info(f"Created correction workdir {workdir.root}")
    return workdir


def _patch_table(workdir: Workdir, chain: Chain, log: PatchLog) -> str:
    rows = ["ID                     STATUS    AUTHOR  REASON"]
    for patch in log.patches:
        entry = chain.entry(patch.id)
        status = entry.status if entry is not None else "proposed"
        rows.append(f"{patch.id:<22} {status:<9} {patch.author.name:<7} {patch.reason}")
    return "\n".join(rows)


def patch_main(
    target: Path = typer.Argument(..., help="PDF or an existing correction workdir"),
    patch_file: Path | None = typer.Option(
        None, "--patch", help="Patch JSON file to append."
    ),
    list_patches: bool = typer.Option(False, "--list", help="List the patch log."),
    apply_id: str | None = typer.Option(None, "--apply", help="Apply a patch by id."),
    revert_id: str | None = typer.Option(
        None, "--revert", help="Revert the head patch by id."
    ),
    show_diff: bool = typer.Option(
        False, "--diff", help="Print each operation and its values."
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Print JSON instead of a table. Deprecated alias."
    ),
    output_format: str = typer.Option(
        "text", "--format", help="Output format: text or json."
    ),
    out: Path | None = typer.Option(
        None, "--out", help="Write the current document here."
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Replace an existing --out file."
    ),
) -> None:
    """Create, apply and revert correction patches over a document model.

    A PDF argument opens or creates its correction workdir beside it. Every
    patch is appended to an immutable log, status changes go to an event log,
    and chain.json is a rebuildable snapshot.
    """
    try:
        if output_format not in ("text", "json"):
            raise PatchError(
                "PATCH_INVALID",
                f"unknown format '{output_format}'. Use text or json.",
            )
        if as_json:
            output_format = "json"
        workdir = _resolve_workdir(target)
        if not workdir.exists():
            raise PatchError("PATCH_CHAIN_CORRUPT", f"{workdir.root} has no document")
        document, chain, log, events = workdir.reconcile()

        if patch_file is not None:
            payload = json.loads(patch_file.read_text(encoding="utf-8"))
            if isinstance(payload, list):
                raw_ops = payload
                author = Author.current_user()
                reason = ""
            else:
                raw_ops = payload.get("operations", [])
                author = Author.from_json(
                    payload.get(
                        "author", {"kind": "human", "name": Author.current_user().name}
                    )
                )
                reason = str(payload.get("reason", ""))
            operations = [Operation.from_json(op) for op in raw_ops]
            patch = make_patch(
                document,
                operations,
                author=author,
                reason=reason,
                chain=chain,
                seq=len(log.patches) + 1,
            )
            workdir.append_patch(patch)
            log = load_log(workdir.patches_path)
            chain = workdir.refresh_chain()
            output.info(f"Appended {patch.id}")

        if apply_id:
            target_patch = log.by_id(apply_id)
            if target_patch is None:
                raise PatchError("PATCH_INVALID", f"patch '{apply_id}' is absent")
            document, chain = apply_patch(document, target_patch, chain, log)
            workdir.append_event(
                StatusEvent(
                    patch_id=target_patch.id,
                    status="accepted",
                    actor=Author.current_user(),
                    reason="",
                    at=_now(),
                    result_hash=document_hash(document),
                )
            )
            workdir.write_document(document)
            chain = workdir.refresh_chain()
            output.info(f"Applied {target_patch.id}")

        if revert_id:
            document, chain = revert_patch(document, revert_id, chain, log)
            workdir.append_event(
                StatusEvent(
                    patch_id=revert_id,
                    status="reverted",
                    actor=Author.current_user(),
                    reason="",
                    at=_now(),
                    result_hash=document_hash(document),
                )
            )
            workdir.write_document(document)
            chain = workdir.refresh_chain()
            output.info(f"Reverted {revert_id}")

        if out is not None:
            calibre_root = Path("/data/media/calibre")
            resolved = out.resolve()
            if resolved == calibre_root or calibre_root in resolved.parents:
                raise PatchError(
                    "PATCH_INVALID", "refusing to write inside the Calibre library"
                )
            if out.exists() and not overwrite:
                raise PatchError("PATCH_INVALID", f"'{out}' exists, pass --overwrite")
            atomic_write(
                out,
                lambda temp: temp.write_text(
                    json.dumps(document.to_json(), indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                ),
            )
            output.info(f"Wrote {out}")

        if list_patches or output_format == "json":
            if output_format == "json":
                output.raw(
                    json.dumps(
                        {
                            "patches": [patch.to_json() for patch in log.patches],
                            "chain": chain.to_json(),
                            "state": str(document.state),
                        },
                        indent=2,
                    )
                )
            else:
                output.raw(_patch_table(workdir, chain, log))
        if show_diff:
            for patch in log.patches:
                for operation in patch.operations:
                    output.raw(
                        f"{patch.id} {operation.op} {operation.target} "
                        f"{json.dumps(operation.to_json(), ensure_ascii=False)}"
                    )
            for event in events.events:
                output.detail(
                    f"{event.at} {event.status} {event.patch_id or 'document'}"
                )
    except typer.Exit:
        raise
    except CalpdfError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None


def review_main(
    workdir: Path = typer.Argument(..., help="Correction workdir"),
    accept: str | None = typer.Option(
        None, "--accept", help="Accept a proposed patch."
    ),
    reject: str | None = typer.Option(
        None, "--reject", help="Reject a proposed patch."
    ),
    reason: str = typer.Option(
        "", "--reason", help="Reason recorded with a rejection."
    ),
    approve: bool = typer.Option(
        False, "--approve", help="Approve the corrected document."
    ),
    reopen: bool = typer.Option(False, "--reopen", help="Reopen an approved document."),
) -> None:
    """Review patches and the document state.

    Accept or reject a proposed patch, or approve and reopen the document.
    Every transition is appended to events.jsonl and chain.json is rebuilt.
    """
    try:
        state = Workdir(workdir)
        if not state.exists():
            raise PatchError("PATCH_CHAIN_CORRUPT", f"{workdir} has no document")
        document, chain, log, _events = state.reconcile()
        actor = Author.current_user()

        if accept:
            if log.by_id(accept) is None:
                raise PatchError("PATCH_INVALID", f"patch '{accept}' is absent")
            state.append_event(
                StatusEvent(
                    patch_id=accept,
                    status="accepted",
                    actor=actor,
                    reason="",
                    at=_now(),
                    result_hash=chain.head_hash,
                )
            )
            output.info(f"Accepted {accept}")
        if reject:
            if log.by_id(reject) is None:
                raise PatchError("PATCH_INVALID", f"patch '{reject}' is absent")
            state.append_event(
                StatusEvent(
                    patch_id=reject,
                    status="rejected",
                    actor=actor,
                    reason=reason,
                    at=_now(),
                    result_hash=None,
                )
            )
            output.info(f"Rejected {reject}")

        if approve:
            if document.state is not DocumentState.CORRECTED:
                raise PatchError(
                    "MODEL_STATE_INVALID",
                    f"cannot approve a {document.state} document",
                    {"state": str(document.state), "action": "approve"},
                )
            document.state = DocumentState.APPROVED
            state.write_document(document)
            state.append_event(
                StatusEvent(
                    patch_id=None,
                    status="approved",
                    actor=actor,
                    reason="",
                    at=_now(),
                    result_hash=document_hash(document),
                )
            )
            output.info("Approved")
        if reopen:
            if document.state is not DocumentState.APPROVED:
                raise PatchError(
                    "MODEL_STATE_INVALID",
                    f"cannot reopen a {document.state} document",
                    {"state": str(document.state), "action": "reopen"},
                )
            document.state = DocumentState.CORRECTED
            state.write_document(document)
            state.append_event(
                StatusEvent(
                    patch_id=None,
                    status="reopened",
                    actor=actor,
                    reason="",
                    at=_now(),
                    result_hash=document_hash(document),
                )
            )
            output.info("Reopened")

        chain = state.refresh_chain()
        output.detail(
            f"state={document.state} head={chain.head_patch or 'none'} "
            f"hash={chain.head_hash[:16]}"
        )
    except typer.Exit:
        raise
    except CalpdfError as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
    except Exception as exc:
        errors.emit(exc)
        raise typer.Exit(1) from None
