"""Focused PR 6 tests for unified confirmation dispatch, roll-forward extraction, and path confinement."""

from __future__ import annotations

import ast
import hashlib
import os
from pathlib import Path
from typing import Any

import anyio
import pytest
from docx import Document
from helpers import make_standard_pdf
from mcp import types

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    RubricRow,
    WordBand,
)
from essay_writer.engine.compiler import compile_deliverables
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.fsm import skip_micro_writing_sheet
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.engine.roll_forward import (
    execute_roll_forward_payload,
    resolve_roll_forward_parent,
    resolve_roll_forward_source_docx,
)
from essay_writer.mcp.confirm_mw import (
    load_roll_forward_action,
)
from essay_writer.mcp.server_vnext import (
    dispatch_writer_tool,
    dispatch_writer_tool_async,
)
from essay_writer.mcp.transactions import resolve_staged_tx
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import (
    OS_ROOT_SYMLINK_NAMES,
    archived_path,
    has_symlink_ancestor,
    is_archived,
    resolve_upload_source_path,
    sequence_dir,
    unassigned_dir,
    work_dir,
    workspace_root,
)

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "src" / "essay_writer"


def _setup_ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    monkeypatch.setenv("HOME", str(home))
    return ws, home


class _FakeElicitSession:
    def __init__(
        self,
        *,
        response: types.ElicitResult | dict[str, Any] | None = None,
        on_elicit: Any = None,
    ) -> None:
        self.response = response
        self.on_elicit = on_elicit
        self.calls: list[dict[str, Any]] = []

    async def elicit_form(
        self,
        *,
        message: str,
        requested_schema: dict[str, Any],
        related_request_id: Any = None,
    ) -> types.ElicitResult | dict[str, Any]:
        self.calls.append(
            {
                "message": message,
                "requested_schema": requested_schema,
                "related_request_id": related_request_id,
            }
        )
        if callable(self.on_elicit):
            self.on_elicit()
        assert self.response is not None
        return self.response


def _seed_sequence(
    module: str,
    number: int = 1,
    *,
    compile_and_archive: bool = False,
) -> tuple[str, Path, SequenceStore, Path | None]:
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    folder.mkdir(parents=True, exist_ok=True)
    pdf_path = folder / "sources" / "smith-2023.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing",
                    "Peak traffic fell 18 percent in the inner charging zone.",
                ],
                ["13", "Bus lane travel times improved across central corridors."],
            ]
        )
    )
    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does congestion pricing cut peak urban traffic fairly?",
        word_band=WordBand(min_words=5, max_words=2000, target_words=1000),
        cover_spec=CoverSpec(
            required_fields=("Module",),
            field_values=(("Module", module),),
        ),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=100.0,
                top_band_description="Uses verified sources accurately.",
            ),
        ),
        gather_floor=1,
    )
    store.save_contract(contract, actor="student")
    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                    journal="Transport Policy",
                    volume="128",
                    pages="12-13",
                    printed_pages=("12", "13"),
                    key_findings=("Peak traffic fell 18 percent in the inner charging zone.",),
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")
    graph = ClaimGraph(
        thesis_or_purpose="Congestion pricing cuts peak traffic when paired with transit.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-intro",
                claim_text="Inner-zone peak traffic fell after pricing took effect.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    compiled_docx: Path | None = None
    if compile_and_archive:
        store.approve_plan(actor="student")
        skip_micro_writing_sheet(store, actor="student")
        res_commit = dispatch_writer_tool(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq_id,
                "section_id": "sec-intro",
                "heading": "Introduction",
                "title": "Urban Congestion Pricing Analysis",
                "body_markdown": (
                    "Peak urban traffic fell substantially after charging started [@S1, p. 12]."
                ),
            },
        )
        assert res_commit.is_error is False
        ctx = inspect_for_review(seq_id)
        verdict = build_review_verdict(ctx, passed=True)
        record_review_verdict(seq_id, verdict)
        store.approve_draft_for_compile(ctx.manuscript.ir_sha256, actor="student")
        compiled = compile_deliverables(seq_id, store=store)
        compiled_docx = compiled.docx_path
    return seq_id, folder, store, compiled_docx


