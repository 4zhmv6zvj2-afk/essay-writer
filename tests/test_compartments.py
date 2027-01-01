"""Contract tests for the deterministic compartment boundary linter."""

from __future__ import annotations

import functools
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]
TOOL_PATH = REPO / "tools" / "check_compartments.py"


@functools.lru_cache(maxsize=1)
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


@pytest.mark.parametrize("submodule", ["validation", "cli", "bundle", "market", "attach"])
def test_host_quarantine_blocks_dsh_plugin_submodules(tmp_path: Path, submodule: str) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(
        tmp_path / "src" / "essay_writer" / "install" / "dsh_plugin" / f"{submodule}.py",
        "",
    )
    _write(
        tmp_path / "src" / "essay_writer" / "engine" / "bad_sub.py",
        f"from essay_writer.install.dsh_plugin import {submodule}\n",
    )
    _write(
        tmp_path / "src" / "essay_writer" / "install" / "antigravity_plugin.py",
        f"from essay_writer.install.dsh_plugin.{submodule} import *\n",
    )
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    for filename in ("bad_sub.py", "antigravity_plugin.py"):
        assert any(
            line.startswith("HOST QUARANTINE VIOLATION:")
            and filename in line
            and f"essay_writer.install.dsh_plugin.{submodule}" in line
            for line in violations
        ), filename
        assert any(
            line.startswith("CROSS-BORDER IMPORT:")
            and filename in line
            and "install/dsh_plugin" in line
            for line in violations
        ), filename


