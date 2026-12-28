"""Contract tests for Core-owned client contracts under ``contracts/``."""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

import camp_cite
from camp_cite.coerce import mapping_to_source_card, source_card_to_mapping
from camp_cite.model import PartialDate, SourceCard, SourceType
from essay_writer.citations.camp_cite_adapter import source_mapping_to_card

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]
CAMP_CITE_SCHEMA_PATH = REPO / "contracts" / "camp-cite-schema.json"
CLIENT_RESPONSES_PATH = REPO / "contracts" / "client-responses.json"
CHECK_CLIENT_CONTRACTS_PATH = REPO / "tools" / "check_client_contracts.py"

FORBIDDEN_INTERNAL_FIELDS = frozenset(
    {
        "source_id",
        "raw_source_type",
        "field_provenance",
        "extra",
        "retracted",
        "retraction_doi",
    }
)
EXPECTED_STYLES = ["harvard_ctr", "harvard_au", "apa7"]
EXPECTED_SOURCE_TYPES = [
    "journal_article",
    "book",
    "book_chapter",
    "report",
    "thesis",
    "webpage",
    "news_article",
    "preprint",
    "conference_paper",
    "dataset",
    "software",
    "social_media",
    "legislation",
    "case_law",
    "standard",
    "audiovisual",
    "other",
]
EXPECTED_LIST_FIELDS = frozenset({"authors", "editors", "translators", "descriptors"})
EXPECTED_URL_FIELDS = frozenset({"url"})
EXPECTED_TEXT_FIELDS = frozenset(
    {
        "year",
        "title",
        "container_title",
        "volume",
        "issue",
        "pages",
        "edition",
        "publisher",
        "publisher_place",
        "institution",
        "genre",
        "report_number",
        "conference_name",
        "conference_location",
        "version",
        "archive",
        "archive_id",
        "handle",
        "jurisdiction",
        "court",
        "legal_citation",
        "doi",
        "accessed_date",
    }
)


def _load_camp_cite_schema() -> tuple[str, dict[str, Any]]:
    if not CAMP_CITE_SCHEMA_PATH.is_file():
        raise FileNotFoundError(f"missing {CAMP_CITE_SCHEMA_PATH}")
    raw = CAMP_CITE_SCHEMA_PATH.read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("camp-cite-schema.json root must be a JSON object")
    return raw, data


def _sample_field_value(field_key: str, kind: str) -> Any:
    if kind == "list":
        if field_key == "descriptors":
            return ["v1"]
        return ["Doe, J."]
    if kind == "url":
        return "https://example.org/item"
    overrides = {
        "year": "2024",
        "accessed_date": "2024-05-01",
        "doi": "10.1000/example",
        "handle": "@example",
        "jurisdiction": "UK",
        "edition": "2nd",
        "volume": "12",
        "issue": "3",
        "pages": "10-20",
        "version": "1.0",
    }
    return overrides.get(field_key, f"Sample {field_key.replace('_', ' ')}")


def test_camp_cite_schema_contract_integrity_and_runtime_parity() -> None:
    tool = _load_tool("_essay_writer_check_client_contracts", CHECK_CLIENT_CONTRACTS_PATH)
    raw, contract = _load_camp_cite_schema()
    assert tool.validate_camp_cite_contract(contract, raw_text=raw) == []

    assert contract["styles"] == EXPECTED_STYLES
    assert contract["sourceTypes"] == EXPECTED_SOURCE_TYPES
    assert set(contract["sourceTypes"]) == {t.value for t in SourceType}
    assert set(contract["styles"]) == {s.style_id for s in camp_cite.list_styles()}

    fields = contract["fields"]
    assert len(fields) == 28
    assert {k for k, v in fields.items() if v["kind"] == "list"} == EXPECTED_LIST_FIELDS
    assert {k for k, v in fields.items() if v["kind"] == "url"} == EXPECTED_URL_FIELDS
    assert {k for k, v in fields.items() if v["kind"] == "text"} == EXPECTED_TEXT_FIELDS

    assert "source_type" not in fields
    for forbidden in FORBIDDEN_INTERNAL_FIELDS:
        assert forbidden not in fields
        for st, st_fields in contract["sourceTypeFields"].items():
            assert forbidden not in st_fields, f"{st} exported forbidden field {forbidden}"


