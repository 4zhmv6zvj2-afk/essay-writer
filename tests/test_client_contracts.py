"""Contract tests for Core-owned client contracts under ``contracts/``."""

from __future__ import annotations

import ast
import copy
import errno
import importlib.util
import json
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any, get_args

import pytest

import camp_cite
from camp_cite.coerce import mapping_to_source_card, source_card_to_mapping
from camp_cite.model import CitationCluster, CitationItem, PartialDate, SourceCard, SourceType
from camp_cite.styles.harvard_ctr import HarvardCtrPlugin
from essay_writer.citations.camp_cite_adapter import source_mapping_to_card

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]
CAMP_CITE_SCHEMA_PATH = REPO / "contracts" / "camp-cite-schema.json"
CLIENT_RESPONSES_PATH = REPO / "contracts" / "client-responses.json"
REFUSALS_PATH = REPO / "contracts" / "refusals.json"
REFUSALS_DOC_PATH = REPO / "docs" / "refusals.md"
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
EXPECTED_BOOL_FIELDS = frozenset({"in_text_only"})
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
        "translated_title",
        "collection_title",
        "article_number",
        "conference_date",
        "ctr_section",
        "original_language",
        "reprint_note",
        "medium",
        "recipient",
        "description",
        "title_casing",
        "source_origin",
    }
)
SAMPLE_CTR_SECTIONS = {
    "book": "G1.1",
    "journal_article": "G2.1",
    "book_chapter": "G1.6",
    "report": "G9.1",
    "webpage": "G24.1",
    "news_article": "G2.5",
    "conference_paper": "G3.1",
    "dataset": "G17.3",
    "software": "G23.1",
    "social_media": "G26.1",
    "legislation": "G10.3a",
    "case_law": "G10.10",
    "audiovisual": "G22.1a",
    "other": "G29",
}


def _load_camp_cite_schema() -> tuple[str, dict[str, Any]]:
    if not CAMP_CITE_SCHEMA_PATH.is_file():
        raise FileNotFoundError(f"missing {CAMP_CITE_SCHEMA_PATH}")
    raw = CAMP_CITE_SCHEMA_PATH.read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("camp-cite-schema.json root must be a JSON object")
    return raw, data


def _sample_field_value(field_key: str, kind: str, *, source_type: str = "") -> Any:
    if kind == "boolean":
        return False
    if kind == "list":
        if field_key == "descriptors":
            return ["v1"]
        return ["Doe, J."]
    if kind == "url":
        return "https://example.org/item"
    if field_key == "ctr_section":
        return SAMPLE_CTR_SECTIONS[source_type]
    overrides = {
        "year": "2024",
        "accessed_date": "2024-05-01",
        "conference_date": "2024-05-12",
        "article_number": "e1024",
        "original_language": "French",
        "reprint_note": "Reprint 2024",
        "medium": "Oil on canvas",
        "recipient": "A. Reader",
        "description": "Synthetic description",
        "doi": "10.1000/example",
        "handle": "@example",
        "jurisdiction": "UK",
        "edition": "2nd",
        "volume": "12",
        "issue": "3",
        "pages": "10-20",
        "version": "1.0",
        "title_casing": "sentence",
        "source_origin": "user_entered",
    }
    return overrides.get(field_key, f"Sample {field_key.replace('_', ' ')}")


