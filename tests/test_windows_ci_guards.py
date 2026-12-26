"""Contract guards catching recurring Windows CI path and platform traps statically."""

from __future__ import annotations

import ast
import textwrap
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = ROOT / "tests"
SRC_ROOT = ROOT / "src"
SRC_DIR = SRC_ROOT / "essay_writer"

_POSIX_HOME_PREFIXES = ("/Users/", "/Volumes/", "/home/")
_POSIX_MODE_MASKS = frozenset({0o002, 0o020, 0o022, 0o077, 0o007, 0o070})
_POSIX_STAT_ATTRS = frozenset({"S_IWOTH", "S_IWGRP", "S_IRWXO", "S_IRWXG"})

_ALLOWED_CROSS_PLATFORM_POSIX_PATH_TESTS: frozenset[tuple[str, str]] = frozenset(
    {
        (
            "test_windows_paths_junctions_redaction",
            "test_posix_style_paths_scrubbed_and_refused_cross_platform",
        ),
    }
)

_LEGACY_POSIX_MODE_GUARD_EXEMPTIONS: frozenset[tuple[str, str]] = frozenset(
    {
        ("src/essay_writer/install/dsh_plugin/cli.py", "is_stop_walk_root"),
        ("src/essay_writer/workspace/system_paths.py", "collect_shared_temp_roots"),
    }
)

_CANONICAL_IS_LINK_HELPERS: frozenset[tuple[str, str]] = frozenset(
    {
        ("src/camp_cite/_docx_security.py", "_is_link"),
        ("src/decision_model/cache_fs.py", "is_link"),
        ("src/essay_ui/resources.py", "_is_link"),
        ("src/essay_writer/workspace/durable.py", "is_link"),
    }
)


def _node_mentions_windows_literal(node: ast.AST) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and child.value in {"win32", "nt"}:
            return True
    return False


def _is_skipif_windows_decorator(dec: ast.expr) -> bool:
    if not isinstance(dec, ast.Call):
        return False
    func = dec.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    if name != "skipif" or not dec.args:
        return False
    return _node_mentions_windows_literal(dec.args[0])


def _module_skips_windows(tree: ast.Module) -> bool:
    for stmt in tree.body:
        target_names: list[str] = []
        value: ast.expr | None = None
        if isinstance(stmt, ast.Assign):
            target_names = [t.id for t in stmt.targets if isinstance(t, ast.Name)]
            value = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            target_names = [stmt.target.id]
            value = stmt.value
        if "pytestmark" not in target_names or value is None:
            continue
        items = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
        if any(_is_skipif_windows_decorator(item) for item in items):
            return True
    return False


def _is_attr_cmp(node: ast.AST, obj_name: str, attr_name: str, literal: str) -> tuple[bool, bool]:
    """Return ``(matches, is_not_equal)`` for ``<obj>.<attr> ==/!= <literal>``."""
    if not isinstance(node, ast.Compare) or len(node.ops) != 1 or len(node.comparators) != 1:
        return False, False
    op = node.ops[0]
    if not isinstance(op, (ast.Eq, ast.NotEq)):
        return False, False
    left, right = node.left, node.comparators[0]
    for attr_side, const_side in ((left, right), (right, left)):
        if (
            isinstance(attr_side, ast.Attribute)
            and isinstance(attr_side.value, ast.Name)
            and attr_side.value.id == obj_name
            and attr_side.attr == attr_name
            and isinstance(const_side, ast.Constant)
            and const_side.value == literal
        ):
            return True, isinstance(op, ast.NotEq)
    return False, False


def _test_guards_posix_body(test: ast.expr) -> bool:
    for obj, attr, lit in (("os", "name", "nt"), ("sys", "platform", "win32")):
        matched, is_neq = _is_attr_cmp(test, obj, attr, lit)
        if matched and is_neq:
            return True
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return _test_guards_windows_body(test.operand)
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        return any(_test_guards_posix_body(val) for val in test.values)
    return False


def _test_guards_windows_body(test: ast.expr) -> bool:
    for obj, attr, lit in (("os", "name", "nt"), ("sys", "platform", "win32")):
        matched, is_neq = _is_attr_cmp(test, obj, attr, lit)
        if matched and not is_neq:
            return True
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        return any(_test_guards_windows_body(val) for val in test.values)
    return False


