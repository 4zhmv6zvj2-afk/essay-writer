"""Contract tests for the duplicate-code and dead-code ratchets."""

from __future__ import annotations

import functools
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]


@functools.cache
def _load_tool(name: str, filename: str) -> ModuleType:
    path = REPO / "tools" / filename
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _six_stmt_body(docstring: str | None = None) -> str:
    doc = f'    """{docstring}"""\n' if docstring is not None else ""
    return (
        f"{doc}"
        "    alpha = value + 1\n"
        "    beta = alpha * 2\n"
        "    gamma = (\n"
        "        beta\n"
        "        + 3\n"
        "        + 4\n"
        "    )\n"
        "    delta = gamma - 5\n"
        "    epsilon = delta * 6\n"
        "    total = (\n"
        "        epsilon\n"
        "        + 7\n"
        "    )\n"
        "    return total\n"
    )


def _eight_stmt_window() -> str:
    return (
        "    step_one = (\n"
        "        value\n"
        "        + 1\n"
        "    )\n"
        "    step_two = step_one + 2\n"
        "    step_three = (\n"
        "        step_two\n"
        "        * 3\n"
        "    )\n"
        "    step_four = step_three - 4\n"
        "    step_five = (\n"
        "        step_four\n"
        "        + 5\n"
        "    )\n"
        "    step_six = step_five * 6\n"
        "    step_seven = step_six - 7\n"
        "    step_eight = step_seven + 8\n"
    )


def test_live_repo_passes_strict_duplicates_and_dead_code_ratchets() -> None:
    dup_mod = _load_tool("_essay_writer_check_duplicates", "check_duplicates.py")
    dead_mod = _load_tool("_essay_writer_check_dead_code", "check_dead_code.py")

    assert dup_mod.LEGACY_DUPLICATE_GROUPS == frozenset()
    assert dup_mod.INTENTIONAL_STANDALONE_DUPLICATES == frozenset(
        {
            (
                ("src/decision_model/cache.py", "_is_allowed_os_link"),
                ("src/essay_ui/resources.py", "_is_allowed_os_link"),
            ),
        }
    )
    assert dup_mod.check_duplicates(REPO, strict_no_stale=True) == []

    assert dead_mod.LEGACY_UNUSED_SYMBOLS == frozenset()
    assert dead_mod.check_dead_code(REPO, strict_no_stale=True) == []


