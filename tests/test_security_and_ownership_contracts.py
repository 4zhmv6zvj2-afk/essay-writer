"""Contract guards for weak hashes, regex ReDoS, single-owner invariants, and repo CLI tools."""

from __future__ import annotations

import ast
import functools
import importlib
import pkgutil
import re
import re._parser as re_parser
import subprocess
import sys
import time
from pathlib import Path

import pytest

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
    " " * 600 + "!",
    "a" + " " * 600 + "!",
    "a" + " | " * 250 + "!",
    "|" * 400 + "!",
    ":" * 400 + "!",
    "no abstract available" + " " * 600 + "x",
    "Harvard" + " " * 600 + "x",
    "mark scheme" + " " * 600 + "x",
    "1" + " " * 600 + "!",
)


def _is_ws_node(node: tuple[object, object]) -> bool:
    op, av = node
    if op is re_parser.CATEGORY and av == re_parser.CATEGORY_SPACE:
        return True
    if op is re_parser.LITERAL and isinstance(av, int) and chr(av) in " \t\r\n\f\v":
        return True
    if op is re_parser.IN and isinstance(av, list):
        return any(_is_ws_node(sub) for sub in av)
    return False


def _is_unbounded_non_possessive_ws(node: tuple[object, object]) -> bool:
    op, av = node
    if op not in (re_parser.MAX_REPEAT, re_parser.MIN_REPEAT):
        return False
    _lo, hi, sub = av  # type: ignore[misc]
    return hi is re_parser.MAXREPEAT and len(sub) == 1 and _is_ws_node(sub[0])


def _is_nullable_node(node: tuple[object, object]) -> bool:
    op, av = node
    if op in (re_parser.MAX_REPEAT, re_parser.MIN_REPEAT, re_parser.POSSESSIVE_REPEAT):
        lo, _hi, sub = av  # type: ignore[misc]
        return lo == 0 or all(_is_nullable_node(s) for s in sub)
    if op is re_parser.SUBPATTERN:
        return all(_is_nullable_node(s) for s in av[3])  # type: ignore[index]
    if op is re_parser.BRANCH:
        return any(all(_is_nullable_node(s) for s in br) for br in av[1])  # type: ignore[index]
    if op in (re_parser.ASSERT, re_parser.ASSERT_NOT, re_parser.AT):
        return True
    return False


def _seq_has_overlapping_ws(seq: object) -> bool:
    items = list(seq)  # type: ignore[call-overload]
    for i, node in enumerate(items):
        op, av = node
        if op is re_parser.SUBPATTERN and _seq_has_overlapping_ws(av[3]):
            return True
        if op is re_parser.BRANCH and any(_seq_has_overlapping_ws(br) for br in av[1]):
            return True
        if op in (re_parser.MAX_REPEAT, re_parser.MIN_REPEAT, re_parser.POSSESSIVE_REPEAT):
            if _seq_has_overlapping_ws(av[2]):
                return True
        if _is_unbounded_non_possessive_ws(node):
            j = i + 1
            while j < len(items) and _is_nullable_node(items[j]):
                if _is_unbounded_non_possessive_ws(items[j]):
                    return True
                j += 1
    return False


def _has_overlapping_ws_quantifier(pattern: str, flags: int = 0) -> bool:
    return _seq_has_overlapping_ws(re_parser.parse(pattern, flags))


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
    """Every compiled regex in src/essay_writer and src/camp_cite completes adversarial inputs in <500ms CPU time."""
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
                    started = time.process_time()
                    val.search(sample)
                    elapsed = time.process_time() - started
                    if elapsed > 0.5:
                        slow.append(f"{modinfo.name}.{attr}: {elapsed:.3f}s on {payload[:24]!r}")
    assert checked > 100
    assert slow == []


def test_compiled_src_regexes_avoid_overlapping_whitespace_backtracking() -> None:
    """Reject adjacent non-possessive whitespace quantifiers across optional delimiters."""
    for bad in (r"\s*%?\s*", r"\s*–?\s*", r"\s*\s*", r"\s*(foo)?\s*", r"\s*(?:x(?:y)?)?\s*"):
        assert _has_overlapping_ws_quantifier(bad), bad
    assert not _has_overlapping_ws_quantifier(r"\s*+%?\s*+")

    violations: list[str] = []
    checked = 0
    for pkg in (essay_writer, camp_cite):
        for modinfo in pkgutil.walk_packages(pkg.__path__, pkg.__name__ + "."):
            if "._vendor" in modinfo.name or modinfo.name.endswith(".__main__"):
                continue
            mod = importlib.import_module(modinfo.name)
            for attr, val in vars(mod).items():
                if not isinstance(val, re.Pattern) or not isinstance(val.pattern, str):
                    continue
                checked += 1
                if _has_overlapping_ws_quantifier(val.pattern, val.flags):
                    violations.append(f"{modinfo.name}.{attr}")
    assert checked > 100
    assert violations == []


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


_TIMING_CLOCKS = frozenset({"perf_counter", "monotonic", "process_time"})


def _is_time_clock_call(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "time"
        and node.func.attr in _TIMING_CLOCKS
    )


def _timing_expr_info(node: ast.AST) -> tuple[bool, bool]:
    """Return (is_timing_expr, is_milliseconds) for a timing comparison operand."""
    if (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.Sub)
        and _is_time_clock_call(node.left)
    ):
        return True, False
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
        for side, other in ((node.left, node.right), (node.right, node.left)):
            is_timing, _ = _timing_expr_info(side)
            if (
                is_timing
                and isinstance(other, ast.Constant)
                and isinstance(other.value, (int, float))
                and not isinstance(other.value, bool)
                and float(other.value) == 1000.0
            ):
                return True, True
    if isinstance(node, ast.Name):
        lowered = node.id.casefold()
        if "elapsed" in lowered:
            return True, lowered.endswith("_ms")
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "max"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Name)
        and "timing" in node.args[0].id.casefold()
    ):
        return True, False
    return False, False


def test_no_sub_500ms_timing_assertions_in_tests() -> None:
    """Ban sub-0.5s timing thresholds in tests to prevent CI runner preemption flakes."""
    violations: list[str] = []
    for path in _iter_python_files(TESTS_ROOT):
        tree = _parse_python_file(path)
        for stmt in ast.walk(tree):
            if not isinstance(stmt, (ast.Assert, ast.If)):
                continue
            for cmp in ast.walk(stmt.test):
                if not isinstance(cmp, ast.Compare):
                    continue
                lhs: ast.AST = cmp.left
                for op, rhs in zip(cmp.ops, cmp.comparators, strict=True):
                    if isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                        is_timing, is_ms = _timing_expr_info(lhs)
                        if (
                            is_timing
                            and isinstance(rhs, ast.Constant)
                            and isinstance(rhs.value, (int, float))
                            and not isinstance(rhs.value, bool)
                        ):
                            seconds = float(rhs.value) / 1000.0 if is_ms else float(rhs.value)
                            if 0.0 < seconds < 0.5:
                                violations.append(
                                    f"{path.relative_to(REPO)}:{cmp.lineno}: "
                                    f"timing threshold {seconds:.3f}s < 0.5s "
                                    "(use time.process_time() and >= 0.5s)"
                                )
                    lhs = rhs
    assert violations == []
