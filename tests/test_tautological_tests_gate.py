"""Contract tests for the tautological-test gate (tools/check_tautological_tests.py)."""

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


def _write_sample(repo: Path, stem: str, content: str) -> Path:
    path = repo / "tests" / f"test_{stem}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_live_repo_passes_tautological_tests_gate(
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = _load_tool("_essay_writer_check_tautological", "check_tautological_tests.py")
    violations, py_tests, py_files, js_tests, js_files = mod.check_tautological_tests(REPO)
    assert violations == []
    assert py_tests >= 3000
    assert py_files >= 250
    assert js_tests >= 40
    assert js_files >= 2

    assert mod.main(["--root", str(REPO)]) == 0
    captured = capsys.readouterr()
    assert f"tautological tests ok ({py_tests} Python tests across {py_files} files" in captured.out
    assert captured.err == ""


def test_detects_missing_and_conditional_only_assertions(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_tautological", "check_tautological_tests.py")
    repo = tmp_path / "repo"
    _write_sample(
        repo,
        "missing",
        (
            "def test_does_nothing() -> None:\n"
            "    value = 1 + 1\n"
            "    _ = value\n"
            "\n"
            "def test_only_dynamic_loop(items) -> None:\n"
            "    for item in items:\n"
            "        assert item > 0\n"
            "\n"
            "def test_only_one_sided_if(flag) -> None:\n"
            "    if flag:\n"
            "        assert flag is True\n"
        ),
    )

    violations, py_tests, _py_files, _js_tests, _js_files = mod.check_tautological_tests(repo)
    assert py_tests == 3
    assert any(v.startswith("NO ASSERTION:") and "test_does_nothing" in v for v in violations)
    assert any(
        v.startswith("CONDITIONAL OR VACUOUS LOOP ONLY:") and "test_only_dynamic_loop" in v
        for v in violations
    )
    assert any(
        v.startswith("CONDITIONAL OR VACUOUS LOOP ONLY:") and "test_only_one_sided_if" in v
        for v in violations
    )


def test_detects_constant_self_compare_boolean_and_vacuous_tautologies(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_tautological", "check_tautological_tests.py")
    repo = tmp_path / "repo"
    _write_sample(
        repo,
        "tautologies",
        (
            "def _helper() -> bool:\n"
            "    return False\n"
            "\n"
            "def test_bad_asserts(x, items, text) -> None:\n"
            "    assert True\n"
            '    assert (x == 1, "forgot comma makes a truthy tuple")\n'
            "    assert (item > 0 for item in items)\n"
            "    assert _helper\n"
            "    assert x == x\n"
            "    assert not (x != x)\n"
            "    assert x == 1 and x == x\n"
            "    assert x or True\n"
            "    assert x == 1 or x != 1\n"
            "    assert (x == 1 if x else True)\n"
            "    assert x in (True, False)\n"
            "    assert isinstance(x, object)\n"
            "    assert len(items) >= 0\n"
            '    assert "" in text\n'
            '    assert text.startswith("")\n'
        ),
    )

    violations, _py_tests, _py_files, _js_tests, _js_files = mod.check_tautological_tests(repo)
    prefixes = [v.split(":", 1)[0] for v in violations]
    assert prefixes.count("CONSTANT ASSERT") == 4
    assert prefixes.count("SELF COMPARISON") == 3
    assert prefixes.count("BOOLEAN TAUTOLOGY") == 5
    assert prefixes.count("VACUOUS COMPARISON") == 3


def test_detects_swallowed_raises_unreachable_duplicate_parametrize_and_bare(
    tmp_path: Path,
) -> None:
    mod = _load_tool("_essay_writer_check_tautological", "check_tautological_tests.py")
    repo = tmp_path / "repo"
    _write_sample(
        repo,
        "structural",
        (
            "import pytest\n"
            "\n"
            "def test_swallowed(x) -> None:\n"
            "    try:\n"
            "        assert x == 1\n"
            "    except Exception:\n"
            "        pass\n"
            "\n"
            "def test_overbroad_and_inner_assert(fn) -> None:\n"
            "    with pytest.raises(Exception):\n"
            "        fn()\n"
            "        assert fn() == 1\n"
            "\n"
            "def test_unreachable_and_bare(mock_obj, x) -> None:\n"
            "    x == 1\n"
            "    mock_obj.assert_called_once\n"
            "    assert x == 1\n"
            "    return\n"
            "    assert x == 2\n"
            "\n"
            '@pytest.mark.parametrize("val", [])\n'
            "def test_empty_param(val) -> None:\n"
            "    assert val == 1\n"
            "\n"
            "def test_dup() -> None:\n"
            "    assert 1 == 2\n"
            "\n"
            "def test_dup() -> None:\n"
            "    assert 1 == 2\n"
        ),
    )

    violations, _py_tests, _py_files, _js_tests, _js_files = mod.check_tautological_tests(repo)
    kinds = {v.split(":", 1)[0] for v in violations}
    assert {
        "SWALLOWED ASSERTION",
        "OVERBROAD RAISES",
        "ASSERT INSIDE RAISES",
        "UNREACHABLE CODE",
        "BARE STATEMENT",
        "EMPTY PARAMETRIZE",
        "DUPLICATE TEST NAME",
    } <= kinds


def test_allows_valid_patterns_helpers_async_workers_and_js(tmp_path: Path) -> None:
    mod = _load_tool("_essay_writer_check_tautological", "check_tautological_tests.py")
    repo = tmp_path / "repo"
    _write_sample(
        repo,
        "valid",
        (
            "import anyio\n"
            "import pytest\n"
            "\n"
            "CASES = (1, 2)\n"
            "GROUPS = {'a': ('x', 'y')}\n"
            "\n"
            "def _check_positive(val: int) -> None:\n"
            "    assert val > 0\n"
            "\n"
            "def test_uses_helper() -> None:\n"
            "    _check_positive(3)\n"
            "\n"
            "def test_uses_anyio() -> None:\n"
            "    async def _run() -> None:\n"
            "        assert 2 + 2 == 4\n"
            "    anyio.run(_run)\n"
            "\n"
            "def test_literal_loops() -> None:\n"
            "    for case in CASES:\n"
            "        assert case > 0\n"
            "\n"
            "def test_dict_literal_loops() -> None:\n"
            "    for _k, vals in GROUPS.items():\n"
            "        for v in vals:\n"
            "            assert v\n"
            "\n"
            "def test_worker_error_capture(fn) -> None:\n"
            "    errors: list[BaseException] = []\n"
            "    try:\n"
            "        assert fn() == 1\n"
            "    except BaseException as exc:\n"
            "        errors.append(exc)\n"
            "    assert errors == []\n"
            "\n"
            "def test_raises_with_match(fn) -> None:\n"
            '    with pytest.raises(Exception, match="boom"):\n'
            "        fn()\n"
            "\n"
            "def test_guarded_dynamic_loop(items) -> None:\n"
            "    assert items\n"
            "    for item in items:\n"
            "        assert item > 0\n"
        ),
    )
    js_path = repo / "tests" / "dsh_sample.test.mjs"
    js_path.write_text(
        'test("ok", () => {\n  assert.strictEqual(1 + 1, 2);\n});\n',
        encoding="utf-8",
    )

    violations, py_tests, py_files, js_tests, js_files = mod.check_tautological_tests(repo)
    assert violations == []
    assert py_tests == 7
    assert py_files == 1
    assert js_tests == 1
    assert js_files == 1


def test_detects_js_tautology_symlink_and_syntax_error_and_cli_exit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = _load_tool("_essay_writer_check_tautological", "check_tautological_tests.py")

    js_repo = tmp_path / "js_repo"
    (js_repo / "tests").mkdir(parents=True)
    (js_repo / "tests" / "dsh_bad.test.mjs").write_text(
        'test("empty", () => {\n  const x = 1;\n});\n'
        'test("const", () => {\n  assert.ok(true);\n});\n',
        encoding="utf-8",
    )
    js_violations, _, _, js_tests, js_files = mod.check_tautological_tests(js_repo)
    assert js_tests == 2
    assert js_files == 1
    assert any(v.startswith("JS NO ASSERTION:") for v in js_violations)
    assert any(v.startswith("JS TAUTOLOGY:") for v in js_violations)

    bad_syntax = tmp_path / "bad_syntax"
    _write_sample(bad_syntax, "broken", "def test_broken(:\n")
    assert mod.main(["--root", str(bad_syntax)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "SYNTAX ERROR:" in captured.err

    outside = tmp_path / "outside"
    outside.mkdir()
    sym_root = tmp_path / "sym_root"
    sym_root.mkdir()
    (sym_root / "tests").symlink_to(outside, target_is_directory=True)
    sym_violations, *_ = mod.check_tautological_tests(sym_root)
    assert sym_violations == ["SYMLINK VIOLATION: tests (symlinks under tests/ are forbidden)"]


def test_run_gates_and_ci_wire_tautological_tests_gate() -> None:
    run_gates = _load_tool("_essay_writer_run_gates_tt", "run_gates.py")
    steps = list(run_gates.FAST_STEPS)
    assert "tautological_tests" in steps
    assert steps.index("tautological_tests") == steps.index("pin_audit") + 1
    assert steps.index("pytest") == steps.index("tautological_tests") + 1

    ci_text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert ci_text.count("python tools/check_tautological_tests.py") == 1
    assert ci_text.index("python tools/pin_audit.py --max-pins 18") < ci_text.index(
        "python tools/check_tautological_tests.py"
    )