def test_camp_cite_schema_coercion_and_generation_end_to_end() -> None:
    _raw, contract = _load_camp_cite_schema()
    fields = contract["fields"]
    source_type_key = contract["sourceTypeKey"]

    sample_payloads: list[dict[str, Any]] = []
    for st in contract["sourceTypes"]:
        st_fields = contract["sourceTypeFields"][st]
        payload: dict[str, Any] = {source_type_key: st}
        for key in st_fields:
            payload[key] = _sample_field_value(key, fields[key]["kind"])
        sample_payloads.append(payload)

        card = mapping_to_source_card(payload)
        assert isinstance(card, SourceCard)
        assert card.source_type == SourceType(st)
        assert source_mapping_to_card(payload) == card

        for key in st_fields:
            if key == "year":
                assert card.published_date == PartialDate(year=2024, status="published", raw="2024")
            elif key == "accessed_date":
                assert card.accessed_date == PartialDate(
                    year=2024, month=5, day=1, raw="2024-05-01"
                )
            else:
                assert getattr(card, key), f"{st}.{key} did not populate SourceCard.{key}"

        expected_extra = {"legacy_year": "2024"} if "year" in payload else {}
        assert dict(card.extra) == expected_extra, f"{st} unexpected extra: {dict(card.extra)}"
        assert "extra" not in source_card_to_mapping(card), st

        no_year_payload = {k: v for k, v in payload.items() if k != "year"}
        assert dict(mapping_to_source_card(no_year_payload).extra) == {}, st

    for style_id in contract["styles"]:
        result = camp_cite.generate(sample_payloads, style_id=style_id)
        assert result.style_id == style_id
        assert len(result.entries) == len(contract["sourceTypes"])
        assert all(entry.text.strip() for entry in result.entries)


def _add_field_to_other(contract: dict[str, Any], key: str, kind: str = "text") -> None:
    contract["fields"][key] = {"kind": kind}
    contract["sourceTypeFields"]["other"].append(key)


def _check_camp_cite_contract_full(
    tool: ModuleType,
    contract: dict[str, Any],
    *,
    raw_text: str | None = None,
) -> list[str]:
    errors = list(tool.validate_camp_cite_contract(contract, raw_text=raw_text))
    if not errors:
        runtime_styles = {s.style_id for s in camp_cite.list_styles()}
        if set(contract["styles"]) != runtime_styles:
            errors.append(f"styles mismatch runtime {sorted(runtime_styles)}")
        runtime_types = {t.value for t in SourceType}
        if set(contract["sourceTypes"]) != runtime_types:
            errors.append(f"sourceTypes mismatch runtime {sorted(runtime_types)}")
    return errors


@pytest.mark.parametrize(
    ("mutator", "raw_override"),
    [
        pytest.param(
            lambda c: (
                c["sourceTypes"].append("blog_post"),
                c["sourceTypeFields"].__setitem__("blog_post", ["title"]),
            ),
            None,
            id="unknown_source_type",
        ),
        pytest.param(
            lambda c: (
                c["sourceTypes"].remove("other"),
                c["sourceTypeFields"].pop("other"),
            ),
            None,
            id="missing_source_type",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "field_provenance"),
            None,
            id="forbidden_field_provenance",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "extra"),
            None,
            id="forbidden_extra",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "source_id"),
            None,
            id="forbidden_source_id",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "raw_source_type"),
            None,
            id="forbidden_raw_source_type",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "retracted"),
            None,
            id="forbidden_retracted",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "retraction_doi"),
            None,
            id="forbidden_retraction_doi",
        ),
        pytest.param(
            lambda c: _add_field_to_other(c, "source_type"),
            None,
            id="duplicate_source_type_in_fields",
        ),
        pytest.param(
            lambda c: c["fields"].__setitem__("title", {"kind": "number"}),
            None,
            id="unknown_field_kind",
        ),
        pytest.param(
            lambda c: c["fields"].__setitem__("title", {"kind": "text", "wide": True}),
            None,
            id="ui_layout_flag_in_field_spec",
        ),
        pytest.param(
            lambda c: c["fields"].__setitem__("isbn", {"kind": "text"}),
            None,
            id="unused_field_key",
        ),
        pytest.param(
            lambda c: c["sourceTypeFields"]["other"].append("not_declared"),
            None,
            id="undeclared_field_in_source_type",
        ),
        pytest.param(
            lambda c: c["sourceTypeFields"]["other"].append("title"),
            None,
            id="duplicate_field_in_source_type",
        ),
        pytest.param(
            lambda c: c["styles"].append("chicago17"),
            None,
            id="unknown_style_id",
        ),
        pytest.param(
            lambda c: c.__setitem__("schemaVersion", 2),
            None,
            id="wrong_schema_version",
        ),
        pytest.param(
            lambda _c: None,
            '{"schemaVersion": 1, "note": "a\u00b7b"}',
            id="middle_dot_in_raw_json",
        ),
    ],
)
def test_camp_cite_schema_validator_rejects_mutations(
    mutator: Callable[[dict[str, Any]], Any],
    raw_override: str | None,
) -> None:
    tool = _load_tool("_essay_writer_check_client_contracts", CHECK_CLIENT_CONTRACTS_PATH)
    _raw, base_contract = _load_camp_cite_schema()
    candidate = copy.deepcopy(base_contract)
    assert _check_camp_cite_contract_full(tool, candidate) == []
    mutator(candidate)
    assert _check_camp_cite_contract_full(tool, candidate, raw_text=raw_override)


