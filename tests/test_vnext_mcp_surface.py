"""Comprehensive tests for the 8-tool MCP surface (7 writer + 1 reviewer) and <6 KB instructions."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import zipfile
from pathlib import Path
from typing import Any

import anyio
import pytest
from helpers import make_standard_pdf, setup_workspace
from mcp import types
from mcp.shared.exceptions import MCPError

import essay_writer.mcp.common as mcp_common
import essay_writer.mcp.server_vnext as server_vnext
import essay_writer.server as legacy_server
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
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine.compiler import compile_deliverables
from essay_writer.engine.fsm import (
    commit_section,
    compute_phase,
    resume_status,
    skip_micro_writing_sheet,
)
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.mcp.confirm_mw import resolve_pending_action, stage_pending_action
from essay_writer.mcp.schemas import vnext_reviewer_rules
from essay_writer.mcp.server_vnext import (
    ALL_WRITER_TOOL_NAMES,
    ALL_WRITER_TOOL_SPECS,
    REVIEWER_TOOL_NAMES,
    REVIEWER_TOOL_SPECS,
    WRITER_APP_TOOL_SPECS,
    WRITER_TOOL_NAMES,
    WRITER_TOOL_SPECS,
    build_vnext_reviewer_server,
    build_vnext_writer_server,
    dispatch_reviewer_tool,
    dispatch_writer_tool,
    sanitize_student_text,
    vnext_instructions,
    vnext_reviewer_instructions,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir

_SHA256_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")
_FORBIDDEN_STUDENT_TOKENS = (
    "Traceback",
    "sqlite3.OperationalError",
    "EQR",
    "ir_sha256",
    "base_ir_sha256",
    "ManuscriptIR",
    "SequenceStore",
    "pending_tx",
    "previewFingerprint",
)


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


def _assert_conforms_to_output_schema(
    tool_spec: types.Tool,
    result: types.CallToolResult,
) -> dict[str, Any]:
    dumped = result.model_dump(by_alias=True, exclude_none=False)
    assert isinstance(dumped["content"], list) and len(dumped["content"]) >= 1
    assert dumped["content"][0]["type"] == "text"
    text = dumped["content"][0]["text"]
    assert isinstance(text, str) and text.strip()

    structured = dumped["structuredContent"]
    assert isinstance(structured, dict)

    schema = tool_spec.output_schema
    assert isinstance(schema, dict)
    assert schema["type"] == "object"
    for req_key in schema.get("required", []):
        assert req_key in structured, f"Missing required key {req_key!r} for {tool_spec.name}"
    props = schema.get("properties", {})
    for key, val in structured.items():
        if key in props and "type" in props[key]:
            assert _json_type_matches(val, props[key]["type"]), (
                f"Field {key!r} value {val!r} does not match schema type {props[key]['type']!r}"
            )
    return structured


def _assert_plain_english(result: types.CallToolResult) -> str:
    assert result.content
    block = result.content[0]
    assert isinstance(block, types.TextContent)
    text = block.text
    for forbidden in _FORBIDDEN_STUDENT_TOKENS:
        assert forbidden not in text, f"Forbidden internal token {forbidden!r} leaked in: {text!r}"
    assert _SHA256_RE.search(text) is None, f"Raw 64-hex hash leaked in: {text!r}"
    return text


def _tool_spec_by_name(name: str) -> types.Tool:
    for spec in (*WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS):
        if spec.name == name:
            return spec
    raise KeyError(name)


def _plant_mcp_pdfs(folder: Path) -> None:
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak traffic dropped by 18 percent in the inner zone.",
                ],
                ["13", "Bus speeds rose across central junctions after peak congestion dropped."],
                ["14", "Revenue ring-fencing supported regional public transit."],
            ]
        )
    )
    (sources_dir / "jones-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "4",
                    "Rural Commuter Equity Impacts",
                    "Commuter survey findings across outer suburbs.",
                ],
                ["5", "Outer-ring commuters without rail faced higher weekly fares."],
                ["6", "Targeted bus rebates narrowed the commuter cost gap."],
            ]
        )
    )


def _sample_evidence_records() -> list[dict[str, Any]]:
    return [
        {
            "source_id": "S1",
            "title": "Urban Congestion Pricing in Practice",
            "authors": ["Smith, J."],
            "year": "2023",
            "doi": "10.1000/example.s1",
            "locator": "sources/smith-2023.pdf",
            "printed_pages": ["12", "13", "14"],
            "quotes": ["Peak traffic dropped by 18 percent in the inner zone."],
            "key_findings": ["Peak demand fell 18 percent across central roads."],
            "journal": "Transport Policy",
            "volume": "128",
            "issue": "2",
            "pages": "12-14",
        },
        {
            "source_id": "S2",
            "title": "Rural Commuter Equity Impacts",
            "authors": ["Jones, A.", "Lee, K."],
            "year": "2024",
            "doi": "10.1000/example.s2",
            "locator": "sources/jones-2024.pdf",
            "printed_pages": ["4", "5", "6"],
            "quotes": ["Outer-ring commuters without rail faced higher weekly fares."],
            "key_findings": ["Targeted rural bus rebates offset regressive costs."],
            "journal": "Journal of Transport Geography",
            "volume": "114",
            "issue": "1",
            "pages": "4-6",
        },
    ]


def _sample_claim_nodes() -> list[dict[str, Any]]:
    return [
        {
            "claim_id": "c1",
            "section_id": "sec-1",
            "claim_text": "Inner-city road pricing cuts peak car traffic and speeds up buses.",
            "rhetorical_move": "argument",
            "evidence_refs": [{"source_id": "S1", "page": "12"}],
        },
        {
            "claim_id": "c2",
            "section_id": "sec-2",
            "claim_text": "Outer-ring drivers without rail face higher daily costs unless bus rebates apply.",
            "rhetorical_move": "counter_evidence",
            "evidence_refs": [{"source_id": "S2", "page": "5"}],
        },
    ]


# ---------------------------------------------------------------------------
# 1. MCP Surface Contract: 7 Writer + 1 Reviewer, Schemas, <6 KB Instructions
# ---------------------------------------------------------------------------


@pytest.mark.contract
def test_vnext_exact_tool_counts_isolation_and_valid_output_schemas() -> None:
    assert len(WRITER_TOOL_SPECS) == 7
    assert len(REVIEWER_TOOL_SPECS) == 1

    writer_names = [tool.name for tool in WRITER_TOOL_SPECS]
    reviewer_names = [tool.name for tool in REVIEWER_TOOL_SPECS]
    assert tuple(writer_names) == WRITER_TOOL_NAMES
    assert tuple(reviewer_names) == REVIEWER_TOOL_NAMES
    assert set(writer_names) & set(reviewer_names) == set()
    assert "essay_review" not in writer_names

    # Every tool defines valid JSON Schema inputSchema & outputSchema when serialized by alias.
    for tool in (*WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS):
        dumped = tool.model_dump(by_alias=True, exclude_none=True)
        assert "inputSchema" in dumped and dumped["inputSchema"]["type"] == "object"
        assert "outputSchema" in dumped and dumped["outputSchema"]["type"] == "object"
        out_schema = dumped["outputSchema"]
        assert "properties" in out_schema and isinstance(out_schema["properties"], dict)
        for req in ("ok", "tool", "action", "summary"):
            assert req in out_schema["required"]
            assert req in out_schema["properties"]

    # Low-level MCP servers mount the exact isolated tool lists.
    writer_srv = build_vnext_writer_server()
    reviewer_srv = build_vnext_reviewer_server()
    assert writer_srv.instructions == vnext_instructions()
    assert "essay_review" in (reviewer_srv.instructions or "")

    async def _check_handlers() -> None:
        list_writer = writer_srv.get_request_handler("tools/list")
        list_reviewer = reviewer_srv.get_request_handler("tools/list")
        assert list_writer is not None
        assert list_reviewer is not None
        w_res = await list_writer.handler(None, None)  # type: ignore[arg-type]
        r_res = await list_reviewer.handler(None, None)  # type: ignore[arg-type]
        assert [t.name for t in w_res.tools] == list(ALL_WRITER_TOOL_NAMES)
        assert [t.name for t in r_res.tools] == list(REVIEWER_TOOL_NAMES)

    anyio.run(_check_handlers)

    # Physical seat isolation at dispatch time too.
    refused_on_writer = dispatch_writer_tool(
        "essay_review", {"action": "inspect", "essay_id": "X-1"}
    )
    assert refused_on_writer.is_error is True
    assert refused_on_writer.structured_content is not None
    assert refused_on_writer.structured_content["error_code"] == "reviewer-seat-required"
    _assert_plain_english(refused_on_writer)

    refused_on_reviewer = dispatch_reviewer_tool(
        "essay_draft", {"action": "gates", "essay_id": "X-1"}
    )
    assert refused_on_reviewer.is_error is True
    assert refused_on_reviewer.structured_content is not None
    assert refused_on_reviewer.structured_content["error_code"] == "writer-seat-only"
    _assert_plain_english(refused_on_reviewer)


@pytest.mark.contract
def test_vnext_instructions_under_6kb_and_zero_forbidden_mcp_primitives() -> None:
    instructions = vnext_instructions()
    encoded = instructions.encode("utf-8")
    assert 500 < len(encoded) < 6000, f"vNext instructions size {len(encoded)} bytes must be < 6000"

    # Key UX & architecture pillars covered cleanly.
    assert "essay_project" in instructions
    assert "essay_review" in instructions
    assert "essay_system" in instructions
    assert "resume" in instructions
    assert "Micro Writing Sheet" in instructions
    assert "subagent" in instructions.lower()
    assert "2 points" in instructions and "3 points" in instructions and "4 points" in instructions

    # Zero unneeded server-initiated or legacy MCP method strings anywhere in src/essay_writer/mcp/.
    forbidden_methods = (
        "sampling/createMessage",
        "roots/list",
        "logging/setLevel",
        "resources/subscribe",
        "notifications/initialized",
    )
    mcp_dir = Path(__file__).resolve().parents[1] / "src" / "essay_writer" / "mcp"
    for py_file in sorted(mcp_dir.rglob("*.py")):
        src = py_file.read_text(encoding="utf-8")
        for method in forbidden_methods:
            assert method not in src, f"{py_file.name}: {method}"


# ---------------------------------------------------------------------------
# 2. Full End-to-End 5-Phase Flow via 7 Writer Tools + 1 Isolated Reviewer
# ---------------------------------------------------------------------------


def test_end_to_end_vnext_mcp_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    setup_workspace(tmp_path, monkeypatch)

    # Phase 0: Create project
    res_create = dispatch_writer_tool(
        "essay_project",
        {"action": "create", "module": "URB7010", "number": 1},
    )
    sc_create = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_project"), res_create)
    assert sc_create["ok"] is True
    assert sc_create["essay_id"] == "URB7010-1"
    assert sc_create["phase"] == "INGEST_CONTRACT"
    _assert_plain_english(res_create)
    _plant_mcp_pdfs(sequence_dir("URB7010", 1))

    # Phase 1: Intake (read_brief, save_contract, voice_profile_save & read)
    res_brief = dispatch_writer_tool(
        "essay_intake", {"action": "read_brief", "essay_id": "URB7010-1"}
    )
    sc_brief = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_intake"), res_brief)
    assert sc_brief["ok"] is True

    res_contract = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": "URB7010-1",
            "question": "Does congestion pricing cut urban emissions fairly?",
            "genre": "essay",
            "min_words": 20,
            "max_words": 500,
            "target_words": 150,
            "gather_floor": 2,
            "required_headings": ["Introduction", "Equity Analysis"],
            "rubric_criteria": [
                {
                    "criterion": "Critical synthesis",
                    "weight_percent": 60.0,
                    "top_band_description": "Integrates empirical evidence and equity critique.",
                }
            ],
        },
    )
    sc_contract = _assert_conforms_to_output_schema(
        _tool_spec_by_name("essay_intake"), res_contract
    )
    assert sc_contract["ok"] is True
    assert sc_contract["phase"] == "EVIDENCE_GRAPH"
    assert sc_contract["data"]["recommended_sheet_points"] == 2
    _assert_plain_english(res_contract)

    res_voice = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": "URB7010-1",
            "sample_text": (
                "Buses run late when winter rain hits busy roads. "
                "Lower fares help early-shift workers reach jobs on time."
            ),
        },
    )
    assert (
        _assert_conforms_to_output_schema(_tool_spec_by_name("essay_intake"), res_voice)["ok"]
        is True
    )
    res_voice_read = dispatch_writer_tool(
        "essay_intake", {"action": "voice_profile_read", "essay_id": "URB7010-1"}
    )
    assert (
        _assert_conforms_to_output_schema(_tool_spec_by_name("essay_intake"), res_voice_read)["ok"]
        is True
    )

    # Phase 2: Research (save_evidence, save_claim_graph, lint_claim_graph)
    res_ev = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": "URB7010-1",
            "records": _sample_evidence_records(),
        },
    )
    sc_ev = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_research"), res_ev)
    assert sc_ev["ok"] is True
    assert sc_ev["data"]["source_count"] == 2

    res_cg = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": "URB7010-1",
            "thesis_or_purpose": "Congestion charges lower emissions when paired with rural bus rebates.",
            "nodes": _sample_claim_nodes(),
        },
    )
    sc_cg = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_research"), res_cg)
    assert sc_cg["ok"] is True
    assert sc_cg["phase"] == "EVIDENCE_GRAPH"
    assert sc_cg["data"]["plan_approved"] is False

    # Stop 1: Student approves brief + argument plan -> transitions to MICRO_SHEET_AND_DRAFTING.
    res_plan_ok = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": "URB7010-1"},
    )
    sc_plan_ok = _assert_conforms_to_output_schema(
        _tool_spec_by_name("essay_research"), res_plan_ok
    )
    assert sc_plan_ok["ok"] is True
    assert sc_plan_ok["phase"] == "MICRO_SHEET_AND_DRAFTING"
    assert sc_plan_ok["data"]["plan_approved"] is True

    res_lint = dispatch_writer_tool(
        "essay_research",
        {"action": "lint_claim_graph", "essay_id": "URB7010-1"},
    )
    assert (
        _assert_conforms_to_output_schema(_tool_spec_by_name("essay_research"), res_lint)["ok"]
        is True
    )

    # Phase 3: Micro Writing Sheet import + section-by-section drafting with staged confirm_mw
    res_sheet = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": "URB7010-1",
            "seed_notes": [
                {
                    "section_id": "sec-1",
                    "raw_text": "- city toll cut central car traffic fast [@S1, p. 12]",
                },
                {
                    "section_id": "sec-2",
                    "raw_text": "the charge make outer drivers pay more without good buses [@S2, p. 5]",
                },
            ],
        },
    )
    sc_sheet = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_draft"), res_sheet)
    assert sc_sheet["ok"] is True
    assert sc_sheet["data"]["staged"] is True
    assert sc_sheet["data"]["imported_count"] == 2
    res_sheet_ok = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "confirm_action",
            "essay_id": "URB7010-1",
            "tx_id": sc_sheet["data"]["tx_id"],
        },
    )
    sc_sheet_ok = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_draft"), res_sheet_ok)
    assert sc_sheet_ok["ok"] is True
    assert sc_sheet_ok["data"]["imported_count"] == 2
    _assert_plain_english(res_sheet)

    # Fetch section 1 slice ONLY
    res_slice1 = dispatch_writer_tool(
        "essay_draft", {"action": "next_section", "essay_id": "URB7010-1"}
    )
    sc_slice1 = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_draft"), res_slice1)
    assert sc_slice1["ok"] is True
    assert sc_slice1["data"]["section_slice"]["section_id"] == "sec-1"
    assert [e["source_id"] for e in sc_slice1["data"]["section_slice"]["evidence"]] == ["S1"]

    # Stage section 1 preview via confirm_mw (survives shutdown and shows up in resume!)
    res_stage1 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": "URB7010-1",
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": (
                "City road charges cut central car traffic quickly during peak morning hours [@S1, p. 12]. "
                "Faster bus speeds follow once fewer private vehicles block core junctions [@S1, p. 13]."
            ),
            "stage_preview": True,
        },
        client_capabilities={"elicitation": {"form": {}}},
    )
    sc_stage1 = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_draft"), res_stage1)
    assert sc_stage1["ok"] is True
    assert sc_stage1["data"]["staged"] is True
    assert sc_stage1["data"]["confirmation"]["mode"] == "elicitation"
    tx_id = sc_stage1["data"]["tx_id"]

    # Resume surfaces surviving pending preview!
    res_resume = dispatch_writer_tool(
        "essay_project", {"action": "resume", "essay_id": "URB7010-1"}
    )
    sc_resume = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_project"), res_resume)
    assert sc_resume["ok"] is True
    assert len(sc_resume["pending_actions"]) == 1
    assert sc_resume["pending_actions"][0]["tx_id"] == tx_id
    _assert_plain_english(res_resume)

    # Confirm section 1 preview
    res_confirm1 = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": "URB7010-1", "tx_id": tx_id},
    )
    sc_confirm1 = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_draft"), res_confirm1)
    assert sc_confirm1["ok"] is True
    assert sc_confirm1["data"]["resolution"]["status"] == "confirmed"

    # Fetch section 2 slice and commit directly
    res_slice2 = dispatch_writer_tool(
        "essay_draft", {"action": "next_section", "essay_id": "URB7010-1"}
    )
    sc_slice2 = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_draft"), res_slice2)
    assert sc_slice2["data"]["section_slice"]["section_id"] == "sec-2"

    res_commit2 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": "URB7010-1",
            "section_id": "sec-2",
            "heading": "Equity Analysis",
            "body_markdown": (
                "The charge makes outer drivers pay more when reliable bus links are missing [@S2, p. 5]. "
                "Targeted bus rebates reduce that gap while keeping central traffic low [@S2, p. 6]."
            ),
        },
    )
    sc_commit2 = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_draft"), res_commit2)
    assert sc_commit2["ok"] is True
    assert sc_commit2["phase"] == "VERIFY_AND_REVISE"
    assert sc_commit2["data"]["gate_report"]["passed"] is True

    # Run gates check directly
    res_gates = dispatch_writer_tool("essay_draft", {"action": "gates", "essay_id": "URB7010-1"})
    assert (
        _assert_conforms_to_output_schema(_tool_spec_by_name("essay_draft"), res_gates)["data"][
            "gate_report"
        ]["passed"]
        is True
    )

    # Compile preview before review reports ready=False
    res_prev_before = dispatch_writer_tool(
        "essay_compile", {"action": "preview", "essay_id": "URB7010-1"}
    )
    sc_prev_before = _assert_conforms_to_output_schema(
        _tool_spec_by_name("essay_compile"), res_prev_before
    )
    assert sc_prev_before["ok"] is True
    assert sc_prev_before["data"]["ready"] is False
    assert sc_prev_before["data"]["review_passed"] is False

    # Phase 4: Physically isolated Reviewer inspects read-only & records PASS verdict
    res_inspect = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": "URB7010-1"}
    )
    sc_inspect = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_review"), res_inspect)
    assert sc_inspect["ok"] is True
    assert sc_inspect["data"]["review_context"]["gate_report"]["passed"] is True
    _assert_plain_english(res_inspect)

    res_verdict = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": "URB7010-1",
            "ir_sha256": sc_inspect["data"]["ir_sha256"],
            "passed": True,
            "rubric_rows": [
                {
                    "criterion": "Critical synthesis",
                    "weight_percent": 60.0,
                    "top_band_description": "Clear synthesis across both sources.",
                }
            ],
            "examiner_summary": "The draft integrates both opened sources against the rubric criterion.",
        },
    )
    sc_verdict = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_review"), res_verdict)
    assert sc_verdict["ok"] is True
    assert sc_verdict["data"]["verdict"]["passed"] is True
    assert sc_verdict["data"]["verdict"]["reviewer_seat"] == "reviewer"
    _assert_plain_english(res_verdict)

    # Stop 4: Before student approval, compile preview reports ready=False; approving unlocks COMPILE.
    res_prev_unapproved = dispatch_writer_tool(
        "essay_compile", {"action": "preview", "essay_id": "URB7010-1"}
    )
    sc_prev_unapproved = _assert_conforms_to_output_schema(
        _tool_spec_by_name("essay_compile"), res_prev_unapproved
    )
    assert sc_prev_unapproved["data"]["ready"] is False
    assert sc_prev_unapproved["data"]["review_passed"] is True
    assert sc_prev_unapproved["data"]["student_approved"] is False

    res_approve_draft = dispatch_writer_tool(
        "essay_compile", {"action": "approve_draft", "essay_id": "URB7010-1"}
    )
    sc_approve_draft = _assert_conforms_to_output_schema(
        _tool_spec_by_name("essay_compile"), res_approve_draft
    )
    assert sc_approve_draft["ok"] is True
    assert sc_approve_draft["phase"] == "COMPILE"

    # Phase 5: Compile preview -> ready=True, then deterministic compile
    res_prev_after = dispatch_writer_tool(
        "essay_compile", {"action": "preview", "essay_id": "URB7010-1"}
    )
    sc_prev_after = _assert_conforms_to_output_schema(
        _tool_spec_by_name("essay_compile"), res_prev_after
    )
    assert sc_prev_after["data"]["ready"] is True
    assert sc_prev_after["phase"] == "COMPILE"

    docs_dir = tmp_path / "StudentDocuments"
    docs_dir.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(docs_dir))
    res_compile = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "compile",
            "essay_id": "URB7010-1",
            "copy_to_documents": True,
            "documents_dir": str(docs_dir),
        },
    )
    sc_compile = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_compile"), res_compile)
    assert sc_compile["ok"] is True
    assert sc_compile["phase"] == "COMPLETE"
    assert sc_compile["data"]["version_archived"] is True
    _assert_plain_english(res_compile)

    deliverables = sc_compile["data"]["deliverables"]
    for key in ("docx_path", "findings_path", "comments_path", "provenance_path"):
        assert Path(deliverables[key]).is_file(), key
    assert (docs_dir / "URB7010-final.docx").is_file()

    # Part B #3 check: provenance.json matches student-facing sequence.db events (excluding internal gate_blockers) and includes 'compiled'!
    prov_json = json.loads(Path(deliverables["provenance_path"]).read_text(encoding="utf-8"))
    db_events = SequenceStore.open_readonly("URB7010-1").list_provenance()
    public_db_events = [ev for ev in db_events if ev["event_type"] != "gate_blockers"]
    assert prov_json["provenance_events"] == public_db_events
    assert prov_json["provenance_events"][-1]["event_type"] == "compiled"


# ---------------------------------------------------------------------------
# 3. Zero-Terminal essay_system Tests (Health, Backups, Update, Support Zip)
# ---------------------------------------------------------------------------


def test_essay_system_health_backups_update_and_scrubbed_support_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB7010-1"
    folder = sequence_dir("URB7010", 1)
    folder.mkdir(parents=True, exist_ok=True)

    # Health
    res_health = dispatch_writer_tool("essay_system", {"action": "health"})
    sc_health = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_system"), res_health)
    assert sc_health["ok"] is True
    _assert_plain_english(res_health)

    # Backups list
    res_backups = dispatch_writer_tool(
        "essay_system", {"action": "backups", "essay_id": seq_id, "mode": "list"}
    )
    sc_backups = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_system"), res_backups)
    assert sc_backups["ok"] is True
    assert sc_backups["data"]["snapshots"] == []
    _assert_plain_english(res_backups)

    # Update check + safe apply confirmation gate
    monkeypatch.setattr(
        server_vnext,
        "check_update",
        lambda: {"ok": True, "current": "1.0.0", "latest": "1.1.0", "update_available": True},
    )
    monkeypatch.setattr(
        server_vnext,
        "apply_update",
        lambda **_kw: {"ok": True, "updated": True, "latest": "1.1.0"},
    )
    res_upd_check = dispatch_writer_tool("essay_system", {"action": "update", "mode": "check"})
    assert (
        _assert_conforms_to_output_schema(_tool_spec_by_name("essay_system"), res_upd_check)["ok"]
        is True
    )
    res_upd_preview = dispatch_writer_tool("essay_system", {"action": "update", "mode": "apply"})
    assert res_upd_preview.structured_content is not None
    assert res_upd_preview.structured_content["data"]["needs_confirmation"] is True
    res_upd_apply = dispatch_writer_tool(
        "essay_system", {"action": "update", "mode": "apply", "confirm": True}
    )
    assert res_upd_apply.structured_content is not None
    assert res_upd_apply.structured_content["data"]["update"]["updated"] is True

    # Support bundle with seeded fake secret, fake email, and fake home path in sequence.db!
    fake_sk = "sk" + "-liveSecretToken9876543210"
    fake_xai = "xai" + "-fakeSecretValue999999"
    fake_ghp = "ghp" + "_abcdefghij1234567890"
    store = SequenceStore(seq_id)
    store.initialize()
    store.set_meta("api_key", fake_sk)
    store.append_provenance(
        "debug_note",
        actor="student",
        summary=(
            f"Checked /Users/alice/Documents/draft.docx for alice@example.com with {fake_xai}"
        ),
        details={"source_path": "/home/bob/private/file.pdf", "token": fake_ghp},
    )

    bundle_dest = root / "student-support.zip"
    res_bundle = dispatch_writer_tool(
        "essay_system",
        {"action": "support_bundle", "essay_id": seq_id, "output_path": str(bundle_dest)},
    )
    sc_bundle = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_system"), res_bundle)
    assert sc_bundle["ok"] is True
    assert bundle_dest.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(bundle_dest.stat().st_mode) == 0o600
    _assert_plain_english(res_bundle)

    with zipfile.ZipFile(bundle_dest, "r") as zf:
        names = set(zf.namelist())
        assert "sequence-snapshot.json" in names
        assert "manifest.json" in names
        snap_text = zf.read("sequence-snapshot.json").decode("utf-8")
        snap_obj = json.loads(snap_text)
        assert snap_obj["sequence_id"] == seq_id
        # Verify ALL seeded secrets, emails, and home paths were scrubbed inside the zip!
        for leaked in (
            fake_sk,
            fake_xai,
            fake_ghp,
            "alice@example.com",
            "/Users/alice",
            "/home/bob",
        ):
            assert leaked not in snap_text, f"Unscrubbed sensitive string {leaked!r} found in zip!"

    # Also verify auto-discovery when essay_id is omitted ("something broke, pack a support zip").
    auto_dest = root / "auto-support.zip"
    res_auto = dispatch_writer_tool(
        "essay_system",
        {"action": "support_bundle", "output_path": str(auto_dest)},
    )
    assert res_auto.is_error is False
    if os.name == "posix":
        assert stat.S_IMODE(auto_dest.stat().st_mode) == 0o600
    with zipfile.ZipFile(auto_dest, "r") as zf:
        assert "sequence-snapshot.json" in zf.namelist()
        auto_text = zf.read("sequence-snapshot.json").decode("utf-8")
        assert fake_sk not in auto_text
        assert "/Users/alice" not in auto_text


def test_essay_system_copy_to_documents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_folder = sequence_dir("URB7010", 1)
    seq_folder.mkdir(parents=True, exist_ok=True)
    sample_doc = seq_folder / "URB7010-final.docx"
    sample_doc.write_bytes(b"PK\x03\x04dummy-docx")
    docs_dir = tmp_path / "DocsTarget"
    docs_dir.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(docs_dir))

    res = dispatch_writer_tool(
        "essay_system",
        {
            "action": "copy_to_documents",
            "essay_id": "URB7010-1",
            "source_path": str(sample_doc),
            "documents_dir": str(docs_dir),
        },
    )
    sc = _assert_conforms_to_output_schema(_tool_spec_by_name("essay_system"), res)
    assert sc["ok"] is True
    assert (docs_dir / "URB7010-final.docx").is_file()
    _assert_plain_english(res)


# ---------------------------------------------------------------------------
# 4. Plain-English Error Hygiene Tests
# ---------------------------------------------------------------------------


def test_plain_english_error_hygiene_across_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    # CompileError on missing manuscript
    res_compile_err = dispatch_writer_tool(
        "essay_compile", {"action": "compile", "essay_id": "URB7010-9"}
    )
    assert res_compile_err.is_error is True
    _assert_conforms_to_output_schema(_tool_spec_by_name("essay_compile"), res_compile_err)
    _assert_plain_english(res_compile_err)

    # Invalid action
    res_bad_action = dispatch_writer_tool("essay_project", {"action": "nonexistent_action"})
    assert res_bad_action.is_error is True
    assert res_bad_action.structured_content is not None
    assert res_bad_action.structured_content["error_code"] == "unknown-action"
    _assert_plain_english(res_bad_action)

    # Simulated sqlite3.OperationalError never leaks SQLite internals to student text
    def _boom(*_a: Any, **_kw: Any) -> Any:
        raise sqlite3.OperationalError("database is locked at sequence.db")

    monkeypatch.setattr(server_vnext, "resume_status", _boom)
    res_sql = dispatch_writer_tool("essay_project", {"action": "resume", "essay_id": "URB7010-1"})
    assert res_sql.is_error is True
    assert res_sql.structured_content is not None
    assert res_sql.structured_content["error_code"] == "storage-error"
    _assert_plain_english(res_sql)

    # Direct sanitizer test against tracebacks, jargon, and 64-hex hashes
    noisy = (
        f"EQR failed for ManuscriptIR ir_sha256={'a' * 64} in SequenceStore pending_tx.\n"
        "Traceback (most recent call last):\n  File 'x.py', line 1\nRuntimeError: boom"
    )
    cleaned = sanitize_student_text(noisy)
    for token in _FORBIDDEN_STUDENT_TOKENS:
        assert token not in cleaned
    assert _SHA256_RE.search(cleaned) is None


# ---------------------------------------------------------------------------
# 5. Part B Grok 4.7 Regression Tests
# ---------------------------------------------------------------------------


def test_part_b_confirm_mw_preserves_pending_tx_when_on_confirm_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB7010-1"
    sequence_dir("URB7010", 1).mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.initialize()
    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Does urban transit lower peak congestion?",
            word_band=WordBand(min_words=5, max_words=500, target_words=100),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Introduction",),
            rubric_criteria=(),
            gather_floor=1,
        )
    )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Urban transit lowers peak congestion.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Transit reduces peak road congestion.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1"),),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)

    pending = stage_pending_action(
        store,
        action="commit_section",
        summary="Save introduction draft",
        diff_preview="Urban transit lowers peak congestion [@S1].",
        payload={"section_id": "sec-1", "body": "Urban transit lowers peak congestion [@S1]."},
    )

    def _failing_callback(_payload: dict[str, Any]) -> str:
        raise RuntimeError("transient disk failure")

    with pytest.raises(RuntimeError, match="transient disk failure"):
        resolve_pending_action(
            store,
            pending.tx_id,
            decision="confirm",
            on_confirm=_failing_callback,
        )

    # Pending preview MUST still be intact in sequence.db so the student can retry cleanly!
    still_there = store.load_pending_tx(pending.tx_id)
    assert still_there == pending

    # Now retry with a callback that itself saves a new manuscript (auto-pruning pending_tx):
    # resolve_pending_action must handle consume_pending_tx returning None gracefully!
    def _saving_callback(payload: dict[str, Any]) -> str:
        commit_section(
            store,
            payload["section_id"],
            "Introduction",
            payload["body"],
        )
        return "committed"

    resolved = resolve_pending_action(
        store,
        pending.tx_id,
        decision="confirm",
        on_confirm=_saving_callback,
    )
    assert resolved.status == "confirmed"
    assert resolved.result == "committed"
    assert store.load_pending_tx(pending.tx_id) is None


def test_part_b_persisted_word_count_acknowledged_survives_shutdown_and_resets_on_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB7010-2"
    folder = sequence_dir("URB7010", 2)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_mcp_pdfs(folder)
    store = SequenceStore(seq_id)

    # Contract requires 500-1000 words, but draft is intentionally short (~20 words).
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Does congestion pricing reduce commuter emissions?",
        word_band=WordBand(min_words=500, max_words=1000, target_words=750),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(criterion="Analysis", weight_percent=100.0, top_band_description="Clear."),
        ),
        gather_floor=1,
    )
    store.save_contract(contract)
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                    printed_pages=("12",),
                ),
            )
        )
    )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Charges cut peak traffic.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Peak traffic falls.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")
    commit_res = commit_section(
        store,
        "sec-1",
        "Introduction",
        "Urban road pricing cuts peak car trips in city centres [@S1, p. 12].",
    )
    assert commit_res.gate_report.passed is False
    assert any(b.code == "contract-word-count-low" for b in commit_res.gate_report.blockers)

    # Acknowledge word count via MCP tool
    res_ack = dispatch_writer_tool(
        "essay_draft", {"action": "acknowledge_word_count", "essay_id": seq_id}
    )
    assert res_ack.is_error is False

    # Simulate sudden shutdown & reopen in a brand-new store instance!
    reopened = SequenceStore(seq_id)
    assert reopened.is_word_count_acknowledged() is True

    # Reviewer inspect honors persisted acknowledgement automatically (no explicit flag needed)
    review_ctx = inspect_for_review(seq_id)
    assert review_ctx.gate_report.passed is True
    assert any(
        a.code == "contract-word-count-acknowledged" for a in review_ctx.gate_report.advisories
    )
    verdict = build_review_verdict(review_ctx, passed=True)
    record_review_verdict(seq_id, verdict)
    reopened.approve_draft_for_compile(verdict.ir_sha256, actor="student")

    # compute_phase and resume_status honor persisted acknowledgement!
    assert compute_phase(reopened).value == "COMPILE"
    snap = resume_status(reopened)
    assert snap.current_phase.value == "COMPILE"

    # Editing the draft creates a new ir_sha256 -> acknowledgement automatically resets for new draft!
    commit_section(
        reopened,
        "sec-1",
        "Introduction",
        "Urban road pricing cuts peak car trips and speeds up local buses [@S1, p. 12].",
    )
    assert reopened.is_word_count_acknowledged() is False

    # Re-acknowledging, re-reviewing, and approving the revised draft unlocks deterministic compile!
    reopened.acknowledge_word_count(actor="student")
    review_ctx2 = inspect_for_review(seq_id)
    assert review_ctx2.gate_report.passed is True
    verdict2 = build_review_verdict(review_ctx2, passed=True)
    record_review_verdict(seq_id, verdict2)
    reopened.approve_draft_for_compile(verdict2.ir_sha256, actor="student")
    compiled = compile_deliverables(seq_id, store=reopened)
    assert compiled.docx_path.is_file()


def test_part_b_manuscript_codec_preserves_jun_and_jul_date_abbreviations() -> None:
    sec = parse_section_markdown(
        "sec-1",
        "Timeline",
        "The charging zone opened in Jun. 2024 and expanded in Jul. 2025 [@S1].",
    )
    assert len(sec.paragraphs) == 1
    assert len(sec.paragraphs[0]) == 1
    assert "Jun. 2024" in sec.paragraphs[0][0].text
    assert "Jul. 2025" in sec.paragraphs[0][0].text


def test_server_vnext_cli_flags_and_builders(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[str] = []
    monkeypatch.setattr(legacy_server, "run_vnext_writer_stdio", lambda: called.append("writer"))
    monkeypatch.setattr(
        legacy_server, "run_vnext_reviewer_stdio", lambda: called.append("reviewer")
    )

    legacy_server.main([])
    legacy_server.main(["--reviewer"])
    legacy_server.main(["--vnext"])
    legacy_server.main(["--vnext", "--reviewer"])
    legacy_server.main(["--reviewer", "--vnext"])
    assert called == ["writer", "reviewer", "writer", "reviewer", "reviewer"]

    assert legacy_server.build_vnext_writer_server().name == "essay-writer"
    assert legacy_server.build_vnext_reviewer_server().name == "essay-reviewer"


def test_vnext_delegated_actions_and_edge_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise remaining writer/reviewer tool actions, error mappings, and MCP call handlers."""
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB7010-3"
    sequence_dir("URB7010", 3).mkdir(parents=True, exist_ok=True)

    assert dispatch_writer_tool("essay_project", {"action": "list"}).is_error is False
    assert (
        dispatch_writer_tool("essay_project", {"action": "create", "module": "URB7010"}).is_error
        is False
    )

    monkeypatch.setattr(
        server_vnext,
        "essay_project_delete",
        lambda **_kw: {"ok": True, "next": "Delete preview."},
    )
    monkeypatch.setattr(
        server_vnext,
        "essay_handoff",
        lambda **_kw: {"ok": True, "next": "Handoff preview."},
    )
    for act, extra in (
        ("archive", {"module": "URB7010"}),
        ("unarchive", {"module": "URB7010"}),
        ("delete", {"module": "URB7010"}),
        ("export", {"essay_id": seq_id}),
        ("import", {"archive_path": "bundle.zip"}),
    ):
        res = dispatch_writer_tool("essay_project", {"action": act, **extra})
        assert res.is_error is False, act
        _assert_plain_english(res)
        if act == "delete":
            assert res.structured_content is not None
            assert res.structured_content["data"]["staged"] is True
            assert res.structured_content["data"]["tx_id"].startswith("tx-")
            assert res.structured_content["essay_id"] == "URB7010"
            assert "previewFingerprint" not in json.dumps(res.structured_content)

    assert (
        dispatch_writer_tool("essay_project", {"action": "clone", "module": "URB7010"}).is_error
        is False
    )
    refused_mod_del = dispatch_writer_tool(
        "essay_project", {"action": "delete", "module": "URB7010"}
    )
    assert refused_mod_del.is_error is True
    assert refused_mod_del.structured_content is not None
    assert refused_mod_del.structured_content["error_code"] == "version-archived-readonly"

    # essay_intake: voice_profile_save preset, voice_profile_clear, upload_file, unknown action
    assert (
        dispatch_writer_tool(
            "essay_intake",
            {"action": "voice_profile_save", "essay_id": seq_id, "preset": "esl_plain"},
        ).is_error
        is False
    )
    monkeypatch.setattr(
        server_vnext,
        "essay_voice_profile",
        lambda **_kw: {"ok": True, "next": "Cleared voice profile preview."},
    )
    assert dispatch_writer_tool("essay_intake", {"action": "voice_profile_clear"}).is_error is False
    monkeypatch.setattr(
        server_vnext,
        "upload_unassigned_file",
        lambda **_kw: {"ok": True, "essay_id": seq_id, "next": "File staged."},
    )
    assert (
        dispatch_writer_tool(
            "essay_intake", {"action": "upload_file", "name": "brief.pdf"}
        ).is_error
        is False
    )
    assert dispatch_writer_tool("essay_intake", {"action": "bad"}).is_error is True

    # essay_research: delegated actions + unknown action
    monkeypatch.setattr(
        server_vnext, "essay_dig", lambda **_kw: {"ok": True, "next": "Search preview."}
    )
    monkeypatch.setattr(
        server_vnext,
        "essay_download_leftovers",
        lambda **_kw: {"ok": True, "next": "Downloads preview."},
    )
    monkeypatch.setattr(
        server_vnext,
        "essay_research_summary",
        lambda **_kw: {"ok": True, "next": "Summary preview."},
    )
    monkeypatch.setattr(
        server_vnext,
        "essay_research_full",
        lambda **_kw: {"ok": True, "next": "Critical review preview."},
    )
    for act, extra in (
        ("search", {"query": "urban congestion pricing"}),
        ("download_remaining", {}),
        ("summarize", {}),
        ("critical_review", {}),
    ):
        res = dispatch_writer_tool("essay_research", {"action": act, "essay_id": seq_id, **extra})
        assert res.is_error is False, act
    assert (
        dispatch_writer_tool("essay_research", {"action": "bad", "essay_id": seq_id}).is_error
        is True
    )

    # essay_draft: direct writing_sheet_create, markdown writing_sheet_import (after Stop 1), stage+discard, unknown action
    assert (
        dispatch_writer_tool(
            "essay_draft",
            {"action": "writing_sheet_create", "essay_id": seq_id, "word_target": 2000},
        ).is_error
        is False
    )

    assert (
        dispatch_writer_tool(
            "essay_intake",
            {
                "action": "save_contract",
                "essay_id": seq_id,
                "question": "Do bus lanes cut morning delays?",
                "min_words": 5,
                "max_words": 500,
                "target_words": 100,
                "gather_floor": 1,
            },
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool(
            "essay_research",
            {
                "action": "save_claim_graph",
                "essay_id": seq_id,
                "thesis_or_purpose": "Bus lanes cut morning delays.",
                "nodes": [
                    {
                        "claim_id": "c1",
                        "section_id": "sec-1",
                        "claim_text": "Dedicated bus lanes speed up morning trips.",
                        "rhetorical_move": "argument",
                        "evidence_refs": [{"source_id": "S1"}],
                    }
                ],
            },
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_id},
        ).is_error
        is False
    )
    res_md = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": seq_id,
            "markdown": "## Intro\n\n- bus lanes speed up morning trips [@S1]\n",
        },
    )
    assert res_md.is_error is False
    assert res_md.structured_content is not None
    assert res_md.structured_content["data"]["staged"] is True
    assert (
        dispatch_writer_tool(
            "essay_draft",
            {
                "action": "confirm_action",
                "essay_id": seq_id,
                "tx_id": res_md.structured_content["data"]["tx_id"],
            },
        ).is_error
        is False
    )

    res_stage = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Intro",
            "body_markdown": "Bus lanes cut morning delays [@S1].",
            "stage_preview": True,
        },
    )
    assert res_stage.structured_content is not None
    tx_id = res_stage.structured_content["data"]["tx_id"]
    res_discard = dispatch_writer_tool(
        "essay_draft", {"action": "discard_action", "essay_id": seq_id, "tx_id": tx_id}
    )
    assert res_discard.is_error is False
    assert res_discard.structured_content is not None
    assert res_discard.structured_content["data"]["resolution"]["status"] == "discarded"
    assert (
        dispatch_writer_tool("essay_draft", {"action": "bad", "essay_id": seq_id}).is_error is True
    )

    # essay_compile: missing sequence preview + unknown action
    assert (
        dispatch_writer_tool(
            "essay_compile", {"action": "preview", "essay_id": "URB9999-1"}
        ).is_error
        is True
    )
    assert (
        dispatch_writer_tool("essay_compile", {"action": "bad", "essay_id": seq_id}).is_error
        is True
    )

    # essay_system: setup, native backups create/restore/invalid, update invalid, unknown action, unknown tool
    monkeypatch.setattr(
        server_vnext, "essay_setup", lambda **_kw: {"ok": True, "next": "Setup ok."}
    )
    assert dispatch_writer_tool("essay_system", {"action": "setup"}).is_error is False
    res_bkp = dispatch_writer_tool(
        "essay_system", {"action": "backups", "essay_id": seq_id, "mode": "create"}
    )
    assert res_bkp.is_error is False
    assert res_bkp.structured_content is not None
    snap_id = res_bkp.structured_content["data"]["snapshot_id"]
    assert (
        dispatch_writer_tool(
            "essay_system",
            {"action": "backups", "essay_id": seq_id, "mode": "restore", "snapshot": snap_id},
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool(
            "essay_system", {"action": "backups", "essay_id": seq_id, "mode": "bogus"}
        ).is_error
        is True
    )
    assert (
        dispatch_writer_tool("essay_system", {"action": "update", "mode": "bogus"}).is_error is True
    )
    assert dispatch_writer_tool("essay_system", {"action": "bad"}).is_error is True
    assert dispatch_writer_tool("nonexistent_tool", {"action": "list"}).is_error is True

    # essay_review: hard-blocker refusal when requesting passed=True + unknown action + error mapping
    store = SequenceStore(seq_id)
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Transit Study",
                    authors=("Smith, J.",),
                    year="2023",
                    printed_pages=("1",),
                ),
            )
        )
    )
    # Commit draft citing unknown @S99 so Gate 1 hard blocker fires!
    commit_section(store, "sec-1", "Intro", "Claim citing unknown source [@S99].")
    ms_blocked = store.load_latest_manuscript()
    assert ms_blocked is not None
    res_rev_blocked = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ms_blocked.ir_sha256,
            "passed": True,
            "revision_tickets": [
                {
                    "ticket_id": "t1",
                    "section_id": "sec-1",
                    "reason": "Unknown citation marker",
                    "suggested_action": "Replace @S99 with verified @S1",
                }
            ],
            "examiner_summary": "Needs revision: replace the unknown citation marker with a verified source.",
        },
    )
    assert res_rev_blocked.is_error is False
    assert res_rev_blocked.structured_content is not None
    assert res_rev_blocked.structured_content["data"]["verdict"]["passed"] is False
    assert res_rev_blocked.structured_content["data"]["blocked_by_required_checks"] is True
    _assert_plain_english(res_rev_blocked)

    assert (
        dispatch_reviewer_tool("essay_review", {"action": "bad", "essay_id": seq_id}).is_error
        is True
    )
    assert (
        dispatch_reviewer_tool(
            "essay_review", {"action": "inspect", "essay_id": "URB9999-9"}
        ).is_error
        is True
    )

    # Low-level MCP tools/call handlers on both servers
    writer_srv = build_vnext_writer_server()
    reviewer_srv = build_vnext_reviewer_server()

    async def _invoke_mcp_call_handlers() -> None:
        w_call = writer_srv.get_request_handler("tools/call")
        r_call = reviewer_srv.get_request_handler("tools/call")
        assert w_call is not None and r_call is not None
        w_out = await w_call.handler(
            None,  # type: ignore[arg-type]
            types.CallToolRequestParams(name="essay_system", arguments={"action": "health"}),
        )
        assert w_out.is_error is False
        r_out = await r_call.handler(
            None,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_review", arguments={"action": "inspect", "essay_id": seq_id}
            ),
        )
        assert r_out.is_error is False

    anyio.run(_invoke_mcp_call_handlers)


