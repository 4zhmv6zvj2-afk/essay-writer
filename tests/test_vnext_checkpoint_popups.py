"""Tests for native MCP Form Elicitation popups on Student Stops 1, 3, and 4."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio
import pytest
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
    PendingAction,
    RubricRow,
    WordBand,
)
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.fsm import Phase, compute_phase, resume_status, skip_micro_writing_sheet
from essay_writer.mcp.confirm_mw import build_elicitation_request, stage_pending_action
from essay_writer.mcp.server_vnext import (
    WRITER_TOOL_SPECS,
    dispatch_reviewer_tool,
    dispatch_writer_tool,
    dispatch_writer_tool_async,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _setup_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))
    return root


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
            "Approve this reviewed draft to create your final Word file, or decline to request revisions.",
            ["Approve final draft for Word export", "Not yet — request revisions"],
            "Optional revision note if you want changes first.",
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
        assert props["decision"]["enum"] == ["confirm", "discard"]
        assert props["decision"]["enumNames"] == enum_names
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

    # Non-checkpoint actions retain original generic copy.
    for other_action in ("commit_section", "delete_project", "restore_backup"):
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
        assert props["decision"]["enum"] == ["confirm", "discard"]
        assert props["decision"]["enumNames"] == ["Confirm and save", "Discard preview"]
        assert props["note"]["description"] == "Optional note or brief edit instruction."


# ---------------------------------------------------------------------------
# 2. Automatic live popup checkpoints on Stops 1, 3, and 4 (no stage_preview)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "caps",
    [
        {"elicitation": {"form": {}}},
        {"_meta": {"capabilities": {"elicitation": {"form": {}}}}},
    ],
    ids=["mcp-2025-11-25", "mcp-2026-07-28"],
)
def test_auto_popup_checkpoints_confirm_flow_without_stage_preview(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caps: dict[str, Any],
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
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
        assert sess_plan.calls[0]["requested_schema"]["properties"]["decision"]["enumNames"] == [
            "Approve plan and start drafting",
            "Not yet — request changes",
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
        assert sess_skip.calls[0]["requested_schema"]["properties"]["decision"]["enumNames"] == [
            "Skip writing sheet and start drafting",
            "Cancel — fill writing sheet first",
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
        assert sess_draft.calls[0]["requested_schema"]["properties"]["decision"]["enumNames"] == [
            "Approve final draft for Word export",
            "Not yet — request revisions",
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
    root = _setup_workspace(tmp_path, monkeypatch)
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
    root = _setup_workspace(tmp_path, monkeypatch)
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
    root = _setup_workspace(tmp_path, monkeypatch)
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
    root = _setup_workspace(tmp_path, monkeypatch)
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
    root = _setup_workspace(tmp_path, monkeypatch)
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
    root = _setup_workspace(tmp_path, monkeypatch)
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
