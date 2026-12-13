"""End-to-end regression tests for Stage 5 validation, Stage 7 webCheck schema, and Stage 9 cover matching."""

from __future__ import annotations

import asyncio
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from helpers import (
    CLARIFY_OPEN,
    card_digest_for,
    mark_stage7_edited,
    open_sequence,
    write_upload,
)

from essay_writer.brief.assignment_gate import assignment_requirements
from essay_writer.brief.cover_spec import title_page_cover_lines
from essay_writer.research.research import essay_research_full
from essay_writer.research.saved_sources import list_written
from essay_writer.server import build_server
from essay_writer.word.review import essay_review
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import _render_cover_lines, essay_pack_render_word
from essay_writer.workspace.paths import essay_dir, work_dir

REPO = Path(__file__).resolve().parents[1]
TOPIC = "How do urban cooling policies reduce heat risk?"


def _plant_five_sources(workspace: Path, module: str) -> tuple[str, list[dict[str, Any]]]:
    papers = [
        (
            "src-1",
            "smith.md",
            "Smith, J.",
            "2020",
            "Urban tree canopy cooling",
            "Canopy expansion lowered peak street temperatures by two degrees.",
        ),
        (
            "src-2",
            "jones.md",
            "Jones, A.",
            "2021",
            "Cool roof reflectivity in dense cities",
            "Reflective roofs reduced summer roof surface heat across dense districts.",
        ),
        (
            "src-3",
            "patel.md",
            "Patel, R.",
            "2022",
            "Permeable pavements and urban heat",
            "Permeable surfacing moderated daytime heat retention on transit corridors.",
        ),
        (
            "src-4",
            "chen.md",
            "Chen, L.",
            "2023",
            "District cooling governance",
            "Municipal heat plans coordinated shaded corridors with emergency clinics.",
        ),
        (
            "src-5",
            "garcia.md",
            "Garcia, M.",
            "2024",
            "Blue-green infrastructure equity",
            "Water-sensitive parks narrowed heat exposure gaps across neighbourhoods.",
        ),
    ]
    sources: list[dict[str, Any]] = []
    for source_id, filename, author, year, title, quote in papers:
        write_upload(
            workspace,
            module,
            filename,
            f"{author} ({year}) {title}.\n{quote}\n",
        )
        sources.append(
            {
                "id": source_id,
                "origin": "upload",
                "locator": f"uploads/{module}/{filename}",
                "author": author,
                "year": year,
                "title": title,
                "quote": quote,
            }
        )
    seq = open_sequence(module)
    preview = essay_research_full(
        seq,
        TOPIC,
        "preview",
        sources,
        clarify_context=CLARIFY_OPEN,
    )
    assert preview["ok"] is True, preview
    saved = essay_research_full(
        seq,
        TOPIC,
        "save",
        sources,
        clarify_context=CLARIFY_OPEN,
        previewFingerprint=card_digest_for(seq, "essay_research_full"),
    )
    assert saved["ok"] is True, saved
    assert list_written(seq) is True
    return seq, sources


def _draft_body(seq: str, *, include_module_title: bool = True) -> dict[str, Any]:
    draft: dict[str, Any] = {
        "essay_id": seq,
        "title": "Urban Cooling Policy Evaluation",
        "referencing": "harvard",
        "assessment": "Individual report",
        "sections": [
            {
                "heading": "Introduction",
                "body": (
                    "This report evaluates how municipal urban cooling policies reduce heat risk "
                    "across dense districts through canopy expansion [@S1] and reflective roofs [@S2]."
                ),
            },
            {
                "heading": "Analysis and findings",
                "body": (
                    "Empirical studies confirm complementary thermal benefits across interventions. "
                    "Permeable transit corridors reduce daytime heat retention [@S3], while municipal "
                    "heat plans align shaded routes with emergency clinics [@S4]. "
                    "Water-sensitive parks also narrow heat exposure gaps across neighbourhoods [@S5]."
                ),
            },
            {
                "heading": "Conclusion",
                "body": (
                    "Coordinated urban cooling portfolios reduce peak heat risk most effectively "
                    "when physical retrofits pair with equitable neighbourhood targeting [@S1; @S5]."
                ),
            },
        ],
    }
    if include_module_title:
        draft["module_title"] = "Environmental Policy"
    return draft