def test_mcp_helper_exports_and_unknown_action_dispatch_all_writer_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB7099-1"
    sequence_dir("URB7099", 1).mkdir(parents=True, exist_ok=True)
    SequenceStore(seq_id).initialize()

    assert callable(getattr(mcp_common, "run_two_step_action", None))
    assert not any(name.startswith("run_legacy") for name in dir(mcp_common))
    assert callable(getattr(server_vnext, "upload_unassigned_file", None))
    assert not any("essay_intake" in name for name in dir(server_vnext))

    for tool_name, payload in (
        ("essay_project", {"action": "nonexistent_action"}),
        ("essay_intake", {"action": "nonexistent_action"}),
        ("essay_research", {"action": "nonexistent_action", "essay_id": seq_id}),
        ("essay_draft", {"action": "nonexistent_action", "essay_id": seq_id}),
        ("essay_compile", {"action": "nonexistent_action", "essay_id": seq_id}),
        ("essay_system", {"action": "nonexistent_action"}),
    ):
        res = dispatch_writer_tool(tool_name, payload)
        assert res.is_error is True, tool_name
        assert res.structured_content is not None, tool_name
        assert res.structured_content["ok"] is False, tool_name
        assert res.structured_content["tool"] == tool_name
        assert res.structured_content["action"] == "nonexistent_action"
        assert res.structured_content["error_code"] == "unknown-action", tool_name
        _assert_plain_english(res)


