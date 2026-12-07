"""Spoken refusal and say() literals stay free of builder jargon."""

import ast
import importlib
import re
from pathlib import Path

import pytest
from helpers import ESSAY, open_sequence

from essay_writer import (
    confirm,
    reference_line,
    server,
    stage_llm,
    stage_notes,
    student_voice,
    tools,
    writing_basics,
)
from essay_writer.specialists.grok_bot import confirm_card
from essay_writer.stage_run import essay_stage
from essay_writer.student_voice import say

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "src" / "essay_writer"
JARGON = re.compile(
    r"\b(?:doors?|packs?|shelf|seats?|spine|canon|minted?|house|EQR)\b",
    re.IGNORECASE,
)
TOOL_NAME = re.compile(r"essay\.[a-z]")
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
    assert not hasattr(reference_line, "note_ban_words")

    expected_tools = {
        "essay.search",
        "essay.copy.save",
        "essay.copy.open",
        "essay.files",
        "essay.files.sort",
        "essay.download.remaining",
        "essay.version.new",
        "essay.draft.validate",
        "essay.draft.restore",
        "essay.draft.render_word",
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
        reference_line.prose_issues(
            "src-1 annotation",
            row,
            gathered,
            "Dig into invent-forbid, EQR, Grok Build, Confirm, front office, and mid-office.",
        )
        == []
    )
    quote_issues = reference_line.prose_issues(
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
    for new_name in ("tools", "search", "stage_start", "referencing_guide", "essay_draft"):
        assert importlib.import_module(pkg_prefix + new_name) is not None
    ref_mod = importlib.import_module(pkg_prefix + "reference_line")
    for sym in ("reference_line", "reference_parts", "ANNOTATION_PARTS", "ANNOTATION_FORMAT"):
        assert hasattr(ref_mod, sym)
    legacy_mod = "harvard_" + "4a"
    for old_sym in (
        legacy_mod + "_line",
        legacy_mod + "_parts",
        "FOUR_" + "A_PARTS",
        "FOUR_" + "A_FORMAT",
    ):
        assert not hasattr(ref_mod, old_sym)
    for old_name in ("doors", "dig", "cursor_office", "handbook", "research_packs", legacy_mod):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(pkg_prefix + old_name)

    ver_preview = server.HANDLERS["essay.version.new"](ESSAY, "preview")
    assert "version_id" in ver_preview
    assert "sequence_id" not in ver_preview
    with pytest.raises(TypeError):
        server.HANDLERS["essay.project.delete"](ESSAY, "preview", sequence=seq)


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
