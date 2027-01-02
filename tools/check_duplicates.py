"""Enforce a downward-only AST duplicate-code ratchet across ``src/`` Python modules.

Detects identical normalized AST function bodies and rolling statement windows
across non-excluded ``src/`` Python files. Technical-debt duplicate groups live
in ``LEGACY_DUPLICATE_GROUPS`` (downward-only ratchet), while intentional
standalone-package duplicates (where compartment boundaries forbid cross-package
imports) live in ``INTENTIONAL_STANDALONE_DUPLICATES``; resolved entries in
either table must be removed in the same change.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import sys
from collections import defaultdict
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

MIN_FUNC_STATEMENTS: int = 6
MIN_FUNC_LINES: int = 12
WINDOW_STATEMENTS: int = 8
MIN_WINDOW_LINES: int = 15

INTENTIONAL_STANDALONE_DUPLICATES: frozenset[tuple[tuple[str, str], ...]] = frozenset(
    {
        (
            ("src/decision_model/cache.py", "_is_allowed_os_link"),
            ("src/essay_ui/resources.py", "_is_allowed_os_link"),
        ),
    }
)

LEGACY_DUPLICATE_GROUPS: frozenset[tuple[tuple[str, str], ...]] = frozenset()


def _strip_docstring(stmts: list[ast.stmt]) -> list[ast.stmt]:
    if (
        stmts
        and isinstance(stmts[0], ast.Expr)
        and isinstance(stmts[0].value, ast.Constant)
        and isinstance(stmts[0].value.value, str)
    ):
        return stmts[1:]
    return stmts


def _span_lines(stmts: list[ast.stmt]) -> tuple[int, int]:
    first = stmts[0]
    last = stmts[-1]
    start = getattr(first, "lineno", 0)
    end = getattr(last, "end_lineno", None) or getattr(last, "lineno", 0)
    return start, end - start + 1


def _hash_statements(stmts: list[ast.stmt]) -> str:
    payload = "\n".join(ast.dump(stmt, include_attributes=False) for stmt in stmts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _format_group_with_lines(
    group: tuple[tuple[str, str], ...],
    line_map: dict[tuple[str, str], int],
) -> str:
    return " <-> ".join(f"{rel}:{line_map[(rel, qual)]} ({qual})" for rel, qual in group)


def _format_group(group: tuple[tuple[str, str], ...]) -> str:
    return " <-> ".join(f"{rel} ({qual})" for rel, qual in group)


def check_duplicates(
    root: Path,
    *,
    legacy_groups: Collection[tuple[tuple[str, str], ...]] | None = None,
    intentional_groups: Collection[tuple[tuple[str, str], ...]] | None = None,
    strict_no_stale: bool = True,
) -> list[str]:
    """Return human-readable violations for duplicated normalized AST blocks under ``src/``."""
    active_legacy = frozenset(LEGACY_DUPLICATE_GROUPS if legacy_groups is None else legacy_groups)
    if intentional_groups is None:
        active_intentional = (
            frozenset(INTENTIONAL_STANDALONE_DUPLICATES) if legacy_groups is None else frozenset()
        )
    else:
        active_intentional = frozenset(intentional_groups)
    allowlist = active_legacy | active_intentional

    files, violations = _file_sizes.collect_src_python_files(root)
    if (
        not files
        and violations
        and any(
            v.startswith(("SYMLINK VIOLATION: src ", "MISSING SRC DIRECTORY:")) for v in violations
        )
    ):
        return violations

    for group in sorted(active_legacy & active_intentional):
        formatted = _format_group(group)
        violations.append(
            f"DUPLICATE ALLOWLIST OVERLAP: {formatted} appears in both "
            "LEGACY_DUPLICATE_GROUPS and INTENTIONAL_STANDALONE_DUPLICATES in "
            "tools/check_duplicates.py. Keep it in only one table."
        )

    func_buckets: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
    window_buckets: dict[str, list[tuple[str, str, int]]] = defaultdict(list)

    for rel, text in files:
        try:
            tree = ast.parse(text, filename=rel)
        except SyntaxError as exc:
            violations.append(f"SYNTAX ERROR: {rel}: {exc} (fix invalid Python syntax)")
            continue

        def _visit(node: ast.AST, stack: tuple[str, ...], current_rel: str = rel) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.ClassDef):
                    _visit(child, (*stack, child.name), current_rel)
                elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    qual = ".".join((*stack, child.name))
                    body = _strip_docstring(child.body)
                    if len(body) >= MIN_FUNC_STATEMENTS:
                        start, span = _span_lines(body)
                        if span >= MIN_FUNC_LINES:
                            func_buckets[_hash_statements(body)].append((current_rel, qual, start))
                    if len(body) >= WINDOW_STATEMENTS:
                        for index in range(len(body) - WINDOW_STATEMENTS + 1):
                            window = body[index : index + WINDOW_STATEMENTS]
                            start, span = _span_lines(window)
                            if span >= MIN_WINDOW_LINES:
                                window_buckets[_hash_statements(window)].append(
                                    (current_rel, qual, start)
                                )
                    _visit(child, (*stack, child.name, "<locals>"), current_rel)
                else:
                    _visit(child, stack, current_rel)

        _visit(tree, ())

    discovered: dict[tuple[tuple[str, str], ...], dict[tuple[str, str], int]] = {}
    for buckets in (func_buckets, window_buckets):
        for occurrences in buckets.values():
            group = tuple(sorted({(rel, qual) for rel, qual, _ in occurrences}))
            if len(group) < 2:
                continue
            line_map = discovered.setdefault(group, {})
            for rel, qual, start in occurrences:
                key = (rel, qual)
                if key not in line_map or start < line_map[key]:
                    line_map[key] = start

    for group in sorted(discovered):
        if group not in allowlist:
            formatted = _format_group_with_lines(group, discovered[group])
            violations.append(
                f"DUPLICATE CODE: {formatted} share an identical normalized AST block. "
                "Extract a shared helper instead of duplicating logic."
            )

    if strict_no_stale:
        for group in sorted(active_legacy):
            if group not in discovered:
                formatted = _format_group(group)
                violations.append(
                    f"STALE DUPLICATE ALLOWLIST: {formatted} no longer duplicates code. "
                    "Remove it from LEGACY_DUPLICATE_GROUPS in tools/check_duplicates.py."
                )
        for group in sorted(active_intentional):
            if group not in discovered:
                formatted = _format_group(group)
                violations.append(
                    f"STALE INTENTIONAL DUPLICATE: {formatted} no longer duplicates code. "
                    "Remove it from INTENTIONAL_STANDALONE_DUPLICATES in tools/check_duplicates.py."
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
    violations = check_duplicates(parsed.root, strict_no_stale=True)
    if violations:
        for line in violations:
            sys.stderr.write(f"{line}\n")
        return 1
    sys.stdout.write(
        f"duplicates ok ({len(LEGACY_DUPLICATE_GROUPS)} legacy duplicate groups, "
        f"{len(INTENTIONAL_STANDALONE_DUPLICATES)} intentional standalone, 0 new)\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
