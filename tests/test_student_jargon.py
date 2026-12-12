"""Spoken refusal and say() literals stay free of builder jargon."""

import ast
import importlib
import io
import re
from pathlib import Path

import pytest
from docx import Document
from helpers import ESSAY, open_sequence, plant_saved_draft

from essay_writer import (
    prompt_loader,
    server,
    shells,
    student_voice,
    tools,
)
from essay_writer.brief import brief_contract, cover_spec
from essay_writer.brief.basics_opening import basics_pass_block
from essay_writer.citations import annotation_prose, harvard
from essay_writer.install import first_run_mac, setup
from essay_writer.specialists.grok_bot import confirm_card
from essay_writer.stages import (
    late_chain,
    stage_launch,
    stage_llm,
    stage_notes,
    stage_run,
    writing_basics,
)
from essay_writer.stages.next_step import confirm_line
from essay_writer.stages.stage_run import essay_stage
from essay_writer.student_voice import say
from essay_writer.word import draft_from_review, review, word
from essay_writer.workspace import confirm, paths, user_place

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "src" / "essay_writer"
JARGON = re.compile(
    r"\b(?:doors?|packs?|shelf|seats?|spine|canon|minted?|house|EQR)\b",
    re.IGNORECASE,
)
TOOL_NAME = re.compile(r"essay\.[a-z]|essay_(?!id\b|writer\b)[a-z]")
IDENTIFIER = re.compile(r"\b(?:install_grokbuild|pack_id|confirmPhase|cardDigest)\b")


