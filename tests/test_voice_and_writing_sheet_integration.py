"""End-to-end integration tests for voice-profile, writing-sheet, Stage 5-8 wiring, and prompts."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import open_sequence

from essay_writer.install.antigravity_plugin import render_plugin_rules
from essay_writer.install.mac_handoff import (
    KNOWN_MAC_DELIVERABLE_NAMES,
    MAC_HANDOFF_SECRET,
    sequence_mac_deliverables_dir,
)
from essay_writer.prompt_loader import raw as prompt_text
from essay_writer.prompt_loader import sections as prompt_sections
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
    # Initial read when unconfigured.
    initial = essay_voice_profile(action="read")
    assert initial["ok"] is True
    assert initial["configured"] is False
    assert initial["profile"] is None
    assert initial["presets"] == ["esl_plain", "standard"]

    # Preset preview writes nothing.
    preview = essay_voice_profile(action="save", step="preview", mode="preset", preset="esl_plain")
    assert preview["ok"] is True
    assert preview["wrote"] is False
    assert preview["previewFingerprint"]
    assert not (workspace_root() / VOICE_PROFILE_NAME).exists()

    # Mismatched previewFingerprint refuses without writing.
    bad_fp = essay_voice_profile(
        action="save",
        step="save",
        mode="preset",
        preset="esl_plain",
        previewFingerprint="0" * 64,
    )
    assert bad_fp["ok"] is False
    assert bad_fp["refused"] == "preview"
    assert bad_fp["next"]
    assert not (workspace_root() / VOICE_PROFILE_NAME).exists()

    # Matching previewFingerprint saves atomically.
    saved = essay_voice_profile(
        action="save",
        step="save",
        mode="preset",
        preset="esl_plain",
        previewFingerprint=preview["previewFingerprint"],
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
    sample_preview = essay_voice_profile(
        action="save",
        step="preview",
        mode="sample",
        sample_paths=[str(sample_doc)],
    )
    assert sample_preview["ok"] is True
    assert sample_preview["wrote"] is False
    assert sample_preview["excerpt_count"] >= 1
    assert sample_preview["source_labels"] == ["past-essay.docx"]
    assert "student@example.com" not in " ".join(sample_preview["excerpts"])

    sample_saved = essay_voice_profile(
        action="save",
        step="save",
        mode="sample",
        sample_paths=[str(sample_doc)],
        previewFingerprint=sample_preview["previewFingerprint"],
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
    clear_preview = essay_voice_profile(action="clear", step="preview")
    assert clear_preview["ok"] is True
    assert clear_preview["exists"] is True
    assert clear_preview["wrote"] is False
    assert (workspace_root() / VOICE_PROFILE_NAME).is_file()

    clear_saved = essay_voice_profile(
        action="clear",
        step="save",
        previewFingerprint=clear_preview["previewFingerprint"],
    )
    assert clear_saved["ok"] is True
    assert clear_saved["cleared"] is True
    assert not (workspace_root() / VOICE_PROFILE_NAME).exists()
    assert load_voice_profile() is None


def test_writing_sheet_create_mac_mirror_edit_import_and_confinement(
    workspace: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """essay_writing_sheet creates, mirrors to Mac, imports edits, and enforces path confinement."""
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
    create_preview = essay_writing_sheet(
        essay_id=seq,
        action="create",
        step="preview",
        title="Urban Cooling Policy",
        sections=sections,
        word_target="750 words",
    )
    assert create_preview["ok"] is True
    assert create_preview["wrote"] is False
    assert create_preview["section_count"] == 3
    assert create_preview["headings"] == ["Introduction", "Policy impact", "Conclusion"]
    assert create_preview["voice_hint"]
    assert not (work_dir(seq) / WRITING_SHEET_NAME).exists()

    # Create save writes work_dir/writing-sheet.docx, attaches chat delivery, and mirrors to Mac.
    create_saved = essay_writing_sheet(
        essay_id=seq,
        action="create",
        step="save",
        title="Urban Cooling Policy",
        sections=sections,
        word_target="750 words",
        previewFingerprint=create_preview["previewFingerprint"],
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
    import_preview = essay_writing_sheet(essay_id=seq, action="import", step="preview")
    assert import_preview["ok"] is True
    assert import_preview["wrote"] is False
    assert import_preview["headings"] == ["Introduction", "Policy impact", "Conclusion"]
    assert import_preview["empty_sections"] == []
    assert import_preview["total_words"] > 20
    assert import_preview["untrusted"] is True
    assert import_preview["untrusted_notice"]
    outline_file = work_dir(seq) / "student-outline" / "writing-sheet-draft.md"
    assert not outline_file.exists()

    # Import save writes student-outline/writing-sheet-draft.md atomically.
    import_saved = essay_writing_sheet(
        essay_id=seq,
        action="import",
        step="save",
        previewFingerprint=import_preview["previewFingerprint"],
    )
    assert import_saved["ok"] is True
    assert import_saved["wrote"] is True
    assert import_saved["stored"] is True
    assert import_saved["untrusted"] is True
    assert import_saved["untrusted_notice"]
    assert outline_file.is_file()
    assert "Cities face rising summer heat" in outline_file.read_text(encoding="utf-8")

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


def test_prompts_carry_voice_ceiling_and_no_banned_tools() -> None:
    """Surviving prompts carry voice_ceiling, second-language review rules, and zero banned tools."""
    craft = prompt_sections("craft/voice.md")
    assert "voice_ceiling" in craft
    assert "everyday academic vocabulary" in craft["voice_ceiling"].casefold()

    review_rules = prompt_text("reviewer/review.md")
    assert "second-language" in review_rules.casefold()

    vnext_antigravity_rules = render_plugin_rules()
    assert 'essay_intake(action="voice_profile_save")' in vnext_antigravity_rules
    assert 'essay_draft(action="writing_sheet_create")' in vnext_antigravity_rules
    assert "Drop 1–2 past essays (.docx) to match my writing level" in vnext_antigravity_rules
    assert "Use Plain & Direct (ESL-friendly) preset" in vnext_antigravity_rules
    assert "Micro Writing Sheet in Word" in vnext_antigravity_rules
    assert "Microsoft Word Dictate" in vnext_antigravity_rules

    all_text = "\n".join(
        [
            craft["voice_ceiling"],
            review_rules,
            vnext_antigravity_rules,
            prompt_text("vnext/instructions.md"),
        ]
    ).casefold()
    for banned in BANNED_TOOLS:
        assert banned not in all_text, banned


def test_multi_sentence_seed_attribution_and_student_expanded_gate4_guards() -> None:
    """Multi-sentence seeds preserve verbatim prose, catch inflation, and audit student_expanded AI slop."""
    from essay_writer.domain.ir import ManuscriptIR, SectionIR, SentenceUnit, StudentSeedNote
    from essay_writer.domain.manuscript_codec import parse_section_markdown
    from essay_writer.domain.stylometry import (
        audit_student_voice_preservation,
        audit_stylometry,
        esl_plain_profile,
    )

    profile = esl_plain_profile()
    seed_para = (
        "Dedicated bus lanes help rural workers reach morning shifts on time. "
        "Simple flat fares encourage families to leave private cars at home. "
        "Clear timetables build steady daily trust across smaller outer towns."
    )
    seed = StudentSeedNote(
        note_id="sec-1.note-1",
        section_id="sec-1",
        kind="complete_sentence",
        raw_text=seed_para,
        citation_ids=(),
    )

    # Positive: 100% verbatim 3-sentence paragraph stays student_complete with 0 Gate 3 findings.
    verbatim_sec = parse_section_markdown("sec-1", "Bus Access", seed_para, seed_notes=(seed,))
    verbatim_units = [u for p in verbatim_sec.paragraphs for u in p]
    assert [u.origin for u in verbatim_units] == [
        "student_complete",
        "student_complete",
        "student_complete",
    ]
    verbatim_ms = ManuscriptIR(
        sequence_id="MOD3001-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Rural Transit",
        sections=(verbatim_sec,),
        seed_notes=(seed,),
    )
    assert audit_student_voice_preservation(verbatim_ms, profile) == []

    # Negative: heavily inflated rewrite of the same 3-sentence paragraph links and flags inflation.
    inflated_para = (
        "The institutionalization of dedicated bus lanes facilitates operationalization for rural workers on morning shifts. "
        "Administrative rationalization of flat fares drives behavioural modernization among families with private cars. "
        "Regulatory standardization of clear timetables accelerates organizational optimization across outer towns."
    )
    inflated_sec = parse_section_markdown("sec-1", "Bus Access", inflated_para, seed_notes=(seed,))
    inflated_units = [u for p in inflated_sec.paragraphs for u in p]
    assert any(u.source_note_text is not None for u in inflated_units)
    inflated_ms = ManuscriptIR(
        sequence_id="MOD3001-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Rural Transit",
        sections=(inflated_sec,),
        seed_notes=(seed,),
    )
    inflated_codes = {f.code for f in audit_student_voice_preservation(inflated_ms, profile)}
    assert "voice-register-inflation" in inflated_codes

    # Plain bullet expansion with ordinary 11-13 char words must NOT falsely trigger inflation;
    # genuine nominalised expansion MUST trigger.
    bullet_seed = StudentSeedNote(
        note_id="sec-2.note-1",
        section_id="sec-2",
        kind="bullet",
        raw_text="- college fees too high",
        citation_ids=(),
    )
    plain_exp_ms = ManuscriptIR(
        sequence_id="MOD3001-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Tuition Costs",
        sections=(
            SectionIR(
                section_id="sec-2",
                heading="Tuition",
                heading_locked_by_outline=False,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="sec-2.p1.s1",
                            text="Undergraduate tuition fees create financial difficulties for international students [@S1].",
                            origin="student_expanded",
                            source_note_id=bullet_seed.note_id,
                            source_note_text=bullet_seed.raw_text,
                        ),
                    ),
                ),
            ),
        ),
        seed_notes=(bullet_seed,),
    )
    assert not any(
        f.code == "voice-register-inflation"
        for f in audit_student_voice_preservation(plain_exp_ms, profile)
    )

    inflated_exp_ms = ManuscriptIR(
        sequence_id="MOD3001-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Tuition Costs",
        sections=(
            SectionIR(
                section_id="sec-2",
                heading="Tuition",
                heading_locked_by_outline=False,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="sec-2.p1.s1",
                            text=(
                                "The institutionalization of tuition commercialization exacerbates "
                                "socioeconomic marginalization and financial vulnerability [@S1]."
                            ),
                            origin="student_expanded",
                            source_note_id=bullet_seed.note_id,
                            source_note_text=bullet_seed.raw_text,
                        ),
                    ),
                ),
            ),
        ),
        seed_notes=(bullet_seed,),
    )
    assert any(
        f.code == "voice-register-inflation"
        for f in audit_student_voice_preservation(inflated_exp_ms, profile)
    )

    # Negative: student_expanded AI slop MUST still trigger all 4 assistant Gate 4 checks.
    ai_slop_seed = StudentSeedNote(
        note_id="sec-3.note-1",
        section_id="sec-3",
        kind="bullet",
        raw_text="- carbon tax rural commuters",
        citation_ids=(),
    )
    ai_slop_body = (
        "This section will discuss how carbon tax rules affect rural commuters due to the fact that "
        "councils acted in order to cut emissions in terms of road use with regard to daily trips "
        "while ignoring how distant towns lack viable public rail or evening bus services across "
        "every single surrounding county during winter months. "
        "Rural commuters were penalized by fuel taxes across remote counties. "
        "Higher fares were paid by shift workers every morning. "
        "Local bus routes were reduced by municipal budgets last autumn. "
        "Longer journeys were endured by rural families throughout winter."
    )
    slop_sec = parse_section_markdown("sec-3", "Analysis", ai_slop_body, seed_notes=(ai_slop_seed,))
    slop_units = tuple(
        SentenceUnit(
            sentence_id=u.sentence_id,
            text=u.text,
            origin="student_expanded",
            source_note_id=ai_slop_seed.note_id,
            source_note_text=ai_slop_seed.raw_text,
        )
        for p in slop_sec.paragraphs
        for u in p
    )
    slop_ms = ManuscriptIR(
        sequence_id="MOD3001-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Carbon Tax",
        sections=(
            SectionIR(
                section_id="sec-3",
                heading="Analysis",
                heading_locked_by_outline=False,
                paragraphs=(slop_units,),
            ),
        ),
        seed_notes=(ai_slop_seed,),
    )
    slop_codes = {f.code for f in audit_stylometry(slop_ms, profile)}
    assert {
        "stylometry-meta-signposting",
        "stylometry-wordy-constructions",
        "stylometry-long-wall-paragraph",
        "stylometry-passive-cluster",
    } <= slop_codes