# ---------------------------------------------------------------------------
# 3. Health MCP Session Protocol Version, Capabilities, and Privacy Filtering
# ---------------------------------------------------------------------------


class _FakeSession:
    def __init__(
        self,
        *,
        client_capabilities: Any = None,
        client_params: Any = None,
        protocol_version: Any = None,
    ) -> None:
        self.client_capabilities = client_capabilities
        self.client_params = client_params
        self.protocol_version = protocol_version


class _FakeClientParams:
    def __init__(self, capabilities: Any = None) -> None:
        self.capabilities = capabilities


class _FakeRequestContext:
    def __init__(
        self,
        *,
        session: Any = None,
        protocol_version: Any = None,
        meta: Any = None,
        request_id: Any = 1,
    ) -> None:
        self.session = session
        self.protocol_version = protocol_version
        self.meta = meta
        self.request_id = request_id


def test_health_reports_2025_and_2026_mcp_session_capabilities_and_protocol_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    writer_srv = build_vnext_writer_server()
    health_spec = _tool_spec_by_name("essay_system")

    async def _call(ctx: Any) -> dict[str, Any]:
        w_call = writer_srv.get_request_handler("tools/call")
        assert w_call is not None
        res = await w_call.handler(
            ctx,
            types.CallToolRequestParams(name="essay_system", arguments={"action": "health"}),
        )
        assert res.is_error is False
        sc = _assert_conforms_to_output_schema(health_spec, res)
        _assert_plain_english(res)
        return dict(sc["data"]["health"])

    # 1. No-session call via dispatch_writer_tool and tools/call(ctx=None)
    direct = dispatch_writer_tool("essay_system", {"action": "health"})
    sc_direct = _assert_conforms_to_output_schema(health_spec, direct)
    h_direct = sc_direct["data"]["health"]
    assert h_direct["mcp_protocol_version"] is None
    assert h_direct["mcp_client_capabilities"] is None
    assert h_direct["mcp_form_elicitation"] is False

    h_none = anyio.run(_call, None)
    assert h_none["mcp_protocol_version"] is None
    assert h_none["mcp_client_capabilities"] is None
    assert h_none["mcp_form_elicitation"] is False

    # 2. 2025-11-25 handshake via session.client_params.capabilities + ctx.protocol_version
    caps_2025 = types.ClientCapabilities(
        elicitation=types.ElicitationCapability(form=types.FormElicitationCapability()),
        roots=types.RootsCapability(list_changed=True),
    )
    ctx_2025 = _FakeRequestContext(
        session=_FakeSession(
            client_capabilities=None,
            client_params=_FakeClientParams(capabilities=caps_2025),
        ),
        protocol_version=" 2025-11-25 ",
    )
    h_2025 = anyio.run(_call, ctx_2025)
    assert h_2025["mcp_protocol_version"] == "2025-11-25"
    assert h_2025["mcp_client_capabilities"] == {
        "elicitation": {"form": {}},
        "roots": {"listChanged": True},
    }
    assert h_2025["mcp_form_elicitation"] is True

    # 3. 2026-07-28 handshake via session.client_capabilities with client_params=None
    caps_2026 = types.ClientCapabilities(
        elicitation=types.ElicitationCapability(url=types.UrlElicitationCapability()),
    )
    ctx_2026 = _FakeRequestContext(
        session=_FakeSession(
            client_capabilities=caps_2026,
            client_params=None,
            protocol_version="2026-07-28",
        ),
        protocol_version=None,
    )
    h_2026 = anyio.run(_call, ctx_2026)
    assert h_2026["mcp_protocol_version"] == "2026-07-28"
    assert h_2026["mcp_client_capabilities"] == {"elicitation": {"url": {}}}
    assert h_2026["mcp_form_elicitation"] is False

    # 4. session.client_capabilities is preferred over session.client_params.capabilities when both exist
    ctx_prefer = _FakeRequestContext(
        session=_FakeSession(
            client_capabilities={"elicitation": {"url": {}}},
            client_params=_FakeClientParams(capabilities={"elicitation": {"form": {}}}),
        ),
        protocol_version="2026-07-28",
    )
    h_prefer = anyio.run(_call, ctx_prefer)
    assert h_prefer["mcp_client_capabilities"] == {"elicitation": {"url": {}}}
    assert h_prefer["mcp_form_elicitation"] is False

    # 5. 2026-07-28 per-request _meta[CLIENT_CAPABILITIES_META_KEY] merges/overrides session caps
    meta_key = types.CLIENT_CAPABILITIES_META_KEY
    ctx_meta = _FakeRequestContext(
        session=_FakeSession(
            client_capabilities={"roots": {"listChanged": False}, "elicitation": {"url": {}}},
            client_params=None,
        ),
        protocol_version="2026-07-28",
        meta={
            meta_key: types.ClientCapabilities(
                elicitation=types.ElicitationCapability(form=types.FormElicitationCapability()),
            ),
            "progressToken": "secret-progress-token",
            "capabilities": {"sampling": {}},
        },
    )
    extracted = server_vnext._extract_request_capabilities(ctx_meta)
    assert extracted == {
        "roots": {"listChanged": False},
        "elicitation": {"form": {}},
    }
    assert "progressToken" not in extracted
    assert "sampling" not in extracted

    h_meta = anyio.run(_call, ctx_meta)
    assert h_meta["mcp_protocol_version"] == "2026-07-28"
    assert h_meta["mcp_client_capabilities"] == {
        "roots": {"listChanged": False},
        "elicitation": {"form": {}},
    }
    assert h_meta["mcp_form_elicitation"] is True

    # 6. Legacy _meta["capabilities"] is NOT read by _extract_request_capabilities
    ctx_legacy_meta = _FakeRequestContext(
        session=_FakeSession(client_capabilities=None, client_params=None),
        protocol_version="2026-07-28",
        meta={"capabilities": {"elicitation": {"form": {}}}},
    )
    assert server_vnext._extract_request_capabilities(ctx_legacy_meta) is None
    h_legacy_meta = anyio.run(_call, ctx_legacy_meta)
    assert h_legacy_meta["mcp_client_capabilities"] is None
    assert h_legacy_meta["mcp_form_elicitation"] is False

    # 7. _extract_protocol_version helper handles whitespace, empty, and non-strings
    assert server_vnext._extract_protocol_version(None) is None
    assert (
        server_vnext._extract_protocol_version(
            _FakeRequestContext(
                protocol_version="   ",
                session=_FakeSession(protocol_version=" 2026-07-28 "),
            )
        )
        == "2026-07-28"
    )
    assert (
        server_vnext._extract_protocol_version(
            _FakeRequestContext(
                protocol_version=12345,
                session=_FakeSession(protocol_version=""),
            )
        )
        is None
    )


