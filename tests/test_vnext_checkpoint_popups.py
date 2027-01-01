"""Tests for native MCP Form Elicitation popups on Student Stops 1, 3, and 4."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import anyio
import pytest
from helpers import make_standard_pdf, setup_workspace
from mcp import types

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    PendingAction,
    RubricRow,
    WordBand,
)
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.fsm import Phase, compute_phase, resume_status, skip_micro_writing_sheet
from essay_writer.mcp.confirm_mw import stage_pending_action
from essay_writer.mcp.elicitation import build_elicitation_request
from essay_writer.mcp.server_vnext import (
    WRITER_TOOL_SPECS,
    dispatch_reviewer_tool,
    dispatch_writer_tool,
    dispatch_writer_tool_async,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _plant_pdfs(folder: Path) -> None:
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak traffic fell 18 percent in the inner charging zone.",
                ],
                ["13", "Bus lane travel times improved across central corridors."],
            ]
        )
    )
    (sources_dir / "jones-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "5",
                    "Rural Commuter Equity Impacts",
                    "Outer commuters without rail faced higher weekly fares.",
                ],
                ["6", "Targeted bus rebates reduced regressive commuter costs."],
            ]
        )
    )


def _seed_project(
    root: Path,
    *,
    module: str = "URB7080",
    number: int = 1,
) -> tuple[str, Path, SequenceStore, AssignmentContract, ClaimGraph]:
    del root
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_pdfs(folder)
    store = SequenceStore(seq_id)

    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does urban congestion pricing reduce emissions fairly?",
        word_band=WordBand(min_words=20, max_words=2000, target_words=1200),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(("Module", module), ("Title", "Urban Congestion Pricing")),
        ),
        required_headings=("Introduction", "Equity Analysis"),
        rubric_criteria=(
            RubricRow(
                criterion="Critical synthesis",
                weight_percent=100.0,
                top_band_description="Balances empirical findings with commuter equity.",
            ),
        ),
        gather_floor=2,
    )
    store.save_contract(contract, actor="student")

    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing in Practice",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                    journal="Transport Policy",
                    volume="128",
                    issue="2",
                    pages="12-13",
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Rural Commuter Equity Impacts",
                    authors=("Jones, A.",),
                    year="2024",
                    locator="sources/jones-2024.pdf",
                    journal="Journal of Transport Geography",
                    volume="114",
                    issue="1",
                    pages="5-6",
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")

    graph = ClaimGraph(
        thesis_or_purpose="Cordon charges cut peak traffic quickly when paired with rural bus rebates.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Inner-city road pricing lowers rush-hour car volume.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
            ClaimNode(
                claim_id="c2",
                section_id="sec-2",
                claim_text="Outer commuters need bus rebates to avoid regressive fares.",
                rhetorical_move="counter_evidence",
                evidence_refs=(EvidenceSpanRef(source_id="S2", page="5"),),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    return seq_id, folder, store, contract, graph


def _draft_and_pass_review(seq_id: str) -> None:
    res1 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "title": "Urban Congestion Pricing",
            "actor": "assistant",
            "body_markdown": (
                "Inner-city road pricing cuts peak traffic and frees space for buses [@S1, p. 12]. "
                "Central junctions move faster during morning rush hours [@S1, p. 13]."
            ),
        },
    )
    assert res1.is_error is False, res1

    res2 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-2",
            "heading": "Equity Analysis",
            "actor": "assistant",
            "body_markdown": (
                "Outer commuters without rail links pay more each week when buses stay infrequent [@S2, p. 5]. "
                "Targeted bus rebates lower that burden for lower-income workers [@S2, p. 6]."
            ),
        },
    )
    assert res2.is_error is False, res2

    rev_inspect = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert rev_inspect.is_error is False, rev_inspect
    assert rev_inspect.structured_content is not None
    rev = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": rev_inspect.structured_content["data"]["ir_sha256"],
            "passed": True,
            "examiner_summary": "The draft balances empirical findings against commuter equity.",
            "rubric_rows": [
                {
                    "criterion": "Critical synthesis",
                    "feedback": "Balances empirical findings with commuter equity.",
                }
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
                for t in rev_inspect.structured_content["data"]["required_disposition_targets"]
            ],
        },
    )
    assert rev.is_error is False, rev
    assert rev.structured_content is not None
    assert rev.structured_content["data"]["verdict"]["passed"] is True


def _tool_spec(name: str) -> types.Tool:
    for spec in WRITER_TOOL_SPECS:
        if spec.name == name:
            return spec
    raise AssertionError(f"Unknown writer tool: {name}")


def _json_type_matches(value: Any, schema_type: str | list[str]) -> bool:
    if isinstance(schema_type, list):
        return any(_json_type_matches(value, t) for t in schema_type)
    if schema_type == "null":
        return value is None
    if schema_type == "boolean":
        return isinstance(value, bool)
    if schema_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if schema_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if schema_type == "string":
        return isinstance(value, str)
    if schema_type == "array":
        return isinstance(value, list)
    if schema_type == "object":
        return isinstance(value, dict)
    return False


def _assert_output_schema(tool_name: str, result: types.CallToolResult) -> dict[str, Any]:
    spec = _tool_spec(tool_name)
    dumped = result.model_dump(by_alias=True, exclude_none=False)
    assert isinstance(dumped["content"], list) and dumped["content"]
    assert dumped["content"][0]["type"] == "text"
    assert isinstance(dumped["content"][0]["text"], str) and dumped["content"][0]["text"].strip()
    sc = result.structured_content
    assert isinstance(sc, dict)
    schema = spec.output_schema
    assert isinstance(schema, dict)
    for req in schema.get("required", ()):
        assert req in sc, f"Missing required key {req!r} in {tool_name} structured output"
    props = schema.get("properties", {})
    for key, prop_schema in props.items():
        if key in sc and "type" in prop_schema:
            assert _json_type_matches(sc[key], prop_schema["type"]), (
                f"Key {key!r} value {sc[key]!r} does not match schema type {prop_schema['type']!r}"
            )
    return sc


class _FakeElicitSession:
    def __init__(
        self,
        *,
        response: types.ElicitResult | None = None,
        raise_exc: Exception | None = None,
    ) -> None:
        self.response = response
        self.raise_exc = raise_exc
        self.calls: list[dict[str, Any]] = []

    async def elicit_form(
        self,
        message: str,
        requested_schema: dict[str, Any],
        related_request_id: Any = None,
    ) -> types.ElicitResult:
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


# ---------------------------------------------------------------------------
# 1. Tailored checkpoint copy in build_elicitation_request
# ---------------------------------------------------------------------------


def test_build_elicitation_request_checkpoint_copy_and_defaults() -> None:
    cases = [
        (
            "approve_plan",
            "Checkpoint 1 — Approve Essay Plan",
            "Plan approval",
            "Approve this essay plan to unlock drafting, or decline to make changes first.",
            ["Approve plan and start drafting", "Not yet — request changes"],
            "Optional feedback or requested changes to the plan.",
        ),
        (
            "writing_sheet_skip",
            "Checkpoint 3 — Micro Writing Sheet",
            "Writing style sheet",
            "Skip the short Micro Writing Sheet and start drafting now, or cancel to fill one out first.",
            ["Skip writing sheet and start drafting", "Cancel — fill writing sheet first"],
            "Optional reason or voice preference.",
        ),
        (
            "approve_draft",
            "Checkpoint 4 — Final Draft Approval",
            "Final draft approval",
            "Approve this AI-reviewed draft to create your final Word file, or decline to request revisions.",
            ["Approve final draft for Word export", "Not yet — request revisions"],
            "Optional revision note if you want changes first.",
        ),
        (
            "delete_project",
            "Delete Essay",
            "Delete confirmation",
            "Permanently delete this essay project, or cancel to keep it.",
            ["Permanently delete essay", "Cancel — keep essay"],
            "Optional note.",
        ),
        (
            "delete_module",
            "Delete Module",
            "Delete module confirmation",
            "Permanently delete this entire module and all its unarchived versions, or cancel to keep it.",
            ["Permanently delete module", "Cancel — keep module"],
            "Optional note.",
        ),
        (
            "restore_backup",
            "Restore Backup Snapshot",
            "Restore confirmation",
            (
                "Restore this saved backup snapshot and overwrite your current draft state, "
                "or cancel to keep your current draft."
            ),
            ["Restore backup (overwrite current draft)", "Cancel — keep current draft"],
            "Optional note.",
        ),
    ]
    for action, header, title, desc, enum_names, note_desc in cases:
        pending = PendingAction(
            tx_id=f"tx-{action}",
            action=action,
            summary=f"Summary for {action}",
            diff_preview="Preview body line",
            base_ir_sha256="",
            payload={"kind": action},
            created_at="2026-07-01T00:00:00+00:00",
        )
        req = build_elicitation_request(pending)
        params = req["params"]
        assert params["mode"] == "form"
        assert params["message"].startswith(header)
        assert f"Summary for {action}" in params["message"]
        assert "Preview body line" in params["message"]
        props = params["requestedSchema"]["properties"]
        assert props["decision"]["title"] == title
        assert props["decision"]["description"] == desc
        assert "enum" not in props["decision"]
        assert "enumNames" not in props["decision"]
        assert props["decision"]["oneOf"] == [
            {"const": "confirm", "title": enum_names[0]},
            {"const": "discard", "title": enum_names[1]},
        ]
        assert props["note"]["description"] == note_desc

        # Also verify empty diff_preview still starts with header.
        pending_no_preview = PendingAction(
            tx_id=f"tx-{action}-empty",
            action=action,
            summary=f"Summary for {action}",
            diff_preview="",
            base_ir_sha256="",
            payload={"kind": action},
            created_at="2026-07-01T00:00:00+00:00",
        )
        req_empty = build_elicitation_request(pending_no_preview)
        assert req_empty["params"]["message"] == f"{header}\n\nSummary for {action}"

    # Non-checkpoint save actions retain original generic copy.
    for other_action in ("commit_section", "custom_action"):
        pending_other = PendingAction(
            tx_id=f"tx-{other_action}",
            action=other_action,
            summary=f"Other {other_action}",
            diff_preview="Diff excerpt",
            base_ir_sha256="",
            payload={"kind": other_action},
            created_at="2026-07-01T00:00:00+00:00",
        )
        req_other = build_elicitation_request(pending_other)
        assert req_other["params"]["message"] == f"Other {other_action}\n\nDiff excerpt"
        props = req_other["params"]["requestedSchema"]["properties"]
        assert props["decision"]["title"] == "Decision"
        assert "enum" not in props["decision"]
        assert "enumNames" not in props["decision"]
        assert props["decision"]["oneOf"] == [
            {"const": "confirm", "title": "Confirm and save"},
            {"const": "discard", "title": "Discard preview"},
        ]
        assert props["note"]["description"] == "Optional note or brief edit instruction."


# ---------------------------------------------------------------------------
# 2. Automatic live popup checkpoints on Stops 1, 3, and 4 (no stage_preview)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "caps",
    [
        {"elicitation": {"form": {}}},
        {"_meta": {types.CLIENT_CAPABILITIES_META_KEY: {"elicitation": {"form": {}}}}},
    ],
    ids=["mcp-2025-11-25", "mcp-2026-07-28"],
)
def test_auto_popup_checkpoints_confirm_flow_without_stage_preview(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caps: dict[str, Any],
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7081", number=1)

    async def _run() -> None:
        # Stop 1: approve_plan opens Checkpoint 1 popup automatically (no stage_preview).
        sess_plan = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_plan = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_plan,
            related_request_id="req-stop1",
        )
        assert res_plan.is_error is False
        sc_plan = _assert_output_schema("essay_research", res_plan)
        assert len(sess_plan.calls) == 1
        assert sess_plan.calls[0]["message"].startswith("Checkpoint 1 — Approve Essay Plan")
        assert sess_plan.calls[0]["requested_schema"]["properties"]["decision"]["oneOf"] == [
            {"const": "confirm", "title": "Approve plan and start drafting"},
            {"const": "discard", "title": "Not yet — request changes"},
        ]
        assert sc_plan["phase"] == "MICRO_SHEET_AND_DRAFTING"
        assert sc_plan["data"]["staged"] is False
        assert sc_plan["data"]["elicitation_resolved"] is True
        assert sc_plan["data"]["plan_approved"] is True
        assert isinstance(sc_plan["data"]["plan_approved_sha256"], str)
        assert sc_plan["data"]["recommended_sheet_points"] == 2
        assert store.is_plan_approved() is True
        assert store.list_pending_tx() == []

        # Stop 3: writing_sheet_skip opens Checkpoint 3 popup automatically; note becomes skip reason.
        sess_skip = _FakeElicitSession(
            response=types.ElicitResult(
                action="accept",
                content={"decision": "confirm", "note": "Prefer plain direct tone"},
            )
        )
        res_skip = await dispatch_writer_tool_async(
            "essay_draft",
            {"action": "writing_sheet_skip", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_skip,
            related_request_id="req-stop3",
        )
        assert res_skip.is_error is False
        sc_skip = _assert_output_schema("essay_draft", res_skip)
        assert len(sess_skip.calls) == 1
        assert sess_skip.calls[0]["message"].startswith("Checkpoint 3 — Micro Writing Sheet")
        assert sess_skip.calls[0]["requested_schema"]["properties"]["decision"]["oneOf"] == [
            {"const": "confirm", "title": "Skip writing sheet and start drafting"},
            {"const": "discard", "title": "Cancel — fill writing sheet first"},
        ]
        assert sc_skip["data"]["staged"] is False
        assert sc_skip["data"]["elicitation_resolved"] is True
        assert sc_skip["data"]["writing_sheet_status"] == "skipped"
        assert sc_skip["data"]["student_note"] == "Prefer plain direct tone"
        assert store.get_writing_sheet_status() == "skipped"
        assert store.list_pending_tx() == []
        assert any(
            ev["event_type"] == "writing_sheet_skipped"
            and "Prefer plain direct tone" in ev["summary"]
            for ev in store.list_provenance()
        )

        # Drafting is now unlocked.
        res_next = dispatch_writer_tool(
            "essay_draft", {"action": "next_section", "essay_id": seq_id}
        )
        assert res_next.is_error is False
        _draft_and_pass_review(seq_id)

        # Stop 4: approve_draft opens Checkpoint 4 popup automatically (no stage_preview).
        sess_draft = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_draft = await dispatch_writer_tool_async(
            "essay_compile",
            {"action": "approve_draft", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_draft,
            related_request_id="req-stop4",
        )
        assert res_draft.is_error is False
        sc_draft = _assert_output_schema("essay_compile", res_draft)
        assert len(sess_draft.calls) == 1
        assert sess_draft.calls[0]["message"].startswith("Checkpoint 4 — Final Draft Approval")
        assert sess_draft.calls[0]["requested_schema"]["properties"]["decision"]["oneOf"] == [
            {"const": "confirm", "title": "Approve final draft for Word export"},
            {"const": "discard", "title": "Not yet — request revisions"},
        ]
        assert sc_draft["phase"] == "COMPILE"
        assert sc_draft["data"]["staged"] is False
        assert sc_draft["data"]["elicitation_resolved"] is True
        assert sc_draft["data"]["ready"] is True
        assert sc_draft["data"]["student_approved"] is True
        assert sc_draft["data"]["draft_approved_for_compile"] is True
        assert isinstance(sc_draft["data"]["ir_sha256"], str)
        assert store.is_draft_approved_for_compile() is True
        assert store.list_pending_tx() == []

        # Final Word compile now succeeds.
        res_compile = dispatch_writer_tool(
            "essay_compile", {"action": "compile", "essay_id": seq_id}
        )
        assert res_compile.is_error is False

    anyio.run(_run)


# ---------------------------------------------------------------------------
# 3. Decline, Cancel, and Accept-Discard with student_note across Stops 1, 3, 4
# ---------------------------------------------------------------------------


def test_auto_popup_checkpoints_decline_cancel_and_discard_with_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7082", number=1)
    caps = {"elicitation": {"form": {}}}

    async def _run() -> None:
        # Stop 1 decline -> plan stays unapproved, pending_tx cleared, honest status field.
        sess_decline = _FakeElicitSession(response=types.ElicitResult(action="decline"))
        res1_dec = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_decline,
        )
        assert res1_dec.is_error is False
        sc1_dec = _assert_output_schema("essay_research", res1_dec)
        assert sc1_dec["data"]["elicitation_resolved"] is True
        assert sc1_dec["data"]["decision"] == "discard"
        assert sc1_dec["data"]["plan_approved"] is False
        assert store.is_plan_approved() is False
        assert store.list_pending_tx() == []

        # Stop 1 accept + discard + note -> preserves student_note and stays unapproved.
        sess_disc_note = _FakeElicitSession(
            response=types.ElicitResult(
                action="accept",
                content={"decision": "discard", "note": "Add a section on bus funding"},
            )
        )
        res1_note = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_disc_note,
        )
        assert res1_note.is_error is False
        sc1_note = _assert_output_schema("essay_research", res1_note)
        assert sc1_note["data"]["plan_approved"] is False
        assert sc1_note["data"]["student_note"] == "Add a section on bus funding"
        assert store.is_plan_approved() is False
        assert store.list_pending_tx() == []

        # Approve plan so we can test Stop 3 cancel & decline.
        store.approve_plan(actor="student")

        sess_cancel = _FakeElicitSession(response=types.ElicitResult(action="cancel"))
        res3_cancel = await dispatch_writer_tool_async(
            "essay_draft",
            {"action": "writing_sheet_skip", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_cancel,
        )
        assert res3_cancel.is_error is False
        sc3_cancel = _assert_output_schema("essay_draft", res3_cancel)
        assert sc3_cancel["data"]["decision"] == "discard"
        assert sc3_cancel["data"]["writing_sheet_status"] == "pending"
        assert store.get_writing_sheet_status() == "pending"
        assert store.list_pending_tx() == []

        # next_section stays gated on writing-sheet-required.
        res_blocked = dispatch_writer_tool(
            "essay_draft", {"action": "next_section", "essay_id": seq_id}
        )
        assert res_blocked.is_error is True
        assert res_blocked.structured_content is not None
        assert res_blocked.structured_content["error_code"] == "writing-sheet-required"

        # Skip writing sheet, draft, and pass review to test Stop 4 decline & discard+note.
        skip_micro_writing_sheet(store)
        _draft_and_pass_review(seq_id)

        sess_stop4_cancel = _FakeElicitSession(response=types.ElicitResult(action="cancel"))
        res4_cancel = await dispatch_writer_tool_async(
            "essay_compile",
            {"action": "approve_draft", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_stop4_cancel,
        )
        assert res4_cancel.is_error is False
        sc4_cancel = _assert_output_schema("essay_compile", res4_cancel)
        assert sc4_cancel["data"]["decision"] == "discard"
        assert sc4_cancel["data"]["student_approved"] is False
        assert sc4_cancel["data"]["draft_approved_for_compile"] is False
        assert sc4_cancel["data"]["ready"] is False
        assert store.is_draft_approved_for_compile() is False
        assert store.list_pending_tx() == []

        sess_stop4_note = _FakeElicitSession(
            response=types.ElicitResult(
                action="accept",
                content={"decision": "discard", "note": "Tighten the opening sentence"},
            )
        )
        res4_note = await dispatch_writer_tool_async(
            "essay_compile",
            {"action": "approve_draft", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_stop4_note,
        )
        assert res4_note.is_error is False
        sc4_note = _assert_output_schema("essay_compile", res4_note)
        assert sc4_note["data"]["student_approved"] is False
        assert sc4_note["data"]["ready"] is False
        assert sc4_note["data"]["student_note"] == "Tighten the opening sentence"
        assert store.is_draft_approved_for_compile() is False

        # Compile stays blocked with student-approval-required.
        res_comp_blocked = dispatch_writer_tool(
            "essay_compile", {"action": "compile", "essay_id": seq_id}
        )
        assert res_comp_blocked.is_error is True
        assert res_comp_blocked.structured_content is not None
        assert res_comp_blocked.structured_content["error_code"] == "student-approval-required"

    anyio.run(_run)


# ---------------------------------------------------------------------------
# 4. Transport error and session=None -> durable chat_fallback + confirm_action
# ---------------------------------------------------------------------------


def test_auto_popup_checkpoints_transport_error_and_no_session_chat_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7083", number=1)
    caps = {"elicitation": {"form": {}}}

    async def _run() -> None:
        # Stop 1: transport error -> preserves pending_tx, returns chat_fallback.
        sess_err = _FakeElicitSession(raise_exc=RuntimeError("elicitation transport closed"))
        res1 = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_err,
        )
        assert res1.is_error is False
        sc1 = _assert_output_schema("essay_research", res1)
        assert sc1["data"]["staged"] is True
        assert sc1["data"]["confirmation"]["mode"] == "chat_fallback"
        assert sc1["data"]["confirmation"]["fallback_reason"] == "elicitation_error"
        tx1 = sc1["data"]["tx_id"]
        assert store.load_pending_tx(tx1) is not None
        assert store.is_plan_approved() is False

        res1_confirm = dispatch_writer_tool(
            "essay_draft", {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx1}
        )
        assert res1_confirm.is_error is False
        _assert_output_schema("essay_draft", res1_confirm)
        assert store.is_plan_approved() is True

        # Stop 3: session=None -> preserves pending_tx, returns chat_fallback.
        res3 = await dispatch_writer_tool_async(
            "essay_draft",
            {"action": "writing_sheet_skip", "essay_id": seq_id, "reason": "No time"},
            client_capabilities=caps,
            session=None,
        )
        assert res3.is_error is False
        sc3 = _assert_output_schema("essay_draft", res3)
        assert sc3["data"]["staged"] is True
        assert sc3["data"]["confirmation"]["mode"] == "chat_fallback"
        assert sc3["data"]["confirmation"]["fallback_reason"] == "no_session"
        tx3 = sc3["data"]["tx_id"]
        assert store.load_pending_tx(tx3) is not None
        assert store.get_writing_sheet_status() == "pending"

        res3_confirm = dispatch_writer_tool(
            "essay_draft", {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx3}
        )
        assert res3_confirm.is_error is False
        _assert_output_schema("essay_draft", res3_confirm)
        assert store.get_writing_sheet_status() == "skipped"

        # Stop 4: transport error -> preserves pending_tx, returns chat_fallback, then confirm_action unlocks compile.
        _draft_and_pass_review(seq_id)
        sess_err4 = _FakeElicitSession(raise_exc=RuntimeError("host busy"))
        res4 = await dispatch_writer_tool_async(
            "essay_compile",
            {"action": "approve_draft", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_err4,
        )
        assert res4.is_error is False
        sc4 = _assert_output_schema("essay_compile", res4)
        assert sc4["data"]["staged"] is True
        assert sc4["data"]["confirmation"]["mode"] == "chat_fallback"
        tx4 = sc4["data"]["tx_id"]
        assert store.load_pending_tx(tx4) is not None
        assert store.is_draft_approved_for_compile() is False

        res4_confirm = dispatch_writer_tool(
            "essay_draft", {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx4}
        )
        assert res4_confirm.is_error is False
        _assert_output_schema("essay_draft", res4_confirm)
        assert store.is_draft_approved_for_compile() is True
        assert compute_phase(store) is Phase.COMPILE

    anyio.run(_run)


# ---------------------------------------------------------------------------
# 5. Stale-plan guard (save_claim_graph / save_contract invalidates staged preview)
# ---------------------------------------------------------------------------


def test_stale_plan_preview_refused_after_claim_graph_or_contract_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, contract, graph = _seed_project(root, module="URB7084", number=1)

    # 5a. Stage approve_plan, edit claim graph, then attempt confirm_action -> refused!
    res_stage1 = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
    )
    assert res_stage1.is_error is False
    tx1 = res_stage1.structured_content["data"]["tx_id"]  # type: ignore[index]

    edited_graph = ClaimGraph(
        thesis_or_purpose="Changed thesis after preview was staged.",
        nodes=graph.nodes,
    )
    store.save_claim_graph(edited_graph, actor="assistant")

    res_confirm1 = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx1},
    )
    assert res_confirm1.is_error is True
    sc1 = _assert_output_schema("essay_draft", res_confirm1)
    assert sc1["error_code"] == "plan-approval-required"
    assert store.is_plan_approved() is False
    assert store.list_pending_tx() == []
    assert resume_status(store).pending_actions == ()

    # 5b. Stage approve_plan against updated plan, edit contract, then confirm_action -> refused & discarded!
    res_stage2 = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
    )
    assert res_stage2.is_error is False
    tx2 = res_stage2.structured_content["data"]["tx_id"]  # type: ignore[index]

    edited_contract = AssignmentContract(
        brief_sha256=contract.brief_sha256,
        rubric_sha256=contract.rubric_sha256,
        genre=contract.genre,
        question="Updated assignment question after preview was staged?",
        word_band=contract.word_band,
        cover_spec=contract.cover_spec,
        required_headings=contract.required_headings,
        rubric_criteria=contract.rubric_criteria,
        gather_floor=contract.gather_floor,
    )
    store.save_contract(edited_contract, actor="student")

    res_confirm2 = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx2},
    )
    assert res_confirm2.is_error is True
    sc2 = _assert_output_schema("essay_draft", res_confirm2)
    assert sc2["error_code"] == "plan-approval-required"
    assert store.is_plan_approved() is False
    assert store.list_pending_tx() == []

    # 5c. Legacy approve_plan payload missing plan_sha256 -> refused and discarded!
    legacy_pending = stage_pending_action(
        store,
        action="approve_plan",
        summary=f"Legacy approve plan for {seq_id}",
        diff_preview="Legacy preview without plan_sha256",
        payload={"kind": "approve_plan"},
    )
    res_legacy = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": legacy_pending.tx_id},
    )
    assert res_legacy.is_error is True
    sc_legacy = _assert_output_schema("essay_draft", res_legacy)
    assert sc_legacy["error_code"] == "plan-approval-required"
    assert store.is_plan_approved() is False
    assert store.list_pending_tx() == []


# ---------------------------------------------------------------------------
# 5d. Stale/tampered approve_draft re-runs live gates & verdict and discards dead tx
# ---------------------------------------------------------------------------


def test_approve_draft_confirmation_revalidates_disk_gates_and_verdict_and_discards_dead_tx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, store, _contract, _graph = _seed_project(root, module="URB7086", number=1)
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)
    _draft_and_pass_review(seq_id)

    # Case A: Stage approve_draft while passing, then delete a verified source PDF on disk -> gate-blockers & discarded!
    res_stage_pdf = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "stage_preview": True},
    )
    assert res_stage_pdf.is_error is False
    tx_pdf = res_stage_pdf.structured_content["data"]["tx_id"]  # type: ignore[index]
    assert store.load_pending_tx(tx_pdf) is not None

    pdf_path = folder / "sources" / "smith-2023.pdf"
    saved_pdf_bytes = pdf_path.read_bytes()
    pdf_path.unlink()

    res_confirm_pdf = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_pdf},
    )
    assert res_confirm_pdf.is_error is True
    sc_pdf = _assert_output_schema("essay_draft", res_confirm_pdf)
    assert sc_pdf["error_code"] == "gate-blockers"
    assert store.is_draft_approved_for_compile() is False
    assert store.list_pending_tx() == []
    assert resume_status(store).pending_actions == ()

    # Restore PDF so we can test Case B: verdict invalidated without editing manuscript!
    pdf_path.write_bytes(saved_pdf_bytes)
    res_stage_rev = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "stage_preview": True},
    )
    assert res_stage_rev.is_error is False
    tx_rev = res_stage_rev.structured_content["data"]["tx_id"]  # type: ignore[index]

    # Clear passing verdict rows directly in sequence.db without changing manuscript revision.
    with store.open_connection() as conn:
        conn.execute("DELETE FROM review_verdicts")

    res_confirm_rev = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_rev},
    )
    assert res_confirm_rev.is_error is True
    sc_rev = _assert_output_schema("essay_draft", res_confirm_rev)
    assert sc_rev["error_code"] == "unreviewed-manuscript"
    assert store.is_draft_approved_for_compile() is False
    assert store.list_pending_tx() == []


# ---------------------------------------------------------------------------
# 5e. Re-staging an already-approved checkpoint and discarding preserves honest True state
# ---------------------------------------------------------------------------


def test_discarding_restaged_already_approved_checkpoint_reports_actual_stored_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7087", number=1)
    store.approve_plan(actor="student")
    caps = {"elicitation": {"form": {}}}

    async def _run() -> None:
        # Already approved plan: cancel popup reports honest plan_approved=True!
        sess_cancel_plan = _FakeElicitSession(response=types.ElicitResult(action="cancel"))
        res_plan = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_cancel_plan,
        )
        assert res_plan.is_error is False
        sc_plan = _assert_output_schema("essay_research", res_plan)
        assert sc_plan["data"]["decision"] == "discard"
        assert sc_plan["data"]["plan_approved"] is True
        assert store.is_plan_approved() is True
        assert store.list_pending_tx() == []

        # Already approved draft: cancel popup reports honest student_approved=True, ready=False!
        skip_micro_writing_sheet(store)
        _draft_and_pass_review(seq_id)
        store.approve_draft_for_compile(actor="student")

        sess_cancel_draft = _FakeElicitSession(response=types.ElicitResult(action="cancel"))
        res_draft = await dispatch_writer_tool_async(
            "essay_compile",
            {"action": "approve_draft", "essay_id": seq_id},
            client_capabilities=caps,
            session=sess_cancel_draft,
        )
        assert res_draft.is_error is False
        sc_draft = _assert_output_schema("essay_compile", res_draft)
        assert sc_draft["data"]["decision"] == "discard"
        assert sc_draft["data"]["student_approved"] is True
        assert sc_draft["data"]["draft_approved_for_compile"] is True
        assert sc_draft["data"]["ready"] is False
        assert store.is_draft_approved_for_compile() is True
        assert store.list_pending_tx() == []

    anyio.run(_run)


# ---------------------------------------------------------------------------
# 6. Non-elicitation hosts execute checkpoints directly with zero regressions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("caps", [None, {}], ids=["caps-none", "caps-empty"])
def test_non_elicitation_host_executes_checkpoints_directly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caps: dict[str, Any] | None,
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7085", number=1)

    async def _run() -> None:
        res_plan = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_id},
            client_capabilities=caps,
            session=None,
        )
        assert res_plan.is_error is False
        sc_plan = _assert_output_schema("essay_research", res_plan)
        assert sc_plan["data"]["staged"] is False
        assert sc_plan["data"]["plan_approved"] is True
        assert store.is_plan_approved() is True
        assert store.list_pending_tx() == []

        res_skip = await dispatch_writer_tool_async(
            "essay_draft",
            {"action": "writing_sheet_skip", "essay_id": seq_id},
            client_capabilities=caps,
            session=None,
        )
        assert res_skip.is_error is False
        sc_skip = _assert_output_schema("essay_draft", res_skip)
        assert sc_skip["data"]["writing_sheet_status"] == "skipped"
        assert "staged" not in sc_skip["data"]
        assert store.get_writing_sheet_status() == "skipped"
        assert store.list_pending_tx() == []

        _draft_and_pass_review(seq_id)

        res_draft = await dispatch_writer_tool_async(
            "essay_compile",
            {"action": "approve_draft", "essay_id": seq_id},
            client_capabilities=caps,
            session=None,
        )
        assert res_draft.is_error is False
        sc_draft = _assert_output_schema("essay_compile", res_draft)
        assert sc_draft["data"]["staged"] is False
        assert sc_draft["data"]["student_approved"] is True
        assert sc_draft["data"]["ready"] is True
        assert store.is_draft_approved_for_compile() is True
        assert store.list_pending_tx() == []

    anyio.run(_run)


@pytest.mark.contract
def test_elicitation_schemas_match_v2025_and_v2026_titled_enum_and_forbid_enum_names() -> None:
    import ast

    import mcp_types._v2025_11_25 as v25
    import mcp_types._v2026_07_28 as v26
    from pydantic import ValidationError

    all_actions = (
        "roll_forward",
        "reopen_module_roll_forward",
        "approve_plan",
        "writing_sheet_skip",
        "approve_draft",
        "commit_section",
        "delete_project",
        "delete_module",
        "restore_backup",
    )
    for action in all_actions:
        pending = PendingAction(
            tx_id="tx-0123456789abcdef",
            action=action,
            summary=f"Confirm {action}",
            diff_preview="Preview line",
            base_ir_sha256="a" * 64,
            payload={
                "kind": action,
                "module": "URB7080",
                "parent_num": 1,
                "child_num": 2,
                "from_docx": True,
                "parent_archived": True,
            },
            created_at="2026-07-01T00:00:00+00:00",
        )
        req = build_elicitation_request(pending)
        params = req["params"]
        types.ElicitRequestFormParams.model_validate(params)
        v25.ElicitRequestFormParams.model_validate(params)
        v26.ElicitRequestFormParams.model_validate(params)

        decision = params["requestedSchema"]["properties"]["decision"]
        assert "enum" not in decision, action
        assert "enumNames" not in decision, action
        v25.TitledSingleSelectEnumSchema.model_validate(decision)
        v26.TitledSingleSelectEnumSchema.model_validate(decision)
        with pytest.raises(ValidationError):
            v25.LegacyTitledEnumSchema.model_validate(decision)
        with pytest.raises(ValidationError):
            v26.LegacyTitledEnumSchema.model_validate(decision)

    # Scan src/essay_writer/mcp/*.py AST string literals for deprecated "enumNames".
    mcp_dir = Path(__file__).resolve().parents[1] / "src" / "essay_writer" / "mcp"
    for py_file in sorted(mcp_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert "enumNames" not in node.value, f"{py_file.name}: found enumNames literal"


def test_mrtr_2026_07_28_live_server_round_trips_and_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mcp_types._v2026_07_28 as v26
    from mcp.shared.memory import create_client_server_memory_streams
    from mcp.shared.message import SessionMessage
    from mcp.types import JSONRPCRequest, JSONRPCResponse

    from essay_writer.mcp.elicitation import MRTR_CONFIRM_INPUT_KEY
    from essay_writer.mcp.server_vnext import build_vnext_writer_server

    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7090", number=1)

    meta_elicit = {
        types.PROTOCOL_VERSION_META_KEY: "2026-07-28",
        types.CLIENT_CAPABILITIES_META_KEY: {"elicitation": {"form": {}}},
    }
    meta_no_elicit = {
        types.PROTOCOL_VERSION_META_KEY: "2026-07-28",
        types.CLIENT_CAPABILITIES_META_KEY: {},
    }

    async def _rpc_call(
        req_params: dict[str, Any],
    ) -> dict[str, Any]:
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
                        JSONRPCRequest(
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
                assert isinstance(root_msg, JSONRPCResponse), f"Unexpected error: {root_msg}"
                tg.cancel_scope.cancel()
                return dict(root_msg.result)

    async def _run() -> None:
        # 1. Round-trip 1 -> InputRequiredResult with valid 2026-07-28 oneOf schema.
        rt1_plan = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_research",
                "arguments": {"action": "approve_plan", "essay_id": seq_id},
            }
        )
        assert rt1_plan["resultType"] == "input_required"
        tx_plan = rt1_plan["requestState"]
        assert isinstance(tx_plan, str) and tx_plan.startswith("tx-")
        elicit_req = rt1_plan["inputRequests"][MRTR_CONFIRM_INPUT_KEY]
        v26.ElicitRequestFormParams.model_validate(elicit_req["params"])
        decision_schema = elicit_req["params"]["requestedSchema"]["properties"]["decision"]
        v26.TitledSingleSelectEnumSchema.model_validate(decision_schema)
        assert "enum" not in decision_schema and "enumNames" not in decision_schema

        # 2. Cross-action tx_id mismatch refusal: replay approve_plan tx_id under writing_sheet_skip.
        mismatch = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_draft",
                "arguments": {"action": "writing_sheet_skip", "essay_id": seq_id},
                "requestState": tx_plan,
                "inputResponses": {
                    MRTR_CONFIRM_INPUT_KEY: {"action": "accept", "content": {"decision": "confirm"}}
                },
            }
        )
        assert mismatch["isError"] is True
        assert mismatch["structuredContent"]["error_code"] == "tx-missing"
        # Original staged tx_plan must still be intact!
        assert store.load_pending_tx(tx_plan) is not None

        # 3. Round-trip 2: accept + discard leaves plan unapproved and clears pending tx.
        rt2_discard = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_research",
                "arguments": {"action": "approve_plan", "essay_id": seq_id},
                "requestState": tx_plan,
                "inputResponses": {
                    MRTR_CONFIRM_INPUT_KEY: {"action": "accept", "content": {"decision": "discard"}}
                },
            }
        )
        assert rt2_discard["resultType"] == "complete"
        assert rt2_discard["isError"] is False
        assert rt2_discard["structuredContent"]["data"]["decision"] == "discard"
        assert store.is_plan_approved() is False

        # 4. Decline and cancel also discard cleanly.
        for action_choice in ("decline", "cancel"):
            r1 = await _rpc_call(
                {
                    "_meta": meta_elicit,
                    "name": "essay_research",
                    "arguments": {"action": "approve_plan", "essay_id": seq_id},
                }
            )
            assert r1["resultType"] == "input_required"
            r2 = await _rpc_call(
                {
                    "_meta": meta_elicit,
                    "name": "essay_research",
                    "arguments": {"action": "approve_plan", "essay_id": seq_id},
                    "requestState": r1["requestState"],
                    "inputResponses": {MRTR_CONFIRM_INPUT_KEY: {"action": action_choice}},
                }
            )
            assert r2["resultType"] == "complete"
            assert r2["isError"] is False
            assert r2["structuredContent"]["data"]["decision"] == "discard"
            assert store.is_plan_approved() is False

        # 5. Accept + confirm approves plan.
        rt1_ok = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_research",
                "arguments": {"action": "approve_plan", "essay_id": seq_id},
            }
        )
        rt2_ok = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_research",
                "arguments": {"action": "approve_plan", "essay_id": seq_id},
                "requestState": rt1_ok["requestState"],
                "inputResponses": {
                    MRTR_CONFIRM_INPUT_KEY: {
                        "action": "accept",
                        "content": {"decision": "confirm", "note": "Looks good"},
                    }
                },
            }
        )
        assert rt2_ok["resultType"] == "complete"
        assert rt2_ok["isError"] is False
        assert rt2_ok["structuredContent"]["data"]["plan_approved"] is True
        assert rt2_ok["structuredContent"]["data"]["student_note"] == "Looks good"
        assert store.is_plan_approved() is True

        # 6. Writing sheet skip MRTR round-trip with note.
        rt1_skip = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_draft",
                "arguments": {"action": "writing_sheet_skip", "essay_id": seq_id},
            }
        )
        assert rt1_skip["resultType"] == "input_required"
        rt2_skip = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_draft",
                "arguments": {"action": "writing_sheet_skip", "essay_id": seq_id},
                "requestState": rt1_skip["requestState"],
                "inputResponses": {
                    MRTR_CONFIRM_INPUT_KEY: {
                        "action": "accept",
                        "content": {"decision": "confirm", "note": "Direct tone"},
                    }
                },
            }
        )
        assert rt2_skip["resultType"] == "complete"
        assert rt2_skip["structuredContent"]["data"]["writing_sheet_status"] == "skipped"
        assert rt2_skip["structuredContent"]["data"]["student_note"] == "Direct tone"

        # 7. Stale base_ir_sha256: stage commit_section, advance draft, then resume -> tx-stale.
        rt1_sec = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_draft",
                "arguments": {
                    "action": "commit_section",
                    "essay_id": seq_id,
                    "section_id": "sec-1",
                    "heading": "Introduction",
                    "body_markdown": "Road pricing cuts peak traffic by 18 percent [@S1, p. 12].",
                    "stage_preview": True,
                },
            }
        )
        assert rt1_sec["resultType"] == "input_required"
        stale_tx = rt1_sec["requestState"]
        # Advance draft so base_ir_sha256 changes.
        direct_commit = dispatch_writer_tool(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq_id,
                "section_id": "sec-1",
                "heading": "Introduction",
                "body_markdown": (
                    "Updated draft: congestion charges cut peak traffic [@S1, p. 12]."
                ),
            },
        )
        assert direct_commit.is_error is False
        latest_before_stale = store.load_latest_manuscript()
        assert latest_before_stale is not None
        rt2_stale = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_draft",
                "arguments": {
                    "action": "commit_section",
                    "essay_id": seq_id,
                    "section_id": "sec-1",
                    "heading": "Introduction",
                    "body_markdown": "Road pricing cuts peak traffic by 18 percent [@S1, p. 12].",
                    "stage_preview": True,
                },
                "requestState": stale_tx,
                "inputResponses": {
                    MRTR_CONFIRM_INPUT_KEY: {"action": "accept", "content": {"decision": "confirm"}}
                },
            }
        )
        assert rt2_stale["resultType"] == "complete"
        assert rt2_stale["isError"] is True
        assert rt2_stale["structuredContent"]["error_code"] == "tx-stale"
        latest_after_stale = store.load_latest_manuscript()
        assert latest_after_stale is not None
        assert latest_after_stale.ir_sha256 == latest_before_stale.ir_sha256

        # Also prove _on_call_tool on 2026-07-28 NEVER calls session.elicit_form.
        sentinel_sess = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        srv_direct = build_vnext_writer_server()
        w_call = srv_direct.get_request_handler("tools/call")
        assert w_call is not None

        class _Ctx26:
            session = sentinel_sess
            protocol_version = "2026-07-28"
            request_id = "req-mrtr-1"
            meta: ClassVar[dict[str, Any]] = {
                types.PROTOCOL_VERSION_META_KEY: "2026-07-28",
                types.CLIENT_CAPABILITIES_META_KEY: {"elicitation": {"form": {}}},
            }

        mrtr_direct = await w_call.handler(
            _Ctx26(),  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_draft",
                arguments={
                    "action": "commit_section",
                    "essay_id": seq_id,
                    "section_id": "sec-2",
                    "heading": "Equity Analysis",
                    "body_markdown": (
                        "Outer commuters faced higher weekly fares without rail [@S2, p. 5]."
                    ),
                    "stage_preview": True,
                },
            ),
        )
        assert isinstance(mrtr_direct, types.InputRequiredResult)
        assert sentinel_sess.calls == []

        # Also prove 2026-07-28 without elicitation never calls session.elicit_form or returns InputRequiredResult.
        class _Ctx26NoElicit:
            session = sentinel_sess
            protocol_version = "2026-07-28"
            request_id = "req-mrtr-2"
            meta: ClassVar[dict[str, Any]] = {
                types.PROTOCOL_VERSION_META_KEY: "2026-07-28",
                types.CLIENT_CAPABILITIES_META_KEY: {},
            }

        fb_direct = await w_call.handler(
            _Ctx26NoElicit(),  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_draft",
                arguments={
                    "action": "commit_section",
                    "essay_id": seq_id,
                    "section_id": "sec-2",
                    "heading": "Equity Analysis",
                    "body_markdown": (
                        "Outer commuters faced higher weekly fares without rail [@S2, p. 5]."
                    ),
                    "stage_preview": True,
                },
            ),
        )
        assert isinstance(fb_direct, types.CallToolResult)
        assert sentinel_sess.calls == []

        # 8. 2026-07-28 chat_fallback when host omits elicitation capability.
        fb = await _rpc_call(
            {
                "_meta": meta_no_elicit,
                "name": "essay_draft",
                "arguments": {
                    "action": "commit_section",
                    "essay_id": seq_id,
                    "section_id": "sec-2",
                    "heading": "Equity Analysis",
                    "body_markdown": (
                        "Outer commuters faced higher weekly fares without rail [@S2, p. 5]."
                    ),
                    "stage_preview": True,
                },
            }
        )
        assert fb["resultType"] == "complete"
        assert fb["isError"] is False
        assert fb["structuredContent"]["data"]["staged"] is True
        assert fb["structuredContent"]["data"]["confirmation"]["mode"] == "chat_fallback"
        fb_tx = fb["structuredContent"]["data"]["tx_id"]
        confirmed_fb = await _rpc_call(
            {
                "_meta": meta_no_elicit,
                "name": "essay_draft",
                "arguments": {
                    "action": "confirm_action",
                    "essay_id": seq_id,
                    "tx_id": fb_tx,
                },
            }
        )
        assert confirmed_fb["resultType"] == "complete"
        assert confirmed_fb["isError"] is False
        assert confirmed_fb["structuredContent"]["data"]["resolution"]["status"] == "confirmed"

    anyio.run(_run)


def test_mrtr_2026_07_28_roll_forward_with_other_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mcp.shared.memory import create_client_server_memory_streams
    from mcp.shared.message import SessionMessage
    from mcp.types import JSONRPCRequest, JSONRPCResponse

    from essay_writer.mcp.elicitation import MRTR_CONFIRM_INPUT_KEY
    from essay_writer.mcp.server_vnext import build_vnext_writer_server

    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, _store, _contract, _graph = _seed_project(root, module="URB7091", number=1)

    meta_elicit = {
        types.PROTOCOL_VERSION_META_KEY: "2026-07-28",
        types.CLIENT_CAPABILITIES_META_KEY: {"elicitation": {"form": {}}},
    }

    async def _rpc_call(req_params: dict[str, Any]) -> dict[str, Any]:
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
                        JSONRPCRequest(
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
                assert isinstance(root_msg, JSONRPCResponse), f"Unexpected error: {root_msg}"
                tg.cancel_scope.cancel()
                return dict(root_msg.result)

    async def _run() -> None:
        # Advance to compiled V1 first so roll-forward creates V2 cleanly.
        assert (
            dispatch_writer_tool(
                "essay_research", {"action": "approve_plan", "essay_id": seq_id}
            ).is_error
            is False
        )
        assert (
            dispatch_writer_tool(
                "essay_draft", {"action": "writing_sheet_skip", "essay_id": seq_id}
            ).is_error
            is False
        )
        _draft_and_pass_review(seq_id)
        assert (
            dispatch_writer_tool(
                "essay_compile", {"action": "approve_draft", "essay_id": seq_id}
            ).is_error
            is False
        )
        comp = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
        assert comp.is_error is False

        rt1 = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_project",
                "arguments": {
                    "action": "clone",
                    "module": "URB7091",
                    "parent": seq_id,
                    "stage_preview": True,
                },
            }
        )
        assert rt1["resultType"] == "input_required"
        rf_tx = rt1["requestState"]
        assert MRTR_CONFIRM_INPUT_KEY in rt1["inputRequests"]

        # Mismatched parent/module is refused without consuming rf_tx.
        bad_parent = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_project",
                "arguments": {
                    "action": "clone",
                    "module": "OTHER99",
                    "parent": "OTHER99-1",
                },
                "requestState": rf_tx,
                "inputResponses": {
                    MRTR_CONFIRM_INPUT_KEY: {"action": "accept", "content": {"decision": "confirm"}}
                },
            }
        )
        assert bad_parent["isError"] is True
        assert bad_parent["structuredContent"]["error_code"] == "tx-missing"

        # Valid confirm with other_stage="3" rolls forward to V2 starting at drafting.
        rt2 = await _rpc_call(
            {
                "_meta": meta_elicit,
                "name": "essay_project",
                "arguments": {
                    "action": "clone",
                    "module": "URB7091",
                    "parent": seq_id,
                },
                "requestState": rf_tx,
                "inputResponses": {
                    MRTR_CONFIRM_INPUT_KEY: {
                        "action": "accept",
                        "content": {"decision": "confirm", "other_stage": "3"},
                    }
                },
            }
        )
        assert rt2["resultType"] == "complete"
        assert rt2["isError"] is False
        assert rt2["structuredContent"]["essay_id"] == "URB7091-2"
        assert rt2["structuredContent"]["data"]["other_stage"] == "3"
        assert rt2["structuredContent"]["data"]["roll_forward"]["target_stage"] == 3

    anyio.run(_run)


def test_sanitize_popup_line_and_delete_popup_body_strip_ansi_cf_bidi_and_tags() -> None:
    from essay_writer.mcp.popup_copy import delete_popup_body, sanitize_popup_line

    raw = "\x1b[31mURB\u202e7010\u2061\u180e\U000e0020-1\x1b[0m\x1b]0;evil-title\x07\u2062\u200b"
    cleaned = sanitize_popup_line(raw, max_chars=80)
    assert cleaned == "URB7010-1"
    for bad in (
        "\x1b",
        "[31m",
        "[0m",
        "\u202e",
        "\u2061",
        "\u2062",
        "\u180e",
        "\U000e0020",
        "\u200b",
    ):
        assert bad not in cleaned

    for lang in ("en", "zh-HK", "yue", "zh-CN"):
        summary, body = delete_popup_body(
            lang=lang,  # type: ignore[arg-type]
            module="URB\u202e7010\U000e0020",
            version=1,
            is_module=False,
            scope_preview=(
                "Will delete \x1b[31mURB7010-1\x1b[0m\nLine\u2061\u180e\U000e0020\u202e\x07two"
            ),
        )
        assert "URB7010" in summary
        for text in (summary, body):
            for bad in ("\x1b", "[31m", "[0m", "\u202e", "\u2061", "\u180e", "\U000e0020", "\x07"):
                assert bad not in text
        assert "Linetwo" in body


def test_stop1_staged_and_live_elicitation_approve_plan_skip_writing_sheet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.mcp.tx_durability import _was_db_action_applied

    root = setup_workspace(tmp_path, monkeypatch)

    # (a) Staged pending_tx confirm with skip_writing_sheet=True unlocks drafting in one step.
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7095", number=1)
    res_stage = dispatch_writer_tool(
        "essay_research",
        {
            "action": "approve_plan",
            "essay_id": seq_id,
            "skip_writing_sheet": True,
            "stage_preview": True,
        },
    )
    assert res_stage.is_error is False, res_stage
    sc_stage = _assert_output_schema("essay_research", res_stage)
    assert sc_stage["data"]["staged"] is True
    tx_id = sc_stage["data"]["tx_id"]
    pending = store.load_pending_tx(tx_id)
    assert pending is not None
    assert pending.payload.get("skip_writing_sheet") is True
    assert store.is_plan_approved() is False
    assert store.get_writing_sheet_status() == "pending"

    res_confirm = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
    )
    assert res_confirm.is_error is False, res_confirm
    sc_confirm = _assert_output_schema("essay_draft", res_confirm)
    assert sc_confirm["data"]["plan_approved"] is True
    assert sc_confirm["data"]["writing_sheet_status"] == "skipped"
    assert store.is_plan_approved() is True
    assert store.get_writing_sheet_status() == "skipped"
    assert (
        dispatch_writer_tool("essay_draft", {"action": "next_section", "essay_id": seq_id}).is_error
        is False
    )

    # (b) Live MCP Form Elicitation: decline leaves both unapproved and pending; confirm unlocks both.
    seq_id2, _f2, store2, _c2, _g2 = _seed_project(root, module="URB7095", number=2)
    caps = {"elicitation": {"form": {}}}

    async def _run_elicit() -> None:
        sess_decline = _FakeElicitSession(response=types.ElicitResult(action="decline"))
        res_dec = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_id2, "skip_writing_sheet": True},
            client_capabilities=caps,
            session=sess_decline,
        )
        assert res_dec.is_error is False
        sc_dec = _assert_output_schema("essay_research", res_dec)
        assert sc_dec["data"]["decision"] == "discard"
        assert sc_dec["data"]["plan_approved"] is False
        assert sc_dec["data"]["writing_sheet_status"] == "pending"
        assert store2.is_plan_approved() is False
        assert store2.get_writing_sheet_status() == "pending"
        assert store2.list_pending_tx() == []

        sess_confirm = _FakeElicitSession(
            response=types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_ok = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_id2, "skip_writing_sheet": True},
            client_capabilities=caps,
            session=sess_confirm,
        )
        assert res_ok.is_error is False
        sc_ok = _assert_output_schema("essay_research", res_ok)
        assert sc_ok["data"]["elicitation_resolved"] is True
        assert sc_ok["data"]["plan_approved"] is True
        assert sc_ok["data"]["writing_sheet_status"] == "skipped"
        assert store2.is_plan_approved() is True
        assert store2.get_writing_sheet_status() == "skipped"
        assert (
            dispatch_writer_tool(
                "essay_draft", {"action": "next_section", "essay_id": seq_id2}
            ).is_error
            is False
        )

    anyio.run(_run_elicit)

    # (c) Stale staged approve_plan(skip_writing_sheet=True) refuses and leaves BOTH unapproved & pending.
    seq_id3, _f3, store3, contract3, graph3 = _seed_project(root, module="URB7095", number=3)
    res_stale_stage1 = dispatch_writer_tool(
        "essay_research",
        {
            "action": "approve_plan",
            "essay_id": seq_id3,
            "skip_writing_sheet": True,
            "stage_preview": True,
        },
    )
    assert res_stale_stage1.is_error is False
    tx_stale1 = res_stale_stage1.structured_content["data"]["tx_id"]  # type: ignore[index]
    store3.save_claim_graph(
        ClaimGraph(thesis_or_purpose="Edited thesis invalidating staged skip", nodes=graph3.nodes),
        actor="assistant",
    )
    res_stale_confirm1 = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id3, "tx_id": tx_stale1},
    )
    assert res_stale_confirm1.is_error is True
    assert res_stale_confirm1.structured_content is not None
    assert res_stale_confirm1.structured_content["error_code"] == "plan-approval-required"
    assert store3.is_plan_approved() is False
    assert store3.get_writing_sheet_status() == "pending"

    res_stale_stage2 = dispatch_writer_tool(
        "essay_research",
        {
            "action": "approve_plan",
            "essay_id": seq_id3,
            "skip_writing_sheet": True,
            "stage_preview": True,
        },
    )
    assert res_stale_stage2.is_error is False
    tx_stale2 = res_stale_stage2.structured_content["data"]["tx_id"]  # type: ignore[index]
    store3.save_contract(
        AssignmentContract(
            brief_sha256=contract3.brief_sha256,
            rubric_sha256=contract3.rubric_sha256,
            genre=contract3.genre,
            question="Edited contract question invalidating staged skip?",
            word_band=contract3.word_band,
            cover_spec=contract3.cover_spec,
            required_headings=contract3.required_headings,
            rubric_criteria=contract3.rubric_criteria,
            gather_floor=contract3.gather_floor,
        ),
        actor="student",
    )
    res_stale_confirm2 = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id3, "tx_id": tx_stale2},
    )
    assert res_stale_confirm2.is_error is True
    assert res_stale_confirm2.structured_content is not None
    assert res_stale_confirm2.structured_content["error_code"] == "plan-approval-required"
    assert store3.is_plan_approved() is False
    assert store3.get_writing_sheet_status() == "pending"

    # (d) Crash recovery: _was_db_action_applied requires both plan approval AND non-pending sheet when skip_writing_sheet=True.
    skip_pending = PendingAction(
        tx_id="tx-recover-skip",
        action="approve_plan",
        summary="Approve and skip",
        diff_preview="",
        base_ir_sha256="",
        payload={"kind": "approve_plan", "skip_writing_sheet": True},
        created_at="2026-07-01T00:00:00+00:00",
    )
    store3.approve_plan(actor="student", skip_writing_sheet=False)
    assert store3.is_plan_approved() is True
    assert store3.get_writing_sheet_status() == "pending"
    assert _was_db_action_applied(store3, skip_pending) is False
    store3.set_writing_sheet_status("skipped", actor="student")
    assert _was_db_action_applied(store3, skip_pending) is True
