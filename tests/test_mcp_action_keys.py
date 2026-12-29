"""Contract and runtime enforcement tests for MCP schema lockdown and per-action allowlists."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import anyio
import pytest
from helpers import make_standard_pdf, setup_workspace
from mcp import types

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    ClaimSupportNote,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    GateFinding,
    ReviewVerdict,
    RubricRow,
    WordBand,
)
from essay_writer.engine.fsm import commit_section, skip_micro_writing_sheet
from essay_writer.mcp.server_vnext import (
    ALL_WRITER_TOOL_SPECS,
    REVIEWER_TOOL_SPECS,
    WRITER_APP_TOOL_NAMES,
    WRITER_TOOL_SPECS,
    build_vnext_reviewer_server,
    build_vnext_writer_server,
    dispatch_reviewer_tool,
    dispatch_writer_tool,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir

MAIN_TOOLS = (
    "essay_project",
    "essay_intake",
    "essay_research",
    "essay_draft",
    "essay_compile",
    "essay_system",
    "camp_cite",
    "essay_review",
)

REMOVED_TOP_LEVEL_KEYS: tuple[tuple[str, str, str], ...] = (
    ("camp_cite", "generate", "style"),
    ("essay_review", "record_verdict", "claim_support_findings"),
    ("essay_draft", "confirm_action", "other_stage"),
    ("essay_ui_draft_edit_sentence", "", "expected_version"),
    ("essay_project", "create", "direct"),
    ("essay_project", "delete", "confirm"),
    ("essay_compile", "approve_draft", "word_count_acknowledged"),
    ("essay_review", "record_verdict", "word_count_acknowledged"),
)


def _load_raw_schemas() -> dict[str, dict[str, Any]]:
    raw = json.loads(
        files("essay_writer.runtime").joinpath("mcp_schemas.json").read_text(encoding="utf-8")
    )
    by_name: dict[str, dict[str, Any]] = {}
    for bucket in ("writer_tools", "writer_app_tools", "reviewer_tools"):
        for entry in raw[bucket]:
            by_name[entry["name"]] = entry["input_schema"]
    return by_name


async def _call_server(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    reviewer: bool = False,
) -> types.CallToolResult:
    server = build_vnext_reviewer_server() if reviewer else build_vnext_writer_server()
    handler = server.get_request_handler("tools/call")
    assert handler is not None
    return await handler.handler(  # type: ignore[return-value]
        None,  # type: ignore[arg-type]
        types.CallToolRequestParams(name=tool_name, arguments=arguments),
    )


def _seed_reviewable_essay(root: Path, module: str = "LCK7001") -> tuple[str, SequenceStore, str]:
    del root
    seq_id = f"{module}-1"
    folder = sequence_dir(module, 1)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = sources_dir / "smith-2023.pdf"
    pdf_path.write_bytes(
        make_standard_pdf([["12", "Congestion pricing lowered peak traffic by 18 percent."]])
    )
    store = SequenceStore(seq_id)
    store.initialize()
    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Evaluate congestion pricing.",
            word_band=WordBand(min_words=5, max_words=2000, target_words=100),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Introduction",),
            rubric_criteria=(
                RubricRow(criterion="Evidence", weight_percent=100.0, top_band_description="Solid"),
            ),
            gather_floor=1,
        )
    )
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Congestion Study",
                    authors=("Smith, A.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                    key_findings=("Peak traffic dropped 18 percent.",),
                ),
            )
        )
    )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Congestion pricing reduces peak traffic.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Peak traffic fell.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)
    res = commit_section(
        store,
        "sec-1",
        "Introduction",
        "Peak traffic dropped 18 percent in the inner zone [@S1, p. 12].",
        actor="assistant",
        title="Congestion Pricing",
    )
    return seq_id, store, res.manuscript.ir_sha256


@pytest.mark.contract
def test_all_tool_schemas_lock_additional_properties_and_match_action_allowlist() -> None:
    from essay_writer.mcp.action_keys import ACTION_ALLOWED_KEYS

    schemas = _load_raw_schemas()
    assert "essay_ui_source_set_title_casing" in WRITER_APP_TOOL_NAMES
    assert "title_casing" in schemas["essay_ui_source_set_title_casing"]["properties"]

    for tool_name in (*MAIN_TOOLS, *WRITER_APP_TOOL_NAMES):
        assert schemas[tool_name].get("additionalProperties") is False, tool_name

    expected_pairs: set[tuple[str, str]] = set()
    for tool_name in MAIN_TOOLS:
        props = set(schemas[tool_name]["properties"].keys())
        actions = list(schemas[tool_name]["properties"]["action"]["enum"])
        union_keys: set[str] = set()
        for action in actions:
            pair = (tool_name, action)
            expected_pairs.add(pair)
            assert pair in ACTION_ALLOWED_KEYS, f"Missing allowlist for {pair}"
            keys = ACTION_ALLOWED_KEYS[pair]
            assert "action" in keys
            assert keys <= props, f"Allowlist keys outside schema for {pair}: {keys - props}"
            union_keys.update(keys)
        assert union_keys == props, (
            f"Schema properties for {tool_name} mismatch allowlist union: "
            f"extra_in_schema={props - union_keys} extra_in_allowlist={union_keys - props}"
        )

    assert set(ACTION_ALLOWED_KEYS.keys()) == expected_pairs

    for tool_name, _action, removed_key in REMOVED_TOP_LEVEL_KEYS:
        assert removed_key not in schemas[tool_name]["properties"], (
            f"{tool_name}.{removed_key} should be removed"
        )
    assert "word_count_acknowledged" in schemas["essay_draft"]["properties"]
    assert "confirm" in schemas["essay_system"]["properties"]
    assert "expected_ir_sha256" in schemas["essay_ui_draft_edit_sentence"]["required"]
    assert "anyOf" not in schemas["essay_ui_draft_edit_sentence"]


def test_every_main_tool_action_rejects_bogus_and_cross_action_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    schemas = _load_raw_schemas()

    for tool_name in MAIN_TOOLS:
        is_reviewer = tool_name == "essay_review"
        actions = list(schemas[tool_name]["properties"]["action"]["enum"])
        for action in actions:
            args: dict[str, Any] = {"action": action, "bogus_param": 1}
            if "essay_id" in schemas[tool_name].get("required", []):
                args["essay_id"] = "LCK7000-1"
            res = anyio.run(
                lambda t=tool_name, a=args, r=is_reviewer: _call_server(t, a, reviewer=r)
            )
            assert res.is_error is True, f"{tool_name}({action}) accepted bogus_param"
            assert res.structured_content is not None
            assert res.structured_content["error_code"] == "invalid-input"

            direct_res = (
                dispatch_reviewer_tool(tool_name, args)
                if is_reviewer
                else dispatch_writer_tool(tool_name, args)
            )
            assert direct_res.is_error is True, f"direct {tool_name}({action}) accepted bogus_param"
            assert direct_res.structured_content is not None
            assert direct_res.structured_content["error_code"] == "invalid-input"

    cross_action_cases: list[tuple[str, dict[str, Any], bool]] = [
        ("essay_project", {"action": "list", "archive_path": "x.zip"}, False),
        ("essay_intake", {"action": "read_brief", "essay_id": "X-1", "sample_text": "hi"}, False),
        ("essay_research", {"action": "check_pdfs", "essay_id": "X-1", "query": "test"}, False),
        ("essay_draft", {"action": "gates", "essay_id": "X-1", "body_markdown": "hi"}, False),
        ("essay_compile", {"action": "preview", "essay_id": "X-1", "output_dir": "out"}, False),
        ("essay_system", {"action": "backups", "essay_id": "X-1", "confirm": True}, False),
        ("camp_cite", {"action": "styles", "sources": []}, False),
        ("essay_review", {"action": "inspect", "essay_id": "X-1", "passed": True}, True),
    ]
    for tool_name, args, is_reviewer in cross_action_cases:
        res = anyio.run(lambda t=tool_name, a=args, r=is_reviewer: _call_server(t, a, reviewer=r))
        assert res.is_error is True, f"{tool_name} accepted cross-action key: {args}"
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "invalid-input"


def test_removed_aliases_dead_keys_and_ui_runtime_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    for tool_name, action, removed_key in REMOVED_TOP_LEVEL_KEYS:
        args: dict[str, Any] = {removed_key: "x"}
        if action:
            args["action"] = action
        if tool_name in {
            "essay_review",
            "essay_draft",
            "essay_compile",
            "essay_ui_draft_edit_sentence",
        }:
            args["essay_id"] = "LCK7000-1"
        if tool_name == "essay_ui_draft_edit_sentence":
            args.update(
                {
                    "section_id": "sec-1",
                    "sentence_id": "s1",
                    "expected_ir_sha256": "a" * 64,
                    "text": "Updated.",
                }
            )
        res = anyio.run(
            lambda t=tool_name, a=args, r=(tool_name == "essay_review"): _call_server(
                t, a, reviewer=r
            )
        )
        assert res.is_error is True, f"{tool_name}.{removed_key} was not rejected"
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "invalid-input"

    ui_bad_cases: list[tuple[str, dict[str, Any]]] = [
        ("essay_ui_sources_state", {"bogus": 1}),
        (
            "essay_ui_source_set_title_casing",
            {"essay_id": "LCK7000-1", "source_id": "S1", "title_casing": "raw", "bogus": 1},
        ),
        (
            "essay_ui_source_set_title_casing",
            {"essay_id": "LCK7000-1", "source_id": "bad", "title_casing": "raw"},
        ),
        ("essay_ui_writing_sheet", {"action": "load", "bogus": 1}),
        (
            "essay_ui_writing_sheet",
            {
                "action": "save",
                "essay_id": "LCK7000-1",
                "notes": [{"section_id": "sec-1", "text": "ok", "extra": 1}],
            },
        ),
        ("essay_ui_draft_state", {"bogus": 1}),
        (
            "essay_ui_draft_edit_sentence",
            {"essay_id": "LCK7000-1", "section_id": "sec-1", "sentence_id": "s1", "text": "Hi."},
        ),
        (
            "essay_ui_draft_edit_sentence",
            {
                "essay_id": "LCK7000-1",
                "section_id": "sec-1",
                "sentence_id": "s1",
                "expected_ir_sha256": "a" * 64,
                "text": "Hi.",
                "bogus": 1,
            },
        ),
        (
            "essay_ui_draft_save_section",
            {
                "essay_id": "LCK7000-1",
                "section_id": "sec-1",
                "expected_ir_sha256": "a" * 64,
                "markdown": "Hi.",
                "bogus": 1,
            },
        ),
        (
            "essay_ui_delete_archived",
            {
                "essay_id": "LCK7000-1",
                "expected_state_sha256": "a" * 64,
                "bogus": 1,
            },
        ),
    ]
    for tool_name, bad_args in ui_bad_cases:
        res = anyio.run(lambda t=tool_name, a=bad_args: _call_server(t, a))
        assert res.is_error is True, f"{tool_name} accepted invalid args: {bad_args}"
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "invalid-input"


def test_nested_aliases_rejected_at_mcp_boundary_while_historical_db_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, store, ir_sha = _seed_reviewable_essay(root)

    ev_alias_records = anyio.run(
        lambda: _call_server(
            "essay_research",
            {
                "action": "save_evidence",
                "essay_id": seq_id,
                "records": [
                    {
                        "source_id": "S1",
                        "title": "Congestion Study",
                        "authors": ["Smith, A."],
                        "year": "2023",
                        "locator": "sources/smith-2023.pdf",
                        "findings": ["Peak traffic dropped."],
                    }
                ],
            },
        )
    )
    assert ev_alias_records.is_error is True
    assert ev_alias_records.structured_content is not None
    assert ev_alias_records.structured_content["error_code"] == "invalid-input"

    ev_alias_nested = anyio.run(
        lambda: _call_server(
            "essay_research",
            {
                "action": "save_evidence",
                "essay_id": seq_id,
                "evidence": {
                    "records": [
                        {
                            "source_id": "S1",
                            "title": "Congestion Study",
                            "authors": ["Smith, A."],
                            "year": "2023",
                            "locator": "sources/smith-2023.pdf",
                            "findings": ["Peak traffic dropped."],
                        }
                    ]
                },
            },
        )
    )
    assert ev_alias_nested.is_error is True
    assert ev_alias_nested.structured_content is not None
    assert ev_alias_nested.structured_content["error_code"] == "invalid-input"

    review_alias_cases: list[dict[str, Any]] = [
        {"rubric_rows": [{"criterion": "Evidence", "score": "8/10"}]},
        {"rubric_rows": [{"criterion": "Evidence", "assessment": "Good"}]},
        {"rubric_rows": [{"criterion": "Evidence", "comments": "Good"}]},
        {"craft_findings": [{"note": "Tighten wording."}]},
        {"craft_findings": [{"finding": "Tighten wording."}]},
        {"craft_findings": [{"text": "Tighten wording."}]},
        {"craft_findings": [{"comment": "Tighten wording."}]},
        {
            "claim_support_notes": [
                {
                    "section_id": "sec-1",
                    "source_id": "S1",
                    "claim": "Traffic fell.",
                    "source_says": "Traffic fell 18%.",
                }
            ]
        },
        {
            "claim_support_notes": [
                {
                    "section_id": "sec-1",
                    "source_id": "S1",
                    "essay_claim": "Traffic fell.",
                    "paper_says": "Traffic fell 18%.",
                }
            ]
        },
        {
            "claim_support_notes": [
                {
                    "section_id": "sec-1",
                    "source_id": "S1",
                    "essay_claim": "Traffic fell.",
                    "source_says": "Traffic fell 18%.",
                    "fix": "Add exact percent.",
                }
            ]
        },
    ]
    for extra in review_alias_cases:
        args = {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha,
            "passed": False,
            **extra,
        }
        res = anyio.run(lambda a=args: _call_server("essay_review", a, reviewer=True))
        assert res.is_error is True, f"essay_review accepted nested alias: {extra}"
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "invalid-input"

    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=ir_sha,
            passed=True,
            rubric_rows=(
                RubricRow(
                    criterion="Evidence",
                    weight_percent=100.0,
                    top_band_description="Solid [Feedback: Clear citations.]",
                ),
            ),
            craft_findings=(
                GateFinding(
                    code="review-craft",
                    severity="advisory",
                    gate_group="stylometry",
                    message="Keep sentences crisp.",
                ),
            ),
            revision_tickets=(),
            claim_support_notes=(
                ClaimSupportNote(
                    section_id="sec-1",
                    sentence_id="sec-1.p1.s1",
                    source_id="S1",
                    essay_claim="Peak traffic dropped 18 percent.",
                    source_says="Peak traffic dropped by 18 percent.",
                    suggested_fix="",
                    severity="supported",
                ),
            ),
            examiner_summary="Evidence criterion is well supported.",
        )
    )
    reopened = SequenceStore.open_readonly(seq_id)
    loaded_ev = reopened.load_evidence()
    loaded_verdict = reopened.load_latest_review_verdict()
    assert loaded_ev is not None and loaded_ev.by_id("S1").key_findings == (
        "Peak traffic dropped 18 percent.",
    )
    assert loaded_verdict is not None
    assert loaded_verdict.claim_support_notes[0].essay_claim == "Peak traffic dropped 18 percent."
    assert loaded_verdict.rubric_rows[0].criterion == "Evidence"


def test_open_sources_and_wire_db_path_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    opened = anyio.run(lambda: _call_server("essay_research", {}))
    assert opened.is_error is False
    assert opened.structured_content is not None
    assert opened.structured_content["action"] == "open_sources"

    w_db = anyio.run(
        lambda: _call_server(
            "essay_project",
            {"action": "list", "db_path": str(tmp_path / "evil.db"), "bogus_param": 1},
        )
    )
    r_db = anyio.run(
        lambda: _call_server(
            "essay_review",
            {
                "action": "inspect",
                "essay_id": "LCK7000-1",
                "db_path": str(tmp_path / "evil.db"),
                "bogus_param": 1,
            },
            reviewer=True,
        )
    )
    for res in (w_db, r_db):
        assert res.is_error is True
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "invalid-input"
        assert "Custom database paths are not allowed" in res.structured_content["summary"]

    assert {s.name for s in (*WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS)} == set(MAIN_TOOLS)
    assert len(ALL_WRITER_TOOL_SPECS) == 15


def test_whitespace_action_non_mapping_args_delete_step_and_ui_schema_unit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.mcp.action_keys import reject_unknown_tool_args
    from essay_writer.mcp.ui_schema_check import validate_ui_schema_node

    setup_workspace(tmp_path, monkeypatch)

    for tool_name, bad_args, is_reviewer in (
        ("essay_project", {"action": " list "}, False),
        ("essay_project", {"action": "\tlist\n"}, False),
        ("essay_project", {"action": " list ", "view": "all"}, False),
        ("essay_project", {"action": " list ", "archive_path": "x.zip"}, False),
        ("essay_system", {"action": "\tbackups\n", "essay_id": "X-1", "confirm": True}, False),
        ("essay_project", {"action": "bogus_action", "archive_path": "x.zip"}, False),
        ("essay_project", {"action": 123}, False),
        ("essay_review", {"action": " inspect ", "essay_id": "X-1"}, True),
        ("essay_review", {"action": "bogus_action", "passed": True}, True),
        ("essay_project", {"action": "delete", "module": "NOPE5000", "step": "preview"}, False),
        ("essay_project", {"action": "delete", "module": "NOPE5000", "step": "save"}, False),
    ):
        res_wire = anyio.run(
            lambda t=tool_name, a=bad_args, r=is_reviewer: _call_server(t, a, reviewer=r)
        )
        assert res_wire.is_error is True, bad_args
        assert res_wire.structured_content is not None
        assert res_wire.structured_content["error_code"] == "invalid-input"

        res_direct = (
            dispatch_reviewer_tool(tool_name, bad_args)
            if is_reviewer
            else dispatch_writer_tool(tool_name, bad_args)
        )
        assert res_direct.is_error is True, bad_args
        assert res_direct.structured_content is not None
        assert res_direct.structured_content["error_code"] == "invalid-input"

    res_unknown_only = dispatch_writer_tool("essay_project", {"action": "bogus_action"})
    assert res_unknown_only.is_error is True
    assert res_unknown_only.structured_content is not None
    assert res_unknown_only.structured_content["error_code"] == "unknown-action"

    non_str_action = reject_unknown_tool_args("essay_project", {"action": 123})
    assert non_str_action is not None
    assert non_str_action.structured_content is not None
    assert non_str_action.structured_content["error_code"] == "invalid-input"

    for tool_name, is_reviewer in (
        ("essay_project", False),
        ("essay_research", False),
        ("essay_review", True),
    ):
        non_map_direct = (
            dispatch_reviewer_tool(tool_name, ["x"])  # type: ignore[arg-type]
            if is_reviewer
            else dispatch_writer_tool(tool_name, ["x"])  # type: ignore[arg-type]
        )
        assert non_map_direct.is_error is True
        assert non_map_direct.structured_content is not None
        assert non_map_direct.structured_content["error_code"] == "invalid-input"

    many_keys = {"action": "list", **{f"k{i:02d}": i for i in range(15)}}
    capped_res = reject_unknown_tool_args("essay_project", many_keys)
    assert capped_res is not None
    assert capped_res.structured_content is not None
    msg = capped_res.structured_content["summary"]
    assert "(+5 more)" in msg
    assert "k10" not in msg

    schemas = _load_raw_schemas()
    casing_schema = schemas["essay_ui_source_set_title_casing"]
    assert (
        validate_ui_schema_node(
            {"essay_id": "URB7010-1", "source_id": "S1\n", "title_casing": "raw"},
            casing_schema,
            "",
        )
        is not None
    )
    assert (
        validate_ui_schema_node(
            {"essay_id": "URB7010-1", "source_id": "S1", "title_casing": "upper"},
            casing_schema,
            "",
        )
        is not None
    )
    assert (
        validate_ui_schema_node(
            {"essay_id": "", "source_id": "S1", "title_casing": "raw"},
            casing_schema,
            "",
        )
        is not None
    )
    assert (
        validate_ui_schema_node(
            {"essay_id": "URB7010-1", "source_id": "S1"},
            casing_schema,
            "",
        )
        is not None
    )
    assert (
        validate_ui_schema_node({"essay_id": None}, schemas["essay_ui_sources_state"], "")
        is not None
    )

    ws_schema = schemas["essay_ui_writing_sheet"]
    assert (
        validate_ui_schema_node(
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [{"section_id": "sec-1", "text": "ok", "extra": 1}],
            },
            ws_schema,
            "",
        )
        is not None
    )
    assert (
        validate_ui_schema_node(
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [{"section_id": "sec-1", "text": "x"}] * 13,
            },
            ws_schema,
            "",
        )
        is not None
    )
    for bad_notes in (bytearray(b"ab"), bytearray(), memoryview(b"")):
        assert (
            validate_ui_schema_node(
                {"action": "save", "essay_id": "URB7010-1", "notes": bad_notes},
                ws_schema,
                "",
            )
            is not None
        )
    assert (
        validate_ui_schema_node(
            {"action": "save", "essay_id": "URB7010-1", "notes": [{"section_id": 1, "text": "ok"}]},
            ws_schema,
            "",
        )
        is not None
    )
    assert validate_ui_schema_node(True, {"type": "integer"}, "count") is not None
    assert validate_ui_schema_node(True, {"type": "number"}, "count") is not None
    assert validate_ui_schema_node(1, {"type": "integer"}, "count") is None
    many_ui_err = validate_ui_schema_node(
        {f"u{i:02d}": 1 for i in range(14)},
        schemas["essay_ui_sources_state"],
        "",
    )
    assert many_ui_err is not None and "(+4 more)" in many_ui_err and "u10" not in many_ui_err


@pytest.mark.contract
def test_ui_action_allowlist_and_schema_hardening() -> None:
    from essay_writer.mcp.action_keys import reject_wire_or_schema_args
    from essay_writer.mcp.ui_schema_check import UI_ACTION_ALLOWED_KEYS

    schemas = _load_raw_schemas()

    edit_sha = schemas["essay_ui_draft_edit_sentence"]["properties"]["expected_ir_sha256"]
    assert edit_sha.get("pattern") == "^[0-9a-fA-F]{64}$"

    bad_sha = reject_wire_or_schema_args(
        "essay_ui_draft_edit_sentence",
        {
            "essay_id": "URB7010-1",
            "section_id": "sec-1",
            "sentence_id": "s1",
            "expected_ir_sha256": "g" * 64,
            "text": "Updated sentence.",
        },
    )
    assert bad_sha is not None and bad_sha.is_error is True
    assert bad_sha.structured_content is not None
    assert bad_sha.structured_content["error_code"] == "invalid-input"

    ok_sha = reject_wire_or_schema_args(
        "essay_ui_draft_edit_sentence",
        {
            "essay_id": "URB7010-1",
            "section_id": "sec-1",
            "sentence_id": "s1",
            "expected_ir_sha256": "aF" * 32,
            "text": "Updated sentence.",
        },
    )
    assert ok_sha is None

    expected_ui_pairs: set[tuple[str, str]] = set()
    for tool_name in WRITER_APP_TOOL_NAMES:
        props = schemas[tool_name]["properties"]
        action_prop = props.get("action")
        if not isinstance(action_prop, dict) or not isinstance(action_prop.get("enum"), list):
            continue
        union_keys: set[str] = set()
        for action in action_prop["enum"]:
            pair = (tool_name, action)
            expected_ui_pairs.add(pair)
            assert pair in UI_ACTION_ALLOWED_KEYS, f"Missing UI allowlist for {pair}"
            allowed = UI_ACTION_ALLOWED_KEYS[pair]
            assert "action" in allowed
            assert allowed <= set(props), f"UI allowlist outside schema for {pair}"
            union_keys.update(allowed)
        assert union_keys == set(props)
    assert set(UI_ACTION_ALLOWED_KEYS.keys()) == expected_ui_pairs

    for bad_ws in (
        {"action": "load", "notes": [{"section_id": "sec-1", "text": "x"}]},
        {"action": "load", "reason": "skipping"},
        {"action": "load", "notes": [{"section_id": "sec-1", "text": "x"}], "reason": "y"},
        {
            "action": "skip",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "sec-1", "text": "x"}],
        },
        {
            "action": "save",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "sec-1", "text": "x"}],
            "reason": "no",
        },
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "sec-1", "text": "x"}],
            "reason": "no",
        },
    ):
        res = reject_wire_or_schema_args("essay_ui_writing_sheet", bad_ws)
        assert res is not None and res.is_error is True, bad_ws
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "invalid-input"

    for ok_ws in (
        {"action": "load"},
        {"action": "load", "essay_id": "URB7010-1"},
        {
            "action": "save",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "sec-1", "text": "x"}],
        },
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "sec-1", "text": "x"}],
        },
        {"action": "skip", "essay_id": "URB7010-1", "reason": "Ready to draft"},
    ):
        assert reject_wire_or_schema_args("essay_ui_writing_sheet", ok_ws) is None, ok_ws

    for bad_eid in ("   ", "\t", "URB7010-1\u202e", "URB7010-1\x00"):
        res_tc = reject_wire_or_schema_args(
            "essay_ui_source_set_title_casing",
            {"essay_id": bad_eid, "source_id": "S1", "title_casing": "sentence"},
        )
        assert res_tc is not None and res_tc.is_error is True, repr(bad_eid)
        assert res_tc.structured_content is not None
        assert res_tc.structured_content["error_code"] == "invalid-input"
        assert res_tc.structured_content["essay_id"] is None

        res_mc = reject_wire_or_schema_args(
            "essay_ui_source_set_manual_citation",
            {"essay_id": bad_eid, "source_id": "S1", "clear": True},
        )
        assert res_mc is not None and res_mc.is_error is True, repr(bad_eid)
        assert res_mc.structured_content is not None
        assert res_mc.structured_content["error_code"] == "invalid-input"
        assert res_mc.structured_content["essay_id"] is None