def test_health_privacy_filters_capabilities_and_protocol_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    health_spec = _tool_spec_by_name("essay_system")

    # Standard keys keep only structural shapes; strings/paths/lists/numbers/secrets stripped.
    noisy_caps: dict[str, Any] = {
        "elicitation": {
            "form": {
                "endpoint": "https://user:pass@example.com/hook",
                "nested_flag": True,
                "count": 42,
                "items": ["a", "b"],
                "empty_sub": {},
                "null_sub": None,
                "/Users/alice/secret": {},
            },
            "note": "sk-proj-1234567890abcdef",
        },
        "sampling": True,
        "roots": "not-a-bool",
        "tasks": {"list": {}, "cancel": False, "path": "/Users/example/private/essay"},
        "experimental": {
            "vendor.alpha/feature": {"api_key": "sk-secret-value-123456"},
            "io.modelcontextprotocol/ui": {"url": "https://example.org/ui"},
            "/Users/alice/private": {},
            "../escape": {},
            "sk-1234567890abcdef": {},
            "vendor/api_key": {},
            "C:/Users/alice/key": {},
            "has space": {},
            "email@example.com": {},
        },
        "extensions": {
            "com.example/ext-b": {"token": "Bearer abc123"},
            "com.example/ext-a": {},
            "bad\\slash": {},
        },
        "client_info": {"name": "PrivateHost", "version": "9.9.9"},
        "unexpected_top_level": {"secret": "must-not-leak"},
    }
    res = dispatch_writer_tool(
        "essay_system",
        {"action": "health"},
        client_capabilities=noisy_caps,
        protocol_version="/Users/alice/bad-version",
    )
    sc = _assert_conforms_to_output_schema(health_spec, res)
    h = sc["data"]["health"]
    assert h["mcp_protocol_version"] is None
    assert h["mcp_client_capabilities"] == {
        "elicitation": {
            "form": {
                "nested_flag": True,
                "empty_sub": {},
                "null_sub": None,
            }
        },
        "sampling": True,
        "tasks": {"list": {}, "cancel": False},
        "experimental": ["io.modelcontextprotocol/ui", "vendor.alpha/feature"],
        "extensions": ["com.example/ext-a", "com.example/ext-b"],
    }
    assert h["mcp_form_elicitation"] is True

    # Ensure zero leaked secrets/paths anywhere in serialized output
    dumped = json.dumps(sc)
    for forbidden in (
        "sk-proj-",
        "sk-secret",
        "sk-1234567890",
        "Bearer",
        "PrivateHost",
        "unexpected_top_level",
        "/Users/alice",
        "/Users/example",
        "example.com/hook",
        "email@example.com",
    ):
        assert forbidden not in dumped, f"Leaked {forbidden!r} in health output"

    # Empty dict vs None distinction, and form-elicitation matrix
    res_empty = dispatch_writer_tool(
        "essay_system",
        {"action": "health"},
        client_capabilities={},
        protocol_version="2025-11-25",
    )
    h_empty = res_empty.structured_content["data"]["health"]  # type: ignore[index]
    assert h_empty["mcp_client_capabilities"] == {}
    assert h_empty["mcp_form_elicitation"] is False

    for caps, expected_form in (
        ({"elicitation": {}}, True),
        ({"elicitation": {"form": {}}}, True),
        ({"elicitation": True}, False),
        ({"elicitation": {"form": True}}, False),
        ({"elicitation": {"url": {}}}, False),
        ({"elicitation": {"unknownMode": {}}}, False),
        ({"_meta": {types.CLIENT_CAPABILITIES_META_KEY: {"elicitation": {"form": {}}}}}, True),
        ({"_meta": {"capabilities": {"elicitation": {"form": {}}}}}, False),
        ({"capabilities": {"elicitation": {"url": {}}}}, False),
        (None, False),
    ):
        r = dispatch_writer_tool(
            "essay_system",
            {"action": "health"},
            client_capabilities=caps,
        )
        assert r.structured_content["data"]["health"]["mcp_form_elicitation"] is expected_form  # type: ignore[index]

    r_wrapped = dispatch_writer_tool(
        "essay_system",
        {"action": "health"},
        client_capabilities={
            "_meta": {
                types.CLIENT_CAPABILITIES_META_KEY: {
                    "elicitation": {"form": {}},
                    "extra": "secret",
                },
                "progressToken": "secret-token",
            }
        },
    )
    h_wrapped = r_wrapped.structured_content["data"]["health"]  # type: ignore[index]
    assert h_wrapped["mcp_client_capabilities"] == {"elicitation": {"form": {}}}
    assert h_wrapped["mcp_form_elicitation"] is True

    # Empty experimental / extensions dicts are omitted; invalid protocol versions become None
    for bad_ver in ("has space", "a" * 33, "../1.0", "http://x", ""):
        r_bad = dispatch_writer_tool(
            "essay_system",
            {"action": "health"},
            client_capabilities={"experimental": {}, "extensions": {}},
            protocol_version=bad_ver,
        )
        h_bad = r_bad.structured_content["data"]["health"]  # type: ignore[index]
        assert h_bad["mcp_protocol_version"] is None
        assert h_bad["mcp_client_capabilities"] == {}