def _callee(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _literal(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _spoken_literals(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _callee(node)
        pieces: list[ast.expr] = []
        if name == "refuse":
            pieces.extend(node.args[1:3])
            for keyword in node.keywords:
                if keyword.arg in {"reason", "next"}:
                    pieces.append(keyword.value)
        elif name == "say":
            pieces.extend(node.args[:1])
        else:
            continue
        for piece in pieces:
            text = _literal(piece)
            if text is not None:
                found.append((piece.lineno, text))
    return found


def test_spoken_literals_drop_builder_jargon() -> None:
    """A student hears the cleaned reason and next, not a door, pack, or tool name."""
    failures: list[str] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        if "__pycache__" in path.parts or path.name == "student_voice.py":
            continue
        relative = path.relative_to(REPO)
        for line, text in _spoken_literals(path):
            cleaned = say(text)
            if JARGON.search(cleaned) or TOOL_NAME.search(cleaned) or IDENTIFIER.search(cleaned):
                failures.append(f"{relative}:{line}: {cleaned}")
    assert not failures, "\n".join(failures)


def test_ordinary_words_and_plain_sentences_are_not_refused_as_house_jargon(workspace) -> None:
    """Ordinary words in student notes and plain prose checks are not refused as jargon."""
    assert not hasattr(student_voice, "student_surface_hits")
    assert not hasattr(student_voice, "STUDENT_SURFACE_BANS")
    assert not hasattr(annotation_prose, "note_ban_words")

    expected_tools = {
        "essay_search",
        "essay_copy_save",
        "essay_copy_open",
        "essay_files",
        "essay_files_sort",
        "essay_download_remaining",
        "essay_version_new",
        "essay_draft_validate",
        "essay_draft_restore",
        "essay_draft_render_word",
    }
    prefix = "essay."
    legacy_tools = {
        prefix + suffix
        for suffix in (
            "dig",
            "shelf.put",
            "shelf.get",
            "originals",
            "unassigned.collect",
            "download.leftovers",
            "sequence.new",
            "pack.validate",
            "pack.restore",
            "pack.render_word",
        )
    }
    door_tools = {door["tool"] for door in tools.DOORS}
    assert expected_tools <= set(server.HANDLERS)
    assert expected_tools <= door_tools
    assert legacy_tools.isdisjoint(server.HANDLERS)
    assert legacy_tools.isdisjoint(door_tools)

    assert confirm.phase_refusal("preview") is None
    assert confirm.phase_refusal("save") is None
    assert (confirm.phase_refusal("draft") or {}).get("refused") == "preview"
    assert (confirm.phase_refusal("confirm") or {}).get("refused") == "preview"

    seq = open_sequence()
    note_reply = essay_stage(
        seq, "1", "preview", "A tip on smoke by the door of the house pack shelf seat."
    )
    assert note_reply["ok"] is True
    assert note_reply.get("refused") != "house-jargon"

    row = {"author": "Smith, A.", "year": "2020"}
    gathered = "The strait carries a steady share of corridor flows."
    assert (
        annotation_prose.prose_issues(
            "src-1 annotation",
            row,
            gathered,
            "Dig into invent-forbid, EQR, Grok Build, Confirm, front office, and mid-office.",
        )
        == []
    )
    quote_issues = annotation_prose.prose_issues(
        "src-1 annotation", row, gathered, 'The paper claims "not in the file".'
    )
    assert any(item["code"] == "not-in-sources" for item in quote_issues)

    arch = (REPO / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "## Words used here" not in arch
    assert not (REPO / "docs" / "GLOSSARY.md").exists()

    assert confirm.PREVIEW == "preview"
    assert confirm.SAVE == "save"
    assert not hasattr(confirm, "DRAFT")
    assert not hasattr(confirm, "CONFIRM")

    pkg_prefix = "essay_writer."
    for new_name in (
        "tools",
        "research.search",
        "stages.stage_launch",
        "citations.referencing_guide",
        "word.essay_draft",
    ):
        assert importlib.import_module(pkg_prefix + new_name) is not None
    for sym in ("ANNOTATION_PARTS", "ANNOTATION_FORMAT", "prose_issues"):
        assert hasattr(annotation_prose, sym)
    for sym in ("HarvardCatalog", "format_reference", "style_reference_line", "normalize_author"):
        assert hasattr(harvard, sym)
    legacy_mod = "harvard_" + "4a"
    for old_sym in (
        legacy_mod + "_line",
        legacy_mod + "_parts",
        "FOUR_" + "A_PARTS",
        "FOUR_" + "A_FORMAT",
    ):
        assert not hasattr(annotation_prose, old_sym)
    for old_name in (
        "doors",
        "dig",
        "cursor_office",
        "handbook",
        "research_packs",
        legacy_mod,
        "citations.reference_line",
        "citations.harvard_ref_check",
        "word.word_references",
    ):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(pkg_prefix + old_name)

    ver_preview = server.HANDLERS["essay_version_new"](ESSAY, "preview")
    assert "version_id" in ver_preview
    assert "sequence_id" not in ver_preview
    with pytest.raises(TypeError):
        server.HANDLERS["essay_project_delete"](ESSAY, "preview", sequence=seq)


def test_bibliography_and_critical_review_stage_ids_and_words(workspace) -> None:
    """Stage ids annotated-bibliography and critical-review replace 4a and 4b."""
    assert "annotated-bibliography" in writing_basics.STAGE_ORDER
    assert "critical-review" in writing_basics.STAGE_ORDER
    assert "4a" not in writing_basics.STAGE_ORDER
    assert "4b" not in writing_basics.STAGE_ORDER

    assert stage_llm.stage_words("annotated-bibliography") == "annotated bibliography"
    assert stage_llm.stage_words("critical-review") == "critical review"
    assert stage_llm.stage_words("5") == "5"

    assert stage_llm.tracking_file("annotated-bibliography") == "tracking/annotated-bibliography.md"
    assert stage_llm.tracking_file("critical-review") == "tracking/critical-review.md"

    stages_dir = PACKAGE / "prompts" / "stages"
    assert (stages_dir / "annotated-bibliography.md").is_file()
    assert (stages_dir / "critical-review.md").is_file()
    assert not (stages_dir / "04a.md").exists()
    assert not (stages_dir / "04b.md").exists()

    card = confirm_card(
        "MOD1004AA-1",
        "annotated-bibliography",
        "digest-1",
        "summary",
        stage_title="Annotated bibliography",
    )
    assert card["stage"] == "annotated-bibliography"
    assert "Annotated bibliography" == card["name"]

    tracking_text = stage_notes.render_tracking("critical-review", status="draft", look="note")
    assert tracking_text.startswith("# Critical review\n")

    seq = open_sequence()
    for old_stage in ("4a", "4b"):
        res = essay_stage(seq, old_stage, "preview", "look")
        assert res["ok"] is False
        assert res["refused"] == "stage"
        assert (
            res["reason"]
            == "Send a stage from 1 to 10, including annotated-bibliography and critical-review."
        )


def test_human_stage_labels_use_titles_without_stage_id(workspace) -> None:
    """Headings, rules headers, Confirm cards, and refusals use stage titles, not Stage plus id."""
    assert stage_notes.render_tracking("1", status="draft", look="note").startswith(
        "# Analyse the task\n"
    )
    assert stage_notes.render_tracking("2", status="draft", look="note", genre="essay").startswith(
        "# Establish a thesis\n"
    )
    assert stage_notes.render_tracking("2", status="draft", look="note", genre="report").startswith(
        "# Establish purpose and scope\n"
    )
    assert stage_notes.render_tracking("2", status="draft", look="note", genre="diary").startswith(
        "# Establish the entries\n"
    )
    assert stage_notes.render_tracking("2", status="draft", look="note", genre=None).startswith(
        "# Establish the focus\n"
    )
    assert stage_notes.render_tracking("3", status="draft", look="note", genre="essay").startswith(
        "# Write an essay plan\n"
    )
    assert stage_notes.render_tracking("3", status="draft", look="note", genre="report").startswith(
        "# Write a report plan\n"
    )
    assert stage_notes.render_tracking("3", status="draft", look="note", genre="diary").startswith(
        "# Write a diary plan\n"
    )
    assert stage_notes.render_tracking("8", status="draft", look="note", genre="diary").startswith(
        "# Edit and redraft your diary\n"
    )
    assert stage_notes.render_tracking("5", status="draft", look="note").startswith(
        "# Write your first draft\n"
    )
    assert stage_notes.render_tracking("10", status="draft", look="note").startswith(
        "# Finish the Word file\n"
    )
    assert stage_notes.render_tracking(
        "annotated-bibliography", status="draft", look="note"
    ).startswith("# Annotated bibliography\n")
    assert stage_notes.render_tracking("critical-review", status="draft", look="note").startswith(
        "# Critical review\n"
    )

    card = confirm_card(
        "MOD1004AA-1",
        "annotated-bibliography",
        "digest-1",
        "summary",
        stage_title="Annotated bibliography",
    )
    assert card["name"] == "Annotated bibliography"
    assert card["stage"] == "annotated-bibliography"

    assert stage_llm.stage_rules("1").startswith("Rules for Analyse the task. Apply every line.")
    assert stage_llm.stage_rules("2", "essay").startswith(
        "Rules for Establish a thesis. Apply every line."
    )
    assert stage_llm.tracking_file("1") == "tracking/1.md"
    assert stage_llm.tracking_file("annotated-bibliography") == "tracking/annotated-bibliography.md"

    seq = open_sequence()
    for title_arg in ("Analyse the task", "Annotated bibliography"):
        bad = essay_stage(seq, title_arg, "preview", "look")
        assert bad["ok"] is False
        assert bad["refused"] == "stage"

    wrong_order = essay_stage(seq, "2", "preview", "look")
    assert wrong_order["ok"] is False
    assert wrong_order["refused"] == "stage"
    assert "Analyse the task" in wrong_order["reason"]
    assert "Stage 1" not in wrong_order["reason"]
    assert "stage 2" not in wrong_order["reason"].casefold()


def test_heard_lines_use_stage_titles_and_plain_sentence(workspace) -> None:
    """Heard refusals use stage titles and Confirm lines say your sentence for this stage."""
    retell_note = (
        "This paper studies port congestion using vessel calls across one quarter. "
        "It finds berth queues widen when tides shift and does not measure rail delays."
    )
    reviews = [{"paper_id": "src-1", "markdown": retell_note}]
    retell_issues = draft_from_review.argument_blockers(
        "MOD1004AA-1",
        [{"heading": "Body", "body": retell_note}],
        reviews,
    )
    assert retell_issues
    assert retell_issues[0]["reason"].endswith(
        "Write your first draft carries the report or essay argument. "
        "The critical review notes stay source material."
    )

    notes_issues = draft_from_review.argument_blockers(
        "MOD1004AA-1",
        [
            {
                "heading": "Body",
                "body": "Aim: review the corridor.\nMethod: one case.\nScope: ports.",
            }
        ],
        reviews,
    )
    assert notes_issues
    assert notes_issues[0]["reason"].endswith(
        "Write your first draft answers the assignment. "
        "The critical review notes stay source material."
    )

    fallback = stage_run._stage5_held(
        {"current": "5", "saved": ["1", "2", "3", "annotated-bibliography", "critical-review"]},
        {"reason": ""},
        [],
    )
    assert (
        stage_run._stage5_held(
            {"current": "5", "saved": ["1", "2", "3", "annotated-bibliography", "critical-review"]},
            {"reason": ""},
            [{"code": "argument"}],
        )["reason"]
        == "Write your first draft carries the report or essay argument."
    )
    assert fallback["ok"] is False

    seq = open_sequence()
    stage9_miss = review.essay_review(seq, "9", "PASS", "preview")
    assert stage9_miss["ok"] is False
    assert (
        stage9_miss["reason"]
        == "References and citations checks the opened Word file. Nothing was recorded."
    )

    brief = paths.essay_dir(ESSAY) / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text("Question: Why do ports congest?\n", encoding="utf-8")
    plant_saved_draft(seq, "Unrelated weather.")
    stage6_miss = review.essay_review(
        seq, "6", "PASS", "preview", constitution="Unrelated weather."
    )
    assert stage6_miss["ok"] is False
    assert (
        stage6_miss["reason"]
        == "Re-read and make changes only checks whether the draft answers the assignment question. Nothing was recorded."
    )

    assert (
        confirm_line("1", "essay")
        == "Confirm to save your sentence for this stage and go to **Establish a thesis**."
    )
    assert (
        confirm_line("10", None)
        == "Confirm to save your sentence for this stage. The tool does not submit."
    )


def test_stage2_kept_decision_wording() -> None:
    """Mapped stage 2 titles, revisit Confirm lines, and readable stage rules say kept decision."""
    lock_word = re.compile(r"\block(?:s|ed|ing)?\b", re.IGNORECASE)

    def _map_fieldnote(_brief_text: str) -> dict:
        return {
            "lock": "notes",
            "named_entries": ["Entry A"],
            "title_page": {"registration": False, "name": "optional"},
            "findings_opening": brief_contract.FINDINGS_NONE,
        }

    brief_contract.register_mapping("fieldnote", _map_fieldnote)
    try:
        assert stage_llm.stage_title("2", "fieldnote") == "Establish the kept decision"
        assert stage_llm.stage_title("2", "essay") == "Establish a thesis"
        assert stage_llm.stage_title("2", "report") == "Establish purpose and scope"
        assert stage_llm.stage_title("2", "diary") == "Establish the entries"
        assert stage_llm.stage_title("2", None) == "Establish the focus"
        mapped_rules = stage_llm.stage_settings("2", "fieldnote")["rules"]
        assert "kept decision" in mapped_rules
        assert not lock_word.search(mapped_rules)
    finally:
        brief_contract.unregister_mapping("fieldnote")

    assert confirm_line("2", "essay", revisit=True) == (
        "Confirm to save this kept decision, then save the plan "
        "(**Write an essay plan**) before the first draft."
    )
    assert confirm_line("2", "report", revisit=True) == (
        "Confirm to save this kept decision, then save the plan "
        "(**Write a report plan**) before the first draft."
    )
    assert confirm_line("2", "diary", revisit=True) == (
        "Confirm to save this kept decision, then save the plan "
        "(**Write a diary plan**) before the first draft."
    )
    assert confirm_line("2", None, revisit=True) == (
        "Confirm to save this kept decision, then save the plan "
        "(**Write the plan**) before the first draft."
    )

    shared_rules = stage_llm.stage_settings("2", None)["rules"]
    assert "An essay's kept decision is the thesis." in shared_rules
    assert "A report's kept decision is purpose and scope." in shared_rules
    assert "On an essay the kept decision is the thesis." in shared_rules
    assert "On a report the kept decision is purpose and scope." in shared_rules
    assert not lock_word.search(shared_rules)

    essay_rules = stage_llm.stage_settings("2", "essay")["rules"]
    assert "An essay's kept decision is the thesis." in essay_rules
    assert not lock_word.search(essay_rules)

    report_rules = stage_llm.stage_settings("2", "report")["rules"]
    assert "A report's kept decision is purpose and scope." in report_rules
    assert not lock_word.search(report_rules)

    diary_rules = stage_llm.stage_settings("2", "diary")["rules"]
    assert (
        "There is no purpose-and-scope kept decision; its kept decision is the entries the brief names."
        in diary_rules
    )
    assert not lock_word.search(diary_rules)

    shared_revisit = stage_llm.stage_settings("3", None)["rules"]
    assert (
        "On an essay the kept decision is the thesis. "
        "On a report the kept decision is purpose and scope."
    ) in shared_revisit
    assert "breaks that lock" not in shared_revisit


def _docx_bytes(lines: list[str]) -> bytes:
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_plain_student_words_for_count_submit_opening_checklist_and_installer(workspace) -> None:
    """Plain student words replace old jargon while legacy Counted words lines still parse."""
    assert (
        cover_spec.print_cover_row(
            cover_spec.CoverFieldRow("Word count", "88", "house", "word_count")
        )
        == "Word count: 88"
    )
    cover = word._render_cover_lines(
        "Title", [{"heading": "Body", "paragraphs": ["One two"]}], {}, 88
    )
    assert "Word count: 88" in cover
    assert not any(line.startswith("Counted words:") for line in cover)

    new_bytes = _docx_bytes(["Title", "Word count: 88", "Body text"])
    legacy_bytes = _docx_bytes(["Title", "Counted words: 77", "Body text"])
    assert word._cover_counted_words(new_bytes) == 88
    assert word._cover_counted_words(legacy_bytes) == 77

    new_match = late_chain._COUNTED_COVER.match("Word count: 88")
    legacy_match = late_chain._COUNTED_COVER.match("Counted words: 77")
    assert new_match is not None and new_match.group(1) == "88"
    assert legacy_match is not None and legacy_match.group(1) == "77"

    assert cover_spec.cover_residue_line("Word count: 88") is True
    assert cover_spec.cover_residue_line("Counted words: 77") is True

    assert "file to hand in" in server.INSTRUCTIONS
    assert "submit file" not in server.INSTRUCTIONS.casefold()
    assert "submit word file" not in server.INSTRUCTIONS.casefold()

    stage_1_rules = stage_llm.stage_settings("1")["rules"]
    assert "opening summary" in stage_1_rules
    assert "stage checklist" in stage_1_rules
    assert "basics pass" not in stage_1_rules.casefold()
    assert "basics checklist" not in stage_1_rules.casefold()

    brief = paths.essay_dir(ESSAY) / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text(
        "Genre: report\nQuestion: How should the firm manage the corridor?\n", encoding="utf-8"
    )
    seq = open_sequence()
    blocked = basics_pass_block(seq, "Only my own note.")
    assert blocked is not None
    assert "opening summary" in blocked["reason"]
    assert "basics pass" not in blocked["reason"].casefold()

    assert "the person installing the tool" in first_run_mac.MAC_NOT_MOUNTED_CHAT
    assert "operator" not in first_run_mac.MAC_NOT_MOUNTED_CHAT.casefold()
    assert "Setup notes stay with the person installing the tool." in stage_1_rules
    assert "stay with the operator" not in stage_1_rules.casefold()
    host_note = shells.bot_share_document({})["host_note"]
    assert "the person installing the tool" in host_note.casefold()
    assert "operator" not in host_note.casefold()


def _fn_docstrings(tree: ast.AST) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = ast.get_docstring(node) or ""
    return out


def _all_comments_and_docstrings(path: Path) -> str:
    import io as _io
    import tokenize

    src = path.read_text(encoding="utf-8")
    parts: list[str] = []
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            doc = ast.get_docstring(node)
            if doc:
                parts.append(doc)
    for tok in tokenize.generate_tokens(_io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT:
            parts.append(tok.string)
    return "\n".join(parts)


def test_code_names_docstrings_setup_blocks_and_test_names() -> None:
    """Developer notes, leftover word-count docstrings, setup blocks, and test names use plain words."""
    docs_by_file: dict[str, dict[str, str]] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        if "__pycache__" in path.parts or "_vendor" in path.parts:
            continue
        rel = path.relative_to(PACKAGE).as_posix()
        if rel in {"word/word.py", "specialists/writer.py"}:
            docs_by_file[rel] = _fn_docstrings(ast.parse(path.read_text(encoding="utf-8")))
        comment_doc_blob = _all_comments_and_docstrings(path)
        assert "Build covered" not in comment_doc_blob, rel

    assert "Word count" in docs_by_file["word/word.py"]["_cover_counted_words"]
    assert "Word count" in docs_by_file["specialists/writer.py"]["draft_word_count"]
    assert "Counted words" not in docs_by_file["specialists/writer.py"]["draft_word_count"]
    assert word._cover_counted_words(_docx_bytes(["Title", "Counted words: 77", "Body"])) == 77

    confirm_block = prompt_loader.text("chat/confirm.md", "stage_confirm_each")
    assert confirm_block.startswith(
        "For the person installing the tool only. Never read this block to the student."
    )
    assert "operator" not in confirm_block.casefold()
    assert "the person installing the tool" in server.INSTRUCTIONS
    assert "When the operator asks" not in server.INSTRUCTIONS
    assert "operator-only" not in server.INSTRUCTIONS.casefold()
    assert (REPO / "docs" / "operator-log.md").is_file()

    arch = (REPO / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "progress record" in arch
    assert "save log" in arch
    assert "saved sources" in arch
    assert "commit journal" not in arch.casefold()
    assert "citation list" not in arch.casefold()
    assert "Build covered" not in arch

    testing_doc = (REPO / "docs" / "testing.md").read_text(encoding="utf-8")
    assert "Expected-output" in testing_doc or "expected output" in testing_doc.casefold()
    assert "golden" not in testing_doc.replace("test_golden", "").casefold()

    bad_test_pat = re.compile(r"golden|ac1|ac2|hunt_s", re.IGNORECASE)
    bad_names: list[str] = []
    for path in sorted((REPO / "tests").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                doc = ast.get_docstring(node) or ""
                assert "Build covered" not in doc, (path.name, getattr(node, "name", "module"))
                assert "golden" not in doc.casefold(), (path.name, getattr(node, "name", "module"))
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
                if bad_test_pat.search(node.name):
                    bad_names.append(f"{path.name}:{node.name}")
    assert not bad_names, bad_names[:15]


def test_essay_bot_name_and_student_chat_words() -> None:
    """Chat product is Essay Bot; spoken student place is the chat; Documents/Essay Bot stays intact."""
    assert "You are Essay Bot." in server.INSTRUCTIONS
    assert "When you speak to the student, say the chat." in server.INSTRUCTIONS
    assert "You are Grok Bot" not in server.INSTRUCTIONS
    assert "Essay Bot says these replies." in server.INSTRUCTIONS
    assert "the essay workspace only" in server.INSTRUCTIONS
    assert "Grok Bot workspace only" not in server.INSTRUCTIONS
    assert "where grokbot" in server.INSTRUCTIONS

    assert user_place.CHAT_PLACE == "the chat"
    assert user_place.chat_place(None) == "the chat"
    assert student_voice._CHAT_PLACE == "the chat"

    stage6_overlay = stage_llm.stage_settings("6")["prompt_overlay"]
    assert (
        "When the student has not named a folder, the place is the chat. "
        "When they have named a folder, the place is that folder." in stage6_overlay
    )
    assert "Grok Bot chat delivery" not in stage6_overlay
    assert "The chat reads the stage 6 draft" in stage_llm.stage_settings("7")["rules"]
    assert "Essay Bot may relay your verdict to the user." in review.REVIEW_INSTRUCTIONS

    assert "Grok Bot" not in student_voice.for_word("Grok Bot and Essay Bot wrote this.")
    assert "Essay Bot" not in student_voice.for_word("Grok Bot and Essay Bot wrote this.")
    assert "Grok Bot" not in student_voice.strip_word_labels("Grok Bot and Essay Bot wrote this.")
    assert "Essay Bot" not in student_voice.strip_word_labels("Grok Bot and Essay Bot wrote this.")

    assert student_voice.for_word("Keep essay_id and essay_writer, drop essay_search here.") == (
        "Keep essay_id and essay_writer, drop here."
    )
    assert student_voice.for_word("Drop essay.search here.") == "Drop here."
    assert student_voice.strip_word_labels(
        "Keep essay_id and essay_writer, drop essay_search here."
    ) == ("Keep essay_id and essay_writer, drop here.")
    assert student_voice.strip_word_labels("Drop essay.search here.") == "Drop here."

    kept_path = "Documents/Essay Bot/MOD1004AA/MOD1004AA-1/final.docx"
    filtered_word = student_voice.for_word(f"Saved to {kept_path} by Essay Bot.")
    assert filtered_word == f"Saved to {kept_path} by."
    filtered_note = student_voice.strip_word_labels("Saved to Documents/Essay Bot by Essay Bot.")
    assert "Documents/Essay Bot" in filtered_note
    assert filtered_note.count("Essay Bot") == 1
    filtered_surface = student_voice.prose_for_surface(
        '"Essay Bot" saved to Documents/Essay Bot/final.docx.',
        "word",
    )
    assert "Documents/Essay Bot/final.docx" in filtered_surface
    assert filtered_surface.count("Essay Bot") == 1

    assert shells.SHELLS == ("grok_bot",)
    assert not hasattr(shells, "_".join(("SHELL", "CURSOR")))
    assert not hasattr(shells, "_".join(("cursor", "shell")))
    assert shells.front_office()["shell"] == "grok_bot"
    specialist_doc = ""
    for path in sorted(PACKAGE.rglob("*.py")):
        if path.relative_to(PACKAGE).as_posix() == "specialists/grok_bot.py":
            specialist_doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""
            break
    assert specialist_doc.startswith("Essay Bot. Helpful friend.")

    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "Essay Bot" in readme
    assert "Grok Bot computer" in readme
    assert "your Grok Bot" in readme
    assert "this Grok Bot" in readme


def test_one_grok_build_launch_and_review_notes(monkeypatch) -> None:
    """Single Grok Build launch, --no-memory always present, and Essay Bot PR review notes fixed."""
    assert user_place.CHAT_PLACE == "the chat"
    assert student_voice._CHAT_PLACE == "the chat"

    place_sentence = (
        "When the student has not named a folder, the place is the chat. "
        "When they have named a folder, the place is that folder."
    )
    stage6_overlay = stage_llm.stage_settings("6")["prompt_overlay"]
    assert place_sentence in stage6_overlay
    assert "In the chat, the place is the chat" not in stage6_overlay

    briefing_text = (PACKAGE / "prompts" / "chat" / "briefing.md").read_text(encoding="utf-8")
    assert "mid-office" not in briefing_text.casefold()
    assert "While Grok Build is doing the file work, {{status:body}}" in briefing_text
    assert "While Grok Build is doing the file work, " in server.INSTRUCTIONS
    assert "and on any other mid-office path" not in server.INSTRUCTIONS

    stage7_rules = stage_llm.stage_settings("7")["rules"]
    assert (
        "The chat reads the stage 6 draft, asks questions, then edits from those answers."
        in stage7_rules
    )
    assert "Grok Build does heavy file work only." in stage7_rules
    assert "Cursor does heavy file work only" not in stage7_rules

    for note in sorted((REPO / "tests" / "fixtures").rglob("tracking/*.md")):
        assert "Grok Bot chat delivery" not in note.read_text(encoding="utf-8"), note
    run_notes = sorted((REPO / "tests" / "fixtures" / "runs").rglob("tracking/*.md"))
    assert len(run_notes) == 19
    for note in run_notes:
        assert place_sentence in note.read_text(encoding="utf-8"), note

    stage10_skill = (
        REPO / ".cursor" / "skills" / "verify-essay-writer" / "features" / "stage-10-word.md"
    ).read_text(encoding="utf-8")
    assert "--cursor-stage-launch" not in stage10_skill

    for removed in ("cursor_model_id", "cursor_stage_launch", "spawn_agent"):
        assert not hasattr(stage_launch, removed), removed

    for removed in (
        "_".join(("SHELL", "CURSOR")),
        "UnknownMidOfficeShell",
        "CURSOR_SETUP_PROMPT",
        "parse_shell",
        "resolve_setup_shell",
    ):
        assert not hasattr(setup, removed), removed
    assert setup.persisted_shell() == setup.SHELL_GROK_BUILD
    expected = stage_launch.stage_launch("annotated-bibliography")
    assert "not one of the two setup choices" not in (PACKAGE / "install" / "setup.py").read_text(
        encoding="utf-8"
    )
    stage_launch_source = (PACKAGE / "stages" / "stage_launch.py").read_text(encoding="utf-8")
    assert "not one of the two setup choices" not in stage_launch_source
    assert "for any valid stored setup choice" not in stage_launch_source
    assert "not one of the two setup choices" not in (REPO / "docs" / "refusals.md").read_text(
        encoding="utf-8"
    )
    cmd = expected["command"]
    assert len(cmd) == 8
    assert cmd[0] == "grok"
    assert cmd[1] == "--model"
    assert cmd[3] == "--effort"
    assert cmd[5] == "--rules"
    assert cmd[7] == "--no-memory"

    def _forbid(_argv: list[str]) -> tuple[object, object]:
        raise AssertionError("disallowed command started")

    for bad in (
        ["cloud", "--model", "grok-4.7", "--effort", "high", "--rules", "Apply.", "--no-memory"],
        ["agent", "--model", "grok-4.7-high", "--no-memory"],
        [
            "grok",
            "--worktree",
            "--model",
            "grok-4.7",
            "--effort",
            "high",
            "--rules",
            "Apply.",
            "--no-memory",
        ],
        [
            "grok",
            "--model",
            "grok-4.7",
            "--effort",
            "high",
            "--rules",
            "Apply.",
            "--worktree",
            "--no-memory",
        ],
        ["grok", "--model", "grok-4.7", "--effort", "high", "--rules", "Apply."],
        ["grok", "--model", "grok-4.7", "--effort", "high", "--no-memory"],
        [
            "grok",
            "--cloud",
            "--model",
            "grok-4.7",
            "--effort",
            "high",
            "--rules",
            "Apply.",
            "--no-memory",
        ],
    ):
        refused = stage_launch.spawn_grok(bad, launch=_forbid)
        assert refused["started"] is False, bad

    with pytest.raises(SystemExit) as caught:
        server.main(["--cursor-stage-launch", "critical-review"])
    assert "usage:" in str(caught.value)
