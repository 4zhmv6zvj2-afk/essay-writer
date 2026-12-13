"""Permanent end-to-end MCP safeguard tests from setup through Stage 10.

Runs in-process against the real mounted writer and reviewer MCP servers with
zero external network calls, zero mocked stage handoffs, and zero pre-built
``.docx`` fixtures.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml.ns import qn
from mcp.server.mcpserver import MCPServer
from openxml_audit import OpenXmlValidator

from essay_writer.diagnostics.build_status import reset_status
from essay_writer.server import build_review_server, build_server
from essay_writer.word.essay_draft import bibliography_sources
from essay_writer.word.writing_sheet import (
    DRAFT_LABEL,
    DRAFT_PLACEHOLDER,
    GUIDE_END_MARKER,
    GUIDE_START_MARKER,
    WRITING_SHEET_NAME,
)
from essay_writer.workspace.paths import essay_dir, work_dir, workspace_root
from essay_writer.workspace.voice_profile import VOICE_PROFILE_NAME

_MODULE = "MOD1011AA"
_TOPIC = "How can municipal heat adaptation policies reduce urban climate risk equitably?"
_TITLE = "Equitable Municipal Heat Adaptation Policies"
_MODULE_TITLE = "Urban Climate Policy"

_CLARIFY_OPEN: dict[str, dict[str, bool]] = {
    "objective": {"leave_open": True},
    "background": {"leave_open": True},
    "issues": {"leave_open": True},
    "guidance": {"leave_open": True},
}

_BANNED_SHEET_TERMS = (
    "humanizer",
    "gptzero",
    "turnitin",
    "grammarly",
    "pangram",
    "detector %",
    "ai-score",
    "human %",
    "burstiness",
    "perplexity",
)

# Existing untyped object parameters without Field descriptions; new object
# parameters on any mounted MCP tool must document their expected shape.
_LEGACY_UNDOCUMENTED_OBJECT_PARAMS: frozenset[tuple[str, str]] = frozenset(
    {
        ("essay_copy_save", "draft"),
        ("essay_draft_render_word", "draft"),
        ("essay_draft_validate", "draft"),
        ("essay_gates", "pack"),
        ("essay_research_full", "clarify_context"),
        ("essay_research_full", "industry"),
        ("essay_research_summary", "industry"),
        ("essay_revise", "pack"),
        ("essay_stage", "paperChoice"),
    }
)


def _list_tools(server: MCPServer) -> dict[str, Any]:
    async def _run() -> list[Any]:
        return list(await server.list_tools())

    return {tool.name: tool for tool in asyncio.run(_run())}


def _call_json(
    server: MCPServer,
    name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    async def _run() -> Any:
        return await server.call_tool(name, arguments)

    result = asyncio.run(_run())
    for block in getattr(result, "content", ()):
        text = getattr(block, "text", None)
        if isinstance(text, str):
            data = json.loads(text)
            assert isinstance(data, dict), f"tool {name} returned non-object JSON: {data!r}"
            return data
    raise AssertionError(f"tool {name} returned no text content: {result!r}")


def _make_student_sample_docx(path: Path) -> Path:
    """Create a realistic student sample .docx carrying PII and References to test scrubbing."""
    doc = Document()
    doc.add_paragraph("Past Essay on Urban Transport", style="Title")
    doc.add_paragraph("Student Name: Alice Example")
    doc.add_paragraph("Student ID: 20249981")
    doc.add_paragraph("Email: alice@example.com")
    doc.add_paragraph("Introduction", style="Heading 1")
    doc.add_paragraph(
        "Local bus networks reduce daily traffic delays when cities protect bus lanes during "
        "peak commuting hours. However, drivers only switch to public transit when timetables "
        "stay steady across every season. Because fare costs shape household choices, councils "
        "need simple daily caps that residents can understand right away."
    )
    doc.add_paragraph("Discussion", style="Heading 1")
    doc.add_paragraph(
        "Evidence from regional transport surveys shows that reliable maintenance matters more "
        "than short pilot schemes. Residents report higher trust when operators publish clear "
        "monthly arrival figures and fix broken shelters quickly."
    )
    doc.add_paragraph("References", style="Heading 1")
    doc.add_paragraph(
        "Taylor, C. (2022) 'Bus priority governance', Transport Studies, 18(2), pp. 40-56. "
        "Available at: https://example.org/transport-18 (Accessed: 5 May 2025)."
    )
    doc.save(str(path))
    return path


def _fill_writing_sheet_docx(path: Path, drafts: dict[str, list[str]]) -> None:
    """Replace each section's placeholder in writing-sheet.docx with student prose."""
    doc = Document(str(path))
    current_heading = ""
    for para in list(doc.paragraphs):
        style_name = para.style.name if para.style is not None else ""
        text = para.text.strip()
        if style_name == "Heading 1":
            current_heading = text
            continue
        if text == DRAFT_PLACEHOLDER and current_heading in drafts:
            student_paras = drafts[current_heading]
            para.text = student_paras[0]
            anchor = para._element
            for extra in student_paras[1:]:
                new_p = doc.add_paragraph(extra)
                anchor.addnext(new_p._element)
                anchor = new_p._element
    doc.save(str(path))