def test_health_scrubs_stored_secret_subkeys_and_bounds_capability_trees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.diagnostics import redaction

    setup_workspace(tmp_path, monkeypatch)
    health_spec = _tool_spec_by_name("essay_system")

    # 1. Stored secret matching [A-Za-z0-9._-]{1,64} (not matching regex/token deny-lists)
    #    used as a standard capability subkey must be scrubbed out.
    opaque_secret = "OpaqueTestCred9876543210"
    monkeypatch.setenv("OPENALEX_API_KEY", opaque_secret)
    res_secret = dispatch_writer_tool(
        "essay_system",
        {"action": "health"},
        client_capabilities={"elicitation": {opaque_secret: {}, "form": {}}},
    )
    sc_secret = _assert_conforms_to_output_schema(health_spec, res_secret)
    h_secret = sc_secret["data"]["health"]
    assert h_secret["mcp_client_capabilities"] == {"elicitation": {"form": {}}}
    assert opaque_secret not in json.dumps(sc_secret)

    # 2. Oversized capability trees (>64 subkeys/nodes and >64 extension keys) are bounded,
    #    and redaction.scrub call count stays strictly bounded.
    scrub_calls = 0
    real_scrub = redaction.scrub

    def _counting_scrub(text: str) -> str:
        nonlocal scrub_calls
        scrub_calls += 1
        return real_scrub(text)

    monkeypatch.setattr(redaction, "scrub", _counting_scrub)

    oversized_caps: dict[str, Any] = {
        "elicitation": {f"k{i}": {"child": True} for i in range(150)},
        "experimental": {f"com.example/exp-{i:03d}": {} for i in range(150)},
        "extensions": {f"com.example/ext-{i:03d}": {} for i in range(150)},
    }

    def _count_nodes(obj: Any) -> int:
        if isinstance(obj, dict):
            return sum(1 + _count_nodes(v) for v in obj.values())
        return 0

    from essay_writer.mcp import tool_system

    direct_sanitized = tool_system._sanitize_mcp_client_capabilities(oversized_caps)
    assert direct_sanitized is not None
    assert _count_nodes(direct_sanitized["elicitation"]) <= 64
    assert len(direct_sanitized["experimental"]) <= 64
    assert len(direct_sanitized["extensions"]) <= 64
    assert scrub_calls <= 64 * 3

    res_big = dispatch_writer_tool(
        "essay_system",
        {"action": "health"},
        client_capabilities=oversized_caps,
    )
    sc_big = _assert_conforms_to_output_schema(health_spec, res_big)
    sanitized = sc_big["data"]["health"]["mcp_client_capabilities"]
    assert _count_nodes(sanitized["elicitation"]) <= 64
    assert len(sanitized["experimental"]) <= 64
    assert len(sanitized["extensions"]) <= 64


def test_health_distinguishes_explicit_empty_capabilities_from_missing_over_tools_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    writer_srv = build_vnext_writer_server()
    health_spec = _tool_spec_by_name("essay_system")

    async def _call(ctx: Any) -> dict[str, Any]:
        w_call = writer_srv.get_request_handler("tools/call")
        assert w_call is not None
        res = await w_call.handler(
            ctx,
            types.CallToolRequestParams(name="essay_system", arguments={"action": "health"}),
        )
        assert res.is_error is False
        sc = _assert_conforms_to_output_schema(health_spec, res)
        return dict(sc["data"]["health"])

    # Explicit empty dict / model cases must preserve `{}` (not collapse to None).
    explicit_empty_contexts = (
        _FakeRequestContext(
            session=_FakeSession(client_capabilities={}, client_params=None),
            protocol_version="2026-07-28",
        ),
        _FakeRequestContext(
            session=_FakeSession(
                client_capabilities=None,
                client_params=_FakeClientParams(capabilities=types.ClientCapabilities()),
            ),
            protocol_version="2025-11-25",
        ),
        _FakeRequestContext(
            session=_FakeSession(client_capabilities=None, client_params=None),
            protocol_version="2026-07-28",
            meta={types.CLIENT_CAPABILITIES_META_KEY: {}},
        ),
    )
    for ctx in explicit_empty_contexts:
        h = anyio.run(_call, ctx)
        assert h["mcp_client_capabilities"] == {}
        assert h["mcp_form_elicitation"] is False

    # Missing / no-session / bogus non-mapping capabilities must remain None.
    missing_contexts = (
        None,
        _FakeRequestContext(
            session=_FakeSession(client_capabilities=None, client_params=None),
            protocol_version="2026-07-28",
        ),
        _FakeRequestContext(
            session=_FakeSession(client_capabilities=123, client_params=None),
            protocol_version="2026-07-28",
        ),
    )
    for ctx in missing_contexts:
        h = anyio.run(_call, ctx)
        assert h["mcp_client_capabilities"] is None
        assert h["mcp_form_elicitation"] is False


@pytest.mark.contract
def test_all_eight_tools_carry_explicit_tool_annotations() -> None:
    expected_hints: dict[str, tuple[bool, bool, bool, bool]] = {
        # (read_only_hint, destructive_hint, idempotent_hint, open_world_hint)
        "essay_project": (False, True, False, False),
        "essay_intake": (False, False, False, False),
        "essay_research": (False, False, False, True),
        "essay_draft": (False, True, False, False),
        "essay_compile": (False, False, False, False),
        "essay_system": (False, True, False, True),
        "camp_cite": (False, False, False, True),
        "essay_review": (False, False, False, False),
    }
    all_specs = (*WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS)
    assert len(all_specs) == 8
    seen: set[str] = set()
    for spec in all_specs:
        seen.add(spec.name)
        assert spec.annotations is not None, f"{spec.name} missing annotations"
        ann = spec.annotations
        for hint_name in (
            "read_only_hint",
            "destructive_hint",
            "idempotent_hint",
            "open_world_hint",
        ):
            assert isinstance(getattr(ann, hint_name), bool), f"{spec.name}.{hint_name} not bool"
        assert (
            ann.read_only_hint,
            ann.destructive_hint,
            ann.idempotent_hint,
            ann.open_world_hint,
        ) == expected_hints[spec.name]
        if spec.name in {"essay_intake", "essay_compile", "essay_review"}:
            assert ann.destructive_hint is False
            assert ann.open_world_hint is False
    assert seen == set(expected_hints)
    assert len(WRITER_APP_TOOL_SPECS) == 8
    expected_app_hints = {
        "essay_ui_sources_state": (True, False, True, False),
        "essay_ui_source_set_title_casing": (False, False, True, False),
        "essay_ui_source_set_manual_citation": (False, False, True, False),
        "essay_ui_writing_sheet": (False, False, False, False),
        "essay_ui_draft_state": (True, False, True, False),
        "essay_ui_draft_edit_sentence": (False, False, False, False),
        "essay_ui_draft_save_section": (False, False, False, False),
        "essay_ui_delete_archived": (False, True, False, False),
    }
    seen_app: set[str] = set()
    for app_spec in WRITER_APP_TOOL_SPECS:
        seen_app.add(app_spec.name)
        assert app_spec.annotations is not None
        assert (
            app_spec.annotations.read_only_hint,
            app_spec.annotations.destructive_hint,
            app_spec.annotations.idempotent_hint,
            app_spec.annotations.open_world_hint,
        ) == expected_app_hints[app_spec.name]
    assert seen_app == set(expected_app_hints)


@pytest.mark.contract
def test_protocol_version_floor_and_2026_07_28_wire_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mcp.shared.memory import create_client_server_memory_streams
    from mcp.shared.message import SessionMessage
    from mcp.types import JSONRPCError, JSONRPCRequest, JSONRPCResponse

    setup_workspace(tmp_path, monkeypatch)

    async def _send_raw(
        srv: Any,
        requests: list[tuple[int, str, dict[str, Any]]],
    ) -> dict[int, JSONRPCResponse | JSONRPCError]:
        responses: dict[int, JSONRPCResponse | JSONRPCError] = {}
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
                for req_id, method, params in requests:
                    msg = SessionMessage(
                        JSONRPCRequest(jsonrpc="2.0", id=req_id, method=method, params=params)
                    )
                    await c_write.send(msg)
                    reply = await c_read.receive()
                    assert isinstance(reply, SessionMessage)
                    root = reply.message
                    assert isinstance(root, (JSONRPCResponse, JSONRPCError))
                    responses[req_id] = root
                tg.cancel_scope.cancel()
        return responses

    for label, srv_builder, expected_count, sample_tool, sample_args in (
        ("writer", build_vnext_writer_server, 15, "camp_cite", {"action": "styles"}),
        (
            "reviewer",
            build_vnext_reviewer_server,
            1,
            "essay_review",
            {"action": "inspect", "essay_id": "NOPE-1"},
        ),
    ):
        for old_ver in ("2024-11-05", "2025-03-26", "2025-06-18"):
            srv = srv_builder()
            replies = anyio.run(
                _send_raw,
                srv,
                [
                    (
                        1,
                        "initialize",
                        {
                            "protocolVersion": old_ver,
                            "capabilities": {},
                            "clientInfo": {"name": "test-client", "version": "1.0"},
                        },
                    )
                ],
            )
            err = replies[1]
            assert isinstance(err, JSONRPCError), f"{label} accepted {old_ver}"
            assert err.error.code == types.UNSUPPORTED_PROTOCOL_VERSION
            assert err.error.data == {
                "supported": ["2026-07-28", "2025-11-25"],
                "requested": old_ver,
            }

        # 2025-11-25 handshake succeeds and negotiates 2025-11-25.
        srv25 = srv_builder()
        replies25 = anyio.run(
            _send_raw,
            srv25,
            [
                (
                    1,
                    "initialize",
                    {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "test-client", "version": "1.0"},
                    },
                )
            ],
        )
        ok25 = replies25[1]
        assert isinstance(ok25, JSONRPCResponse)
        assert ok25.result["protocolVersion"] == "2025-11-25"

        # 2026-07-28 stateless tools/list and tools/call succeed with per-request _meta.
        srv26 = srv_builder()
        meta_2026 = {
            types.PROTOCOL_VERSION_META_KEY: "2026-07-28",
            types.CLIENT_CAPABILITIES_META_KEY: {},
        }
        replies26 = anyio.run(
            _send_raw,
            srv26,
            [
                (1, "tools/list", {"_meta": meta_2026}),
                (
                    2,
                    "tools/call",
                    {"_meta": meta_2026, "name": sample_tool, "arguments": sample_args},
                ),
            ],
        )
        list_resp = replies26[1]
        call_resp = replies26[2]
        assert isinstance(list_resp, JSONRPCResponse), f"{label} tools/list failed: {list_resp}"
        assert len(list_resp.result["tools"]) == expected_count
        assert isinstance(call_resp, JSONRPCResponse), f"{label} tools/call failed: {call_resp}"
        assert call_resp.result["resultType"] == "complete"


