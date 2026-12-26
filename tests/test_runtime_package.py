"""Packaged tip sheet and handbook load from the wheel, not a checkout path."""

from __future__ import annotations

import hashlib
from pathlib import Path

from essay_writer.citations.referencing_guide import read_handbook
from essay_writer.runtime_data import HANDBOOK, TIP_SHEET, handbook_text, tip_sheet_text

REPO = Path(__file__).resolve().parents[1]
DOCS_TIP = REPO / "docs" / "templates" / "mid-status.md"
DOCS_HANDBOOK = REPO / "docs" / "referencing-harvard.md"


def test_packaged_runtime_files_match_the_docs_copies() -> None:
    assert tip_sheet_text() == DOCS_TIP.read_text(encoding="utf-8")
    assert handbook_text() == DOCS_HANDBOOK.read_text(encoding="utf-8")
    assert (
        hashlib.sha256(tip_sheet_text().encode()).hexdigest()
        == hashlib.sha256(DOCS_TIP.read_bytes()).hexdigest()
    )
    assert TIP_SHEET.read_text(encoding="utf-8") == tip_sheet_text()
    assert HANDBOOK.read_text(encoding="utf-8") == handbook_text()


def test_tip_sheet_and_handbook_load_without_checkout_docs(monkeypatch, tmp_path) -> None:
    """A missing checkout docs tree must not stop the packaged loaders."""
    monkeypatch.setattr(
        "essay_writer.citations.referencing_guide.handbook_path",
        lambda: tmp_path / "missing" / "referencing-harvard.md",
    )
    monkeypatch.setattr(
        "essay_writer.workspace.durable.repo_root",
        lambda: tmp_path / "not-a-checkout",
    )
    loaded = tip_sheet_text()
    assert "start:" in loaded
    checked = read_handbook()
    assert checked["checked"] is True
    assert checked["endnote"] == "Harvard"
    assert checked["handbook"] == "essay_writer.runtime/referencing-harvard.md"


def test_handbook_states_alphabetical_order_and_year_letters() -> None:
    text = handbook_text()
    assert text == DOCS_HANDBOOK.read_text(encoding="utf-8")

    for stale in (
        "The list contains the sources you cited, in the order you first cited them.",
        "Order: entries stay in the order you first cited them.",
        "The tool does not sort the list, so do not describe it as alphabetical.",
        "It also does not add `2018a` / `2018b` for a repeated year.",
        "that is not what the Word file prints.",
        "Entries stay in file order.",
        "The tool does not assign `2018a` / `2018b`, does not sort",
    ):
        assert stale not in text

    assert (
        "The list contains the sources you cited, in alphabetical order by the first author's "
        "family name, or by the organisation, or by the title when there is no author."
    ) in text
    assert (
        "alphabetical by the first author's family name, or by the organisation, or by the "
        "title when there is no author, then by year, then by title."
    ) in text
    assert (
        "Two works with the same author and year are `2018a` and `2018b`, in title order, "
        "in the list and in the text."
    ) in text
    assert (
        "with `2018a` / `2018b` in title order in the list and in the text. "
        "The list does not rewrite four authors as `et al.`"
    ) in text
    assert (
        "Several sources in one pair of brackets, oldest first. Works from the same year go "
        "in alphabetical order: `(Midgley, 1994; Smith, 1994; UNCHS, 1996; Gandelsonas, 2002)`."
    ) in text


def test_packaged_popup_copy_json_loads_and_matches_all_locales() -> None:
    import json
    from importlib.resources import files

    raw = files("essay_writer.runtime").joinpath("popup_copy.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    locales = data["locales"]
    assert set(locales) == {"en", "zh-HK", "yue", "zh-CN"}
    en_keys = set(locales["en"])
    for lang in ("zh-HK", "yue", "zh-CN"):
        assert set(locales[lang]) == en_keys
        assert set(locales[lang]["checkpoints"]) == set(locales["en"]["checkpoints"])
        assert set(locales[lang]["stage_labels"]) == {"1", "2", "3", "4"}
    assert set(data["relocalize"]) == {
        "plan_summary_pattern",
        "draft_summary_pattern",
        "visuals_header_pattern",
        "visuals_more_pattern",
        "plan_label_pairs",
        "draft_label_pairs",
    }


def test_packaged_mcp_schemas_json_loads_and_matches_live_specs() -> None:
    import json
    from importlib.resources import files

    import pytest

    from essay_ui import UI_SOURCES_URI
    from essay_writer.mcp import schemas

    raw = files("essay_writer.runtime").joinpath("mcp_schemas.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    assert set(data) == {"writer_tools", "writer_app_tools", "reviewer_tools"}

    groups = (
        ("writer_tools", schemas.WRITER_TOOL_NAMES, schemas.WRITER_TOOL_SPECS),
        ("writer_app_tools", schemas.WRITER_APP_TOOL_NAMES, schemas.WRITER_APP_TOOL_SPECS),
        ("reviewer_tools", schemas.REVIEWER_TOOL_NAMES, schemas.REVIEWER_TOOL_SPECS),
    )
    allowed_keys = {
        "name",
        "title",
        "description",
        "annotations",
        "input_schema",
        "output_schema_extra",
        "meta",
    }
    required_keys = {"name", "title", "description", "annotations", "input_schema"}
    sentinel_tools: list[str] = []

    for group_key, expected_names, live_specs in groups:
        entries = data[group_key]
        assert tuple(entry["name"] for entry in entries) == expected_names
        assert tuple(spec.name for spec in live_specs) == expected_names
        for entry, live in zip(entries, live_specs, strict=True):
            assert required_keys <= set(entry) <= allowed_keys
            assert entry["title"] == live.title
            assert entry["description"] == live.description
            assert live.annotations is not None
            assert entry["annotations"] == live.annotations.model_dump(exclude_none=True)
            assert entry["input_schema"] == live.input_schema
            assert (
                schemas.base_output_schema(entry.get("output_schema_extra")) == live.output_schema
            )
            raw_meta = entry.get("meta")
            if isinstance(raw_meta, dict) and isinstance(raw_meta.get("ui"), dict):
                uri = raw_meta["ui"].get("resourceUri")
                if uri is not None:
                    assert uri == "$UI_SOURCES_URI"
                    assert live.meta is not None
                    assert live.meta["ui"]["resourceUri"] == UI_SOURCES_URI
                    sentinel_tools.append(entry["name"])
            else:
                assert raw_meta == live.meta

    assert sentinel_tools == ["essay_research", "essay_draft"]
    assert schemas.ALL_WRITER_TOOL_NAMES == (
        *schemas.WRITER_TOOL_NAMES,
        *schemas.WRITER_APP_TOOL_NAMES,
    )
    assert schemas.ALL_WRITER_TOOL_SPECS == (
        *schemas.WRITER_TOOL_SPECS,
        *schemas.WRITER_APP_TOOL_SPECS,
    )
    with pytest.raises(ValueError, match="Unknown MCP schema resourceUri sentinel"):
        schemas._resolve_meta({"ui": {"resourceUri": "$UNKNOWN_URI"}})