def _write_minimal_docx(path: Path, body_text: str = "Edited draft paragraph.") -> Path:
    doc = Document()
    doc.add_heading("Introduction", level=1)
    doc.add_paragraph(body_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


# ---------------------------------------------------------------------------
# 1. Architectural decoupling assertions
# ---------------------------------------------------------------------------


def test_tool_draft_and_common_decoupling_invariants() -> None:
    """tool_draft drops cross-tool executor deps; mcp/common drops docx_primitives and roll-forward execution."""
    draft_tree = ast.parse((PACKAGE / "mcp" / "tool_draft.py").read_text(encoding="utf-8"))
    draft_imports: set[str] = set()
    for node in ast.walk(draft_tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            draft_imports.add(node.module)
            for alias in node.names:
                draft_imports.add(f"{node.module}.{alias.name}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                draft_imports.add(alias.name)

    assert "essay_writer.diagnostics.pack_backup" not in draft_imports
    assert "essay_writer.engine.compiler" not in draft_imports
    assert "essay_writer.workspace.vnext_projects" not in draft_imports
    assert "essay_writer.workspace.vnext_projects.vnext_project_delete" not in draft_imports

    common_tree = ast.parse((PACKAGE / "mcp" / "common.py").read_text(encoding="utf-8"))
    common_imports: set[str] = set()
    common_defs: set[str] = set()
    for node in ast.walk(common_tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            common_imports.add(node.module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                common_imports.add(alias.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            common_defs.add(node.name)

    assert "essay_writer.word.docx_primitives" not in common_imports
    assert "resolve_roll_forward_source_docx" not in common_defs
    assert "resolve_roll_forward_parent" not in common_defs
    assert "execute_roll_forward_payload" not in common_defs

    server_tree = ast.parse((PACKAGE / "mcp" / "server_vnext.py").read_text(encoding="utf-8"))
    for node in ast.walk(server_tree):
        if isinstance(node, ast.ImportFrom) and node.module == "essay_writer.mcp.tool_draft":
            imported_names = {alias.name for alias in node.names}
            assert "execute_confirmed_payload" not in imported_names


# ---------------------------------------------------------------------------
# 2. Form Elicitation vs Chat Fallback parity (pending_tx + roll_forward)
# ---------------------------------------------------------------------------


def test_pending_tx_elicitation_and_chat_fallback_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Confirm, discard, stale base_ir_sha256, and missing tx behave identically on both paths."""
    _setup_ws(tmp_path, monkeypatch)
    caps = {"elicitation": {"form": {}}}

    # 2a. Confirm & discard parity for approve_plan
    seq_elicit, _f1, store_elicit, _ = _seed_sequence("PR6001", 1)
    seq_chat, _f2, store_chat, _ = _seed_sequence("PR6002", 1)

    async def _run_discard_and_confirm() -> None:
        # Discard via elicitation vs chat fallback
        res_el_disc = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_elicit},
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(
                    action="accept",
                    content={"decision": "discard", "note": "Need one more source"},
                )
            ),
        )
        res_ch_stage = dispatch_writer_tool(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_chat, "stage_preview": True},
        )
        assert res_ch_stage.is_error is False and res_ch_stage.structured_content is not None
        tx_chat_disc = res_ch_stage.structured_content["data"]["tx_id"]
        res_ch_disc = dispatch_writer_tool(
            "essay_draft",
            {
                "action": "discard_action",
                "essay_id": seq_chat,
                "tx_id": tx_chat_disc,
                "note": "Need one more source",
            },
        )
        assert res_el_disc.is_error is False and res_ch_disc.is_error is False
        assert res_el_disc.structured_content is not None
        assert res_ch_disc.structured_content is not None
        assert (
            res_el_disc.structured_content["data"]["resolution"]["status"]
            == res_ch_disc.structured_content["data"]["resolution"]["status"]
            == "discarded"
        )
        assert (
            res_el_disc.structured_content["data"]["plan_approved"]
            == res_ch_disc.structured_content["data"]["plan_approved"]
            is False
        )
        assert (
            res_el_disc.structured_content["data"]["student_note"]
            == res_ch_disc.structured_content["data"]["student_note"]
            == "Need one more source"
        )
        assert store_elicit.is_plan_approved() is False
        assert store_chat.is_plan_approved() is False
        assert store_elicit.list_pending_tx() == []
        assert store_chat.list_pending_tx() == []

        # Confirm via elicitation vs chat fallback
        res_el_ok = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_elicit},
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(action="accept", content={"decision": "confirm"})
            ),
        )
        res_ch_stage2 = dispatch_writer_tool(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_chat, "stage_preview": True},
        )
        assert res_ch_stage2.is_error is False and res_ch_stage2.structured_content is not None
        tx_chat_ok = res_ch_stage2.structured_content["data"]["tx_id"]
        res_ch_ok = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": seq_chat, "tx_id": tx_chat_ok},
        )
        assert res_el_ok.is_error is False and res_ch_ok.is_error is False
        assert res_el_ok.structured_content is not None and res_ch_ok.structured_content is not None
        assert (
            res_el_ok.structured_content["phase"]
            == res_ch_ok.structured_content["phase"]
            == "MICRO_SHEET_AND_DRAFTING"
        )
        assert (
            res_el_ok.structured_content["data"]["resolution"]["status"]
            == res_ch_ok.structured_content["data"]["resolution"]["status"]
            == "confirmed"
        )
        assert (
            res_el_ok.structured_content["data"]["plan_approved"]
            == res_ch_ok.structured_content["data"]["plan_approved"]
            is True
        )
        assert store_elicit.is_plan_approved() is True
        assert store_chat.is_plan_approved() is True

        # Edit/note parity on writing_sheet_skip: note becomes the persisted skip reason on BOTH paths
        res_el_ws = await dispatch_writer_tool_async(
            "essay_draft",
            {"action": "writing_sheet_skip", "essay_id": seq_elicit},
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(
                    action="accept",
                    content={"decision": "confirm", "note": "Keep tone concise"},
                )
            ),
        )
        res_ch_ws_stage = dispatch_writer_tool(
            "essay_draft",
            {"action": "writing_sheet_skip", "essay_id": seq_chat, "stage_preview": True},
        )
        assert res_ch_ws_stage.structured_content is not None
        tx_ch_ws = res_ch_ws_stage.structured_content["data"]["tx_id"]
        res_ch_ws = dispatch_writer_tool(
            "essay_draft",
            {
                "action": "confirm_action",
                "essay_id": seq_chat,
                "tx_id": tx_ch_ws,
                "note": "Keep tone concise",
            },
        )
        assert res_el_ws.is_error is False and res_ch_ws.is_error is False
        assert res_el_ws.structured_content is not None and res_ch_ws.structured_content is not None
        assert (
            res_el_ws.structured_content["data"]["writing_sheet_status"]
            == res_ch_ws.structured_content["data"]["writing_sheet_status"]
            == "skipped"
        )
        assert (
            res_el_ws.structured_content["data"]["student_note"]
            == res_ch_ws.structured_content["data"]["student_note"]
            == "Keep tone concise"
        )
        assert any(
            ev["event_type"] == "writing_sheet_skipped" and "Keep tone concise" in ev["summary"]
            for ev in store_elicit.list_provenance()
        )
        assert any(
            ev["event_type"] == "writing_sheet_skipped" and "Keep tone concise" in ev["summary"]
            for ev in store_chat.list_provenance()
        )

    anyio.run(_run_discard_and_confirm)

    # 2b. Stale base_ir_sha256 parity (commit_section modified between stage and confirm)

    async def _run_stale_and_missing() -> None:
        def _mutate_elicit_ir() -> None:
            dispatch_writer_tool(
                "essay_draft",
                {
                    "action": "commit_section",
                    "essay_id": seq_elicit,
                    "section_id": "sec-intro",
                    "heading": "Introduction",
                    "body_markdown": "Concurrent edit landed before popup confirmation [@S1, p. 12].",
                },
            )

        res_el_stale = await dispatch_writer_tool_async(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq_elicit,
                "section_id": "sec-intro",
                "heading": "Introduction",
                "body_markdown": "Stale popup draft [@S1, p. 12].",
                "stage_preview": True,
            },
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(action="accept", content={"decision": "confirm"}),
                on_elicit=_mutate_elicit_ir,
            ),
        )

        res_ch_stage = dispatch_writer_tool(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq_chat,
                "section_id": "sec-intro",
                "heading": "Introduction",
                "body_markdown": "Stale chat draft [@S1, p. 12].",
                "stage_preview": True,
            },
        )
        assert res_ch_stage.structured_content is not None
        tx_ch_stale = res_ch_stage.structured_content["data"]["tx_id"]
        dispatch_writer_tool(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq_chat,
                "section_id": "sec-intro",
                "heading": "Introduction",
                "body_markdown": "Concurrent edit landed before chat confirmation [@S1, p. 12].",
            },
        )
        res_ch_stale = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": seq_chat, "tx_id": tx_ch_stale},
        )

        assert res_el_stale.is_error is True and res_ch_stale.is_error is True
        assert res_el_stale.structured_content is not None
        assert res_ch_stale.structured_content is not None
        assert (
            res_el_stale.structured_content["error_code"]
            == res_ch_stale.structured_content["error_code"]
            == "tx-stale"
        )

        # Missing / expired tx parity via unified resolve_staged_tx and chat fallback
        res_el_missing = resolve_staged_tx(
            tool="essay_draft",
            action="commit_section",
            essay_id=seq_elicit,
            tx_id="tx-deadbeef00000000",
            decision="confirm",
            args={},
            tx_kind="pending_tx",
            elicitation_resolved=True,
        )
        res_ch_missing = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": seq_chat, "tx_id": "tx-deadbeef00000000"},
        )
        assert res_el_missing.is_error is True and res_ch_missing.is_error is True
        assert res_el_missing.structured_content is not None
        assert res_ch_missing.structured_content is not None
        assert (
            res_el_missing.structured_content["error_code"]
            == res_ch_missing.structured_content["error_code"]
            == "tx-missing"
        )

    anyio.run(_run_stale_and_missing)


def test_roll_forward_elicitation_and_chat_fallback_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Confirm, discard, invalid Stage 5 override (+ tx cleanup), stale IR, and missing tx match identically."""
    _setup_ws(tmp_path, monkeypatch)
    caps = {"elicitation": {"form": {}}}
    v1_el, _f1, _s1, _ = _seed_sequence("PR6010", 1, compile_and_archive=True)
    v1_ch, _f2, _s2, _ = _seed_sequence("PR6011", 1, compile_and_archive=True)

    async def _run() -> None:
        # 1. Stage 5 refusal + tx cleanup parity
        res_el_s5 = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "clone", "module": "PR6010", "parent": v1_el},
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(
                    action="accept",
                    content={"decision": "confirm", "other_stage": "5"},
                )
            ),
        )
        res_ch_stage_s5 = dispatch_writer_tool(
            "essay_project",
            {"action": "clone", "module": "PR6011", "parent": v1_ch, "stage_preview": True},
        )
        assert res_ch_stage_s5.structured_content is not None
        tx_ch_s5 = res_ch_stage_s5.structured_content["data"]["tx_id"]
        res_ch_s5_alias = dispatch_writer_tool(
            "essay_draft",
            {
                "action": "confirm_action",
                "essay_id": v1_ch,
                "tx_id": tx_ch_s5,
                "other_stage": "5",
            },
        )
        assert res_ch_s5_alias.is_error is True
        assert res_ch_s5_alias.structured_content is not None
        assert res_ch_s5_alias.structured_content["error_code"] == "invalid-input"
        res_ch_s5 = dispatch_writer_tool(
            "essay_draft",
            {
                "action": "confirm_action",
                "essay_id": v1_ch,
                "tx_id": tx_ch_s5,
                "start_stage": "5",
            },
        )
        assert res_el_s5.is_error is True and res_ch_s5.is_error is True
        assert res_el_s5.structured_content is not None and res_ch_s5.structured_content is not None
        assert (
            res_el_s5.structured_content["error_code"]
            == res_ch_s5.structured_content["error_code"]
            == "invalid-roll-forward-stage"
        )
        assert load_roll_forward_action(tx_ch_s5) is None
        assert not (workspace_root() / ".pending-rollforward").exists() or not any(
            (workspace_root() / ".pending-rollforward").iterdir()
        )
        assert not sequence_dir("PR6010", 2).exists()
        assert not sequence_dir("PR6011", 2).exists()

        # 2. Discard parity
        res_el_disc = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "clone", "module": "PR6010", "parent": v1_el},
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(action="accept", content={"decision": "discard"})
            ),
        )
        res_ch_stage_d = dispatch_writer_tool(
            "essay_project",
            {"action": "clone", "module": "PR6011", "parent": v1_ch, "stage_preview": True},
        )
        assert res_ch_stage_d.structured_content is not None
        tx_ch_d = res_ch_stage_d.structured_content["data"]["tx_id"]
        res_ch_disc = dispatch_writer_tool(
            "essay_draft",
            {"action": "discard_action", "essay_id": v1_ch, "tx_id": tx_ch_d},
        )
        assert res_el_disc.is_error is False and res_ch_disc.is_error is False
        assert res_el_disc.structured_content is not None
        assert res_ch_disc.structured_content is not None
        assert (
            res_el_disc.structured_content["data"]["cancelled"]
            == res_ch_disc.structured_content["data"]["cancelled"]
            is True
        )
        assert load_roll_forward_action(tx_ch_d) is None

        # 3. Confirm with stage override ("2") parity
        res_el_ok = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "clone", "module": "PR6010", "parent": v1_el},
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(
                    action="accept",
                    content={"decision": "confirm", "other_stage": "2"},
                )
            ),
        )
        res_ch_stage_ok = dispatch_writer_tool(
            "essay_project",
            {"action": "clone", "module": "PR6011", "parent": v1_ch, "stage_preview": True},
        )
        assert res_ch_stage_ok.structured_content is not None
        tx_ch_ok = res_ch_stage_ok.structured_content["data"]["tx_id"]
        res_ch_ok = dispatch_writer_tool(
            "essay_draft",
            {
                "action": "confirm_action",
                "essay_id": v1_ch,
                "tx_id": tx_ch_ok,
                "start_stage": "2",
            },
        )
        assert res_el_ok.is_error is False and res_ch_ok.is_error is False
        assert res_el_ok.structured_content is not None and res_ch_ok.structured_content is not None
        assert (
            res_el_ok.structured_content["phase"]
            == res_ch_ok.structured_content["phase"]
            == "EVIDENCE_GRAPH"
        )
        assert res_el_ok.structured_content["essay_id"] == "PR6010-2"
        assert res_ch_ok.structured_content["essay_id"] == "PR6011-2"
        assert (
            res_el_ok.structured_content["data"]["roll_forward"]["target_stage"]
            == res_ch_ok.structured_content["data"]["roll_forward"]["target_stage"]
            == 2
        )

        # 4. Stale base_ir_sha256 parity on unarchived parent version
        u_el, _uf1, u_store_el, _ = _seed_sequence("PR6012", 1, compile_and_archive=False)
        u_ch, _uf2, u_store_ch, _ = _seed_sequence("PR6013", 1, compile_and_archive=False)
        u_store_el.approve_plan(actor="student")
        skip_micro_writing_sheet(u_store_el, actor="student")
        u_store_ch.approve_plan(actor="student")
        skip_micro_writing_sheet(u_store_ch, actor="student")

        def _edit_u_el() -> None:
            dispatch_writer_tool(
                "essay_draft",
                {
                    "action": "commit_section",
                    "essay_id": u_el,
                    "section_id": "sec-intro",
                    "heading": "Introduction",
                    "body_markdown": "Draft edited while roll-forward popup open [@S1, p. 12].",
                },
            )

        res_el_rf_stale = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "clone", "module": "PR6012", "parent": u_el},
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(action="accept", content={"decision": "confirm"}),
                on_elicit=_edit_u_el,
            ),
        )
        res_ch_rf_stage = dispatch_writer_tool(
            "essay_project",
            {"action": "clone", "module": "PR6013", "parent": u_ch, "stage_preview": True},
        )
        assert res_ch_rf_stage.structured_content is not None
        tx_ch_rf_stale = res_ch_rf_stage.structured_content["data"]["tx_id"]
        dispatch_writer_tool(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": u_ch,
                "section_id": "sec-intro",
                "heading": "Introduction",
                "body_markdown": "Draft edited before chat roll-forward confirm [@S1, p. 12].",
            },
        )
        res_ch_rf_stale = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": u_ch, "tx_id": tx_ch_rf_stale},
        )
        assert res_el_rf_stale.is_error is True and res_ch_rf_stale.is_error is True
        assert res_el_rf_stale.structured_content is not None
        assert res_ch_rf_stale.structured_content is not None
        assert (
            res_el_rf_stale.structured_content["error_code"]
            == res_ch_rf_stale.structured_content["error_code"]
            == "tx-stale"
        )
        assert load_roll_forward_action(tx_ch_rf_stale) is None

        # 5. Missing roll-forward tx parity
        res_rf_missing = resolve_staged_tx(
            tool="essay_project",
            action="clone",
            essay_id=v1_el,
            tx_id="tx-0123456789abcdef",
            decision="confirm",
            args={},
            tx_kind="roll_forward",
            elicitation_resolved=True,
        )
        assert res_rf_missing.is_error is True
        assert res_rf_missing.structured_content is not None
        assert res_rf_missing.structured_content["error_code"] == "tx-missing"

    anyio.run(_run)