def test_duplicates_whole_function_docstring_allowlist_and_stale(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_duplicates", "check_duplicates.py")
    repo = tmp_path / "repo"
    _write_text(repo / "src" / "pkg" / "one.py", f"def first(value):\n{_six_stmt_body('One')}\n")
    _write_text(repo / "src" / "pkg" / "two.py", f"def second(value):\n{_six_stmt_body('Two')}\n")

    violations = mod.check_duplicates(repo, legacy_groups=(), strict_no_stale=True)
    assert len(violations) == 1
    assert violations[0].startswith(
        "DUPLICATE CODE: src/pkg/one.py:3 (first) <-> src/pkg/two.py:3 (second)"
    )

    group = (("src/pkg/one.py", "first"), ("src/pkg/two.py", "second"))
    assert mod.check_duplicates(repo, legacy_groups=(group,), strict_no_stale=True) == []

    stale_group = (("src/pkg/gone_a.py", "alpha"), ("src/pkg/gone_b.py", "beta"))
    stale = mod.check_duplicates(repo, legacy_groups=(group, stale_group), strict_no_stale=True)
    assert len(stale) == 1
    assert stale[0].startswith(
        "STALE DUPLICATE ALLOWLIST: src/pkg/gone_a.py (alpha) <-> src/pkg/gone_b.py (beta)"
    )
    assert (
        mod.check_duplicates(repo, legacy_groups=(group, stale_group), strict_no_stale=False) == []
    )


def test_duplicates_intentional_standalone_allowlist_stale_and_overlap(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_duplicates", "check_duplicates.py")
    repo = tmp_path / "repo"
    _write_text(repo / "src" / "pkg" / "one.py", f"def first(value):\n{_six_stmt_body('One')}\n")
    _write_text(repo / "src" / "pkg" / "two.py", f"def second(value):\n{_six_stmt_body('Two')}\n")

    group = (("src/pkg/one.py", "first"), ("src/pkg/two.py", "second"))
    assert (
        mod.check_duplicates(
            repo,
            legacy_groups=(),
            intentional_groups=(group,),
            strict_no_stale=True,
        )
        == []
    )

    stale_group = (("src/pkg/gone_a.py", "alpha"), ("src/pkg/gone_b.py", "beta"))
    stale = mod.check_duplicates(
        repo,
        legacy_groups=(),
        intentional_groups=(group, stale_group),
        strict_no_stale=True,
    )
    assert len(stale) == 1
    assert stale[0].startswith(
        "STALE INTENTIONAL DUPLICATE: src/pkg/gone_a.py (alpha) <-> src/pkg/gone_b.py (beta)"
    )
    assert "INTENTIONAL_STANDALONE_DUPLICATES" in stale[0]
    assert (
        mod.check_duplicates(
            repo,
            legacy_groups=(),
            intentional_groups=(group, stale_group),
            strict_no_stale=False,
        )
        == []
    )

    overlap = mod.check_duplicates(
        repo,
        legacy_groups=(group,),
        intentional_groups=(group,),
        strict_no_stale=True,
    )
    assert len(overlap) == 1
    assert overlap[0].startswith(
        "DUPLICATE ALLOWLIST OVERLAP: src/pkg/one.py (first) <-> src/pkg/two.py (second)"
    )
    assert "LEGACY_DUPLICATE_GROUPS" in overlap[0]
    assert "INTENTIONAL_STANDALONE_DUPLICATES" in overlap[0]


def test_duplicates_rolling_window_detected(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_duplicates", "check_duplicates.py")
    repo = tmp_path / "repo"
    _write_text(
        repo / "src" / "pkg" / "a.py",
        f"def fn_a(value):\n    prefix_a = 10\n{_eight_stmt_window()}    return step_eight + prefix_a\n",
    )
    _write_text(
        repo / "src" / "pkg" / "b.py",
        f"def fn_b(value):\n    prefix_b = 20\n{_eight_stmt_window()}    return step_eight * prefix_b\n",
    )

    violations = mod.check_duplicates(repo, legacy_groups=(), strict_no_stale=True)
    assert len(violations) == 1
    assert violations[0].startswith(
        "DUPLICATE CODE: src/pkg/a.py:3 (fn_a) <-> src/pkg/b.py:3 (fn_b)"
    )


def test_duplicates_symlink_syntax_error_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_tool("_essay_writer_check_duplicates", "check_duplicates.py")

    outside = tmp_path / "outside"
    outside.mkdir()
    symlink_root = tmp_path / "sym_root"
    symlink_root.mkdir()
    (symlink_root / "src").symlink_to(outside, target_is_directory=True)
    assert mod.check_duplicates(symlink_root, legacy_groups=(), strict_no_stale=True) == [
        "SYMLINK VIOLATION: src (symlinks under src/ are forbidden; replace with a real directory)"
    ]

    bad_syntax = tmp_path / "bad_syntax"
    _write_text(bad_syntax / "src" / "pkg" / "broken.py", "def broken(:\n")
    syntax_violations = mod.check_duplicates(bad_syntax, legacy_groups=(), strict_no_stale=True)
    assert len(syntax_violations) == 1
    assert syntax_violations[0].startswith("SYNTAX ERROR: src/pkg/broken.py:")

    assert mod.main(["--root", str(REPO)]) == 0
    ok_out = capsys.readouterr()
    assert (
        "duplicates ok (0 legacy duplicate groups, 1 intentional standalone, 0 new)" in ok_out.out
    )
    assert ok_out.err == ""

    assert mod.main(["--root", str(bad_syntax)]) == 1
    err_out = capsys.readouterr()
    assert err_out.out == ""
    assert "SYNTAX ERROR: src/pkg/broken.py:" in err_out.err


def test_dead_code_detects_unused_and_self_recursive_and_respects_exemptions(
    tmp_path: Path,
) -> None:
    mod = _load_tool("_essay_writer_check_dead_code", "check_dead_code.py")
    repo = tmp_path / "repo"

    _write_text(
        repo / "src" / "pkg" / "exports.py",
        (
            "__all__ = ['exported_assign']\n"
            "__all__: list[str] = ['exported_ann']\n"
            "__all__ += ['exported_aug']\n"
            "\n"
            "def exported_assign():\n    return 1\n\n"
            "def exported_ann():\n    return 2\n\n"
            "def exported_aug():\n    return 3\n\n"
            "def __dunder_like__():\n    return 4\n\n"
            "def decorator(fn):\n    return fn\n\n"
            "@decorator\n"
            "def decorated_fn():\n    return 5\n\n"
            "def cross_file_target():\n    return 6\n\n"
            "def same_file_target():\n    return 7\n\n"
            "def caller():\n    return same_file_target()\n\n"
            "def dead_top_level():\n    return 8\n\n"
            "def self_recursive(n):\n    return 0 if n <= 0 else self_recursive(n - 1)\n\n"
            "class DeadClass:\n"
            "    def make(self) -> DeadClass:\n        return self\n"
            "    def _dead_private(self):\n        return 9\n"
            "    def _used_private(self):\n        return 10\n"
            "    def call_private(self):\n        return self._used_private()\n"
        ),
    )
    _write_text(
        repo / "src" / "pkg" / "consumer.py",
        "from pkg.exports import caller, cross_file_target\n\ndef entry():\n    return (caller(), cross_file_target())\n",
    )
    _write_text(
        repo / "src" / "pkg" / "runner.py",
        "from pkg.consumer import entry\nRESULT = entry()\n",
    )

    violations = mod.check_dead_code(repo, legacy_unused=(), strict_no_stale=True)
    assert len(violations) == 4
    joined = "\n".join(violations)
    assert "UNUSED SYMBOL: src/pkg/exports.py:" in joined
    assert "DeadClass is never referenced under src/." in joined
    assert "DeadClass._dead_private is never referenced under src/." in joined
    assert "dead_top_level is never referenced under src/." in joined
    assert "self_recursive is never referenced under src/." in joined

    allowlist = (
        ("src/pkg/exports.py", "DeadClass"),
        ("src/pkg/exports.py", "DeadClass._dead_private"),
        ("src/pkg/exports.py", "dead_top_level"),
        ("src/pkg/exports.py", "self_recursive"),
    )
    assert mod.check_dead_code(repo, legacy_unused=allowlist, strict_no_stale=True) == []

    stale = mod.check_dead_code(
        repo,
        legacy_unused=(*allowlist, ("src/pkg/exports.py", "now_used")),
        strict_no_stale=True,
    )
    assert stale == [
        "STALE UNUSED SYMBOL ALLOWLIST: src/pkg/exports.py: now_used is now referenced or removed. "
        "Remove it from LEGACY_UNUSED_SYMBOLS in tools/check_dead_code.py."
    ]
    assert (
        mod.check_dead_code(
            repo,
            legacy_unused=(*allowlist, ("src/pkg/exports.py", "now_used")),
            strict_no_stale=False,
        )
        == []
    )


def test_dead_code_symlink_syntax_error_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_tool("_essay_writer_check_dead_code", "check_dead_code.py")

    outside = tmp_path / "outside"
    outside.mkdir()
    symlink_root = tmp_path / "sym_root"
    symlink_root.mkdir()
    (symlink_root / "src").symlink_to(outside, target_is_directory=True)
    assert mod.check_dead_code(symlink_root, legacy_unused=(), strict_no_stale=True) == [
        "SYMLINK VIOLATION: src (symlinks under src/ are forbidden; replace with a real directory)"
    ]

    bad_syntax = tmp_path / "bad_syntax"
    _write_text(bad_syntax / "src" / "pkg" / "broken.py", "class Broken(:\n")
    syntax_violations = mod.check_dead_code(bad_syntax, legacy_unused=(), strict_no_stale=True)
    assert len(syntax_violations) == 1
    assert syntax_violations[0].startswith("SYNTAX ERROR: src/pkg/broken.py:")

    assert mod.main(["--root", str(REPO)]) == 0
    ok_out = capsys.readouterr()
    assert (
        f"dead code ok ({len(mod.LEGACY_UNUSED_SYMBOLS)} legacy unused symbols, 0 new)"
        in ok_out.out
    )
    assert ok_out.err == ""

    assert mod.main(["--root", str(bad_syntax)]) == 1
    err_out = capsys.readouterr()
    assert err_out.out == ""
    assert "SYNTAX ERROR: src/pkg/broken.py:" in err_out.err


def test_live_repo_passes_strict_complexity_ratchet() -> None:
    mod = _load_tool("_essay_writer_check_complexity", "check_complexity.py")

    assert mod.MAX_COMPLEXITY == 20
    assert mod.MAX_STATEMENTS == 80
    assert mod.MAX_NESTED_TERNARIES == 0
    assert mod.LEGACY_COMPLEX_FUNCTIONS
    assert mod.LEGACY_LONG_FUNCTIONS
    assert mod.LEGACY_NESTED_TERNARIES == {}
    assert list(mod.LEGACY_COMPLEX_FUNCTIONS) == sorted(mod.LEGACY_COMPLEX_FUNCTIONS)
    assert list(mod.LEGACY_LONG_FUNCTIONS) == sorted(mod.LEGACY_LONG_FUNCTIONS)
    assert all(c > mod.MAX_COMPLEXITY for c in mod.LEGACY_COMPLEX_FUNCTIONS.values())
    assert all(s > mod.MAX_STATEMENTS for s in mod.LEGACY_LONG_FUNCTIONS.values())
    assert mod.check_complexity(REPO, strict_no_stale=True) == []


def test_complexity_counts_branches_nested_scopes_and_skips_docstring(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_complexity", "check_complexity.py")
    repo = tmp_path / "repo"
    _write_text(
        repo / "src" / "pkg" / "sample.py",
        (
            "async def branched(items, a, b, c):\n"
            '    """Summary docstring."""\n'
            "    total = 0\n"
            "    if a and b or c:\n"
            "        total += 1 if a else 0\n"
            "    async for item in items:\n"
            "        total += item\n"
            "    for x in [i for i in range(3) if i > 0]:\n"
            "        total += x\n"
            "    while total < 0:\n"
            "        try:\n"
            "            match total:\n"
            "                case 1:\n"
            "                    total += 1\n"
            "                case _:\n"
            "                    total += 2\n"
            "        except ValueError:\n"
            "            pass\n"
            "    def inner(v):\n"
            "        if v:\n"
            "            if v > 1:\n"
            "                return 2\n"
            "            return 1\n"
            "        return 0\n"
            "    return total + inner(1)\n"
            "\n"
            "def doc_only():\n"
            '    """Only a docstring."""\n'
            "\n"
            "def dup():\n"
            "    return 1\n"
            "\n"
            "def dup():\n"
            "    if True:\n"
            "        return 2\n"
            "    return 3\n"
            "\n"
            "class Box:\n"
            "    def method(self, x):\n"
            "        return 1 if x else 2\n"
        ),
    )

    violations = mod.check_complexity(
        repo,
        max_complexity=2,
        max_statements=2,
        legacy_complex={},
        legacy_long={},
        legacy_nested_ternaries={},
        strict_no_stale=True,
    )
    joined = "\n".join(violations)
    assert "COMPLEX FUNCTION: src/pkg/sample.py:1: branched has complexity 12 (max 2)." in joined
    assert "LONG FUNCTION: src/pkg/sample.py:1: branched has statements 15 (max 2)." in joined
    assert (
        "COMPLEX FUNCTION: src/pkg/sample.py:19: branched.<locals>.inner has complexity 3 (max 2)."
        in joined
    )
    assert (
        "LONG FUNCTION: src/pkg/sample.py:19: branched.<locals>.inner has statements 5 (max 2)."
        in joined
    )
    assert "doc_only" not in joined
    assert "dup#2" in joined
    assert "LONG FUNCTION: src/pkg/sample.py:33: dup#2 has statements 3 (max 2)." in joined
    assert "Box.method" not in joined


def test_complexity_and_length_legacy_ratchets(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_complexity", "check_complexity.py")
    repo = tmp_path / "repo"

    def _make_fn(branches: int, extra_stmts: int = 0) -> str:
        lines = ["def target(x):"]
        for i in range(branches):
            lines.append(f"    if x == {i}:")
            lines.append(f"        x += {i}")
        for i in range(extra_stmts):
            lines.append(f"    v_{i} = {i}")
        lines.append("    return x")
        return "\n".join(lines) + "\n"

    target = repo / "src" / "pkg" / "mod.py"
    _write_text(target, _make_fn(21))
    assert (
        mod.check_complexity(
            repo,
            legacy_complex={("src/pkg/mod.py", "target"): 22},
            legacy_long={},
            legacy_nested_ternaries={},
            strict_no_stale=True,
        )
        == []
    )

    _write_text(target, _make_fn(22))
    grew = mod.check_complexity(
        repo,
        legacy_complex={("src/pkg/mod.py", "target"): 22},
        legacy_long={},
        legacy_nested_ternaries={},
        strict_no_stale=True,
    )
    assert len(grew) == 1
    assert grew[0].startswith(
        "OVERSIZED LEGACY COMPLEXITY: src/pkg/mod.py:1: target has complexity 23 (ceiling 22; grew by 1)."
    )

    _write_text(target, _make_fn(20))
    shrunk = mod.check_complexity(
        repo,
        legacy_complex={("src/pkg/mod.py", "target"): 22},
        legacy_long={},
        legacy_nested_ternaries={},
        strict_no_stale=True,
    )
    assert len(shrunk) == 1
    assert shrunk[0].startswith(
        "STALE LEGACY COMPLEXITY: src/pkg/mod.py:1: target now has complexity 21 (ceiling 22)."
    )
    assert (
        mod.check_complexity(
            repo,
            legacy_complex={("src/pkg/mod.py", "target"): 22},
            legacy_long={},
            legacy_nested_ternaries={},
            strict_no_stale=False,
        )
        == []
    )

    _write_text(target, _make_fn(1))
    under = mod.check_complexity(
        repo,
        legacy_complex={("src/pkg/mod.py", "target"): 22},
        legacy_long={},
        legacy_nested_ternaries={},
        strict_no_stale=True,
    )
    assert len(under) == 1
    assert under[0].startswith(
        "STALE LEGACY COMPLEXITY: src/pkg/mod.py:1: target now has complexity 2 (<= 20)."
    )

    invalid_and_missing = mod.check_complexity(
        repo,
        legacy_complex={
            ("src/pkg/mod.py", "target"): 20,
            ("src/pkg/gone.py", "missing_fn"): 25,
        },
        legacy_long={},
        legacy_nested_ternaries={},
        strict_no_stale=True,
    )
    assert any(
        line.startswith("INVALID LEGACY COMPLEXITY: src/pkg/mod.py: target (ceiling 20 <= 20;")
        for line in invalid_and_missing
    )
    assert any(
        line.startswith(
            "STALE LEGACY COMPLEXITY: src/pkg/gone.py: missing_fn does not match an active function"
        )
        for line in invalid_and_missing
    )

    _write_text(target, _make_fn(0, extra_stmts=85))
    assert (
        mod.check_complexity(
            repo,
            legacy_complex={},
            legacy_long={("src/pkg/mod.py", "target"): 86},
            legacy_nested_ternaries={},
            strict_no_stale=True,
        )
        == []
    )

    _write_text(target, _make_fn(0, extra_stmts=86))
    grew_long = mod.check_complexity(
        repo,
        legacy_complex={},
        legacy_long={("src/pkg/mod.py", "target"): 86},
        legacy_nested_ternaries={},
        strict_no_stale=True,
    )
    assert len(grew_long) == 1
    assert grew_long[0].startswith(
        "OVERSIZED LEGACY LENGTH: src/pkg/mod.py:1: target has statements 87 (ceiling 86; grew by 1)."
    )

    _write_text(target, _make_fn(0, extra_stmts=84))
    shrunk_long = mod.check_complexity(
        repo,
        legacy_complex={},
        legacy_long={("src/pkg/mod.py", "target"): 86},
        legacy_nested_ternaries={},
        strict_no_stale=True,
    )
    assert len(shrunk_long) == 1
    assert shrunk_long[0].startswith(
        "STALE LEGACY LENGTH: src/pkg/mod.py:1: target now has statements 85 (ceiling 86)."
    )

    _write_text(target, _make_fn(0, extra_stmts=5))
    invalid_and_missing_long = mod.check_complexity(
        repo,
        legacy_complex={},
        legacy_long={
            ("src/pkg/mod.py", "target"): 80,
            ("src/pkg/gone.py", "old_long"): 95,
        },
        legacy_nested_ternaries={},
        strict_no_stale=True,
    )
    assert any(
        line.startswith("INVALID LEGACY LENGTH: src/pkg/mod.py: target (ceiling 80 <= 80;")
        for line in invalid_and_missing_long
    )
    assert any(
        line.startswith(
            "STALE LEGACY LENGTH: src/pkg/gone.py: old_long does not match an active function"
        )
        for line in invalid_and_missing_long
    )


def test_nested_ternary_detection_positions_and_simple_ternary(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_complexity", "check_complexity.py")
    repo = tmp_path / "repo"

    _write_text(repo / "src" / "pkg" / "simple.py", "def pick(x):\n    return 1 if x else 2\n")
    _write_text(
        repo / "src" / "pkg" / "orelse.py",
        "VALUE = 1 if True else 2 if False else 3\n",
    )
    _write_text(
        repo / "src" / "pkg" / "body.py",
        "class Box:\n    attr = (1 if True else 2) if False else 3\n",
    )
    _write_text(
        repo / "src" / "pkg" / "test_expr.py",
        "items = [1 if (True if False else True) else 2 for _ in range(1)]\n",
    )
    _write_text(
        repo / "src" / "pkg" / "in_lambda.py",
        "fn = lambda a, b, c: a if b else c if a else 0\n",
    )
    _write_text(
        repo / "src" / "pkg" / "in_fn.py",
        "def choose(a, b, c):\n    return a if b else c if a else 0\n",
    )

    violations = mod.check_complexity(
        repo,
        legacy_complex={},
        legacy_long={},
        legacy_nested_ternaries={},
        strict_no_stale=True,
    )
    assert len(violations) == 5
    joined = "\n".join(violations)
    assert "simple.py" not in joined
    for expected in (
        "NESTED TERNARY: src/pkg/orelse.py:1: file has 1 nested ternary expression(s) (max 0).",
        "NESTED TERNARY: src/pkg/body.py:2: file has 1 nested ternary expression(s) (max 0).",
        "NESTED TERNARY: src/pkg/test_expr.py:1: file has 1 nested ternary expression(s) (max 0).",
        "NESTED TERNARY: src/pkg/in_lambda.py:1: file has 1 nested ternary expression(s) (max 0).",
        "NESTED TERNARY: src/pkg/in_fn.py:2: file has 1 nested ternary expression(s) (max 0).",
    ):
        assert expected in joined


def test_nested_ternary_legacy_ratchet(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_complexity", "check_complexity.py")
    repo = tmp_path / "repo"
    target = repo / "src" / "pkg" / "legacy.py"
    rel = "src/pkg/legacy.py"

    _write_text(
        target,
        "A = 1 if True else 2 if False else 3\nB = (1 if True else 2) if False else 3\n",
    )
    assert (
        mod.check_complexity(
            repo,
            legacy_complex={},
            legacy_long={},
            legacy_nested_ternaries={rel: 2},
            strict_no_stale=True,
        )
        == []
    )

    _write_text(
        target,
        "A = 1 if True else 2 if False else 3\n"
        "B = (1 if True else 2) if False else 3\n"
        "C = 1 if (True if False else True) else 2\n",
    )
    grew = mod.check_complexity(
        repo,
        legacy_complex={},
        legacy_long={},
        legacy_nested_ternaries={rel: 2},
        strict_no_stale=True,
    )
    assert len(grew) == 1
    assert grew[0].startswith(
        "OVERSIZED LEGACY NESTED TERNARIES: src/pkg/legacy.py:1: file has 3 "
        "nested ternary expression(s) (ceiling 2; grew by 1)."
    )

    _write_text(target, "A = 1 if True else 2 if False else 3\n")
    shrunk = mod.check_complexity(
        repo,
        legacy_complex={},
        legacy_long={},
        legacy_nested_ternaries={rel: 2},
        strict_no_stale=True,
    )
    assert len(shrunk) == 1
    assert shrunk[0].startswith(
        "STALE LEGACY NESTED TERNARIES: src/pkg/legacy.py:1: file now has 1 "
        "nested ternary expression(s) (ceiling 2)."
    )
    assert f"Lower LEGACY_NESTED_TERNARIES[{rel!r}] to 1 in tools/check_complexity.py." in shrunk[0]
    assert (
        mod.check_complexity(
            repo,
            legacy_complex={},
            legacy_long={},
            legacy_nested_ternaries={rel: 2},
            strict_no_stale=False,
        )
        == []
    )

    _write_text(target, "A = 1 if True else 2\n")
    dropped_to_zero = mod.check_complexity(
        repo,
        legacy_complex={},
        legacy_long={},
        legacy_nested_ternaries={rel: 2},
        strict_no_stale=True,
    )
    assert len(dropped_to_zero) == 1
    assert dropped_to_zero[0].startswith(
        "STALE LEGACY NESTED TERNARIES: src/pkg/legacy.py: file now has 0 "
        "nested ternary expression(s) (<= 0)."
    )
    assert (
        "Remove its entry from LEGACY_NESTED_TERNARIES in tools/check_complexity.py."
        in dropped_to_zero[0]
    )

    invalid_and_missing = mod.check_complexity(
        repo,
        legacy_complex={},
        legacy_long={},
        legacy_nested_ternaries={
            rel: 0,
            "src/pkg/gone.py": 2,
        },
        strict_no_stale=True,
    )
    assert any(
        line.startswith("INVALID LEGACY NESTED TERNARIES: src/pkg/legacy.py (ceiling 0 <= 0;")
        and "remove it from LEGACY_NESTED_TERNARIES in tools/check_complexity.py" in line
        for line in invalid_and_missing
    )
    assert any(
        line.startswith(
            "STALE LEGACY NESTED TERNARIES: src/pkg/gone.py: does not match an active file"
        )
        and "Remove its entry from LEGACY_NESTED_TERNARIES in tools/check_complexity.py." in line
        for line in invalid_and_missing
    )


def test_complexity_symlink_syntax_error_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_tool("_essay_writer_check_complexity", "check_complexity.py")

    outside = tmp_path / "outside"
    outside.mkdir()
    symlink_root = tmp_path / "sym_root"
    symlink_root.mkdir()
    (symlink_root / "src").symlink_to(outside, target_is_directory=True)
    assert mod.check_complexity(
        symlink_root,
        legacy_complex={},
        legacy_long={},
        legacy_nested_ternaries={},
        strict_no_stale=True,
    ) == [
        "SYMLINK VIOLATION: src (symlinks under src/ are forbidden; replace with a real directory)"
    ]

    bad_syntax = tmp_path / "bad_syntax"
    _write_text(bad_syntax / "src" / "pkg" / "broken.py", "def broken(:\n")
    syntax_violations = mod.check_complexity(
        bad_syntax,
        legacy_complex={},
        legacy_long={},
        legacy_nested_ternaries={},
        strict_no_stale=True,
    )
    assert len(syntax_violations) == 1
    assert syntax_violations[0].startswith("SYNTAX ERROR: src/pkg/broken.py:")

    assert mod.main(["--root", str(REPO)]) == 0
    ok_out = capsys.readouterr()
    assert (
        f"complexity ok (max {mod.MAX_COMPLEXITY} complexity, max {mod.MAX_STATEMENTS} statements, "
        f"max {mod.MAX_NESTED_TERNARIES} nested ternaries, "
        f"{len(mod.LEGACY_COMPLEX_FUNCTIONS)} legacy complex, "
        f"{len(mod.LEGACY_LONG_FUNCTIONS)} legacy long, "
        f"{len(mod.LEGACY_NESTED_TERNARIES)} legacy nested-ternary files)" in ok_out.out
    )
    assert ok_out.err == ""

    assert mod.main(["--root", str(bad_syntax)]) == 1
    err_out = capsys.readouterr()
    assert err_out.out == ""
    assert "SYNTAX ERROR: src/pkg/broken.py:" in err_out.err


def test_run_gates_and_ci_wire_anti_bloat_ratchets() -> None:
    run_gates = _load_tool("_essay_writer_run_gates_ab", "run_gates.py")
    steps = list(run_gates.FAST_STEPS)
    assert steps.index("duplicates") == steps.index("file_sizes") + 1
    assert steps.index("dead_code") == steps.index("duplicates") + 1
    assert steps.index("complexity") == steps.index("dead_code") + 1

    ci_text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert ci_text.count("python tools/check_duplicates.py") == 1
    assert ci_text.count("python tools/check_dead_code.py") == 1
    assert ci_text.count("python tools/check_complexity.py") == 1
    assert ci_text.index("python tools/check_file_sizes.py") < ci_text.index(
        "python tools/check_duplicates.py"
    )
    assert ci_text.index("python tools/check_duplicates.py") < ci_text.index(
        "python tools/check_dead_code.py"
    )
    assert ci_text.index("python tools/check_dead_code.py") < ci_text.index(
        "python tools/check_complexity.py"
    )