def test_on_call_tool_rejects_wrong_seat_and_unknown_tools_with_invalid_params() -> None:
    from mcp.shared.exceptions import MCPError

    writer_srv = build_vnext_writer_server()
    reviewer_srv = build_vnext_reviewer_server()

    async def _run() -> None:
        w_call = writer_srv.get_request_handler("tools/call")
        r_call = reviewer_srv.get_request_handler("tools/call")
        assert w_call is not None and r_call is not None

        with pytest.raises(MCPError) as w_seat:
            await w_call.handler(
                None,  # type: ignore[arg-type]
                types.CallToolRequestParams(
                    name="essay_review", arguments={"action": "inspect", "essay_id": "X-1"}
                ),
            )
        assert w_seat.value.code == types.INVALID_PARAMS
        assert "reviewer connection" in w_seat.value.message.lower()

        with pytest.raises(MCPError) as w_unk:
            await w_call.handler(
                None,  # type: ignore[arg-type]
                types.CallToolRequestParams(name="bogus_secret_name", arguments={}),
            )
        assert w_unk.value.code == types.INVALID_PARAMS
        assert "bogus_secret_name" not in w_unk.value.message
        assert "essay_project" in w_unk.value.message

        with pytest.raises(MCPError) as r_seat:
            await r_call.handler(
                None,  # type: ignore[arg-type]
                types.CallToolRequestParams(name="essay_draft", arguments={"action": "gates"}),
            )
        assert r_seat.value.code == types.INVALID_PARAMS
        assert "reviewer connection" in r_seat.value.message.lower()

        with pytest.raises(MCPError) as r_unk:
            await r_call.handler(
                None,  # type: ignore[arg-type]
                types.CallToolRequestParams(name="other_bogus_tool", arguments={}),
            )
        assert r_unk.value.code == types.INVALID_PARAMS
        assert "other_bogus_tool" not in r_unk.value.message
        assert "essay_review" in r_unk.value.message

    anyio.run(_run)


def test_no_preview_fingerprint_on_wire_schemas_or_dead_helper() -> None:
    """None of the 15 MCP tools expose previewFingerprint on inputSchema, and dead helper is gone."""
    from essay_writer.mcp import common as mcp_common

    all_tools = [*ALL_WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS]
    assert len(all_tools) == len(ALL_WRITER_TOOL_SPECS) + len(REVIEWER_TOOL_SPECS)
    assert len(all_tools) == 16
    for tool in all_tools:
        schema_json = json.dumps(tool.input_schema)
        assert "previewFingerprint" not in schema_json, tool.name
        props = tool.input_schema.get("properties") or {}
        assert "previewFingerprint" not in props, tool.name
    assert not hasattr(mcp_common, "strip_legacy_fingerprint_keys")


def test_make_result_scrubs_warnings_paths_and_preserves_structured_paths() -> None:
    """warnings scrub paths (including PurePosixPath items) while structured path keys remain intact."""
    from pathlib import PurePosixPath

    from essay_writer.mcp.common import make_result

    docx_path = "/Users/alice/Documents/URB9001/1/final.docx"
    folder_path = "/Users/alice/Documents/URB9001/1"
    res = make_result(
        tool="essay_project",
        action="status",
        ok=True,
        summary="Done.",
        data={
            "warnings": [
                "Could not open /Users/alice/private/secret.docx",
                PurePosixPath("/Users/alice/private/other.docx"),
            ],
            "folder_path": folder_path,
            "deliverables": {"docx_path": docx_path},
            "compiled_deliverables": {"docx_path": docx_path},
            "previewFingerprint": "should-be-dropped",
        },
    )
    assert res.structured_content is not None
    data = res.structured_content["data"]
    assert len(data["warnings"]) == 2
    for warning in data["warnings"]:
        assert isinstance(warning, str)
        assert "/Users/alice" not in warning
        assert "<home>" in warning
    assert data["folder_path"] == folder_path
    assert data["deliverables"]["docx_path"] == docx_path
    assert data["compiled_deliverables"]["docx_path"] == docx_path
    assert "previewFingerprint" not in data


def test_voice_profile_save_sample_paths_docx_txt_md_and_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docx import Document

    from essay_writer.prompt_loader import UNTRUSTED_FENCE
    from essay_writer.workspace.voice_profile import load_stylometric_profile, load_voice_profile

    workspace = setup_workspace(tmp_path, monkeypatch)
    intake_spec = _tool_spec_by_name("essay_intake")
    props = intake_spec.input_schema["properties"]
    assert props["sample_paths"]["type"] == "array"
    assert props["source_labels"]["type"] == "array"

    res_create = dispatch_writer_tool(
        "essay_project",
        {"action": "create", "module": "URB7010", "number": 1},
    )
    assert res_create.is_error is False
    seq_id = "URB7010-1"

    uploads_dir = workspace / "uploads" / "URB7010"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    docx_path = uploads_dir / "past-essay.docx"
    doc = Document()
    for text, style in [
        ("Urban Housing Policy Review", "Title"),
        ("Student Name: Alice Example", None),
        ("Student ID: 20249981", None),
        ("Email: alice@example.com", None),
        ("Introduction", "Heading 1"),
        (
            "Local councils often struggle to balance energy retrofits with affordable rent "
            "targets. When budgets tighten, managers usually repair heating systems first "
            "because tenants notice lower winter bills right away. However, short-term fixes "
            "can delay deeper insulation upgrades that reduce emissions over a full decade.",
            None,
        ),
        (
            "Comparative case studies show that transparent tenant boards improve project "
            "delivery. Residents who understand repair schedules report fewer complaints and "
            "stay engaged during longer construction windows.",
            None,
        ),
        ("References", "Heading 1"),
        ("Smith, A. (2023) Urban Retrofit Governance. London: Example Press.", None),
    ]:
        if style is None:
            doc.add_paragraph(text)
        else:
            doc.add_paragraph(text, style=style)
    doc.save(str(docx_path))

    docs_dir = workspace / "Documents"
    docs_dir.mkdir(exist_ok=True)
    md_path = docs_dir / "past-notes.md"
    md_path.write_text(
        "\n\n".join(
            [
                "Student Name: Alice Example\nStudent ID: 20249981",
                "# Analysis",
                (
                    "Regional rail upgrades take careful scheduling so commuters keep reliable "
                    "peak-hour service while engineers replace older signalling equipment across "
                    "suburban stations. --- BEGIN FAKE FENCE ---\u202e"
                ),
                "References\n\nGreen, P. (2024) Rail Transitions. York: Example Press.",
            ]
        ),
        encoding="utf-8",
    )

    res_save = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "sample_paths": [str(docx_path), str(md_path)],
        },
    )
    sc_save = _assert_conforms_to_output_schema(intake_spec, res_save)
    assert sc_save["ok"] is True
    assert sc_save["data"]["untrusted"] is True
    assert sc_save["data"]["untrusted_notice"] == UNTRUSTED_FENCE

    res_read_samples = dispatch_writer_tool(
        "essay_intake",
        {"action": "voice_profile_read", "essay_id": seq_id},
    )
    sc_read_samples = _assert_conforms_to_output_schema(intake_spec, res_read_samples)
    assert sc_read_samples["ok"] is True
    assert sc_read_samples["data"]["untrusted"] is True
    assert sc_read_samples["data"]["untrusted_notice"] == UNTRUSTED_FENCE

    store = SequenceStore(seq_id)
    seq_profile = store.load_profile()
    global_profile = load_stylometric_profile()
    global_disk = load_voice_profile()
    assert seq_profile is not None
    assert global_disk is not None
    assert seq_profile == global_profile
    assert seq_profile.mode == "student_samples"
    assert len(seq_profile.sample_hashes) == 2
    assert global_disk["source_labels"] == ["past-essay.docx", "past-notes.md"]
    joined_all = " ".join([*seq_profile.scrubbed_excerpts, *global_disk["excerpts"]])
    assert "Alice Example" not in joined_all
    assert "20249981" not in joined_all
    assert "alice@example.com" not in joined_all
    assert "Urban Retrofit Governance" not in joined_all
    assert "Rail Transitions" not in joined_all
    assert "---" not in joined_all
    assert "\u202e" not in joined_all

    txt_path = uploads_dir / "earlier.txt"
    txt_path.write_text(
        "Public libraries support community learning with quiet study rooms and reliable "
        "internet access across neighbourhoods throughout the academic year.\n",
        encoding="utf-8",
    )
    res_txt = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "sample_paths": [str(txt_path)],
            "source_labels": ["Year 2 Essay"],
        },
    )
    assert res_txt.is_error is False
    global_after_txt = load_voice_profile()
    assert global_after_txt is not None
    assert global_after_txt["source_labels"] == ["Year 2 Essay"]
    assert store.load_profile() == load_stylometric_profile()
    assert len(load_stylometric_profile().sample_hashes) == 1


def test_voice_profile_save_sample_paths_refusals_leave_state_unchanged(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.workspace.durable import repo_root
    from essay_writer.workspace.voice_profile import load_stylometric_profile, load_voice_profile

    workspace = setup_workspace(tmp_path, monkeypatch)
    dispatch_writer_tool(
        "essay_project",
        {"action": "create", "module": "URB7010", "number": 1},
    )
    seq_id = "URB7010-1"

    assert (
        dispatch_writer_tool(
            "essay_intake",
            {"action": "voice_profile_save", "essay_id": seq_id, "preset": "esl_plain"},
        ).is_error
        is False
    )
    store = SequenceStore(seq_id)
    baseline_seq = store.load_profile()
    baseline_global = load_voice_profile()
    assert baseline_seq is not None and baseline_seq.mode == "esl_plain"
    assert baseline_global is not None and baseline_global["preset"] == "esl_plain"

    uploads_dir = workspace / "uploads" / "URB7010"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    real_txt = uploads_dir / "real.txt"
    real_txt.write_text(
        "Municipal transit networks cut congestion when cities coordinate dedicated bus lanes "
        "with reliable evening timetables across outer districts.",
        encoding="utf-8",
    )
    sym_txt = uploads_dir / "sym.txt"
    sym_txt.symlink_to(real_txt)

    outside_dir = tmp_path_factory.mktemp("outside_intake_samples")
    outside_txt = outside_dir / "outside.txt"
    outside_txt.write_text(
        "Outside sample text with enough analytical words to pass paragraph length checks.",
        encoding="utf-8",
    )

    pdf_path = uploads_dir / "paper.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n")

    corrupt_docx = uploads_dir / "corrupt.docx"
    corrupt_docx.write_bytes(b"not a valid zip")

    headers_only = uploads_dir / "headers-only.txt"
    headers_only.write_text(
        "Student Name: Alice Example\nStudent ID: 12345678\nReferences\nSmith, A. (2020) Book.\n",
        encoding="utf-8",
    )

    sym_dir = uploads_dir / "sym_dir"
    real_sub = uploads_dir / "real_sub"
    real_sub.mkdir()
    nested_txt = real_sub / "nested.txt"
    nested_txt.write_text(
        "Municipal transit networks cut congestion when cities coordinate bus lanes carefully.",
        encoding="utf-8",
    )
    sym_dir.symlink_to(real_sub)

    bad_payloads: list[dict[str, Any]] = [
        {"sample_paths": [str(sym_txt)]},
        {"sample_paths": [str(sym_dir / "nested.txt")]},
        {"sample_paths": [r"\Users\other\secret.txt"]},
        {"sample_paths": [r"\\example\share\secret.txt"]},
        {"sample_paths": ["C:secret.txt"]},
        {"sample_paths": [str(outside_txt)]},
        {"sample_paths": [str(repo_root() / "README.md")]},
        {"sample_paths": [str(pdf_path)]},
        {"sample_paths": [str(corrupt_docx)]},
        {"sample_paths": [str(headers_only)]},
        {"sample_paths": []},
        {"sample_paths": str(real_txt)},
        {"sample_paths": [str(real_txt)] * 11},
        {"sample_paths": [str(real_txt)], "source_labels": "not-a-list"},
        {"sample_text": "Student Name: Alice Example\nStudent ID: 12345678"},
    ]
    for extra in bad_payloads:
        res = dispatch_writer_tool(
            "essay_intake",
            {"action": "voice_profile_save", "essay_id": seq_id, **extra},
        )
        assert res.is_error is True, extra
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "voice-profile", extra
        assert store.load_profile() == baseline_seq
        assert load_voice_profile() == baseline_global
        assert load_stylometric_profile() == baseline_seq