# ---------------------------------------------------------------------------
# 3. Unified path confinement, symlinks, OS-root allowance & rollback guards
# ---------------------------------------------------------------------------


def test_shared_symlink_and_upload_confinement_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Relative symlinks, multi-hop symlinks, '..' traversal, and out-of-workspace escapes are blocked identically."""
    ws, home = _setup_ws(tmp_path, monkeypatch)
    seq_id, _folder, _store, _ = _seed_sequence("PR6020", 1)

    loose = unassigned_dir()
    loose.mkdir(parents=True, exist_ok=True)
    outside_dir = tmp_path / "outside-secrets"
    outside_dir.mkdir(parents=True, exist_ok=True)
    outside_docx = _write_minimal_docx(outside_dir / "escape.docx")

    # Relative symlink inside loose/ pointing outside workspace
    rel_link = loose / "rel-link.docx"
    rel_link.symlink_to(Path("..") / ".." / "outside-secrets" / "escape.docx")

    # Multi-hop symlink chain (hop1 -> hop2 -> outside)
    hop2 = loose / "hop2.docx"
    hop2.symlink_to(outside_docx)
    hop1 = loose / "hop1.docx"
    hop1.symlink_to(hop2)

    # Multi-hop directory symlink chain (dir_hop1 -> dir_hop2 -> outside_dir)
    dir_hop2 = ws / "dir-hop2"
    dir_hop2.symlink_to(outside_dir)
    dir_hop1 = ws / "dir-hop1"
    dir_hop1.symlink_to(dir_hop2)

    # Relative user-controlled directory named "var" MUST NOT be exempted as a macOS OS root symlink!
    monkeypatch.chdir(tmp_path)
    fake_rel_var = tmp_path / "var"
    fake_rel_var.symlink_to(outside_dir)
    assert "var" in OS_ROOT_SYMLINK_NAMES
    assert has_symlink_ancestor(Path("var/escape.docx")) is True
    assert has_symlink_ancestor(fake_rel_var / "escape.docx") is True

    # Real macOS OS root symlink (/var or /tmp) IS exempted when no user symlink exists underneath
    regular_file = ws / "ok.docx"
    _write_minimal_docx(regular_file)
    assert has_symlink_ancestor(regular_file) is False
    if Path("/tmp").is_symlink():
        assert has_symlink_ancestor(Path("/tmp")) is False
    if Path("/var").is_symlink() and str(regular_file.resolve()).startswith("/private/var/"):
        var_alias = Path("/var") / regular_file.resolve().relative_to("/private/var")
        assert has_symlink_ancestor(var_alias) is False
        assert (
            resolve_upload_source_path(
                source_path=str(var_alias),
                active_essay_id=seq_id,
                active_module="PR6020",
            )
            == var_alias
        )
        # User-controlled symlink underneath /var/... is still rejected!
        var_link = ws / "user-link.docx"
        var_link.symlink_to(regular_file)
        var_link_alias = (
            Path("/var") / var_link.parent.resolve().relative_to("/private/var") / var_link.name
        )
        assert has_symlink_ancestor(var_link_alias) is True

    # Missing file and byte-limit enforcement identically across both paths
    with pytest.raises(FileNotFoundError):
        resolve_upload_source_path(
            source_path="does-not-exist.docx",
            active_essay_id=seq_id,
            active_module="PR6020",
        )
    with pytest.raises(FileNotFoundError):
        resolve_roll_forward_source_docx(
            {"source_path": "does-not-exist.docx"},
            require_file=True,
            active_module="PR6020",
            parent_id=seq_id,
        )

    big_docx = loose / "oversized.docx"
    with big_docx.open("wb") as handle:
        handle.truncate(51 * 1024 * 1024)
    with pytest.raises(ValueError, match="too large"):
        resolve_upload_source_path(
            source_path="oversized.docx",
            active_essay_id=seq_id,
            active_module="PR6020",
        )
    with pytest.raises(ValueError, match="too large"):
        resolve_roll_forward_source_docx(
            {"source_path": "oversized.docx"},
            require_file=True,
            active_module="PR6020",
            parent_id=seq_id,
        )

    # Unreadable file refused on read in both intake upload and roll-forward
    if os.name == "posix" and os.geteuid() != 0:
        unreadable = _write_minimal_docx(loose / "unreadable.docx")
        unreadable.chmod(0o000)
        try:
            res_unreadable_up = dispatch_writer_tool(
                "essay_intake",
                {
                    "action": "upload_file",
                    "essay_id": seq_id,
                    "source_path": "unreadable.docx",
                    "name": "copy.docx",
                },
            )
            assert res_unreadable_up.is_error is True
            assert res_unreadable_up.structured_content is not None
            assert res_unreadable_up.structured_content["error_code"] == "io-error"

            res_unreadable_rf = dispatch_writer_tool(
                "essay_intake",
                {
                    "action": "upload_file",
                    "essay_id": seq_id,
                    "source_path": "unreadable.docx",
                    "rollForward": True,
                },
            )
            assert res_unreadable_rf.is_error is True
            assert res_unreadable_rf.structured_content is not None
            assert res_unreadable_rf.structured_content["error_code"] == "io-error"
        finally:
            unreadable.chmod(0o644)

    # Hidden/secret out-of-workspace file
    hidden_docx = _write_minimal_docx(home / ".ssh" / "key.docx")

    bad_vectors = [
        "rel-link.docx",
        "hop1.docx",
        "dir-hop1/escape.docx",
        "../outside-secrets/escape.docx",
        "..\\outside-secrets\\escape.docx",
        str(dir_hop1 / "escape.docx"),
        str(hidden_docx),
        str(tmp_path / "ws" / ".." / "outside-secrets" / "escape.docx"),
    ]
    for bad in bad_vectors:
        with pytest.raises((ValueError, OSError)):
            resolve_upload_source_path(
                source_path=bad,
                active_essay_id=seq_id,
                active_module="PR6020",
            )
        with pytest.raises((ValueError, OSError)):
            resolve_roll_forward_source_docx(
                {"source_path": bad},
                require_file=True,
                active_module="PR6020",
                parent_id=seq_id,
            )
        res_up = dispatch_writer_tool(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": seq_id,
                "source_path": bad,
                "name": "blocked.docx",
            },
        )
        assert res_up.is_error is True, f"upload_file should have refused {bad!r}"
        assert not (work_dir(seq_id) / "blocked.docx").exists()

    # Happy path: regular file inside loose/ resolves identically in both paths
    legit_docx = _write_minimal_docx(loose / "legit-edits.docx")
    resolved_u = resolve_upload_source_path(
        source_path="legit-edits.docx",
        active_essay_id=seq_id,
        active_module="PR6020",
    )
    resolved_rf = resolve_roll_forward_source_docx(
        {"source_path": "legit-edits.docx"},
        require_file=True,
        active_module="PR6020",
        parent_id=seq_id,
    )
    assert resolved_u == resolved_rf == legit_docx.resolve()


def test_execute_roll_forward_payload_rolls_back_archived_marker_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When reopening an archived module fails mid-roll-forward, archived.json is restored byte-for-byte."""
    _setup_ws(tmp_path, monkeypatch)
    v1_id, _v1_folder, _store, _ = _seed_sequence("PR6030", 1, compile_and_archive=True)

    res_arch = dispatch_writer_tool("essay_project", {"action": "archive", "module": "PR6030"})
    assert res_arch.is_error is False
    marker = archived_path("PR6030")
    assert is_archived("PR6030") is True
    marker_bytes_before = marker.read_bytes()

    # Point edited_docx_path at a corrupt/non-zip .docx whose SHA matches so failure occurs inside roll_forward_sequence
    corrupt_docx = tmp_path / "corrupt.docx"
    corrupt_bytes = b"not-a-valid-zip-docx"
    corrupt_docx.write_bytes(corrupt_bytes)
    corrupt_sha = hashlib.sha256(corrupt_bytes).hexdigest()

    mod, parent_num, parent_id, child_num, child_id = resolve_roll_forward_parent(
        {"module": "PR6030", "parent": v1_id},
        require_module=True,
    )
    assert (mod, parent_num, parent_id, child_num, child_id) == (
        "PR6030",
        1,
        "PR6030-1",
        2,
        "PR6030-2",
    )

    with pytest.raises((ValueError, OSError)):
        execute_roll_forward_payload(
            {
                "kind": "reopen_module_roll_forward",
                "module": mod,
                "parent_id": parent_id,
                "target_stage": 4,
                "edited_docx_path": str(corrupt_docx),
                "edited_docx_sha256": corrupt_sha,
            }
        )

    assert is_archived("PR6030") is True
    assert marker.read_bytes() == marker_bytes_before
    assert not sequence_dir("PR6030", 2).exists()

    # Tampered .docx (SHA-256 mismatch after preview) is refused before unarchiving
    with pytest.raises(ValueError, match="changed after this preview"):
        execute_roll_forward_payload(
            {
                "kind": "reopen_module_roll_forward",
                "module": mod,
                "parent_id": parent_id,
                "target_stage": 4,
                "edited_docx_path": str(corrupt_docx),
                "edited_docx_sha256": "0" * 64,
            }
        )
    assert is_archived("PR6030") is True
    assert marker.read_bytes() == marker_bytes_before


