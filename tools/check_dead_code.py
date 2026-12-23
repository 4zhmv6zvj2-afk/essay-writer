"""Enforce a downward-only unused-symbol ratchet across ``src/`` Python modules.

Tracks top-level functions, async functions, classes, and private class methods
that are never referenced anywhere under ``src/`` outside their own AST
subtree. Existing unreferenced symbols are pinned in ``LEGACY_UNUSED_SYMBOLS``
so the baseline can shrink but never grow, and stale entries must be removed
in the same change.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import sys
from collections import Counter
from collections.abc import Collection
from pathlib import Path
from types import ModuleType


def _load_file_sizes() -> ModuleType:
    """Load ``check_file_sizes.py`` from this directory without putting it on sys.path."""
    path = Path(__file__).resolve().parent / "check_file_sizes.py"
    name = "_essay_writer_check_file_sizes_shared"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_file_sizes = _load_file_sizes()

ENTRY_POINT_SYMBOLS: frozenset[tuple[str, str]] = frozenset(
    {("src/essay_writer/server.py", "main")}
)

LEGACY_UNUSED_SYMBOLS: frozenset[tuple[str, str]] = frozenset(
    {
        ("src/decision_model/providers.py", "provider_priority_order"),
        ("src/essay_writer/brief/assignment_gate.py", "assignment_silence_gaps"),
        ("src/essay_writer/brief/assignment_gate.py", "cover_field_rows"),
        ("src/essay_writer/brief/assignment_gate.py", "cover_lines_from_field_rows"),
        ("src/essay_writer/brief/assignment_gate.py", "extract_marking_table"),
        ("src/essay_writer/brief/assignment_gate.py", "percentage_weights_only"),
        ("src/essay_writer/brief/assignment_gate.py", "remember_registration"),
        ("src/essay_writer/brief/assignment_gate.py", "top_column_quote"),
        ("src/essay_writer/brief/brief_checks.py", "before_word"),
        ("src/essay_writer/brief/brief_checks.py", "check_genre"),
        ("src/essay_writer/brief/brief_checks.py", "word_rules_for"),
        ("src/essay_writer/brief/brief_contract.py", "register_mapping"),
        ("src/essay_writer/brief/brief_contract.py", "unregister_mapping"),
        ("src/essay_writer/brief/brief_io.py", "brief_path"),
        ("src/essay_writer/brief/cover_spec.py", "ensure_house_cover_lines_from_resolved"),
        ("src/essay_writer/brief/cover_spec.py", "missing_cover_fields_from_resolved"),
        ("src/essay_writer/brief/diary.py", "section_word_plan"),
        ("src/essay_writer/citations/citation_grounding.py", "in_text_page_issues"),
        ("src/essay_writer/citations/cite_open.py", "extract_printed_page_index_map"),
        ("src/essay_writer/citations/textutil.py", "same_author_initials"),
        ("src/essay_writer/citations/writer_markers.py", "check_writer_pack"),
        ("src/essay_writer/decisions/audit_cache.py", "reset_audit_cache_for_tests"),
        ("src/essay_writer/decisions/claim_audit.py", "audit_draft_claims"),
        ("src/essay_writer/decisions/claim_audit.py", "audit_draft_claims_multimodal"),
        ("src/essay_writer/diagnostics/debug_log.py", "essay_debug_wipe"),
        ("src/essay_writer/diagnostics/debug_log.py", "log_word_step"),
        ("src/essay_writer/diagnostics/debug_log.py", "note_mid_office"),
        ("src/essay_writer/diagnostics/debug_log.py", "traced"),
        ("src/essay_writer/domain/claim_audit.py", "_content_tokens"),
        ("src/essay_writer/domain/claim_audit.py", "_extract_keyword_block"),
        ("src/essay_writer/domain/claim_audit.py", "_extract_page_block"),
        ("src/essay_writer/install/keys_dialog_win.py", "build_selftest_script"),
        ("src/essay_writer/install/python_bootstrap.py", "bootstrap"),
        ("src/essay_writer/install/python_bootstrap.py", "provision"),
        ("src/essay_writer/install/python_bootstrap.py", "venv_python"),
        ("src/essay_writer/install/setup.py", "mid_office"),
        ("src/essay_writer/install/setup.py", "setup_prompt"),
        ("src/essay_writer/research/downloads.py", "_fetch_bucket"),
        ("src/essay_writer/research/papers_to_download.py", "_short_match"),
        ("src/essay_writer/research/research.py", "_surface_refuse"),
        ("src/essay_writer/research/safe_url.py", "validate_url"),
        ("src/essay_writer/research/saved_sources.py", "reference_entries_for_token"),
        ("src/essay_writer/research/saved_sources.py", "usable_sources"),
        ("src/essay_writer/research/sources.py", "author_groups"),
        ("src/essay_writer/research/sources.py", "stored_for_part"),
        ("src/essay_writer/runtime_data.py", "tip_sheet_text"),
        ("src/essay_writer/server.py", "build_vnext_review_server"),
        ("src/essay_writer/server.py", "build_vnext_server"),
        ("src/essay_writer/word/docx_primitives.py", "iter_table_tc_elements"),
        ("src/essay_writer/word/docx_primitives.py", "write_body"),
        ("src/essay_writer/word/essay_draft.py", "_append_citations"),
        ("src/essay_writer/word/essay_draft.py", "bibliography_sources"),
        ("src/essay_writer/word/render.py", "count_rendered_words"),
        ("src/essay_writer/word/render.py", "read_citation_fields"),
        ("src/essay_writer/word/writing_sheet.py", "build_writing_sheet"),
        ("src/essay_writer/workspace/durable.py", "_is_os_root_symlink"),
        ("src/essay_writer/workspace/durable.py", "is_lock_held"),
        ("src/essay_writer/workspace/known_paths.py", "_read_json"),
        ("src/essay_writer/workspace/roll_forward.py", "write_roll_record"),
    }
)


def _is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _extract_all_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for stmt in tree.body:
        value: ast.expr | None = None
        if isinstance(stmt, ast.Assign):
            if any(
                isinstance(target, ast.Name) and target.id == "__all__" for target in stmt.targets
            ):
                value = stmt.value
        elif isinstance(stmt, ast.AnnAssign):
            if isinstance(stmt.target, ast.Name) and stmt.target.id == "__all__":
                value = stmt.value
        elif (
            isinstance(stmt, ast.AugAssign)
            and isinstance(stmt.op, ast.Add)
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == "__all__"
        ):
            value = stmt.value
        if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
            for element in value.elts:
                if isinstance(element, ast.Constant) and isinstance(element.value, str):
                    names.add(element.value)
    return names


def _iter_references(node: ast.AST) -> list[str]:
    refs: list[str] = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            refs.append(sub.id)
        elif isinstance(sub, ast.Attribute):
            refs.append(sub.attr)
        elif isinstance(sub, ast.ImportFrom):
            for alias in sub.names:
                refs.append(alias.name)
    return refs


def check_dead_code(
    root: Path,
    *,
    legacy_unused: Collection[tuple[str, str]] | None = None,
    strict_no_stale: bool = True,
) -> list[str]:
    """Return human-readable violations for unreferenced symbols under ``src/``."""
    allowlist = frozenset(LEGACY_UNUSED_SYMBOLS if legacy_unused is None else legacy_unused)
    files, violations = _file_sizes.collect_src_python_files(root)
    if (
        not files
        and violations
        and any(
            v.startswith(("SYMLINK VIOLATION: src ", "MISSING SRC DIRECTORY:")) for v in violations
        )
    ):
        return violations

    global_refs: Counter[str] = Counter()
    candidates: list[tuple[str, str, str, int, ast.AST]] = []

    for rel, text in files:
        try:
            tree = ast.parse(text, filename=rel)
        except SyntaxError as exc:
            violations.append(f"SYNTAX ERROR: {rel}: {exc} (fix invalid Python syntax)")
            continue

        global_refs.update(_iter_references(tree))
        exported = _extract_all_names(tree)

        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = stmt.name
                if (
                    not _is_dunder(name)
                    and name not in exported
                    and not stmt.decorator_list
                    and (rel, name) not in ENTRY_POINT_SYMBOLS
                ):
                    candidates.append((rel, name, name, stmt.lineno, stmt))
                if isinstance(stmt, ast.ClassDef):
                    for member in stmt.body:
                        if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            member_name = member.name
                            if (
                                member_name.startswith("_")
                                and not _is_dunder(member_name)
                                and not member.decorator_list
                            ):
                                candidates.append(
                                    (
                                        rel,
                                        f"{stmt.name}.{member_name}",
                                        member_name,
                                        member.lineno,
                                        member,
                                    )
                                )

    unused: dict[tuple[str, str], int] = {}
    for rel, qualname, symbol_name, lineno, node in candidates:
        self_refs = sum(1 for ref in _iter_references(node) if ref == symbol_name)
        if global_refs[symbol_name] - self_refs <= 0:
            unused[(rel, qualname)] = lineno

    for rel, qualname in sorted(unused):
        if (rel, qualname) not in allowlist:
            lineno = unused[(rel, qualname)]
            violations.append(
                f"UNUSED SYMBOL: {rel}:{lineno}: {qualname} is never referenced under src/. "
                "Delete dead code, export it in __all__ if it is public API, or wire its caller."
            )

    if strict_no_stale:
        for rel, qualname in sorted(allowlist):
            if (rel, qualname) not in unused:
                violations.append(
                    f"STALE UNUSED SYMBOL ALLOWLIST: {rel}: {qualname} is now referenced or removed. "
                    "Remove it from LEGACY_UNUSED_SYMBOLS in tools/check_dead_code.py."
                )

    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="repository root containing src/",
    )
    parsed = parser.parse_args(argv)
    violations = check_dead_code(parsed.root, strict_no_stale=True)
    if violations:
        for line in violations:
            sys.stderr.write(f"{line}\n")
        return 1
    sys.stdout.write(f"dead code ok ({len(LEGACY_UNUSED_SYMBOLS)} legacy unused symbols, 0 new)\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