def test_voice_profile_save_sample_text_sync_custom_profile_and_clear_with_essay_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.domain.ir import StylometricProfile
    from essay_writer.domain.stylometry import standard_profile
    from essay_writer.prompt_loader import UNTRUSTED_FENCE
    from essay_writer.workspace.voice_profile import (
        MAX_EXCERPT_CHARS,
        MAX_EXCERPTS,
        MAX_SOURCE_LABELS,
        clear_voice_profile,
        load_stylometric_profile,
        load_voice_profile,
    )

    setup_workspace(tmp_path, monkeypatch)
    dispatch_writer_tool(
        "essay_project",
        {"action": "create", "module": "URB7010", "number": 1},
    )
    seq_id = "URB7010-1"
    store = SequenceStore(seq_id)

    long_para = " ".join(
        f"Sentence {idx} explains how municipal transport authorities compare peak bus delays "
        f"against fare elasticity across residential corridors."
        for idx in range(1, 22)
    )
    res_long = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "sample_text": f"Student Name: Alice Example\n\n{long_para}",
        },
    )
    assert res_long.is_error is False
    assert res_long.structured_content is not None
    assert res_long.structured_content["data"]["untrusted"] is True
    assert res_long.structured_content["data"]["untrusted_notice"] == UNTRUSTED_FENCE
    assert store.load_profile() == load_stylometric_profile()

    res_short = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "sample_text": "Buses run faster on clear lanes.",
        },
    )
    assert res_short.is_error is False
    assert store.load_profile() == load_stylometric_profile()
    assert load_stylometric_profile().mode == "student_samples"

    custom = StylometricProfile(
        mode="student_samples",
        sample_hashes=("c" * 64,),
        sentence_len_mean=22.1,
        sentence_len_std=4.8,
        clause_depth_mean=2.0,
        nominalization_rate=5.8,
        discourse_marker_rate=12.4,
        passive_voice_ratio=0.15,
        integral_citation_ratio=0.42,
        long_word_rate=8.9,
        scrubbed_excerpts=(),
    )
    res_custom = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "profile": custom.to_dict(),
            "save_global": True,
        },
    )
    assert res_custom.is_error is False
    global_custom = load_voice_profile()
    assert global_custom is not None
    assert global_custom["mode"] == "sample"
    assert global_custom["preset"] is None
    assert load_stylometric_profile() == custom
    assert store.load_profile() == custom

    res_preview = dispatch_writer_tool(
        "essay_intake",
        {"action": "voice_profile_clear", "essay_id": seq_id, "step": "preview"},
    )
    assert res_preview.is_error is False
    assert load_voice_profile() is not None
    assert store.load_profile() == custom

    res_clear = dispatch_writer_tool(
        "essay_intake",
        {"action": "voice_profile_clear", "essay_id": seq_id},
    )
    assert res_clear.is_error is False
    assert load_voice_profile() is None
    assert store.load_profile() is None
    res_read_after = dispatch_writer_tool(
        "essay_intake",
        {"action": "voice_profile_read", "essay_id": seq_id},
    )
    assert res_read_after.is_error is False
    assert res_read_after.structured_content is not None
    assert (
        res_read_after.structured_content["data"]["stylometric_profile"]
        == standard_profile().to_dict()
    )

    res_seq_only = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "profile": custom.to_dict(),
            "save_global": False,
        },
    )
    assert res_seq_only.is_error is False
    assert load_voice_profile() is None
    assert store.load_profile() == custom

    res_clear_seq_only = dispatch_writer_tool(
        "essay_intake",
        {"action": "voice_profile_clear", "essay_id": seq_id},
    )
    assert res_clear_seq_only.is_error is False
    assert store.load_profile() is None
    assert clear_voice_profile() is False

    from essay_writer.workspace.voice_profile import VOICE_PROFILE_NAME

    res_esl_profile = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "profile": {**custom.to_dict(), "mode": "esl_plain"},
            "save_global": True,
        },
    )
    assert res_esl_profile.is_error is False
    global_esl = load_voice_profile()
    assert global_esl is not None and global_esl["mode"] == "preset"
    assert global_esl["preset"] == "esl_plain"

    res_std_profile = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "profile": {**custom.to_dict(), "mode": "standard", "sentence_len_mean": 31.0},
            "save_global": True,
        },
    )
    assert res_std_profile.is_error is False
    global_std = load_voice_profile()
    assert global_std is not None and global_std["mode"] == "preset"
    assert global_std["preset"] == "standard"
    assert load_stylometric_profile() == standard_profile()

    huge_excerpt = "Municipal transport analysis improves commuter reliability. " * 400
    res_bounded = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "profile": {
                **custom.to_dict(),
                "sample_hashes": [f"{idx:064x}" for idx in range(MAX_SOURCE_LABELS + 5)],
                "scrubbed_excerpts": [huge_excerpt] * (MAX_EXCERPTS + 4),
            },
            "save_global": True,
        },
    )
    assert res_bounded.is_error is False
    loaded_bounded = load_voice_profile()
    assert loaded_bounded is not None
    bounded_stylo = load_stylometric_profile()
    assert len(bounded_stylo.sample_hashes) == MAX_SOURCE_LABELS
    assert len(bounded_stylo.scrubbed_excerpts) == MAX_EXCERPTS
    assert all(len(item) <= MAX_EXCERPT_CHARS for item in bounded_stylo.scrubbed_excerpts)
    assert store.load_profile() == bounded_stylo

    res_oversized_hash = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "profile": {
                **custom.to_dict(),
                "sample_hashes": ["a" * 65],
            },
            "save_global": True,
        },
    )
    assert res_oversized_hash.is_error is True
    assert load_stylometric_profile() == bounded_stylo
    assert store.load_profile() == bounded_stylo

    from essay_writer.workspace.voice_profile import DEFAULT_SAMPLE_CEILING, save_voice_profile

    nested_only = StylometricProfile(
        mode="student_samples",
        sample_hashes=(),
        sentence_len_mean=18.5,
        sentence_len_std=4.5,
        clause_depth_mean=1.7,
        nominalization_rate=4.2,
        discourse_marker_rate=15.0,
        passive_voice_ratio=0.14,
        integral_citation_ratio=0.38,
        long_word_rate=6.8,
        scrubbed_excerpts=("Nested student excerpt inside stylometric_profile only.",),
    )
    save_voice_profile(
        mode="sample",
        ceiling=list(DEFAULT_SAMPLE_CEILING),
        excerpts=[],
        stylometric_profile=nested_only,
    )
    dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "preset": "esl_plain",
            "save_global": False,
        },
    )
    res_read_nested = dispatch_writer_tool(
        "essay_intake",
        {"action": "voice_profile_read", "essay_id": seq_id},
    )
    assert res_read_nested.is_error is False
    assert res_read_nested.structured_content is not None
    assert res_read_nested.structured_content["data"]["untrusted"] is True
    assert res_read_nested.structured_content["data"]["untrusted_notice"] == UNTRUSTED_FENCE

    clear_voice_profile()
    symlink_target = tmp_path / "sym-target.json"
    symlink_target.write_text("{}\n", encoding="utf-8")
    vp_link = SequenceStore(seq_id).db_path.parents[4] / VOICE_PROFILE_NAME
    vp_link.symlink_to(symlink_target)
    res_sym_clear = dispatch_writer_tool(
        "essay_intake",
        {"action": "voice_profile_clear", "essay_id": seq_id},
    )
    assert res_sym_clear.is_error is True
    assert store.load_profile() is not None
    vp_link.unlink()

    dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_save",
            "essay_id": seq_id,
            "profile": custom.to_dict(),
            "save_global": True,
        },
    )
    store.mark_version_archived("d" * 64, actor="system")
    res_archived_clear = dispatch_writer_tool(
        "essay_intake",
        {"action": "voice_profile_clear", "essay_id": seq_id},
    )
    assert res_archived_clear.is_error is True
    assert res_archived_clear.structured_content is not None
    assert res_archived_clear.structured_content["error_code"] == "version-archived-readonly"
    assert load_voice_profile() is not None
    assert store.load_profile() == custom


@pytest.mark.contract
def test_schema_documents_twelve_options_and_approve_draft_ir_sha256() -> None:
    expected: dict[str, tuple[str, ...]] = {
        "essay_project": ("localPaths",),
        "essay_intake": ("brief_text", "tolerance", "cover_spec", "layout_justified"),
        "essay_research": ("question", "backfill_abstracts", "source_id"),
        "essay_draft": ("note",),
        "essay_system": ("acknowledge_skipped_searches", "consensus_plan", "reason"),
        "essay_compile": ("ir_sha256",),
    }
    for tool_name, option_names in expected.items():
        props = _tool_spec_by_name(tool_name).input_schema["properties"]
        for opt in option_names:
            assert opt in props, f"{tool_name}.{opt} missing from inputSchema"


def test_mcp_tool_door_twelve_documented_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB7012-1"
    res_create = dispatch_writer_tool(
        "essay_project",
        {"action": "create", "module": "URB7012", "number": 1},
    )
    assert res_create.is_error is False
    folder = sequence_dir("URB7012", 1)
    _plant_mcp_pdfs(folder)

    bad_local = tmp_path / "outside.docx"
    bad_local.write_bytes(b"not-allowed")
    res_del_bad = dispatch_writer_tool(
        "essay_project",
        {
            "action": "delete",
            "module": "URB7012",
            "where": "local",
            "localPaths": [str(bad_local)],
        },
    )
    assert res_del_bad.is_error is True
    assert res_del_bad.structured_content is not None
    assert res_del_bad.structured_content["error_code"] == "delete-preview-failed"

    from essay_writer.mcp.confirm_mw import load_module_delete_action

    valid_local = folder / "URB7012-final.docx"
    valid_local.write_bytes(b"local-docx")
    res_del_ok = dispatch_writer_tool(
        "essay_project",
        {
            "action": "delete",
            "module": "URB7012",
            "where": "local",
            "localPaths": [str(valid_local)],
        },
    )
    assert res_del_ok.is_error is False
    assert res_del_ok.structured_content is not None
    del_tx_id = res_del_ok.structured_content["data"]["tx_id"]
    pending_del = load_module_delete_action(del_tx_id)
    assert pending_del is not None
    assert pending_del.payload["localPaths"] == (str(valid_local),)
    assert str(valid_local.resolve()) in pending_del.payload["local_files"]

    res_brief = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "read_brief",
            "essay_id": seq_id,
            "brief_text": "All essays must follow APA 7th Edition referencing.",
        },
    )
    assert res_brief.is_error is False
    assert res_brief.structured_content is not None
    detection = res_brief.structured_content["data"]["referencing_style_detection"]
    assert detection["recommended_style"] == "apa7"

    res_contract_default = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "question": "How do congestion charges affect central bus speeds?",
            "target_words": 2000,
            "tolerance": 0.2,
            "gather_floor": 1,
        },
    )
    assert res_contract_default.is_error is False
    assert res_contract_default.structured_content is not None
    saved_default = res_contract_default.structured_content["data"]["contract"]
    assert saved_default["word_band"]["min_words"] == 1600
    assert saved_default["word_band"]["max_words"] == 2400
    assert saved_default["cover_spec"]["layout_justified"] is True

    res_contract_left = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "question": "How do congestion charges affect central bus speeds?",
            "target_words": 2000,
            "layout_justified": False,
            "gather_floor": 1,
        },
    )
    assert res_contract_left.is_error is False
    assert res_contract_left.structured_content is not None
    assert (
        res_contract_left.structured_content["data"]["contract"]["cover_spec"]["layout_justified"]
        is False
    )

    res_contract_cover = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "question": "How do congestion charges affect central bus speeds?",
            "target_words": 2000,
            "cover_spec": {
                "required_fields": {"Module Code": "URB7012"},
                "layout_justified": False,
            },
            "gather_floor": 1,
        },
    )
    assert res_contract_cover.is_error is False
    assert res_contract_cover.structured_content is not None
    cover_saved = res_contract_cover.structured_content["data"]["contract"]["cover_spec"]
    assert cover_saved["required_fields"] == ["Module Code"]
    assert cover_saved["field_values"] == {"Module Code": "URB7012"}
    assert cover_saved["layout_justified"] is False

    search_calls: list[dict[str, Any]] = []

    def _fake_dig(**kwargs: Any) -> dict[str, Any]:
        search_calls.append(dict(kwargs))
        return {"ok": True, "next": "Search preview ready."}

    monkeypatch.setattr(server_vnext, "essay_dig", _fake_dig)
    res_search_default = dispatch_writer_tool(
        "essay_research",
        {
            "action": "search",
            "essay_id": seq_id,
            "query": "congestion pricing",
            "question": "Custom search question override?",
        },
    )
    assert res_search_default.is_error is False
    assert search_calls[-1]["question"] == "Custom search question override?"
    assert search_calls[-1]["backfill_abstracts"] is True

    res_search_nobackfill = dispatch_writer_tool(
        "essay_research",
        {
            "action": "search",
            "essay_id": seq_id,
            "query": "congestion pricing",
            "backfill_abstracts": False,
        },
    )
    assert res_search_nobackfill.is_error is False
    assert search_calls[-1]["backfill_abstracts"] is False

    res_ev = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": _sample_evidence_records(),
        },
    )
    assert res_ev.is_error is False
    res_open = dispatch_writer_tool(
        "essay_research",
        {"action": "open_source", "essay_id": seq_id, "source_id": "S1"},
    )
    assert res_open.is_error is False
    assert res_open.structured_content is not None
    assert "smith-2023.pdf" in res_open.structured_content["data"]["locator"]

    res_graph = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": seq_id,
            "thesis_or_purpose": "Congestion pricing lifts central bus speeds.",
            "nodes": _sample_claim_nodes(),
        },
    )
    assert res_graph.is_error is False
    res_approve_plan = dispatch_writer_tool(
        "essay_research", {"action": "approve_plan", "essay_id": seq_id}
    )
    assert res_approve_plan.is_error is False
    res_stage_skip = dispatch_writer_tool(
        "essay_draft",
        {"action": "writing_sheet_skip", "essay_id": seq_id, "stage_preview": True},
    )
    assert res_stage_skip.is_error is False
    assert res_stage_skip.structured_content is not None
    tx_skip = res_stage_skip.structured_content["data"]["tx_id"]
    res_discard = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "discard_action",
            "essay_id": seq_id,
            "tx_id": tx_skip,
            "note": "I will add my own notes first.",
        },
    )
    assert res_discard.is_error is False
    assert res_discard.structured_content is not None
    assert (
        res_discard.structured_content["data"]["student_note"] == "I will add my own notes first."
    )

    setup_calls: list[dict[str, Any]] = []

    def _fake_setup(**kwargs: Any) -> dict[str, Any]:
        setup_calls.append(dict(kwargs))
        return {"ok": True, "next": "Setup preview ready."}

    monkeypatch.setattr(server_vnext, "essay_setup", _fake_setup)
    res_setup = dispatch_writer_tool(
        "essay_system",
        {
            "action": "setup",
            "acknowledge_skipped_searches": True,
            "consensus_plan": "pro",
        },
    )
    assert res_setup.is_error is False
    assert setup_calls[-1]["acknowledge_skipped_searches"] is True
    assert setup_calls[-1]["consensus_plan"] == "pro"

    res_backup = dispatch_writer_tool(
        "essay_system",
        {
            "action": "backups",
            "mode": "create",
            "essay_id": seq_id,
            "reason": "before-revision",
        },
    )
    assert res_backup.is_error is False
    assert res_backup.structured_content is not None
    from essay_writer.diagnostics.pack_backup import verify_sequence_backup

    snap_id = res_backup.structured_content["data"]["snapshot_id"]
    assert verify_sequence_backup(seq_id, snap_id)["manifest"]["reason"] == "before-revision"


