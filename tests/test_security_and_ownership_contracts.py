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
    "weighting" + " " * 600 + "!",
)

_ALL_WS: frozenset[str] = frozenset(chr(i) for i in range(0x110000) if chr(i).isspace())


def _pure_ws_chars(node: tuple[object, object]) -> frozenset[str]:
    """Return matched whitespace chars only when node is a pure-whitespace atom."""
    op, av = node
    if op is re_parser.SUBPATTERN:
        body = list(av[3])  # type: ignore[index]
        return _pure_ws_chars(body[0]) if len(body) == 1 else frozenset()
    if op is re_parser.ATOMIC_GROUP:
        body = list(av)  # type: ignore[call-overload]
        return _pure_ws_chars(body[0]) if len(body) == 1 else frozenset()
    if op is re_parser.BRANCH:
        union: set[str] = set()
        for br in av[1]:  # type: ignore[index]
            branch_items = list(br)
            if len(branch_items) != 1:
                return frozenset()
            chars = _pure_ws_chars(branch_items[0])
            if not chars:
                return frozenset()
            union |= chars
        return frozenset(union)
    if op is re_parser.CATEGORY:
        return _ALL_WS if av == re_parser.CATEGORY_SPACE else frozenset()
    if op is re_parser.LITERAL and isinstance(av, int):
        ch = chr(av)
        return frozenset({ch}) if ch in _ALL_WS else frozenset()
    if op is re_parser.IN and isinstance(av, list):
        neg = bool(av) and av[0][0] is re_parser.NEGATE
        items = av[1:] if neg else av
        if neg:
            if not any(
                sop is re_parser.CATEGORY and sav == re_parser.CATEGORY_NOT_SPACE
                for sop, sav in items
            ):
                return frozenset()
            excluded: set[str] = set()
            for sop, sav in items:
                if sop is re_parser.LITERAL and isinstance(sav, int) and chr(sav) in _ALL_WS:
                    excluded.add(chr(sav))
                elif sop is re_parser.RANGE and isinstance(sav, tuple):
                    lo, hi = sav
                    excluded |= {ch for ch in _ALL_WS if lo <= ord(ch) <= hi}
            return _ALL_WS - excluded
        matched: set[str] = set()
        for sop, sav in items:
            if sop is re_parser.CATEGORY and sav == re_parser.CATEGORY_SPACE:
                matched |= _ALL_WS
            elif sop is re_parser.LITERAL and isinstance(sav, int) and chr(sav) in _ALL_WS:
                matched.add(chr(sav))
            elif sop is re_parser.RANGE and isinstance(sav, tuple):
                lo, hi = sav
                if hi - lo > 0x110000:
                    return frozenset()
                for cp in range(lo, hi + 1):
                    ch = chr(cp)
                    if ch not in _ALL_WS:
                        return frozenset()
                    matched.add(ch)
            else:
                return frozenset()
        return frozenset(matched)
    return frozenset()


def _repeat_ws_chars(node: tuple[object, object], *, non_poss_only: bool) -> frozenset[str]:
    op, av = node
    ops = (
        (re_parser.MAX_REPEAT, re_parser.MIN_REPEAT)
        if non_poss_only
        else (re_parser.MAX_REPEAT, re_parser.MIN_REPEAT, re_parser.POSSESSIVE_REPEAT)
    )
    if op in ops:
        _lo, hi, sub = av  # type: ignore[misc]
        if hi is re_parser.MAXREPEAT and len(sub) == 1:
            return _pure_ws_chars(sub[0])
    return frozenset()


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
    if op is re_parser.ATOMIC_GROUP:
        return all(_is_nullable_node(s) for s in av)  # type: ignore[attr-defined]
    return False


def _leading_ws_repeat(node: tuple[object, object], *, non_poss_only: bool) -> frozenset[str]:
    direct = _repeat_ws_chars(node, non_poss_only=non_poss_only)
    if direct:
        return direct
    op, av = node
    if op is re_parser.SUBPATTERN:
        out: set[str] = set()
        for s in av[3]:  # type: ignore[index]
            out |= _leading_ws_repeat(s, non_poss_only=non_poss_only)
            if not _is_nullable_node(s):
                break
        return frozenset(out)
    if op is re_parser.ATOMIC_GROUP:
        out = set()
        for s in av:  # type: ignore[attr-defined]
            out |= _leading_ws_repeat(s, non_poss_only=non_poss_only)
            if not _is_nullable_node(s):
                break
        return frozenset(out)
    if op is re_parser.BRANCH:
        out = set()
        for br in av[1]:  # type: ignore[index]
            for s in br:
                out |= _leading_ws_repeat(s, non_poss_only=non_poss_only)
                if not _is_nullable_node(s):
                    break
        return frozenset(out)
    if op in (re_parser.MAX_REPEAT, re_parser.MIN_REPEAT, re_parser.POSSESSIVE_REPEAT):
        out = set()
        for s in av[2]:  # type: ignore[index]
            out |= _leading_ws_repeat(s, non_poss_only=non_poss_only)
            if not _is_nullable_node(s):
                break
        return frozenset(out)
    return frozenset()