def _load_tool(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"missing {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_client_responses() -> tuple[str, dict[str, Any]]:
    assert CLIENT_RESPONSES_PATH.is_file(), f"missing {CLIENT_RESPONSES_PATH}"
    raw = CLIENT_RESPONSES_PATH.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert isinstance(data, dict)
    return raw, data


EXPECTED_RESPONSE_KEYS = frozenset(
    {
        "essay_project:list",
        "essay_project:create",
        "essay_project:resume",
        "essay_project:clone:staged",
        "essay_project:clone:executed",
        "essay_project:archive",
        "essay_project:unarchive",
        "essay_project:delete:staged",
        "essay_project:export:preview",
        "essay_project:export:save",
        "essay_project:import:preview",
        "essay_project:import:save",
        "essay_ui_sources_state:state",
        "essay_ui_draft_state:load",
        "essay_ui_draft_edit_sentence:edit_sentence",
        "essay_ui_draft_save_section:save_section",
        "essay_ui_writing_sheet:load",
        "essay_ui_writing_sheet:skip:staged",
        "essay_ui_delete_archived:trash",
        "camp_cite:styles",
        "camp_cite:generate",
        "camp_cite:check",
        "camp_cite:convert",
        "essay_compile:preview:no_draft",
        "essay_compile:preview:with_draft",
        "essay_compile:approve_draft:staged",
        "essay_compile:approve_draft:executed",
        "essay_compile:compile",
        "essay_compile:track_changes",
        "essay_system:health",
        "essay_system:backups:list",
        "essay_system:backups:create",
        "essay_system:backups:restore",
        "essay_system:support_bundle",
        "essay_system:copy_to_documents",
        "essay_system:set_language",
        "essay_intake:read_brief",
        "essay_intake:save_contract",
        "essay_intake:voice_profile_read",
        "essay_intake:voice_profile_save",
        "essay_intake:voice_profile_clear",
        "essay_draft:writing_sheet_create",
        "essay_draft:writing_sheet_skip:executed",
        "essay_draft:writing_sheet_import:executed",
        "essay_draft:trim_check",
        "essay_draft:gates",
        "essay_draft:confirm_action",
    }
)


def test_client_responses_contract_validates_via_gate_tool() -> None:
    tool = _load_tool("_essay_writer_check_client_contracts", CHECK_CLIENT_CONTRACTS_PATH)
    raw, contract = _load_client_responses()
    assert "\u00b7" not in raw
    assert tool.validate_client_responses_contract(contract, raw_text=raw) == []
    assert tool.check_contracts(REPO) == []
    assert EXPECTED_RESPONSE_KEYS <= set(contract["responses"].keys())

    proc = subprocess.run(
        [sys.executable, str(CHECK_CLIENT_CONTRACTS_PATH)],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout

    run_gates = _load_tool("_essay_writer_run_gates_cc", REPO / "tools" / "run_gates.py")
    steps = list(run_gates.FAST_STEPS)
    assert steps.index("client_contracts") == steps.index("schemas") + 1
    assert steps.index("ruff") == steps.index("client_contracts") + 1


def test_essay_project_output_schema_extra_declares_version_archived_keys() -> None:
    from essay_writer.mcp import schemas

    spec = next(s for s in schemas.WRITER_TOOL_SPECS if s.name == "essay_project")
    assert spec.output_schema is not None
    props = spec.output_schema["properties"]
    assert props["version_archived"] == {"type": "boolean"}
    assert props["version_archived_reason"] == {"type": ["string", "null"]}


def test_live_core_handlers_match_client_responses_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from docx import Document

    from essay_writer.engine import ui_delete_archived
    from essay_writer.mcp.tool_camp_cite import handle_camp_cite
    from essay_writer.mcp.tool_compile import handle_compile
    from essay_writer.mcp.tool_draft import handle_draft
    from essay_writer.mcp.tool_intake import handle_intake
    from essay_writer.mcp.tool_project import handle_project
    from essay_writer.mcp.tool_research import handle_research
    from essay_writer.mcp.tool_review import handle_review
    from essay_writer.mcp.tool_system import handle_system
    from essay_writer.mcp.tool_ui_delete_archived import handle_ui_delete_archived
    from essay_writer.mcp.tool_ui_draft import (
        handle_ui_draft_edit_sentence,
        handle_ui_draft_save_section,
        handle_ui_draft_state,
    )
    from essay_writer.mcp.tool_ui_sources import handle_ui_sources_state
    from essay_writer.mcp.tool_ui_writing_sheet import handle_ui_writing_sheet
    from essay_writer.word.writing_sheet_extract import DRAFT_PLACEHOLDER
    from essay_writer.workspace.paths import work_dir, workspace_root

    tool = _load_tool("_essay_writer_check_client_contracts", CHECK_CLIENT_CONTRACTS_PATH)
    _raw, contract = _load_client_responses()
    validated_keys: set[str] = set()
    elicit_caps: dict[str, Any] = {"elicitation": {"form": {}}}

    def _assert_matches(key: str, res: Any) -> dict[str, Any]:
        assert not res.is_error, f"{key} failed: {res}"
        payload = res.structured_content
        assert isinstance(payload, dict), f"{key} missing structured_content"
        errors = tool.validate_response_envelope(contract, key, payload)
        assert errors == [], f"{key} schema mismatch: {errors}\npayload={payload}"
        validated_keys.add(key)
        return payload

    def _seed_plan(essay_id: str) -> str:
        quote = "Rail investment cuts commuter delays by twelve percent."
        sources_dir = work_dir(essay_id) / "sources"
        sources_dir.mkdir(parents=True, exist_ok=True)
        (sources_dir / "smith-2024.txt").write_text(
            f"Smith, J. (2024) Urban Corridors.\n{quote}\n"
            "Higher frequency transit expands daily access across outer districts.\n",
            encoding="utf-8",
        )
        ev_res = handle_research(
            {
                "action": "save_evidence",
                "essay_id": essay_id,
                "records": [
                    {
                        "source_id": "S1",
                        "title": "Urban Corridors",
                        "authors": ["Smith, J."],
                        "year": "2024",
                        "locator": "sources/smith-2024.txt",
                        "quotes": [quote],
                    }
                ],
            }
        )
        assert not ev_res.is_error, ev_res
        cg_res = handle_research(
            {
                "action": "save_claim_graph",
                "essay_id": essay_id,
                "thesis_or_purpose": "Transit investment improves urban mobility and access.",
                "nodes": [
                    {
                        "claim_id": "c1",
                        "section_id": "sec-1",
                        "claim_text": "Rail investment reduces peak commuter delays.",
                        "rhetorical_move": "argument",
                        "evidence_refs": [{"source_id": "S1"}],
                    }
                ],
            }
        )
        assert not cg_res.is_error, cg_res
        ap_res = handle_research({"action": "approve_plan", "essay_id": essay_id})
        assert not ap_res.is_error, ap_res
        return quote

    _assert_matches("essay_project:list", handle_project({"action": "list"}))

    created = _assert_matches(
        "essay_project:create",
        handle_project({"action": "create", "module": "MOD1010"}),
    )
    seq_id = str(created["essay_id"])

    _assert_matches("essay_project:list", handle_project({"action": "list"}))
    _assert_matches(
        "essay_project:resume", handle_project({"action": "resume", "essay_id": seq_id})
    )
    _assert_matches(
        "essay_project:clone:staged",
        handle_project({"action": "clone", "module": "MOD1010", "stage_preview": True}),
    )
    _assert_matches(
        "essay_project:delete:staged",
        handle_project({"action": "delete", "module": "MOD1010", "essay_id": seq_id}),
    )

    _assert_matches(
        "essay_ui_sources_state:state",
        handle_ui_sources_state({"essay_id": seq_id}),
    )
    _assert_matches(
        "essay_ui_draft_state:load",
        handle_ui_draft_state({"essay_id": seq_id}),
    )
    _assert_matches(
        "essay_ui_writing_sheet:load",
        handle_ui_writing_sheet({"action": "load", "essay_id": seq_id}),
    )

    _assert_matches(
        "essay_compile:preview:no_draft",
        handle_compile({"action": "preview", "essay_id": seq_id}),
    )
    _assert_matches(
        "essay_intake:read_brief",
        handle_intake({"action": "read_brief", "essay_id": seq_id}),
    )
    _assert_matches(
        "essay_intake:save_contract",
        handle_intake(
            {
                "action": "save_contract",
                "essay_id": seq_id,
                "question": "How does transit investment shape urban mobility?",
                "genre": "essay",
                "min_words": 15,
                "max_words": 400,
                "target_words": 80,
                "gather_floor": 1,
                "required_headings": ["Introduction"],
                "rubric_criteria": [
                    {
                        "criterion": "Analysis",
                        "weight_percent": 100.0,
                        "top_band_description": "Clear, evidence-backed analysis.",
                    }
                ],
            }
        ),
    )
    _assert_matches(
        "essay_intake:voice_profile_read",
        handle_intake({"action": "voice_profile_read", "essay_id": seq_id}),
    )
    _assert_matches(
        "essay_intake:voice_profile_save",
        handle_intake({"action": "voice_profile_save", "essay_id": seq_id, "preset": "standard"}),
    )
    _assert_matches(
        "essay_intake:voice_profile_clear",
        handle_intake({"action": "voice_profile_clear", "essay_id": seq_id}),
    )

    quote = _seed_plan(seq_id)
    _assert_matches(
        "essay_ui_writing_sheet:skip:staged",
        handle_ui_writing_sheet(
            {"action": "skip", "essay_id": seq_id, "reason": "direct"},
            client_capabilities=elicit_caps,
        ),
    )
    _assert_matches(
        "essay_draft:writing_sheet_skip:executed",
        handle_draft({"action": "writing_sheet_skip", "essay_id": seq_id}),
    )

    ws_created = _assert_matches(
        "essay_draft:writing_sheet_create",
        handle_draft(
            {
                "action": "writing_sheet_create",
                "essay_id": seq_id,
                "copy_to_documents": False,
            }
        ),
    )
    sheet_path = Path(str(ws_created["data"]["result"]["file_path"]))
    sheet_doc = Document(str(sheet_path))
    for para in sheet_doc.paragraphs:
        if DRAFT_PLACEHOLDER in para.text:
            para.text = "Rail investment cuts commuter delays and widens urban job access."
            break
    sheet_doc.save(str(sheet_path))
    _assert_matches(
        "essay_draft:writing_sheet_import:executed",
        handle_draft({"action": "writing_sheet_import", "essay_id": seq_id}),
    )

    body_md = (
        f'As Smith reports, "{quote}" [@S1]. '
        "Rail investment cuts commuter delays and widens urban job access across outer districts [@S1]."
    )
    staged_commit = handle_draft(
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "title": "Urban Mobility and Transit Investment",
            "body_markdown": body_md,
            "stage_preview": True,
        }
    )
    assert not staged_commit.is_error and staged_commit.structured_content is not None
    commit_tx = str(staged_commit.structured_content["data"]["tx_id"])
    _assert_matches(
        "essay_draft:confirm_action",
        handle_draft({"action": "confirm_action", "essay_id": seq_id, "tx_id": commit_tx}),
    )

    _assert_matches(
        "essay_draft:gates",
        handle_draft({"action": "gates", "essay_id": seq_id}),
    )
    _assert_matches(
        "essay_draft:trim_check",
        handle_draft(
            {
                "action": "trim_check",
                "essay_id": seq_id,
                "section_id": "sec-1",
                "body_markdown": (
                    f'Smith reports, "{quote}" [@S1]. '
                    "Frequent transit expands daily access across outer districts [@S1]."
                ),
            }
        ),
    )

    loaded_draft = _assert_matches(
        "essay_ui_draft_state:load",
        handle_ui_draft_state({"essay_id": seq_id}),
    )
    draft_sha = str(loaded_draft["data"]["ir_sha256"])
    first_sent_id = str(loaded_draft["data"]["paragraphs"][0]["sentences"][0]["sentence_id"])
    edited_draft = _assert_matches(
        "essay_ui_draft_edit_sentence:edit_sentence",
        handle_ui_draft_edit_sentence(
            {
                "essay_id": seq_id,
                "section_id": "sec-1",
                "sentence_id": first_sent_id,
                "expected_ir_sha256": draft_sha,
                "text": f'As Smith shows, "{quote}".',
            }
        ),
    )
    edited_sha = str(edited_draft["data"]["ir_sha256"])
    _assert_matches(
        "essay_ui_draft_save_section:save_section",
        handle_ui_draft_save_section(
            {
                "essay_id": seq_id,
                "section_id": "sec-1",
                "expected_ir_sha256": edited_sha,
                "markdown": body_md,
            }
        ),
    )

    _assert_matches(
        "essay_compile:preview:with_draft",
        handle_compile({"action": "preview", "essay_id": seq_id}),
    )
    inspected = handle_review({"action": "inspect", "essay_id": seq_id})
    assert not inspected.is_error and inspected.structured_content is not None
    verdict = handle_review(
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": str(inspected.structured_content["data"]["ir_sha256"]),
            "passed": True,
        }
    )
    assert not verdict.is_error, verdict

    _assert_matches(
        "essay_compile:approve_draft:staged",
        handle_compile({"action": "approve_draft", "essay_id": seq_id, "stage_preview": True}),
    )
    _assert_matches(
        "essay_compile:approve_draft:executed",
        handle_compile({"action": "approve_draft", "essay_id": seq_id}),
    )
    _assert_matches(
        "essay_compile:compile",
        handle_compile({"action": "compile", "essay_id": seq_id}),
    )
    _assert_matches(
        "essay_system:copy_to_documents",
        handle_system({"action": "copy_to_documents", "essay_id": seq_id}),
    )

    cloned = _assert_matches(
        "essay_project:clone:executed",
        handle_project({"action": "clone", "module": "MOD1010", "start_stage": 4}),
    )
    seq_v2 = str(cloned["essay_id"])
    _assert_matches(
        "essay_compile:track_changes",
        handle_compile(
            {
                "action": "track_changes",
                "essay_id": seq_v2,
                "from_version": 1,
                "to_version": 2,
            }
        ),
    )

    _assert_matches(
        "essay_project:export:preview",
        handle_project({"action": "export", "essay_id": seq_v2, "step": "preview"}),
    )
    exported = _assert_matches(
        "essay_project:export:save",
        handle_project({"action": "export", "essay_id": seq_v2, "step": "save"}),
    )
    export_zip = str(workspace_root() / str(exported["data"]["result"]["path"]))
    _assert_matches(
        "essay_project:import:preview",
        handle_project({"action": "import", "step": "preview", "archive_path": export_zip}),
    )
    _assert_matches(
        "essay_project:import:save",
        handle_project({"action": "import", "step": "save", "archive_path": export_zip}),
    )

    _assert_matches("camp_cite:styles", handle_camp_cite({"action": "styles"}))
    sample_source = {
        "source_type": "journal_article",
        "authors": ["Smith, J."],
        "year": "2024",
        "title": "Urban Corridors",
        "container_title": "Transport Studies",
        "volume": "12",
        "issue": "3",
        "pages": "10-20",
    }
    _assert_matches(
        "camp_cite:generate",
        handle_camp_cite(
            {"action": "generate", "style_id": "harvard_ctr", "sources": [sample_source]}
        ),
    )
    _assert_matches(
        "camp_cite:check",
        handle_camp_cite(
            {
                "action": "check",
                "style_id": "harvard_ctr",
                "body": "Transit investment lowers congestion (Smith, 2024).",
                "references": "Smith, J. (2024) 'Urban Corridors', Transport Studies, 12(3), pp. 10-20.",
            }
        ),
    )
    _assert_matches(
        "camp_cite:convert",
        handle_camp_cite(
            {
                "action": "convert",
                "source_style": "harvard_ctr",
                "target_style": "apa7",
                "body": "Transit investment lowers congestion (Smith, 2024).",
                "references": "Smith, J. (2024) 'Urban Corridors', Transport Studies, 12(3), pp. 10-20.",
            }
        ),
    )

    _assert_matches("essay_system:health", handle_system({"action": "health"}))
    _assert_matches(
        "essay_system:backups:list",
        handle_system({"action": "backups", "mode": "list", "essay_id": seq_v2}),
    )
    created_snap = _assert_matches(
        "essay_system:backups:create",
        handle_system({"action": "backups", "mode": "create", "essay_id": seq_v2}),
    )
    snap_id = str(created_snap["data"]["snapshot_id"])
    _assert_matches(
        "essay_system:backups:restore",
        handle_system(
            {"action": "backups", "mode": "restore", "essay_id": seq_v2, "snapshot": snap_id}
        ),
    )
    _assert_matches(
        "essay_system:support_bundle",
        handle_system({"action": "support_bundle", "essay_id": seq_v2}),
    )
    _assert_matches(
        "essay_system:set_language",
        handle_system({"action": "set_language", "ui_language": "zh-HK"}),
    )

    _assert_matches(
        "essay_project:archive",
        handle_project({"action": "archive", "module": "MOD1010"}),
    )
    monkeypatch.setattr(ui_delete_archived, "_LAST_DISMISS_MONOTONIC", None)
    monkeypatch.setattr(ui_delete_archived.sys, "platform", "darwin")
    monkeypatch.setattr(ui_delete_archived, "_run_mac_confirm", lambda _plan, _runner: "canceled")
    trash_plan = ui_delete_archived.compute_archived_trash_plan(seq_id)
    _assert_matches(
        "essay_ui_delete_archived:trash",
        handle_ui_delete_archived(
            {"essay_id": seq_id, "expected_state_sha256": trash_plan.state_sha256}
        ),
    )
    _assert_matches(
        "essay_project:unarchive",
        handle_project({"action": "unarchive", "module": "MOD1010"}),
    )

    assert validated_keys == set(contract["responses"].keys())