# ---------------------------------------------------------------------------
# 4. Security regressions: elicitation smuggling & backslash symlinks
# ---------------------------------------------------------------------------


def test_elicitation_ignores_smuggled_other_stage_and_note_in_initial_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When Form Elicitation resolves with blank fields, unseen raw_args must never override confirmed defaults."""
    _setup_ws(tmp_path, monkeypatch)
    caps = {"elicitation": {"form": {}}}
    v1_id, _v1_folder, _v1_store, _ = _seed_sequence("PR6040", 1, compile_and_archive=True)

    async def _run() -> None:
        res_s1 = await dispatch_writer_tool_async(
            "essay_project",
            {
                "action": "clone",
                "module": "PR6040",
                "parent": v1_id,
                "other_stage": "1",
            },
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(action="accept", content={"decision": "confirm"})
            ),
        )
        assert res_s1.is_error is True
        assert res_s1.structured_content is not None
        assert res_s1.structured_content["error_code"] == "invalid-input"

        res_s5 = await dispatch_writer_tool_async(
            "essay_project",
            {
                "action": "clone",
                "module": "PR6040",
                "parent": v1_id,
                "other_stage": "5",
            },
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(action="accept", content={"decision": "confirm"})
            ),
        )
        assert res_s5.is_error is True
        assert res_s5.structured_content is not None
        assert res_s5.structured_content["error_code"] == "invalid-input"

        res_default = await dispatch_writer_tool_async(
            "essay_project",
            {
                "action": "clone",
                "module": "PR6040",
                "parent": v1_id,
            },
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(action="accept", content={"decision": "confirm"})
            ),
        )
        assert res_default.is_error is False
        assert res_default.structured_content is not None
        assert res_default.structured_content["essay_id"] == "PR6040-2"
        assert res_default.structured_content["phase"] == "VERIFY_AND_REVISE"
        assert res_default.structured_content["data"]["roll_forward"]["target_stage"] == 4
        assert "other_stage" not in res_default.structured_content["data"]

        seq_ws, _ws_folder, ws_store, _ = _seed_sequence("PR6041", 1, compile_and_archive=False)
        ws_store.approve_plan(actor="student")
        res_skip_smuggled = await dispatch_writer_tool_async(
            "essay_draft",
            {
                "action": "writing_sheet_skip",
                "essay_id": seq_ws,
                "note": "smuggled text",
            },
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(action="accept", content={"decision": "confirm"})
            ),
        )
        assert res_skip_smuggled.is_error is True
        assert res_skip_smuggled.structured_content is not None
        assert res_skip_smuggled.structured_content["error_code"] == "invalid-input"
        assert ws_store.get_writing_sheet_status() == "pending"
        assert all(
            "smuggled text" not in str(ev.get("summary") or "") for ev in ws_store.list_provenance()
        )

    anyio.run(_run)


def test_backslash_separators_cannot_bypass_intra_workspace_symlink_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Backslash-separated relative paths ('.\\\\alias.docx', 'dir_link\\\\real.docx') cannot bypass symlink checks."""
    ws, _home = _setup_ws(tmp_path, monkeypatch)
    seq_id, _folder, _store, _ = _seed_sequence("PR6042", 1)

    loose = unassigned_dir()
    loose.mkdir(parents=True, exist_ok=True)
    real_loose = _write_minimal_docx(loose / "real.docx")
    alias_loose = loose / "alias.docx"
    alias_loose.symlink_to(real_loose)

    real_dir = ws / "real-subdir"
    real_dir.mkdir(parents=True, exist_ok=True)
    _write_minimal_docx(real_dir / "real.docx")
    dir_link = ws / "dir_link"
    dir_link.symlink_to(real_dir)

    # 1. name=".\\alias.docx" (intra-workspace symlink in loose/) refused everywhere
    with pytest.raises((OSError, ValueError)):
        resolve_upload_source_path(
            name=".\\alias.docx",
            active_essay_id=seq_id,
            active_module="PR6042",
        )
    with pytest.raises((OSError, ValueError)):
        resolve_roll_forward_source_docx(
            {"name": ".\\alias.docx"},
            require_file=True,
            active_module="PR6042",
            parent_id=seq_id,
        )
    res_up_name = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": seq_id,
            "name": ".\\alias.docx",
        },
    )
    assert res_up_name.is_error is True

    # 2. source_path="dir_link\\real.docx" (intra-workspace directory symlink) refused everywhere
    with pytest.raises((OSError, ValueError)):
        resolve_upload_source_path(
            source_path="dir_link\\real.docx",
            active_essay_id=seq_id,
            active_module="PR6042",
        )
    with pytest.raises((OSError, ValueError)):
        resolve_roll_forward_source_docx(
            {"source_path": "dir_link\\real.docx"},
            require_file=True,
            active_module="PR6042",
            parent_id=seq_id,
        )
    res_up_dir = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": seq_id,
            "source_path": "dir_link\\real.docx",
            "name": "stolen.docx",
        },
    )
    assert res_up_dir.is_error is True
    assert not (work_dir(seq_id) / "stolen.docx").exists()


