"""Static import-graph guard.

The walk covers every module under ``src/essay_writer``, including ``_vendor``
and package ``__init__`` files. Nothing is imported. Load edges are
module-level imports, with ``TYPE_CHECKING`` and function and class bodies
left out. ``from pkg import name`` also loads ``pkg.name`` when that submodule
exists. Deferred edges are function-body imports.

The load graph stays a DAG. Deferred pairs that would cycle it, and direct
two-module mutual imports, are checked-in allowlists. Either allowlist may
shrink in the change that removes a pair. A pair is added only when the
import is the real call and moving the helper would change a pinned
behaviour. Student findings use the review scrub in context_fit. The house
model name stays assigned in stage_llm.py. A mutual pair that is not on the
list still fails, even when both directions are deferred.
"""

from __future__ import annotations

import ast
import functools
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

import pytest

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "src" / "essay_writer"
PACKAGE_NAME = "essay_writer"

# Directed (importer, imported). Hoisting any pair to module level cycles the
# load graph.
CYCLE_BREAKERS: frozenset[tuple[str, str]] = frozenset()

# Undirected pairs, stored sorted. load and defer both count.
MUTUAL_PAIRS: frozenset[tuple[str, str]] = frozenset()


class ImportGraph(NamedTuple):
    modules: frozenset[str]
    load_edges: frozenset[tuple[str, str]]
    deferred_edges: frozenset[tuple[str, str]]


def _module_id(path: Path) -> str:
    parts = list(path.relative_to(PACKAGE).parts)
    if parts[-1] == "__init__.py":
        parts = parts[:-1]
        if not parts:
            return "__init__"
    else:
        parts[-1] = parts[-1][: -len(".py")]
    return ".".join(parts)