def test_camp_cite_schema_contract_integrity_and_runtime_parity() -> None:
    tool = _load_tool("_essay_writer_check_client_contracts", CHECK_CLIENT_CONTRACTS_PATH)
    raw, contract = _load_camp_cite_schema()
    assert tool.validate_camp_cite_contract(contract, raw_text=raw) == []

    assert contract["schemaVersion"] == 2
    assert contract["styles"] == EXPECTED_STYLES
    assert contract["sourceTypes"] == EXPECTED_SOURCE_TYPES
    assert set(contract["sourceTypes"]) == {t.value for t in SourceType}
    assert set(contract["styles"]) == {s.style_id for s in camp_cite.list_styles()}

    fields = contract["fields"]
    assert len(fields) == 41
    assert {k for k, v in fields.items() if v["kind"] == "list"} == EXPECTED_LIST_FIELDS
    assert {k for k, v in fields.items() if v["kind"] == "url"} == EXPECTED_URL_FIELDS
    assert {k for k, v in fields.items() if v["kind"] == "boolean"} == EXPECTED_BOOL_FIELDS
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

    source_types = contract["sourceTypes"]
    styles = contract["styles"]
    assert source_types
    assert styles
    sample_payloads: list[dict[str, Any]] = []
    for st in source_types:
        st_fields = contract["sourceTypeFields"][st]
        payload: dict[str, Any] = {source_type_key: st}
        for key in st_fields:
            payload[key] = _sample_field_value(key, fields[key]["kind"], source_type=st)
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
            elif key == "conference_date":
                assert card.conference_date == PartialDate(
                    year=2024, month=5, day=12, raw="2024-05-12"
                )
            elif key == "in_text_only":
                assert card.in_text_only is False
            else:
                assert getattr(card, key), f"{st}.{key} did not populate SourceCard.{key}"
        assert card.title_casing == "sentence"
        assert card.source_origin == "user_entered"
        assert source_card_to_mapping(card)["title_casing"] == "sentence"
        assert source_card_to_mapping(card)["source_origin"] == "user_entered"
        assert "title_casing" not in source_card_to_mapping(
            mapping_to_source_card({**payload, "title_casing": "raw"})
        )
        assert (
            source_card_to_mapping(mapping_to_source_card({**payload, "title_casing": "title"}))[
                "title_casing"
            ]
            == "title"
        )

        expected_extra = {"legacy_year": "2024"} if "year" in payload else {}
        assert dict(card.extra) == expected_extra, f"{st} unexpected extra: {dict(card.extra)}"
        assert "extra" not in source_card_to_mapping(card), st

        no_year_payload = {k: v for k, v in payload.items() if k != "year"}
        assert dict(mapping_to_source_card(no_year_payload).extra) == {}, st

    for style_id in styles:
        result = camp_cite.generate(sample_payloads, style_id=style_id)
        assert result.style_id == style_id
        assert len(result.entries) == len(contract["sourceTypes"])
        assert all(entry.text.strip() for entry in result.entries)


