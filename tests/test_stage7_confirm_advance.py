"""Stage 7 confirm advances. Stable ids: AC1, AC2, AC3, AC4.

A room agent confirms with cardAction and cardDigest copied from the draft.
Stage 7 answers, including no changes, present that card. Confirm saves
stage 7 and moves to stage 8. A typed yes saves the waiting card.
"""

from pathlib import Path

from docx import Document
from helpers import (
    ESSAY,
    OTHER,
    TOPIC,
    card_digest_for,
    mark_stage7_edited,
    marker_pack,
    marker_source,
    open_sequence,
    picked,
    plant_gathered_source,
    plant_stage6_pass_record,
    write_upload,
)

from essay_writer.install.setup import SHELL_GROK_BUILD
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.research.research import essay_research_summary
from essay_writer.server import HANDLERS, INSTRUCTIONS
from essay_writer.shells import front_office, front_office_call
from essay_writer.stages.stage7 import NEED_EDIT
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import stage_settings, stage_tool_description
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import load_pointer
from essay_writer.stages.writing_basics import STAGE_ORDER
from essay_writer.tools import DOORS
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word
from essay_writer.workspace.paths import essay_dir, work_dir

ROOM_CONFIRM_PATH = prompt_text("chat/confirm.md", "room_confirm_path")
STAGE7_AFTER_ANSWERS = prompt_text("chat/confirm.md", "stage7_after_answers")

REPO = Path(__file__).resolve().parents[1]
LOOK = "Kept."
DRAFT_SENTENCE = "The firm cut emissions in 2024."


def _pointer_text(seq: str) -> str:
    return (work_dir(seq) / "tracking" / "stage.json").read_text(encoding="utf-8")


def _stage_note(seq: str, stage: str) -> str:
    return (work_dir(seq) / "tracking" / f"{stage}.md").read_text(encoding="utf-8")


def _write_docx(seq: str, text: str) -> None:
    path = work_dir(seq) / "output" / f"{seq}.docx"
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph(text)
    document.save(str(path))


def _through(seq: str, stop: str) -> None:
    for stage in STAGE_ORDER:
        if stage == stop:
            return
        draft = essay_stage(
            seq, stage, "preview", f"{LOOK} This sentence belongs to stage {stage}."
        )
        assert draft["ok"] is True, draft
        if stage == "annotated-bibliography":
            plant_gathered_source(seq)
        if stage == "5":
            assert draft["stored"] is True, draft
            continue
        if stage == "6":
            plant_stage6_pass_record(seq)
        saved = essay_stage(seq, stage, "save", LOOK, **picked(draft))
        assert saved["stored"] is True, saved


def _ask_stage7(seq: str) -> dict:
    _through(seq, "7")
    _write_docx(seq, DRAFT_SENTENCE)
    asked = essay_stage(seq, "7", "preview", LOOK)
    assert asked["ok"] is True, asked
    assert asked["questions"]
    assert "Please answer these questions" in asked["next"]
    assert "If the draft is fine as it is, say all fine or skip." in asked["next"]
    assert "all fine saves" not in asked["next"].casefold()
    return asked


