"""End-to-end, popup, module-reopen, and adversarial security tests for PR 2 roll-forward UX."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

import anyio
import pytest
from docx import Document
from helpers import setup_workspace, write_standard_pdf
from mcp import types

from essay_writer.engine.fsm import Phase, compute_phase
from essay_writer.mcp.elicitation import build_elicitation_request
from essay_writer.mcp.server_vnext import (
    dispatch_reviewer_tool,
    dispatch_writer_tool,
    dispatch_writer_tool_async,
    vnext_instructions,
)
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import (
    archived_path,
    is_archived,
    sequence_dir,
    unassigned_dir,
    work_dir,
    workspace_root,
)


def _snapshot_tree_hashes(folder: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name.endswith(".lock"):
            continue
        rel = path.relative_to(folder).as_posix()
        out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


class _FakeElicitSession:
    def __init__(
        self,
        *,
        response: types.ElicitResult | dict[str, Any] | None = None,
        raise_exc: BaseException | None = None,
    ) -> None:
        self.response = response
        self.raise_exc = raise_exc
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
        if self.raise_exc is not None:
            raise self.raise_exc
        assert self.response is not None
        return self.response


def _writer_ok(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    res = dispatch_writer_tool(tool, args)
    assert res.is_error is False, f"{tool}({args.get('action')}) failed: {res.structured_content}"
    assert res.structured_content is not None
    return dict(res.structured_content)


def _reviewer_ok(args: dict[str, Any]) -> dict[str, Any]:
    res = dispatch_reviewer_tool("essay_review", args)
    assert res.is_error is False, (
        f"essay_review({args.get('action')}) failed: {res.structured_content}"
    )
    assert res.structured_content is not None
    return dict(res.structured_content)


def _compile_v1_via_mcp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str,
) -> tuple[str, Path, Path]:
    """Run full V1 lifecycle through the live MCP tools through compile + auto-archive."""
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    created = _writer_ok("essay_project", {"action": "create", "module": module})
    v1_id = str(created["essay_id"])
    assert v1_id == f"{module}-1"
    v1_folder = work_dir(v1_id)

    write_standard_pdf(
        v1_folder,
        "sources/gonzalez-2023.pdf",
        [
            [
                "Sustainability 2023, 15, 2086 4 of 18",
                "Transit Corridors and Urban Emissions",
                "Dedicated bus lanes reduce central congestion across peak commuter periods.",
            ],
            [
                "Sustainability 2023, 15, 2086 5 of 18",
                "Integrated fare caps encourage daily rail adoption in outer districts.",
            ],
        ],
    )
    write_standard_pdf(
        v1_folder,
        "sources/smith-jones-2020.pdf",
        [
            [
                "12",
                "Metropolitan Road Pricing Outcomes",
                "Cordon charges lower weekday vehicle queues in dense historic cores.",
            ],
            [
                "13",
                "Public acceptance rises when toll revenue visibly funds local buses.",
            ],
        ],
    )
    write_standard_pdf(
        v1_folder,
        "sources/abulibdeh-2017.pdf",
        [
            [
                "205",
                "Implementing Congestion Pricing Policies",
                "Equitable pricing requires clear exemptions for lower-income shift workers.",
            ],
            [
                "222",
                "Transparent governance keeps public support steady after launch.",
            ],
        ],
    )

    _writer_ok(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": v1_id,
            "question": "Evaluate equitable urban congestion pricing and transit investment.",
            "genre": "essay",
            "min_words": 15,
            "max_words": 600,
            "target_words": 120,
            "required_headings": ["Introduction", "Equity Analysis"],
            "cover_fields": ["Module", "Tutor"],
            "cover_field_values": {"Module": f"{module} Urban Policy", "Tutor": "Dr. Taylor"},
            "rubric_criteria": [
                {
                    "criterion": "Critical Evaluation",
                    "weight_percent": 60.0,
                    "top_band_description": "Integrates empirical sources with balanced critique.",
                },
                {
                    "criterion": "Academic Style",
                    "weight_percent": 40.0,
                    "top_band_description": "Clear structure and accurate Harvard citations.",
                },
            ],
            "gather_floor": 3,
        },
    )
    _writer_ok(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": v1_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Transit Corridors and Urban Emissions",
                    "authors": ["González-Aliste, P.", "Derpich, I.", "López, M."],
                    "year": "2023",
                    "locator": "sources/gonzalez-2023.pdf",
                    "printed_pages": ["4", "5"],
                    "quotes": [
                        "Dedicated bus lanes reduce central congestion across peak commuter periods."
                    ],
                    "key_findings": ["Dedicated bus lanes reduce central congestion."],
                },
                {
                    "source_id": "S2",
                    "title": "Metropolitan Road Pricing Outcomes",
                    "authors": ["Smith, A.", "Jones, B."],
                    "year": "2020",
                    "locator": "sources/smith-jones-2020.pdf",
                    "printed_pages": ["12", "13"],
                    "quotes": [
                        "Cordon charges lower weekday vehicle queues in dense historic cores."
                    ],
                    "key_findings": ["Cordon charges lower weekday queues."],
                },
                {
                    "source_id": "S3",
                    "title": "Implementing Congestion Pricing Policies",
                    "authors": ["Abulibdeh, A."],
                    "year": "2017",
                    "locator": "sources/abulibdeh-2017.pdf",
                    "printed_pages": ["205", "222"],
                    "quotes": [
                        "Equitable pricing requires clear exemptions for lower-income shift workers."
                    ],
                    "key_findings": ["Equitable pricing requires clear exemptions."],
                },
            ],
        },
    )
    _writer_ok(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": v1_id,
            "thesis_or_purpose": (
                "Cordon pricing works fairly when paired with bus investment and worker exemptions."
            ),
            "nodes": [
                {
                    "claim_id": "C1",
                    "section_id": "sec-intro",
                    "claim_text": "Cordon charges and bus lanes cut peak congestion.",
                    "rhetorical_move": "argument",
                    "evidence_refs": [
                        {"source_id": "S1", "page": "4"},
                        {"source_id": "S2", "page": "12"},
                    ],
                },
                {
                    "claim_id": "C2",
                    "section_id": "sec-equity",
                    "claim_text": "Exemptions and bus funding protect lower-income commuters.",
                    "rhetorical_move": "synthesis",
                    "evidence_refs": [
                        {"source_id": "S3", "page": "205"},
                        {"source_id": "S2", "page": "13"},
                    ],
                },
            ],
        },
    )
    _writer_ok("essay_research", {"action": "approve_plan", "essay_id": v1_id})
    _writer_ok("essay_draft", {"action": "writing_sheet_skip", "essay_id": v1_id})
    _writer_ok(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": v1_id,
            "section_id": "sec-intro",
            "heading": "Introduction",
            "title": "Equitable Urban Congestion Pricing",
            "body_markdown": (
                "City cordon charges reduce weekday car queues across historic urban centres [@S2, p. 12]. "
                "Priority bus corridors sustain faster commuter flows throughout morning peak hours [@S1, p. 4]."
            ),
        },
    )
    _writer_ok(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": v1_id,
            "section_id": "sec-equity",
            "heading": "Equity Analysis",
            "body_markdown": (
                "@S3 explains that fair road pricing depends on clear protections for lower-income commuters. "
                "Directing toll revenue into local buses strengthens public support across outer districts [@S2, p. 13; @S3, p. 205]."
            ),
        },
    )
    inspected_v1 = _reviewer_ok({"action": "inspect", "essay_id": v1_id})
    _reviewer_ok(
        {
            "action": "record_verdict",
            "essay_id": v1_id,
            "ir_sha256": inspected_v1["data"]["ir_sha256"],
            "passed": True,
            "examiner_summary": "Draft integrates the opened sources clearly across both criteria.",
            "rubric_rows": [
                {"criterion": "Critical Evaluation", "feedback": "Balanced critique."},
                {"criterion": "Academic Style", "feedback": "Accurate citations."},
            ],
            "claim_support_notes": [
                {
                    "section_id": t["section_id"],
                    "sentence_id": t["sentence_id"],
                    "source_id": t["source_id"],
                    "essay_claim": "Cited claim reviewed against the opened source.",
                    "source_says": "Checked against the opened source excerpt.",
                    "severity": "supported",
                }
                for t in inspected_v1["data"]["required_disposition_targets"]
            ],
        }
    )
    _writer_ok("essay_compile", {"action": "approve_draft", "essay_id": v1_id})
    compiled = _writer_ok("essay_compile", {"action": "compile", "essay_id": v1_id})
    docx_path = Path(compiled["data"]["deliverables"]["docx_path"])
    assert docx_path.is_file()
    return v1_id, v1_folder, docx_path


def _make_edited_docx(
    compiled_docx: Path,
    dest: Path,
    *,
    include_unverified: bool = True,
) -> Path:
    doc = Document(str(compiled_docx))
    edited = False
    for para in doc.paragraphs:
        if "historic urban centres" in para.text:
            extra = (
                " A hand-typed unverified claim appears here (Invented, 2099, p. 1)."
                if include_unverified
                else ""
            )
            para.text = (
                "Student-revised opening: cordon charges reduce weekday car queues "
                "(Smith and Jones, 2020, p. 12) and priority bus lanes improve peak commuter "
                "flows (González-Aliste, Derpich and López, 2023, p. 4)." + extra
            )
            edited = True
            break
    assert edited
    doc.save(str(dest))
    return dest


# ---------------------------------------------------------------------------
# 1. Full Lifecycle E2E: V1 Compile -> Auto-Archive -> Edit .docx -> Gate 1 -> V2 Compile
# ---------------------------------------------------------------------------


def test_full_e2e_v1_archive_edited_docx_upload_gate1_review_compile_v2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = "URB9501"
    v1_id, v1_folder, v1_docx = _compile_v1_via_mcp(tmp_path, monkeypatch, module=module)

    # V1 auto-archived and visible on essay_project(action="list").
    listed = _writer_ok("essay_project", {"action": "list"})
    v1_row = next(p for p in listed["projects"] if p["essay_id"] == v1_id)
    assert v1_row["version_archived"] is True
    assert v1_row["status_label"] == "Completed (archived)"
    assert v1_row["read_only"] is True
    assert v1_row["compiled_deliverables"]["docx_path"] == str(v1_docx)

    v1_hashes_before = _snapshot_tree_hashes(v1_folder)
    v1_db_before = (v1_folder / SEQUENCE_DB_NAME).read_bytes()

    edited_docx = _make_edited_docx(
        v1_docx,
        tmp_path / f"{module}-edited.docx",
        include_unverified=True,
    )

    # Stage 5 / Compile / Complete / Archive / Stage 10 MUST be refused with zero writes!
    for bad_stage in ("5", 5, "Stage 5", "Compile", "Complete", "Archive", "Stage 10", 10):
        res_up = dispatch_writer_tool(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": v1_id,
                "file_path": str(edited_docx),
                "rollForward": True,
                "start_stage": bad_stage,
            },
        )
        assert res_up.is_error is True, bad_stage
        assert res_up.structured_content is not None
        assert res_up.structured_content["error_code"] == "invalid-roll-forward-stage"

        res_cl = dispatch_writer_tool(
            "essay_project",
            {
                "action": "clone",
                "module": module,
                "parent": v1_id,
                "start_stage": bad_stage,
            },
        )
        assert res_cl.is_error is True, bad_stage
        assert res_cl.structured_content is not None
        assert res_cl.structured_content["error_code"] == "invalid-roll-forward-stage"

    assert not sequence_dir(module, 2).exists()
    assert (v1_folder / SEQUENCE_DB_NAME).read_bytes() == v1_db_before
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # Upload edited .docx with rollForward=True, start_stage="4" -> V2 at VERIFY_AND_REVISE.
    rolled = _writer_ok(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(edited_docx),
            "rollForward": True,
            "start_stage": "4",
        },
    )
    v2_id = str(rolled["essay_id"])
    assert v2_id == f"{module}-2"
    assert rolled["phase"] == "VERIFY_AND_REVISE"
    assert rolled["data"]["roll_forward"]["target_stage"] == 4
    assert rolled["data"]["roll_forward"]["from_docx"] is True
    assert any(
        "Invented, 2099" in hit for hit in rolled["data"]["roll_forward"]["unrecognized_citations"]
    )

    # V1 is 100% byte-for-byte untouched!
    assert (v1_folder / SEQUENCE_DB_NAME).read_bytes() == v1_db_before
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # V2 stripped all old review verdicts, approvals, pending tx, compiled deliverables, and archive state!
    v2_store = SequenceStore.open_readonly(v2_id)
    assert v2_store.is_version_archived() is False
    assert v2_store.is_compiled_for() is False
    assert v2_store.is_draft_approved_for_compile() is False
    assert v2_store.load_latest_review_verdict() is None
    assert v2_store.list_pending_tx() == []
    assert v2_store.load_compiled_deliverables() == {}

    # Gate 1 catches (Invented, 2099, p. 1) as citation-raw-author-year!
    gates = _writer_ok("essay_draft", {"action": "gates", "essay_id": v2_id})
    blockers = gates["data"]["gate_report"]["blockers"]
    assert any(b["code"] == "citation-raw-author-year" for b in blockers)

    # Fix section -> Gate 1 passes -> isolated fresh essay_review -> PASS -> Stop 4 -> compile V2!
    fixed = _writer_ok(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": v2_id,
            "section_id": "sec-intro",
            "heading": "Introduction",
            "body_markdown": (
                "Student-revised opening: cordon charges reduce weekday car queues [@S2, p. 12] "
                "and priority bus lanes improve peak commuter flows [@S1, p. 4]. "
                "Shift-worker exemptions strengthen fairness across the city [@S3, p. 205]."
            ),
        },
    )
    assert fixed["data"]["gate_report"]["passed"] is True

    inspected = _reviewer_ok({"action": "inspect", "essay_id": v2_id})
    assert inspected["data"]["can_pass"] is True
    verdict = _reviewer_ok(
        {
            "action": "record_verdict",
            "essay_id": v2_id,
            "ir_sha256": inspected["data"]["ir_sha256"],
            "passed": True,
            "examiner_summary": "Revised draft satisfies both saved rubric criteria.",
            "rubric_rows": [
                {"criterion": "Critical Evaluation", "feedback": "Balanced critique."},
                {"criterion": "Academic Style", "feedback": "Accurate citations."},
            ],
            "claim_support_notes": [
                {
                    "section_id": t["section_id"],
                    "sentence_id": t["sentence_id"],
                    "source_id": t["source_id"],
                    "essay_claim": "Cited claim reviewed against the opened source.",
                    "source_says": "Checked against the opened source excerpt.",
                    "severity": "supported",
                }
                for t in inspected["data"]["required_disposition_targets"]
            ],
        }
    )
    assert verdict["data"]["verdict"]["passed"] is True

    approved = _writer_ok("essay_compile", {"action": "approve_draft", "essay_id": v2_id})
    assert approved["data"]["student_approved"] is True

    compiled_v2 = _writer_ok("essay_compile", {"action": "compile", "essay_id": v2_id})
    assert compiled_v2["data"]["version_archived"] is True
    assert Path(compiled_v2["data"]["deliverables"]["docx_path"]).is_file()
    assert SequenceStore.open_readonly(v2_id).is_version_archived() is True
    assert compute_phase(SequenceStore.open_readonly(v2_id)) is Phase.COMPLETE

    # V1 STILL byte-for-byte untouched after V2 compiled and auto-archived!
    assert (v1_folder / SEQUENCE_DB_NAME).read_bytes() == v1_db_before
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before


# ---------------------------------------------------------------------------
# 2. Stages 1, 2, 3 via MCP upload_file(rollForward=True) and Clean Clone
# ---------------------------------------------------------------------------


def test_roll_forward_stages_1_2_3_via_upload_file_and_clean_clone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = "URB9502"
    v1_id, v1_folder, v1_docx = _compile_v1_via_mcp(tmp_path, monkeypatch, module=module)
    v1_hashes = _snapshot_tree_hashes(v1_folder)
    edited_docx = _make_edited_docx(
        v1_docx, tmp_path / "clean-edits.docx", include_unverified=False
    )

    # Stage 3 via upload_file(rollForward=True)
    r3 = _writer_ok(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(edited_docx),
            "rollForward": True,
            "start_stage": "3",
        },
    )
    assert r3["essay_id"] == f"{module}-2"
    assert r3["phase"] == "MICRO_SHEET_AND_DRAFTING"
    assert SequenceStore.open_readonly(f"{module}-2").is_drafting_reopen_required() is True

    # Stage 2 via upload_file(rollForward=True)
    r2 = _writer_ok(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(edited_docx),
            "rollForward": True,
            "start_stage": "evidence and plan",
        },
    )
    assert r2["essay_id"] == f"{module}-3"
    assert r2["phase"] == "EVIDENCE_GRAPH"
    assert SequenceStore.open_readonly(f"{module}-3").is_plan_approved() is False

    # Stage 1 via essay_project(action="clone", start_stage="1")
    r1 = _writer_ok(
        "essay_project",
        {
            "action": "clone",
            "module": module,
            "parent": v1_id,
            "start_stage": "brief",
        },
    )
    assert r1["essay_id"] == f"{module}-4"
    assert r1["phase"] == "INGEST_CONTRACT"
    s1 = SequenceStore.open_readonly(f"{module}-4")
    assert s1.is_contract_reopen_required() is True
    assert s1.is_plan_approved() is False
    assert (work_dir(f"{module}-4") / "sources" / "gonzalez-2023.pdf").is_file()

    # Clean clone without file or start_stage defaults cleanly to Stage 4 and strips archive/verdicts!
    r4 = _writer_ok(
        "essay_project",
        {"action": "clone", "module": module, "parent": v1_id},
    )
    assert r4["essay_id"] == f"{module}-5"
    assert r4["phase"] == "VERIFY_AND_REVISE"
    assert r4["data"]["roll_forward"]["from_docx"] is False
    s4 = SequenceStore.open_readonly(f"{module}-5")
    assert s4.is_version_archived() is False
    assert s4.load_latest_review_verdict() is None
    assert s4.is_draft_approved_for_compile() is False

    # Clone WITH file_path also works!
    r4_file = _writer_ok(
        "essay_project",
        {
            "action": "clone",
            "module": module,
            "parent": v1_id,
            "file_path": str(edited_docx),
            "start_stage": 4,
        },
    )
    assert r4_file["essay_id"] == f"{module}-6"
    assert r4_file["data"]["roll_forward"]["from_docx"] is True

    # V1 remained 100% byte-for-byte untouched across every single roll-forward!
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes


# ---------------------------------------------------------------------------
# 3. MCP Form Elicitation Popups & Chat Fallback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "caps",
    [
        {"elicitation": {"form": {}}},
        {"_meta": {types.CLIENT_CAPABILITIES_META_KEY: {"elicitation": {"form": {}}}}},
    ],
    ids=["mcp-2025-11-25", "mcp-2026-07-28"],
)
def test_roll_forward_elicitation_popup_accept_cancel_other_valid_stage5_refusal_and_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caps: dict[str, Any],
) -> None:
    module = "URB9503"
    v1_id, v1_folder, v1_docx = _compile_v1_via_mcp(tmp_path, monkeypatch, module=module)
    v1_hashes = _snapshot_tree_hashes(v1_folder)
    edited_docx = _make_edited_docx(
        v1_docx, tmp_path / "popup-edits.docx", include_unverified=False
    )

    async def _run() -> None:
        # 1. Cancel popup -> zero writes, no V2, V1 untouched!
        sess_cancel = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "discard"})
        )
        res_cancel = await dispatch_writer_tool_async(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": v1_id,
                "file_path": str(edited_docx),
                "rollForward": True,
            },
            client_capabilities=caps,
            session=sess_cancel,
            related_request_id="req-rf-cancel",
        )
        assert res_cancel.is_error is False
        assert res_cancel.structured_content is not None
        assert res_cancel.structured_content["data"]["cancelled"] is True
        assert len(sess_cancel.calls) == 1
        props = sess_cancel.calls[0]["requested_schema"]["properties"]
        assert props["decision"]["oneOf"] == [
            {"const": "confirm", "title": "Stage 4 — Verify and revise (Recommended)"},
            {"const": "discard", "title": "Cancel — keep Version 1 as it is"},
        ]
        assert "enum" not in props["decision"]
        assert "enumNames" not in props["decision"]
        assert "other_stage" in props
        assert not sequence_dir(module, 2).exists()
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes

        # 2. Popup with other_stage="5" -> refused with invalid-roll-forward-stage, ZERO writes!
        sess_s5 = _FakeElicitSession(
            response=types.ElicitResult(
                action="accept",
                content={"decision": "confirm", "other_stage": "5"},
            )
        )
        res_s5 = await dispatch_writer_tool_async(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": v1_id,
                "file_path": str(edited_docx),
                "rollForward": True,
            },
            client_capabilities=caps,
            session=sess_s5,
            related_request_id="req-rf-s5",
        )
        assert res_s5.is_error is True
        assert res_s5.structured_content is not None
        assert res_s5.structured_content["error_code"] == "invalid-roll-forward-stage"
        assert not sequence_dir(module, 2).exists()
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes

        # 3. Popup accept Stage 4 (default) -> creates V2 at VERIFY_AND_REVISE!
        sess_ok = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_ok = await dispatch_writer_tool_async(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": v1_id,
                "file_path": str(edited_docx),
                "rollForward": True,
            },
            client_capabilities=caps,
            session=sess_ok,
            related_request_id="req-rf-ok",
        )
        assert res_ok.is_error is False
        assert res_ok.structured_content is not None
        assert res_ok.structured_content["essay_id"] == f"{module}-2"
        assert res_ok.structured_content["phase"] == "VERIFY_AND_REVISE"
        assert res_ok.structured_content["data"]["elicitation_resolved"] is True
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes

        # 4. Popup accept with other_stage="2" on clone -> creates V3 at EVIDENCE_GRAPH!
        sess_s2 = _FakeElicitSession(
            response=types.ElicitResult(
                action="accept",
                content={"decision": "confirm", "other_stage": "2"},
            )
        )
        res_s2 = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "clone", "module": module, "parent": v1_id},
            client_capabilities=caps,
            session=sess_s2,
            related_request_id="req-rf-s2",
        )
        assert res_s2.is_error is False
        assert res_s2.structured_content is not None
        assert res_s2.structured_content["essay_id"] == f"{module}-3"
        assert res_s2.structured_content["phase"] == "EVIDENCE_GRAPH"
        assert SequenceStore.open_readonly(f"{module}-3").is_plan_approved() is False
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes

        # 5. Elicitation transport failure -> durable chat_fallback -> confirm_action creates V4 without touching V1!
        sess_err = _FakeElicitSession(raise_exc=RuntimeError("host popup unavailable"))
        res_fb = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "clone", "module": module, "parent": v1_id},
            client_capabilities=caps,
            session=sess_err,
            related_request_id="req-rf-fb",
        )
        assert res_fb.is_error is False
        assert res_fb.structured_content is not None
        fb_data = res_fb.structured_content["data"]
        assert fb_data["staged"] is True
        assert fb_data["confirmation"]["mode"] == "chat_fallback"
        tx_id = str(fb_data["tx_id"])
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes

        # Confirm via essay_draft(action="confirm_action") on archived V1 -> creates V4, V1 STILL byte-for-byte untouched!
        confirmed = _writer_ok(
            "essay_draft",
            {"action": "confirm_action", "essay_id": v1_id, "tx_id": tx_id},
        )
        assert confirmed["essay_id"] == f"{module}-4"
        assert confirmed["phase"] == "VERIFY_AND_REVISE"
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes

    anyio.run(_run)


# ---------------------------------------------------------------------------
# 4. Manually Archived Module Reopen Confirmation Flow
# ---------------------------------------------------------------------------


def test_manually_archived_module_reopen_confirm_cancel_popup_and_chat_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = "URB9504"
    v1_id, v1_folder, v1_docx = _compile_v1_via_mcp(tmp_path, monkeypatch, module=module)
    edited_docx = _make_edited_docx(
        v1_docx, tmp_path / "reopen-edits.docx", include_unverified=False
    )

    # Manually archive the module.
    _writer_ok("essay_project", {"action": "archive", "module": module})
    assert is_archived(module) is True
    marker = archived_path(module)
    marker_bytes_before = marker.read_bytes()
    v1_hashes_before = _snapshot_tree_hashes(v1_folder)

    # 1. Chat-only host without reopen_archived_module=True -> MUST NOT unarchive; stages reopen preview!
    staged_res = _writer_ok(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(edited_docx),
            "rollForward": True,
        },
    )
    assert staged_res["data"]["staged"] is True
    assert staged_res["data"]["reopen_required"] is True
    assert staged_res["data"]["confirmation"]["mode"] == "chat_fallback"
    tx_cancel = str(staged_res["data"]["tx_id"])
    assert is_archived(module) is True
    assert marker.read_bytes() == marker_bytes_before
    assert not sequence_dir(module, 2).exists()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # Discard staged reopen -> leaves BOTH archived.json and V1 untouched!
    discarded = _writer_ok(
        "essay_draft",
        {"action": "discard_action", "essay_id": v1_id, "tx_id": tx_cancel},
    )
    assert discarded["data"]["cancelled"] is True
    assert is_archived(module) is True
    assert marker.read_bytes() == marker_bytes_before
    assert not sequence_dir(module, 2).exists()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before
    assert not (workspace_root() / ".pending-rollforward" / f"{tx_cancel}.json").exists()

    # 2. Elicitation-capable host: without reopen_archived_module=True, popup is shown;
    #    cancel AND Stage 5 refusal leave archived.json & V1 untouched; accept reopens!
    caps = {"elicitation": {"form": {}}}

    async def _run_reopen_popups() -> None:
        # Omitting reopen_archived_module (or False) on an elicitation-capable host shows the popup!
        sess_decl = _FakeElicitSession(response=types.ElicitResult(action="decline"))
        res_decl = await dispatch_writer_tool_async(
            "essay_project",
            {
                "action": "clone",
                "module": module,
                "parent": v1_id,
            },
            client_capabilities=caps,
            session=sess_decl,
        )
        assert res_decl.is_error is False
        assert len(sess_decl.calls) == 1
        assert f"Reopen Archived Module — {module}" in sess_decl.calls[0]["message"]
        assert is_archived(module) is True
        assert marker.read_bytes() == marker_bytes_before
        assert not sequence_dir(module, 2).exists()
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

        # stage_preview=True or step="preview" with reopen_archived_module=True still stages & shows popup!
        for preview_arg in ({"stage_preview": True}, {"step": "preview"}):
            sess_prev = _FakeElicitSession(response=types.ElicitResult(action="decline"))
            res_prev = await dispatch_writer_tool_async(
                "essay_project",
                {
                    "action": "clone",
                    "module": module,
                    "parent": v1_id,
                    "reopen_archived_module": True,
                    **preview_arg,
                },
                client_capabilities=caps,
                session=sess_prev,
            )
            assert res_prev.is_error is False
            assert len(sess_prev.calls) == 1
            assert f"Reopen Archived Module — {module}" in sess_prev.calls[0]["message"]
            assert is_archived(module) is True
            assert marker.read_bytes() == marker_bytes_before
            assert not sequence_dir(module, 2).exists()
            assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

        # Invalid stage (Stage 5) with reopen_archived_module=True is refused BEFORE mutating anything!
        sess_s5_direct = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_s5_direct = await dispatch_writer_tool_async(
            "essay_project",
            {
                "action": "clone",
                "module": module,
                "parent": v1_id,
                "start_stage": "5",
                "reopen_archived_module": True,
            },
            client_capabilities=caps,
            session=sess_s5_direct,
        )
        assert res_s5_direct.is_error is True
        assert res_s5_direct.structured_content is not None
        assert res_s5_direct.structured_content["error_code"] == "invalid-roll-forward-stage"
        assert len(sess_s5_direct.calls) == 0
        assert is_archived(module) is True
        assert marker.read_bytes() == marker_bytes_before
        assert not sequence_dir(module, 2).exists()
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

        # Accept popup with other_stage="5" -> refused, archived.json & V1 untouched!
        sess_bad = _FakeElicitSession(
            response=types.ElicitResult(
                action="accept",
                content={"decision": "confirm", "other_stage": "5"},
            )
        )
        res_bad = await dispatch_writer_tool_async(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": v1_id,
                "file_path": str(edited_docx),
                "rollForward": True,
            },
            client_capabilities=caps,
            session=sess_bad,
        )
        assert res_bad.is_error is True
        assert res_bad.structured_content is not None
        assert res_bad.structured_content["error_code"] == "invalid-roll-forward-stage"
        assert is_archived(module) is True
        assert marker.read_bytes() == marker_bytes_before
        assert not sequence_dir(module, 2).exists()
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

        # Accept popup with other_stage="3" -> removes archived.json, keeps V1 frozen, creates V2 at Stage 3!
        sess_go = _FakeElicitSession(
            response=types.ElicitResult(
                action="accept",
                content={"decision": "confirm", "other_stage": "3"},
            )
        )
        res_go = await dispatch_writer_tool_async(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": v1_id,
                "file_path": str(edited_docx),
                "rollForward": True,
            },
            client_capabilities=caps,
            session=sess_go,
        )
        assert res_go.is_error is False
        assert res_go.structured_content is not None
        assert res_go.structured_content["essay_id"] == f"{module}-2"
        assert res_go.structured_content["phase"] == "MICRO_SHEET_AND_DRAFTING"
        assert res_go.structured_content["data"]["reopened_module"] is True
        assert is_archived(module) is False
        assert not marker.exists()
        assert SequenceStore.open_readonly(v1_id).is_version_archived() is True
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    anyio.run(_run_reopen_popups)

    # 3. Re-archive module -> test atomic rollback of archived.json on empty/invalid .docx, then chat confirm!
    _writer_ok("essay_project", {"action": "archive", "module": module})
    marker_bytes_again = marker.read_bytes()
    empty_docx = tmp_path / "empty-only.docx"
    d_empty = Document()
    d_empty.add_paragraph("Word count: 0")
    d_empty.save(str(empty_docx))

    res_empty = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(empty_docx),
            "rollForward": True,
            "reopen_archived_module": True,
        },
    )
    assert res_empty.is_error is True
    assert is_archived(module) is True
    assert marker.read_bytes() == marker_bytes_again
    assert not sequence_dir(module, 3).exists()

    # Now explicit reopen_archived_module=True on non-elicitation host succeeds cleanly!
    reopened_direct = _writer_ok(
        "essay_project",
        {
            "action": "clone",
            "module": module,
            "parent": v1_id,
            "start_stage": "4",
            "reopen_archived_module": True,
        },
    )
    assert reopened_direct["essay_id"] == f"{module}-3"
    assert reopened_direct["data"]["reopened_module"] is True
    assert is_archived(module) is False
    assert SequenceStore.open_readonly(v1_id).is_version_archived() is True
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 4. Elicitation-capable host WITH explicit reopen_archived_module=True executes directly
    #    without re-opening the reopen popup form (both clone and upload_file(rollForward=True)).
    async def _run_direct_reopen_on_elicitation_host() -> None:
        _writer_ok("essay_project", {"action": "archive", "module": module})
        assert is_archived(module) is True
        sess_clone = _FakeElicitSession(
            response=types.ElicitResult(action="decline"),
        )
        res_clone = await dispatch_writer_tool_async(
            "essay_project",
            {
                "action": "clone",
                "module": module,
                "parent": v1_id,
                "start_stage": "4",
                "reopen_archived_module": True,
            },
            client_capabilities=caps,
            session=sess_clone,
        )
        assert res_clone.is_error is False
        assert res_clone.structured_content is not None
        assert len(sess_clone.calls) == 0
        assert res_clone.structured_content["data"]["staged"] is False
        assert res_clone.structured_content["data"]["reopened_module"] is True
        assert res_clone.structured_content["essay_id"] == f"{module}-4"
        assert is_archived(module) is False
        assert SequenceStore.open_readonly(v1_id).is_version_archived() is True
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

        # Sibling failure path: invalid/empty .docx with reopen_archived_module=True on elicitation host
        # rolls back archived.json byte-for-byte without opening a popup or touching V1!
        _writer_ok("essay_project", {"action": "archive", "module": module})
        marker_bytes_elic_err = marker.read_bytes()
        sess_err_docx = _FakeElicitSession(
            response=types.ElicitResult(action="decline"),
        )
        res_err_docx = await dispatch_writer_tool_async(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": v1_id,
                "file_path": str(empty_docx),
                "rollForward": True,
                "reopen_archived_module": True,
            },
            client_capabilities=caps,
            session=sess_err_docx,
        )
        assert res_err_docx.is_error is True
        assert len(sess_err_docx.calls) == 0
        assert is_archived(module) is True
        assert marker.read_bytes() == marker_bytes_elic_err
        assert not sequence_dir(module, 5).exists()
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

        # Sibling path: upload_file(rollForward=True, reopen_archived_module=True) on elicitation host
        sess_upload = _FakeElicitSession(
            response=types.ElicitResult(action="decline"),
        )
        res_upload = await dispatch_writer_tool_async(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": v1_id,
                "file_path": str(edited_docx),
                "rollForward": True,
                "start_stage": "4",
                "reopen_archived_module": True,
            },
            client_capabilities={
                "_meta": {types.CLIENT_CAPABILITIES_META_KEY: {"elicitation": {"form": {}}}}
            },
            session=sess_upload,
        )
        assert res_upload.is_error is False
        assert res_upload.structured_content is not None
        assert len(sess_upload.calls) == 0
        assert res_upload.structured_content["data"]["staged"] is False
        assert res_upload.structured_content["data"]["reopened_module"] is True
        assert res_upload.structured_content["essay_id"] == f"{module}-5"
        assert is_archived(module) is False
        assert SequenceStore.open_readonly(v1_id).is_version_archived() is True
        assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    anyio.run(_run_direct_reopen_on_elicitation_host)


# ---------------------------------------------------------------------------
# 5. Adversarial Security Tests
# ---------------------------------------------------------------------------


def test_roll_forward_adversarial_security_symlinks_non_docx_db_path_conflicts_and_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = "URB9505"
    v1_id, v1_folder, v1_docx = _compile_v1_via_mcp(tmp_path, monkeypatch, module=module)
    v1_hashes = _snapshot_tree_hashes(v1_folder)
    archived_db = str(v1_folder / SEQUENCE_DB_NAME)

    valid_docx = _make_edited_docx(v1_docx, tmp_path / "valid-edits.docx", include_unverified=False)

    # 1. Uploading a .docx to an archived version WITHOUT rollForward=True -> refused, V1 untouched!
    res_no_rf = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(valid_docx),
        },
    )
    assert res_no_rf.is_error is True
    assert res_no_rf.structured_content is not None
    assert res_no_rf.structured_content["error_code"] == "version-archived-readonly"
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes

    # 2. Symlinked .docx escape (direct file symlink, symlinked parent dir, symlink in unassigned_dir)
    sym_file = tmp_path / "evil-link.docx"
    sym_file.symlink_to(valid_docx)
    res_sym_file = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(sym_file),
            "rollForward": True,
        },
    )
    assert res_sym_file.is_error is True
    assert res_sym_file.structured_content is not None
    assert res_sym_file.structured_content["error_code"] == "symlink-refused"

    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    nested_docx = _make_edited_docx(v1_docx, real_dir / "nested.docx", include_unverified=False)
    sym_dir = tmp_path / "sym_dir"
    sym_dir.symlink_to(real_dir)
    res_sym_dir = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(sym_dir / "nested.docx"),
            "rollForward": True,
        },
    )
    assert res_sym_dir.is_error is True
    assert res_sym_dir.structured_content is not None
    assert res_sym_dir.structured_content["error_code"] == "symlink-refused"

    unassigned_dir().mkdir(parents=True, exist_ok=True)
    loose_sym = unassigned_dir() / "loose-link.docx"
    loose_sym.symlink_to(nested_docx)
    res_loose_sym = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "name": "loose-link.docx",
            "rollForward": True,
        },
    )
    assert res_loose_sym.is_error is True
    assert res_loose_sym.structured_content is not None
    assert res_loose_sym.structured_content["error_code"] == "symlink-refused"

    # 3. Non-.docx with rollForward=True (archived V1 -> version-archived-readonly; active V2 -> invalid-input)
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("plain text", encoding="utf-8")
    res_txt_v1 = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(txt_file),
            "rollForward": True,
        },
    )
    assert res_txt_v1.is_error is True
    assert res_txt_v1.structured_content is not None
    assert res_txt_v1.structured_content["error_code"] == "version-archived-readonly"

    res_clone_txt = dispatch_writer_tool(
        "essay_project",
        {"action": "clone", "module": module, "parent": v1_id, "file_path": str(txt_file)},
    )
    assert res_clone_txt.is_error is True
    assert res_clone_txt.structured_content is not None
    assert res_clone_txt.structured_content["error_code"] == "invalid-input"

    # 4. db_path override pointing at archived V1 DB on upload_file(rollForward=True) and clone -> refused!
    res_db_up = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(valid_docx),
            "rollForward": True,
            "db_path": archived_db,
        },
    )
    assert res_db_up.is_error is True
    assert res_db_up.structured_content is not None
    assert res_db_up.structured_content["error_code"] == "version-archived-readonly"

    # 5. Create active V2 so we can test conflicting essay_id vs parent/version and non-.docx on active V2!
    v2 = _writer_ok("essay_project", {"action": "clone", "module": module, "parent": v1_id})
    v2_id = str(v2["essay_id"])
    assert v2_id == f"{module}-2"

    res_txt_v2 = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v2_id,
            "file_path": str(txt_file),
            "rollForward": True,
        },
    )
    assert res_txt_v2.is_error is True
    assert res_txt_v2.structured_content is not None
    assert res_txt_v2.structured_content["error_code"] == "invalid-input"

    # Conflicting essay_id vs parent/version
    for bad_args in (
        {
            "action": "clone",
            "module": module,
            "essay_id": v2_id,
            "parent": "1",
        },
        {
            "action": "clone",
            "module": module,
            "essay_id": v1_id,
            "version": "2",
        },
        {
            "action": "clone",
            "module": "OTHER99",
            "essay_id": v1_id,
        },
    ):
        res_conf = dispatch_writer_tool("essay_project", bad_args)
        assert res_conf.is_error is True, bad_args
        assert res_conf.structured_content is not None
        assert res_conf.structured_content["error_code"] == "invalid-input"

    res_up_conf = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v2_id,
            "parent": "1",
            "file_path": str(valid_docx),
            "rollForward": True,
        },
    )
    assert res_up_conf.is_error is True
    assert res_up_conf.structured_content is not None
    assert res_up_conf.structured_content["error_code"] == "invalid-input"

    # 6. Non-canonical version tokens ("01", "０１", "MOD-01", "MOD-０１") rejected everywhere!
    for bad_tok in ("01", "\uff10\uff11", f"{module}-01", f"{module}-\uff10\uff11"):
        res_bad_cl = dispatch_writer_tool(
            "essay_project",
            {"action": "clone", "module": module, "parent": bad_tok},
        )
        assert res_bad_cl.is_error is True, bad_tok
        assert res_bad_cl.structured_content is not None
        assert res_bad_cl.structured_content["error_code"] == "invalid-input"

        res_bad_up = dispatch_writer_tool(
            "essay_intake",
            {
                "action": "upload_file",
                "module": module,
                "parent": bad_tok,
                "file_path": str(valid_docx),
                "rollForward": True,
            },
        )
        assert res_bad_up.is_error is True, bad_tok
        assert res_bad_up.structured_content is not None
        assert res_bad_up.structured_content["error_code"] == "invalid-input"

    for bad_eid in (f"{module}-01", f"{module}-\uff10\uff11"):
        res_bad_eid = dispatch_writer_tool(
            "essay_intake",
            {
                "action": "upload_file",
                "essay_id": bad_eid,
                "file_path": str(valid_docx),
                "rollForward": True,
            },
        )
        assert res_bad_eid.is_error is True, bad_eid
        assert res_bad_eid.structured_content is not None
        assert res_bad_eid.structured_content["error_code"] == "invalid-input"

    # 7. TOCTOU check: modify edited .docx after stage_preview -> confirm_action refuses cleanly!
    toctou_docx = _make_edited_docx(v1_docx, tmp_path / "toctou.docx", include_unverified=False)
    staged_toctou = _writer_ok(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(toctou_docx),
            "rollForward": True,
            "stage_preview": True,
        },
    )
    tx_toctou = str(staged_toctou["data"]["tx_id"])
    # Tamper with file before confirm
    _make_edited_docx(v1_docx, toctou_docx, include_unverified=True)
    res_tampered = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": v1_id, "tx_id": tx_toctou},
    )
    assert res_tampered.is_error is True
    assert res_tampered.structured_content is not None
    assert res_tampered.structured_content["error_code"] == "invalid-input"
    assert not sequence_dir(module, 3).exists()
    assert not (workspace_root() / ".pending-rollforward" / f"{tx_toctou}.json").exists()

    # Rogue db_path on confirm_action for a live staged roll-forward tx MUST refuse!
    staged_live = _writer_ok(
        "essay_project",
        {"action": "clone", "module": module, "parent": v1_id, "stage_preview": True},
    )
    tx_live = str(staged_live["data"]["tx_id"])
    res_confirm_db = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "confirm_action",
            "essay_id": v1_id,
            "tx_id": tx_live,
            "db_path": archived_db,
        },
    )
    assert res_confirm_db.is_error is True
    assert res_confirm_db.structured_content is not None
    assert res_confirm_db.structured_content["error_code"] == "version-archived-readonly"
    _writer_ok("essay_draft", {"action": "discard_action", "essay_id": v1_id, "tx_id": tx_live})

    # V1 stayed 100% byte-for-byte untouched through every adversarial test!
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes


def test_sync_confirm_action_cleans_up_dead_pending_files_and_refuses_symlink_pending_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Synchronous confirm_action deletes dead .pending-rollforward files on every refusal/error
    and refuses symlinked .pending-rollforward paths with symlink-refused and zero outside writes."""
    module = "URB9507"
    v1_id, v1_folder, v1_docx = _compile_v1_via_mcp(tmp_path, monkeypatch, module=module)
    v1_hashes = _snapshot_tree_hashes(v1_folder)
    pending_dir = workspace_root() / ".pending-rollforward"

    def _assert_no_pending_files() -> None:
        if pending_dir.exists() and not pending_dir.is_symlink():
            assert list(pending_dir.iterdir()) == []
        else:
            assert not pending_dir.exists()

    # 1. chat confirm_action with start_stage="5" refusal cleans up staged preview!
    staged_s5 = _writer_ok(
        "essay_project",
        {"action": "clone", "module": module, "parent": v1_id, "stage_preview": True},
    )
    tx_s5 = str(staged_s5["data"]["tx_id"])
    assert (pending_dir / f"{tx_s5}.json").is_file()
    res_s5 = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": v1_id, "tx_id": tx_s5, "start_stage": "5"},
    )
    assert res_s5.is_error is True
    assert res_s5.structured_content is not None
    assert res_s5.structured_content["error_code"] == "invalid-roll-forward-stage"
    assert not (pending_dir / f"{tx_s5}.json").exists()
    _assert_no_pending_files()
    assert not sequence_dir(module, 2).exists()

    # 2. chat confirm_action after .docx TOCTOU modification cleans up staged preview!
    toctou_docx = _make_edited_docx(
        v1_docx, tmp_path / "sync-toctou.docx", include_unverified=False
    )
    staged_toctou = _writer_ok(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(toctou_docx),
            "rollForward": True,
            "stage_preview": True,
        },
    )
    tx_toctou = str(staged_toctou["data"]["tx_id"])
    assert (pending_dir / f"{tx_toctou}.json").is_file()
    _make_edited_docx(v1_docx, toctou_docx, include_unverified=True)
    res_toctou = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": v1_id, "tx_id": tx_toctou},
    )
    assert res_toctou.is_error is True
    assert res_toctou.structured_content is not None
    assert res_toctou.structured_content["error_code"] == "invalid-input"
    assert not (pending_dir / f"{tx_toctou}.json").exists()
    _assert_no_pending_files()
    assert not sequence_dir(module, 2).exists()

    # 3. chat confirm_action with a missing .docx cleans up staged preview!
    vanishing_docx = _make_edited_docx(
        v1_docx, tmp_path / "sync-missing.docx", include_unverified=False
    )
    staged_missing = _writer_ok(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(vanishing_docx),
            "rollForward": True,
            "stage_preview": True,
        },
    )
    tx_missing = str(staged_missing["data"]["tx_id"])
    assert (pending_dir / f"{tx_missing}.json").is_file()
    vanishing_docx.unlink()
    res_missing = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": v1_id, "tx_id": tx_missing},
    )
    assert res_missing.is_error is True
    assert res_missing.structured_content is not None
    assert res_missing.structured_content["error_code"] == "not-found"
    assert not (pending_dir / f"{tx_missing}.json").exists()
    _assert_no_pending_files()
    assert not sequence_dir(module, 2).exists()

    # 4. chat confirm_action on archived-module reopen with empty/invalid .docx cleans up staged
    #    preview, restores archived.json byte-for-byte, and leaves V1 byte-for-byte untouched!
    _writer_ok("essay_project", {"action": "archive", "module": module})
    marker = archived_path(module)
    marker_bytes_before = marker.read_bytes()
    empty_docx = tmp_path / "sync-reopen-empty.docx"
    d_empty = Document()
    d_empty.add_paragraph("Word count: 0")
    d_empty.save(str(empty_docx))
    staged_reopen = _writer_ok(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(empty_docx),
            "rollForward": True,
        },
    )
    assert staged_reopen["data"]["reopen_required"] is True
    tx_reopen = str(staged_reopen["data"]["tx_id"])
    assert (pending_dir / f"{tx_reopen}.json").is_file()
    res_reopen_err = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": v1_id, "tx_id": tx_reopen},
    )
    assert res_reopen_err.is_error is True
    assert res_reopen_err.structured_content is not None
    assert res_reopen_err.structured_content["error_code"] == "invalid-input"
    assert not (pending_dir / f"{tx_reopen}.json").exists()
    _assert_no_pending_files()
    assert is_archived(module) is True
    assert marker.read_bytes() == marker_bytes_before
    assert not sequence_dir(module, 2).exists()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes

    # Unarchive before symlink staging check.
    _writer_ok("essay_project", {"action": "unarchive", "module": module})

    # 5. Symlinked .pending-rollforward refuses with symlink-refused and writes zero files outside!
    outside_dir = tmp_path / "outside-pending"
    outside_dir.mkdir()
    pending_dir.symlink_to(outside_dir)
    res_sym_stage = dispatch_writer_tool(
        "essay_project",
        {"action": "clone", "module": module, "parent": v1_id, "stage_preview": True},
    )
    assert res_sym_stage.is_error is True
    assert res_sym_stage.structured_content is not None
    assert res_sym_stage.structured_content["error_code"] == "symlink-refused"
    assert list(outside_dir.iterdir()) == []

    # Also verify symlinked .pending-rollforward on confirm_action refuses with symlink-refused!
    res_sym_confirm = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": v1_id, "tx_id": tx_s5},
    )
    assert res_sym_confirm.is_error is True
    assert res_sym_confirm.structured_content is not None
    assert res_sym_confirm.structured_content["error_code"] == "symlink-refused"
    assert list(outside_dir.iterdir()) == []
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes


def test_async_elicitation_handles_symlinked_pending_dir_without_uncaught_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Symlinked .pending-rollforward never raises uncaught OSError in dispatch_writer_tool_async:
    non-roll-forward checkpoints (approve_plan) keep working cleanly, and roll-forward actions
    return a structured symlink-refused CallToolResult with zero writes outside."""
    module = "URB9508"
    v1_id, v1_folder, _v1_docx = _compile_v1_via_mcp(tmp_path, monkeypatch, module=module)
    v1_hashes = _snapshot_tree_hashes(v1_folder)

    # Create an active Version 2 at Stage 2 (EVIDENCE_GRAPH, plan not yet approved).
    r2 = _writer_ok(
        "essay_project",
        {"action": "clone", "module": module, "parent": v1_id, "start_stage": "2"},
    )
    v2_id = str(r2["essay_id"])
    assert SequenceStore.open_readonly(v2_id).is_plan_approved() is False

    # Plant a symlink at .pending-rollforward pointing outside the workspace.
    outside_dir = tmp_path / "outside-async-pending"
    outside_dir.mkdir()
    pending_dir = workspace_root() / ".pending-rollforward"
    pending_dir.symlink_to(outside_dir)

    caps = {"elicitation": {"form": {}}}

    async def _run() -> None:
        # 1. Non-roll-forward staged action (approve_plan) via dispatch_writer_tool_async succeeds
        #    cleanly with ZERO uncaught OSError and zero outside writes!
        sess_plan = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_plan = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": v2_id, "stage_preview": True},
            client_capabilities=caps,
            session=sess_plan,
            related_request_id="req-sym-plan",
        )
        assert res_plan.is_error is False
        assert res_plan.structured_content is not None
        assert res_plan.structured_content["data"]["plan_approved"] is True
        assert SequenceStore.open_readonly(v2_id).is_plan_approved() is True
        assert list(outside_dir.iterdir()) == []

        # 2. Roll-forward staged action via dispatch_writer_tool_async returns structured symlink-refused!
        sess_rf = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_rf = await dispatch_writer_tool_async(
            "essay_project",
            {"action": "clone", "module": module, "parent": v1_id},
            client_capabilities=caps,
            session=sess_rf,
            related_request_id="req-sym-rf",
        )
        assert res_rf.is_error is True
        assert res_rf.structured_content is not None
        assert res_rf.structured_content["error_code"] == "symlink-refused"
        assert len(sess_rf.calls) == 0
        assert list(outside_dir.iterdir()) == []
        assert not sequence_dir(module, 3).exists()

        # 3. Even if a roll-forward preview was already staged and .pending-rollforward is THEN
        #    replaced by a symlink before _maybe_resolve_with_elicitation runs, it returns
        #    structured symlink-refused instead of raising uncaught OSError!
        from essay_writer.mcp.server_vnext import _maybe_resolve_with_elicitation

        pending_dir.unlink()
        pre_staged = dispatch_writer_tool(
            "essay_project",
            {"action": "clone", "module": module, "parent": v1_id, "stage_preview": True},
        )
        assert pre_staged.is_error is False
        assert pre_staged.structured_content is not None
        # Swap .pending-rollforward for a symlink to outside_dir before elicitation runs!
        for item in pending_dir.iterdir():
            item.unlink()
        pending_dir.rmdir()
        pending_dir.symlink_to(outside_dir)

        res_swapped = await _maybe_resolve_with_elicitation(
            pre_staged,
            arguments={"action": "clone", "module": module, "parent": v1_id},
            client_capabilities=caps,
            session=sess_rf,
            related_request_id="req-sym-swapped",
        )
        assert res_swapped.is_error is True
        assert res_swapped.structured_content is not None
        assert res_swapped.structured_content["error_code"] == "symlink-refused"
        assert list(outside_dir.iterdir()) == []

    anyio.run(_run)

    # 4. Synchronous confirm_action on a regular SQLite pending_tx (approve_plan) also
    #    keeps working cleanly while .pending-rollforward is symlinked, genuinely flipping
    #    plan_approved from False -> True!
    assert SequenceStore.open_readonly(v2_id).is_plan_approved() is True
    _writer_ok(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": v2_id,
            "thesis_or_purpose": (
                "Cordon pricing works fairly when paired with bus lanes and clear shift-worker exemptions."
            ),
            "nodes": [
                {
                    "claim_id": "C1",
                    "section_id": "sec-intro",
                    "claim_text": "Cordon charges and bus lanes cut peak congestion.",
                    "rhetorical_move": "argument",
                    "evidence_refs": [
                        {"source_id": "S1", "page": "4"},
                        {"source_id": "S2", "page": "12"},
                    ],
                },
                {
                    "claim_id": "C2",
                    "section_id": "sec-equity",
                    "claim_text": "Exemptions and bus funding protect lower-income commuters.",
                    "rhetorical_move": "synthesis",
                    "evidence_refs": [
                        {"source_id": "S3", "page": "205"},
                        {"source_id": "S2", "page": "13"},
                    ],
                },
            ],
        },
    )
    assert SequenceStore.open_readonly(v2_id).is_plan_approved() is False
    staged_plan = _writer_ok(
        "essay_research",
        {"action": "approve_plan", "essay_id": v2_id, "stage_preview": True},
    )
    plan_tx = str(staged_plan["data"]["tx_id"])
    assert SequenceStore.open_readonly(v2_id).is_plan_approved() is False
    confirmed_plan = _writer_ok(
        "essay_draft",
        {"action": "confirm_action", "essay_id": v2_id, "tx_id": plan_tx},
    )
    assert confirmed_plan["ok"] is True
    assert confirmed_plan["data"]["resolution"]["result"]["plan_approved"] is True
    assert SequenceStore.open_readonly(v2_id).is_plan_approved() is True
    assert list(outside_dir.iterdir()) == []
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes


# ---------------------------------------------------------------------------
# 6. Tailored Popup Builder, Antigravity Skill Copy & Instructions Budget
# ---------------------------------------------------------------------------


def test_build_elicitation_request_roll_forward_and_reopen_copy_and_skill_budget() -> None:
    from essay_writer.domain.ir import PendingAction

    rf_pending = PendingAction(
        tx_id="tx-0123456789abcdef",
        action="roll_forward",
        summary="Start Version 2",
        diff_preview="Parent version: URB9506-1 (archived and untouched)",
        base_ir_sha256="a" * 64,
        payload={
            "kind": "roll_forward",
            "module": "URB9506",
            "parent_id": "URB9506-1",
            "parent_num": 1,
            "child_id": "URB9506-2",
            "child_num": 2,
            "from_docx": True,
            "parent_archived": True,
        },
        created_at="2026-07-01T00:00:00+00:00",
    )
    rf_req = build_elicitation_request(rf_pending)
    assert "Version 1" in rf_req["params"]["message"]
    assert "safely archived" in rf_req["params"]["message"]
    rf_props = rf_req["params"]["requestedSchema"]["properties"]
    assert rf_props["decision"]["oneOf"] == [
        {"const": "confirm", "title": "Stage 4 — Verify and revise (Recommended)"},
        {"const": "discard", "title": "Cancel — keep Version 1 as it is"},
    ]
    assert "enum" not in rf_props["decision"]
    assert "enumNames" not in rf_props["decision"]
    assert "other_stage" in rf_props

    reopen_pending = PendingAction(
        tx_id="tx-fedcba9876543210",
        action="reopen_module_roll_forward",
        summary="URB9506 is archived. Confirm to reopen.",
        diff_preview="Version 1 stays permanently archived.",
        base_ir_sha256="a" * 64,
        payload={
            "kind": "reopen_module_roll_forward",
            "module": "URB9506",
            "parent_id": "URB9506-1",
            "parent_num": 1,
            "child_id": "URB9506-2",
            "child_num": 2,
        },
        created_at="2026-07-01T00:00:00+00:00",
    )
    reopen_req = build_elicitation_request(reopen_pending)
    assert reopen_req["params"]["message"].startswith("Reopen Archived Module — URB9506")
    reopen_props = reopen_req["params"]["requestedSchema"]["properties"]
    assert reopen_props["decision"]["oneOf"][0] == {
        "const": "confirm",
        "title": "Reopen URB9506 and start Version 2 (Recommended)",
    }
    assert "enum" not in reopen_props["decision"]
    assert "enumNames" not in reopen_props["decision"]

    # Antigravity skill has exact chat lead-in, exact 2 ask_question choices, and instructions < 6,000 bytes.
    skill_rules = prompt_text("vnext/antigravity_skill.md", "rules")
    assert (
        "Your finished essay (Version 1) is safely archived and won't be changed. "
        "I'll start Version 2 from your edited Word file — choose Stage 4 to check and review "
        "your edits, or type Stage 1 (brief), Stage 2 (sources and plan), or Stage 3 (drafting) in Other."
    ) in skill_rules
    assert "(Recommended) Stage 4 — Verify and revise" in skill_rules
    assert "Cancel — keep Version 1 as it is" in skill_rules
    assert "reopen_archived_module=true" in skill_rules
    assert "fresh_start=true" in skill_rules
    assert "重新做" in skill_rules
    assert (
        "(Recommended) Start Version <N+1> fresh from Stage 2 — Evidence & Plan "
        "(keep brief, voice & research; clear old plan and draft)"
    ) in skill_rules
    assert (
        "Revise existing draft at Stage 4 — Verify & Revise (keep current plan and draft)"
    ) in skill_rules
    assert len(vnext_instructions().encode("utf-8")) < 6000


# ---------------------------------------------------------------------------
# 7. Fresh-Start Roll-Forward MCP Flows, Popups, Reopen, Refusals & Schema
# ---------------------------------------------------------------------------


def test_fresh_start_mcp_clone_refusals_stage_preview_reopen_and_popup_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.domain.ir import PendingAction
    from essay_writer.mcp.schemas import WRITER_TOOL_SPECS

    # Schema exposes fresh_start only on essay_project, not essay_intake.
    proj_spec = next(spec for spec in WRITER_TOOL_SPECS if spec.name == "essay_project")
    intake_spec = next(spec for spec in WRITER_TOOL_SPECS if spec.name == "essay_intake")
    fresh_start_schema = proj_spec.input_schema["properties"]["fresh_start"]
    assert fresh_start_schema["type"] == "boolean"
    assert set(fresh_start_schema) <= {"type", "description"}
    assert (
        isinstance(fresh_start_schema.get("description"), str)
        and fresh_start_schema["description"].strip()
    )
    assert "fresh_start" not in intake_spec.input_schema["properties"]

    module = "URB9610"
    v1_id, v1_folder, v1_docx = _compile_v1_via_mcp(tmp_path, monkeypatch, module=module)
    edited_docx = _make_edited_docx(
        v1_docx, tmp_path / "fresh-refuse.docx", include_unverified=False
    )
    v1_hashes = _snapshot_tree_hashes(v1_folder)

    # 1. Refusals: edited docx aliases, upload_file(rollForward=True), Stages 3-5, non-bool fresh_start.
    for bad_file_args in (
        {"file_path": str(edited_docx)},
        {"source_path": str(edited_docx)},
        {"name": "edited.docx"},
        {"file_path": 123},
        {"source_path": ["a.docx"]},
        {"name": 456},
    ):
        res_file = dispatch_writer_tool(
            "essay_project",
            {
                "action": "clone",
                "module": module,
                "parent": v1_id,
                "fresh_start": True,
                **bad_file_args,
            },
        )
        assert res_file.is_error is True, bad_file_args
        assert res_file.structured_content is not None
        assert res_file.structured_content["error_code"] == "invalid-input"

    res_upload = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(edited_docx),
            "rollForward": True,
            "fresh_start": True,
        },
    )
    assert res_upload.is_error is True
    assert res_upload.structured_content is not None
    assert res_upload.structured_content["error_code"] == "invalid-input"

    for bad_stage in ("3", 3, "4", 4, "5", 5, "revise", "compile"):
        res_stage = dispatch_writer_tool(
            "essay_project",
            {
                "action": "clone",
                "module": module,
                "parent": v1_id,
                "fresh_start": True,
                "start_stage": bad_stage,
            },
        )
        assert res_stage.is_error is True, bad_stage
        assert res_stage.structured_content is not None
        assert res_stage.structured_content["error_code"] == "invalid-roll-forward-stage"

    from essay_writer.engine.roll_forward import execute_roll_forward_payload

    with pytest.raises(ValueError, match="fresh_start must be a boolean"):
        execute_roll_forward_payload(
            {
                "kind": "roll_forward",
                "module": module,
                "parent_id": v1_id,
                "fresh_start": "false",
                "target_stage": 2,
            }
        )

    assert not sequence_dir(module, 2).exists()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes

    # 2. Direct clone(fresh_start=True) runs straight to Stage 2 (even if client supports elicitation!).
    caps = {"elicitation": {"form": {}}}
    r2 = _writer_ok(
        "essay_project",
        {"action": "clone", "module": module, "parent": v1_id, "fresh_start": True},
    )
    assert r2["essay_id"] == f"{module}-2"
    assert r2["phase"] == "EVIDENCE_GRAPH"
    assert r2["data"]["roll_forward"]["fresh_start"] is True
    assert "fresh" in r2["summary"].casefold()
    assert "stage 2" in r2["summary"].casefold()
    assert "provenance" in r2["summary"].casefold()

    # 3. stage_preview=True stages fresh-start roll_forward elicitation copy, confirms Stage 2 / Stage 1, refuses Stage 3/4.
    async def _run_stage_preview() -> None:
        sess_preview = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_prev_s2 = await dispatch_writer_tool_async(
            "essay_project",
            {
                "action": "clone",
                "module": module,
                "parent": v1_id,
                "fresh_start": True,
                "stage_preview": True,
            },
            client_capabilities=caps,
            session=sess_preview,
        )
        assert res_prev_s2.is_error is False
        assert res_prev_s2.structured_content is not None
        assert res_prev_s2.structured_content["essay_id"] == f"{module}-3"
        assert res_prev_s2.structured_content["phase"] == "EVIDENCE_GRAPH"
        assert len(sess_preview.calls) == 1
        props_s2 = sess_preview.calls[0]["requested_schema"]["properties"]
        assert (
            props_s2["decision"]["oneOf"][0]["title"] == "Stage 2 — Evidence and plan (Recommended)"
        )
        assert props_s2["decision"]["oneOf"][1]["title"] == "Cancel — keep Version 1 as it is"
        assert "Stage 1" in props_s2["other_stage"]["description"]

        sess_s1 = _FakeElicitSession(
            response=types.ElicitResult(
                action="accept", content={"decision": "confirm", "other_stage": "1"}
            )
        )
        res_prev_s1 = await dispatch_writer_tool_async(
            "essay_project",
            {
                "action": "clone",
                "module": module,
                "parent": v1_id,
                "fresh_start": True,
                "stage_preview": True,
            },
            client_capabilities=caps,
            session=sess_s1,
        )
        assert res_prev_s1.is_error is False
        assert res_prev_s1.structured_content is not None
        assert res_prev_s1.structured_content["essay_id"] == f"{module}-4"
        assert res_prev_s1.structured_content["phase"] == "INGEST_CONTRACT"

        for bad_override in ("3", "4"):
            sess_bad = _FakeElicitSession(
                response=types.ElicitResult(
                    action="accept",
                    content={"decision": "confirm", "other_stage": bad_override},
                )
            )
            res_bad = await dispatch_writer_tool_async(
                "essay_project",
                {
                    "action": "clone",
                    "module": module,
                    "parent": v1_id,
                    "fresh_start": True,
                    "stage_preview": True,
                },
                client_capabilities=caps,
                session=sess_bad,
            )
            assert res_bad.is_error is True, bad_override
            assert res_bad.structured_content is not None
            assert res_bad.structured_content["error_code"] == "invalid-roll-forward-stage"

        assert not sequence_dir(module, 5).exists()

        # 4. Manually archived module stages reopen_module_roll_forward with fresh_start=True.
        _writer_ok("essay_project", {"action": "archive", "module": module})
        assert is_archived(module) is True
        marker = archived_path(module)
        marker_bytes = marker.read_bytes()

        for bad_override in ("3", "4"):
            sess_reopen_bad = _FakeElicitSession(
                response=types.ElicitResult(
                    action="accept",
                    content={"decision": "confirm", "other_stage": bad_override},
                )
            )
            res_rb = await dispatch_writer_tool_async(
                "essay_project",
                {
                    "action": "clone",
                    "module": module,
                    "parent": v1_id,
                    "fresh_start": True,
                },
                client_capabilities=caps,
                session=sess_reopen_bad,
            )
            assert res_rb.is_error is True
            assert res_rb.structured_content is not None
            assert res_rb.structured_content["error_code"] == "invalid-roll-forward-stage"
            assert is_archived(module) is True
            assert marker.read_bytes() == marker_bytes
            assert not sequence_dir(module, 5).exists()

        sess_reopen_s1 = _FakeElicitSession(
            response=types.ElicitResult(
                action="accept", content={"decision": "confirm", "other_stage": "1"}
            )
        )
        res_ro = await dispatch_writer_tool_async(
            "essay_project",
            {
                "action": "clone",
                "module": module,
                "parent": v1_id,
                "fresh_start": True,
            },
            client_capabilities=caps,
            session=sess_reopen_s1,
        )
        assert res_ro.is_error is False
        assert res_ro.structured_content is not None
        assert res_ro.structured_content["essay_id"] == f"{module}-5"
        assert res_ro.structured_content["phase"] == "INGEST_CONTRACT"
        assert res_ro.structured_content["data"]["reopened_module"] is True
        assert is_archived(module) is False
        reopen_props = sess_reopen_s1.calls[0]["requested_schema"]["properties"]
        assert reopen_props["decision"]["oneOf"] == [
            {"const": "confirm", "title": f"Reopen {module} and start Version 5 (Recommended)"},
            {"const": "discard", "title": f"Cancel — keep {module} and Version 1 archived"},
        ]
        assert (
            "to keep the selected stage (Stage 1 or Stage 2; brief and voice stay as-is on Stage 2)"
            in reopen_props["other_stage"]["description"]
        )
        assert "fresh start" in reopen_props["other_stage"]["description"].casefold()

    anyio.run(_run_stage_preview)

    # 5. Popup copy unit check for fresh_start Stage 1 and Stage 2.
    s1_pending = PendingAction(
        tx_id="tx-1111111111111111",
        action="roll_forward",
        summary="Start Version 2 fresh",
        diff_preview="Fresh start Stage 1",
        base_ir_sha256="a" * 64,
        payload={
            "kind": "roll_forward",
            "module": module,
            "parent_id": v1_id,
            "parent_num": 1,
            "child_id": f"{module}-2",
            "child_num": 2,
            "target_stage": 1,
            "fresh_start": True,
            "from_docx": False,
            "parent_archived": True,
        },
        created_at="2026-07-01T00:00:00+00:00",
    )
    s1_req = build_elicitation_request(s1_pending)
    assert "Stage 1" in s1_req["params"]["message"]
    s1_props = s1_req["params"]["requestedSchema"]["properties"]
    assert s1_props["decision"]["oneOf"][1]["title"] == "Cancel — keep Version 1 as it is"
    assert "Stage 2" in s1_props["other_stage"]["description"]

    # Tampered string fresh_start is treated as non-fresh-start; bool target_stage=True falls back to Stage 2.
    tampered_str_pending = PendingAction(
        tx_id="tx-2222222222222222",
        action="roll_forward",
        summary="Tampered fresh_start",
        diff_preview="Tampered payload",
        base_ir_sha256="a" * 64,
        payload={
            "kind": "roll_forward",
            "module": module,
            "parent_id": v1_id,
            "parent_num": 1,
            "child_id": f"{module}-2",
            "child_num": 2,
            "target_stage": 2,
            "fresh_start": "false",
            "from_docx": False,
            "parent_archived": True,
        },
        created_at="2026-07-01T00:00:00+00:00",
    )
    tampered_str_req = build_elicitation_request(tampered_str_pending)
    assert tampered_str_req["params"]["requestedSchema"]["properties"]["decision"]["oneOf"][0][
        "title"
    ] == ("Stage 4 — Verify and revise (Recommended)")

    bool_stage_pending = PendingAction(
        tx_id="tx-3333333333333333",
        action="roll_forward",
        summary="Bool target_stage",
        diff_preview="Bool stage payload",
        base_ir_sha256="a" * 64,
        payload={
            "kind": "roll_forward",
            "module": module,
            "parent_id": v1_id,
            "parent_num": 1,
            "child_id": f"{module}-2",
            "child_num": 2,
            "target_stage": True,
            "fresh_start": True,
            "from_docx": False,
            "parent_archived": True,
        },
        created_at="2026-07-01T00:00:00+00:00",
    )
    bool_stage_req = build_elicitation_request(bool_stage_pending)
    assert bool_stage_req["params"]["requestedSchema"]["properties"]["decision"]["oneOf"][0][
        "title"
    ] == ("Stage 2 — Evidence and plan (Recommended)")
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes


@pytest.mark.parametrize(
    "bad_bool",
    ["true", "false", "yes", "no", "1", "0", "", "maybe", 1, 0, 2],
)
def test_fresh_start_rejects_non_boolean_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_bool: Any,
) -> None:
    module = "URB9611"
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    v1_id = f"{module}-1"
    SequenceStore(v1_id).initialize()
    res = dispatch_writer_tool(
        "essay_project",
        {
            "action": "clone",
            "module": module,
            "parent": v1_id,
            "fresh_start": bad_bool,
        },
    )
    assert res.is_error is True, repr(bad_bool)
    assert res.structured_content is not None
    assert res.structured_content["error_code"] == "invalid-input"
    assert not sequence_dir(module, 2).exists()


def test_roll_forward_preview_sanitizes_edited_docx_filename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine.roll_forward import RollForwardPlan
    from essay_writer.mcp import common as mcp_common

    module = "URB9612"
    v1_id, v1_folder, v1_docx = _compile_v1_via_mcp(tmp_path, monkeypatch, module=module)
    v1_hashes = _snapshot_tree_hashes(v1_folder)

    # 1. End-to-end check with a real .docx whose filename contains bidi/control/tag chars.
    prefix = (
        "essay\u200f\u202e\u2066\U000e0041-"
        if sys.platform == "win32"
        else "essay\x07\x0b\x1f\u200f\u202e\u2066\U000e0041-"
    )
    dirty_real_name = prefix + ("A" * 100) + ".docx"
    dirty_real_path = tmp_path / dirty_real_name
    dirty_real_path.write_bytes(v1_docx.read_bytes())

    e2e_res = _writer_ok(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "file_path": str(dirty_real_path),
            "rollForward": True,
            "stage_preview": True,
        },
    )
    e2e_preview = str(e2e_res["data"]["confirmation"]["pending"]["diff_preview"])
    file_lines = [
        line for line in e2e_preview.splitlines() if line.startswith("Edited Word file: ")
    ]
    assert len(file_lines) == 1
    e2e_shown = file_lines[0].removeprefix("Edited Word file: ")
    assert len(e2e_shown) <= 80
    for forbidden in ("\x07", "\x0b", "\x1f", "\u200f", "\u202e", "\u2066", "\U000e0041"):
        assert forbidden not in e2e_preview

    # 2. Direct handle_roll_forward_request check covering newline/CR spoofing for BOTH
    #    normal roll_forward and reopen_module_roll_forward preview paths.
    spoofed_name = (
        "draft\nFake line: approved\r\x07\x0b\x1f\u200f\u202e\u2066\U000e0041-"
        + ("B" * 100)
        + ".docx"
    )
    for is_mod_archived in (False, True):
        plan = RollForwardPlan(
            module=module,
            parent_num=1,
            parent_id=v1_id,
            child_num=2,
            child_id=f"{module}-2",
            target_stage=4,
            stage_label="Verify and revise",
            has_explicit_start_stage=False,
            edited_docx_path=Path(spoofed_name),
            edited_docx_sha256="a" * 64,
            parent_ir_sha256="b" * 64,
            parent_archived=True,
            parent_phase="COMPLETE",
            module_archived=is_mod_archived,
            fresh_start=False,
        )
        monkeypatch.setattr(mcp_common, "prepare_roll_forward_plan", lambda _p=plan, **_kw: _p)
        res = mcp_common.handle_roll_forward_request(
            "essay_project",
            "clone",
            {"module": module, "parent": v1_id, "stage_preview": True},
            client_capabilities=None,
            require_docx=False,
            require_module=True,
        )
        assert res.is_error is False
        assert res.structured_content is not None
        diff_preview = str(
            res.structured_content["data"]["confirmation"]["pending"]["diff_preview"]
        )
        assert not any(line.startswith("Fake line:") for line in diff_preview.splitlines()), (
            f"newline spoofing leaked (archived={is_mod_archived}): {diff_preview!r}"
        )
        preview_file_lines = [
            line for line in diff_preview.splitlines() if line.startswith("Edited Word file: ")
        ]
        assert len(preview_file_lines) == 1
        shown_name = preview_file_lines[0].removeprefix("Edited Word file: ")
        assert len(shown_name) <= 80
        assert shown_name.endswith("...")
        for forbidden in ("\x07", "\x0b", "\x1f", "\r", "\u200f", "\u202e", "\u2066", "\U000e0041"):
            assert forbidden not in diff_preview

    assert _snapshot_tree_hashes(v1_folder) == v1_hashes