def _seed_five_local_sources(app_root: Path, module: str) -> list[dict[str, Any]]:
    """Write five local Markdown uploads and return matching source records."""
    rows = [
        (
            "src-1",
            "smith-2020.md",
            "Smith, J.",
            "2020",
            "Urban tree canopy cooling in dense neighbourhoods",
            "Journal of Urban Climate",
            "12",
            "1",
            "14-29",
            "10.5555/urban-climate-01",
            "Street canopy expansion lowered peak afternoon air temperatures by two degrees across dense blocks.",
        ),
        (
            "src-2",
            "jones-2021.md",
            "Jones, A.",
            "2021",
            "Reflective roof standards for residential retrofits",
            "Building Policy Review",
            "9",
            "3",
            "44-61",
            "10.5555/urban-climate-02",
            "Reflective roof coatings reduced summer indoor peak heat loads across low-rise apartment stock.",
        ),
        (
            "src-3",
            "patel-2022.md",
            "Patel, R.",
            "2022",
            "Permeable transit corridors and surface heat retention",
            "Cities and Environment",
            "15",
            "2",
            "88-104",
            "10.5555/urban-climate-03",
            "Permeable paving moderated daytime heat retention along bus corridors and pedestrian crossings.",
        ),
        (
            "src-4",
            "chen-2023.md",
            "Chen, L.",
            "2023",
            "Municipal heat action plans and community clinics",
            "Public Health Governance",
            "21",
            "4",
            "210-226",
            "10.5555/urban-climate-04",
            "Coordinated municipal heat plans linked shaded transit stops with neighbourhood cooling centres.",
        ),
        (
            "src-5",
            "garcia-2024.md",
            "Garcia, M.",
            "2024",
            "Equitable funding for urban blue-green infrastructure",
            "Environmental Equity Quarterly",
            "7",
            "1",
            "5-22",
            "10.5555/urban-climate-05",
            "Targeted maintenance grants narrowed cooling access gaps between lower-income and affluent wards.",
        ),
    ]
    upload_folder = app_root / "uploads" / module
    upload_folder.mkdir(parents=True, exist_ok=True)
    sources: list[dict[str, Any]] = []
    for (
        source_id,
        filename,
        author,
        year,
        title,
        container,
        volume,
        issue,
        pages,
        doi,
        quote,
    ) in rows:
        url = f"https://example.org/papers/{source_id}"
        (upload_folder / filename).write_text(
            f"{author} ({year}) '{title}', {container}, {volume}({issue}), pp. {pages}. "
            f"doi:{doi} Available at: {url}\n\n{quote}\n",
            encoding="utf-8",
        )
        sources.append(
            {
                "id": source_id,
                "origin": "upload",
                "locator": f"uploads/{module}/{filename}",
                "author": author,
                "year": year,
                "title": title,
                "container": container,
                "volume": volume,
                "issue": issue,
                "pages": pages,
                "doi": doi,
                "url": url,
                "quote": quote,
                "annotation": (
                    f"{author} ({year}) examines {title.casefold()} for municipal heat policy. "
                    f'The study notes: "{quote}"'
                ),
            }
        )
    return sources


def _writing_sheet_sections() -> list[dict[str, Any]]:
    return [
        {
            "heading": "Introduction",
            "word_target": 65,
            "bullets": [
                "Define urban heat risk and why municipal policy matters.",
                "State thesis: combined physical cooling and targeted funding work equitably.",
            ],
            "sources": ["@S1", "@S2"],
        },
        {
            "heading": "Canopy and Reflective Retrofits",
            "word_target": 75,
            "bullets": [
                "Compare street tree canopy cooling with reflective roof standards.",
            ],
            "facts": ["Street canopy lowered afternoon air temperatures by two degrees (@S1)."],
            "sources": ["@S1", "@S2"],
        },
        {
            "heading": "Transit Corridors and Surface Heat",
            "word_target": 70,
            "bullets": [
                "Show how permeable paving cools pedestrian and bus corridors.",
            ],
            "sources": ["@S3"],
        },
        {
            "heading": "Governance and Equitable Funding",
            "word_target": 75,
            "bullets": [
                "Link heat action plans with neighbourhood cooling centres and maintenance grants.",
            ],
            "sources": ["@S4", "@S5"],
        },
        {
            "heading": "Conclusion",
            "word_target": 55,
            "bullets": [
                "Summarise the combined policy judgement without adding new evidence.",
            ],
            "sources": ["@S1", "@S5"],
        },
    ]