def test_star_imports_and_bare_install_imports_caught(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(
        tmp_path / "src" / "essay_writer" / "engine" / "star_install.py",
        "from essay_writer.install import *\n",
    )
    _write(
        tmp_path / "src" / "essay_writer" / "engine" / "bare_install.py",
        "import essay_writer.install\n",
    )
    _write(
        tmp_path / "src" / "essay_writer" / "engine" / "from_bare_install.py",
        "from essay_writer import install\n",
    )
    _write(
        tmp_path / "src" / "essay_writer" / "install" / "first_run_host.py",
        "from . import *\n",
    )
    _write(
        tmp_path / "src" / "essay_writer" / "install" / "dsh_plugin" / "__init__.py",
        "from .. import *\n",
    )
    _write(
        tmp_path / "src" / "essay_writer" / "domain" / "star_root.py",
        "from essay_writer import *\n",
    )
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    for filename in (
        "star_install.py",
        "first_run_host.py",
        "dsh_plugin/__init__.py",
        "star_root.py",
    ):
        assert any(
            line.startswith("STAR IMPORT VIOLATION:") and filename in line for line in violations
        ), filename
    for filename in ("star_install.py", "bare_install.py", "from_bare_install.py"):
        assert any(
            line.startswith("INSTALL SEAM VIOLATION:") and filename in line for line in violations
        ), filename


def test_dynamic_import_backdoors_including_aliases_and_refs(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(
        tmp_path / "src" / "essay_writer" / "engine" / "dyn.py",
        (
            "import importlib, importlib.util\n"
            "from importlib import import_module as im\n"
            "importlib.util.find_spec('pip')\n"
            "__import__('os')\n"
            "importlib.import_module('json')\n"
            "importlib.util.spec_from_file_location('x', 'x.py')\n"
            "importlib.util.module_from_spec(object())\n"
            "f = importlib.import_module\n"
            "g = __import__\n"
            "im('sys')\n"
        ),
    )
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    backdoors = [line for line in violations if line.startswith("DYNAMIC IMPORT BACKDOOR:")]
    assert any("import import_module" in line for line in backdoors)
    assert any("reference .import_module" in line for line in backdoors)
    assert any("reference __import__" in line for line in backdoors)
    assert any("__import__(...)" in line for line in backdoors)
    assert any(".import_module(...)" in line for line in backdoors)
    assert any(".spec_from_file_location(...)" in line for line in backdoors)
    assert any(".module_from_spec(...)" in line for line in backdoors)
    assert all("find_spec" not in line for line in backdoors)


def test_js_ts_location_lock_extra_extensions_and_unpruned_build_dist(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(tmp_path / "src" / "essay_writer" / "engine" / "stray.js", "export const x = 1;\n")
    _write(tmp_path / "src" / "essay_writer" / "engine" / "view.jsx", "export const x = 1;\n")
    _write(tmp_path / "src" / "essay_writer" / "engine" / "mod.mts", "export const x = 1;\n")
    _write(tmp_path / "tests" / "helper.cts", "export const x = 1;\n")
    _write(tmp_path / "src" / "essay_writer" / "build" / "evil.py", "")
    _write(tmp_path / "src" / "essay_writer" / "engine" / "dist" / "stray.js", "export {};\n")
    _write(
        tmp_path / "src" / "essay_writer" / "engine" / "local-references" / "stray.js",
        "export {};\n",
    )
    _write(tmp_path / "ui" / "sources" / "src" / "build" / "leak.ts", "export const h = 'dsh';\n")
    _write(
        tmp_path / "ui" / "sources" / "src" / "local-references" / "leak.ts",
        "export const h = 'grok';\n",
    )
    _write(tmp_path / "build" / "ignored.js", "export {};\n")
    _write(tmp_path / "local-references" / "ignored.js", "export {};\n")
    _write(tmp_path / "ui" / "sources" / "node_modules" / "pkg" / "index.js", "export {};\n")

    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    for rel in (
        "src/essay_writer/engine/stray.js",
        "src/essay_writer/engine/view.jsx",
        "src/essay_writer/engine/mod.mts",
        "tests/helper.cts",
        "src/essay_writer/engine/dist/stray.js",
        "src/essay_writer/engine/local-references/stray.js",
    ):
        assert f"JS/TS LOCATION VIOLATION: {rel}" in violations
    assert any(
        "UNKNOWN SUBPACKAGE:" in line and "src/essay_writer/build/evil.py" in line
        for line in violations
    )
    assert any(
        line.startswith("UI HOST-NEUTRALITY VIOLATION: ui/sources/src/build/leak.ts:1:")
        for line in violations
    )
    assert any(
        line.startswith("UI HOST-NEUTRALITY VIOLATION: ui/sources/src/local-references/leak.ts:1:")
        for line in violations
    )
    assert all("build/ignored.js" not in line for line in violations)
    assert all("local-references/ignored.js" not in line for line in violations)
    assert all("node_modules" not in line for line in violations)


def test_ui_host_neutrality_catches_underscore_identifiers(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(tmp_path / "src" / "essay_ui" / "leak.py", "NAME = 'dsh_plugin'\n")
    _write(tmp_path / "ui" / "sources" / "src" / "leak.ts", "export const env = 'grok_home';\n")
    _write(tmp_path / "ui" / "sources" / "src" / "api.mts", "export const k = 'deepseek_api';\n")
    _write(tmp_path / "ui" / "sources" / "src" / "cordis.css", "/* cordis_ctx */\n")
    _write(tmp_path / "ui" / "sources" / "src" / "grok.html", "<p>grok</p>\n")
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    for rel in (
        "src/essay_ui/leak.py:1:",
        "ui/sources/src/leak.ts:1:",
        "ui/sources/src/api.mts:1:",
        "ui/sources/src/cordis.css:1:",
        "ui/sources/src/grok.html:1:",
    ):
        assert any(
            line.startswith(f"UI HOST-NEUTRALITY VIOLATION: {rel}") for line in violations
        ), rel


def test_symlink_directory_inside_src_is_reported(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    outside = tmp_path / "outside"
    _write(outside / "sneaky.py", "import essay_writer.engine\n")
    link = tmp_path / "src" / "essay_writer" / "domain" / "linked_dir"
    link.symlink_to(outside, target_is_directory=True)
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    assert "SYMLINK DIRECTORY VIOLATION: src/essay_writer/domain/linked_dir" in violations


def test_strict_no_stale_reports_stale_callers_and_seams(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    violations = linter.check_compartments(tmp_path, strict_no_stale=True)
    assert any(
        line == "STALE HOST CALLER: install/dsh_plugin: essay_writer.install.first_run"
        for line in violations
    )
    assert any(line == "STALE EXTERNAL INSTALL SEAM: mac_handoff" for line in violations)


def test_cli_check_and_print_matrix(capsys: pytest.CaptureFixture[str]) -> None:
    linter = _load_linter()
    assert linter.main(["--root", str(REPO)]) == 0
    assert "compartments ok" in capsys.readouterr().out
    assert linter.main(["--print-matrix"]) == 0
    matrix = capsys.readouterr().out
    assert "Compartment edge matrix" in matrix
    assert "install/dsh_plugin" in matrix
    assert "External install(core) seams:" in matrix


def test_atomic_write_guard_flags_direct_writes_and_allows_durable(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(
        tmp_path / "src" / "essay_writer" / "engine" / "bad.py",
        (
            "import os\n"
            "from pathlib import Path\n\n"
            "def bad(p: Path) -> None:\n"
            "    p.write_text('hi', encoding='utf-8')\n"
            "    p.write_bytes(b'hi')\n"
            "    os.replace('a', 'b')\n"
        ),
    )
    _write(
        tmp_path / "src" / "essay_writer" / "workspace" / "durable.py",
        (
            "import os\n"
            "from pathlib import Path\n\n"
            "def ok(p: Path) -> None:\n"
            "    p.write_text('x', encoding='utf-8')\n"
            "    p.write_bytes(b'x')\n"
            "    os.replace('a', 'b')\n"
        ),
    )
    _write(
        tmp_path / "src" / "essay_writer" / "_vendor" / "python_mcp_bootstrap.py",
        "def ok(p):\n    p.write_text('x', encoding='utf-8')\n",
    )
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    write_hits = [line for line in violations if line.startswith("DIRECT FILE WRITE VIOLATION:")]
    assert (
        "DIRECT FILE WRITE VIOLATION: src/essay_writer/engine/bad.py:5: "
        "write_text (use workspace/durable.py atomic helpers)"
    ) in write_hits
    assert (
        "DIRECT FILE WRITE VIOLATION: src/essay_writer/engine/bad.py:6: "
        "write_bytes (use workspace/durable.py atomic helpers)"
    ) in write_hits
    assert (
        "DIRECT FILE WRITE VIOLATION: src/essay_writer/engine/bad.py:7: "
        "os.replace (use workspace/durable.py atomic helpers)"
    ) in write_hits
    assert all("src/essay_writer/workspace/durable.py" not in line for line in write_hits)
    assert all("src/essay_writer/_vendor/" not in line for line in write_hits)


def test_atomic_write_allowlist_and_entry_modules_ratchet_when_stale(tmp_path: Path) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    violations = linter.check_compartments(tmp_path, strict_no_stale=True)
    for sub_rel, op in sorted(linter.ALLOWED_DIRECT_FILE_WRITES):
        assert f"STALE DIRECT FILE WRITE ALLOWLIST: {sub_rel}: {op}" in violations
    assert "STALE ENTRY MODULE: essay_writer.server" in violations
    assert "STALE ENTRY MODULE: essay_writer.__main__" in violations


def test_orphan_module_guard_flags_unimported_and_allows_imported_submodules(
    tmp_path: Path,
) -> None:
    linter = _load_linter()
    _seed_minimal_tree(tmp_path)
    _write(tmp_path / "src" / "essay_writer" / "engine" / "dead_orphan.py", "VALUE = 1\n")
    _write(tmp_path / "src" / "essay_writer" / "engine" / "used_helper.py", "VALUE = 2\n")
    _write(
        tmp_path / "src" / "essay_writer" / "server.py",
        "from essay_writer.engine.used_helper import VALUE\n",
    )
    violations = linter.check_compartments(tmp_path, strict_no_stale=False)
    orphan_hits = [line for line in violations if line.startswith("ORPHAN MODULE VIOLATION:")]
    assert (
        "ORPHAN MODULE VIOLATION: src/essay_writer/engine/dead_orphan.py "
        "(module is not imported anywhere under src/)"
    ) in orphan_hits
    assert all("used_helper.py" not in line for line in orphan_hits)
    assert all("engine/__init__.py" not in line for line in orphan_hits)
    assert all("server.py" not in line for line in orphan_hits)


def test_compartment_scc_ratchet_blocks_new_cycle_and_leaf_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    linter = _load_linter()
    assert len(linter.ALLOWED_COMPARTMENT_SCC_MEMBERS) == 15
    assert linter.MAX_COMPARTMENT_SCC_INTERNAL_EDGES == 85

    leaf_cycle = dict(linter.ALLOWED_COMPARTMENT_EDGES)
    leaf_cycle["camp_cite"] = frozenset({"citations"})
    monkeypatch.setattr(linter, "ALLOWED_COMPARTMENT_EDGES", leaf_cycle)
    leaf_violations = linter._check_matrix_structure(strict_no_stale=False)
    assert any(
        line.startswith("COMPARTMENT SCC VIOLATION:") and "camp_cite" in line
        for line in leaf_violations
    ), leaf_violations

    new_cycle = dict(linter.ALLOWED_COMPARTMENT_EDGES)
    new_cycle["camp_cite"] = frozenset({"domain"})
    monkeypatch.setattr(linter, "ALLOWED_COMPARTMENT_EDGES", new_cycle)
    grow_violations = linter._check_matrix_structure(strict_no_stale=False)
    assert any(
        line.startswith("COMPARTMENT SCC VIOLATION:") and "camp_cite" in line and "domain" in line
        for line in grow_violations
    ), grow_violations


def test_compartment_scc_ratchet_blocks_internal_edge_growth_and_flags_shrink_when_strict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    linter = _load_linter()

    assert "brief" not in linter.ALLOWED_COMPARTMENT_EDGES["store"]
    denser = dict(linter.ALLOWED_COMPARTMENT_EDGES)
    denser["store"] = denser["store"] | frozenset({"brief"})
    monkeypatch.setattr(linter, "ALLOWED_COMPARTMENT_EDGES", denser)
    edge_grow_violations = linter._check_matrix_structure(strict_no_stale=False)
    assert any(
        line.startswith("COMPARTMENT SCC INTERNAL EDGES VIOLATION:") and "86" in line
        for line in edge_grow_violations
    ), edge_grow_violations

    shrunk = dict(linter.ALLOWED_COMPARTMENT_EDGES)
    shrunk["install/first_run_host"] = frozenset()
    monkeypatch.setattr(linter, "ALLOWED_COMPARTMENT_EDGES", shrunk)
    assert linter._check_matrix_structure(strict_no_stale=False) == []
    strict_violations = linter._check_matrix_structure(strict_no_stale=True)
    assert any(
        line.startswith("STALE COMPARTMENT SCC MEMBERS:") and "install/first_run_host" in line
        for line in strict_violations
    ), strict_violations
    assert any(
        line.startswith("STALE COMPARTMENT SCC INTERNAL EDGES:") for line in strict_violations
    ), strict_violations


def test_mcp_schema_snapshot_is_current(capsys: pytest.CaptureFixture[str]) -> None:
    schema_tool = REPO / "tools" / "update_schema_snapshot.py"
    spec = importlib.util.spec_from_file_location("update_schema_snapshot", schema_tool)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    assert module.main(["--check"]) == 0
    assert "schema snapshot is current:" in capsys.readouterr().out