def test_whole_module_delete_elicitation_mrtr_and_chat_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whole-module essay_project(action='delete') works identically across 2025-11-25 Form Elicitation,
    2026-07-28 MRTR InputRequiredResult, and chat fallback confirm_action / discard_action."""
    import json

    import mcp_types._v2026_07_28 as v26
    from mcp.shared.memory import create_client_server_memory_streams
    from mcp.shared.message import SessionMessage
    from mcp.types import JSONRPCRequest, JSONRPCResponse

    from essay_writer.mcp.confirm_mw import load_module_delete_action
    from essay_writer.mcp.elicitation import MRTR_CONFIRM_INPUT_KEY
    from essay_writer.mcp.server_vnext import build_vnext_writer_server
    from essay_writer.workspace.paths import essay_dir

    _setup_ws(tmp_path, monkeypatch)
    caps = {"elicitation": {"form": {}}}
    meta_elicit = {
        types.PROTOCOL_VERSION_META_KEY: "2026-07-28",
        types.CLIENT_CAPABILITIES_META_KEY: caps,
    }

    # Seed separate modules for each confirmation path.
    _seed_sequence("PR6101", 1)
    _seed_sequence("PR6102", 1)
    _seed_sequence("PR6103", 1)
    _seed_sequence("PR6104", 1)
    _seed_sequence("PR6105", 1)
    _seed_sequence("PR6106", 1)

    async def _rpc_mrtr(req_params: dict[str, Any]) -> dict[str, Any]:
        srv = build_vnext_writer_server()
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            c_read, c_write = client_streams
            s_read, s_write = server_streams
            async with anyio.create_task_group() as tg:
                tg.start_soon(
                    srv.run,
                    s_read,
                    s_write,
                    srv.create_initialization_options(),
                )
                await c_write.send(
                    SessionMessage(
                        message=JSONRPCRequest(
                            jsonrpc="2.0",
                            id=1,
                            method="tools/call",
                            params=req_params,
                        )
                    )
                )
                reply = await c_read.receive()
                assert isinstance(reply, SessionMessage)
                root_msg = reply.message
                assert isinstance(root_msg, JSONRPCResponse), f"Unexpected: {root_msg}"
                tg.cancel_scope.cancel()
                return dict(root_msg.result)

    async def _run() -> None:
        # 1. 2025-11-25 Form Elicitation: decline keeps module untouched and cleans pending tx.
        res_el_decl = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "delete", "module": "PR6101"},
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(action="decline"),
            ),
        )
        assert res_el_decl.is_error is False
        assert res_el_decl.structured_content is not None
        assert res_el_decl.structured_content["data"]["cancelled"] is True
        assert essay_dir("PR6101").is_dir()
        assert not (workspace_root() / ".pending-module-delete").exists() or not any(
            (workspace_root() / ".pending-module-delete").iterdir()
        )

        # 2. 2025-11-25 Form Elicitation: accept+confirm deletes module and cleans pending tx.
        el_session_ok = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "confirm"}),
        )
        res_el_legacy_fp = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "delete", "module": "PR6102", "previewFingerprint": "ignored-legacy"},
            client_capabilities=caps,
            session=el_session_ok,
        )
        assert res_el_legacy_fp.is_error is True
        assert res_el_legacy_fp.structured_content is not None
        assert res_el_legacy_fp.structured_content["error_code"] == "invalid-input"
        assert essay_dir("PR6102").is_dir()
        assert len(el_session_ok.calls) == 0

        res_el_ok = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "delete", "module": "PR6102"},
            client_capabilities=caps,
            session=el_session_ok,
        )
        assert res_el_ok.is_error is False
        assert res_el_ok.structured_content is not None
        assert res_el_ok.structured_content["data"]["elicitation_resolved"] is True
        assert "previewFingerprint" not in json.dumps(res_el_ok.structured_content)
        assert not essay_dir("PR6102").exists()
        assert len(el_session_ok.calls) == 1
        assert "Delete Module" in el_session_ok.calls[0]["message"]

        # 3. 2026-07-28 MRTR: InputRequiredResult -> discard keeps module; confirm deletes module.
        rt1_disc = await _rpc_mrtr(
            {
                "_meta": meta_elicit,
                "name": "essay_project",
                "arguments": {"action": "delete", "module": "PR6103"},
            }
        )
        assert rt1_disc["resultType"] == "input_required"
        tx_mrtr_disc = rt1_disc["requestState"]
        assert isinstance(tx_mrtr_disc, str) and tx_mrtr_disc.startswith("tx-")
        elicit_req = rt1_disc["inputRequests"][MRTR_CONFIRM_INPUT_KEY]
        v26.ElicitRequestFormParams.model_validate(elicit_req["params"])
        decision_schema = elicit_req["params"]["requestedSchema"]["properties"]["decision"]
        v26.TitledSingleSelectEnumSchema.model_validate(decision_schema)
        assert "enum" not in decision_schema and "enumNames" not in decision_schema

        # Wrong-module MRTR resumption MUST refuse without deleting PR6103 or its pending tx.
        wrong_mod_mrtr = await _rpc_mrtr(
            {
                "_meta": meta_elicit,
                "name": "essay_project",
                "arguments": {"action": "delete", "module": "PR6104"},
                "requestState": tx_mrtr_disc,
                "inputResponses": {
                    MRTR_CONFIRM_INPUT_KEY: {"action": "accept", "content": {"decision": "confirm"}}
                },
            }
        )
        assert wrong_mod_mrtr["isError"] is True
        assert wrong_mod_mrtr["structuredContent"]["error_code"] == "tx-missing"
        assert essay_dir("PR6103").is_dir()
        assert essay_dir("PR6104").is_dir()
        assert load_module_delete_action(tx_mrtr_disc) is not None

        rt2_disc = await _rpc_mrtr(
            {
                "_meta": meta_elicit,
                "name": "essay_project",
                "arguments": {"action": "delete", "module": "PR6103"},
                "requestState": tx_mrtr_disc,
                "inputResponses": {
                    MRTR_CONFIRM_INPUT_KEY: {"action": "accept", "content": {"decision": "discard"}}
                },
            }
        )
        assert rt2_disc["isError"] is False
        assert rt2_disc["structuredContent"]["data"]["cancelled"] is True
        assert essay_dir("PR6103").is_dir()
        assert load_module_delete_action(tx_mrtr_disc) is None

        rt1_ok = await _rpc_mrtr(
            {
                "_meta": meta_elicit,
                "name": "essay_project",
                "arguments": {"action": "delete", "module": "PR6104"},
            }
        )
        assert rt1_ok["resultType"] == "input_required"
        tx_mrtr_ok = rt1_ok["requestState"]
        rt2_ok = await _rpc_mrtr(
            {
                "_meta": meta_elicit,
                "name": "essay_project",
                "arguments": {"action": "delete", "module": "PR6104"},
                "requestState": tx_mrtr_ok,
                "inputResponses": {
                    MRTR_CONFIRM_INPUT_KEY: {"action": "accept", "content": {"decision": "confirm"}}
                },
            }
        )
        assert rt2_ok["isError"] is False
        assert not essay_dir("PR6104").exists()
        assert load_module_delete_action(tx_mrtr_ok) is None

        for bad_delete_args in (
            {"action": "delete", "module": "PR6105", "confirm": True, "step": "save"},
            {
                "action": "delete",
                "module": "PR6105",
                "step": "save",
                "previewFingerprint": "forged-legacy-fp",
            },
        ):
            refused_del = dispatch_writer_tool("essay_project", bad_delete_args)
            assert refused_del.is_error is True
            assert refused_del.structured_content is not None
            assert refused_del.structured_content["error_code"] == "invalid-input"
            assert essay_dir("PR6105").is_dir()

        stage_disc = dispatch_writer_tool(
            "essay_project",
            {
                "action": "delete",
                "module": "PR6105",
                "step": "save",
            },
        )
        assert stage_disc.is_error is False
        assert stage_disc.structured_content is not None
        assert stage_disc.structured_content["essay_id"] == "PR6105"
        assert stage_disc.structured_content["data"]["staged"] is True
        assert "previewFingerprint" not in json.dumps(stage_disc.structured_content)
        tx_ch_disc = stage_disc.structured_content["data"]["tx_id"]
        assert essay_dir("PR6105").is_dir()

        # Confirming with the wrong essay_id refuses and preserves pending tx & module.
        wrong_ch = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": "PR6106", "tx_id": tx_ch_disc},
        )
        assert wrong_ch.is_error is True
        assert wrong_ch.structured_content is not None
        assert wrong_ch.structured_content["error_code"] == "tx-missing"
        assert essay_dir("PR6105").is_dir()
        assert essay_dir("PR6106").is_dir()
        assert not (essay_dir("PR6105") / "sequence.db").exists()
        assert not (essay_dir("PR6106") / "sequence.db").exists()
        assert load_module_delete_action(tx_ch_disc) is not None

        res_ch_disc = dispatch_writer_tool(
            "essay_draft",
            {"action": "discard_action", "essay_id": "PR6105", "tx_id": tx_ch_disc},
        )
        assert res_ch_disc.is_error is False
        assert res_ch_disc.structured_content is not None
        assert res_ch_disc.structured_content["data"]["cancelled"] is True
        assert essay_dir("PR6105").is_dir()
        assert not (essay_dir("PR6105") / "sequence.db").exists()
        assert load_module_delete_action(tx_ch_disc) is None

        # Chat fallback confirm deletes PR6106 without creating a bogus top-level sequence.db.
        stage_ok = dispatch_writer_tool(
            "essay_project",
            {"action": "delete", "module": "PR6106"},
        )
        assert stage_ok.is_error is False
        assert stage_ok.structured_content is not None
        tx_ch_ok = stage_ok.structured_content["data"]["tx_id"]
        res_ch_ok = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": "PR6106", "tx_id": tx_ch_ok},
        )
        assert res_ch_ok.is_error is False
        assert not essay_dir("PR6106").exists()
        assert load_module_delete_action(tx_ch_ok) is None

        # Replaying already-consumed tx_id returns tx-missing without creating any bogus folder.
        replay = dispatch_writer_tool(
            "essay_draft",
            {"action": "confirm_action", "essay_id": "PR6106", "tx_id": tx_ch_ok},
        )
        assert replay.is_error is True
        assert replay.structured_content is not None
        assert replay.structured_content["error_code"] == "tx-missing"
        assert not essay_dir("PR6106").exists()

    anyio.run(_run)


def test_whole_module_delete_security_and_refusal_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Archived-version refusal (before & after staging), stale module change, symlinked pending dir,
    and path traversal in module/tx_id all refuse safely with zero unintended deletions."""
    from essay_writer.mcp.confirm_mw import load_module_delete_action
    from essay_writer.workspace.paths import essay_dir

    ws, _home = _setup_ws(tmp_path, monkeypatch)

    # 1. Archived version inside module refuses BEFORE staging.
    _seed_sequence("PR6201", 1, compile_and_archive=True)
    res_arch_before = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "PR6201"},
    )
    assert res_arch_before.is_error is True
    assert res_arch_before.structured_content is not None
    assert res_arch_before.structured_content["error_code"] == "version-archived-readonly"
    assert essay_dir("PR6201").is_dir()

    # 2. Version archived BETWEEN preview and confirm refuses with version-archived-readonly
    #    and cleans up the pending tx without deleting the module!
    _v1_id, _f1, s1, _ = _seed_sequence("PR6202", 1)
    stage_arch = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "PR6202"},
    )
    assert stage_arch.is_error is False
    assert stage_arch.structured_content is not None
    tx_arch = stage_arch.structured_content["data"]["tx_id"]
    ms = s1.load_latest_manuscript()
    s1.mark_version_archived(ms.ir_sha256 if ms is not None else ("a" * 64), actor="student")
    res_arch_after = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": "PR6202", "tx_id": tx_arch},
    )
    assert res_arch_after.is_error is True
    assert res_arch_after.structured_content is not None
    assert res_arch_after.structured_content["error_code"] == "version-archived-readonly"
    assert essay_dir("PR6202").is_dir()
    assert load_module_delete_action(tx_arch) is None

    # 3. New version created BETWEEN preview and confirm invalidates pending tx as tx-stale.
    _seed_sequence("PR6203", 1)
    stage_stale = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "PR6203"},
    )
    assert stage_stale.is_error is False
    assert stage_stale.structured_content is not None
    tx_stale = stage_stale.structured_content["data"]["tx_id"]
    _seed_sequence("PR6203", 2)
    res_stale = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": "PR6203", "tx_id": tx_stale},
    )
    assert res_stale.is_error is True
    assert res_stale.structured_content is not None
    assert res_stale.structured_content["error_code"] == "tx-stale"
    assert essay_dir("PR6203").is_dir()
    assert load_module_delete_action(tx_stale) is None

    # 4. Path traversal in module or tx_id refuses safely without creating bogus dirs.
    for bad_mod in ("../PR6203", "PR6203/..", "PR6203\\sub", "PR6203-1"):
        res_bad = dispatch_writer_tool(
            "essay_project",
            {"action": "delete", "module": bad_mod},
        )
        assert res_bad.is_error is True, bad_mod
    res_bad_tx = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": "PR6203", "tx_id": "../../etc/passwd"},
    )
    assert res_bad_tx.is_error is True
    assert res_bad_tx.structured_content is not None
    assert res_bad_tx.structured_content["error_code"] == "tx-missing"

    # 5. Symlinked .pending-module-delete directory refuses with symlink-refused and writes nothing outside!
    outside = tmp_path / "outside-md-pending"
    outside.mkdir(parents=True, exist_ok=True)
    pending_dir = ws / ".pending-module-delete"
    pending_dir.symlink_to(outside)
    res_sym_stage = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "PR6203"},
    )
    assert res_sym_stage.is_error is True
    assert res_sym_stage.structured_content is not None
    assert res_sym_stage.structured_content["error_code"] == "symlink-refused"
    assert list(outside.iterdir()) == []
    res_sym_confirm = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": "PR6203", "tx_id": "tx-0123456789abcdef"},
    )
    assert res_sym_confirm.is_error is True
    assert res_sym_confirm.structured_content is not None
    assert res_sym_confirm.structured_content["error_code"] == "symlink-refused"
    assert essay_dir("PR6203").is_dir()


