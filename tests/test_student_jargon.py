"""Spoken refusal and say() literals stay free of builder jargon."""

import ast
import re
from pathlib import Path

from helpers import open_sequence

from essay_writer import harvard_4a
from essay_writer.stage_run import essay_stage
from essay_writer.student_voice import STUDENT_SURFACE_BANS, say, student_surface_hits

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
    ordinary = ("tip", "smoke", "door", "house", "pack", "shelf", "seat")
    ban_names = {name for _pattern, name in STUDENT_SURFACE_BANS}
    assert ban_names.isdisjoint(ordinary)
    assert student_surface_hits("A tip on smoke by the door of the house pack shelf seat.") == []

    seq = open_sequence()
    note_reply = essay_stage(
        seq, "1", "draft", "A tip on smoke by the door of the house pack shelf seat."
    )
    assert note_reply["ok"] is True
    assert note_reply.get("refused") != "house-jargon"

    stage_reply = essay_stage(seq, "1", "draft", "Confirm the pack before EQR.")
    assert stage_reply.get("refused") != "house-jargon"

    row = {"author": "Smith, A.", "year": "2020"}
    gathered = "The strait carries a steady share of corridor flows."
    assert (
        harvard_4a.prose_issues(
            "src-1 annotation",
            row,
            gathered,
            "Dig into the Confirm note from the front office and mid-office.",
        )
        == []
    )
    quote_issues = harvard_4a.prose_issues(
        "src-1 annotation", row, gathered, 'The paper claims "not in the file".'
    )
    assert any(item["code"] == "invent-forbid" for item in quote_issues)
    token_issues = harvard_4a.prose_issues(
        "src-1 annotation", row, gathered, "Note mentions invent-forbid."
    )
    assert any(item["code"] == "house-jargon" for item in token_issues)

    refusals_doc = (REPO / "docs" / "refusals.md").read_text(encoding="utf-8")
    assert not any(
        line.startswith("| house-jargon |") and "stage_run.py" in line
        for line in refusals_doc.splitlines()
    )