def test_room_agent_confirms_with_draft_fields(workspace):
    """AC1: confirm copies cardAction and cardDigest from the draft. Nothing is invented."""
    seq = open_sequence()
    look = "The task is a short report."
    draft = front_office_call(
        "essay_stage",
        {"essay_id": seq, "stage": "1", "step": "preview", "look": look},
    )
    assert draft["ok"] is True, draft
    assert draft["stored"] is False
    assert draft["cardAction"] == "save"
    assert draft["previewFingerprint"] == draft["digest"]
    assert draft["card"]["cardAction"] == "save"
    assert draft["card"]["previewFingerprint"] == draft["digest"]
    assert draft["card"]["digest"] == draft["digest"]
    assert len(draft["previewFingerprint"]) == 64

    pressed = front_office_call(
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "1",
            "step": "save",
            "look": "Press Confirm for Stage N",
        },
    )
    assert pressed["ok"] is False
    assert pressed["refused"] == "confirm-card"
    assert pressed["stored"] is not True
    assert pressed.get("advanced") is not True
    assert pressed["cardAction"] == draft["cardAction"]
    assert pressed["previewFingerprint"] == draft["previewFingerprint"]
    assert pressed["card"]["previewFingerprint"] == draft["digest"]
    assert load_pointer(seq)["saved"] == []
    assert load_pointer(seq)["current"] == "1"

    invented = essay_stage(
        seq,
        "1",
        "save",
        cardAction="save",
        previewFingerprint="a" * 64,
    )
    assert invented["ok"] is False
    assert invented["stored"] is not True
    assert load_pointer(seq)["current"] == "1"

    saved = front_office_call(
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "1",
            "step": "save",
            "cardAction": pressed["cardAction"],
            "previewFingerprint": pressed["previewFingerprint"],
        },
    )
    assert saved["ok"] is True, saved
    assert saved["stored"] is True
    assert saved["current"] == "2"
    assert "1" in load_pointer(seq)["saved"]

    assert ROOM_CONFIRM_PATH in INSTRUCTIONS
    assert "Do not invent a fingerprint." in ROOM_CONFIRM_PATH
    assert STAGE7_AFTER_ANSWERS in INSTRUCTIONS
    assert ROOM_CONFIRM_PATH not in stage_tool_description()
    assert STAGE7_AFTER_ANSWERS not in stage_tool_description()
    door = next(item["description"] for item in DOORS if item["tool"] == "essay_stage")
    assert "previewFingerprint" in door
    assert "Do not invent a fingerprint." not in door
    sheet = (REPO / "docs" / "templates" / "bot.md").read_text(encoding="utf-8")
    assert "unable to tap the Confirm card" in sheet
    assert "Do not invent a fingerprint." in sheet
    assert "Press Confirm for Stage N" in sheet


def test_stage7_answers_present_confirm(workspace):
    """AC2: stage 7 answers, including no changes, present Confirm and a next ask."""
    seq = open_sequence()
    _ask_stage7(seq)
    held = essay_stage(
        seq,
        "7",
        "preview",
        LOOK,
        answers="Change the year.",
        webCheck={"currency": True, "tone": True},
    )
    assert held["ok"] is False, held
    assert held["stored"] is not True
    assert isinstance(held.get("next"), str) and held["next"].strip()
    assert "no changes" in held["next"].casefold()
    assert "Status: draft" in _stage_note(seq, "7")
    assert "Status: final" not in _stage_note(seq, "7")
    assert load_pointer(seq)["current"] == "7"
    assert "7" not in load_pointer(seq)["saved"]

    blocked_check = essay_stage(
        seq,
        "7",
        "preview",
        LOOK,
        answers="all fine / none",
        webCheck={"currency": False},
    )
    assert blocked_check["ok"] is False, blocked_check
    assert isinstance(blocked_check.get("next"), str) and blocked_check["next"].strip()
    assert blocked_check["stored"] is not True
    assert load_pointer(seq)["current"] == "7"

    answered = essay_stage(seq, "7", "preview", LOOK, answers="all fine / none")
    assert answered["ok"] is True, answered
    assert answered["stored"] is False
    assert answered["delta"] == []
    assert answered["card"]["kind"] == "confirm"
    assert answered["cardAction"] == "save"
    assert answered["previewFingerprint"] == answered["digest"]
    assert answered["next"].startswith("Open the Confirm card to save Ask for feedback")
    assert "Please answer these questions" not in answered["next"]
    assert "Status: draft" in _stage_note(seq, "7")
    assert load_pointer(seq)["current"] == "7"
    assert "7" not in load_pointer(seq)["saved"]
    assert NEED_EDIT not in answered["next"]

    pressed = essay_stage(seq, "7", "save", look="Press Confirm for Stage 7")
    assert pressed["ok"] is False
    assert pressed["stored"] is not True
    assert pressed["previewFingerprint"] == answered["previewFingerprint"]
    assert "Status: draft" in _stage_note(seq, "7")
    assert load_pointer(seq)["current"] == "7"

    other = open_sequence(OTHER)
    _ask_stage7(other)
    spoken = front_office_call(
        "essay_stage",
        {"essay_id": other, "stage": "7", "step": "preview", "look": "no changes"},
    )
    assert spoken["ok"] is True, spoken
    assert spoken["cardAction"] == "save"
    assert spoken["previewFingerprint"] == spoken["digest"]
    assert spoken["next"].startswith("Open the Confirm card to save Ask for feedback")
    assert spoken["stored"] is False
    assert "Status: draft" in _stage_note(other, "7")
    assert isinstance(spoken.get("next"), str) and spoken["next"].strip()


