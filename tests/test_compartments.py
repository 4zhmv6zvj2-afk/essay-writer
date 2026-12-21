"""Contract tests for the deterministic compartment boundary linter."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]
TOOL_PATH = REPO / "tools" / "check_compartments.py"


def _load_linter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_compartments", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_minimal_tree(root: Path) -> None:
    _write(root / "src" / "essay_writer" / "__init__.py", "")
    _write(root / "src" / "essay_writer" / "install" / "__init__.py", "")
    _write(root / "src" / "essay_writer" / "install" / "host_env.py", "")
    _write(root / "src" / "essay_writer" / "install" / "antigravity_plugin.py", "")
    _write(root / "src" / "essay_writer" / "install" / "first_run_host.py", "")
    _write(root / "src" / "essay_writer" / "install" / "dsh_plugin" / "__init__.py", "")
    _write(root / "src" / "essay_writer" / "engine" / "__init__.py", "")
    _write(root / "src" / "essay_writer" / "domain" / "__init__.py", "")


def test_live_repo_passes_strict_compartment_checks() -> None:
    linter = _load_linter()
    assert linter.check_compartments(REPO, strict_no_stale=True) == []
    host_comps = {"install/dsh_plugin", "install/antigravity_plugin", "install/first_run_host"}
    for comp in host_comps:
        assert linter.ALLOWED_COMPARTMENT_EDGES[comp].isdisjoint(host_comps)


def test_cross_border_imports_caught_at_module_function_and_type_checking_scopes(
    tmp_path: Path,
) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(
        tmp_path / "src" / "essay_writer" / "domain" / "bad_top.py",
        "import essay_writer.engine\n",
    )
    _write(
        tmp_path / "src" / "essay_writer" / "domain" / "bad_fn.py",
        "def run() -> None:\n    from .. import engine\n",
    )
    _write(
        tmp_path / "src" / "essay_writer" / "domain" / "bad_tc.py",
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from essay_writer import engine\n",
    )
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    cross = [line for line in violations if line.startswith("CROSS-BORDER IMPORT:")]
    assert any("bad_top.py:1: domain -> engine" in line for line in cross)
    assert any("bad_fn.py:2: domain -> engine" in line for line in cross)
    assert any("bad_tc.py:3: domain -> engine" in line for line in cross)


def test_unlisted_packages_subpackages_and_root_modules_fail(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(tmp_path / "src" / "surprise_pkg" / "__init__.py", "")
    _write(tmp_path / "src" / "essay_writer" / "surprise_sub" / "__init__.py", "")
    _write(tmp_path / "src" / "essay_writer" / "surprise_mod.py", "")
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    assert any(
        "UNKNOWN TOP-LEVEL PACKAGE:" in line and "surprise_pkg" in line for line in violations
    )
    assert any("UNKNOWN SUBPACKAGE:" in line and "surprise_sub" in line for line in violations)
    assert any("UNLISTED ROOT MODULE:" in line and "surprise_mod.py" in line for line in violations)


def test_host_quarantine_and_external_install_seam_violations(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(
        tmp_path / "src" / "essay_writer" / "engine" / "bad_dsh.py",
        "from essay_writer.install import dsh_plugin\n",
    )
    _write(
        tmp_path / "src" / "essay_writer" / "engine" / "bad_seam.py",
        "from essay_writer.install.host_env import serving_interpreter\n",
    )
    _write(
        tmp_path / "src" / "essay_writer" / "install" / "antigravity_plugin.py",
        "from essay_writer.install import dsh_plugin\n",
    )
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    assert any(
        line.startswith("CROSS-BORDER IMPORT:")
        and "bad_dsh.py" in line
        and "install/dsh_plugin" in line
        for line in violations
    )
    assert any(
        line.startswith("HOST QUARANTINE VIOLATION:") and "bad_dsh.py" in line
        for line in violations
    )
    assert any(
        line.startswith("HOST QUARANTINE VIOLATION:") and "antigravity_plugin.py" in line
        for line in violations
    )
    assert any(
        line.startswith("CROSS-BORDER IMPORT:")
        and "antigravity_plugin.py" in line
        and "install/antigravity_plugin -> install/dsh_plugin" in line
        for line in violations
    )
    assert any(
        line.startswith("INSTALL SEAM VIOLATION:") and "bad_seam.py" in line and "host_env" in line
        for line in violations
    )


def test_dynamic_import_backdoors_caught_while_find_spec_allowed(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(
        tmp_path / "src" / "essay_writer" / "engine" / "dyn.py",
        (
            "import importlib, importlib.util\n"
            "importlib.util.find_spec('pip')\n"
            "__import__('os')\n"
            "importlib.import_module('json')\n"
            "importlib.util.spec_from_file_location('x', 'x.py')\n"
            "importlib.util.module_from_spec(object())\n"
        ),
    )
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    backdoors = [line for line in violations if line.startswith("DYNAMIC IMPORT BACKDOOR:")]
    assert len(backdoors) == 4
    assert all("find_spec" not in line for line in backdoors)


def test_js_ts_location_lock_and_ui_host_neutrality(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(tmp_path / "src" / "essay_writer" / "engine" / "stray.js", "export const x = 1;\n")
    _write(tmp_path / "src" / "essay_ui" / "leak.py", "LABEL = 'DeepSeek mode'\n")
    _write(tmp_path / "ui" / "sources" / "src" / "leak.ts", "export const host = 'dsh';\n")
    _write(tmp_path / "ui" / "sources" / "src" / "cordis.css", "/* cordis */\n")
    _write(tmp_path / "ui" / "sources" / "src" / "grok.html", "<p>grok</p>\n")
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    assert any(
        line == "JS/TS LOCATION VIOLATION: src/essay_writer/engine/stray.js" for line in violations
    )
    assert any(
        line.startswith("UI HOST-NEUTRALITY VIOLATION: src/essay_ui/leak.py:1:")
        for line in violations
    )
    assert any(
        line.startswith("UI HOST-NEUTRALITY VIOLATION: ui/sources/src/leak.ts:1:")
        for line in violations
    )
    assert any(
        line.startswith("UI HOST-NEUTRALITY VIOLATION: ui/sources/src/cordis.css:1:")
        for line in violations
    )
    assert any(
        line.startswith("UI HOST-NEUTRALITY VIOLATION: ui/sources/src/grok.html:1:")
        for line in violations
    )


def test_cli_check_and_print_matrix(capsys: pytest.CaptureFixture[str]) -> None:
    linter = _load_linter()
    assert linter.main(["--root", str(REPO)]) == 0
    assert "compartments ok" in capsys.readouterr().out
    assert linter.main(["--print-matrix"]) == 0
    matrix = capsys.readouterr().out
    assert "Compartment edge matrix" in matrix
    assert "install/dsh_plugin" in matrix
    assert "External install(core) seams:" in matrix