def test_whole_module_delete_rematch1_binding_legacy_and_atomic_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rematch 1 regressions: strict preview-to-delete binding (no auto_save bypass),
    complete snapshot (uploads, sequence.db bytes, local_files), ledger cleanup on discard/stale,
    and atomic claim under concurrent confirms."""
    import json
    import threading

    from essay_writer.mcp import server_vnext
    from essay_writer.mcp.confirm_mw import (
        load_module_delete_action,
        resolve_module_delete_action,
    )
    from essay_writer.mcp.tx_snapshots import module_delete_snapshot_sha256
    from essay_writer.workspace.paths import essay_dir, uploads_dir

    ws, _home = _setup_ws(tmp_path, monkeypatch)
    ledger_dir = ws / ".pending-delete"

    def _ledger_files() -> list[Path]:
        if not ledger_dir.is_dir():
            return []
        return sorted(p for p in ledger_dir.iterdir() if p.is_file())

    # 1. Adding a file under uploads/<module>/ after preview invalidates tx (tx-stale)
    #    and cleans up both .pending-module-delete and .pending-delete ledgers!
    _seed_sequence("PR6210", 1)
    st_up = dispatch_writer_tool("essay_project", {"action": "delete", "module": "PR6210"})
    assert st_up.is_error is False and st_up.structured_content is not None
    tx_up = st_up.structured_content["data"]["tx_id"]
    assert "internal_preview_fp" not in json.dumps(st_up.structured_content)
    assert "previewFingerprint" not in json.dumps(st_up.structured_content)
    pending_up = load_module_delete_action(tx_up)
    assert pending_up is not None
    fp_up = pending_up.payload.get("internal_preview_fp")
    assert isinstance(fp_up, str) and len(fp_up) == 32
    assert (ledger_dir / f"{fp_up}.json").is_file()

    up_file = uploads_dir("PR6210") / "new-source.pdf"
    up_file.parent.mkdir(parents=True, exist_ok=True)
    up_file.write_bytes(b"%PDF-1.4 new")

    res_up_stale = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": "PR6210", "tx_id": tx_up},
    )
    assert res_up_stale.is_error is True and res_up_stale.structured_content is not None
    assert res_up_stale.structured_content["error_code"] == "tx-stale"
    assert "internal_preview_fp" not in json.dumps(res_up_stale.structured_content)
    assert up_file.is_file()
    assert essay_dir("PR6210").is_dir()
    assert load_module_delete_action(tx_up) is None
    assert not (ledger_dir / f"{fp_up}.json").exists()

    # 2. Modifying sequence.db without changing ir_sha256 (when no manuscript exists)
    #    invalidates tx (tx-stale) and cleans up ledger!
    seq_no_ms = SequenceStore("PR6215-1")
    seq_no_ms.initialize()
    assert seq_no_ms.load_latest_manuscript() is None
    st_db = dispatch_writer_tool("essay_project", {"action": "delete", "module": "PR6215"})
    assert st_db.is_error is False and st_db.structured_content is not None
    tx_db = st_db.structured_content["data"]["tx_id"]
    pending_db = load_module_delete_action(tx_db)
    assert pending_db is not None
    fp_db = pending_db.payload.get("internal_preview_fp")
    assert isinstance(fp_db, str) and (ledger_dir / f"{fp_db}.json").is_file()

    seq_no_ms.set_meta("custom_note", "changed after preview")
    res_db_stale = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": "PR6215", "tx_id": tx_db},
    )
    assert res_db_stale.is_error is True and res_db_stale.structured_content is not None
    assert res_db_stale.structured_content["error_code"] == "tx-stale"
    assert essay_dir("PR6215").is_dir()
    assert load_module_delete_action(tx_db) is None
    assert not (ledger_dir / f"{fp_db}.json").exists()

    # 3. Confirm calls step="save" directly with the bound previewFingerprint (NO step="preview" re-run),
    #    and never leaks internal_preview_fp on the MCP wire!
    _seed_sequence("PR6212", 1)
    recorded_steps: list[tuple[str | None, str | None]] = []
    real_delete = server_vnext.essay_project_delete

    def _spy_delete(**kw: Any) -> dict[str, Any]:
        recorded_steps.append((kw.get("step"), kw.get("previewFingerprint")))
        return dict(real_delete(**kw))

    monkeypatch.setattr(server_vnext, "essay_project_delete", _spy_delete)
    st_spy = dispatch_writer_tool("essay_project", {"action": "delete", "module": "PR6212"})
    assert st_spy.is_error is False and st_spy.structured_content is not None
    tx_spy = st_spy.structured_content["data"]["tx_id"]
    assert recorded_steps == [("preview", None)]
    recorded_steps.clear()
    res_spy_ok = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": "PR6212", "tx_id": tx_spy},
    )
    assert res_spy_ok.is_error is False and res_spy_ok.structured_content is not None
    assert len(recorded_steps) == 1
    assert recorded_steps[0][0] == "save"
    assert isinstance(recorded_steps[0][1], str) and len(recorded_steps[0][1]) == 32
    assert "internal_preview_fp" not in json.dumps(res_spy_ok.structured_content)
    assert "previewFingerprint" not in json.dumps(res_spy_ok.structured_content)
    assert not essay_dir("PR6212").exists()
    monkeypatch.setattr(server_vnext, "essay_project_delete", real_delete)

    # 4. Discard cleans up the paired .pending-delete/<fp>.json ledger too.
    _seed_sequence("PR6216", 1)
    st_disc = dispatch_writer_tool("essay_project", {"action": "delete", "module": "PR6216"})
    assert st_disc.is_error is False and st_disc.structured_content is not None
    tx_disc = st_disc.structured_content["data"]["tx_id"]
    pending_disc = load_module_delete_action(tx_disc)
    assert pending_disc is not None
    fp_disc = pending_disc.payload.get("internal_preview_fp")
    assert isinstance(fp_disc, str) and (ledger_dir / f"{fp_disc}.json").is_file()
    res_disc = dispatch_writer_tool(
        "essay_draft",
        {"action": "discard_action", "essay_id": "PR6216", "tx_id": tx_disc},
    )
    assert res_disc.is_error is False
    assert essay_dir("PR6216").is_dir()
    assert not (ledger_dir / f"{fp_disc}.json").exists()

    # 6. Atomic claim: concurrent confirms invoke on_confirm strictly once.
    _seed_sequence("PR6214", 1)
    st_race = dispatch_writer_tool("essay_project", {"action": "delete", "module": "PR6214"})
    assert st_race.is_error is False and st_race.structured_content is not None
    tx_race = st_race.structured_content["data"]["tx_id"]
    snap_race = module_delete_snapshot_sha256("PR6214")
    barrier = threading.Barrier(2)
    statuses: list[str] = []
    calls_lock = threading.Lock()
    on_confirm_calls = 0

    def _worker() -> None:
        nonlocal on_confirm_calls

        def _on_confirm(_payload: dict[str, Any]) -> dict[str, Any]:
            nonlocal on_confirm_calls
            with calls_lock:
                on_confirm_calls += 1
            return {"ok": True}

        barrier.wait()
        res = resolve_module_delete_action(
            tx_race,
            expected_module="PR6214",
            current_snapshot_sha256=snap_race,
            decision="confirm",
            on_confirm=_on_confirm,
        )
        with calls_lock:
            statuses.append(res.status)

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert sorted(statuses) == ["confirmed", "missing"]
    assert on_confirm_calls == 1
    assert load_module_delete_action(tx_race) is None
    assert _ledger_files() == []

    # 7. Bound local_files: modifying a previewed local deliverable refuses with tx-stale;
    #    a new local deliverable added after preview is never deleted on confirm.
    _seed_sequence("PR6217", 1)
    docs_root = _home / "Documents" / "Essay Bot"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(docs_root))
    docs_mod = docs_root / "PR6217" / "PR6217-1"
    docs_mod.mkdir(parents=True, exist_ok=True)
    deliv_1 = docs_mod / "draft1.docx"
    deliv_1.write_bytes(b"v1-docx")
    deliv_2 = docs_mod / "draft2.docx"
    st_loc = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "PR6217", "where": "both", "localPaths": [str(deliv_1)]},
    )
    assert st_loc.is_error is False and st_loc.structured_content is not None
    tx_loc = st_loc.structured_content["data"]["tx_id"]
    pending_loc = load_module_delete_action(tx_loc)
    assert pending_loc is not None
    assert list(pending_loc.payload.get("local_files") or ()) == [str(deliv_1)]
    fp_loc = pending_loc.payload.get("internal_preview_fp")
    deliv_1.write_bytes(b"v2-modified-docx")
    res_loc_stale = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": "PR6217", "tx_id": tx_loc},
    )
    assert res_loc_stale.is_error is True and res_loc_stale.structured_content is not None
    assert res_loc_stale.structured_content["error_code"] == "tx-stale"
    assert deliv_1.is_file()
    assert not (ledger_dir / f"{fp_loc}.json").exists()

    # Re-preview, add deliv_2 after preview -> confirm removes only deliv_1, leaves deliv_2!
    st_loc2 = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "PR6217", "where": "both", "localPaths": [str(deliv_1)]},
    )
    assert st_loc2.is_error is False and st_loc2.structured_content is not None
    tx_loc2 = st_loc2.structured_content["data"]["tx_id"]
    deliv_2.write_bytes(b"new-after-preview")
    res_loc2 = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": "PR6217", "tx_id": tx_loc2},
    )
    assert res_loc2.is_error is False
    assert not deliv_1.exists()
    assert deliv_2.is_file()
    assert _ledger_files() == []


def test_delete_infers_module_from_canonical_essay_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """essay_project(action='delete', essay_id='MOD-1') works without repeating module while keeping all guards."""
    from mcp.shared.memory import create_client_server_memory_streams
    from mcp.shared.message import SessionMessage
    from mcp.types import JSONRPCRequest, JSONRPCResponse

    from essay_writer.mcp.elicitation import MRTR_CONFIRM_INPUT_KEY
    from essay_writer.mcp.server_vnext import build_vnext_writer_server
    from essay_writer.workspace.vnext_projects import archive_module_direct

    _setup_ws(tmp_path, monkeypatch)
    caps = {"elicitation": {"form": {}}}
    meta_elicit = {
        types.PROTOCOL_VERSION_META_KEY: "2026-07-28",
        types.CLIENT_CAPABILITIES_META_KEY: caps,
    }

    _id_chat, folder_chat, _st_chat, _ = _seed_sequence("PR6301", 1)
    _id_el, folder_el, _st_el, _ = _seed_sequence("PR6302", 1)
    _id_mrtr, folder_mrtr, _st_mrtr, _ = _seed_sequence("PR6303", 1)
    _id_arch_v, folder_arch_v, _st_av, _ = _seed_sequence("PR6304", 1, compile_and_archive=True)
    _id_arch_m, folder_arch_m, _st_am, _ = _seed_sequence("PR6305", 1)
    assert archive_module_direct("PR6305")["ok"] is True
    _id_bare, folder_bare, _st_bare, _ = _seed_sequence("PR6306", 1)
    _id_bad, folder_bad, _st_bad, _ = _seed_sequence("PR6307", 1)

    st_chat = dispatch_writer_tool("essay_project", {"action": "delete", "essay_id": "PR6301-1"})
    assert st_chat.is_error is False
    assert st_chat.structured_content is not None
    assert st_chat.structured_content["essay_id"] == "PR6301-1"
    assert st_chat.structured_content["data"]["staged"] is True
    tx_chat = st_chat.structured_content["data"]["tx_id"]
    assert folder_chat.is_dir()
    cf_chat = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": "PR6301-1", "tx_id": tx_chat},
    )
    assert cf_chat.is_error is False
    assert not folder_chat.exists()

    async def _rpc_mrtr(req_params: dict[str, Any]) -> dict[str, Any]:
        srv = build_vnext_writer_server()
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            c_read, c_write = client_streams
            s_read, s_write = server_streams
            async with anyio.create_task_group() as tg:
                tg.start_soon(
                    srv.run,
                    s_read,
                    s_write,
                    srv.create_initialization_options(),
                )
                await c_write.send(
                    SessionMessage(
                        message=JSONRPCRequest(
                            jsonrpc="2.0",
                            id=1,
                            method="tools/call",
                            params=req_params,
                        )
                    )
                )
                reply = await c_read.receive()
                assert isinstance(reply, SessionMessage)
                root_msg = reply.message
                assert isinstance(root_msg, JSONRPCResponse), f"Unexpected: {root_msg}"
                tg.cancel_scope.cancel()
                return dict(root_msg.result)

    async def _run_async() -> None:
        res_el = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "delete", "essay_id": "PR6302-1"},
            client_capabilities=caps,
            session=_FakeElicitSession(
                response=types.ElicitResult(action="accept", content={"decision": "confirm"}),
            ),
        )
        assert res_el.is_error is False
        assert res_el.structured_content is not None
        assert res_el.structured_content["data"]["elicitation_resolved"] is True
        assert not folder_el.exists()

        rt1 = await _rpc_mrtr(
            {
                "_meta": meta_elicit,
                "name": "essay_project",
                "arguments": {"action": "delete", "essay_id": "PR6303-1"},
            }
        )
        assert rt1["resultType"] == "input_required"
        tx_mrtr = rt1["requestState"]
        rt2 = await _rpc_mrtr(
            {
                "_meta": meta_elicit,
                "name": "essay_project",
                "arguments": {"action": "delete", "essay_id": "PR6303-1"},
                "requestState": tx_mrtr,
                "inputResponses": {
                    MRTR_CONFIRM_INPUT_KEY: {"action": "accept", "content": {"decision": "confirm"}}
                },
            }
        )
        assert rt2["isError"] is False
        assert not folder_mrtr.exists()

    anyio.run(_run_async)

    res_arch_v = dispatch_writer_tool("essay_project", {"action": "delete", "essay_id": "PR6304-1"})
    assert res_arch_v.is_error is True
    assert res_arch_v.structured_content is not None
    assert res_arch_v.structured_content["error_code"] == "version-archived-readonly"
    assert folder_arch_v.is_dir()

    res_arch_m = dispatch_writer_tool("essay_project", {"action": "delete", "essay_id": "PR6305-1"})
    assert res_arch_m.is_error is True
    assert res_arch_m.structured_content is not None
    assert res_arch_m.structured_content["error_code"] == "module-archived"
    assert folder_arch_m.is_dir()

    res_bare = dispatch_writer_tool("essay_project", {"action": "delete", "essay_id": "PR6306"})
    assert res_bare.is_error is True
    assert res_bare.structured_content is not None
    assert res_bare.structured_content["error_code"] == "invalid-input"
    assert folder_bare.is_dir()

    for bad_id in ("PR6307-01", "PR6307-\uff10\uff11"):
        res_bad = dispatch_writer_tool("essay_project", {"action": "delete", "essay_id": bad_id})
        assert res_bad.is_error is True
        assert res_bad.structured_content is not None
        assert res_bad.structured_content["error_code"] == "invalid-input"
        assert folder_bad.is_dir()

    res_conflict = dispatch_writer_tool(
        "essay_project", {"action": "delete", "essay_id": "PR6307-1", "version": "2"}
    )
    assert res_conflict.is_error is True
    assert res_conflict.structured_content is not None
    assert res_conflict.structured_content["error_code"] == "invalid-input"
    assert folder_bad.is_dir()

    res_nonstr = dispatch_writer_tool(
        "essay_project", {"action": "delete", "essay_id": "PR6307-1", "module": 123}
    )
    assert res_nonstr.is_error is True
    assert res_nonstr.structured_content is not None
    assert res_nonstr.structured_content["error_code"] == "invalid-input"
    assert folder_bad.is_dir()
