"""Contract guards for weak hashes, regex ReDoS, single-owner invariants, and repo CLI tools."""

from __future__ import annotations

import ast
import functools
import importlib
import json
import pkgutil
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from docx import Document

import camp_cite
import essay_writer

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]
ALL_SRC_ROOT = REPO / "src"
SRC_ROOT = REPO / "src" / "essay_writer"
TESTS_ROOT = REPO / "tests"

_WEAK_HASH_NAMES = frozenset({"md5", "sha1"})
_ADVERSARIAL_REGEX_PAYLOADS = (
    '"' + r"\!" * 28 + "x",
    r"\"token\":\"" + "\\" * 60 + "!",
    "(" + "a " * 30 + "2020" + ")",
    "Smith, " + "A. " * 40 + "(2020)",
    " ".join(["van"] * 40) + " Smith 2020",
    "a" * 80 + "!",
    "1" * 80 + "x",
    "[" + "@S1, " * 35 + "bad",
    "  " * 60 + "x",
)


@functools.cache
def _parse_python_file(path: Path) -> ast.Module:
    return ast.parse(path.read_bytes(), filename=str(path))


def _iter_python_files(root: Path, *, skip_vendor: bool = True) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*.py")):
        if skip_vendor and "_vendor" in path.parts:
            continue
        files.append(path)
    return files


def test_no_weak_md5_or_sha1_hashes_in_src_or_tests() -> None:
    """Ban hashlib.md5/sha1 across src and tests so weak-hash CodeQL alerts cannot land."""
    violations: list[str] = []
    for root in (ALL_SRC_ROOT, TESTS_ROOT):
        for path in _iter_python_files(root):
            tree = _parse_python_file(path)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if isinstance(func, ast.Attribute) and func.attr in _WEAK_HASH_NAMES:
                    if isinstance(func.value, ast.Name) and func.value.id == "hashlib":
                        violations.append(
                            f"{path.relative_to(REPO)}:{node.lineno}: hashlib.{func.attr}"
                        )
                elif (
                    isinstance(func, ast.Attribute)
                    and func.attr == "new"
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "hashlib"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                    and node.args[0].value.casefold() in _WEAK_HASH_NAMES
                ):
                    violations.append(
                        f"{path.relative_to(REPO)}:{node.lineno}: hashlib.new({node.args[0].value!r})"
                    )
    assert violations == []


def test_compiled_src_regexes_resist_backtracking_payloads() -> None:
    """Every compiled regex in src/essay_writer and src/camp_cite completes adversarial inputs in <100ms."""
    slow: list[str] = []
    checked = 0
    for pkg in (essay_writer, camp_cite):
        for modinfo in pkgutil.walk_packages(pkg.__path__, pkg.__name__ + "."):
            if "._vendor" in modinfo.name or modinfo.name.endswith(".__main__"):
                continue
            mod = importlib.import_module(modinfo.name)
            for attr, val in vars(mod).items():
                if not isinstance(val, re.Pattern):
                    continue
                checked += 1
                is_bytes = isinstance(val.pattern, bytes)
                for payload in _ADVERSARIAL_REGEX_PAYLOADS:
                    sample: str | bytes = payload.encode("ascii") if is_bytes else payload
                    started = time.perf_counter()
                    val.search(sample)
                    elapsed = time.perf_counter() - started
                    if elapsed > 0.1:
                        slow.append(f"{modinfo.name}.{attr}: {elapsed:.3f}s on {payload[:24]!r}")
    assert checked > 100
    assert slow == []


def test_author_particles_table_has_one_owner() -> None:
    """Only camp_cite/names.py may define AUTHOR_PARTICLES (re-exported by research/sources.py)."""
    from camp_cite import names as camp_names
    from essay_writer.research import sources as sources_mod

    definers: list[str] = []
    for path in _iter_python_files(ALL_SRC_ROOT):
        tree = _parse_python_file(path)
        for node in tree.body:
            targets: list[ast.AST] = []
            if isinstance(node, ast.Assign):
                targets = list(node.targets)
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and target.id in {
                    "AUTHOR_PARTICLES",
                    "_AUTHOR_PARTICLES",
                }:
                    definers.append(path.relative_to(ALL_SRC_ROOT).as_posix())
    assert definers == ["camp_cite/names.py"]
    assert sources_mod.AUTHOR_PARTICLES is camp_names.AUTHOR_PARTICLES


def test_state_json_writes_stay_in_workspace_state() -> None:
    """Only workspace/state.py may persist sequence state.json."""
    writers: set[str] = set()
    for path in _iter_python_files(SRC_ROOT):
        tree = _parse_python_file(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = (
                node.func.attr
                if isinstance(node.func, ast.Attribute)
                else (node.func.id if isinstance(node.func, ast.Name) else "")
            )
            if fn not in {"write_json", "replace_bytes", "replace_text"}:
                continue
            rendered = ast.unparse(node)
            if "state.json" in rendered or "state_path(" in rendered:
                writers.add(path.relative_to(SRC_ROOT).as_posix())
    assert writers == {"workspace/state.py"}


def test_update_prompt_snapshot_accepts_write_flag_in_help() -> None:
    """tools/update_prompt_snapshot.py advertises --write alongside --check."""
    proc = subprocess.run(
        [sys.executable, str(REPO / "tools" / "update_prompt_snapshot.py"), "--help"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "--write" in proc.stdout
    assert "--check" in proc.stdout


def test_inspect_run_summarizes_sequence_version_dir(tmp_path: Path) -> None:
    """tools/inspect_run.py produces a bounded JSON summary for a version folder."""
    ws = tmp_path / "ws"
    vdir = ws / "Essay-writer" / "MOD1004AA" / "versions" / "1"
    (vdir / "tracking").mkdir(parents=True)
    (vdir / "extracted-text").mkdir(parents=True)
    (vdir / "state.json").write_text(json.dumps({"essay_id": "MOD1004AA-1"}), encoding="utf-8")
    (vdir / "tracking" / "stage.json").write_text(
        json.dumps({"current": "stage_5", "saved": ["stage_1"]}),
        encoding="utf-8",
    )
    (vdir / "sources.json").write_text(
        json.dumps({"entries": [{"short_id": "S1", "author": "Smith, A.", "year": "2024"}]}),
        encoding="utf-8",
    )
    (vdir / "pdf-read-gaps.json").write_text(json.dumps([]), encoding="utf-8")
    (vdir / "extracted-text" / "paper.txt").write_text("sample", encoding="utf-8")
    (ws / "incident.jsonl").write_text('{"code":"demo"}\n', encoding="utf-8")

    doc = Document()
    doc.add_paragraph("Sample paragraph with five words.")
    doc.save(str(vdir / "MOD1004AA-1.docx"))

    proc = subprocess.run(
        [sys.executable, str(REPO / "tools" / "inspect_run.py"), str(vdir), "--json"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["stage_pointer"]["current"] == "stage_5"
    assert payload["sources"]["count"] == 1
    assert payload["extracted_text_count"] == 1
    assert len(payload["docx"]) == 1
    assert payload["docx"][0]["approx_words"] == 5
    assert "incident.jsonl" in payload["logs_tail"]