def test_validate_uses_saved_sources_when_draft_sources_omitted(workspace: Path) -> None:
    """Bug #1: omitting draft['sources'] after Stage 4B falls back to saved sources.json."""
    module = "ENV5011AA"
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: report\nModule code: {module}\nQuestion: {TOPIC}\n",
        encoding="utf-8",
    )
    seq, _sources = _plant_five_sources(workspace, module)
    draft = _draft_body(seq)
    assert "sources" not in draft

    preview = essay_pack_validate(seq, draft, "preview")
    assert preview["ok"] is True, preview
    assert preview["passed"] is True, preview
    assert preview["blockers"] == [], preview
    assert not preview.get("failed_gates"), preview
    assert len(preview["sources"]) == 5
    assert preview.get("saved_sources")

    saved = essay_pack_validate(
        seq,
        step="save",
        use_saved_draft=True,
        previewFingerprint=preview["previewFingerprint"],
    )
    assert saved["ok"] is True, saved
    assert saved["stored"] is True, saved
    assert saved["recorded_pass"] is True, saved


def test_validate_still_refuses_explicit_empty_sources_and_unknown_markers(
    workspace: Path,
) -> None:
    """Bug #1 boundary: explicit sources=[] or non-list sources and unknown @S99 stay refused."""
    module = "ENV5012AA"
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: report\nModule code: {module}\nQuestion: {TOPIC}\n",
        encoding="utf-8",
    )
    seq, _sources = _plant_five_sources(workspace, module)

    explicit_empty = {**_draft_body(seq), "sources": []}
    empty_res = essay_pack_validate(seq, explicit_empty, "preview")
    assert empty_res["passed"] is False, empty_res
    blocker_codes = {item["code"] for item in empty_res.get("blockers") or []}
    assert "not-in-sources" in blocker_codes or "source-floor" in blocker_codes, empty_res
    failed_names = {item["name"] for item in empty_res.get("failed_gates") or []}
    assert "gathered-sources" in failed_names, empty_res

    bad_type = {**_draft_body(seq), "sources": "not-a-list"}
    bad_type_res = essay_pack_validate(seq, bad_type, "preview")
    assert bad_type_res["passed"] is False, bad_type_res
    assert any(item["code"] == "not-in-sources" for item in bad_type_res.get("blockers") or [])

    unknown_marker = _draft_body(seq)
    unknown_marker["sections"][0]["body"] += " Unsupported claim [@S99]."
    unknown_res = essay_pack_validate(seq, unknown_marker, "preview")
    assert unknown_res["ok"] is False, unknown_res


def test_essay_stage_mcp_schema_and_tools_json_document_webcheck() -> None:
    """Bug #2: live MCP schema and tools.json both document Stage 7 webCheck keys."""
    tools = asyncio.run(build_server().list_tools())
    stage_tool = next(item for item in tools if item.name == "essay_stage")
    web_check_schema = stage_tool.input_schema["properties"]["webCheck"]
    description = web_check_schema.get("description") or ""
    assert description, web_check_schema
    for key in ("currency", "tone", "clarity"):
        assert key in description.casefold(), description

    doors = json.loads(
        (REPO / "src" / "essay_writer" / "prompts" / "chat" / "tools.json").read_text(
            encoding="utf-8"
        )
    )
    stage_door = next(item for item in doors if item["tool"] == "essay_stage")
    door_desc = stage_door["description"]
    assert "webCheck" in door_desc
    for key in ("currency", "tone", "clarity"):
        assert key in door_desc.casefold(), door_desc