def test_camp_cite_schema_v2_ctr_in_text_only_and_section_override() -> None:
    _raw, contract = _load_camp_cite_schema()
    st_fields = contract["sourceTypeFields"]
    plugin = HarvardCtrPlugin()

    g32_payload: dict[str, Any] = {
        "source_type": "other",
        "authors": ["Smith, Jane"],
        "year": "2024",
        "title": "Project feedback",
        "medium": "email",
        "recipient": "A. Reader",
        "in_text_only": True,
        "ctr_section": "G32",
    }
    assert set(g32_payload) - {"source_type"} <= set(st_fields["other"])
    g32_card = mapping_to_source_card(g32_payload, source_id="G32_1")
    assert g32_card.in_text_only is True
    assert g32_card.ctr_section == "G32"
    assert g32_card.medium == "email"
    assert g32_card.recipient == "A. Reader"
    assert dict(g32_card.extra) == {"legacy_year": "2024"}

    g32_cluster = CitationCluster(
        occurrence_id="cl-g32",
        form="parenthetical",
        items=(CitationItem("G32_1"),),
    )
    g32_plan = plugin.plan_document((g32_card,), (g32_cluster,))
    assert g32_plan.extra["lean_verdict"] == "ready"
    assert plugin.render_cluster(g32_cluster, g32_plan).inline_text == "(Smith, 2024)"
    assert plugin.render_bibliography(g32_plan) == ()
    assert camp_cite.generate([g32_payload], style_id="harvard_ctr").entries == ()

    g33_payload: dict[str, Any] = {
        "source_type": "software",
        "authors": ["OpenAI"],
        "year": "2024",
        "title": "ChatGPT",
        "recipient": "A. Reader",
        "description": "Response to query on citation style",
        "in_text_only": True,
        "ctr_section": "G33.1",
    }
    assert set(g33_payload) - {"source_type"} <= set(st_fields["software"])
    g33_card = mapping_to_source_card(g33_payload, source_id="G33_1")
    assert g33_card.in_text_only is True
    assert g33_card.ctr_section == "G33.1"
    assert g33_card.recipient == "A. Reader"
    assert g33_card.description == "Response to query on citation style"

    g33_cluster = CitationCluster(
        occurrence_id="cl-g33",
        form="parenthetical",
        items=(CitationItem("G33_1"),),
    )
    g33_plan = plugin.plan_document((g33_card,), (g33_cluster,))
    assert g33_plan.extra["lean_verdict"] == "ready"
    assert plugin.render_cluster(g33_cluster, g33_plan).inline_text == "(OpenAI, 2024)"
    assert plugin.render_bibliography(g33_plan) == ()

    g18_payload: dict[str, Any] = {
        "source_type": "book",
        "authors": ["Camus, Albert"],
        "year": "1942",
        "title": "L'\u00c9tranger",
        "translated_title": "The Outsider",
        "original_language": "French",
        "publisher": "Gallimard",
        "ctr_section": "G1.8",
    }
    assert set(g18_payload) - {"source_type"} <= set(st_fields["book"])
    g18_card = mapping_to_source_card(g18_payload, source_id="G18_1")
    assert g18_card.ctr_section == "G1.8"
    assert g18_card.original_language == "French"
    assert g18_card.translated_title == "The Outsider"
    assert g18_card.in_text_only is False
    assert dict(g18_card.extra) == {"legacy_year": "1942"}

    g18_cluster = CitationCluster(
        occurrence_id="cl-g18",
        form="parenthetical",
        items=(CitationItem("G18_1"),),
    )
    g18_plan = plugin.plan_document((g18_card,), (g18_cluster,))
    assert g18_plan.extra["lean_verdict"] == "ready"
    assert plugin.render_cluster(g18_cluster, g18_plan).inline_text == "(Camus, 1942)"
    g18_bib = plugin.render_bibliography(g18_plan)
    assert len(g18_bib) == 1
    assert g18_bib[0].text == "Camus, A. (1942) L'\u00c9tranger. Gallimard."
    g18_gen = camp_cite.generate([g18_payload], style_id="harvard_ctr")
    assert len(g18_gen.entries) == 1
    assert g18_gen.entries[0].text == g18_bib[0].text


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
            lambda c: c.__setitem__("schemaVersion", 1),
            None,
            id="wrong_schema_version_v1",
        ),
        pytest.param(
            lambda c: c.__setitem__("schemaVersion", 3),
            None,
            id="wrong_schema_version_v3",
        ),
        pytest.param(
            lambda _c: None,
            '{"schemaVersion": 2, "note": "a\u00b7b"}',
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
        "essay_ui_source_set_title_casing:set_title_casing",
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
    assert props["ui_stage"] == {
        "type": "string",
        "enum": ["brief", "research", "plan", "notes", "drafting", "editing", "archived"],
    }

    _raw, contract = _load_client_responses()
    assert contract["$defs"]["UiStage"] == {
        "type": "string",
        "enum": ["brief", "research", "plan", "notes", "drafting", "editing", "archived"],
    }
    resume_schema = contract["responses"]["essay_project:resume"]
    assert "ui_stage" in resume_schema["x-extra-keys"]
    assert "ui_stage" in resume_schema["required"]
    assert resume_schema["properties"]["ui_stage"] == {"$ref": "#/$defs/UiStage"}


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
    from essay_writer.mcp.tool_ui_sources import (
        handle_ui_source_set_manual_citation,
        handle_ui_source_set_title_casing,
        handle_ui_sources_state,
    )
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
    assert created["data"]["module"] == "MOD1010"
    assert created["data"]["module_source"] == "explicit"
    seq_id = str(created["essay_id"])

    _assert_matches("essay_project:list", handle_project({"action": "list"}))
    resumed_brief = _assert_matches(
        "essay_project:resume", handle_project({"action": "resume", "essay_id": seq_id})
    )
    assert resumed_brief["ui_stage"] == "brief"
    assert resumed_brief["data"]["resume"]["ui_stage"] == "brief"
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
    _assert_matches(
        "essay_ui_source_set_title_casing:set_title_casing",
        handle_ui_source_set_title_casing(
            {"essay_id": seq_id, "source_id": "S1", "title_casing": "raw"}
        ),
    )
    _assert_matches(
        "essay_ui_source_set_manual_citation:set_manual_citation",
        handle_ui_source_set_manual_citation(
            {"essay_id": seq_id, "source_id": "S1", "clear": True}
        ),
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
            "examiner_summary": "Draft matches the opened source and meets the brief.",
            "rubric_rows": [{"criterion": "Analysis", "feedback": "Addresses the brief clearly."}],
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
    resumed_archived = _assert_matches(
        "essay_project:resume", handle_project({"action": "resume", "essay_id": seq_v2})
    )
    assert resumed_archived["ui_stage"] == "archived"
    assert resumed_archived["data"]["resume"]["ui_stage"] == "archived"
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

    invalid_ui_stage = tool.validate_instance({"$ref": "#/$defs/UiStage"}, "missing_pdfs", defs)
    assert invalid_ui_stage, "validator must reject non-canonical ui_stage values"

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


def _load_refusals_contract() -> tuple[str, dict[str, Any]]:
    assert REFUSALS_PATH.is_file(), f"missing {REFUSALS_PATH}"
    raw = REFUSALS_PATH.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert isinstance(data, dict)
    return raw, data


def _const_str(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _call_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return ""


def _kw_str(node: ast.Call, kw_name: str) -> str | None:
    for kw in node.keywords:
        if kw.arg == kw_name:
            return _const_str(kw.value)
    return None


def _iter_py_trees(folder: Path) -> list[ast.Module]:
    trees: list[ast.Module] = []
    for path in sorted(folder.rglob("*.py")):
        if "_vendor" in path.parts:
            continue
        trees.append(ast.parse(path.read_text(encoding="utf-8")))
    return trees


def _collect_mcp_ast_error_codes() -> set[str]:
    codes: set[str] = set()
    for tree in _iter_py_trees(REPO / "src" / "essay_writer" / "mcp"):
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node)
            if name == "error_result":
                if len(node.args) >= 3 and (val := _const_str(node.args[2])):
                    codes.add(val)
                if val := _kw_str(node, "error_code"):
                    codes.add(val)
            elif name == "make_result":
                if val := _kw_str(node, "error_code"):
                    codes.add(val)
            elif name == "legacy_result":
                if val := _kw_str(node, "error_code_fallback"):
                    codes.add(val)
            elif name == "_refused_report_result":
                if val := _kw_str(node, "default_code"):
                    codes.add(val)
            elif name == "WorkflowGateError":
                if node.args and (val := _const_str(node.args[0])):
                    codes.add(val)
    common_tree = ast.parse(
        (REPO / "src" / "essay_writer" / "mcp" / "common.py").read_text(encoding="utf-8")
    )
    for node in ast.walk(common_tree):
        if isinstance(node, ast.FunctionDef) and node.name == "default_next_step_for_code":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Dict):
                    for key in sub.keys:
                        if val := _const_str(key):
                            codes.add(val)
    return codes


def _collect_engine_and_store_ast_error_codes() -> set[str]:
    codes: set[str] = set()
    first_arg_ctors = frozenset(
        {
            "WorkflowGateError",
            "CompileError",
            "DraftActionError",
            "WritingSheetActionError",
            "ArchivedTrashError",
            "UiActionError",
            "draft_err",
            "_err",
        }
    )
    for folder in (
        REPO / "src" / "essay_writer" / "engine",
        REPO / "src" / "essay_writer" / "store",
    ):
        for tree in _iter_py_trees(folder):
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name = _call_name(node)
                if name in first_arg_ctors:
                    if node.args and (val := _const_str(node.args[0])):
                        codes.add(val)
                    if val := _kw_str(node, "code"):
                        codes.add(val)
                elif name == "ArchivedSequenceError":
                    if val := _kw_str(node, "code"):
                        codes.add(val)
                if val := _kw_str(node, "stale_code"):
                    codes.add(val)
    return codes


def _collect_gate1_ast_codes() -> set[str]:
    codes: set[str] = set()
    gates_tree = ast.parse(
        (REPO / "src" / "essay_writer" / "engine" / "gates.py").read_text(encoding="utf-8")
    )
    for node in ast.walk(gates_tree):
        if isinstance(node, ast.Call) and _call_name(node) in {"_citation_finding", "_add"}:
            if node.args and (val := _const_str(node.args[0])):
                codes.add(val)
            elif node.args and isinstance(node.args[0], ast.Call):
                for arg in node.args[0].args:
                    if val := _const_str(arg):
                        codes.add(val)
        elif isinstance(node, ast.FunctionDef) and node.name == "_check_writer_marker_scan":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Dict):
                    for value_node in sub.values:
                        if val := _const_str(value_node):
                            codes.add(val)
    return codes