def _trailing_non_poss_ws_repeat(node: tuple[object, object]) -> frozenset[str]:
    direct = _repeat_ws_chars(node, non_poss_only=True)
    if direct:
        return direct
    op, av = node
    if op is re_parser.SUBPATTERN:
        out: set[str] = set()
        for s in reversed(list(av[3])):  # type: ignore[index]
            out |= _trailing_non_poss_ws_repeat(s)
            if not _is_nullable_node(s):
                break
        return frozenset(out)
    if op is re_parser.BRANCH:
        out = set()
        for br in av[1]:  # type: ignore[index]
            for s in reversed(list(br)):
                out |= _trailing_non_poss_ws_repeat(s)
                if not _is_nullable_node(s):
                    break
        return frozenset(out)
    if op in (re_parser.MAX_REPEAT, re_parser.MIN_REPEAT):
        out = set()
        for s in reversed(list(av[2])):  # type: ignore[index]
            out |= _trailing_non_poss_ws_repeat(s)
            if not _is_nullable_node(s):
                break
        return frozenset(out)
    return frozenset()


def _is_ws_only_nullable_seq(seq: object) -> bool:
    for node in seq:  # type: ignore[attr-defined]
        if _is_nullable_node(node):
            continue
        op, av = node
        if op is re_parser.SUBPATTERN and _is_ws_only_nullable_seq(av[3]):
            continue
        if (
            op in (re_parser.MAX_REPEAT, re_parser.MIN_REPEAT, re_parser.POSSESSIVE_REPEAT)
            and av[1] is re_parser.MAXREPEAT
            and len(av[2]) == 1
            and _pure_ws_chars(av[2][0])
        ):
            continue
        return False
    return True


def _has_nested_ws_loop(node: tuple[object, object]) -> bool:
    op, av = node
    if op in (re_parser.MAX_REPEAT, re_parser.MIN_REPEAT) and av[1] is re_parser.MAXREPEAT:  # type: ignore[index]
        sub = list(av[2])  # type: ignore[index]
        has_inner_ws = any(_leading_ws_repeat(s, non_poss_only=False) for s in sub)
        if has_inner_ws and _is_ws_only_nullable_seq(sub):
            return True
    return False


def _seq_has_overlapping_ws(seq: object) -> bool:
    items = list(seq)  # type: ignore[call-overload]
    for i, node in enumerate(items):
        op, av = node
        if _has_nested_ws_loop(node):
            return True
        if op is re_parser.SUBPATTERN and _seq_has_overlapping_ws(av[3]):
            return True
        if op is re_parser.BRANCH and any(_seq_has_overlapping_ws(br) for br in av[1]):
            return True
        if op in (re_parser.ASSERT, re_parser.ASSERT_NOT) and _seq_has_overlapping_ws(av[1]):
            return True
        if op is re_parser.ATOMIC_GROUP and _seq_has_overlapping_ws(av):
            return True
        if op in (
            re_parser.MAX_REPEAT,
            re_parser.MIN_REPEAT,
            re_parser.POSSESSIVE_REPEAT,
        ) and _seq_has_overlapping_ws(av[2]):
            return True
        tail_ws = _trailing_non_poss_ws_repeat(node)
        if tail_ws:
            j = i + 1
            while j < len(items):
                head_ws = _leading_ws_repeat(items[j], non_poss_only=False)
                if tail_ws & head_ws:
                    return True
                if not _is_nullable_node(items[j]):
                    break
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
    for bad in (
        r"(\s)+\s*",
        r"(?P<x>\s)+\s*",
        r"\s*(\s)+",
        r"\s*(\s)++",
        r"([ \t])+\s*",
        r"(?: |\t)+\s*",
        r"[\t-\r]+\s*",
        r"\u2003*\s*",
        r"\s*%?\s*",
        r"\s*–?\s*",
        r"\s*\s*",
        r"\s*(foo)?\s*",
        r"\s*(?:x(?:y)?)?\s*",
        r"(\s*)%?\s*",
        r"\s*(?P<x>\s*)",
        r"(?=\s*\s*)",
        r"(\s*)+",
        r"(\s+)+",
        r"\s*\s++",
        r"\s*\s*+",
        r"\s*(?:\t| {2,})\S",
    ):
        assert _has_overlapping_ws_quantifier(bad), bad
    for good in (
        r"\s*+%?\s*+",
        r"\n[ \t]*\n+",
        r"[^\S\r\n]*+:?[^\S\r\n]*+",
        r"(?:[A-Z]\.\s++)+",
        r"[a-z ]+\s*",
        r"[^\s\r\n]+\s*",
    ):
        assert not _has_overlapping_ws_quantifier(good), good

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
        encoding="utf-8",
        errors="replace",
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


def test_no_unbounded_regex_sub_while_true_loops_in_src() -> None:
    """Ban unbounded `while True:` loops containing `.sub(` under src/ to prevent quadratic CPU DoS."""
    violations: list[str] = []
    for path in _iter_python_files(ALL_SRC_ROOT, skip_vendor=True):
        tree = _parse_python_file(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.While):
                continue
            is_while_true = (isinstance(node.test, ast.Constant) and node.test.value is True) or (
                isinstance(node.test, ast.Name) and node.test.id == "True"
            )
            if not is_while_true:
                continue
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr in {"sub", "subn"}
                ):
                    violations.append(
                        f"{path.relative_to(REPO)}:{node.lineno}: unbounded `while True:` loop "
                        f"calls `.{sub.func.attr}()` at line {sub.lineno}; replace with a bounded "
                        "pass loop plus O(N) fail-closed cleanup."
                    )
                    break
    assert violations == []