def test_render_cover_lines_keeps_module_title_when_module_code_is_set() -> None:
    """Bug #3 unit check: _render_cover_lines preserves module_title alongside module code without duplication."""
    sections = [{"heading": "Introduction", "paragraphs": ["Body prose."]}]

    with_code = _render_cover_lines(
        "Urban Cooling Policy Evaluation",
        sections,
        {"module": "ENV5004AA", "module_title": "Environmental Policy"},
        120,
    )
    assert any("ENV5004AA" in line and "Environmental Policy" in line for line in with_code), (
        with_code
    )

    already_combined = _render_cover_lines(
        "Urban Cooling Policy Evaluation",
        sections,
        {"module": "ENV5004AA Environmental Policy", "module_title": "Environmental Policy"},
        120,
    )
    combined_line = next(line for line in already_combined if "ENV5004AA" in line)
    assert combined_line.count("Environmental Policy") == 1, combined_line


@pytest.mark.parametrize("include_in_draft", [True, False])
def test_stage9_review_passes_docx_with_module_title_cover_field(
    workspace: Path,
    include_in_draft: bool,
) -> None:
    """Bug #3 E2E: render_word writes module_title onto cover so Stage 9 essay_review passes."""
    module = "ENV5013AA" if include_in_draft else "ENV5014AA"
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: report\n"
        f"Module code: {module}\n"
        f"Module title: Environmental Policy\n"
        f"Question: {TOPIC}\n"
        f"Title page: Include module title, module code, assignment title, and word count.\n",
        encoding="utf-8",
    )
    seq, sources = _plant_five_sources(workspace, module)
    draft = {**_draft_body(seq, include_module_title=include_in_draft), "sources": sources}

    val_preview = essay_pack_validate(seq, draft, "preview")
    assert val_preview["ok"] is True and val_preview["passed"] is True, val_preview
    val_save = essay_pack_validate(
        seq,
        step="save",
        use_saved_draft=True,
        previewFingerprint=val_preview["previewFingerprint"],
    )
    assert val_save["ok"] is True and val_save["recorded_pass"] is True, val_save

    mark_stage7_edited(seq)
    word_preview = essay_pack_render_word(seq, step="preview", stage="7", use_saved_draft=True)
    assert word_preview["ok"] is True, word_preview
    word_save = essay_pack_render_word(
        seq,
        step="save",
        stage="7",
        use_saved_draft=True,
        previewFingerprint=word_preview["previewFingerprint"],
    )
    assert word_save["ok"] is True and word_save["wrote"] is True, word_save

    docx_path = work_dir(seq) / "output" / f"{seq}.docx"
    xml = zipfile.ZipFile(docx_path).read("word/document.xml").decode("utf-8")
    assert "Environmental Policy" in xml

    review_preview = essay_review(
        seq,
        "9",
        "PASS",
        "preview",
        seat="reviewer",
        constitution=(
            "The report evaluates how urban cooling policies reduce heat risk across "
            "dense districts with five gathered sources and Harvard references."
        ),
    )
    assert review_preview["ok"] is True, review_preview
    assert review_preview.get("refused") is None, review_preview