def test_ac3_typed_confirm_saves_the_waiting_card(workspace):
    """AC3: a typed Confirm, yes, or ok on a waiting card saves that stage."""
    for index, typed in enumerate(("Confirm", "yes", "ok", "Yes", "OK"), start=1):
        seq = open_sequence()
        # A later sequence copies the last save. The parent's look is guidance.
        look = f"The task is a short report, note {index}."
        draft = essay_stage(seq, "1", "preview", look)
        assert draft["ok"] is True, draft
        spoken = front_office_call(
            "essay_stage",
            {"essay_id": seq, "stage": "1", "step": "save", "look": typed},
        )
        assert spoken["ok"] is True, spoken
        assert spoken["stored"] is True
        assert spoken["current"] == "2"
        assert load_pointer(seq)["saved"] == ["1"]

    # A card field that is not the Confirm action still refuses.
    seq = open_sequence()
    look = "The task is a short report, and this note is its own."
    draft = essay_stage(seq, "1", "preview", look)
    refused = front_office_call(
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "1",
            "step": "save",
            "look": look,
            "cardAction": "yes",
            "previewFingerprint": draft["digest"],
        },
    )
    assert refused["ok"] is False
    assert refused["refused"] == "confirm-card"
    assert load_pointer(seq)["saved"] == []

    saved = essay_stage(seq, "1", "save", **picked(draft))
    assert saved["stored"] is True
    assert saved["current"] == "2"


def test_ac4_stage7_confirm_advances(workspace, monkeypatch):
    """AC4: stage 7 Confirm saves and moves to stage 8 on the shared door."""
    monkeypatch.setattr("essay_writer.install.setup.persisted_shell", lambda: SHELL_GROK_BUILD)
    seq = open_sequence()
    _ask_stage7(seq)
    answered = essay_stage(seq, "7", "preview", LOOK, answers="all fine / none")
    assert answered["ok"] is True, answered
    assert load_pointer(seq)["current"] == "7"
    assert "7" not in load_pointer(seq)["saved"]

    typed = essay_stage(
        seq,
        "7",
        "save",
        "yes",
        cardAction="yes",
        previewFingerprint=answered["previewFingerprint"],
    )
    assert typed["ok"] is False
    assert typed["refused"] == "confirm-card"
    assert typed["stored"] is not True
    assert load_pointer(seq)["current"] == "7"
    assert "Status: draft" in _stage_note(seq, "7")

    saved = essay_stage(
        seq,
        "7",
        "save",
        cardAction=answered["cardAction"],
        previewFingerprint=answered["previewFingerprint"],
    )
    assert saved["ok"] is True, saved
    assert saved["stored"] is True
    assert saved["advanced"] is True
    assert saved["current"] == "8"
    assert saved["current"] != "7"
    assert "7" in load_pointer(seq)["saved"]
    assert load_pointer(seq)["current"] == "8"
    assert "chain_armed" not in saved
    assert "chain_armed" not in load_pointer(seq)
    assert "chain_armed" not in _pointer_text(seq)
    assert saved["executed_runs"] == ["7"]
    assert saved["next_run"]["stage"] == "8"
    assert saved["next_run"]["run"] == "edit"
    assert saved["next_run"]["runs_in_this_step"] == 1
    assert "Status: final" in _stage_note(seq, "7")
    assert '"current": "8"' in _pointer_text(seq)
    assert saved["mid_office_launch"]["command"][0] == "grok"

    build_rules = stage_launch("7")["settings"]["rules"]
    assert build_rules == stage_settings("7")["rules"]
    assert "ask questions" in build_rules.casefold() or "asks questions" in build_rules
    build_source = Path(stage_launch.__code__.co_filename).read_text(encoding="utf-8")
    assert "def essay_stage" not in build_source
    assert "def confirm_card" not in build_source
    assert front_office()["handlers"]["essay_stage"] is HANDLERS["essay_stage"]

    assert STAGE7_AFTER_ANSWERS.split(".")[0] in INSTRUCTIONS


