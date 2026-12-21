"""Deterministic architecture compartment boundary linter.

Enforces five static repository invariants using only the Python 3.12+ standard
library and without invoking git, so the check behaves identically in checkouts,
worktrees, and extracted sdists:

1. Default-deny compartment import matrix (including function/class bodies and
   ``if TYPE_CHECKING:`` blocks) with an automatic downward ratchet when
   ``strict_no_stale=True``.
2. Three-way host plugin quarantine between ``install/dsh_plugin``,
   ``install/antigravity_plugin``, and ``install/first_run_host``, plus a narrow
   external ``install(core)`` seam allowlist.
3. Zero dynamic import backdoors under ``src/`` (``__import__``,
   ``import_module``, ``spec_from_file_location``, ``module_from_spec``).
4. Strict JS/TS file location lock across the repository.
5. Host-neutrality lock on shared UI code under ``src/essay_ui/`` and
   ``ui/sources/src/``.
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import sys
from pathlib import Path

TOP_LEVEL_PACKAGES: frozenset[str] = frozenset(
    {
        "camp_cite",
        "decision_model",
        "essay_ui",
        "essay_writer",
    }
)

ALLOWED_ROOT_MODULES: frozenset[str] = frozenset(
    {
        "__init__",
        "__main__",
        "model_contract",
        "prompt_loader",
        "runtime_data",
        "server",
        "student_voice",
    }
)

KNOWN_ESSAY_WRITER_SUBPACKAGES: frozenset[str] = frozenset(
    {
        "_vendor",
        "brief",
        "citations",
        "decisions",
        "diagnostics",
        "domain",
        "engine",
        "install",
        "mcp",
        "prompts",
        "research",
        "runtime",
        "store",
        "word",
        "workspace",
    }
)

HOST_PLUGIN_COMPARTMENTS: frozenset[str] = frozenset(
    {
        "install/antigravity_plugin",
        "install/dsh_plugin",
        "install/first_run_host",
    }
)

INSTALL_COMPARTMENTS: frozenset[str] = HOST_PLUGIN_COMPARTMENTS | frozenset({"install(core)"})

ALLOWED_COMPARTMENT_EDGES: dict[str, frozenset[str]] = {
    "_vendor": frozenset(),
    "brief": frozenset({"citations", "essay_writer(root)", "workspace"}),
    "camp_cite": frozenset(),
    "citations": frozenset(
        {
            "brief",
            "camp_cite",
            "diagnostics",
            "domain",
            "essay_writer(root)",
            "research",
            "word",
            "workspace",
        }
    ),
    "decision_model": frozenset(),
    "decisions": frozenset(
        {"citations", "decision_model", "diagnostics", "domain", "research", "workspace"}
    ),
    "diagnostics": frozenset(
        {"brief", "decisions", "essay_writer(root)", "research", "store", "workspace"}
    ),
    "domain": frozenset({"camp_cite"}),
    "engine": frozenset(
        {
            "brief",
            "camp_cite",
            "citations",
            "decisions",
            "diagnostics",
            "domain",
            "essay_ui",
            "essay_writer(root)",
            "install(core)",
            "research",
            "store",
            "word",
            "workspace",
        }
    ),
    "essay_ui": frozenset(),
    "essay_writer(root)": frozenset({"brief", "diagnostics", "install(core)", "mcp", "workspace"}),
    "install(core)": frozenset(
        {
            "_vendor",
            "decisions",
            "diagnostics",
            "essay_writer(root)",
            "install/antigravity_plugin",
            "install/dsh_plugin",
            "install/first_run_host",
            "research",
            "store",
            "workspace",
        }
    ),
    "install/antigravity_plugin": frozenset({"essay_writer(root)", "install(core)", "workspace"}),
    "install/dsh_plugin": frozenset(
        {"diagnostics", "essay_ui", "essay_writer(root)", "install(core)", "workspace"}
    ),
    "install/first_run_host": frozenset({"install(core)", "workspace"}),
    "mcp": frozenset(
        {
            "brief",
            "camp_cite",
            "citations",
            "diagnostics",
            "domain",
            "engine",
            "essay_ui",
            "essay_writer(root)",
            "install(core)",
            "research",
            "store",
            "word",
            "workspace",
        }
    ),
    "prompts": frozenset(),
    "research": frozenset(
        {
            "brief",
            "camp_cite",
            "citations",
            "decision_model",
            "decisions",
            "diagnostics",
            "domain",
            "essay_writer(root)",
            "word",
            "workspace",
        }
    ),
    "runtime": frozenset(),
    "store": frozenset({"domain", "workspace"}),
    "word": frozenset(
        {
            "brief",
            "camp_cite",
            "citations",
            "diagnostics",
            "domain",
            "essay_writer(root)",
            "install(core)",
            "research",
            "store",
            "workspace",
        }
    ),
    "workspace": frozenset(
        {
            "citations",
            "diagnostics",
            "domain",
            "essay_writer(root)",
            "install(core)",
            "research",
            "store",
            "word",
        }
    ),
}

ALLOWED_HOST_ADAPTER_CALLERS: dict[str, frozenset[str]] = {
    "install/dsh_plugin": frozenset(
        {"essay_writer.install.first_run", "essay_writer.install.update"}
    ),
    "install/antigravity_plugin": frozenset(
        {"essay_writer.install.first_run", "essay_writer.install.update"}
    ),
    "install/first_run_host": frozenset(
        {"essay_writer.install.first_run", "essay_writer.install.first_run_install"}
    ),
}

ALLOWED_EXTERNAL_INSTALL_SEAMS: frozenset[str] = frozenset(
    {
        "first_run",
        "mac_handoff",
        "mac_keys_dialog",
        "setup",
        "update",
    }
)

_PRUNED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "local-references",
        "node_modules",
    }
)

_JS_TS_SUFFIXES: frozenset[str] = frozenset({".cjs", ".js", ".mjs", ".ts", ".tsx"})
_UI_SOURCE_SUFFIXES: frozenset[str] = _JS_TS_SUFFIXES | frozenset({".css", ".html"})
_UI_FORBIDDEN_HOST_RE: re.Pattern[str] = re.compile(
    r"\b(dsh|deepseek|cordis|grok)\b", re.IGNORECASE
)
_DYNAMIC_IMPORT_NAMES: frozenset[str] = frozenset(
    {"__import__", "import_module", "module_from_spec", "spec_from_file_location"}
)


def _should_prune_dir(name: str) -> bool:
    return name in _PRUNED_DIRS or name.endswith(".egg-info")


def _module_name_from_src_rel(rel_parts: tuple[str, ...]) -> tuple[str, bool]:
    if rel_parts[-1] == "__init__.py":
        return ".".join(rel_parts[:-1]), True
    return ".".join((*rel_parts[:-1], rel_parts[-1][: -len(".py")])), False


def _classify_src_file(rel_path: str) -> tuple[str | None, str | None]:
    parts = rel_path.split("/")
    if len(parts) < 3 or parts[0] != "src":
        return (
            None,
            f"UNKNOWN COMPARTMENT: {rel_path}: Python file must live inside a known src/ package",
        )
    top = parts[1]
    if top in {"camp_cite", "decision_model", "essay_ui"}:
        return top, None
    if top != "essay_writer":
        return None, f"UNKNOWN TOP-LEVEL PACKAGE: {rel_path}: unexpected src/{top}/ package"
    if len(parts) == 3:
        stem = parts[2][: -len(".py")]
        if stem not in ALLOWED_ROOT_MODULES:
            return (
                None,
                f"UNLISTED ROOT MODULE: {rel_path}: essay_writer.{stem} is not in ALLOWED_ROOT_MODULES",
            )
        return "essay_writer(root)", None
    sub = parts[2]
    if sub not in KNOWN_ESSAY_WRITER_SUBPACKAGES:
        return (
            None,
            f"UNKNOWN SUBPACKAGE: {rel_path}: unexpected src/essay_writer/{sub}/ subpackage",
        )
    if sub == "install":
        if len(parts) == 4:
            if parts[3] == "antigravity_plugin.py":
                return "install/antigravity_plugin", None
            if parts[3] == "first_run_host.py":
                return "install/first_run_host", None
            return "install(core)", None
        if parts[3] == "dsh_plugin":
            return "install/dsh_plugin", None
        return (
            None,
            f"UNKNOWN INSTALL SUBPACKAGE: {rel_path}: unexpected src/essay_writer/install/{parts[3]}/",
        )
    return sub, None


def _host_compartment_for_module(module_name: str) -> str | None:
    if module_name == "essay_writer.install.dsh_plugin" or module_name.startswith(
        "essay_writer.install.dsh_plugin."
    ):
        return "install/dsh_plugin"
    if module_name == "essay_writer.install.antigravity_plugin":
        return "install/antigravity_plugin"
    if module_name == "essay_writer.install.first_run_host":
        return "install/first_run_host"
    return None


def _package_parts(module_name: str, packages: set[str]) -> list[str]:
    if module_name in packages:
        return module_name.split(".")
    return module_name.split(".")[:-1]


def _resolve_import_from_base(
    current_module: str, node: ast.ImportFrom, packages: set[str]
) -> str | None:
    if node.level == 0:
        return node.module or ""
    parts = _package_parts(current_module, packages)
    drop = node.level - 1
    if drop > len(parts):
        return None
    base = parts[: len(parts) - drop]
    if node.module:
        base.extend(node.module.split("."))
    return ".".join(base)


def _closest_known_module(name: str, known_modules: set[str]) -> str | None:
    candidate = name
    while candidate:
        if candidate in known_modules:
            return candidate
        if "." not in candidate:
            return None
        candidate = candidate.rsplit(".", 1)[0]
    return None


def _check_host_quarantine_matrix() -> list[str]:
    violations: list[str] = []
    for src_comp in sorted(HOST_PLUGIN_COMPARTMENTS):
        forbidden = sorted(
            ALLOWED_COMPARTMENT_EDGES.get(src_comp, frozenset()) & HOST_PLUGIN_COMPARTMENTS
        )
        for dst_comp in forbidden:
            violations.append(
                f"HOST QUARANTINE MATRIX VIOLATION: {src_comp} -> {dst_comp} must never be allowed"
            )
    return violations


def _collect_python_sources(
    src_dir: Path, root: Path
) -> tuple[dict[str, tuple[str, str]], set[str], list[str]]:
    modules: dict[str, tuple[str, str]] = {}
    packages: set[str] = set()
    violations: list[str] = []
    if not src_dir.is_dir():
        return modules, packages, violations
    for dirpath, dirnames, filenames in os.walk(src_dir):
        dirnames[:] = sorted(name for name in dirnames if not _should_prune_dir(name))
        for filename in sorted(filenames):
            if not filename.endswith(".py"):
                continue
            path = Path(dirpath) / filename
            rel_path = path.relative_to(root).as_posix()
            comp, error = _classify_src_file(rel_path)
            if error is not None or comp is None:
                if error is not None:
                    violations.append(error)
                continue
            src_rel_parts = path.relative_to(src_dir).parts
            mod_name, is_pkg = _module_name_from_src_rel(src_rel_parts)
            modules[mod_name] = (rel_path, comp)
            if is_pkg:
                packages.add(mod_name)
    return modules, packages, violations


def _dynamic_import_kind(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name) and func.id in _DYNAMIC_IMPORT_NAMES:
        return f"{func.id}(...)"
    if isinstance(func, ast.Attribute) and func.attr in _DYNAMIC_IMPORT_NAMES:
        return f".{func.attr}(...)"
    return None


def _is_allowed_js_ts_path(rel_path: str) -> bool:
    if rel_path.startswith("ui/sources/"):
        return True
    if rel_path.startswith("src/essay_writer/install/dsh_plugin/assets/"):
        return True
    if rel_path.startswith("tools/dsh-types/"):
        return True
    if rel_path.startswith("tests/dsh_") and rel_path.endswith(".test.mjs"):
        return "/" not in rel_path[len("tests/") :]
    return False


def _check_js_ts_locations(root: Path) -> list[str]:
    violations: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if not _should_prune_dir(name))
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            if path.suffix.lower() not in _JS_TS_SUFFIXES:
                continue
            rel_path = path.relative_to(root).as_posix()
            if not _is_allowed_js_ts_path(rel_path):
                violations.append(f"JS/TS LOCATION VIOLATION: {rel_path}")
    return violations


def _check_ui_host_neutrality(root: Path) -> list[str]:
    violations: list[str] = []
    targets = (
        (root / "src" / "essay_ui", frozenset({".py"})),
        (root / "ui" / "sources" / "src", _UI_SOURCE_SUFFIXES),
    )
    for base, suffixes in targets:
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(name for name in dirnames if not _should_prune_dir(name))
            for filename in sorted(filenames):
                path = Path(dirpath) / filename
                if path.suffix.lower() not in suffixes:
                    continue
                rel_path = path.relative_to(root).as_posix()
                try:
                    content = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for lineno, line in enumerate(content.splitlines(), start=1):
                    match = _UI_FORBIDDEN_HOST_RE.search(line)
                    if match is not None:
                        violations.append(
                            f"UI HOST-NEUTRALITY VIOLATION: {rel_path}:{lineno}: "
                            f"host-specific token {match.group(0)!r}"
                        )
    return violations


def _import_targets_for_node(
    current_module: str,
    node: ast.Import | ast.ImportFrom,
    known_modules: set[str],
    packages: set[str],
) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    seen: set[str] = set()

    def record(raw_target: str, detail: str) -> None:
        if raw_target not in seen:
            seen.add(raw_target)
            found.append((raw_target, detail))

    if isinstance(node, ast.Import):
        for alias in node.names:
            top = alias.name.split(".", 1)[0]
            if top in TOP_LEVEL_PACKAGES:
                record(alias.name, f"import {alias.name}")
        return found

    base = _resolve_import_from_base(current_module, node, packages)
    if base is None:
        return found
    if not base:
        return found
    top = base.split(".", 1)[0]
    if top not in TOP_LEVEL_PACKAGES:
        return found
    prefix = f"from {'.' * node.level}{node.module or ''} import"
    added_submodule = False
    for alias in node.names:
        if alias.name == "*":
            continue
        sub = f"{base}.{alias.name}"
        if sub in known_modules:
            record(sub, f"{prefix} {alias.name}")
            added_submodule = True
        elif base == "essay_writer.install":
            record(sub, f"{prefix} {alias.name}")
            added_submodule = True
    if not added_submodule or base in known_modules:
        if base != "essay_writer.install":
            record(base, f"{prefix} ...")
    return found


def check_compartments(root: Path, *, strict_no_stale: bool = True) -> list[str]:
    """Check all compartment border rules under ``root`` and return sorted violations."""
    resolved_root = root.resolve()
    violations: list[str] = []
    violations.extend(_check_host_quarantine_matrix())

    src_dir = resolved_root / "src"
    modules, packages, discovery_errors = _collect_python_sources(src_dir, resolved_root)
    violations.extend(discovery_errors)

    known_modules = set(modules)
    observed_edges: set[tuple[str, str]] = set()
    allowed_seams_text = ", ".join(sorted(ALLOWED_EXTERNAL_INSTALL_SEAMS))

    for current_module, (rel_path, src_comp) in sorted(modules.items()):
        path = resolved_root / rel_path
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=rel_path)
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:
            violations.append(f"PARSE ERROR: {rel_path}: {exc}")
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                backdoor = _dynamic_import_kind(node)
                if backdoor is not None:
                    violations.append(
                        f"DYNAMIC IMPORT BACKDOOR: {rel_path}:{node.lineno}: {backdoor}"
                    )
                continue

            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue

            for target_mod, detail in _import_targets_for_node(
                current_module, node, known_modules, packages
            ):
                host_dst = _host_compartment_for_module(target_mod)
                if host_dst is not None and host_dst != src_comp:
                    allowed_callers = ALLOWED_HOST_ADAPTER_CALLERS[host_dst]
                    if current_module not in allowed_callers:
                        violations.append(
                            f"HOST QUARANTINE VIOLATION: {rel_path}:{node.lineno}: "
                            f"{src_comp} ({current_module}) -> {host_dst} ({target_mod})"
                        )

                if src_comp not in INSTALL_COMPARTMENTS and target_mod.startswith(
                    "essay_writer.install."
                ):
                    seam = target_mod.split(".", 3)[2]
                    if seam not in ALLOWED_EXTERNAL_INSTALL_SEAMS:
                        violations.append(
                            f"INSTALL SEAM VIOLATION: {rel_path}:{node.lineno}: "
                            f"{current_module} -> {target_mod} "
                            f"(allowed seams: {allowed_seams_text})"
                        )

                resolved_mod = _closest_known_module(target_mod, known_modules)
                if resolved_mod is None:
                    continue
                dst_comp = modules[resolved_mod][1]
                if dst_comp == src_comp:
                    continue
                observed_edges.add((src_comp, dst_comp))
                allowed_targets = ALLOWED_COMPARTMENT_EDGES.get(src_comp, frozenset())
                if dst_comp not in allowed_targets:
                    violations.append(
                        f"CROSS-BORDER IMPORT: {rel_path}:{node.lineno}: "
                        f"{src_comp} -> {dst_comp} ({detail})"
                    )

    if strict_no_stale:
        for src_comp, allowed_targets in sorted(ALLOWED_COMPARTMENT_EDGES.items()):
            for dst_comp in sorted(allowed_targets):
                if (src_comp, dst_comp) not in observed_edges:
                    violations.append(f"STALE ALLOWED EDGE: {src_comp} -> {dst_comp}")

    violations.extend(_check_js_ts_locations(resolved_root))
    violations.extend(_check_ui_host_neutrality(resolved_root))
    return sorted(set(violations))


def _format_matrix() -> str:
    lines: list[str] = ["Compartment edge matrix (default-deny):"]
    for src_comp in sorted(ALLOWED_COMPARTMENT_EDGES):
        targets = sorted(ALLOWED_COMPARTMENT_EDGES[src_comp])
        rendered = ", ".join(targets) if targets else "(leaf)"
        lines.append(f"  {src_comp} -> {rendered}")
    lines.append("")
    lines.append("Host adapter callers:")
    for comp in sorted(ALLOWED_HOST_ADAPTER_CALLERS):
        callers = ", ".join(sorted(ALLOWED_HOST_ADAPTER_CALLERS[comp]))
        lines.append(f"  {comp}: {callers}")
    lines.append("")
    lines.append(
        "External install(core) seams: " + ", ".join(sorted(ALLOWED_EXTERNAL_INSTALL_SEAMS))
    )
    lines.append("Allowed essay_writer root modules: " + ", ".join(sorted(ALLOWED_ROOT_MODULES)))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    default_root = Path(__file__).resolve().parents[1]
    parser.add_argument(
        "--root",
        type=Path,
        default=default_root,
        help="repository root to scan (defaults to repo checkout containing this script)",
    )
    parser.add_argument(
        "--print-matrix",
        action="store_true",
        help="print the declared compartment border matrix and exit 0",
    )
    parsed = parser.parse_args(argv)
    if parsed.print_matrix:
        sys.stdout.write(_format_matrix())
        return 0
    violations = check_compartments(parsed.root, strict_no_stale=True)
    if violations:
        for line in violations:
            sys.stderr.write(f"{line}\n")
        return 1
    edge_count = sum(len(targets) for targets in ALLOWED_COMPARTMENT_EDGES.values())
    sys.stdout.write(
        f"compartments ok ({len(ALLOWED_COMPARTMENT_EDGES)} compartments, {edge_count} allowed edges)\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