def _collect_camp_cite_docx_refusal_codes() -> set[str]:
    codes: set[str] = set()
    for rel in (
        "src/camp_cite/_docx_zip_guard.py",
        "src/camp_cite/_docx_security.py",
        "src/camp_cite/docx_io.py",
    ):
        tree = ast.parse((REPO / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_name(node) in {
                "DocxRefusalError",
                "refusal_cls",
            }:
                if node.args and (val := _const_str(node.args[0])):
                    codes.add(val)
    return codes


def _collect_camp_cite_convert_refusal_codes() -> set[str]:
    codes: set[str] = set()
    engine_tree = ast.parse((REPO / "src" / "camp_cite" / "engine.py").read_text(encoding="utf-8"))
    for node in ast.walk(engine_tree):
        if isinstance(node, ast.Call) and _call_name(node) == "_refuse_convert":
            if val := _kw_str(node, "code"):
                codes.add(val)
        elif isinstance(node, ast.FunctionDef) and node.name == "_refuse_unsupported_docx_snapshot":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Tuple) and len(sub.elts) == 4:
                    if val := _const_str(sub.elts[1]):
                        codes.add(val)
    detect_tree = ast.parse(
        (REPO / "src" / "camp_cite" / "_engine_convert_detect.py").read_text(encoding="utf-8")
    )
    for node in ast.walk(detect_tree):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple):
            if len(node.value.elts) == 2 and isinstance(node.value.elts[1], ast.Tuple):
                inner = node.value.elts[1]
                if len(inner.elts) == 3 and (val := _const_str(inner.elts[0])):
                    codes.add(val)
    return codes