def test_stage7_word_render_enforces_stage6_eqr_and_gates(workspace: Path) -> None:
    report_brief = "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n"
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(report_brief, encoding="utf-8")
    write_upload(workspace)

    # 1. Missing Stage 6 EQR PASS refuses Stage 7 Word save.
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [marker_source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [marker_source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    body = marker_pack()
    assert essay_pack_validate(seq, body, "preview")["passed"] is True
    assert essay_pack_validate(seq, body, "save")["stored"] is True
    mark_stage7_edited(seq, stage6_pass=False)
    preview = essay_pack_render_word(seq, body, "preview", stage="7")
    assert preview["wrote"] is False
    refused_eqr = essay_pack_render_word(seq, body, "save", stage="7")
    assert refused_eqr["ok"] is False
    assert refused_eqr["wrote"] is False
    assert refused_eqr["refused"] == "eqr"
    assert not (work_dir(seq) / "output" / f"{seq}.docx").exists()

    # 2. With Stage 6 PASS recorded, unquoted gathered prose triggers plagiarism refusal on Stage 7.
    plant_stage6_pass_record(seq)
    copied_pack = marker_pack()
    copied_pack["sections"][0]["body"] = (
        "The Strait handles a large share of flows. Corridor delays remain [@S1]."
    )
    copied_render = essay_pack_render_word(seq, copied_pack, "preview", stage="7")
    assert copied_render["ok"] is False
    assert copied_render["wrote"] is False
    assert copied_render["refused"] == "unquoted-exact"

    # 3. Missing brief.md triggers mechanical Gate 1 refusal on Stage 7 save.
    (folder / "brief.md").unlink()
    no_brief_seq = open_sequence()
    essay_research_summary(no_brief_seq, TOPIC, "preview", [marker_source()])
    essay_research_summary(
        no_brief_seq,
        TOPIC,
        "save",
        [marker_source()],
        previewFingerprint=card_digest_for(no_brief_seq, "essay_research_summary"),
    )
    no_brief_pack = marker_pack()
    assert essay_pack_validate(no_brief_seq, no_brief_pack, "preview")["passed"] is True
    assert essay_pack_validate(no_brief_seq, no_brief_pack, "save")["stored"] is True
    mark_stage7_edited(no_brief_seq, stage6_pass=True)
    assert essay_pack_render_word(no_brief_seq, no_brief_pack, "preview", stage="7")["ok"] is True
    refused_gates = essay_pack_render_word(no_brief_seq, no_brief_pack, "save", stage="7")
    assert refused_gates["ok"] is False
    assert refused_gates["wrote"] is False
    assert refused_gates["refused"] == "gates"


_OLD_GENERIC_STAGE7_QUESTIONS = (
    "Does the structure still match the brief?",
    "Does the argument still answer the question?",
    "Which sentences are unclear?",
    "Which claims should be checked for currency?",
    "Which lines are too vague to defend from the sources?",
)


def test_stage7_questions_are_always_tailored_from_draft_or_host(workspace: Path) -> None:
    """Stage 7 never emits generic boilerplate and accepts host-supplied tailored questions."""
    from essay_writer.stages.stage7 import questions_for
    from essay_writer.workspace.state import load_state, save_state

    seq = open_sequence()
    _through(seq, "7")
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: report\nQuestion: How do maritime chokepoints constrain corridor reliability?\n",
        encoding="utf-8",
    )
    docx_path = work_dir(seq) / "output" / f"{seq}.docx"
    docx_path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading("Corridor Overview", level=1)
    doc.add_paragraph(
        "Shipping transit times rose by 18% in 2024 because vessels rerouted around the canal."
    )
    doc.add_heading("Supply Chain Impact", level=1)
    doc.add_paragraph(
        "Many regional distributors reported various delays across several ports during winter."
    )
    doc.save(str(docx_path))

    state = load_state(seq)
    state.setdefault("eqr", {})["6"] = {
        "verdict": "PASS",
        "seat": "reviewer",
        "findings": (
            "Overall judgement: PASS.\n"
            "Clarify whether the 18% transit rise applies only to container ships."
        ),
    }
    save_state(seq, state)

    derived = questions_for(seq)
    assert 2 <= len(derived) <= 4
    for generic in _OLD_GENERIC_STAGE7_QUESTIONS:
        assert generic not in derived
    joined = " ".join(derived)
    assert "Corridor Overview" in joined or "Supply Chain Impact" in joined
    assert "18%" in joined or "chokepoints" in joined.casefold()
    assert "container ships" in joined

    # Works from first-draft.md when no .docx exists.
    md_seq = open_sequence(OTHER)
    _through(md_seq, "7")
    (work_dir(md_seq) / "first-draft.md").write_text(
        "# Solar Grid Storage\n\nBattery costs fell 30% in 2023 across utility tenders.\n",
        encoding="utf-8",
    )
    md_questions = questions_for(md_seq)
    assert 2 <= len(md_questions) <= 4
    for generic in _OLD_GENERIC_STAGE7_QUESTIONS:
        assert generic not in md_questions
    md_joined = " ".join(md_questions)
    assert "Solar Grid Storage" in md_joined or "30%" in md_joined

    # Host can supply tailored questions on essay_stage(stage="7", step="preview").
    host_questions = [
        "Should the Corridor Overview section state your scope before the 18% transit figure?",
        "Do you want to name which regional distributors faced winter delays?",
    ]
    asked = essay_stage(seq, "7", "preview", LOOK, questions=host_questions)
    assert asked["ok"] is True, asked
    assert asked["questions"] == host_questions
    for item in host_questions:
        assert item in asked["next"]


def test_stage7_skip_means_no_change_and_opens_confirm(workspace: Path) -> None:
    """Saying skip / skip it / skip the questions keeps the draft and opens Confirm."""
    from essay_writer.stages.stage7 import answers_mean_no_change, answers_mean_skip

    for phrase in (
        "skip",
        "Skip.",
        "skip it",
        "skip the questions",
        "skip feedback",
        "skip for now",
    ):
        assert answers_mean_skip(phrase) is True
        assert answers_mean_no_change(phrase) is True

    for non_skip in (
        "skip the questions and rewrite the opening",
        "skip ahead",
        "skip section 2 and shorten the opening",
        "please do not skip the 2024 emissions claim",
    ):
        assert answers_mean_skip(non_skip) is False, non_skip
        assert answers_mean_no_change(non_skip) is False, non_skip

    seq = open_sequence()
    asked = _ask_stage7(seq)
    for phrase in ("skip", "skip it", "skip the questions"):
        opened = essay_stage(
            seq,
            "7",
            "save",
            phrase,
            cardAction=asked["cardAction"],
            previewFingerprint=asked["previewFingerprint"],
        )
        assert opened["ok"] is True, (phrase, opened)
        assert opened["stored"] is False
        assert opened["delta"] == []
        assert opened["edited"] == DRAFT_SENTENCE
        assert opened["card"]["kind"] == "confirm"
        assert opened["cardAction"] == "save"
        assert opened["previewFingerprint"] == opened["digest"]
        assert opened["next"].startswith("Open the Confirm card to save Ask for feedback")
        assert "Status: draft" in _stage_note(seq, "7")
        assert load_pointer(seq)["current"] == "7"
        assert "7" not in load_pointer(seq)["saved"]

    saved = essay_stage(seq, "7", "save", **picked(opened))
    assert saved["ok"] is True, saved
    assert saved["stored"] is True
    assert saved["current"] == "8"
    assert "7" in load_pointer(seq)["saved"]
    assert "Status: final" in _stage_note(seq, "7")


def test_stage7_draft_json_skips_references_cover_lines_and_keeps_mid_sentence_pass(
    workspace: Path,
) -> None:
    """draft.json skips References sections and cover metadata; mid-sentence 'pass' notes stay usable."""
    import json

    from essay_writer.stages.stage7 import questions_for
    from essay_writer.workspace.state import load_state, save_state

    seq = open_sequence(OTHER)
    draft_path = work_dir(seq) / "draft.json"
    draft_path.parent.mkdir(parents=True, exist_ok=True)
    draft_path.write_text(
        json.dumps(
            {
                "title": "Urban Flood Defences",
                "sections": [
                    {
                        "heading": "Introduction",
                        "paragraphs": [
                            "Date: 12 March 2024",
                            "Urban flood defenses cut peak runoff by 22% in 2023 across three catchments.",
                        ],
                    },
                    {
                        "heading": "References",
                        "body": "Smith, J. (2020) Corridor resilience in coastal logistics. Journal of Transport, 12(3), pp. 4-10.",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    state = load_state(seq)
    state.setdefault("eqr", {})["6"] = {
        "verdict": "PASS",
        "seat": "reviewer",
        "findings": (
            "Overall judgement: PASS.\n"
            "The evidence does not pass the brief's threshold for Section 2."
        ),
    }
    save_state(seq, state)

    derived = questions_for(seq)
    assert 2 <= len(derived) <= 4
    joined = " ".join(derived)
    assert "Introduction" in joined
    assert "22%" in joined
    assert "brief's threshold for Section 2" in joined
    assert "Journal of Transport" not in joined
    assert "Smith, J." not in joined
    assert "Date: 12 March 2024" not in joined


def test_stage7_skip_confirm_does_not_loop_and_natural_no_change_phrases(workspace: Path) -> None:
    """Confirming an already-opened no-change card saves even when skip/no-change text is echoed; natural phrases work."""
    from essay_writer.stages.stage7 import answers_mean_no_change, answers_mean_skip

    for phrase in (
        "No changes needed.",
        "no changes, thanks",
        "No changes required.",
        "Looks good",
        "leave it as is",
        "“skip”",
        "Skip please",
    ):
        assert answers_mean_no_change(phrase) is True, phrase

    for skip_phrase in ("“skip”", "Skip please", "skip it, thanks"):
        assert answers_mean_skip(skip_phrase) is True, skip_phrase

    for negative in (
        "no changes to intro, cut section 2",
        "skip section 2 and shorten opening",
        "looks good, please shorten paragraph 2",
        "leave it as is except the conclusion",
        "thanks",
        "please",
        "needed",
    ):
        assert answers_mean_no_change(negative) is False, negative
        assert answers_mean_skip(negative) is False, negative

    seq = open_sequence()
    asked = _ask_stage7(seq)

    # First call: student says "No changes needed." with copied questions card -> opens Confirm preview.
    opened = essay_stage(
        seq,
        "7",
        "save",
        "No changes needed.",
        cardAction=asked["cardAction"],
        previewFingerprint=asked["previewFingerprint"],
    )
    assert opened["ok"] is True, opened
    assert opened["stored"] is False
    assert opened["previewFingerprint"] != asked["previewFingerprint"]

    # Second call: Confirm submitted while echoing look="No changes needed." and answers="skip" -> saves & advances!
    saved = essay_stage(
        seq,
        "7",
        "save",
        "No changes needed.",
        answers="skip",
        cardAction=opened["cardAction"],
        previewFingerprint=opened["previewFingerprint"],
    )
    assert saved["ok"] is True, saved
    assert saved["stored"] is True
    assert saved["current"] == "8"
    assert "7" in load_pointer(seq)["saved"]


def test_stage7_docx_xpath_safe_revision_aware_symlink_md_and_diary_aim(workspace: Path) -> None:
    """stage7 reads .docx via safe style lookup + Track Changes, ignores symlinked first-draft.md, and uses diary Aim:."""
    from docx import Document
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls, qn

    from essay_writer.stages.stage7 import _brief_question, draft_text, questions_for
    from essay_writer.workspace.paths import essay_dir

    seq = open_sequence(OTHER)
    brief = essay_dir(seq) / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text(
        "Aim: Reflect on leadership challenges during the clinical placement.\n",
        encoding="utf-8",
    )
    assert "leadership challenges" in _brief_question(seq)

    # Craft a .docx with an XPath-breaking styleId and Track Changes.
    doc = Document()
    heading = doc.add_heading("Clinical Placement Reflection", level=1)
    p_pr = heading._p.get_or_add_pPr()
    p_style = p_pr.find(qn("w:pStyle"))
    if p_style is None:
        p_style = OxmlElement("w:pStyle")
        p_pr.insert(0, p_style)
    p_style.set(qn("w:val"), "Heading1' or '1'='1")

    para = doc.add_paragraph("Ward rounds ")
    para._p.append(
        parse_xml(
            f'<w:ins {nsdecls("w")} w:id="1" w:author="Student">'
            "<w:r><w:t>improved handover accuracy by 25% in 2024.</w:t></w:r></w:ins>"
        )
    )
    para._p.append(
        parse_xml(
            f'<w:del {nsdecls("w")} w:id="2" w:author="Student">'
            "<w:r><w:delText>DELETED_STAGE7_NOISE</w:delText></w:r></w:del>"
        )
    )
    out_docx = work_dir(seq) / "output" / f"{seq}.docx"
    out_docx.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_docx))

    text = draft_text(seq)
    assert "improved handover accuracy by 25% in 2024." in text
    assert "DELETED_STAGE7_NOISE" not in text

    derived = questions_for(seq)
    assert 2 <= len(derived) <= 4
    joined = " ".join(derived)
    assert "25%" in joined
    assert "leadership challenges" in joined
    assert "DELETED_STAGE7_NOISE" not in joined

    # Symlinked first-draft.md is ignored cleanly when no .docx exists.
    out_docx.unlink()
    secret = workspace / "secret.md"
    secret.write_text("Secret content must not be read via symlink.\n", encoding="utf-8")
    (work_dir(seq) / "first-draft.md").symlink_to(secret)
    assert draft_text(seq) == ""
