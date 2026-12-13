"""Every spoken refusal names a next step, and a fallback leaves a metadata line."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from helpers import open_sequence

from essay_writer.citations.cite_open import open_for_citation
from essay_writer.diagnostics.incident import incident_path, note
from essay_writer.stages.stage_state import load_pointer
from essay_writer.student_voice import say
from essay_writer.tool_reply import REFUSAL_NEXT_FALLBACK, ensure_refusal_next, hide_curtain
from essay_writer.word.docx_primitives import WORD_TITLE_SPARE, document_title
from essay_writer.workspace.confirm import RefusalBase, refuse
from essay_writer.workspace.paths import work_dir

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "essay_writer"
DOC = ROOT / "docs" / "refusals.md"
_JARGON = re.compile(
    r"\b(?:doors?|packs?|shelf|seats?|spine|canon|minted?|house|EQR)\b",
    re.IGNORECASE,
)
_TOOL_NAME = re.compile(r"essay\.[a-z]|essay_(?!id\b|writer\b)[a-z]")
_IDENTIFIER = re.compile(r"\b(?:install_grokbuild|pack_id|confirmPhase|cardDigest)\b")
CUES = (
    "ask",
    "add",
    "say",
    "open",
    "save",
    "try",
    "show",
    "name",
    "pick",
    "choose",
    "write",
    "send",
    "upload",
    "confirm",
    "give",
    "omit",
    "revise",
)


def _refuse_calls():
    found = []
    for path in SRC.rglob("*.py"):
        if "_vendor" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if name != "refuse" or not node.args:
                continue
            code = node.args[0]
            if not isinstance(code, ast.Constant) or not isinstance(code.value, str):
                continue
            found.append((path, node))
    return found


def test_every_refusal_code_is_in_the_table() -> None:
    text = DOC.read_text(encoding="utf-8")
    missing = sorted(
        {
            node.args[0].value
            for _path, node in _refuse_calls()
            if f"| {node.args[0].value} |" not in text
        }
    )
    assert missing == []


_RECORDERS = frozenset({"refuse", "note", "_note_read", "_note_state", "_note_pointer"})


def _call_name(func: ast.AST) -> str:
    if isinstance(func, ast.Name):
        return func.id
    return getattr(func, "attr", "")


def _recorded_calls() -> list[tuple[str, str, str]]:
    found = []
    for path in SRC.rglob("*.py"):
        if "_vendor" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            name = _call_name(node.func)
            if name not in _RECORDERS:
                continue
            code = node.args[0]
            if isinstance(code, ast.Constant) and isinstance(code.value, str):
                found.append((code.value, path.name, name))
    return found


def _table_rows() -> list[tuple[str, str, str, str, str]]:
    rows = []
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| ") or line.startswith("| code") or line.startswith("| ---"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        code, copy, disposition, nxt, where = cells
        rows.append((code, copy, disposition, nxt, where))
    return rows


def test_the_table_codes_are_the_calls_and_the_where_column_is_a_file() -> None:
    """The test owns the codes. The where column names a file, not a line.

    `_RECORDERS` is the allowlist of writers: `refuse`, `note`, and the three
    note helpers that pass a stable code through. A new helper that is the
    only writer of a code belongs in that set. Dropping a code from the table,
    adding a code those calls do not write, or putting a line number back in
    the where column fails this test. A where-file that does not exist fails it.
    """
    rows = _table_rows()
    recorded = _recorded_calls()
    for _code, _copy, _disposition, _nxt, where in rows:
        assert ":" not in where, where
        if "/" in where:
            assert (ROOT / where).is_file() or (SRC / where).is_file(), where
            continue
        hits = [path for path in SRC.rglob(where) if "_vendor" not in path.parts]
        assert len(hits) == 1, where
    assert {row[0] for row in rows} == {code for code, _file, _name in recorded}
    table_pairs = {(row[0], Path(row[4]).name) for row in rows}
    refuse_pairs = {(code, file) for code, file, name in recorded if name == "refuse"}
    assert refuse_pairs <= table_pairs

    # Every literal student-copy row for a refuse() entry must match a live refuse() call.
    literal_reasons: dict[tuple[str, str], set[str]] = {}
    for path, node in _refuse_calls():
        code = node.args[0].value
        reason = node.args[1] if len(node.args) > 1 else None
        if isinstance(reason, ast.Constant) and isinstance(reason.value, str):
            literal_reasons.setdefault((code, path.name), set()).add(reason.value)
    drifted = [
        (code, where, copy)
        for code, copy, disposition, _nxt, where in rows
        if disposition == "refuse"
        and copy != "(built at the tool)"
        and (code, Path(where).name) in literal_reasons
        and copy not in literal_reasons[(code, Path(where).name)]
    ]
    assert drifted == []


def _all_refuse_calls() -> list[tuple[Path, ast.Call]]:
    found: list[tuple[Path, ast.Call]] = []
    for path in sorted(SRC.rglob("*.py")):
        if "_vendor" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if _call_name(node.func) != "refuse":
                continue
            found.append((path, node))
    return found


@pytest.mark.contract
def test_every_refuse_call_supplies_plain_english_next() -> None:
    """Every refuse(...) call in src supplies a non-empty plain-English next keyword."""
    missing: list[str] = []
    bad_literals: list[str] = []
    for path, node in _all_refuse_calls():
        rel = path.relative_to(ROOT).as_posix()
        next_kw = next((kw for kw in node.keywords if kw.arg == "next"), None)
        if next_kw is None:
            missing.append(f"{rel}:{node.lineno}")
            continue
        if isinstance(next_kw.value, ast.Constant) and isinstance(next_kw.value.value, str):
            raw = next_kw.value.value
            stripped = raw.strip()
            cleaned = say(stripped)
            if not stripped or " " not in stripped:
                bad_literals.append(f"{rel}:{node.lineno}: empty or bare token {raw!r}")
                continue
            if not cleaned or hide_curtain(cleaned) != cleaned:
                bad_literals.append(f"{rel}:{node.lineno}: fails curtain check {raw!r}")
                continue
            if _JARGON.search(cleaned) or _TOOL_NAME.search(cleaned) or _IDENTIFIER.search(cleaned):
                bad_literals.append(f"{rel}:{node.lineno}: fails jargon check {cleaned!r}")
    assert missing == [], f"refuse() calls missing next=: {missing}"
    assert bad_literals == [], "\n".join(bad_literals)


def test_refuse_requires_non_empty_next_and_keeps_fallback(workspace) -> None:
    """refuse() requires a non-empty keyword-only next string; tool_reply keeps raw-dict fallback."""
    del workspace
    assert "next" in RefusalBase.__required_keys__

    with pytest.raises(TypeError):
        refuse("preview", "Show it first.")  # type: ignore[call-arg]

    with pytest.raises(TypeError):
        refuse("preview", "Show it first.", "Ask me to show it first.")  # type: ignore[misc]

    for bad_next in ("", "   ", "\n\t"):
        with pytest.raises(ValueError):
            refuse("preview", "Show it first.", next=bad_next)

    with pytest.raises(ValueError):
        refuse("preview", "Show it first.", next=None)  # type: ignore[arg-type]

    valid = refuse(
        "preview",
        "This step has not been shown yet.",
        next="Ask me to show this step first, then save.",
    )
    assert valid["ok"] is False
    assert valid["refused"] == "preview"
    assert valid["next"] == "Ask me to show this step first, then save."
    assert set(valid) == RefusalBase.__required_keys__

    raw_bare = ensure_refusal_next({"ok": False, "refused": "raw-test", "reason": "bare-token"})
    assert raw_bare["next"] == REFUSAL_NEXT_FALLBACK

    raw_reason = ensure_refusal_next(
        {
            "ok": False,
            "refused": "raw-test",
            "reason": "Choose an open essay before continuing.",
            "next": "",
        }
    )
    assert raw_reason["next"] == "Choose an open essay before continuing."


def test_a_literal_refusal_names_a_next_step() -> None:
    bare = []
    for path, node in _refuse_calls():
        reason = node.args[1] if len(node.args) > 1 else None
        if not isinstance(reason, ast.Constant) or not isinstance(reason.value, str):
            continue
        keys = {kw.arg for kw in node.keywords}
        words = re.compile(r"\b(" + "|".join(CUES) + r")\b")
        if "next" in keys or words.search(reason.value.casefold()):
            continue
        bare.append(f"{path.name}:{node.lineno}")
    assert bare == []


def test_model_contract_constants_have_a_test() -> None:
    tests = "\n".join(
        path.read_text(encoding="utf-8") for path in (ROOT / "tests").glob("test_*.py")
    )
    assert "MISSING_QUESTION" in tests
    assert "VERDICT_SHAPE" in tests


def test_a_fallback_is_recorded_with_debug_off(workspace, monkeypatch) -> None:
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    title = document_title("x" * 300)
    assert title == WORD_TITLE_SPARE
    lines = incident_path().read_text(encoding="utf-8").splitlines()
    recorded = [json.loads(line) for line in lines]
    match = [row for row in recorded if row.get("code") == "word-title-spare"]
    assert match
    assert match[0]["disposition"] == "fallback"
    assert match[0]["severity"] == "info"
    assert match[0]["stage"] == "title"
    assert match[0]["tool"] == "word"
    assert match[0]["message"] == ""
    assert "essay" not in incident_path().read_text(encoding="utf-8").casefold()


def test_a_non_utf8_pointer_is_not_rewritten(workspace) -> None:
    seq = open_sequence()
    path = work_dir(seq) / "tracking" / "stage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\n")
    loaded = load_pointer(seq)
    assert loaded["current"] == "1"
    assert path.read_bytes() == b"\xff\n"
    codes = [
        json.loads(line)["code"]
        for line in incident_path().read_text(encoding="utf-8").splitlines()
    ]
    assert "pointer-damaged" in codes


def test_a_damaged_pointer_is_not_rewritten(workspace) -> None:
    seq = open_sequence()
    path = work_dir(seq) / "tracking" / "stage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    loaded = load_pointer(seq)
    assert loaded["current"] == "1"
    assert path.read_text(encoding="utf-8") == "{not json"
    codes = [
        json.loads(line)["code"]
        for line in incident_path().read_text(encoding="utf-8").splitlines()
    ]
    assert "pointer-damaged" in codes


def test_an_unwritten_gap_keeps_the_pages(workspace, monkeypatch) -> None:
    def fail(*_args, **_kwargs):
        raise OSError("gap file")

    monkeypatch.setattr("essay_writer.citations.cite_open.record_read_gaps", fail)
    paper = workspace / "paper.pdf"
    paper.write_bytes(
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>\nendobj\n"
        b"4 0 obj\n<< /Length 0 >>\nstream\n\nendstream\nendobj\n"
        b"5 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 6 0 R >>\nendobj\n"
        b"6 0 obj\n<< /Length 26 >>\nstream\nBT /F1 12 Tf (kept) Tj ET\nendstream\nendobj\n"
        b"%%EOF\n"
    )
    opened = open_for_citation(paper)
    assert "kept" in opened.text
    assert opened.unquoted is True
    codes = [
        json.loads(line)["code"]
        for line in incident_path().read_text(encoding="utf-8").splitlines()
    ]
    assert "pdf-gap-unwritten" in codes


def test_a_bad_incident_line_does_not_stop_the_student(workspace) -> None:
    path = incident_path()
    path.write_bytes(b"\xff\n")
    note("word-title-spare", severity="info", disposition="fallback", tool="word", step="title")
    assert b"word-title-spare" in path.read_bytes()


def test_the_same_code_is_not_written_twice(workspace) -> None:
    note("word-title-spare", severity="info", disposition="fallback", tool="word", step="title")
    note("word-title-spare", severity="info", disposition="fallback", tool="word", step="title")
    lines = incident_path().read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1


def test_a_bare_exception_pass_names_its_reason() -> None:
    bare = []
    for path in SRC.rglob("*.py"):
        if "_vendor" in path.parts:
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if line.strip() != "except Exception:":
                continue
            body = lines[index + 1].strip() if index + 1 < len(lines) else ""
            if body != "pass":
                continue
            window = "\n".join(lines[max(0, index - 2) : index + 2])
            if "#" not in window:
                bare.append(f"{path.name}:{index + 1}")
    assert bare == []


@pytest.mark.contract
def test_literal_refusal_reason_and_next_survive_hide_curtain() -> None:
    """No literal refusal reason or next string in src is silently swallowed by hide_curtain()."""
    swallowed: list[str] = []
    for path, node in _all_refuse_calls():
        rel = path.relative_to(ROOT).as_posix()
        fields: list[tuple[str, ast.AST]] = []
        if len(node.args) > 1:
            fields.append(("reason", node.args[1]))
        for kw in node.keywords:
            if kw.arg in ("reason", "next"):
                fields.append((kw.arg, kw.value))
        for field_name, expr in fields:
            if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
                cleaned = say(expr.value.strip())
                if not cleaned or hide_curtain(cleaned) != cleaned:
                    swallowed.append(f"{rel}:{node.lineno} {field_name}={expr.value!r}")
    assert swallowed == [], "\n".join(swallowed)


@pytest.mark.contract
def test_no_raw_docx_paragraph_style_name_outside_docx_primitives() -> None:
    """Ban raw .style.name and getattr(x.style, 'name', ...) outside docx_primitives.py."""
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        if "_vendor" in path.parts or path.name == "docx_primitives.py":
            continue
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "name"
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "style"
            ):
                offenders.append(f"{rel}:{node.lineno}: raw .style.name access")
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[0], ast.Attribute)
                and node.args[0].attr == "style"
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value == "name"
            ):
                offenders.append(f"{rel}:{node.lineno}: getattr(*.style, 'name') access")
    assert offenders == [], "\n".join(offenders)