@functools.cache
def _parse_module(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def _modules() -> dict[str, Path]:
    found: dict[str, Path] = {}
    for path in PACKAGE.rglob("*.py"):
        module_id = _module_id(path)
        if module_id in found:
            raise AssertionError(f"two files share the module id {module_id}")
        found[module_id] = path
    return found


def _string(node: ast.AST | None) -> str:
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
        raise AssertionError("specialist map entry is not a string")
    return node.value


def _assigned(tree: ast.Module, name: str) -> ast.AST:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return node.value
    raise AssertionError(f"missing {name}")


def _imported_module(node: ast.ImportFrom) -> str | None:
    """Package-relative module named by a ``from`` import, if it is internal."""
    if node.level:
        return None
    module = node.module or ""
    if module == PACKAGE_NAME:
        return "__init__"
    prefix = PACKAGE_NAME + "."
    if module.startswith(prefix):
        return module[len(prefix) :]
    return None


def _is_type_checking(test: ast.AST) -> bool:
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


class _Walker(ast.NodeVisitor):
    def __init__(self) -> None:
        self.function_depth = 0
        self.class_depth = 0
        self.type_checking_depth = 0
        self.records: list[tuple[str, ast.Import | ast.ImportFrom]] = []

    def _enter_function(self, node: ast.AST) -> None:
        self.function_depth += 1
        self.generic_visit(node)
        self.function_depth -= 1

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._enter_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._enter_function(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.class_depth += 1
        self.generic_visit(node)
        self.class_depth -= 1

    def visit_If(self, node: ast.If) -> None:
        if _is_type_checking(node.test):
            self.type_checking_depth += 1
            for statement in node.body:
                self.visit(statement)
            self.type_checking_depth -= 1
            for statement in node.orelse:
                self.visit(statement)
            return
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        self._keep(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self._keep(node)

    def _keep(self, node: ast.Import | ast.ImportFrom) -> None:
        if self.type_checking_depth:
            kind = "type-checking"
        elif self.function_depth:
            kind = "function"
        elif self.class_depth:
            kind = "class"
        else:
            kind = "module"
        self.records.append((kind, node))


def _package_parts(module: str, packages: set[str]) -> list[str]:
    if module == "__init__":
        return []
    parts = module.split(".")
    if module in packages:
        return parts
    return parts[:-1]


def _resolve_from(current: str, node: ast.ImportFrom, packages: set[str]) -> str | None:
    if node.level == 0:
        return _imported_module(node)
    parts = _package_parts(current, packages)
    drop = node.level - 1
    if drop > len(parts):
        return None
    base = parts[: len(parts) - drop]
    if node.module:
        base.extend(node.module.split("."))
    if not base:
        return "__init__"
    return ".".join(base)


def _targets(
    current: str,
    node: ast.Import | ast.ImportFrom,
    modules: set[str],
    packages: set[str],
) -> list[str]:
    found: list[str] = []

    def add(name: str | None) -> None:
        if name is not None and name in modules and name not in found:
            found.append(name)

    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name == PACKAGE_NAME:
                add("__init__")
            elif alias.name.startswith(PACKAGE_NAME + "."):
                add(alias.name[len(PACKAGE_NAME) + 1 :])
        return found

    base = _resolve_from(current, node, packages)
    if base is None:
        return found
    add(base)
    for alias in node.names:
        if alias.name == "*":
            continue
        submodule = alias.name if base == "__init__" else f"{base}.{alias.name}"
        if submodule in modules:
            add(submodule)
    return found


def _import_names(node: ast.Import | ast.ImportFrom) -> tuple[str, ...]:
    return tuple(alias.name for alias in node.names)


@functools.lru_cache(maxsize=1)
def import_graph() -> ImportGraph:
    files = _modules()
    modules = set(files)
    packages = {name for name, path in files.items() if path.name == "__init__.py"}
    load: set[tuple[str, str]] = set()
    deferred: set[tuple[str, str]] = set()
    for module_id, path in files.items():
        walker = _Walker()
        walker.visit(_parse_module(path))
        for kind, node in walker.records:
            targets = _targets(
                module_id,
                node,
                modules,
                packages,
            )
            for target in targets:
                if kind == "module":
                    load.add((module_id, target))
                elif kind == "function":
                    deferred.add((module_id, target))
    return ImportGraph(
        modules=frozenset(modules),
        load_edges=frozenset(load),
        deferred_edges=frozenset(deferred),
    )


def _components(nodes: frozenset[str], edges: frozenset[tuple[str, str]]) -> list[list[str]]:
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    low: dict[str, int] = {}
    adjacent: dict[str, list[str]] = defaultdict(list)
    for source, target in edges:
        adjacent[source].append(target)
    components: list[list[str]] = []

    def strong(node: str) -> None:
        nonlocal index
        indices[node] = index
        low[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for nxt in adjacent[node]:
            if nxt not in indices:
                strong(nxt)
                low[node] = min(low[node], low[nxt])
            elif nxt in on_stack:
                low[node] = min(low[node], indices[nxt])
        if low[node] == indices[node]:
            component: list[str] = []
            while True:
                nxt = stack.pop()
                on_stack.remove(nxt)
                component.append(nxt)
                if nxt == node:
                    break
            components.append(component)

    for node in sorted(nodes):
        if node not in indices:
            strong(node)
    return components


def _reaches(start: str, goal: str, adjacent: dict[str, set[str]]) -> bool:
    seen: set[str] = set()
    pending = list(adjacent.get(start, ()))
    while pending:
        node = pending.pop()
        if node == goal:
            return True
        if node in seen:
            continue
        seen.add(node)
        pending.extend(adjacent.get(node, ()))
    return False


def _cycle_breakers(graph: ImportGraph) -> set[tuple[str, str]]:
    adjacent: dict[str, set[str]] = defaultdict(set)
    for source, target in graph.load_edges:
        adjacent[source].add(target)
    return {
        (source, target)
        for source, target in graph.deferred_edges
        if source != target
        and (source, target) not in graph.load_edges
        and _reaches(target, source, adjacent)
    }


def _mutual_pairs(edges: frozenset[tuple[str, str]]) -> set[tuple[str, str]]:
    present = set(edges)
    pairs: set[tuple[str, str]] = set()
    for source, target in present:
        if source < target and (target, source) in present:
            pairs.add((source, target))
    return pairs


def _pair_diff(measured: set[tuple[str, str]], allowed: frozenset[tuple[str, str]]) -> str:
    added = sorted(measured - allowed)
    missing = sorted(allowed - measured)
    return f"added {added}; missing {missing}"


def test_the_walk_covers_vendor_and_package_inits() -> None:
    graph = import_graph()
    files = list(PACKAGE.rglob("*.py"))
    assert len(graph.modules) == len(files)
    assert "__init__" in graph.modules
    assert "_vendor" in graph.modules
    assert "_vendor.python_mcp_bootstrap" in graph.modules
    assert "brief" in graph.modules
    assert "citations" in graph.modules
    assert "decisions" in graph.modules
    assert "diagnostics" in graph.modules
    assert "domain" in graph.modules
    assert "engine" in graph.modules
    assert "install" in graph.modules
    assert "mcp" in graph.modules
    assert "research" in graph.modules
    assert "specialists" not in graph.modules
    assert not (PACKAGE / "specialists").exists()
    assert "store" in graph.modules
    assert "prompts" in graph.modules
    assert "word" in graph.modules
    assert "workspace" in graph.modules
    assert "stages" not in graph.modules
    assert "tools" not in graph.modules
    assert "tool_reply" not in graph.modules
    assert "shells" not in graph.modules
    assert "citations.harvard" not in graph.modules
    assert not (PACKAGE / "citations" / "harvard").exists()


def test_load_graph_is_a_dag() -> None:
    graph = import_graph()
    self_imports = sorted(edge for edge in graph.load_edges if edge[0] == edge[1])
    assert self_imports == []
    multi = [
        tuple(sorted(component))
        for component in _components(graph.modules, graph.load_edges)
        if len(component) > 1
    ]
    assert multi == []


def test_cycle_breaking_deferred_pairs_match_the_allowlist() -> None:
    measured = _cycle_breakers(import_graph())
    assert measured == CYCLE_BREAKERS, _pair_diff(measured, CYCLE_BREAKERS)


def test_direct_mutual_pairs_match_the_allowlist() -> None:
    graph = import_graph()
    measured = _mutual_pairs(graph.load_edges | graph.deferred_edges)
    assert measured == MUTUAL_PAIRS, _pair_diff(measured, MUTUAL_PAIRS)


def _redundant_aliases(path: Path) -> list[str]:
    """Names written as ``X as X``. The old re-export shim used that form."""
    tree = _parse_module(path)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            found.extend(alias.name for alias in node.names if alias.asname == alias.name)
    return found


_PRIVATE_COVER_HELPERS = frozenset({"_cover_stored_title", "_real_title", "_stated_cover_values"})


def test_brief_diary_and_cover_spec_boundaries() -> None:
    """diary.py and cover_spec.py stay free of re-export shims and cross-module private imports."""
    diary_path = PACKAGE / "brief" / "diary.py"
    cover_path = PACKAGE / "brief" / "cover_spec.py"
    assert not (PACKAGE / "brief" / "assignment_handoff.py").exists()
    assert _redundant_aliases(diary_path) == []
    assert _redundant_aliases(cover_path) == []

    graph = import_graph()
    diary_edges = {
        target
        for source, target in (graph.load_edges | graph.deferred_edges)
        if source == "brief.diary"
    }
    assert "brief.cover_spec" not in diary_edges

    diary_defs = {
        node.name
        for node in ast.walk(_parse_module(diary_path))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "conclusion_chat_line" not in diary_defs
    assert "diary_cover_lines" not in diary_defs

    leaked: list[tuple[str, str]] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in _PRIVATE_COVER_HELPERS:
                        leaked.append((_module_id(path), alias.name))
    assert leaked == []


def test_research_download_and_word_boundaries() -> None:
    """research/ stays free of python-docx, free_copies.py is folded, and download-run.json is owned."""
    research_dir = PACKAGE / "research"
    assert not (research_dir / "free_copies.py").exists()
    assert not (PACKAGE / "chat_rules.py").exists()

    docx_imports: list[tuple[str, str]] = []
    private_leaks: list[tuple[str, str]] = []
    for path in sorted(research_dir.rglob("*.py")):
        tree = _parse_module(path)
        mod_id = _module_id(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "docx" or alias.name.startswith("docx."):
                        docx_imports.append((mod_id, alias.name))
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if (
                    module == "docx"
                    or module.startswith("docx.")
                    or module == "essay_writer.word.docx_primitives"
                ):
                    docx_imports.append((mod_id, module))
                for alias in node.names:
                    if alias.name in {"_scrub_paths_in_text", "_pdf_stem"}:
                        private_leaks.append((mod_id, alias.name))
    assert docx_imports == []
    assert private_leaks == []

    state_path = research_dir / "download_state.py"
    state_defs = {
        node.name
        for node in ast.walk(_parse_module(state_path))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "write_download_list" not in state_defs
    assert "save_download_docx" not in state_defs

    known_tree = _parse_module(PACKAGE / "workspace" / "known_paths.py")
    known_imports = {
        alias.name
        for node in ast.walk(known_tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    known_calls = {
        node.func.id
        for node in ast.walk(known_tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    known_strings = {
        node.value
        for node in ast.walk(known_tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    assert "load_download_state" in (known_imports | known_calls)
    assert "download-run.json" not in known_strings


_CITE_OPEN_SPLIT_MODULES: tuple[str, ...] = (
    "citations.cite_open",
    "citations.pdf_gaps",
    "citations.pdf_extract",
    "citations.pdf_folio_extract",
    "citations.pdf_folio_verify",
    "citations.pdf_metadata",
    "citations.pdf_cache",
    "citations.pdf_slice",
    "citations.pdf_visual",
    "citations.citation_grounding",
)

_CITE_OPEN_NON_PDFIUM_LEAVES: tuple[str, ...] = (
    "citations.pdf_gaps",
    "citations.pdf_folio_extract",
    "citations.pdf_folio_verify",
    "citations.pdf_metadata",
)


def test_cite_open_split_modules_and_non_pdfium_leaves() -> None:
    """All 10 split citation modules exist and pure non-PDFium leaves never import pypdfium2."""
    graph = import_graph()
    missing = [mod for mod in _CITE_OPEN_SPLIT_MODULES if mod not in graph.modules]
    assert missing == [], f"missing split citation modules: {missing}"
    pypdfium_leaks: list[str] = []
    for mod in _CITE_OPEN_NON_PDFIUM_LEAVES:
        tree = _parse_module(_modules()[mod])
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(alias.name.split(".")[0] == "pypdfium2" for alias in node.names):
                    pypdfium_leaks.append(mod)
            elif isinstance(node, ast.ImportFrom):
                if (node.module or "").split(".")[0] == "pypdfium2":
                    pypdfium_leaks.append(mod)
    assert pypdfium_leaks == [], f"non-PDFium leaves imported pypdfium2: {pypdfium_leaks}"


def test_opened_source_reader_and_research_index_boundaries() -> None:
    """Split cite_open modules expose zero private piercing; research_index lives in workspace.state."""
    split_module_set = frozenset(_CITE_OPEN_SPLIT_MODULES)
    split_full_names = frozenset(f"essay_writer.{mod}" for mod in _CITE_OPEN_SPLIT_MODULES)
    split_short_names = frozenset(mod.rsplit(".", 1)[-1] for mod in _CITE_OPEN_SPLIT_MODULES)
    cite_open_private_leaks: list[tuple[str, str]] = []
    moved_reader_leaks: list[tuple[str, str]] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        module_id = _module_id(path)
        tree = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod in split_full_names and mod != f"essay_writer.{module_id}":
                    for alias in node.names:
                        if alias.name.startswith("_"):
                            cite_open_private_leaks.append((module_id, f"{mod}.{alias.name}"))
                elif mod == "essay_writer.citations.not_in_sources":
                    for alias in node.names:
                        if alias.name in {"cached_pdf_text_path", "read_gathered_text"}:
                            moved_reader_leaks.append((module_id, alias.name))
            elif (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id in split_short_names
                and f"citations.{node.value.id}" in split_module_set
                and node.value.id != module_id.rsplit(".", 1)[-1]
                and node.attr.startswith("_")
            ):
                cite_open_private_leaks.append((module_id, f"{node.value.id}.{node.attr}"))
    assert cite_open_private_leaks == []
    assert moved_reader_leaks == []

    state_defs = {
        node.name
        for node in ast.walk(_parse_module(PACKAGE / "workspace" / "state.py"))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "research_index" in state_defs


def test_durable_storage_is_a_pure_leaf_and_records_is_retired() -> None:
    """workspace/records.py is folded into workspace/durable.py; only pure-stdlib leaves sit below it."""
    assert not (PACKAGE / "workspace" / "records.py").exists()
    graph = import_graph()
    all_edges = graph.load_edges | graph.deferred_edges
    durable_edges = {target for source, target in all_edges if source == "workspace.durable"}
    assert durable_edges == {"workspace.path_case", "workspace.windows_acl"}
    for leaf in sorted(durable_edges):
        leaf_edges = {target for source, target in all_edges if source == leaf}
        assert leaf_edges == set(), f"{leaf} must remain a pure stdlib leaf: {sorted(leaf_edges)}"


def test_diagnostics_redaction_leaf_and_ml_events_retired() -> None:
    """ml_events.py is folded into operator_event.py; redaction.py never imports higher diagnostics."""
    assert not (PACKAGE / "diagnostics" / "ml_events.py").exists()
    graph = import_graph()
    redaction_edges = {
        target
        for source, target in (graph.load_edges | graph.deferred_edges)
        if source == "diagnostics.redaction"
    }
    assert "diagnostics.debug_log" not in redaction_edges
    assert "diagnostics.vnext_health" not in redaction_edges
    assert "diagnostics.operator_event" not in redaction_edges


def test_search_results_json_is_owned_by_search_state() -> None:
    """Only research/search_state.py directly opens search-results.json on disk."""
    for rel in (
        "research/search.py",
        "research/research.py",
        "research/saved_sources.py",
        "research/downloads.py",
        "research/min_sources.py",
        "citations/not_in_sources.py",
    ):
        source = (PACKAGE / rel).read_text(encoding="utf-8")
        assert '/ "search-results.json"' not in source, rel


def test_specialists_package_is_retired() -> None:
    """specialists/ is retired; chat language lives in install/first_run_host.py."""
    assert not (PACKAGE / "specialists").exists()


def test_brief_never_imports_word_and_pure_brief_leaves_stay_below_assignment_gate() -> None:
    """brief/ stays strictly below word/, and brief leaves never import assignment_gate."""
    graph = import_graph()
    all_edges = graph.load_edges | graph.deferred_edges
    brief_to_word = [
        edge
        for edge in sorted(all_edges)
        if edge[0].startswith("brief.") and edge[1].startswith("word.")
    ]
    assert brief_to_word == []
    for leaf in ("brief.brief_io", "brief.diary", "brief.cover_spec", "brief.brief_contract"):
        leaf_targets = {target for source, target in all_edges if source == leaf}
        assert "brief.assignment_gate" not in leaf_targets, leaf


def _is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _non_docstring_string_literals(tree: ast.Module) -> list[str]:
    """Return every string constant in ``tree`` that is not a module/class/function docstring."""
    doc_nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                doc_nodes.add(id(node.body[0].value))
    found: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in doc_nodes
        ):
            found.append(node.value)
    return found


def test_fcntl_is_owned_by_durable() -> None:
    """Only workspace/durable.py imports fcntl or msvcrt (zero shadow file-lock implementations)."""
    fcntl_importers: list[str] = []
    msvcrt_importers: list[str] = []
    for module_id, path in sorted(_modules().items()):
        if module_id == "_vendor" or module_id.startswith("_vendor."):
            continue
        tree = _parse_module(path)
        found_fcntl = False
        found_msvcrt = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "fcntl" or alias.name.startswith("fcntl."):
                        found_fcntl = True
                    if alias.name == "msvcrt" or alias.name.startswith("msvcrt."):
                        found_msvcrt = True
            elif isinstance(node, ast.ImportFrom):
                root = (node.module or "").split(".")[0]
                if root == "fcntl":
                    found_fcntl = True
                elif root == "msvcrt":
                    found_msvcrt = True
        if found_fcntl:
            fcntl_importers.append(module_id)
        if found_msvcrt:
            msvcrt_importers.append(module_id)
    assert fcntl_importers == ["workspace.durable"]
    assert msvcrt_importers == ["workspace.durable", "workspace.windows_acl"]


def test_no_cross_module_private_symbol_imports() -> None:
    """Forbid cross-module private `_symbol` imports across src/essay_writer/ and tools/."""
    allowed_private_modules = frozenset(
        {
            "essay_writer._vendor",
        }
    )
    violations: list[tuple[str, str]] = []
    scan_roots = [(PACKAGE, True), (REPO / "tools", False)]
    for root, _is_pkg in scan_roots:
        for path in sorted(root.rglob("*.py")):
            rel = path.relative_to(REPO).as_posix()
            if "/_vendor/" in rel or rel.endswith("/_vendor/__init__.py"):
                continue
            tree = _parse_module(path)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    if not (mod == PACKAGE_NAME or mod.startswith(PACKAGE_NAME + ".")):
                        continue
                    is_allowed_mod = mod in allowed_private_modules or mod.startswith(
                        "essay_writer._vendor."
                    )
                    if not is_allowed_mod:
                        parts = mod.split(".")
                        if any(part.startswith("_") and not _is_dunder(part) for part in parts):
                            violations.append((rel, f"from {mod} import ..."))
                    for alias in node.names:
                        if alias.name.startswith("_") and not _is_dunder(alias.name):
                            target = f"{mod}.{alias.name}"
                            if target not in allowed_private_modules and not target.startswith(
                                "essay_writer._vendor."
                            ):
                                violations.append((rel, f"from {mod} import {alias.name}"))
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if not alias.name.startswith(PACKAGE_NAME + "."):
                            continue
                        if alias.name in allowed_private_modules or alias.name.startswith(
                            "essay_writer._vendor."
                        ):
                            continue
                        parts = alias.name.split(".")
                        if any(part.startswith("_") and not _is_dunder(part) for part in parts):
                            violations.append((rel, f"import {alias.name}"))
    assert violations == []


_PERSISTED_STORE_OWNERS: dict[str, tuple[str, frozenset[str]]] = {
    "setup.secrets.json": (
        "workspace.setup_store",
        frozenset(
            {
                "workspace.setup_store",
                "workspace.paths",
                # Read-only filename exclusion constant (SENSITIVE_DIAGNOSTIC_AND_STATE_FILES), not a store writer.
                "workspace.system_paths",
            }
        ),
    ),
    "sources.json": (
        "research.saved_sources",
        frozenset(
            {
                "research.saved_sources",
                "store.sequence_db",
                "workspace.files",
                "workspace.sequence_handoff",
            }
        ),
    ),
    "draft.json": (
        "store.sequence_db",
        frozenset({"store.sequence_db", "workspace.files"}),
    ),
    "stage.json": (
        "workspace.paths",
        frozenset({"workspace.paths"}),
    ),
    "state.json": (
        "workspace.state",
        frozenset(
            {
                "workspace.state",
                "workspace.paths",
                "workspace.sequence_handoff",
                # Read-only filename exclusion constant (SENSITIVE_DIAGNOSTIC_AND_STATE_FILES), not a store writer.
                "workspace.system_paths",
            }
        ),
    ),
    "archived.json": (
        "workspace.paths",
        frozenset(
            {
                "workspace.paths",
                "workspace.sequence_handoff",
                # Read-only filename exclusion constant (SENSITIVE_DIAGNOSTIC_AND_STATE_FILES), not a store writer.
                "workspace.system_paths",
            }
        ),
    ),
}


def test_persisted_store_single_owners() -> None:
    """Every persisted JSON store filename stays pinned to its single owner (+ explicit metadata allowlist)."""
    holders: dict[str, set[str]] = {name: set() for name in _PERSISTED_STORE_OWNERS}
    for module_id, path in sorted(_modules().items()):
        if module_id == "_vendor" or module_id.startswith("_vendor."):
            continue
        tree = _parse_module(path)
        for literal in _non_docstring_string_literals(tree):
            for store_name in _PERSISTED_STORE_OWNERS:
                if literal == store_name or literal.endswith("/" + store_name):
                    holders[store_name].add(module_id)
    for store_name, (owner, allowed) in _PERSISTED_STORE_OWNERS.items():
        found = holders[store_name]
        assert owner in found, f"{store_name} missing primary owner {owner}"
        extra = sorted(found - allowed)
        assert extra == [], (
            f"{store_name} referenced outside allowed owners {sorted(allowed)}: {extra}"
        )


def test_resolvers_does_not_import_cite_open() -> None:
    """research.resolvers uses camp_cite.page_value_kind without pulling cite_open, split pdf/grounding modules, or pypdfium2."""
    graph = import_graph()
    all_edges = graph.load_edges | graph.deferred_edges
    forbidden_targets = sorted(
        target
        for source, target in all_edges
        if source == "research.resolvers"
        and (target in _CITE_OPEN_SPLIT_MODULES or target.startswith("citations.pdf_"))
    )
    assert forbidden_targets == []
    resolvers_tree = _parse_module(PACKAGE / "research" / "resolvers.py")
    for node in ast.walk(resolvers_tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "pypdfium2" for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] != "pypdfium2"


_FORBIDDEN_DEFERRED_STDLIB = frozenset(
    {
        "datetime",
        "fcntl",
        "hashlib",
        "json",
        "os",
        "pathlib",
        "re",
        "shutil",
        "sys",
        "sysconfig",
        "time",
    }
)

# Exact minimal set of intentional internal deferred edges (CLI subcommands,
# documented lazy boundaries, and layer-ordering seams keeping CYCLE_BREAKERS empty).
INTENTIONAL_LAZY_IMPORTS: frozenset[tuple[str, str]] = frozenset(
    {
        ("brief.brief_io", "citations.cite_open"),
        ("citations.cite_open", "word.docx_primitives"),
        ("engine", "engine.compiler"),
        ("engine", "engine.evidence_verify"),
        ("engine", "engine.fsm"),
        ("engine", "engine.gates"),
        ("engine", "engine.research_ops"),
        ("engine", "engine.reviewer"),
        ("engine", "engine.roll_forward"),
        ("engine", "engine.sequence_eval"),
        ("install.first_run_install", "diagnostics.vnext_health"),
        ("install.python_bootstrap", "install.first_run"),
        ("mcp", "mcp.confirm_mw"),
        ("mcp", "mcp.elicitation"),
        ("mcp", "mcp.schemas"),
        ("mcp", "mcp.server_vnext"),
        ("mcp", "mcp.transactions"),
        ("mcp", "mcp.tx_snapshots"),
        ("mcp.server_lazy", "engine.compiler"),
        ("mcp.server_lazy", "engine.fsm"),
        ("mcp.server_lazy", "engine.research_ops"),
        ("mcp.server_lazy", "install.setup"),
        ("mcp.server_lazy", "install.update"),
        ("mcp.server_lazy", "mcp.action_keys"),
        ("mcp.server_lazy", "mcp.common"),
        ("mcp.server_lazy", "mcp.confirm_mw"),
        ("mcp.server_lazy", "mcp.tool_camp_cite"),
        ("mcp.server_lazy", "mcp.tool_compile"),
        ("mcp.server_lazy", "mcp.tool_draft"),
        ("mcp.server_lazy", "mcp.tool_intake"),
        ("mcp.server_lazy", "mcp.tool_project"),
        ("mcp.server_lazy", "mcp.tool_research"),
        ("mcp.server_lazy", "mcp.tool_review"),
        ("mcp.server_lazy", "mcp.tool_system"),
        ("mcp.server_lazy", "mcp.tool_ui_delete_archived"),
        ("mcp.server_lazy", "mcp.tool_ui_draft"),
        ("mcp.server_lazy", "mcp.tool_ui_sources"),
        ("mcp.server_lazy", "mcp.tool_ui_writing_sheet"),
        ("mcp.server_lazy", "mcp.transactions"),
        ("mcp.server_lazy", "mcp.tx_fallback"),
        ("mcp.server_lazy", "research.downloads"),
        ("mcp.server_lazy", "research.research"),
        ("mcp.server_lazy", "research.resolvers"),
        ("mcp.server_lazy", "research.search"),
        ("mcp.server_lazy", "research.snowball"),
        ("mcp.server_lazy", "workspace.sequence_handoff"),
        ("mcp.server_lazy", "workspace.vnext_projects"),
        ("mcp.server_lazy", "workspace.voice_profile"),
        ("server", "brief.vision"),
        ("server", "diagnostics.debug_log"),
        ("server", "diagnostics.operator_event"),
        ("server", "diagnostics.vnext_health"),
        ("server", "install.first_run"),
        ("server", "install.mac_keys_dialog"),
        ("server", "install.update"),
        ("server", "mcp.server_vnext"),
        ("word.docx_primitives", "brief.assignment_gate"),
    }
)

INTENTIONAL_EXTERNAL_LAZY_IMPORTS: frozenset[tuple[str, str]] = frozenset(
    {
        ("research.safe_url", "certifi"),
        ("word.docx_primitives", "docx.styles"),
        ("workspace.files", "pypdfium2"),
    }
)


def test_no_redundant_deferred_imports() -> None:
    """Forbid deferred stdlib/duplicate imports and ratchet remaining lazy edges."""
    stdlib_hits: list[tuple[str, int, str]] = []
    dup_hits: list[tuple[str, int, str]] = []
    external_deferred: set[tuple[str, str]] = set()

    for module_id, path in sorted(_modules().items()):
        if module_id == "_vendor" or module_id.startswith("_vendor."):
            continue
        tree = _parse_module(path)
        walker = _Walker()
        walker.visit(tree)

        top_modules: set[str] = set()
        for kind, node in walker.records:
            if kind != "module":
                continue
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top_modules.add(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_modules.add(node.module)

        for kind, node in walker.records:
            if kind != "function":
                continue
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_name = alias.name.split(".")[0]
                    if root_name in _FORBIDDEN_DEFERRED_STDLIB:
                        stdlib_hits.append((module_id, node.lineno, alias.name))
                    if alias.name in top_modules:
                        dup_hits.append((module_id, node.lineno, alias.name))
                    if root_name != PACKAGE_NAME:
                        external_deferred.add((module_id, alias.name))
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                root_name = mod.split(".")[0]
                if root_name in _FORBIDDEN_DEFERRED_STDLIB:
                    stdlib_hits.append((module_id, node.lineno, mod))
                if mod and mod in top_modules:
                    dup_hits.append((module_id, node.lineno, mod))
                if mod and root_name != PACKAGE_NAME:
                    external_deferred.add((module_id, mod))

    assert stdlib_hits == []
    assert dup_hits == []

    graph = import_graph()
    non_vendor_deferred = {
        edge
        for edge in graph.deferred_edges
        if not (edge[0] == "_vendor" or edge[0].startswith("_vendor."))
    }
    assert non_vendor_deferred == INTENTIONAL_LAZY_IMPORTS, _pair_diff(
        non_vendor_deferred, INTENTIONAL_LAZY_IMPORTS
    )
    assert external_deferred == INTENTIONAL_EXTERNAL_LAZY_IMPORTS, _pair_diff(
        external_deferred, INTENTIONAL_EXTERNAL_LAZY_IMPORTS
    )


_FORBIDDEN_DOMAIN_IO_MODULES = frozenset(
    {
        "docx",
        "fcntl",
        "glob",
        "http",
        "io",
        "os",
        "pathlib",
        "pypdfium2",
        "shutil",
        "socket",
        "sqlite3",
        "ssl",
        "subprocess",
        "tempfile",
        "urllib",
    }
)


@pytest.mark.contract
def test_domain_package_is_pure_zero_io_leaf() -> None:
    """src/essay_writer/domain/ imports zero sibling essay_writer packages and zero I/O modules."""
    graph = import_graph()
    assert "domain" in graph.modules
    assert "domain.ir" in graph.modules
    assert "domain.stylometry" in graph.modules
    assert "domain.manuscript_codec" in graph.modules
    assert CYCLE_BREAKERS == frozenset()
    assert MUTUAL_PAIRS == frozenset()

    all_edges = graph.load_edges | graph.deferred_edges
    forbidden_internal = sorted(
        (source, target)
        for source, target in all_edges
        if (source == "domain" or source.startswith("domain."))
        and not (target == "domain" or target.startswith("domain."))
    )
    assert forbidden_internal == []

    domain_dir = PACKAGE / "domain"
    io_violations: list[tuple[str, str]] = []
    for path in sorted(domain_dir.rglob("*.py")):
        mod_id = _module_id(path)
        tree = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.split(".")[0]
                    if root_mod in _FORBIDDEN_DOMAIN_IO_MODULES:
                        io_violations.append((mod_id, alias.name))
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    root_mod = node.module.split(".")[0]
                    if root_mod in _FORBIDDEN_DOMAIN_IO_MODULES:
                        io_violations.append((mod_id, node.module))
    assert io_violations == []


@pytest.mark.contract
def test_sqlite3_is_owned_by_sequence_db() -> None:
    """Only store/sequence_db.py may import sqlite3, and it enforces DELETE journal mode (never WAL)."""
    importers: list[str] = []
    for module_id, path in sorted(_modules().items()):
        if module_id == "_vendor" or module_id.startswith("_vendor."):
            continue
        tree = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import) and any(
                alias.name == "sqlite3" or alias.name.startswith("sqlite3.") for alias in node.names
            ):
                importers.append(module_id)
                break
            if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "sqlite3":
                importers.append(module_id)
                break
    assert importers == ["store.sequence_db"]

    seq_db_source = (PACKAGE / "store" / "sequence_db.py").read_text(encoding="utf-8")
    lowered = seq_db_source.lower()
    assert "journal_mode = wal" not in lowered
    assert "journal_mode=wal" not in lowered
    assert "pragma journal_mode = delete" in lowered


@pytest.mark.contract
def test_engine_does_not_import_mcp() -> None:
    """src/essay_writer/engine/ stays free of MCP transport and server imports."""
    graph = import_graph()
    assert "engine" in graph.modules
    assert "engine.gates" in graph.modules
    assert "store" in graph.modules
    assert "store.sequence_db" in graph.modules

    all_edges = graph.load_edges | graph.deferred_edges
    forbidden_edges = sorted(
        (source, target)
        for source, target in all_edges
        if (source == "engine" or source.startswith("engine."))
        and (
            target == "server"
            or target.startswith("server.")
            or target == "mcp"
            or target.startswith("mcp.")
        )
    )
    assert forbidden_edges == []

    engine_dir = PACKAGE / "engine"
    mcp_violations: list[tuple[str, str]] = []
    for path in sorted(engine_dir.rglob("*.py")):
        mod_id = _module_id(path)
        tree = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.split(".")[0]
                    if (
                        root_mod == "mcp"
                        or alias.name == "essay_writer.server"
                        or alias.name == "essay_writer.mcp"
                        or alias.name.startswith("essay_writer.mcp.")
                    ):
                        mcp_violations.append((mod_id, alias.name))
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                root_mod = mod.split(".")[0]
                if (
                    root_mod == "mcp"
                    or mod == "essay_writer.server"
                    or mod.startswith("essay_writer.server.")
                    or mod == "essay_writer.mcp"
                    or mod.startswith("essay_writer.mcp.")
                ):
                    mcp_violations.append((mod_id, mod))
    assert mcp_violations == []


@pytest.mark.contract
def test_word_import_has_no_raw_ooxml_or_docx_imports() -> None:
    """engine/word_import*.py delegate all ZIP/XML/docx plumbing to word/docx_primitives.py."""
    word_import_paths = sorted((PACKAGE / "engine").glob("word_import*.py"))
    assert (PACKAGE / "engine" / "word_import.py") in word_import_paths
    assert len(word_import_paths) >= 4
    forbidden = frozenset({"zipfile", "lxml", "docx"})
    violations: list[tuple[str, str]] = []
    for path in word_import_paths:
        tree = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.split(".")[0]
                    if root_mod in forbidden:
                        violations.append((path.name, alias.name))
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                root_mod = mod.split(".")[0]
                if root_mod in forbidden:
                    violations.append((path.name, mod))
    assert violations == []


@pytest.mark.contract
def test_store_does_not_import_engine_or_mcp() -> None:
    """src/essay_writer/store/ never imports engine, mcp, server, or third-party mcp."""
    graph = import_graph()
    assert "store" in graph.modules
    assert "store.sequence_db" in graph.modules

    all_edges = graph.load_edges | graph.deferred_edges
    forbidden_edges = sorted(
        (source, target)
        for source, target in all_edges
        if (source == "store" or source.startswith("store."))
        and (
            target == "engine"
            or target.startswith("engine.")
            or target == "mcp"
            or target.startswith("mcp.")
            or target == "server"
            or target.startswith("server.")
        )
    )
    assert forbidden_edges == []

    store_dir = PACKAGE / "store"
    violations: list[tuple[str, str]] = []
    for path in sorted(store_dir.rglob("*.py")):
        mod_id = _module_id(path)
        tree = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.split(".")[0]
                    if (
                        root_mod == "mcp"
                        or alias.name == "essay_writer.server"
                        or alias.name.startswith("essay_writer.server.")
                        or alias.name == "essay_writer.engine"
                        or alias.name.startswith("essay_writer.engine.")
                        or alias.name == "essay_writer.mcp"
                        or alias.name.startswith("essay_writer.mcp.")
                    ):
                        violations.append((mod_id, alias.name))
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                root_mod = mod.split(".")[0]
                if (
                    root_mod == "mcp"
                    or mod == "essay_writer.server"
                    or mod.startswith("essay_writer.server.")
                    or mod == "essay_writer.engine"
                    or mod.startswith("essay_writer.engine.")
                    or mod == "essay_writer.mcp"
                    or mod.startswith("essay_writer.mcp.")
                ):
                    violations.append((mod_id, mod))
    assert violations == []


_FORBIDDEN_MCP_IO_MODULES = frozenset({"sqlite3", "docx", "pypdfium2"})
_FORBIDDEN_MCP_METHODS = (
    "sampling/createMessage",
    "roots/list",
    "logging/setLevel",
    "resources/subscribe",
    "notifications/initialized",
)


@pytest.mark.contract
def test_mcp_layer_is_thin_transport_shell() -> None:
    """src/essay_writer/mcp/ imports zero sqlite3/docx/pypdfium2 and zero unneeded server-initiated or legacy MCP methods."""
    graph = import_graph()
    assert "mcp" in graph.modules
    assert "mcp.server_vnext" in graph.modules
    assert "mcp.confirm_mw" in graph.modules

    mcp_dir = PACKAGE / "mcp"
    import_violations: list[tuple[str, str]] = []
    forbidden_literal_hits: list[tuple[str, str]] = []
    for path in sorted(mcp_dir.rglob("*.py")):
        mod_id = _module_id(path)
        tree = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.split(".")[0]
                    if root_mod in _FORBIDDEN_MCP_IO_MODULES:
                        import_violations.append((mod_id, alias.name))
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    root_mod = node.module.split(".")[0]
                    if root_mod in _FORBIDDEN_MCP_IO_MODULES:
                        import_violations.append((mod_id, node.module))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                for forbidden in _FORBIDDEN_MCP_METHODS:
                    if forbidden in node.value:
                        forbidden_literal_hits.append((mod_id, forbidden))
    assert import_violations == []
    assert forbidden_literal_hits == []


@pytest.mark.contract
def test_mcp_does_not_import_run_unified_gates_directly() -> None:
    """src/essay_writer/mcp/ routes gate evaluation through engine.sequence_eval / engine.compiler."""
    mcp_dir = PACKAGE / "mcp"
    violations: list[tuple[str, str]] = []
    for path in sorted(mcp_dir.rglob("*.py")):
        mod_id = _module_id(path)
        tree = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name == "run_unified_gates":
                        violations.append((mod_id, f"from {node.module or ''} import {alias.name}"))
            elif isinstance(node, ast.Attribute) and node.attr == "run_unified_gates":
                violations.append((mod_id, "attr:.run_unified_gates"))
    assert violations == []


@pytest.mark.contract
def test_mcp_does_not_import_evidence_verify_directly() -> None:
    """src/essay_writer/mcp/ routes evidence opening and verification through engine.research_ops."""
    graph = import_graph()
    assert "engine.research_ops" in graph.modules
    all_edges = graph.load_edges | graph.deferred_edges
    edge_violations = sorted(
        (source, target)
        for source, target in all_edges
        if (source == "mcp" or source.startswith("mcp.")) and target == "engine.evidence_verify"
    )
    assert edge_violations == []

    mcp_dir = PACKAGE / "mcp"
    ast_violations: list[tuple[str, str]] = []
    for path in sorted(mcp_dir.rglob("*.py")):
        mod_id = _module_id(path)
        tree = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "essay_writer.engine.evidence_verify" or alias.name.startswith(
                        "essay_writer.engine.evidence_verify."
                    ):
                        ast_violations.append((mod_id, alias.name))
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod == "essay_writer.engine.evidence_verify" or mod.startswith(
                    "essay_writer.engine.evidence_verify."
                ):
                    ast_violations.append((mod_id, mod))
                elif mod == "essay_writer.engine" and any(
                    alias.name == "evidence_verify" for alias in node.names
                ):
                    ast_violations.append(
                        (mod_id, "from essay_writer.engine import evidence_verify")
                    )
    assert ast_violations == []


_VNEXT_RUNTIME_ROOT_PREFIXES = (
    "mcp.server_vnext",
    "engine",
    "store",
    "domain",
    "install.antigravity_plugin",
    "install.dsh_plugin",
    "install.first_run_host",
)

_BANNED_LEGACY_10_STAGE_MODULES = frozenset(
    {
        "stages",
        "tools",
        "tool_reply",
        "word.validate",
        "word.gates",
        "word.review",
        "word.revise",
        "word.review_state",
        "workspace.copy",
    }
)


def _is_vnext_root(module_id: str) -> bool:
    return any(
        module_id == prefix or module_id.startswith(prefix + ".")
        for prefix in _VNEXT_RUNTIME_ROOT_PREFIXES
    )


def _is_banned_legacy_module(module_id: str) -> bool:
    return module_id in _BANNED_LEGACY_10_STAGE_MODULES or module_id.startswith("stages.")


def _shortest_banned_paths(
    roots: list[str],
    edges: frozenset[tuple[str, str]],
) -> list[str]:
    from collections import deque

    adjacent: dict[str, list[str]] = defaultdict(list)
    for source, target in sorted(edges):
        adjacent[source].append(target)

    violations: list[str] = []
    for root in roots:
        queue: deque[tuple[str, tuple[str, ...]]] = deque([(root, (root,))])
        seen: set[str] = {root}
        while queue:
            current, path = queue.popleft()
            for nxt in adjacent.get(current, ()):
                if nxt in seen:
                    continue
                next_path = (*path, nxt)
                if _is_banned_legacy_module(nxt):
                    violations.append(" -> ".join(next_path))
                    seen.add(nxt)
                    continue
                seen.add(nxt)
                queue.append((nxt, next_path))
    return violations


_RETIRED_LEGACY_10_STAGE_PATHS: tuple[str, ...] = (
    "stages",
    "tools.py",
    "tool_reply.py",
    "shells.py",
    "student_turns.py",
    "prompt_content.py",
    "word/validate.py",
    "word/gates.py",
    "word/review.py",
    "word/revise.py",
    "word/review_state.py",
    "word/word.py",
    "word/word_log.py",
    "word/reference_gates.py",
    "word/saved_draft.py",
    "word/draft_record.py",
    "workspace/copy.py",
    "workspace/projects.py",
    "workspace/new_version.py",
    "workspace/intake.py",
    "brief/outline_primary.py",
    "brief/mark_scheme_fit.py",
    "citations/harvard",
    "citations/shorter_citations.py",
    "citations/citation_limits.py",
    "diagnostics/health.py",
    "install/first_run_mac.py",
    "prompts/stages",
    "prompts/genres",
    "prompts/chat/briefing.md",
    "prompts/chat/tools.json",
    "prompts/chat/tools.md",
    "prompts/writer",
    "prompts/install/antigravity.md",
)


@pytest.mark.contract
def test_vnext_runtime_has_zero_transitive_imports_of_legacy_10_stage_modules() -> None:
    """Live 8-tool vNext runtime has zero transitive imports of legacy 10-stage modules and all retired files are gone."""
    graph = import_graph()
    assert CYCLE_BREAKERS == frozenset()
    assert MUTUAL_PAIRS == frozenset()

    lingering = [rel for rel in _RETIRED_LEGACY_10_STAGE_PATHS if (PACKAGE / rel).exists()]
    assert lingering == [], f"Retired legacy 10-stage files still exist: {lingering}"

    roots = sorted(mod for mod in graph.modules if _is_vnext_root(mod))
    assert "mcp.server_vnext" in roots
    assert "install.antigravity_plugin" in roots
    assert "install.dsh_plugin" in roots
    for submodule in ("validation", "cli", "bundle", "market", "attach"):
        assert f"install.dsh_plugin.{submodule}" in roots
    assert "install.first_run_host" in roots

    all_edges = graph.load_edges | graph.deferred_edges
    violations = _shortest_banned_paths(roots, all_edges)
    assert violations == [], (
        "vNext runtime transitively imports legacy 10-stage modules:\n" + "\n".join(violations)
    )


CAMP_CITE_PACKAGE = REPO / "src" / "camp_cite"
CAMP_CITE_NAME = "camp_cite"


def _camp_cite_module_id(path: Path) -> str:
    parts = list(path.relative_to(CAMP_CITE_PACKAGE).parts)
    if parts[-1] == "__init__.py":
        parts = parts[:-1]
        if not parts:
            return "__init__"
    else:
        parts[-1] = parts[-1][: -len(".py")]
    return ".".join(parts)


@functools.lru_cache(maxsize=1)
def _camp_cite_import_graph() -> ImportGraph:
    files: dict[str, Path] = {}
    for path in CAMP_CITE_PACKAGE.rglob("*.py"):
        mod_id = _camp_cite_module_id(path)
        if mod_id in files:
            raise AssertionError(f"two camp_cite files share module id {mod_id}")
        files[mod_id] = path
    modules = set(files)
    packages = {name for name, path in files.items() if path.name == "__init__.py"}
    load: set[tuple[str, str]] = set()
    deferred: set[tuple[str, str]] = set()

    def _resolve_camp_from(current: str, node: ast.ImportFrom) -> str | None:
        if node.level == 0:
            mod = node.module or ""
            if mod == CAMP_CITE_NAME:
                return "__init__"
            prefix = CAMP_CITE_NAME + "."
            if mod.startswith(prefix):
                return mod[len(prefix) :]
            return None
        parts = _package_parts(current, packages)
        drop = node.level - 1
        if drop > len(parts):
            return None
        base = parts[: len(parts) - drop]
        if node.module:
            base.extend(node.module.split("."))
        return "__init__" if not base else ".".join(base)

    for mod_id, path in files.items():
        walker = _Walker()
        walker.visit(_parse_module(path))
        for kind, node in walker.records:
            targets: list[str] = []
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == CAMP_CITE_NAME and "__init__" in modules:
                        targets.append("__init__")
                    elif alias.name.startswith(CAMP_CITE_NAME + "."):
                        sub = alias.name[len(CAMP_CITE_NAME) + 1 :]
                        if sub in modules:
                            targets.append(sub)
            else:
                base = _resolve_camp_from(mod_id, node)
                if base is not None:
                    if base in modules:
                        targets.append(base)
                    for alias in node.names:
                        if alias.name == "*":
                            continue
                        sub = alias.name if base == "__init__" else f"{base}.{alias.name}"
                        if sub in modules and sub not in targets:
                            targets.append(sub)
            for target in targets:
                if kind == "module":
                    load.add((mod_id, target))
                elif kind == "function":
                    deferred.add((mod_id, target))
    return ImportGraph(
        modules=frozenset(modules),
        load_edges=frozenset(load),
        deferred_edges=frozenset(deferred),
    )


_CAMP_CITE_ALLOWED_LAZY_DEPS: dict[str, frozenset[str]] = {
    "docx_io.py": frozenset({"docx", "lxml"}),
}


@pytest.mark.contract
def test_camp_cite_is_isolated_stdlib_dag() -> None:
    """src/camp_cite/ is a cycle-free DAG with zero essay_writer imports and zero module-level non-stdlib imports.

    Lazy (function-body only) ``docx`` and ``lxml`` imports are permitted exclusively
    inside ``src/camp_cite/docx_io.py``.
    """
    import sys

    assert CAMP_CITE_PACKAGE.is_dir()

    graph = _camp_cite_import_graph()
    assert "__init__" in graph.modules
    assert "model" in graph.modules
    assert "names" in graph.modules
    assert "identifiers" in graph.modules
    assert "pages" in graph.modules
    assert "casing" in graph.modules
    assert "registry" in graph.modules
    assert "docx_io" in graph.modules
    assert "engine" in graph.modules
    assert "styles.base" in graph.modules
    assert "styles.harvard_ctr" in graph.modules
    assert "styles.apa7" in graph.modules
    assert "styles.harvard_au" in graph.modules

    self_imports = sorted(edge for edge in graph.load_edges if edge[0] == edge[1])
    assert self_imports == []
    multi = [
        tuple(sorted(component))
        for component in _components(graph.modules, graph.load_edges)
        if len(component) > 1
    ]
    assert multi == []
    assert _cycle_breakers(graph) == set()
    assert _mutual_pairs(graph.load_edges | graph.deferred_edges) == set()

    engine_style_leaks = sorted(
        (source, target)
        for source, target in (graph.load_edges | graph.deferred_edges)
        if source == "engine"
        and (
            target == "styles.apa7"
            or target.startswith("styles.apa7.")
            or target == "styles.harvard_au"
            or target.startswith("styles.harvard_au.")
            or target == "styles.harvard_ctr"
            or target.startswith("styles.harvard_ctr.")
        )
    )
    assert engine_style_leaks == [], (
        f"camp_cite.engine must dispatch via StylePlugin instead of importing style packages: {engine_style_leaks}"
    )

    essay_writer_leaks: list[tuple[str, str]] = []
    non_stdlib_leaks: list[tuple[str, str, str]] = []
    for path in sorted(CAMP_CITE_PACKAGE.rglob("*.py")):
        rel = path.relative_to(CAMP_CITE_PACKAGE).as_posix()
        allowed_lazy = _CAMP_CITE_ALLOWED_LAZY_DEPS.get(rel, frozenset())
        walker = _Walker()
        walker.visit(_parse_module(path))
        for kind, node in walker.records:
            roots: list[str] = []
            if isinstance(node, ast.Import):
                roots = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                roots = [node.module.split(".")[0]]
            for root in roots:
                if root == PACKAGE_NAME:
                    essay_writer_leaks.append((rel, root))
                elif root != CAMP_CITE_NAME and root not in sys.stdlib_module_names:
                    if not (kind == "function" and root in allowed_lazy):
                        non_stdlib_leaks.append((rel, kind, root))
    assert essay_writer_leaks == []
    assert non_stdlib_leaks == []


DECISION_MODEL_PACKAGE = REPO / "src" / "decision_model"
DECISION_MODEL_NAME = "decision_model"


def _decision_model_module_id(path: Path) -> str:
    parts = list(path.relative_to(DECISION_MODEL_PACKAGE).parts)
    if parts[-1] == "__init__.py":
        parts = parts[:-1]
        if not parts:
            return "__init__"
    else:
        parts[-1] = parts[-1][: -len(".py")]
    return ".".join(parts)


def _decision_model_import_graph() -> ImportGraph:
    files: dict[str, Path] = {}
    for path in DECISION_MODEL_PACKAGE.rglob("*.py"):
        mod_id = _decision_model_module_id(path)
        if mod_id in files:
            raise AssertionError(f"two decision_model files share module id {mod_id}")
        files[mod_id] = path
    modules = set(files)
    packages = {name for name, path in files.items() if path.name == "__init__.py"}
    load: set[tuple[str, str]] = set()
    deferred: set[tuple[str, str]] = set()

    def _resolve_dm_from(current: str, node: ast.ImportFrom) -> str | None:
        if node.level == 0:
            mod = node.module or ""
            if mod == DECISION_MODEL_NAME:
                return "__init__"
            prefix = DECISION_MODEL_NAME + "."
            if mod.startswith(prefix):
                return mod[len(prefix) :]
            return None
        parts = _package_parts(current, packages)
        drop = node.level - 1
        if drop > len(parts):
            return None
        base = parts[: len(parts) - drop]
        if node.module:
            base.extend(node.module.split("."))
        return "__init__" if not base else ".".join(base)

    for mod_id, path in files.items():
        walker = _Walker()
        walker.visit(_parse_module(path))
        for kind, node in walker.records:
            targets: list[str] = []
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == DECISION_MODEL_NAME and "__init__" in modules:
                        targets.append("__init__")
                    elif alias.name.startswith(DECISION_MODEL_NAME + "."):
                        sub = alias.name[len(DECISION_MODEL_NAME) + 1 :]
                        if sub in modules:
                            targets.append(sub)
            else:
                base = _resolve_dm_from(mod_id, node)
                if base is not None:
                    if base in modules:
                        targets.append(base)
                    for alias in node.names:
                        if alias.name == "*":
                            continue
                        sub = alias.name if base == "__init__" else f"{base}.{alias.name}"
                        if sub in modules and sub not in targets:
                            targets.append(sub)
            for target in targets:
                if kind == "module":
                    load.add((mod_id, target))
                elif kind == "function":
                    deferred.add((mod_id, target))
    return ImportGraph(
        modules=frozenset(modules),
        load_edges=frozenset(load),
        deferred_edges=frozenset(deferred),
    )


@pytest.mark.contract
def test_decision_model_is_isolated_stdlib_dag() -> None:
    """src/decision_model/ is a portable cycle-free stdlib DAG with zero essay_writer imports."""
    import sys

    assert DECISION_MODEL_PACKAGE.is_dir()
    assert (DECISION_MODEL_PACKAGE / "py.typed").is_file()
    assert (DECISION_MODEL_PACKAGE / "README.md").is_file()
    assert not (PACKAGE / "research" / "decision_client.py").exists()
    assert not (PACKAGE / "research" / "decision_audit.py").exists()

    graph = _decision_model_import_graph()
    for required in (
        "__init__",
        "types",
        "scrubber",
        "transport",
        "sentinel",
        "cache",
        "providers",
        "runtime",
    ):
        assert required in graph.modules

    self_imports = sorted(edge for edge in graph.load_edges if edge[0] == edge[1])
    assert self_imports == []
    multi = [
        tuple(sorted(component))
        for component in _components(graph.modules, graph.load_edges)
        if len(component) > 1
    ]
    assert multi == []
    assert _cycle_breakers(graph) == set()
    assert _mutual_pairs(graph.load_edges | graph.deferred_edges) == set()

    essay_writer_leaks: list[tuple[str, str, str]] = []
    non_stdlib_leaks: list[tuple[str, str, str]] = []
    for path in sorted(DECISION_MODEL_PACKAGE.rglob("*.py")):
        rel = path.relative_to(DECISION_MODEL_PACKAGE).as_posix()
        walker = _Walker()
        walker.visit(_parse_module(path))
        for kind, node in walker.records:
            roots: list[str] = []
            if isinstance(node, ast.Import):
                roots = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                roots = [node.module.split(".")[0]]
            for root in roots:
                if root == PACKAGE_NAME:
                    essay_writer_leaks.append((rel, kind, root))
                elif root != DECISION_MODEL_NAME and root not in sys.stdlib_module_names:
                    non_stdlib_leaks.append((rel, kind, root))
    assert essay_writer_leaks == []
    assert non_stdlib_leaks == []


ESSAY_UI_PACKAGE = REPO / "src" / "essay_ui"
ESSAY_UI_NAME = "essay_ui"
_ESSAY_UI_FORBIDDEN_IMPORTS = frozenset(
    {
        PACKAGE_NAME,
        "sqlite3",
        "fcntl",
        "docx",
        "pypdfium2",
        "mcp",
    }
)
_ESSAY_UI_MODEL_FORBIDDEN_IO = frozenset(
    {
        "os",
        "pathlib",
        "io",
        "sqlite3",
        "fcntl",
        "subprocess",
        "socket",
        "urllib",
        "http",
        "shutil",
        "tempfile",
        "importlib",
    }
)


def _essay_ui_module_id(path: Path) -> str:
    parts = list(path.relative_to(ESSAY_UI_PACKAGE).parts)
    if parts[-1] == "__init__.py":
        parts = parts[:-1]
        if not parts:
            return "__init__"
    else:
        parts[-1] = parts[-1][: -len(".py")]
    return ".".join(parts)


def _essay_ui_import_graph() -> ImportGraph:
    files: dict[str, Path] = {}
    for path in ESSAY_UI_PACKAGE.rglob("*.py"):
        mod_id = _essay_ui_module_id(path)
        if mod_id in files:
            raise AssertionError(f"two essay_ui files share module id {mod_id}")
        files[mod_id] = path
    modules = set(files)
    packages = {name for name, path in files.items() if path.name == "__init__.py"}
    load: set[tuple[str, str]] = set()
    deferred: set[tuple[str, str]] = set()

    def _resolve_ui_from(current: str, node: ast.ImportFrom) -> str | None:
        if node.level == 0:
            mod = node.module or ""
            if mod == ESSAY_UI_NAME:
                return "__init__"
            prefix = ESSAY_UI_NAME + "."
            if mod.startswith(prefix):
                return mod[len(prefix) :]
            return None
        parts = _package_parts(current, packages)
        drop = node.level - 1
        if drop > len(parts):
            return None
        base = parts[: len(parts) - drop]
        if node.module:
            base.extend(node.module.split("."))
        return "__init__" if not base else ".".join(base)

    for mod_id, path in files.items():
        walker = _Walker()
        walker.visit(_parse_module(path))
        for kind, node in walker.records:
            targets: list[str] = []
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == ESSAY_UI_NAME and "__init__" in modules:
                        targets.append("__init__")
                    elif alias.name.startswith(ESSAY_UI_NAME + "."):
                        sub = alias.name[len(ESSAY_UI_NAME) + 1 :]
                        if sub in modules:
                            targets.append(sub)
            else:
                base = _resolve_ui_from(mod_id, node)
                if base is not None:
                    if base in modules:
                        targets.append(base)
                    for alias in node.names:
                        if alias.name == "*":
                            continue
                        sub = alias.name if base == "__init__" else f"{base}.{alias.name}"
                        if sub in modules and sub not in targets:
                            targets.append(sub)
            for target in targets:
                if kind == "module":
                    load.add((mod_id, target))
                elif kind == "function":
                    deferred.add((mod_id, target))
    return ImportGraph(
        modules=frozenset(modules),
        load_edges=frozenset(load),
        deferred_edges=frozenset(deferred),
    )


@pytest.mark.contract
def test_essay_ui_is_isolated_stdlib_dag() -> None:
    """src/essay_ui/ is a cycle-free stdlib-only DAG with a pure zero-I/O model."""
    import sys

    assert ESSAY_UI_PACKAGE.is_dir()
    assert (ESSAY_UI_PACKAGE / "py.typed").is_file()
    assert (ESSAY_UI_PACKAGE / "assets" / "sources.html").is_file()

    graph = _essay_ui_import_graph()
    for required in (
        "__init__",
        "sources_model",
        "activity_model",
        "draft_model",
        "writing_sheet_model",
        "resources",
    ):
        assert required in graph.modules

    self_imports = sorted(edge for edge in graph.load_edges if edge[0] == edge[1])
    assert self_imports == []
    multi = [
        tuple(sorted(component))
        for component in _components(graph.modules, graph.load_edges)
        if len(component) > 1
    ]
    assert multi == []
    assert _cycle_breakers(graph) == set()
    assert _mutual_pairs(graph.load_edges | graph.deferred_edges) == set()

    forbidden_leaks: list[tuple[str, str, str]] = []
    non_stdlib_leaks: list[tuple[str, str, str]] = []
    model_io_leaks: list[tuple[str, str]] = []
    for path in sorted(ESSAY_UI_PACKAGE.rglob("*.py")):
        rel = path.relative_to(ESSAY_UI_PACKAGE).as_posix()
        walker = _Walker()
        walker.visit(_parse_module(path))
        for kind, node in walker.records:
            roots: list[str] = []
            if isinstance(node, ast.Import):
                roots = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                roots = [node.module.split(".")[0]]
            for root in roots:
                if root in _ESSAY_UI_FORBIDDEN_IMPORTS:
                    forbidden_leaks.append((rel, kind, root))
                elif root != ESSAY_UI_NAME and root not in sys.stdlib_module_names:
                    non_stdlib_leaks.append((rel, kind, root))
                if (
                    rel
                    in (
                        "_sources_card_codec.py",
                        "_sources_codec.py",
                        "_sources_types.py",
                        "_sources_usage.py",
                        "sources_model.py",
                        "activity_model.py",
                        "activity_text.py",
                        "draft_model.py",
                        "writing_sheet_model.py",
                    )
                    and root in _ESSAY_UI_MODEL_FORBIDDEN_IO
                ):
                    model_io_leaks.append((kind, root))
    assert forbidden_leaks == []
    assert non_stdlib_leaks == []
    assert model_io_leaks == []


_ALLOWED_CTYPES_OWNERS: dict[str, frozenset[str]] = {
    "essay_writer": frozenset(
        {
            "citations.pdf_slice",
            "install.quarantine",
            "workspace.durable",
            "workspace.windows_acl",
        }
    ),
    "decision_model": frozenset({"cache"}),
    "essay_ui": frozenset(),
    "camp_cite": frozenset(),
}


def test_ctypes_and_winreg_ownership_boundaries() -> None:
    """Native OS bindings (ctypes/winreg) stay confined to explicit allowed owner modules."""
    for pkg_name, allowed in _ALLOWED_CTYPES_OWNERS.items():
        pkg_root = REPO / "src" / pkg_name
        ctypes_importers: list[str] = []
        winreg_importers: list[str] = []
        for path in sorted(pkg_root.rglob("*.py")):
            parts = list(path.relative_to(pkg_root).parts)
            if parts[-1] == "__init__.py":
                parts = parts[:-1]
                mod_id = ".".join(parts) if parts else "__init__"
            else:
                parts[-1] = parts[-1][: -len(".py")]
                mod_id = ".".join(parts)
            if mod_id == "_vendor" or mod_id.startswith("_vendor."):
                continue
            tree = _parse_module(path)
            found_ctypes = False
            found_winreg = False
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        root = alias.name.split(".")[0]
                        if root == "ctypes":
                            found_ctypes = True
                        elif root == "winreg":
                            found_winreg = True
                elif isinstance(node, ast.ImportFrom):
                    root = (node.module or "").split(".")[0]
                    if root == "ctypes":
                        found_ctypes = True
                    elif root == "winreg":
                        found_winreg = True
            if found_ctypes:
                ctypes_importers.append(mod_id)
            if found_winreg:
                winreg_importers.append(mod_id)
        assert frozenset(ctypes_importers) == allowed, (
            f"{pkg_name}: ctypes importers {sorted(ctypes_importers)} != {sorted(allowed)}"
        )
        assert winreg_importers == [], f"{pkg_name}: unexpected winreg importers {winreg_importers}"


@pytest.mark.contract
def test_engine_package_uses_lazy_facade() -> None:
    """essay_writer.engine exposes its public API lazily with no eager load edges."""
    import essay_writer.engine as eng
    import essay_writer.engine.fsm as fsm
    import essay_writer.engine.sequence_eval as se

    graph = import_graph()
    engine_load_targets = {target for source, target in graph.load_edges if source == "engine"}
    assert engine_load_targets == set()
    assert set(eng.__all__) == set(eng._EXPORT_SUBMODULES)
    assert eng.Phase is fsm.Phase
    assert eng.derive_phase is se.derive_phase
    with pytest.raises(AttributeError, match="has no attribute 'does_not_exist_attr'"):
        _ = eng.does_not_exist_attr
