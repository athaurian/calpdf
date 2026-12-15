"""Tests for the correction workflow: operations, logs, chain rebuild, CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from calpdf.cli import app
from calpdf.model import (
    Block,
    BlockKind,
    Document,
    DocumentMeta,
    DocumentState,
    Page,
    Provenance,
    Source,
    Stage,
    document_hash,
)
from calpdf.patch import (
    Author,
    Operation,
    PatchError,
    PatchLog,
    StatusEvent,
    Workdir,
    apply_patch,
    load_log,
    make_patch,
    replay,
    revert_patch,
)

runner = CliRunner()
SHA = "c" * 64
DOC_ID = "doc-" + "c" * 16
PAGE_ID = f"{DOC_ID}:p0001"


def make_document() -> Document:
    blocks = [
        Block(
            id="b1",
            kind=BlockKind.PARAGRAPH,
            bbox=(0.0, 0.0, 100.0, 20.0),
            text="one",
            provenance=Provenance(stage=Stage.TEXT_LAYER, tool="pdftotext"),
        ),
        Block(
            id="b2",
            kind=BlockKind.PARAGRAPH,
            bbox=(0.0, 30.0, 100.0, 50.0),
            text="two",
            provenance=Provenance(stage=Stage.TEXT_LAYER, tool="pdftotext"),
        ),
    ]
    page = Page(
        id=PAGE_ID,
        number=1,
        width=612.0,
        height=792.0,
        rotation=0,
        text="one\n\ntwo",
        blocks=blocks,
        warnings=[],
    )
    return Document(
        id=DOC_ID,
        source=Source(
            path="/tmp/a.pdf",
            sha256=SHA,
            size_bytes=10,
            mime="application/pdf",
            page_count=1,
        ),
        meta=DocumentMeta(),
        pages=[page],
    )


def empty_chain(document: Document):
    from calpdf.patch import Chain

    return Chain(
        document_id=document.id,
        base_hash=document_hash(document),
        head_patch=None,
        head_hash=document_hash(document),
    )


def applied(document: Document, operation: Operation):
    chain = empty_chain(document)
    patch = make_patch(
        document, [operation], author=Author("human", "tester"), chain=chain
    )
    new_document, new_chain = apply_patch(document, patch, chain)
    return patch, new_document, new_chain


# ---------------------------------------------------------------------------
# Every operation applies and reverts
# ---------------------------------------------------------------------------


def _operations() -> list[Operation]:
    block = make_document().pages[0].blocks[0]
    return [
        Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE"),
        Operation("set_kind", f"{PAGE_ID}/b1", before="paragraph", after="heading"),
        Operation(
            "set_bbox",
            f"{PAGE_ID}/b1",
            before=[0.0, 0.0, 100.0, 20.0],
            after=[1.0, 1.0, 90.0, 10.0],
        ),
        Operation("delete_block", f"{PAGE_ID}/b1", before=block.to_json()),
        Operation(
            "insert_block",
            PAGE_ID,
            after=Block(
                id="b3",
                kind=BlockKind.PARAGRAPH,
                bbox=(0.0, 60.0, 100.0, 80.0),
                text="three",
                provenance=Provenance(stage=Stage.HUMAN, tool="user"),
            ).to_json(),
            index=2,
        ),
        Operation("move_block", f"{PAGE_ID}/b1", before=0, after=1),
    ]


@pytest.mark.parametrize("operation", _operations(), ids=lambda op: op.op)
def test_operation_applies_and_reverts(operation: Operation) -> None:
    document = make_document()
    patch, patched, chain = applied(document, operation)
    assert document_hash(patched) != document_hash(document)
    reverted, chain = revert_patch(patched, patch.id, chain, PatchLog([patch]))
    assert [block.to_json() for block in reverted.pages[0].blocks] == [
        block.to_json() for block in document.pages[0].blocks
    ]


def test_set_formula_applies_after_set_kind() -> None:
    document = make_document()
    chain = empty_chain(document)
    operations = [
        Operation("set_kind", f"{PAGE_ID}/b1", before="paragraph", after="formula"),
        Operation(
            "set_formula",
            f"{PAGE_ID}/b1",
            before=None,
            after={"latex": "x^2", "display": True, "confidence": None},
        ),
        Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="x^2"),
    ]
    patch = make_patch(
        document, operations, author=Author("human", "tester"), chain=chain
    )
    patched, _ = apply_patch(document, patch, chain)
    assert patched.pages[0].blocks[0].formula is not None


# ---------------------------------------------------------------------------
# Conflicts and errors
# ---------------------------------------------------------------------------


def test_base_mismatch() -> None:
    document = make_document()
    chain = empty_chain(document)
    patch = make_patch(
        document,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE")],
        author=Author("human", "tester"),
        chain=chain,
    )
    other = make_document()
    other.pages[0].blocks[0].text = "changed"
    with pytest.raises(PatchError) as caught:
        apply_patch(other, patch, chain)
    assert caught.value.patch_code == "MODEL_BASE_MISMATCH"


def test_stale_operation() -> None:
    document = make_document()
    operation = Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE")
    patch, patched, chain = applied(document, operation)
    # A hand-edited patch keeps the correct base but a wrong before value.
    stale = make_patch(
        patched,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="ONE", after="X")],
        author=Author("human", "tester"),
        chain=chain,
    )
    stale.operations[0].before = "one"
    with pytest.raises(PatchError) as caught:
        apply_patch(patched, stale, chain)
    assert caught.value.patch_code == "PATCH_STALE_OPERATION"


def test_target_missing() -> None:
    document = make_document()
    with pytest.raises(PatchError) as caught:
        make_patch(
            document,
            [Operation("replace_text", f"{PAGE_ID}/b9", before="x", after="y")],
            author=Author("human", "tester"),
        )
    assert caught.value.patch_code == "PATCH_TARGET_MISSING"


def test_insert_index_out_of_range() -> None:
    document = make_document()
    block = Block(
        id="b3",
        kind=BlockKind.PARAGRAPH,
        bbox=(0.0, 60.0, 100.0, 80.0),
        text="three",
        provenance=Provenance(stage=Stage.HUMAN, tool="user"),
    )
    with pytest.raises(PatchError) as caught:
        make_patch(
            document,
            [Operation("insert_block", PAGE_ID, after=block.to_json(), index=99)],
            author=Author("human", "tester"),
        )
    assert caught.value.patch_code == "PATCH_OPERATION_INVALID"


def test_revert_non_head() -> None:
    document = make_document()
    chain = empty_chain(document)
    first = make_patch(
        document,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE")],
        author=Author("human", "tester"),
        chain=chain,
    )
    patched, chain = apply_patch(document, first, chain)
    second = make_patch(
        patched,
        [Operation("replace_text", f"{PAGE_ID}/b2", before="two", after="TWO")],
        author=Author("human", "tester"),
        chain=chain,
    )
    patched, chain = apply_patch(patched, second, chain)
    with pytest.raises(PatchError) as caught:
        revert_patch(patched, first.id, chain, PatchLog([first, second]))
    assert caught.value.patch_code == "PATCH_ORDER_INVALID"


def test_apply_on_approved_document() -> None:
    approved = make_document()
    approved.state = DocumentState.APPROVED
    approved_chain = empty_chain(approved)
    patch = make_patch(
        approved,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE")],
        author=Author("human", "tester"),
        chain=approved_chain,
    )
    with pytest.raises(PatchError) as caught:
        apply_patch(approved, patch, approved_chain)
    assert caught.value.patch_code == "MODEL_STATE_INVALID"


def test_model_patch_needs_acceptance() -> None:
    document = make_document()
    chain = empty_chain(document)
    patch = make_patch(
        document,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE")],
        author=Author("model", "some-vlm"),
        chain=chain,
    )
    with pytest.raises(PatchError) as caught:
        apply_patch(document, patch, chain)
    assert caught.value.patch_code == "MODEL_STATE_INVALID"


def test_rejected_patch_cannot_apply() -> None:
    document = make_document()
    chain = empty_chain(document)
    patch = make_patch(
        document,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE")],
        author=Author("model", "some-vlm"),
        chain=chain,
    )
    chain.entries.append(make_entry(patch.id, "rejected"))
    with pytest.raises(PatchError) as caught:
        apply_patch(document, patch, chain)
    assert caught.value.patch_code == "PATCH_ORDER_INVALID"


def make_entry(patch_id: str, status: str):
    from calpdf.patch import ChainEntry

    return ChainEntry(id=patch_id, status=status)


# ---------------------------------------------------------------------------
# Workdir, events, replay
# ---------------------------------------------------------------------------


def _workdir(tmp_path: Path) -> Workdir:
    workdir = Workdir(tmp_path / "work")
    workdir.create(make_document())
    return workdir


def _append_and_apply(workdir: Workdir, operations: list[Operation], author: Author):
    document, chain, log, events = workdir.reconcile()
    patch = make_patch(
        document,
        operations,
        author=author,
        chain=chain,
        seq=len(log.patches) + 1,
    )
    workdir.append_patch(patch)
    document, chain = apply_patch(document, patch, chain, log)
    workdir.append_event(
        StatusEvent(
            patch_id=patch.id,
            status="accepted",
            actor=author,
            reason="",
            at="2026-12-14T00:00:00+00:00",
            result_hash=document_hash(document),
        )
    )
    workdir.write_document(document)
    workdir.refresh_chain()
    return patch


def test_workdir_round_trip(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path)
    patch = _append_and_apply(
        workdir,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE")],
        Author("human", "tester"),
    )
    document, chain, log, events = workdir.reconcile()
    assert chain.head_patch == patch.id
    assert document.pages[0].blocks[0].text == "ONE"
    assert replay(workdir.load_base(), log, events).to_json() == document.to_json()


def test_chain_json_can_be_deleted(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path)
    _append_and_apply(
        workdir,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE")],
        Author("human", "tester"),
    )
    before = workdir.load_chain()
    workdir.chain_path.unlink()
    document, chain, _, _ = workdir.reconcile()
    assert workspace_chain(chain) == workspace_chain(before)
    assert document.pages[0].blocks[0].text == "ONE"


def workspace_chain(chain) -> dict:
    assert chain is not None
    payload = chain.to_json()
    payload["entries"] = [
        {key: entry[key] for key in ("id", "status", "result_hash")}
        for entry in payload["entries"]
    ]
    return payload


def test_truncated_final_line_is_discarded(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path)
    _append_and_apply(
        workdir,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE")],
        Author("human", "tester"),
    )
    with workdir.patches_path.open("a", encoding="utf-8") as handle:
        handle.write('{"broken": ')
    log = load_log(workdir.patches_path)
    assert len(log.patches) == 1


def test_corrupt_middle_line_fails(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path)
    _append_and_apply(
        workdir,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE")],
        Author("human", "tester"),
    )
    lines = workdir.patches_path.read_text(encoding="utf-8").splitlines()
    workdir.patches_path.write_text(
        "not json\n" + "\n".join(lines) + "\n", encoding="utf-8"
    )
    with pytest.raises(PatchError) as caught:
        load_log(workdir.patches_path)
    assert caught.value.patch_code == "PATCH_CHAIN_CORRUPT"


def test_rejected_patch_is_skipped_by_replay(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path)
    document, chain, log, _ = workdir.reconcile()
    patch = make_patch(
        document,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="BAD")],
        author=Author("model", "vlm"),
        chain=chain,
        seq=1,
    )
    workdir.append_patch(patch)
    workdir.append_event(
        StatusEvent(
            patch_id=patch.id,
            status="rejected",
            actor=Author("human", "tester"),
            reason="wrong",
            at="2026-12-14T00:00:00+00:00",
            result_hash=None,
        )
    )
    _, _, log, events = workdir.reconcile()
    replayed = replay(workdir.load_base(), log, events)
    assert replayed.pages[0].blocks[0].text == "one"


def test_approval_and_reopen_events(tmp_path: Path) -> None:
    workdir = _workdir(tmp_path)
    _append_and_apply(
        workdir,
        [Operation("replace_text", f"{PAGE_ID}/b1", before="one", after="ONE")],
        Author("human", "tester"),
    )
    document, _, _, _ = workdir.reconcile()
    document.state = DocumentState.APPROVED
    workdir.write_document(document)
    workdir.append_event(
        StatusEvent(
            patch_id=None,
            status="approved",
            actor=Author("human", "tester"),
            reason="",
            at="2026-12-14T00:00:00+00:00",
            result_hash=document_hash(document),
        )
    )
    workdir.refresh_chain()
    document, chain, _, _ = workdir.reconcile()
    assert document.state is DocumentState.APPROVED
    assert chain.head_hash == document_hash(document)

    document.state = DocumentState.CORRECTED
    workdir.write_document(document)
    workdir.append_event(
        StatusEvent(
            patch_id=None,
            status="reopened",
            actor=Author("human", "tester"),
            reason="",
            at="2026-12-14T00:00:01+00:00",
            result_hash=document_hash(document),
        )
    )
    workdir.refresh_chain()
    document, _, _, _ = workdir.reconcile()
    assert document.state is DocumentState.CORRECTED


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _pdf_workdir(sample_pdf: Path) -> Path:
    result = runner.invoke(app, ["patch", str(sample_pdf), "--list"])
    assert result.exit_code == 0, result.output
    return sample_pdf.parent / ".calpdf" / sample_pdf.stem


def test_cli_patch_format_json_and_alias(sample_pdf: Path) -> None:
    workdir = _pdf_workdir(sample_pdf)
    via_format = runner.invoke(app, ["patch", str(workdir), "--format", "json"])
    assert via_format.exit_code == 0, via_format.output
    payload = json.loads(via_format.output)
    assert payload["state"] == "extracted"
    via_alias = runner.invoke(app, ["patch", str(workdir), "--json"])
    assert via_alias.exit_code == 0, via_alias.output
    assert json.loads(via_alias.output) == payload
    bad = runner.invoke(app, ["patch", str(workdir), "--format", "yaml"])
    assert bad.exit_code != 0
    assert "unknown format 'yaml'" in bad.output


def test_cli_creates_workdir(sample_pdf: Path) -> None:
    workdir = _pdf_workdir(sample_pdf)
    assert (workdir / "document.json").exists()
    assert (workdir / "base.json").exists()


def test_cli_append_apply_and_list(sample_pdf: Path, tmp_path: Path) -> None:
    workdir = _pdf_workdir(sample_pdf)
    document = json.loads((workdir / "document.json").read_text())
    page_id = document["pages"][0]["id"]
    patch_file = tmp_path / "patch.json"
    patch_file.write_text(
        json.dumps(
            {
                "author": {"kind": "human", "name": "tester"},
                "reason": "fix text",
                "operations": [
                    {
                        "op": "replace_text",
                        "target": f"{page_id}/b1",
                        "before": document["pages"][0]["blocks"][0]["text"],
                        "after": "corrected",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    result = runner.invoke(app, ["patch", str(workdir), "--patch", str(patch_file)])
    assert result.exit_code == 0, result.output
    patch_id = load_log(workdir / "patches.jsonl").patches[0].id
    result = runner.invoke(app, ["patch", str(workdir), "--apply", patch_id])
    assert result.exit_code == 0, result.output
    saved = json.loads((workdir / "document.json").read_text())
    assert saved["pages"][0]["blocks"][0]["text"] == "corrected"
    result = runner.invoke(app, ["patch", str(workdir), "--list"])
    assert patch_id in result.output


def test_cli_review_accept_and_approve(sample_pdf: Path, tmp_path: Path) -> None:
    workdir = _pdf_workdir(sample_pdf)
    document = json.loads((workdir / "document.json").read_text())
    page_id = document["pages"][0]["id"]
    patch_file = tmp_path / "patch.json"
    patch_file.write_text(
        json.dumps(
            {
                "author": {"kind": "model", "name": "vlm"},
                "operations": [
                    {
                        "op": "replace_text",
                        "target": f"{page_id}/b1",
                        "before": document["pages"][0]["blocks"][0]["text"],
                        "after": "model fix",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert (
        runner.invoke(
            app, ["patch", str(workdir), "--patch", str(patch_file)]
        ).exit_code
        == 0
    )
    patch_id = load_log(workdir / "patches.jsonl").patches[0].id
    refused = runner.invoke(app, ["patch", str(workdir), "--apply", patch_id])
    assert refused.exit_code == 1
    assert (
        runner.invoke(app, ["review", str(workdir), "--accept", patch_id]).exit_code
        == 0
    )
    applied = runner.invoke(app, ["patch", str(workdir), "--apply", patch_id])
    assert applied.exit_code == 0, applied.output
    approved = runner.invoke(app, ["review", str(workdir), "--approve"])
    assert approved.exit_code == 0, approved.output
    saved = json.loads((workdir / "document.json").read_text())
    assert saved["state"] == "approved"
    reopened = runner.invoke(app, ["review", str(workdir), "--reopen"])
    assert reopened.exit_code == 0
    saved = json.loads((workdir / "document.json").read_text())
    assert saved["state"] == "corrected"