def _collect_runtime_branch_error_codes() -> set[str]:
    from essay_writer.citations.lean_kernel import LeanKernelUnavailableError
    from essay_writer.engine.compiler import CompileError
    from essay_writer.engine.fsm import WorkflowGateError
    from essay_writer.engine.reviewer import RubricNumericScoreError
    from essay_writer.engine.roll_forward import RollForwardStageError
    from essay_writer.mcp.common import format_student_error
    from essay_writer.mcp.confirm_mw import ConfirmStatus
    from essay_writer.workspace.durable import RepoSaveRefused

    exceptions: tuple[BaseException, ...] = (
        RubricNumericScoreError("No numeric marks."),
        RollForwardStageError("Invalid stage."),
        WorkflowGateError(
            "plan-approval-required",
            "Approve plan first.",
            next_step="Review and approve the plan first.",
        ),
        CompileError("", "Could not compile."),
        RepoSaveRefused("Not a student save."),
        FileNotFoundError("missing.txt"),
        sqlite3.OperationalError("database is locked"),
        ValueError("bad value"),
        OSError(errno.ELOOP, "Too many levels of symbolic links"),
        OSError(errno.EIO, "disk error"),
        LeanKernelUnavailableError("missing binary", code="missing_binary"),
        RuntimeError("unexpected"),
    )
    codes = {format_student_error(exc)[0] for exc in exceptions}
    codes.update(
        f"tx-{status}"
        for status in get_args(ConfirmStatus)
        if status not in {"confirmed", "discarded"}
    )
    codes.update({"archive", "unarchive", "essay-id", "repo-not-save", "voice-profile"})
    return codes