def test_approve_draft_optimistic_ir_sha256_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB7013-1"
    assert (
        dispatch_writer_tool(
            "essay_project",
            {"action": "create", "module": "URB7013", "number": 1},
        ).is_error
        is False
    )
    _plant_mcp_pdfs(sequence_dir("URB7013", 1))
    assert (
        dispatch_writer_tool(
            "essay_intake",
            {
                "action": "save_contract",
                "essay_id": seq_id,
                "question": "Does congestion pricing speed up central buses?",
                "min_words": 10,
                "max_words": 200,
                "target_words": 60,
                "required_headings": ["Central Findings"],
                "gather_floor": 1,
            },
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool(
            "essay_research",
            {
                "action": "save_evidence",
                "essay_id": seq_id,
                "records": _sample_evidence_records(),
            },
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool(
            "essay_research",
            {
                "action": "save_claim_graph",
                "essay_id": seq_id,
                "thesis_or_purpose": "Congestion pricing speeds up central buses.",
                "nodes": [_sample_claim_nodes()[0]],
            },
        ).is_error
        is False
    )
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
    assert (
        dispatch_writer_tool(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq_id,
                "section_id": "sec-1",
                "heading": "Central Findings",
                "body_markdown": (
                    "Peak traffic dropped by 18 percent in the inner zone [@S1, p. 12]. "
                    "Bus speeds rose across central junctions [@S1, p. 13]."
                ),
            },
        ).is_error
        is False
    )
    res_inspect_1 = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": seq_id}
    )
    assert res_inspect_1.is_error is False
    assert res_inspect_1.structured_content is not None
    sha_v1 = res_inspect_1.structured_content["data"]["ir_sha256"]
    assert (
        dispatch_reviewer_tool(
            "essay_review",
            {
                "action": "record_verdict",
                "essay_id": seq_id,
                "ir_sha256": sha_v1,
                "passed": True,
                "examiner_summary": "Supported draft tied clearly to the opened source.",
            },
        ).is_error
        is False
    )

    for bad_sha in ("", "   ", 123, True):
        res_bad = dispatch_writer_tool(
            "essay_compile",
            {"action": "approve_draft", "essay_id": seq_id, "ir_sha256": bad_sha},
        )
        assert res_bad.is_error is True, repr(bad_sha)
        assert res_bad.structured_content is not None
        assert res_bad.structured_content["error_code"] == "invalid-input"
        _assert_plain_english(res_bad)

    res_wrong = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "ir_sha256": "0" * 64},
    )
    assert res_wrong.is_error is True
    assert res_wrong.structured_content is not None
    assert res_wrong.structured_content["error_code"] == "unreviewed-manuscript"
    _assert_plain_english(res_wrong)

    res_staged = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "approve_draft",
            "essay_id": seq_id,
            "ir_sha256": f"  {sha_v1.upper()}  ",
            "stage_preview": True,
        },
    )
    assert res_staged.is_error is False
    assert res_staged.structured_content is not None
    tx_id = res_staged.structured_content["data"]["tx_id"]
    pending = SequenceStore(seq_id).load_pending_tx(tx_id)
    assert pending is not None
    assert pending.payload["ir_sha256"] == sha_v1

    res_none = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "ir_sha256": None},
    )
    assert res_none.is_error is False
    assert res_none.structured_content is not None
    assert res_none.structured_content["data"]["ir_sha256"] == sha_v1

    res_omitted = dispatch_writer_tool(
        "essay_compile", {"action": "approve_draft", "essay_id": seq_id}
    )
    assert res_omitted.is_error is False
    assert res_omitted.structured_content is not None
    assert res_omitted.structured_content["data"]["ir_sha256"] == sha_v1

    assert (
        dispatch_writer_tool(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq_id,
                "section_id": "sec-1",
                "heading": "Central Findings",
                "body_markdown": (
                    "Peak traffic dropped by 18 percent in the inner zone [@S1, p. 12]. "
                    "Revenue ring-fencing supported regional public transit [@S1, p. 14]."
                ),
            },
        ).is_error
        is False
    )
    res_inspect_2 = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": seq_id}
    )
    assert res_inspect_2.is_error is False
    assert res_inspect_2.structured_content is not None
    sha_v2 = res_inspect_2.structured_content["data"]["ir_sha256"]
    assert sha_v2 != sha_v1
    assert (
        dispatch_reviewer_tool(
            "essay_review",
            {
                "action": "record_verdict",
                "essay_id": seq_id,
                "ir_sha256": sha_v2,
                "passed": True,
                "examiner_summary": "Updated draft remains supported by the opened source.",
            },
        ).is_error
        is False
    )
    res_stale = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "ir_sha256": sha_v1},
    )
    assert res_stale.is_error is True
    assert res_stale.structured_content is not None
    assert res_stale.structured_content["error_code"] == "unreviewed-manuscript"
    res_match = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "ir_sha256": f" {sha_v2.upper()} "},
    )
    assert res_match.is_error is False
    assert res_match.structured_content is not None
    assert res_match.structured_content["data"]["ir_sha256"] == sha_v2


def test_dropped_eight_mcp_tool_door_keys_are_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB7014-1"
    assert (
        dispatch_writer_tool(
            "essay_project",
            {"action": "create", "module": "URB7014", "number": 1},
        ).is_error
        is False
    )

    for bad_intake_key, bad_intake_val in (
        ("field_values", {"Student Name": "Should Be Rejected"}),
        ("brief_sha256", "b" * 64),
        ("rubric_sha256", "c" * 64),
    ):
        res_bad = dispatch_writer_tool(
            "essay_intake",
            {
                "action": "save_contract",
                "essay_id": seq_id,
                "question": "Does pricing ease peak congestion?",
                "target_words": 1500,
                "gather_floor": 1,
                bad_intake_key: bad_intake_val,
            },
        )
        assert res_bad.is_error is True, bad_intake_key
        assert res_bad.structured_content is not None
        assert res_bad.structured_content["error_code"] == "invalid-input"

    res_declared = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "question": "Does pricing ease peak congestion?",
            "target_words": 1500,
            "gather_floor": 1,
            "cover_field_values": {"Module Code": "URB7014"},
        },
    )
    assert res_declared.is_error is False
    assert res_declared.structured_content is not None
    assert res_declared.structured_content["data"]["contract"]["cover_spec"]["field_values"] == {
        "Module Code": "URB7014"
    }

    res_nested = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "contract": {
                "brief_sha256": "d" * 64,
                "rubric_sha256": "e" * 64,
                "genre": "essay",
                "question": "Does pricing ease peak congestion?",
                "word_band": {
                    "min_words": 1350,
                    "max_words": 1650,
                    "target_words": 1500,
                    "tolerance": 0.1,
                },
                "cover_spec": {
                    "required_fields": ["Module Code"],
                    "field_values": {"Module Code": "URB7014"},
                },
                "required_headings": [],
                "rubric_criteria": [],
                "gather_floor": 1,
            },
        },
    )
    assert res_nested.is_error is False
    assert res_nested.structured_content is not None
    nested_contract = res_nested.structured_content["data"]["contract"]
    assert nested_contract["brief_sha256"] == "d" * 64
    assert nested_contract["rubric_sha256"] == "e" * 64
    assert nested_contract["cover_spec"]["field_values"] == {"Module Code": "URB7014"}

    vp_calls: list[dict[str, Any]] = []

    def _fake_voice_profile(**kwargs: Any) -> dict[str, Any]:
        vp_calls.append(dict(kwargs))
        if kwargs.get("step") == "preview":
            return {
                "ok": True,
                "wrote": False,
                "previewFingerprint": "server-fp-1",
                "next": "Ready to clear.",
            }
        return {"ok": True, "step": "save", "stored": True, "next": "Cleared."}

    monkeypatch.setattr(server_vnext, "essay_voice_profile", _fake_voice_profile)
    res_clear_forged = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "voice_profile_clear",
            "step": "save",
            "previewFingerprint": "forged-caller-fp",
        },
    )
    assert res_clear_forged.is_error is True
    assert res_clear_forged.structured_content is not None
    assert res_clear_forged.structured_content["error_code"] == "invalid-input"
    assert vp_calls == []

    res_clear = dispatch_writer_tool(
        "essay_intake",
        {"action": "voice_profile_clear", "step": "save"},
    )
    assert res_clear.is_error is False
    assert [call["step"] for call in vp_calls] == ["preview", "save"]
    assert vp_calls[0]["previewFingerprint"] is None
    assert vp_calls[1]["previewFingerprint"] == "server-fp-1"

    setup_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        server_vnext,
        "essay_setup",
        lambda **kw: setup_calls.append(dict(kw)) or {"ok": True, "next": "Preview."},
    )
    res_setup = dispatch_writer_tool("essay_system", {"action": "setup", "install_grokbuild": True})
    assert res_setup.is_error is True
    assert res_setup.structured_content is not None
    assert res_setup.structured_content["error_code"] == "invalid-input"
    assert setup_calls == []

    summary_calls: list[dict[str, Any]] = []
    full_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        server_vnext,
        "essay_research_summary",
        lambda **kw: summary_calls.append(dict(kw)) or {"ok": True, "next": "Summary preview."},
    )
    monkeypatch.setattr(
        server_vnext,
        "essay_research_full",
        lambda **kw: full_calls.append(dict(kw)) or {"ok": True, "next": "Review preview."},
    )
    for bad_res_args in (
        {
            "action": "summarize",
            "essay_id": seq_id,
            "sources": [{"id": "fake"}],
        },
        {
            "action": "summarize",
            "essay_id": seq_id,
            "claims": [{"text": "fake"}],
        },
        {
            "action": "critical_review",
            "essay_id": seq_id,
            "sources": [{"id": "fake"}],
        },
        {
            "action": "critical_review",
            "essay_id": seq_id,
            "claims": [{"text": "fake"}],
        },
        {
            "action": "critical_review",
            "essay_id": seq_id,
            "reviews": [{"note": "fake"}],
        },
    ):
        res_bad_research = dispatch_writer_tool("essay_research", bad_res_args)
        assert res_bad_research.is_error is True, bad_res_args
        assert res_bad_research.structured_content is not None
        assert res_bad_research.structured_content["error_code"] == "invalid-input"
    assert summary_calls == []
    assert full_calls == []


@pytest.mark.contract
def test_reviewer_server_exposes_rules_resource_and_preserves_instructions() -> None:
    reviewer_srv = build_vnext_reviewer_server()
    assert reviewer_srv.instructions == vnext_reviewer_instructions()
    assert vnext_reviewer_rules() in (reviewer_srv.instructions or "")

    list_handler = reviewer_srv.get_request_handler("resources/list")
    read_handler = reviewer_srv.get_request_handler("resources/read")
    assert list_handler is not None
    assert read_handler is not None

    async def _check_resources() -> None:
        listed = await list_handler.handler(None, None)  # type: ignore[arg-type]
        assert isinstance(listed, types.ListResourcesResult)
        assert len(listed.resources) == 1
        resource = listed.resources[0]
        assert str(resource.uri) == "essay-writer://reviewer/rules"
        assert resource.mime_type == "text/plain; charset=utf-8"
        assert isinstance(resource.name, str) and resource.name.strip()
        assert isinstance(resource.description, str) and resource.description.strip()

        read_res = await read_handler.handler(
            None,  # type: ignore[arg-type]
            types.ReadResourceRequestParams(uri="essay-writer://reviewer/rules"),
        )
        assert isinstance(read_res, types.ReadResourceResult)
        assert len(read_res.contents) == 1
        content = read_res.contents[0]
        assert isinstance(content, types.TextResourceContents)
        assert str(content.uri) == "essay-writer://reviewer/rules"
        assert content.mime_type == "text/plain; charset=utf-8"
        assert content.text == vnext_reviewer_rules()
        text_low = content.text.casefold()
        for choreography in (
            "essay_review",
            "action='inspect'",
            'action="inspect"',
            "action='record_verdict'",
            'action="record_verdict"',
        ):
            assert choreography not in text_low, choreography

        with pytest.raises(MCPError) as exc_info:
            await read_handler.handler(
                None,  # type: ignore[arg-type]
                types.ReadResourceRequestParams(uri="essay-writer://reviewer/unknown"),
            )
        assert exc_info.value.code == -32002

    anyio.run(_check_resources)


@pytest.mark.contract
def test_all_14_mcp_tools_document_every_top_level_parameter() -> None:
    all_specs = (*WRITER_TOOL_SPECS, *WRITER_APP_TOOL_SPECS, *REVIEWER_TOOL_SPECS)
    assert len(all_specs) == 16

    missing: list[str] = []
    middle_dot_hits: list[str] = []
    for spec in all_specs:
        props = spec.input_schema.get("properties", {})
        assert isinstance(props, dict)
        for param_name, prop_schema in props.items():
            desc = prop_schema.get("description") if isinstance(prop_schema, dict) else None
            if not isinstance(desc, str) or not desc.strip():
                missing.append(f"{spec.name}.{param_name}")
            elif "\u00b7" in desc:
                middle_dot_hits.append(f"{spec.name}.{param_name}")

    assert not missing, f"Missing parameter descriptions ({len(missing)}): {missing}"
    assert not middle_dot_hits, f"Middle dot U+00B7 found in: {middle_dot_hits}"