def test_client_contract_validator_rejects_mutations() -> None:
    tool = _load_tool("_essay_writer_check_client_contracts", CHECK_CLIENT_CONTRACTS_PATH)
    _raw, base_contract = _load_client_responses()
    defs = base_contract["$defs"]

    missing_required_envelope: dict[str, Any] = {
        "ok": True,
        "tool": "essay_system",
        "action": "set_language",
        "summary": "Saved.",
        "next_step": None,
        "error_code": None,
        "essay_id": None,
        "phase": None,
        "data": {},
    }
    errs = tool.validate_response_envelope(
        base_contract, "essay_system:set_language", missing_required_envelope
    )
    assert errs, "validator should reject missing required key ui_language"

    wrong_type_envelope = copy.deepcopy(missing_required_envelope)
    wrong_type_envelope["data"] = {"ui_language": 123}
    errs_type = tool.validate_response_envelope(
        base_contract, "essay_system:set_language", wrong_type_envelope
    )
    assert errs_type, "validator should reject wrong type for ui_language"

    bool_as_int = tool.validate_instance({"type": "integer"}, True, defs)
    assert bool_as_int, "validator must not treat bool as integer"

    dangling = copy.deepcopy(base_contract)
    dangling["responses"]["essay_system:set_language"]["properties"]["broken"] = {
        "$ref": "#/$defs/DoesNotExist"
    }
    assert tool.validate_client_responses_contract(dangling), "must reject dangling $ref"

    cyclic = copy.deepcopy(base_contract)
    cyclic["$defs"]["CycleA"] = {"$ref": "#/$defs/CycleB"}
    cyclic["$defs"]["CycleB"] = {"$ref": "#/$defs/CycleA"}
    assert tool.validate_client_responses_contract(cyclic), "must reject cyclic $ref"

    bad_env = copy.deepcopy(base_contract)
    bad_env["responses"]["essay_system:set_language"]["x-envelope"] = "data.invalid"
    assert tool.validate_client_responses_contract(bad_env), "must reject invalid x-envelope"

    bad_type = copy.deepcopy(base_contract)
    bad_type["responses"]["essay_system:set_language"]["properties"]["ui_language"] = {
        "type": "decimal"
    }
    assert tool.validate_client_responses_contract(bad_type), "must reject unknown JSON type"

    assert tool.validate_client_responses_contract(
        base_contract,
        raw_text='{"note": "a\u00b7b"}',
    ), "must reject literal U+00B7 middle dots"
