"""End-to-end integration tests for voice-profile, writing-sheet, Stage 5-8 wiring, and prompts."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import open_sequence

from essay_writer.brief.outline_primary import outline_primary, read_outline
from essay_writer.install.antigravity_plugin import render_plugin_rules
from essay_writer.install.first_run_mac import (
    KNOWN_MAC_DELIVERABLE_NAMES,
    MAC_HANDOFF_SECRET,
    sequence_mac_deliverables_dir,
)
from essay_writer.prompt_content import CRAFT_SECTIONS
from essay_writer.prompt_loader import sections as prompt_sections
from essay_writer.server import HANDLERS, call_local
from essay_writer.stages.stage_llm import stage_settings
from essay_writer.stages.stage_run import essay_stage
from essay_writer.tools import DOORS
from essay_writer.word.writing_sheet import (
    DRAFT_PLACEHOLDER,
    WRITING_SHEET_NAME,
    essay_writing_sheet,
)
from essay_writer.workspace.durable import repo_root
from essay_writer.workspace.paths import uploads_dir, work_dir, workspace_root
from essay_writer.workspace.state import load_state
from essay_writer.workspace.voice_profile import (
    VOICE_PROFILE_NAME,
    essay_voice_profile,
    load_voice_profile,
)

BANNED_TOOLS = (
    "humanizer",
    "gptzero",
    "turnitin",
    "grammarly",
    "pangram",
)


def _sample_sections() -> list[dict[str, Any]]:
    return [
        {
            "heading": "Introduction",
            "word_target": 200,
            "bullets": ["Introduce the policy problem and state the thesis."],
            "sources": ["@S1"],
        },
        {
            "heading": "Policy impact",
            "word_target": 400,
            "bullets": ["Compare measured benefits against implementation limits."],
            "facts": ["Peak cooling load fell by 18% in retrofitted buildings (@S2)."],
            "sources": ["@S1", "@S2"],
        },
        {
            "heading": "Conclusion",
            "word_target": 150,
            "bullets": ["Summarise the balanced judgement."],
            "sources": ["@S2"],
        },
    ]


def _make_sample_docx(path: Path) -> Path:
    doc = Document()
    doc.add_heading("Past Essay on Urban Transport", level=1)
    doc.add_paragraph("Student Name: Alex Student")
    doc.add_paragraph("Email: student@example.com")
    doc.add_paragraph(
        "Public buses reduce traffic delays when cities give them dedicated lanes during rush hour. "
        "However, commuters only switch from cars when service frequency stays reliable every morning. "
        "Because ticket prices also shape daily choices, local councils need simple fare caps."
    )
    doc.add_paragraph(
        "Evidence from two regional networks shows that clear timetables matter more than new apps. "
        "Therefore, steady funding for drivers and maintenance produces better results than short pilot schemes."
    )
    doc.save(path)
    return path


def _fill_writing_sheet_docx(path: Path, drafts: dict[str, list[str]]) -> None:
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


def test_voice_profile_tool_lifecycle_fingerprint_and_joint_state(
    workspace: Path,
    tmp_path: Path,
) -> None:
    """essay_voice_profile supports read, preview+save preset/sample, clear, and survives joint state."""
    assert "essay_voice_profile" in HANDLERS
    assert any(door["tool"] == "essay_voice_profile" for door in DOORS)

    # Initial read when unconfigured.
    initial = call_local("essay_voice_profile", {"action": "read"})
    assert initial["ok"] is True
    assert initial["configured"] is False
    assert initial["profile"] is None
    assert initial["presets"] == ["esl_plain", "standard"]

    # Preset preview writes nothing.
    preview = call_local(
        "essay_voice_profile",
        {"action": "save", "step": "preview", "mode": "preset", "preset": "esl_plain"},
    )
    assert preview["ok"] is True
    assert preview["wrote"] is False
    assert preview["previewFingerprint"]
    assert not (workspace_root() / VOICE_PROFILE_NAME).exists()

    # Mismatched previewFingerprint refuses without writing.
    bad_fp = call_local(
        "essay_voice_profile",
        {
            "action": "save",
            "step": "save",
            "mode": "preset",
            "preset": "esl_plain",
            "previewFingerprint": "0" * 64,
        },
    )
    assert bad_fp["ok"] is False
    assert bad_fp["refused"] == "preview"
    assert bad_fp["next"]
    assert not (workspace_root() / VOICE_PROFILE_NAME).exists()

    # Matching previewFingerprint saves atomically.
    saved = call_local(
        "essay_voice_profile",
        {
            "action": "save",
            "step": "save",
            "mode": "preset",
            "preset": "esl_plain",
            "previewFingerprint": preview["previewFingerprint"],
        },
    )
    assert saved["ok"] is True
    assert saved["wrote"] is True
    assert saved["stored"] is True
    assert (workspace_root() / VOICE_PROFILE_NAME).is_file()

    # Joint-state survival alongside setup.json and sequence state.json.
    seq = open_sequence()
    setup_file = workspace_root() / "setup.json"
    setup_file.write_text(json.dumps({"app": str(workspace_root())}) + "\n", encoding="utf-8")
    assert load_state(seq)["essay_id"] == seq

    # Sample .docx preview + save.
    sample_doc = _make_sample_docx(tmp_path / "past-essay.docx")
    sample_preview = call_local(
        "essay_voice_profile",
        {
            "action": "save",
            "step": "preview",
            "mode": "sample",
            "sample_paths": [str(sample_doc)],
        },
    )
    assert sample_preview["ok"] is True
    assert sample_preview["wrote"] is False
    assert sample_preview["excerpt_count"] >= 1
    assert sample_preview["source_labels"] == ["past-essay.docx"]
    assert "student@example.com" not in " ".join(sample_preview["excerpts"])

    sample_saved = call_local(
        "essay_voice_profile",
        {
            "action": "save",
            "step": "save",
            "mode": "sample",
            "sample_paths": [str(sample_doc)],
            "previewFingerprint": sample_preview["previewFingerprint"],
        },
    )
    assert sample_saved["ok"] is True
    assert sample_saved["wrote"] is True
    loaded = load_voice_profile()
    assert loaded is not None
    assert loaded["mode"] == "sample"
    assert loaded["source_labels"] == ["past-essay.docx"]
    # setup.json and sequence state.json remain intact.
    assert json.loads(setup_file.read_text(encoding="utf-8"))["app"] == str(workspace_root())
    assert load_state(seq)["essay_id"] == seq

    # Symlink and repo-path sample_paths refuse cleanly.
    link_doc = tmp_path / "link-sample.docx"
    link_doc.symlink_to(sample_doc)
    refused_link = essay_voice_profile(
        action="save", step="preview", mode="sample", sample_paths=[str(link_doc)]
    )
    assert refused_link["ok"] is False
    assert refused_link["next"]

    refused_repo = essay_voice_profile(
        action="save",
        step="preview",
        mode="sample",
        sample_paths=[str(repo_root() / "README.md")],
    )
    assert refused_repo["ok"] is False
    assert refused_repo["next"]

    # Clear preview leaves file intact; clear save deletes it.
    clear_preview = call_local("essay_voice_profile", {"action": "clear", "step": "preview"})
    assert clear_preview["ok"] is True
    assert clear_preview["exists"] is True
    assert clear_preview["wrote"] is False
    assert (workspace_root() / VOICE_PROFILE_NAME).is_file()

    clear_saved = call_local(
        "essay_voice_profile",
        {
            "action": "clear",
            "step": "save",
            "previewFingerprint": clear_preview["previewFingerprint"],
        },
    )
    assert clear_saved["ok"] is True
    assert clear_saved["cleared"] is True
    assert not (workspace_root() / VOICE_PROFILE_NAME).exists()
    assert load_voice_profile() is None


def test_writing_sheet_create_mac_mirror_edit_import_and_outline_lock(
    workspace: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """essay_writing_sheet creates, mirrors to Mac, imports edits, and locks outline through Stage 8."""
    assert "essay_writing_sheet" in HANDLERS
    assert any(door["tool"] == "essay_writing_sheet" for door in DOORS)
    assert WRITING_SHEET_NAME in KNOWN_MAC_DELIVERABLE_NAMES

    mac_dir = tmp_path / "MacDeliverables"
    mac_dir.mkdir()
    monkeypatch.setenv(MAC_HANDOFF_SECRET, str(mac_dir))

    # Save a voice profile so create defaults voice_hint from it when omitted.
    vp_prev = essay_voice_profile(action="save", step="preview", mode="preset", preset="esl_plain")
    essay_voice_profile(
        action="save",
        step="save",
        mode="preset",
        preset="esl_plain",
        previewFingerprint=vp_prev["previewFingerprint"],
    )

    seq = open_sequence()
    sections = _sample_sections()

    # Create preview validates inputs without writing.
    create_preview = call_local(
        "essay_writing_sheet",
        {
            "essay_id": seq,
            "action": "create",
            "step": "preview",
            "title": "Urban Cooling Policy",
            "sections": sections,
            "word_target": "750 words",
        },
    )
    assert create_preview["ok"] is True
    assert create_preview["wrote"] is False
    assert create_preview["section_count"] == 3
    assert create_preview["headings"] == ["Introduction", "Policy impact", "Conclusion"]
    assert create_preview["voice_hint"]
    assert not (work_dir(seq) / WRITING_SHEET_NAME).exists()

    # Create save writes work_dir/writing-sheet.docx, attaches chat delivery, and mirrors to Mac.
    create_saved = call_local(
        "essay_writing_sheet",
        {
            "essay_id": seq,
            "action": "create",
            "step": "save",
            "title": "Urban Cooling Policy",
            "sections": sections,
            "word_target": "750 words",
            "previewFingerprint": create_preview["previewFingerprint"],
        },
    )
    assert create_saved["ok"] is True
    assert create_saved["wrote"] is True
    assert create_saved["stored"] is True
    work_sheet = work_dir(seq) / WRITING_SHEET_NAME
    assert work_sheet.is_file()
    assert create_saved["chat_docx"]["name"] == WRITING_SHEET_NAME
    assert create_saved["delivery"]["word"]["docx_base64"]

    seq_mac = sequence_mac_deliverables_dir(seq)
    assert seq_mac is not None
    mac_sheet = seq_mac / WRITING_SHEET_NAME
    assert mac_sheet.is_file()
    assert create_saved["mac_copy"]["copied"] is True

    # Student edits the Mac copy in Word (making it newer than work_dir copy).
    student_drafts = {
        "Introduction": ["Cities face rising summer heat because dark roofs trap daytime energy."],
        "Policy impact": [
            "Cool roof grants cut summer cooling demand while street trees shade sidewalks.",
            "Both measures work better when councils keep maintenance funds in place.",
        ],
        "Conclusion": [
            "Combining roof standards with tree care gives cities steady cooling gains."
        ],
    }
    _fill_writing_sheet_docx(mac_sheet, student_drafts)
    newer = work_sheet.stat().st_mtime + 10.0
    os.utime(mac_sheet, (newer, newer))

    # Import preview prefers newer Mac copy and writes nothing yet.
    import_preview = call_local(
        "essay_writing_sheet",
        {"essay_id": seq, "action": "import", "step": "preview"},
    )
    assert import_preview["ok"] is True
    assert import_preview["wrote"] is False
    assert import_preview["headings"] == ["Introduction", "Policy impact", "Conclusion"]
    assert import_preview["empty_sections"] == []
    assert import_preview["total_words"] > 20
    outline_file = work_dir(seq) / "student-outline" / "writing-sheet-draft.md"
    assert not outline_file.exists()

    # Import save writes student-outline/writing-sheet-draft.md atomically.
    import_saved = call_local(
        "essay_writing_sheet",
        {
            "essay_id": seq,
            "action": "import",
            "step": "save",
            "previewFingerprint": import_preview["previewFingerprint"],
        },
    )
    assert import_saved["ok"] is True
    assert import_saved["wrote"] is True
    assert import_saved["stored"] is True
    assert outline_file.is_file()

    # outline_primary locks headings and student prose automatically.
    assert outline_primary(seq) is True
    parsed_outline = read_outline(seq)
    assert parsed_outline is not None
    assert parsed_outline["headings"] == ["Introduction", "Policy impact", "Conclusion"]
    assert "Cities face rising summer heat" in parsed_outline["prose"]

    # Out-of-scope source_path refuses cleanly.
    outside_doc = tmp_path / "outside.docx"
    outside_doc.write_bytes(work_sheet.read_bytes())
    refused_outside = essay_writing_sheet(
        essay_id=seq,
        action="import",
        step="preview",
        source_path=str(outside_doc),
    )
    assert refused_outside["ok"] is False
    assert refused_outside["next"]

    # Upload-confined source_path is accepted.
    up_dir = uploads_dir(seq)
    up_dir.mkdir(parents=True, exist_ok=True)
    up_sheet = up_dir / "student-returned.docx"
    up_sheet.write_bytes(mac_sheet.read_bytes())
    up_preview = essay_writing_sheet(
        essay_id=seq,
        action="import",
        step="preview",
        source_path=str(up_sheet),
    )
    assert up_preview["ok"] is True
    assert up_preview["total_words"] == import_preview["total_words"]


def test_runtime_stage_attaches_voice_profile_and_outline_through_stage8(
    workspace: Path,
) -> None:
    """Runtime essay_stage attaches voice_profile + ceiling rules and student_outline on Stages 5-8."""
    seq = open_sequence()
    outline_dir = work_dir(seq) / "student-outline"
    outline_dir.mkdir(parents=True, exist_ok=True)
    (outline_dir / "writing-sheet-draft.md").write_text(
        "## Introduction\n\nStudent opening sentence stays intact.\n\n## Conclusion\n\nFinal point.\n",
        encoding="utf-8",
    )

    # Save ESL plain voice profile.
    prev = essay_voice_profile(action="save", step="preview", mode="preset", preset="esl_plain")
    essay_voice_profile(
        action="save",
        step="save",
        mode="preset",
        preset="esl_plain",
        previewFingerprint=prev["previewFingerprint"],
    )

    # Static stage_settings() remains pure with zero disk reads.
    static_5 = stage_settings("5")["rules"]
    static_8 = stage_settings("8")["rules"]
    assert "=== STUDENT VOICE CEILING ===" not in static_5
    assert "=== STUDENT VOICE CEILING ===" not in static_8

    # Advance pointer directly to stage 7 and 8 to verify _attach_stage_reports runtime wiring.
    from essay_writer.stages.stage_context import StageArgs
    from essay_writer.stages.stage_run import _attach_stage_reports

    for stage in ("5", "6", "7", "8"):
        body: dict[str, Any] = {"rules": stage_settings(stage)["rules"]}
        _attach_stage_reports(
            StageArgs(essay_id=seq, stage=stage, step="preview"),
            body,
            stage5_gate=None,
        )
        assert body["student_outline"]["headings"] == ["Introduction", "Conclusion"], stage
        assert "voice_profile" in body, stage
        assert body["voice_profile"]["mode"] == "preset"
        assert body["voice_profile"]["preset"] == "esl_plain"
        assert "=== STUDENT VOICE CEILING ===" in body["rules"]
        assert "Plain & direct (ESL-friendly)" in body["rules"]

    # Stage 3 keeps outline but does not inject the Stage 5-8 voice ceiling block.
    body_3: dict[str, Any] = {"rules": stage_settings("3")["rules"]}
    _attach_stage_reports(
        StageArgs(essay_id=seq, stage="3", step="preview"),
        body_3,
        stage5_gate=None,
    )
    assert body_3["student_outline"]["headings"] == ["Introduction", "Conclusion"]
    assert "voice_profile" not in body_3
    assert "=== STUDENT VOICE CEILING ===" not in body_3["rules"]

    # Real essay_stage preview call on Stage 8 when pointer is at Stage 8.
    pointer_path = work_dir(seq) / "tracking" / "stage.json"
    pointer_path.parent.mkdir(parents=True, exist_ok=True)
    pointer_path.write_text(
        json.dumps(
            {
                "current": "8",
                "saved": [
                    "1",
                    "2",
                    "3",
                    "annotated-bibliography",
                    "critical-review",
                    "5",
                    "6",
                    "7",
                ],
                "files": {},
            }
        ),
        encoding="utf-8",
    )
    stage8_reply = essay_stage(
        seq,
        "8",
        step="preview",
        look="Tightened transitions while keeping the student's plain voice.",
    )
    assert stage8_reply["ok"] is True
    assert stage8_reply["student_outline"]["headings"] == ["Introduction", "Conclusion"]
    assert stage8_reply["voice_profile"]["preset"] == "esl_plain"
    assert "=== STUDENT VOICE CEILING ===" in stage8_reply["rules"]
    assert stage8_reply["student_outline"]["untrusted"] is True
    assert stage8_reply["student_outline"]["untrusted_notice"]


def test_sample_voice_excerpts_stay_out_of_rules_and_stage_launch_carries_ceiling(
    workspace: Path,
) -> None:
    """Untrusted style excerpts live in voice_profile_samples (never in rules), and stage_launch carries ceiling."""
    from essay_writer.stages.stage_context import StageArgs
    from essay_writer.stages.stage_launch import stage_launch
    from essay_writer.stages.stage_llm import UNTRUSTED_FENCE
    from essay_writer.stages.stage_run import _attach_stage_reports

    seq = open_sequence()
    outline_dir = work_dir(seq) / "student-outline"
    outline_dir.mkdir(parents=True, exist_ok=True)
    (outline_dir / "writing-sheet-draft.md").write_text(
        "## Introduction\n\nStudent prose stays locked.\n", encoding="utf-8"
    )

    sample_phrase = (
        "Municipal buses cut traffic delays when councils protect dedicated morning bus lanes "
        "and keep ticket prices predictable for shift workers."
    )
    vp_prev = essay_voice_profile(
        action="save", step="preview", mode="sample", sample_text=sample_phrase
    )
    assert vp_prev["ok"] is True
    vp_save = essay_voice_profile(
        action="save",
        step="save",
        mode="sample",
        sample_text=sample_phrase,
        previewFingerprint=vp_prev["previewFingerprint"],
    )
    assert vp_save["ok"] is True

    body: dict[str, Any] = {"rules": stage_settings("5")["rules"]}
    _attach_stage_reports(
        StageArgs(essay_id=seq, stage="5", step="preview"),
        body,
        stage5_gate=None,
    )
    assert "=== STUDENT VOICE CEILING ===" in body["rules"]
    assert sample_phrase not in body["rules"]
    assert "voice_profile_samples" in body
    samples_obj = body["voice_profile_samples"]
    assert samples_obj["untrusted"] is True
    assert samples_obj["untrusted_notice"] == UNTRUSTED_FENCE
    assert any("Municipal buses cut traffic delays" in item for item in samples_obj["excerpts"])
    assert body["student_outline"]["untrusted"] is True
    assert body["student_outline"]["untrusted_notice"] == UNTRUSTED_FENCE

    # stage_launch passes the structured ceiling block (never untrusted excerpts) into --rules.
    launched = stage_launch("5", essay_id=seq)
    rules_arg = launched["command"][6]
    assert "=== STUDENT VOICE CEILING ===" in rules_arg
    assert sample_phrase not in rules_arg

    # Writing-sheet import replies carry untrusted + untrusted_notice.
    sections = _sample_sections()[:1]
    ws_prev = essay_writing_sheet(
        essay_id=seq, action="create", step="preview", title="Test Sheet", sections=sections
    )
    ws_save = essay_writing_sheet(
        essay_id=seq,
        action="create",
        step="save",
        title="Test Sheet",
        sections=sections,
        previewFingerprint=ws_prev["previewFingerprint"],
    )
    assert ws_save["ok"] is True
    _fill_writing_sheet_docx(
        work_dir(seq) / WRITING_SHEET_NAME,
        {"Introduction": ["Cities cool streets effectively with shaded walkways."]},
    )
    imp_prev = essay_writing_sheet(essay_id=seq, action="import", step="preview")
    assert imp_prev["ok"] is True
    assert imp_prev["untrusted"] is True
    assert imp_prev["untrusted_notice"] == UNTRUSTED_FENCE
    imp_save = essay_writing_sheet(
        essay_id=seq,
        action="import",
        step="save",
        previewFingerprint=imp_prev["previewFingerprint"],
    )
    assert imp_save["ok"] is True
    assert imp_save["untrusted"] is True
    assert imp_save["untrusted_notice"] == UNTRUSTED_FENCE


def test_prompts_carry_scannable_chat_voice_ceiling_minimal_edit_and_no_banned_tools() -> None:
    """Prompts cover scannable Stage 3 plan, Stage 5/8 voice_ceiling, minimal edits, and hygiene."""
    craft = prompt_sections("craft/voice.md")
    assert "voice_ceiling" in craft
    assert "voice_ceiling" in CRAFT_SECTIONS["5"]
    assert "voice_ceiling" in CRAFT_SECTIONS["8"]

    stage3_rules = stage_settings("3")["rules"]
    assert "scannable table or concise bullet points" in stage3_rules.casefold()

    stage5_rules = stage_settings("5")["rules"]
    assert craft["voice_ceiling"] in stage5_rules
    assert "vary naturally" in stage5_rules.casefold()

    stage8_rules = stage_settings("8")["rules"]
    assert craft["voice_ceiling"] in stage8_rules
    assert "minimal targeted fixes" in stage8_rules.casefold()
    assert "without upgrading vocabulary" in stage8_rules.casefold()

    review_rules = stage_settings("eqr")["rules"]
    assert "second-language" in review_rules.casefold()

    antigravity_rules = render_plugin_rules(vnext=False)
    assert "essay_voice_profile" in antigravity_rules
    assert "essay_writing_sheet" in antigravity_rules
    assert "Drop 1–2 past essays (.docx) to match my writing level" in antigravity_rules
    assert "Use Plain & Direct (ESL-friendly) preset" in antigravity_rules
    assert "Create a 1-page Writing Sheet in Word" in antigravity_rules
    assert "Microsoft Word Dictate" in antigravity_rules

    vnext_antigravity_rules = render_plugin_rules()
    assert 'essay_intake(action="voice_profile_save")' in vnext_antigravity_rules
    assert 'essay_draft(action="writing_sheet_create")' in vnext_antigravity_rules
    assert "Drop 1–2 past essays (.docx) to match my writing level" in vnext_antigravity_rules
    assert "Use Plain & Direct (ESL-friendly) preset" in vnext_antigravity_rules
    assert "Micro Writing Sheet in Word" in vnext_antigravity_rules
    assert "Microsoft Word Dictate" in vnext_antigravity_rules

    all_text = "\n".join(
        [
            stage3_rules,
            stage5_rules,
            stage8_rules,
            review_rules,
            antigravity_rules,
            vnext_antigravity_rules,
        ]
    ).casefold()
    for banned in BANNED_TOOLS:
        assert banned not in all_text, banned