def test_stage9_pack_module_title_precedence_over_brief(workspace: Path) -> None:
    """Finding 1: pack['module_title'] takes precedence over brief 'Module title:' in .docx and Stage 9."""
    module = "ENV5015AA"
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: report\n"
        f"Module code: {module}\n"
        f"Module title: Environmental Policy\n"
        f"Question: {TOPIC}\n"
        f"Title page: Include module title, module code, assignment title, and word count.\n",
        encoding="utf-8",
    )
    seq, sources = _plant_five_sources(workspace, module)
    draft = {**_draft_body(seq, include_module_title=False), "sources": sources}
    draft["module_title"] = "Pack Title"

    val_preview = essay_pack_validate(seq, draft, "preview")
    assert val_preview["ok"] is True and val_preview["passed"] is True, val_preview
    val_save = essay_pack_validate(
        seq,
        step="save",
        use_saved_draft=True,
        previewFingerprint=val_preview["previewFingerprint"],
    )
    assert val_save["ok"] is True and val_save["recorded_pass"] is True, val_save

    mark_stage7_edited(seq)
    word_preview = essay_pack_render_word(seq, step="preview", stage="7", use_saved_draft=True)
    assert word_preview["ok"] is True, word_preview
    word_save = essay_pack_render_word(
        seq,
        step="save",
        stage="7",
        use_saved_draft=True,
        previewFingerprint=word_preview["previewFingerprint"],
    )
    assert word_save["ok"] is True and word_save["wrote"] is True, word_save

    docx_path = work_dir(seq) / "output" / f"{seq}.docx"
    xml = zipfile.ZipFile(docx_path).read("word/document.xml").decode("utf-8")
    assert "Pack Title" in xml
    assert "Environmental Policy" not in xml

    review_preview = essay_review(
        seq,
        "9",
        "PASS",
        "preview",
        seat="reviewer",
        constitution=(
            "The report evaluates how urban cooling policies reduce heat risk across "
            "dense districts with five gathered sources and Harvard references."
        ),
    )
    assert review_preview["ok"] is True, review_preview
    assert review_preview.get("refused") is None, review_preview


@pytest.mark.parametrize("include_in_draft", [False, True])
def test_render_word_omits_module_title_when_brief_has_no_title_page_fields(
    workspace: Path,
    include_in_draft: bool,
) -> None:
    """Finding 2: without a Title page field list, .docx cover omits module_title like Stage 9."""
    module = "ENV5016AA" if not include_in_draft else "ENV5017AA"
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: report\n"
        f"Module code: {module}\n"
        f"Module title: Environmental Policy\n"
        f"Question: {TOPIC}\n",
        encoding="utf-8",
    )
    seq, sources = _plant_five_sources(workspace, module)
    draft = {**_draft_body(seq, include_module_title=include_in_draft), "sources": sources}

    expected_lines = title_page_cover_lines(seq, draft, {"title": draft["title"], "word_count": {}})
    assert not any("Environmental Policy" in line for line in expected_lines), expected_lines

    val_preview = essay_pack_validate(seq, draft, "preview")
    assert val_preview["ok"] is True and val_preview["passed"] is True, val_preview
    val_save = essay_pack_validate(
        seq,
        step="save",
        use_saved_draft=True,
        previewFingerprint=val_preview["previewFingerprint"],
    )
    assert val_save["ok"] is True and val_save["recorded_pass"] is True, val_save

    mark_stage7_edited(seq)
    word_preview = essay_pack_render_word(seq, step="preview", stage="7", use_saved_draft=True)
    assert word_preview["ok"] is True, word_preview
    word_save = essay_pack_render_word(
        seq,
        step="save",
        stage="7",
        use_saved_draft=True,
        previewFingerprint=word_preview["previewFingerprint"],
    )
    assert word_save["ok"] is True and word_save["wrote"] is True, word_save

    docx_path = work_dir(seq) / "output" / f"{seq}.docx"
    xml = zipfile.ZipFile(docx_path).read("word/document.xml").decode("utf-8")
    assert "Environmental Policy" not in xml


def test_module_title_not_extracted_from_negative_context_prose(workspace: Path) -> None:
    """Finding 3 / CODING_STANDARDS §2: prose mentioning 'module title' does not populate module_title."""
    module = "ENV5018AA"
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: report\n"
        f"Module code: {module}\n"
        f"Question: How should the module title appear when comparing policy briefs?\n"
        f"Guidance: Consider whether the module title: should stay concise in policy briefs.\n"
        f"Module title:\n"
        f"\n"
        f"Title page: Include module title, module code, assignment title, and word count.\n",
        encoding="utf-8",
    )
    seq = open_sequence(module)
    record = assignment_requirements(seq)
    assert "module_title" in (record.get("title_page") or {}).get("fields", []), record
    assert record.get("module_title") is None, record