def _student_draft_sections() -> dict[str, list[str]]:
    """~340 words of plain student prose across five sections citing [@S1]-[@S5]."""
    return {
        "Introduction": [
            (
                "Dense cities face growing summer heat waves because dark roofs and paved roads "
                "trap daytime warmth overnight. Municipal governments shape this risk through "
                "building standards, street design, and public health planning. This essay argues "
                "that local heat adaptation reduces climate risk fairly only when councils combine "
                "physical cooling measures with targeted funding for vulnerable districts [@S1; @S2]."
            )
        ],
        "Canopy and Reflective Retrofits": [
            (
                "Physical cooling works best when outdoor shade and building retrofits reinforce "
                "each other. Expanding street tree canopy lowered peak afternoon air temperatures "
                "by two degrees across dense blocks, offering immediate relief along residential "
                "walkways [@S1]. At the same time, reflective roof coatings reduced summer indoor "
                "heat loads in low-rise apartments where older households often lack mechanical "
                "air conditioning [@S2]. Pairing both tools protects residents indoors and outdoors."
            )
        ],
        "Transit Corridors and Surface Heat": [
            (
                "Daily travel exposes commuters and older residents to extreme pavement heat even "
                "when nearby buildings stay cool. Evidence from urban street trials shows that "
                "permeable paving moderated daytime heat retention along busy bus corridors and "
                "pedestrian crossings [@S3]. Upgrading transit corridors alongside residential "
                "blocks ensures that people who walk or rely on public buses experience lower "
                "thermal stress throughout working days [@S3]."
            )
        ],
        "Governance and Equitable Funding": [
            (
                "Technical upgrades alone cannot guarantee fair outcomes unless councils match "
                "infrastructure with social support and steady budgets. Municipal heat action "
                "plans that linked shaded transit stops with neighbourhood cooling centres "
                "improved protection during severe heat alerts [@S4]. However, poorer districts "
                "frequently fall behind when cities rely on short grants. Targeted maintenance "
                "funding narrowed cooling access gaps between lower-income and affluent wards "
                "over time [@S5]."
            )
        ],
        "Conclusion": [
            (
                "Municipal heat adaptation succeeds when physical interventions and fair budgets "
                "move together. Tree canopy, reflective roofs, and permeable transit streets "
                "cut physical heat exposure across daily life [@S1; @S2; @S3]. Linking those "
                "upgrades to community cooling plans and long-term ward funding ensures every "
                "neighbourhood shares the protection [@S4; @S5]."
            )
        ],
    }


def _build_draft_payload(
    seq: str,
    sections_map: dict[str, list[str]],
    *,
    stage7_edit_sentence: str | None = None,
) -> dict[str, Any]:
    """Structured draft payload intentionally omitting draft['sources']."""
    sections: list[dict[str, Any]] = []
    for heading, paragraphs in sections_map.items():
        body = "\n\n".join(paragraphs)
        if stage7_edit_sentence and heading == "Governance and Equitable Funding":
            body = f"{body} {stage7_edit_sentence}"
        sections.append({"heading": heading, "body": body})
    return {
        "essay_id": seq,
        "title": _TITLE,
        "referencing": "harvard",
        "assessment": "Individual essay",
        "sections": sections,
    }