def _extract_leading_str(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr) and node.values:
        first = node.values[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            return first.value
    return None


def find_posix_path_calls_in_tests(
    source: str,
    rel_path: str,
    *,
    allowlist: frozenset[tuple[str, str]] = _ALLOWED_CROSS_PLATFORM_POSIX_PATH_TESTS,
    matched_allowlist: set[tuple[str, str]] | None = None,
) -> list[str]:
    """Flag unguarded ``Path('/Users/...')``, ``Path('/Volumes/...')``, ``Path('/home/...')`` calls."""
    if "Path(" not in source or not any(prefix in source for prefix in _POSIX_HOME_PREFIXES):
        return []
    tree = ast.parse(source, filename=rel_path)
    if _module_skips_windows(tree):
        return []
    stem = Path(rel_path).stem
    violations: list[str] = []

    def visit_node(node: ast.AST, func_name: str, posix_guarded: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if any(_is_skipif_windows_decorator(d) for d in node.decorator_list):
                return
            next_func = (
                node.name
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                else func_name
            )
            for child in node.body:
                visit_node(child, next_func, posix_guarded)
            return

        if isinstance(node, ast.If):
            visit_node(node.test, func_name, posix_guarded)
            body_guarded = posix_guarded or _test_guards_posix_body(node.test)
            orelse_guarded = posix_guarded or _test_guards_windows_body(node.test)
            for child in node.body:
                visit_node(child, func_name, body_guarded)
            for child in node.orelse:
                visit_node(child, func_name, orelse_guarded)
            return

        if isinstance(node, ast.Call) and not posix_guarded and node.args:
            fn = node.func
            fn_name = (
                fn.id
                if isinstance(fn, ast.Name)
                else (fn.attr if isinstance(fn, ast.Attribute) else "")
            )
            if fn_name == "Path":
                leading = _extract_leading_str(node.args[0])
                if leading is not None and leading.startswith(_POSIX_HOME_PREFIXES):
                    key = (stem, func_name)
                    if key in allowlist:
                        if matched_allowlist is not None:
                            matched_allowlist.add(key)
                    else:
                        violations.append(
                            f"{rel_path}:{node.lineno}: Path({leading!r}) flips '/' to '\\\\' on Windows; "
                            "use PurePosixPath(...) or tmp_path instead "
                            "(or guard with os.name != 'nt' / @pytest.mark.skipif(sys.platform == 'win32', ...))."
                        )

        for child in ast.iter_child_nodes(node):
            visit_node(child, func_name, posix_guarded)

    for stmt in tree.body:
        visit_node(stmt, "<module>", False)
    return violations


def _function_has_os_name_nt_check(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        matched, _ = _is_attr_cmp(node, "os", "name", "nt")
        if matched:
            return True
    return False


def _function_has_sys_platform_win32_check(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        matched, _ = _is_attr_cmp(node, "sys", "platform", "win32")
        if matched:
            return True
    return False


def _function_has_posix_uid_guard(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if isinstance(node, ast.Constant) and node.value in {"getuid", "geteuid"}:
            return True
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
            and node.attr in {"getuid", "geteuid"}
        ):
            return True
    return False


def _function_has_posix_mode_bit_check(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitAnd):
            for side in (node.left, node.right):
                if (
                    isinstance(side, ast.Constant)
                    and isinstance(side.value, int)
                    and side.value in _POSIX_MODE_MASKS
                ):
                    return True
                if isinstance(side, ast.Attribute) and side.attr in _POSIX_STAT_ATTRS:
                    return True
    return False


def _function_calls_chmod(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "chmod"
        ):
            return True
    return False


def find_win32_only_posix_mode_guards(
    source: str,
    rel_path: str,
    *,
    allowlist: frozenset[tuple[str, str]] = _LEGACY_POSIX_MODE_GUARD_EXEMPTIONS,
    matched_allowlist: set[tuple[str, str]] | None = None,
) -> list[str]:
    """Flag POSIX mode-bit checks or win32-gated chmod calls missing an ``os.name == 'nt'`` guard."""
    if not (
        ("chmod" in source and "win32" in source)
        or (
            "&" in source
            and any(
                tok in source
                for tok in ("st_mode", "0o", "0O", "S_IWOTH", "S_IWGRP", "S_IRWXO", "S_IRWXG")
            )
        )
    ):
        return []
    tree = ast.parse(source, filename=rel_path)
    violations: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        has_mode_bits = _function_has_posix_mode_bit_check(node)
        has_chmod = _function_calls_chmod(node)
        has_win32 = _function_has_sys_platform_win32_check(node)
        if not has_mode_bits and not (has_chmod and has_win32):
            continue
        if _function_has_os_name_nt_check(node) or _function_has_posix_uid_guard(node):
            continue
        key = (rel_path, node.name)
        if key in allowlist:
            if matched_allowlist is not None:
                matched_allowlist.add(key)
            continue
        violations.append(
            f"{rel_path}:{node.lineno}: {node.name} checks POSIX permission/mode bits or win32-gated chmod "
            "without an os.name == 'nt' guard (gating solely on sys.platform == 'win32' breaks on Windows "
            "when tests monkeypatch sys.platform); guard with os.name == 'nt' / os.name != 'nt'."
        )
    return violations


def find_unguarded_backslash_path_checks(source: str, rel_path: str) -> list[str]:
    """Flag ``'\\\\' in <path_var>`` on filesystem path variables without an ``os.name == 'nt'`` guard."""
    if (
        "Path(" not in source
        or "\\" not in source
        or ("is_absolute" not in source and "resolve" not in source)
    ):
        return []
    tree = ast.parse(source, filename=rel_path)
    violations: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if _function_has_os_name_nt_check(node):
            continue
        path_vars: set[str] = set()
        slash_checked_vars: set[str] = set()
        has_abs_or_resolve = False
        backslash_cmps: list[tuple[int, str]] = []

        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                fn = child.func
                fn_name = (
                    fn.id
                    if isinstance(fn, ast.Name)
                    else (fn.attr if isinstance(fn, ast.Attribute) else "")
                )
                if fn_name == "Path" and child.args and isinstance(child.args[0], ast.Name):
                    path_vars.add(child.args[0].id)
                if isinstance(fn, ast.Attribute) and fn.attr in {"is_absolute", "resolve"}:
                    has_abs_or_resolve = True
            elif (
                isinstance(child, ast.Compare)
                and len(child.ops) == 1
                and len(child.comparators) == 1
            ):
                op = child.ops[0]
                left, right = child.left, child.comparators[0]
                if (
                    isinstance(op, (ast.In, ast.NotIn))
                    and isinstance(left, ast.Constant)
                    and isinstance(right, ast.Name)
                ):
                    if left.value == "/":
                        slash_checked_vars.add(right.id)
                    elif left.value == "\\" and isinstance(op, ast.In):
                        backslash_cmps.append((child.lineno, right.id))

        if not has_abs_or_resolve or not path_vars:
            continue
        for lineno, var_name in backslash_cmps:
            if var_name in path_vars and var_name not in slash_checked_vars:
                violations.append(
                    f"{rel_path}:{lineno}: {node.name} checks '\\\\' in {var_name!r} on a filesystem path "
                    "without an os.name == 'nt' guard (breaks Windows drive paths); "
                    "handle Windows drive paths under 'if os.name == \"nt\":' before rejecting backslashes."
                )
    return violations


def find_bare_is_symlink_calls(
    source: str,
    rel_path: str,
    *,
    allowlist: frozenset[tuple[str, str]] = _CANONICAL_IS_LINK_HELPERS,
    matched_allowlist: set[tuple[str, str]] | None = None,
) -> list[str]:
    """Flag bare ``.is_symlink()`` calls outside canonical junction-safe ``is_link`` helpers."""
    if "is_symlink" not in source:
        return []
    tree = ast.parse(source, filename=rel_path)
    violations: list[str] = []

    def visit_node(node: ast.AST, func_name: str) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for child in ast.iter_child_nodes(node):
                visit_node(child, node.name)
            return
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "is_symlink"
        ):
            key = (rel_path, func_name)
            if key in allowlist:
                if matched_allowlist is not None:
                    matched_allowlist.add(key)
            else:
                violations.append(
                    f"{rel_path}:{node.lineno}: {func_name} calls {ast.unparse(node)}. "
                    "Use junction-safe is_link(path) instead of bare path.is_symlink() "
                    "so Windows NTFS junctions cannot bypass symlink guards."
                )
        for child in ast.iter_child_nodes(node):
            visit_node(child, func_name)

    visit_node(tree, "<module>")
    return violations


def test_tests_avoid_unguarded_posix_home_and_volume_path_calls() -> None:
    matched_allowlist: set[tuple[str, str]] = set()
    violations: list[str] = []
    for path in sorted(TESTS_DIR.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        violations.extend(
            find_posix_path_calls_in_tests(
                path.read_text(encoding="utf-8"),
                rel,
                matched_allowlist=matched_allowlist,
            )
        )
    assert not violations, "\n".join(violations)
    stale = _ALLOWED_CROSS_PLATFORM_POSIX_PATH_TESTS - matched_allowlist
    assert not stale, f"Remove stale Windows guard allowlist entries: {sorted(stale)}"


def test_src_posix_mode_guards_check_os_name_nt() -> None:
    matched_allowlist: set[tuple[str, str]] = set()
    violations: list[str] = []
    for path in sorted(SRC_DIR.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        violations.extend(
            find_win32_only_posix_mode_guards(
                path.read_text(encoding="utf-8"),
                rel,
                matched_allowlist=matched_allowlist,
            )
        )
    assert not violations, "\n".join(violations)
    stale = _LEGACY_POSIX_MODE_GUARD_EXEMPTIONS - matched_allowlist
    assert not stale, f"Remove stale POSIX mode guard exemptions: {sorted(stale)}"


def test_src_filesystem_path_backslash_checks_guard_os_name_nt() -> None:
    violations: list[str] = []
    for path in sorted(SRC_DIR.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        violations.extend(
            find_unguarded_backslash_path_checks(path.read_text(encoding="utf-8"), rel)
        )
    assert not violations, "\n".join(violations)


def test_no_bare_is_symlink_in_src() -> None:
    matched_allowlist: set[tuple[str, str]] = set()
    violations: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if "/_vendor/" in rel:
            continue
        violations.extend(
            find_bare_is_symlink_calls(
                path.read_text(encoding="utf-8"),
                rel,
                matched_allowlist=matched_allowlist,
            )
        )
    assert not violations, "\n".join(violations)
    stale = _CANONICAL_IS_LINK_HELPERS - matched_allowlist
    assert not stale, f"Remove stale canonical is_link helper entries: {sorted(stale)}"


def test_posix_path_guard_flags_violation_and_accepts_compliant_forms() -> None:
    bad = textwrap.dedent(
        """\
        from pathlib import Path

        def test_example() -> None:
            user = "student"
            p = Path("/Users/student/Documents/draft.docx")
            v = Path("/Volumes/ResearchDrive/paper.pdf")
            h = Path("/home/alice/notes.md")
            f = Path(f"/Users/{user}/notes.md")
            assert str(p) and str(v) and str(h) and str(f)
        """
    )
    hits = find_posix_path_calls_in_tests(bad, "tests/synthetic_sample.py", allowlist=frozenset())
    assert len(hits) == 4
    for hit in hits:
        assert "PurePosixPath(...)" in hit
        assert "tmp_path" in hit

    module_skipped = textwrap.dedent(
        """\
        import sys
        from pathlib import Path
        import pytest

        pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")

        def test_posix_only() -> None:
            _ = Path("/Users/student/Documents/draft.docx")
        """
    )
    assert (
        find_posix_path_calls_in_tests(
            module_skipped, "tests/synthetic_sample.py", allowlist=frozenset()
        )
        == []
    )

    good = textwrap.dedent(
        """\
        import os
        import sys
        from pathlib import Path, PurePosixPath
        import pytest

        def test_pure_and_guarded(tmp_path: Path) -> None:
            _ = PurePosixPath("/Users/student/Documents/draft.docx")
            _ = tmp_path / "draft.docx"
            if os.name != "nt":
                _ = Path("/Volumes/ResearchDrive/paper.pdf")

        @pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")
        def test_skipped_on_win32() -> None:
            _ = Path("/home/alice/notes.md")
        """
    )
    assert (
        find_posix_path_calls_in_tests(good, "tests/synthetic_sample.py", allowlist=frozenset())
        == []
    )


def test_posix_mode_guard_flags_win32_only_and_accepts_os_name_nt() -> None:
    bad_mode = textwrap.dedent(
        """\
        import os, stat, sys
        from pathlib import Path

        def is_world_writable_dir(path: Path) -> bool:
            if sys.platform == "win32":
                return False
            st = os.lstat(path)
            return stat.S_ISDIR(st.st_mode) and (st.st_mode & 0o002) != 0
        """
    )
    hits = find_win32_only_posix_mode_guards(
        bad_mode, "src/essay_writer/synthetic.py", allowlist=frozenset()
    )
    assert len(hits) == 1
    assert "os.name == 'nt'" in hits[0]

    bad_chmod = textwrap.dedent(
        """\
        import os, sys
        from pathlib import Path

        def lock_down(path: Path) -> None:
            if sys.platform != "win32":
                os.chmod(path, 0o600)
        """
    )
    chmod_hits = find_win32_only_posix_mode_guards(
        bad_chmod, "src/essay_writer/synthetic.py", allowlist=frozenset()
    )
    assert len(chmod_hits) == 1
    assert "os.name == 'nt'" in chmod_hits[0]

    good = textwrap.dedent(
        """\
        import os, stat, sys
        from pathlib import Path

        def is_world_writable_dir(path: Path) -> bool:
            if os.name == "nt" or sys.platform == "win32":
                return False
            st = os.lstat(path)
            return stat.S_ISDIR(st.st_mode) and (st.st_mode & 0o002) != 0

        def lock_down(path: Path) -> None:
            if os.name != "nt" and sys.platform != "win32":
                os.chmod(path, 0o600)
        """
    )
    assert (
        find_win32_only_posix_mode_guards(
            good, "src/essay_writer/synthetic.py", allowlist=frozenset()
        )
        == []
    )


def test_backslash_path_guard_flags_unguarded_and_accepts_nt_guarded_or_segment_checks() -> None:
    bad = textwrap.dedent(
        """\
        from pathlib import Path

        def resolve_path(ref: str) -> Path | None:
            if "\\\\" in ref:
                return None
            candidate = Path(ref)
            return candidate.resolve() if candidate.is_absolute() else None
        """
    )
    hits = find_unguarded_backslash_path_checks(bad, "src/essay_writer/synthetic.py")
    assert len(hits) == 1
    assert "os.name == 'nt'" in hits[0]

    good = textwrap.dedent(
        """\
        import os
        from pathlib import Path

        def resolve_path(ref: str) -> Path | None:
            if os.name == "nt":
                candidate = Path(ref)
                return candidate.resolve() if candidate.is_absolute() else None
            elif "\\\\" in ref:
                return None
            candidate = Path(ref)
            return candidate.resolve() if candidate.is_absolute() else None

        def check_single_filename(name: str, root: Path) -> Path | None:
            if "/" in name or "\\\\" in name:
                return None
            return (root / Path(name)).resolve()
        """
    )
    assert find_unguarded_backslash_path_checks(good, "src/essay_writer/synthetic.py") == []


def test_bare_is_symlink_guard_flags_bare_calls_and_accepts_canonical_helpers() -> None:
    bad = textwrap.dedent(
        """\
        from pathlib import Path

        def guard_dir(folder: Path) -> bool:
            return folder.is_symlink() or folder.parent.is_symlink()
        """
    )
    hits = find_bare_is_symlink_calls(bad, "src/essay_writer/synthetic.py", allowlist=frozenset())
    assert len(hits) == 2
    for hit in hits:
        assert "Use junction-safe is_link(path) instead of bare path.is_symlink()" in hit

    canonical = textwrap.dedent(
        """\
        from pathlib import Path

        def is_link(path: Path) -> bool:
            return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())
        """
    )
    matched: set[tuple[str, str]] = set()
    assert (
        find_bare_is_symlink_calls(
            canonical,
            "src/essay_writer/synthetic.py",
            allowlist=frozenset({("src/essay_writer/synthetic.py", "is_link")}),
            matched_allowlist=matched,
        )
        == []
    )
    assert matched == {("src/essay_writer/synthetic.py", "is_link")}

    good = textwrap.dedent(
        """\
        from pathlib import Path
        from essay_writer.workspace.paths import is_link

        def guard_dir(folder: Path) -> bool:
            return is_link(folder) or is_link(folder.parent)
        """
    )
    assert (
        find_bare_is_symlink_calls(good, "src/essay_writer/synthetic.py", allowlist=frozenset())
        == []
    )
