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

    assert dup_mod.LEGACY_DUPLICATE_GROUPS
    assert len(dup_mod.LEGACY_DUPLICATE_GROUPS) <= 25
    assert dup_mod.check_duplicates(REPO, strict_no_stale=True) == []

    assert dead_mod.LEGACY_UNUSED_SYMBOLS
    assert len(dead_mod.LEGACY_UNUSED_SYMBOLS) <= 100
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
        f"duplicates ok ({len(mod.LEGACY_DUPLICATE_GROUPS)} legacy duplicate groups, 0 new)"
        in ok_out.out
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


def test_run_gates_and_ci_wire_anti_bloat_ratchets() -> None:
    run_gates = _load_tool("_essay_writer_run_gates_ab", "run_gates.py")
    steps = list(run_gates.FAST_STEPS)
    assert steps.index("duplicates") == steps.index("file_sizes") + 1
    assert steps.index("dead_code") == steps.index("duplicates") + 1

    ci_text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert ci_text.count("python tools/check_duplicates.py") == 1
    assert ci_text.count("python tools/check_dead_code.py") == 1
    assert ci_text.index("python tools/check_file_sizes.py") < ci_text.index(
        "python tools/check_duplicates.py"
    )
    assert ci_text.index("python tools/check_duplicates.py") < ci_text.index(
        "python tools/check_dead_code.py"
    )