def _stage_preview_and_save(
    server: MCPServer,
    seq: str,
    stage: str,
    look: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    preview = _call_json(
        server,
        "essay_stage",
        {"essay_id": seq, "stage": stage, "step": "preview", "look": look},
    )
    assert preview["ok"] is True, (stage, preview)
    assert preview["stored"] is False, (stage, preview)
    saved = _call_json(
        server,
        "essay_stage",
        {
            "essay_id": seq,
            "stage": stage,
            "step": "save",
            "look": look,
            "cardAction": preview["cardAction"],
            "previewFingerprint": preview["previewFingerprint"],
        },
    )
    assert saved["ok"] is True, (stage, saved)
    assert saved["stored"] is True, (stage, saved)
    return preview, saved


def _object_param_schemas(input_schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    props = input_schema.get("properties")
    if not isinstance(props, dict):
        return {}
    found: dict[str, dict[str, Any]] = {}
    for name, spec in props.items():
        if not isinstance(spec, dict):
            continue
        types: list[Any] = [spec.get("type")]
        any_of = spec.get("anyOf")
        if isinstance(any_of, list):
            types.extend(item.get("type") for item in any_of if isinstance(item, dict))
        if "object" in types:
            found[name] = spec
    return found


def test_full_mcp_stage1_to_10_writing_sheet_and_voice_profile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Walk one unbroken essay from setup through Stage 10 via mounted MCP servers."""
    home = tmp_path / "home"
    home.mkdir()
    app_dir = home / "Documents" / "Essay-writer" / "app"
    kb1_dir = home / "Documents" / "Essay-writer" / "KB1"

    real_which = shutil.which
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
    for var in (
        "CONSENSUS_API_KEY",
        "OPENALEX_API_KEY",
        "XAI_API_KEY",
        "ESSAY_WRITER_UNPAYWALL_EMAIL",
        "ESSAY_WRITER_MAC_DIR",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "no-cloud")
    monkeypatch.setattr(
        "essay_writer.install.setup.shutil.which",
        lambda name, *args, **kwargs: (
            None if name in {"agent", "grok"} else real_which(name, *args, **kwargs)
        ),
    )
    reset_status()

    writer = build_server()
    reviewer = build_review_server()

    try:
        # 1. Tool surface + essay_health.
        writer_tools = _list_tools(writer)
        reviewer_tools = _list_tools(reviewer)
        assert len(writer_tools) == 27
        assert {"essay_voice_profile", "essay_writing_sheet"} <= set(writer_tools)
        assert set(reviewer_tools) == {"essay_review"}

        health = _call_json(writer, "essay_health", {})
        assert health["ok"] is True, health
        assert health["alive"] is True, health
        door_names = {row["tool"] for row in health["doors"] if isinstance(row, dict)}
        assert len(door_names) == 27
        assert {"essay_voice_profile", "essay_writing_sheet"} <= door_names

        # 2. essay_setup (preview -> save).
        setup_args = {
            "app_path": str(app_dir),
            "kb1_path": str(kb1_dir),
            "acknowledge_skipped_searches": True,
        }
        setup_preview = _call_json(writer, "essay_setup", {**setup_args, "step": "preview"})
        assert setup_preview["ok"] is True, setup_preview
        assert setup_preview["wrote"] is False
        setup_saved = _call_json(writer, "essay_setup", {**setup_args, "step": "save"})
        assert setup_saved["ok"] is True, setup_saved
        assert setup_saved["wrote"] is True
        assert workspace_root() == app_dir.resolve()

        # 3. essay_voice_profile (read -> preset esl_plain -> sample .docx with PII/refs scrubbed).
        vp_initial = _call_json(writer, "essay_voice_profile", {"action": "read"})
        assert vp_initial["ok"] is True
        assert vp_initial["configured"] is False

        vp_preset_prev = _call_json(
            writer,
            "essay_voice_profile",
            {"action": "save", "step": "preview", "mode": "preset", "preset": "esl_plain"},
        )
        assert vp_preset_prev["ok"] is True and vp_preset_prev["wrote"] is False
        vp_preset_save = _call_json(
            writer,
            "essay_voice_profile",
            {
                "action": "save",
                "step": "save",
                "mode": "preset",
                "preset": "esl_plain",
                "previewFingerprint": vp_preset_prev["previewFingerprint"],
            },
        )
        assert vp_preset_save["ok"] is True and vp_preset_save["wrote"] is True

        sample_docx = _make_student_sample_docx(home / "Documents" / "student-sample.docx")
        vp_sample_prev = _call_json(
            writer,
            "essay_voice_profile",
            {
                "action": "save",
                "step": "preview",
                "mode": "sample",
                "sample_paths": [str(sample_docx)],
            },
        )
        assert vp_sample_prev["ok"] is True and vp_sample_prev["wrote"] is False
        vp_sample_save = _call_json(
            writer,
            "essay_voice_profile",
            {
                "action": "save",
                "step": "save",
                "mode": "sample",
                "sample_paths": [str(sample_docx)],
                "previewFingerprint": vp_sample_prev["previewFingerprint"],
            },
        )
        assert vp_sample_save["ok"] is True and vp_sample_save["wrote"] is True

        vp_disk_raw = (app_dir / VOICE_PROFILE_NAME).read_text(encoding="utf-8")
        vp_disk = json.loads(vp_disk_raw)
        assert vp_disk["mode"] == "sample"
        assert len(vp_disk["excerpts"]) >= 2
        for scrubbed in (
            "Alice Example",
            "20249981",
            "alice@example.com",
            "Taylor, C.",
            "https://example.org/transport-18",
        ):
            assert scrubbed not in vp_disk_raw, scrubbed

        # 4. essay_version_new (MOD1011AA -> MOD1011AA-1).
        ver_prev = _call_json(
            writer,
            "essay_version_new",
            {"module": _MODULE, "step": "preview"},
        )
        assert ver_prev["ok"] is True, ver_prev
        ver_save = _call_json(
            writer,
            "essay_version_new",
            {
                "module": _MODULE,
                "step": "save",
                "previewFingerprint": ver_prev["previewFingerprint"],
            },
        )
        assert ver_save["ok"] is True, ver_save
        seq = str(ver_save["version_id"])
        assert seq == f"{_MODULE}-1"

        # 5. Seed brief.md and five local Markdown sources.
        module_folder = essay_dir(_MODULE)
        module_folder.mkdir(parents=True, exist_ok=True)
        (module_folder / "brief.md").write_text(
            f"Module code: {_MODULE}\n"
            f"Module title: {_MODULE_TITLE}\n"
            f"Question: {_TOPIC}\n"
            "Title page: Include module title, module code, assignment title, and word count. "
            "Do not include student name.\n"
            "Genre: essay\n"
            "Word count: 250 to 450 words\n"
            "Referencing: Harvard\n"
            "Sources: Use at least 5 academic sources.\n",
            encoding="utf-8",
        )
        sources = _seed_five_local_sources(app_dir, _MODULE)

        # 6. Stages 1, 2, 3 (preview -> save).
        stage1_look = (
            f"Question: {_TOPIC}\n"
            f"Module: {_MODULE} ({_MODULE_TITLE})\n"
            "Genre: essay.\n"
            "Word count: 250 to 450 words.\n"
            "Referencing: Harvard.\n"
            "Sources: At least 5 academic sources.\n"
            "Title page: Include module title, module code, assignment title, and word count; "
            "do not include student name."
        )
        _stage_preview_and_save(writer, seq, "1", stage1_look)
        _stage_preview_and_save(
            writer,
            seq,
            "2",
            "Position: Municipal heat adaptation reduces climate risk fairly only when councils "
            "pair canopy, cool roofs, and permeable streets with targeted ward funding.",
        )
        stage3_prev, _stage3_save = _stage_preview_and_save(
            writer,
            seq,
            "3",
            "Plan covers five sections: Introduction, Canopy and Reflective Retrofits, "
            "Transit Corridors and Surface Heat, Governance and Equitable Funding, and Conclusion.",
        )
        stage3_rules = str(stage3_prev.get("rules") or "").casefold()
        assert "table" in stage3_rules and "bullet" in stage3_rules, stage3_rules

        # 7. Research summary -> annotated-bibliography -> research full -> critical-review.
        sum_prev = _call_json(
            writer,
            "essay_research_summary",
            {
                "essay_id": seq,
                "topic": _TOPIC,
                "step": "preview",
                "sources": sources,
            },
        )
        assert sum_prev["ok"] is True, sum_prev
        sum_save = _call_json(
            writer,
            "essay_research_summary",
            {
                "essay_id": seq,
                "topic": _TOPIC,
                "step": "save",
                "sources": sources,
                "previewFingerprint": sum_prev["previewFingerprint"],
            },
        )
        assert sum_save["ok"] is True and sum_save["stored"] is True, sum_save

        _stage_preview_and_save(
            writer,
            seq,
            "annotated-bibliography",
            "Five academic sources gathered and annotated covering canopy, roofs, paving, "
            "municipal clinics, and equitable maintenance grants.",
        )

        full_prev = _call_json(
            writer,
            "essay_research_full",
            {
                "essay_id": seq,
                "topic": _TOPIC,
                "step": "preview",
                "sources": sources,
                "clarify_context": _CLARIFY_OPEN,
            },
        )
        assert full_prev["ok"] is True, full_prev
        full_save = _call_json(
            writer,
            "essay_research_full",
            {
                "essay_id": seq,
                "topic": _TOPIC,
                "step": "save",
                "sources": sources,
                "clarify_context": _CLARIFY_OPEN,
                "previewFingerprint": full_prev["previewFingerprint"],
            },
        )
        assert full_save["ok"] is True and full_save["stored"] is True, full_save

        _stage_preview_and_save(
            writer,
            seq,
            "critical-review",
            "Critical review confirms physical cooling interventions require sustained ward-level "
            "maintenance funding and linked health centres to close heat equity gaps.",
        )

        # 8. Writing sheet create -> inspect -> student fills prose -> import.
        sheet_sections = _writing_sheet_sections()
        ws_create_prev = _call_json(
            writer,
            "essay_writing_sheet",
            {
                "essay_id": seq,
                "action": "create",
                "step": "preview",
                "title": _TITLE,
                "sections": sheet_sections,
                "word_target": "340 words",
            },
        )
        assert ws_create_prev["ok"] is True and ws_create_prev["wrote"] is False, ws_create_prev
        ws_create_save = _call_json(
            writer,
            "essay_writing_sheet",
            {
                "essay_id": seq,
                "action": "create",
                "step": "save",
                "title": _TITLE,
                "sections": sheet_sections,
                "word_target": "340 words",
                "previewFingerprint": ws_create_prev["previewFingerprint"],
            },
        )
        assert ws_create_save["ok"] is True and ws_create_save["wrote"] is True, ws_create_save

        sheet_path = work_dir(seq) / WRITING_SHEET_NAME
        assert sheet_path.is_file()
        sheet_doc = Document(str(sheet_path))
        sheet_text = "\n".join(p.text for p in sheet_doc.paragraphs)
        assert "Dictate" in sheet_text
        for banned in _BANNED_SHEET_TERMS:
            assert banned not in sheet_text.casefold(), banned

        guide_starts = [p for p in sheet_doc.paragraphs if p.text.strip() == GUIDE_START_MARKER]
        assert len(guide_starts) == 5
        for para in guide_starts:
            p_pr = para._p.find(qn("w:pPr"))
            assert p_pr is not None and p_pr.find(qn("w:shd")) is not None
            assert any(run.italic for run in para.runs)

        student_sections = _student_draft_sections()
        total_student_words = sum(
            len(text.split()) for paras in student_sections.values() for text in paras
        )
        assert 280 <= total_student_words <= 400, total_student_words
        _fill_writing_sheet_docx(sheet_path, student_sections)

        ws_import_prev = _call_json(
            writer,
            "essay_writing_sheet",
            {"essay_id": seq, "action": "import", "step": "preview"},
        )
        assert ws_import_prev["ok"] is True and ws_import_prev["wrote"] is False, ws_import_prev
        assert ws_import_prev["empty_sections"] == []
        ws_import_save = _call_json(
            writer,
            "essay_writing_sheet",
            {
                "essay_id": seq,
                "action": "import",
                "step": "save",
                "previewFingerprint": ws_import_prev["previewFingerprint"],
            },
        )
        assert ws_import_save["ok"] is True and ws_import_save["wrote"] is True, ws_import_save

        outline_md = (work_dir(seq) / "student-outline" / "writing-sheet-draft.md").read_text(
            encoding="utf-8"
        )
        assert "Dense cities face growing summer heat waves" in outline_md
        for scaffold in (GUIDE_START_MARKER, GUIDE_END_MARKER, DRAFT_LABEL, DRAFT_PLACEHOLDER):
            assert scaffold not in outline_md, scaffold

        # 9. Stage 5 (preview auto-saves and advances to Stage 6).
        stage5_look = "\n\n".join(
            f"## {heading}\n\n" + "\n\n".join(paras) for heading, paras in student_sections.items()
        )
        stage5_res = _call_json(
            writer,
            "essay_stage",
            {"essay_id": seq, "stage": "5", "step": "preview", "look": stage5_look},
        )
        assert stage5_res["ok"] is True, stage5_res
        assert stage5_res["stored"] is True, stage5_res
        assert stage5_res["current"] == "6", stage5_res
        assert stage5_res["student_outline"]["headings"] == list(student_sections)
        assert stage5_res["voice_profile"]["mode"] == "sample"
        assert "=== STUDENT VOICE CEILING ===" in str(stage5_res["rules"])

        # 10. essay_draft_validate omitting draft['sources'] + unknown [@S99] refusal.
        bad_draft = _build_draft_payload(seq, student_sections)
        bad_draft["sections"][0]["body"] += " Unsupported claim [@S99]."
        bad_val = _call_json(
            writer,
            "essay_draft_validate",
            {"essay_id": seq, "draft": bad_draft, "step": "preview"},
        )
        assert bad_val["ok"] is False or bad_val.get("passed") is False, bad_val

        draft_v1 = _build_draft_payload(seq, student_sections)
        assert "sources" not in draft_v1
        val1_prev = _call_json(
            writer,
            "essay_draft_validate",
            {"essay_id": seq, "draft": draft_v1, "step": "preview"},
        )
        assert val1_prev["ok"] is True and val1_prev["passed"] is True, val1_prev
        assert val1_prev["blockers"] == [], val1_prev
        assert len(val1_prev["sources"]) == 5
        val1_save = _call_json(
            writer,
            "essay_draft_validate",
            {
                "essay_id": seq,
                "step": "save",
                "use_saved_draft": True,
                "previewFingerprint": val1_prev["previewFingerprint"],
            },
        )
        assert val1_save["ok"] is True and val1_save["stored"] is True, val1_save
        assert val1_save["recorded_pass"] is True, val1_save

        # 11. Stage 6: reviewer essay_review -> render_word(stage="6") -> essay_stage(stage="6").
        constitution = (
            "The essay argues that equitable municipal heat adaptation pairs tree canopy, "
            "reflective roofs, and permeable transit corridors with neighbourhood cooling "
            "centres and targeted ward funding across five Harvard-referenced sources."
        )
        rev6_prev = _call_json(
            reviewer,
            "essay_review",
            {
                "essay_id": seq,
                "stage": "6",
                "verdict": "PASS",
                "step": "preview",
                "constitution": constitution,
            },
        )
        assert rev6_prev["ok"] is True, rev6_prev
        rev6_save = _call_json(
            reviewer,
            "essay_review",
            {
                "essay_id": seq,
                "stage": "6",
                "verdict": "PASS",
                "step": "save",
                "constitution": constitution,
            },
        )
        assert rev6_save["ok"] is True, rev6_save

        word6_prev = _call_json(
            writer,
            "essay_draft_render_word",
            {"essay_id": seq, "stage": "6", "use_saved_draft": True, "step": "preview"},
        )
        assert word6_prev["ok"] is True, word6_prev
        word6_save = _call_json(
            writer,
            "essay_draft_render_word",
            {
                "essay_id": seq,
                "stage": "6",
                "use_saved_draft": True,
                "step": "save",
                "previewFingerprint": word6_prev["previewFingerprint"],
            },
        )
        assert word6_save["ok"] is True and word6_save["wrote"] is True, word6_save

        _stage_preview_and_save(
            writer,
            seq,
            "6",
            "Independent first-draft review passed and first-draft Word file was written.",
        )

        # 12. Stage 7 ask -> Stage 7 edit with webCheck -> confirm save.
        stage7_ask = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq,
                "stage": "7",
                "step": "preview",
                "look": "Ready for student feedback questions on the first draft.",
            },
        )
        assert stage7_ask["ok"] is True, stage7_ask
        assert stage7_ask["questions"], stage7_ask

        stage7_edit_sentence = (
            "Publishing annual ward heat budgets helps residents verify that cooling upgrades "
            "reach high-risk streets first [@S5]."
        )
        stage7_edit_prev = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq,
                "stage": "7",
                "step": "preview",
                "look": "Added one accountability sentence on annual ward heat budgets.",
                "answers": "Add a clear sentence on how residents track ward cooling budgets.",
                "edited": stage7_edit_sentence,
                "webCheck": {"currency": True, "tone": True, "clarity": True},
            },
        )
        assert stage7_edit_prev["ok"] is True, stage7_edit_prev
        assert stage7_edit_prev["stored"] is False, stage7_edit_prev
        stage7_edit_save = _call_json(
            writer,
            "essay_stage",
            {
                "essay_id": seq,
                "stage": "7",
                "step": "save",
                "cardAction": stage7_edit_prev["cardAction"],
                "previewFingerprint": stage7_edit_prev["previewFingerprint"],
            },
        )
        assert stage7_edit_save["ok"] is True and stage7_edit_save["stored"] is True, (
            stage7_edit_save
        )
        assert stage7_edit_save["current"] == "8", stage7_edit_save

        # 13. Stage 8 (preview -> save, verifying student_outline + voice_profile + voice ceiling).
        stage8_prev, stage8_save = _stage_preview_and_save(
            writer,
            seq,
            "8",
            "Applied minimal targeted polish while keeping the student's plain voice intact.",
        )
        assert stage8_prev["student_outline"]["headings"] == list(student_sections)
        assert stage8_prev["voice_profile"]["mode"] == "sample"
        assert "=== STUDENT VOICE CEILING ===" in str(stage8_prev["rules"])
        assert stage8_save["current"] == "9", stage8_save

        # 14. Re-validate edited draft (still omitting draft['sources']) -> render_word(stage="7").
        draft_v2 = _build_draft_payload(
            seq,
            student_sections,
            stage7_edit_sentence=stage7_edit_sentence,
        )
        assert "sources" not in draft_v2
        val2_prev = _call_json(
            writer,
            "essay_draft_validate",
            {"essay_id": seq, "draft": draft_v2, "step": "preview"},
        )
        assert val2_prev["ok"] is True and val2_prev["passed"] is True, val2_prev
        val2_save = _call_json(
            writer,
            "essay_draft_validate",
            {
                "essay_id": seq,
                "step": "save",
                "use_saved_draft": True,
                "previewFingerprint": val2_prev["previewFingerprint"],
            },
        )
        assert val2_save["ok"] is True and val2_save["recorded_pass"] is True, val2_save

        word7_prev = _call_json(
            writer,
            "essay_draft_render_word",
            {"essay_id": seq, "stage": "7", "use_saved_draft": True, "step": "preview"},
        )
        assert word7_prev["ok"] is True, word7_prev
        word7_save = _call_json(
            writer,
            "essay_draft_render_word",
            {
                "essay_id": seq,
                "stage": "7",
                "use_saved_draft": True,
                "step": "save",
                "previewFingerprint": word7_prev["previewFingerprint"],
            },
        )
        assert word7_save["ok"] is True and word7_save["wrote"] is True, word7_save

        # 15. Stage 9 reviewer PASS -> Stage 9 save -> Stage 10 save (closed=True).
        rev9_prev = _call_json(
            reviewer,
            "essay_review",
            {
                "essay_id": seq,
                "stage": "9",
                "verdict": "PASS",
                "step": "preview",
                "constitution": constitution,
            },
        )
        assert rev9_prev["ok"] is True, rev9_prev
        assert rev9_prev.get("refused") is None, rev9_prev
        rev9_save = _call_json(
            reviewer,
            "essay_review",
            {
                "essay_id": seq,
                "stage": "9",
                "verdict": "PASS",
                "step": "save",
                "constitution": constitution,
            },
        )
        assert rev9_save["ok"] is True, rev9_save

        _stage_preview_and_save(
            writer,
            seq,
            "9",
            "Final independent review passed with clean Harvard citations and title page.",
        )
        _stage10_prev, stage10_save = _stage_preview_and_save(
            writer,
            seq,
            "10",
            "Final Word document verified and closed for submission.",
        )
        assert stage10_save["closed"] is True, stage10_save

        # 16. Verify final output/MOD1011AA-1.docx.
        final_docx = work_dir(seq) / "output" / f"{seq}.docx"
        assert final_docx.is_file()
        with zipfile.ZipFile(final_docx) as zf:
            names = zf.namelist()
            assert not any("stylesWithEffects" in name for name in names)
            doc_xml = zf.read("word/document.xml").decode("utf-8")

        ooxml_result = OpenXmlValidator().validate(str(final_docx))
        assert ooxml_result.is_valid, [str(err) for err in ooxml_result.errors]

        final_doc = Document(str(final_docx))
        paragraphs = [p.text.strip() for p in final_doc.paragraphs if p.text.strip()]
        full_text = "\n".join(paragraphs)
        assert _MODULE_TITLE in full_text
        assert "Dense cities face growing summer heat waves" in full_text
        assert "Publishing annual ward heat budgets helps residents verify" in full_text
        assert "[@S" not in full_text
        assert "[@S" not in doc_xml

        citation_fields = [
            el.text
            for el in final_doc.element.body.iter(qn("w:instrText"))
            if el.text and "CITATION" in el.text.upper()
        ]
        assert len(citation_fields) >= 5, citation_fields

        ref_heading_idx = next(
            idx for idx, text in enumerate(paragraphs) if text.casefold() == "references"
        )
        ref_entries = paragraphs[ref_heading_idx + 1 :]
        assert len(ref_entries) >= 5, ref_entries
        for surname in ("Smith", "Jones", "Patel", "Chen", "Garcia"):
            assert any(surname in entry for entry in ref_entries), (surname, ref_entries)

        # 17. Clear voice profile and verify configured == False.
        vp_clear_prev = _call_json(
            writer,
            "essay_voice_profile",
            {"action": "clear", "step": "preview"},
        )
        assert vp_clear_prev["ok"] is True and vp_clear_prev["wrote"] is False
        vp_clear_save = _call_json(
            writer,
            "essay_voice_profile",
            {
                "action": "clear",
                "step": "save",
                "previewFingerprint": vp_clear_prev["previewFingerprint"],
            },
        )
        assert vp_clear_save["ok"] is True and vp_clear_save["cleared"] is True

        vp_after = _call_json(writer, "essay_voice_profile", {"action": "read"})
        assert vp_after["ok"] is True
        assert vp_after["configured"] is False
    finally:
        reset_status()


@pytest.mark.contract
def test_mcp_object_parameters_are_documented() -> None:
    """Guard MCP object parameter schemas: Stage 7 webCheck is documented and no new blind dicts sneak in."""
    writer_tools = _list_tools(build_server())
    reviewer_tools = _list_tools(build_review_server())
    all_tools = {**writer_tools, **reviewer_tools}

    stage_objects = _object_param_schemas(all_tools["essay_stage"].input_schema)
    assert "webCheck" in stage_objects
    webcheck_desc = str(stage_objects["webCheck"].get("description") or "")
    assert webcheck_desc, stage_objects["webCheck"]
    for key in ("currency", "tone", "clarity"):
        assert key in webcheck_desc.casefold(), webcheck_desc

    undocumented: set[tuple[str, str]] = set()
    for tool_name, tool in all_tools.items():
        for param_name, spec in _object_param_schemas(tool.input_schema).items():
            desc = spec.get("description")
            if not isinstance(desc, str) or not desc.strip():
                undocumented.add((tool_name, param_name))

    unexpected = undocumented - _LEGACY_UNDOCUMENTED_OBJECT_PARAMS
    assert not unexpected, (
        "New MCP object parameters must document their expected keys via Field(description=...): "
        f"{sorted(unexpected)}"
    )


def test_bibliography_sources_deduplicates_summary_and_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """bibliography_sources() merges summary and full without duplicates or state mutation."""
    summary_src_1 = {
        "id": "src-1",
        "locator": "uploads/MOD1011AA/smith-2020.md",
        "author": "Smith, J.",
        "title": "Urban tree canopy cooling",
        "url": "https://example.org/papers/src-1",
        "annotation": "Summary note for Smith.",
    }
    summary_only = {
        "id": "src-summary-only",
        "locator": "uploads/MOD1011AA/jones-2021.md",
        "author": "Jones, A.",
        "year": "2021",
        "title": "Reflective roof standards",
    }
    summary_locator_match = {
        "id": "src-loc-old",
        "locator": "./uploads/MOD1011AA/patel-2022.md",
        "author": "Patel, R.",
        "title": "Permeable corridors",
    }
    full_src_1 = {
        "id": " SRC-1 ",
        "locator": "uploads/MOD1011AA/smith-2020.md",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Urban tree canopy cooling in dense neighbourhoods",
        "doi": "10.5555/urban-climate-01",
        "url": "",
        "annotation": "Full critical note for Smith.",
    }
    full_locator_match = {
        "id": "src-loc-new",
        "locator": "uploads\\MOD1011AA\\PATEL-2022.md",
        "author": "Patel, R.",
        "year": "2022",
        "title": "Permeable transit corridors and surface heat retention",
        "doi": "10.5555/urban-climate-03",
    }
    full_only = {
        "id": "src-full-only",
        "locator": "uploads/MOD1011AA/chen-2023.md",
        "author": "Chen, L.",
        "year": "2023",
        "title": "Municipal heat action plans",
    }
    state = {
        "research": {
            "summary": {"sources": [summary_src_1, summary_only, summary_locator_match]},
            "full": {"sources": [full_locator_match, full_src_1, full_only]},
        }
    }
    snapshot = json.loads(json.dumps(state))
    monkeypatch.setattr("essay_writer.word.essay_draft.load_state", lambda _essay_id: state)

    result = bibliography_sources("MOD1011AA-1")

    assert [row["id"] for row in result] == [
        " SRC-1 ",
        "src-summary-only",
        "src-loc-new",
        "src-full-only",
    ]
    # Overlapping src-1 keeps first-seen slot, takes full's richer fields, and preserves summary url.
    assert result[0]["year"] == "2020"
    assert result[0]["doi"] == "10.5555/urban-climate-01"
    assert result[0]["title"] == "Urban tree canopy cooling in dense neighbourhoods"
    assert result[0]["annotation"] == "Full critical note for Smith."
    assert result[0]["url"] == "https://example.org/papers/src-1"

    # Disjoint summary-only and full-only sources are both retained.
    assert result[1]["author"] == "Jones, A."
    assert result[3]["author"] == "Chen, L."

    # Same locator with different id merges into original position without duplicating.
    assert result[2]["year"] == "2022"
    assert result[2]["doi"] == "10.5555/urban-climate-03"
    assert result[2]["title"] == "Permeable transit corridors and surface heat retention"

    # Stored dicts in state were not mutated.
    assert state == snapshot