def test_refusals_contract_validates_via_gate_tool() -> None:
    tool = _load_tool("_essay_writer_check_client_contracts", CHECK_CLIENT_CONTRACTS_PATH)
    raw, contract = _load_refusals_contract()
    assert "\u00b7" not in raw
    assert tool.validate_refusals_contract(contract, raw_text=raw) == []
    assert tool.check_contracts(REPO) == []
    refusal_keys = list(contract["refusals"].keys())
    assert refusal_keys == sorted(refusal_keys)

    proc = subprocess.run(
        [sys.executable, str(CHECK_CLIENT_CONTRACTS_PATH)],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "refusals" in proc.stdout


def test_refusals_contract_covers_all_core_error_codes() -> None:
    _raw, contract = _load_refusals_contract()
    catalog_codes = set(contract["refusals"].keys())

    mcp_codes = _collect_mcp_ast_error_codes()
    engine_codes = _collect_engine_and_store_ast_error_codes()
    gate1_codes = _collect_gate1_ast_codes()
    docx_codes = _collect_camp_cite_docx_refusal_codes()
    convert_codes = _collect_camp_cite_convert_refusal_codes()
    runtime_codes = _collect_runtime_branch_error_codes()

    expected_gate1_additions = {
        "citation-marker-issue",
        "citation-off-topic-source",
        "citation-no-evidence-overlap",
        "citation-number-mismatch",
    }
    assert expected_gate1_additions <= gate1_codes

    all_emitted = (
        mcp_codes | engine_codes | gate1_codes | docx_codes | convert_codes | runtime_codes
    )
    missing = sorted(all_emitted - catalog_codes)
    assert missing == [], f"contracts/refusals.json is missing emitted error_code(s): {missing}"


def test_refusals_contract_matches_docs_refusals_md() -> None:
    _raw, contract = _load_refusals_contract()
    doc_text = REFUSALS_DOC_PATH.read_text(encoding="utf-8")
    assert "\u00b7" not in doc_text
    assert "## vNext MCP" in doc_text
    vnext_section = doc_text.split("## vNext MCP", 1)[1]
    documented_codes = set(re.findall(r"`([a-z][a-z0-9-]*)`", vnext_section))

    undocumented = sorted(set(contract["refusals"].keys()) - documented_codes)
    assert undocumented == [], f"docs/refusals.md vNext section missing code(s): {undocumented}"


@pytest.mark.parametrize(
    ("mutator", "raw_override"),
    [
        pytest.param(lambda c: c.__setitem__("schemaVersion", 2), None, id="wrong_schema_version"),
        pytest.param(
            lambda c: c.__setitem__("schemaVersion", True), None, id="bool_schema_version"
        ),
        pytest.param(lambda c: c.__setitem__("extraKey", True), None, id="unexpected_top_key"),
        pytest.param(
            lambda c: c.__setitem__("supportedLangs", ["en", "zh-HK"]),
            None,
            id="missing_supported_lang",
        ),
        pytest.param(
            lambda c: c.__setitem__("categories", ["blocked", "stale"]),
            None,
            id="missing_categories",
        ),
        pytest.param(
            lambda c: c["categories"].append("custom"),
            None,
            id="unknown_category_declared",
        ),
        pytest.param(lambda c: c["refusals"].clear(), None, id="empty_refusals"),
        pytest.param(
            lambda c: c["refusals"].__setitem__(
                "Bad_Code",
                {
                    "category": "validation",
                    "retryable": True,
                    "messages": {"en": "Bad.", "zh-HK": "錯。", "zh-CN": "错。"},
                },
            ),
            None,
            id="non_kebab_code",
        ),
        pytest.param(
            lambda c: c["refusals"]["invalid-input"].__setitem__("next_step", "Try again."),
            None,
            id="unexpected_entry_key",
        ),
        pytest.param(
            lambda c: c["refusals"]["invalid-input"].__setitem__("category", "fatal"),
            None,
            id="unknown_entry_category",
        ),
        pytest.param(
            lambda c: c["refusals"]["invalid-input"].__setitem__("retryable", "yes"),
            None,
            id="non_bool_retryable",
        ),
        pytest.param(
            lambda c: c["refusals"]["invalid-input"]["messages"].pop("zh-CN"),
            None,
            id="missing_message_lang",
        ),
        pytest.param(
            lambda c: c["refusals"]["invalid-input"]["messages"].__setitem__("en", "   "),
            None,
            id="blank_message_string",
        ),
        pytest.param(
            lambda c: c["refusals"]["invalid-input"]["messages"].__setitem__("en", " Untrimmed."),
            None,
            id="untrimmed_message_string",
        ),
        pytest.param(
            lambda c: c["refusals"]["invalid-input"]["messages"].__setitem__(
                "en", "Run essay_compile again."
            ),
            None,
            id="forbidden_essay_tool_name",
        ),
        pytest.param(
            lambda c: c["refusals"]["invalid-input"]["messages"].__setitem__(
                "en", "Run camp_cite again."
            ),
            None,
            id="forbidden_camp_cite_tool_name",
        ),
        pytest.param(
            lambda _c: None,
            '{"schemaVersion": 1, "note": "a\u00b7b"}',
            id="middle_dot_in_raw_json",
        ),
    ],
)
def test_refusals_validator_rejects_mutations(
    mutator: Callable[[dict[str, Any]], Any],
    raw_override: str | None,
) -> None:
    tool = _load_tool("_essay_writer_check_client_contracts", CHECK_CLIENT_CONTRACTS_PATH)
    _raw, base_contract = _load_refusals_contract()
    candidate = copy.deepcopy(base_contract)
    assert tool.validate_refusals_contract(candidate) == []
    mutator(candidate)
    assert tool.validate_refusals_contract(candidate, raw_text=raw_override)
