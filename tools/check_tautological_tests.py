"""Fail CI if any test is tautological or structurally unable to fail.

Scans ``tests/**/test_*.py`` via Python's AST and ``tests/dsh_*.test.mjs`` for
tests that can never fail (missing assertions, conditional-only or vacuous-loop
assertions, constant/self-comparison/boolean tautologies, vacuous ``len()`` or
empty-string checks, swallowed ``AssertionError`` handlers, overbroad
``pytest.raises(Exception)`` without ``match=``, unreachable statements,
duplicate test definitions, empty ``parametrize`` lists, and bare comparison or
uncalled mock-assert statements).
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path

_SKIP_DECORATORS = frozenset({"skip"})
_GIVEN_DECORATORS = frozenset({"given"})
_PYTEST_FAIL_CALLS = frozenset({"raises", "warns", "fail", "xfail", "deprecated_call"})
_BROAD_EXCEPT_NAMES = frozenset({"Exception", "BaseException", "AssertionError"})
_COMPLEMENT_OPS = frozenset(
    {
        (ast.Eq, ast.NotEq),
        (ast.NotEq, ast.Eq),
        (ast.Is, ast.IsNot),
        (ast.IsNot, ast.Is),
        (ast.In, ast.NotIn),
        (ast.NotIn, ast.In),
        (ast.Lt, ast.GtE),
        (ast.GtE, ast.Lt),
        (ast.Gt, ast.LtE),
        (ast.LtE, ast.Gt),
    }
)
_JS_CONST_ASSERT_RE = re.compile(
    r"assert\.(?:ok\s*\(\s*true\s*\)|(?:strictEqual|equal)\s*\(\s*true\s*,\s*true\s*\))"
)


def _unparse(node: ast.AST) -> str:
    try:
        return " ".join(ast.unparse(node).split())
    except (ValueError, TypeError):
        return "<expr>"


def _is_always_truthy(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return bool(node.value)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return bool(node.elts)
    if isinstance(node, ast.Dict):
        return bool(node.keys)
    if isinstance(node, (ast.GeneratorExp, ast.Lambda)):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        if isinstance(node.operand, ast.Constant):
            return not bool(node.operand.value)
        if isinstance(node.operand, (ast.Tuple, ast.List, ast.Set)):
            return not bool(node.operand.elts)
        if isinstance(node.operand, ast.Dict):
            return not bool(node.operand.keys)
    return False


def _is_pure_expr(node: ast.AST) -> bool:
    return not any(
        isinstance(child, (ast.Call, ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr))
        for child in ast.walk(node)
    )


def _is_complement(left: ast.AST, right: ast.AST) -> bool:
    if (
        isinstance(left, ast.UnaryOp)
        and isinstance(left.op, ast.Not)
        and ast.dump(left.operand) == ast.dump(right)
    ):
        return True
    if (
        isinstance(right, ast.UnaryOp)
        and isinstance(right.op, ast.Not)
        and ast.dump(right.operand) == ast.dump(left)
    ):
        return True
    if (
        isinstance(left, ast.Compare)
        and isinstance(right, ast.Compare)
        and len(left.ops) == 1
        and len(right.ops) == 1
        and ast.dump(left.left) == ast.dump(right.left)
        and ast.dump(left.comparators[0]) == ast.dump(right.comparators[0])
    ):
        return (type(left.ops[0]), type(right.ops[0])) in _COMPLEMENT_OPS
    return False


def _is_len_call(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "len"
        and len(node.args) == 1
        and not node.keywords
    )


def _int_literal(node: ast.AST) -> int | None:
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int)
        and not isinstance(node.value, bool)
    ):
        return node.value
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, int)
        and not isinstance(node.operand.value, bool)
    ):
        return -node.operand.value
    return None


def _is_vacuous_len_compare(node: ast.Compare) -> bool:
    if len(node.ops) != 1 or len(node.comparators) != 1:
        return False
    left, op, right = node.left, node.ops[0], node.comparators[0]
    if _is_len_call(left):
        val = _int_literal(right)
        if val is not None:
            if isinstance(op, ast.GtE) and val <= 0:
                return True
            if isinstance(op, (ast.Gt, ast.NotEq)) and val < 0:
                return True
    if _is_len_call(right):
        val = _int_literal(left)
        if val is not None:
            if isinstance(op, ast.LtE) and val <= 0:
                return True
            if isinstance(op, (ast.Lt, ast.NotEq)) and val < 0:
                return True
    return False


def _is_fail_or_raises(node: ast.AST) -> bool:
    if isinstance(node, ast.Raise):
        return True
    if isinstance(node, ast.Call):
        fn = node.func
        if isinstance(fn, ast.Attribute):
            if fn.attr in _PYTEST_FAIL_CALLS or fn.attr.startswith("assert"):
                return True
        elif isinstance(fn, ast.Name):
            if fn.id in _PYTEST_FAIL_CALLS or fn.id == "run_state_machine_as_test":
                return True
    return False


def _is_skip_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    fn = node.func
    if isinstance(fn, ast.Attribute) and fn.attr in {"skip", "xfail"}:
        return True
    return isinstance(fn, ast.Name) and fn.id in {"skip", "xfail"}


def _decorator_names(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    names: set[str] = set()
    for dec in fn.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, ast.Attribute):
            names.add(target.attr)
    return names


def _collect_asserting_helpers(tree: ast.Module) -> set[str]:
    direct: dict[str, bool] = {}
    calls: dict[str, set[str]] = defaultdict(set)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            has = False
            for sub in ast.walk(node):
                if isinstance(sub, ast.Assert) or _is_fail_or_raises(sub):
                    has = True
                if isinstance(sub, ast.Call):
                    if isinstance(sub.func, ast.Name):
                        calls[node.name].add(sub.func.id)
                    elif isinstance(sub.func, ast.Attribute):
                        calls[node.name].add(sub.func.attr)
            direct[node.name] = has
    asserting = {name for name, has in direct.items() if has}
    changed = True
    while changed:
        changed = False
        for name, callees in calls.items():
            if name not in asserting and (callees & asserting):
                asserting.add(name)
                changed = True
    return asserting


def _nonempty_assigned_names(nodes: list[ast.stmt]) -> tuple[set[str], set[str]]:
    """Return (nonempty_collection_names, dicts_with_all_nonempty_values)."""
    names: set[str] = set()
    nonempty_val_dicts: set[str] = set()
    for node in nodes:
        target: str | None = None
        value: ast.AST | None = None
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            target, value = node.targets[0].id, node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            target, value = node.target.id, node.value
        if target and value is not None:
            if isinstance(value, (ast.List, ast.Tuple, ast.Set)) and len(value.elts) > 0:
                names.add(target)
            elif isinstance(value, ast.Dict) and len(value.keys) > 0:
                names.add(target)
                if all(
                    (isinstance(v, (ast.List, ast.Tuple, ast.Set)) and len(v.elts) > 0)
                    or (isinstance(v, ast.Dict) and len(v.keys) > 0)
                    for v in value.values
                ):
                    nonempty_val_dicts.add(target)
    return names, nonempty_val_dicts


def _is_nonempty_iter(node: ast.AST, nonempty_names: set[str]) -> bool:
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return len(node.elts) > 0
    if isinstance(node, ast.Dict):
        return len(node.keys) > 0
    if isinstance(node, ast.Name) and node.id in nonempty_names:
        return True
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name):
            if node.func.id == "range":
                if len(node.args) == 1:
                    bound = _int_literal(node.args[0])
                    return bound is not None and bound > 0
                if len(node.args) == 2:
                    lo, hi = _int_literal(node.args[0]), _int_literal(node.args[1])
                    return lo is not None and hi is not None and hi > lo
            if (
                node.func.id in {"enumerate", "reversed", "sorted", "list", "tuple", "set"}
                and node.args
            ):
                return _is_nonempty_iter(node.args[0], nonempty_names)
            if node.func.id == "zip" and node.args:
                return all(_is_nonempty_iter(arg, nonempty_names) for arg in node.args)
        if isinstance(node.func, ast.Attribute) and node.func.attr in {"items", "keys", "values"}:
            return _is_nonempty_iter(node.func.value, nonempty_names)
    return False


def _stmt_triggers_skip(stmts: list[ast.stmt]) -> bool:
    return any(isinstance(s, ast.Expr) and _is_skip_call(s.value) for s in stmts)


def _calls_asserting_helper(
    expr: ast.AST,
    asserting_helpers: set[str],
    nested_asserting: set[str],
) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    fn = expr.func
    name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
    if (
        name in asserting_helpers
        or name in nested_asserting
        or name.startswith("assert")
        or name.startswith("_assert")
    ):
        return True
    # asyncio.run(_run()) or anyio.run(_run)
    if isinstance(fn, ast.Attribute) and fn.attr == "run" and expr.args:
        arg0 = expr.args[0]
        if isinstance(arg0, ast.Name) and arg0.id in nested_asserting:
            return True
        if (
            isinstance(arg0, ast.Call)
            and isinstance(arg0.func, ast.Name)
            and arg0.func.id in nested_asserting
        ):
            return True
    return False


def _has_any_failure_mechanism(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    asserting_helpers: set[str],
    nested_asserting: set[str],
) -> bool:
    for sub in ast.walk(fn):
        if isinstance(sub, ast.Assert) or _is_fail_or_raises(sub):
            return True
        if _calls_asserting_helper(sub, asserting_helpers, nested_asserting):
            return True
    return False


def _has_unconditional_check(
    stmts: list[ast.stmt],
    asserting_helpers: set[str],
    nonempty_names: set[str],
    nested_asserting: set[str],
    nonempty_val_dicts: set[str] | None = None,
) -> bool:
    val_dicts = nonempty_val_dicts or set()
    for stmt in stmts:
        if isinstance(stmt, ast.Assert):
            return True
        if isinstance(stmt, ast.Expr) and (
            _is_fail_or_raises(stmt.value)
            or _calls_asserting_helper(stmt.value, asserting_helpers, nested_asserting)
        ):
            return True
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and stmt.value is not None:
            if _calls_asserting_helper(stmt.value, asserting_helpers, nested_asserting):
                return True
        if isinstance(stmt, (ast.With, ast.AsyncWith)):
            if any(_is_fail_or_raises(item.context_expr) for item in stmt.items):
                return True
            if _has_unconditional_check(
                stmt.body, asserting_helpers, nonempty_names, nested_asserting, val_dicts
            ):
                return True
        if isinstance(stmt, ast.For):
            if _is_nonempty_iter(stmt.iter, nonempty_names):
                loop_nonempty = set(nonempty_names)
                if (
                    isinstance(stmt.iter, ast.Call)
                    and isinstance(stmt.iter.func, ast.Attribute)
                    and stmt.iter.func.attr == "items"
                    and isinstance(stmt.iter.func.value, ast.Name)
                    and stmt.iter.func.value.id in val_dicts
                    and isinstance(stmt.target, ast.Tuple)
                    and len(stmt.target.elts) == 2
                    and isinstance(stmt.target.elts[1], ast.Name)
                ):
                    loop_nonempty.add(stmt.target.elts[1].id)
                if _has_unconditional_check(
                    stmt.body, asserting_helpers, loop_nonempty, nested_asserting, val_dicts
                ):
                    return True
        if isinstance(stmt, ast.If):
            if stmt.orelse:
                body_ok = _stmt_triggers_skip(stmt.body) or _has_unconditional_check(
                    stmt.body, asserting_helpers, nonempty_names, nested_asserting, val_dicts
                )
                else_ok = _stmt_triggers_skip(stmt.orelse) or _has_unconditional_check(
                    stmt.orelse, asserting_helpers, nonempty_names, nested_asserting, val_dicts
                )
                if body_ok and else_ok:
                    return True
        if isinstance(stmt, ast.Try):
            body_ok = _has_unconditional_check(
                stmt.body, asserting_helpers, nonempty_names, nested_asserting, val_dicts
            )
            else_raises = any(isinstance(s, ast.Raise) for s in stmt.orelse)
            handlers_ok = bool(stmt.handlers) and all(
                _has_unconditional_check(
                    h.body, asserting_helpers, nonempty_names, nested_asserting, val_dicts
                )
                for h in stmt.handlers
            )
            if body_ok or (else_raises and handlers_ok):
                return True
            if _has_unconditional_check(
                stmt.finalbody, asserting_helpers, nonempty_names, nested_asserting, val_dicts
            ):
                return True
    return False


def _check_assert_expr(
    expr: ast.AST,
    rel: str,
    lineno: int,
    qname: str,
    defined_callables: set[str],
    violations: list[str],
) -> None:
    rendered = _unparse(expr)
    if _is_always_truthy(expr):
        violations.append(
            f"CONSTANT ASSERT: {rel}:{lineno} ({qname}): `assert {rendered}` is always truthy."
        )
        return
    if isinstance(expr, ast.Name) and expr.id in defined_callables:
        violations.append(
            f"CONSTANT ASSERT: {rel}:{lineno} ({qname}): `assert {rendered}` checks an uncalled callable."
        )
        return
    if isinstance(expr, ast.IfExp):
        if _is_always_truthy(expr.body) or _is_always_truthy(expr.orelse):
            violations.append(
                f"BOOLEAN TAUTOLOGY: {rel}:{lineno} ({qname}): `assert {rendered}` has an always-true ternary branch."
            )
            return
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
        for operand in expr.values:
            _check_assert_expr(operand, rel, lineno, qname, defined_callables, violations)
        return
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or):
        if any(_is_always_truthy(v) for v in expr.values):
            violations.append(
                f"BOOLEAN TAUTOLOGY: {rel}:{lineno} ({qname}): `assert {rendered}` contains an always-true `or` branch."
            )
            return
        for idx, left in enumerate(expr.values):
            for right in expr.values[idx + 1 :]:
                if _is_complement(left, right):
                    violations.append(
                        f"BOOLEAN TAUTOLOGY: {rel}:{lineno} ({qname}): `assert {rendered}` combines complementary branches."
                    )
                    return
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        inner = expr.operand
        if (
            isinstance(inner, ast.Compare)
            and len(inner.ops) == 1
            and isinstance(inner.ops[0], (ast.NotEq, ast.IsNot))
            and ast.dump(inner.left) == ast.dump(inner.comparators[0])
            and _is_pure_expr(inner.left)
        ):
            violations.append(
                f"SELF COMPARISON: {rel}:{lineno} ({qname}): `assert {rendered}` compares identical operands."
            )
            return
    if isinstance(expr, ast.Compare):
        if _is_vacuous_len_compare(expr):
            violations.append(
                f"VACUOUS COMPARISON: {rel}:{lineno} ({qname}): `assert {rendered}` can never fail because len() >= 0."
            )
            return
        if len(expr.ops) == 1:
            op, left, right = expr.ops[0], expr.left, expr.comparators[0]
            if (
                isinstance(op, (ast.Eq, ast.Is, ast.LtE, ast.GtE))
                and ast.dump(left) == ast.dump(right)
                and _is_pure_expr(left)
            ):
                violations.append(
                    f"SELF COMPARISON: {rel}:{lineno} ({qname}): `assert {rendered}` compares identical operands."
                )
                return
            if isinstance(op, ast.In):
                if isinstance(left, ast.Constant) and left.value == "":
                    violations.append(
                        f"VACUOUS COMPARISON: {rel}:{lineno} ({qname}): `assert {rendered}` is always true for strings."
                    )
                    return
                if isinstance(right, (ast.Tuple, ast.List, ast.Set)) and len(right.elts) == 2:
                    bools = {
                        e.value
                        for e in right.elts
                        if isinstance(e, ast.Constant) and isinstance(e.value, bool)
                    }
                    if bools == {True, False}:
                        violations.append(
                            f"BOOLEAN TAUTOLOGY: {rel}:{lineno} ({qname}): `assert {rendered}` accepts both True and False."
                        )
                        return
    if isinstance(expr, ast.Call):
        if isinstance(expr.func, ast.Name) and expr.func.id == "isinstance" and len(expr.args) == 2:
            target_type = expr.args[1]
            if (isinstance(target_type, ast.Name) and target_type.id == "object") or (
                isinstance(target_type, ast.Tuple)
                and any(
                    isinstance(elt, ast.Name) and elt.id == "object" for elt in target_type.elts
                )
            ):
                violations.append(
                    f"BOOLEAN TAUTOLOGY: {rel}:{lineno} ({qname}): `assert {rendered}` is always true for every Python object."
                )
                return
        if (
            isinstance(expr.func, ast.Attribute)
            and expr.func.attr in {"startswith", "endswith"}
            and expr.args
            and isinstance(expr.args[0], ast.Constant)
            and expr.args[0].value == ""
        ):
            violations.append(
                f"VACUOUS COMPARISON: {rel}:{lineno} ({qname}): `assert {rendered}` is always true for strings."
            )


def _handler_catches_assertion(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Name):
        return handler.type.id in _BROAD_EXCEPT_NAMES
    if isinstance(handler.type, ast.Tuple):
        return any(
            isinstance(elt, ast.Name) and elt.id in _BROAD_EXCEPT_NAMES for elt in handler.type.elts
        )
    return False


def _handler_records_or_propagates(handler: ast.ExceptHandler) -> bool:
    body_mod = ast.Module(body=handler.body, type_ignores=[])
    for sub in ast.walk(body_mod):
        if isinstance(sub, ast.Raise) or _is_fail_or_raises(sub):
            return True
        if (
            isinstance(sub, ast.Assert)
            and isinstance(sub.test, ast.Constant)
            and not sub.test.value
        ):
            return True
        if handler.name and isinstance(sub, ast.Name) and sub.id == handler.name:
            return True
    return False


def _check_try_swallowing(node: ast.Try, rel: str, qname: str, violations: list[str]) -> None:
    try_mod = ast.Module(body=node.body, type_ignores=[])
    if not any(isinstance(s, ast.Assert) for s in ast.walk(try_mod)):
        return
    for handler in node.handlers:
        if _handler_catches_assertion(handler) and not _handler_records_or_propagates(handler):
            kind = _unparse(handler.type) if handler.type else "bare except"
            violations.append(
                f"SWALLOWED ASSERTION: {rel}:{handler.lineno} ({qname}): `{kind}` swallows assertions from `try` block."
            )


def _check_raises_blocks(fn: ast.AST, rel: str, qname: str, violations: list[str]) -> None:
    for sub in ast.walk(fn):
        if not isinstance(sub, (ast.With, ast.AsyncWith)):
            continue
        for item in sub.items:
            ctx = item.context_expr
            if not isinstance(ctx, ast.Call):
                continue
            func = ctx.func
            is_raises = (isinstance(func, ast.Attribute) and func.attr == "raises") or (
                isinstance(func, ast.Name) and func.id == "raises"
            )
            if not is_raises:
                continue
            if (
                ctx.args
                and isinstance(ctx.args[0], ast.Name)
                and ctx.args[0].id in {"Exception", "BaseException"}
                and not any(kw.arg == "match" for kw in ctx.keywords)
            ):
                violations.append(
                    f"OVERBROAD RAISES: {rel}:{ctx.lineno} ({qname}): `{_unparse(ctx)}` without `match=` catches unrelated bugs."
                )
            for stmt in sub.body:
                if isinstance(stmt, ast.Assert):
                    violations.append(
                        f"ASSERT INSIDE RAISES: {rel}:{stmt.lineno} ({qname}): `assert {_unparse(stmt.test)}` inside `with pytest.raises(...)` is unreachable after the exception."
                    )


def _check_unreachable_and_bare(
    stmts: list[ast.stmt], rel: str, qname: str, violations: list[str]
) -> None:
    for idx, stmt in enumerate(stmts):
        if isinstance(stmt, (ast.Return, ast.Raise)) and idx < len(stmts) - 1:
            violations.append(
                f"UNREACHABLE CODE: {rel}:{stmts[idx + 1].lineno} ({qname}): statement after `{type(stmt).__name__.lower()}` never runs."
            )
            break
        if isinstance(stmt, ast.Expr):
            if isinstance(stmt.value, ast.Compare):
                violations.append(
                    f"BARE STATEMENT: {rel}:{stmt.lineno} ({qname}): bare comparison `{_unparse(stmt.value)}` has no `assert`."
                )
            elif isinstance(stmt.value, ast.Attribute) and stmt.value.attr.startswith("assert_"):
                violations.append(
                    f"BARE STATEMENT: {rel}:{stmt.lineno} ({qname}): uncalled `{_unparse(stmt.value)}` never runs."
                )
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for attr in ("body", "orelse", "finalbody"):
            child = getattr(stmt, attr, None)
            if isinstance(child, list) and child and isinstance(child[0], ast.stmt):
                _check_unreachable_and_bare(child, rel, qname, violations)
        if isinstance(stmt, ast.Try):
            for handler in stmt.handlers:
                _check_unreachable_and_bare(handler.body, rel, qname, violations)


def _iter_test_functions(
    tree: ast.Module,
) -> Iterator[tuple[str | None, ast.FunctionDef | ast.AsyncFunctionDef]]:
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
            "test_"
        ):
            yield None, node
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for item in node.body:
                if isinstance(
                    item, (ast.FunctionDef, ast.AsyncFunctionDef)
                ) and item.name.startswith("test_"):
                    yield node.name, item


def _check_duplicate_test_names(tree: ast.Module, rel: str, violations: list[str]) -> None:
    top_seen: Counter[str] = Counter()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
            "test_"
        ):
            top_seen[node.name] += 1
            if top_seen[node.name] > 1:
                violations.append(
                    f"DUPLICATE TEST NAME: {rel}:{node.lineno} ({node.name}) overwrites an earlier test of the same name."
                )
        elif isinstance(node, ast.ClassDef):
            cls_seen: Counter[str] = Counter()
            for item in node.body:
                if isinstance(
                    item, (ast.FunctionDef, ast.AsyncFunctionDef)
                ) and item.name.startswith("test_"):
                    cls_seen[item.name] += 1
                    if cls_seen[item.name] > 1:
                        violations.append(
                            f"DUPLICATE TEST NAME: {rel}:{item.lineno} ({node.name}.{item.name}) overwrites an earlier test."
                        )


def _check_empty_parametrize(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, rel: str, qname: str, violations: list[str]
) -> None:
    for dec in fn.decorator_list:
        if not isinstance(dec, ast.Call):
            continue
        func = dec.func
        is_param = (isinstance(func, ast.Attribute) and func.attr == "parametrize") or (
            isinstance(func, ast.Name) and func.id == "parametrize"
        )
        if is_param and len(dec.args) >= 2:
            argvalues = dec.args[1]
            if isinstance(argvalues, (ast.List, ast.Tuple, ast.Set)) and len(argvalues.elts) == 0:
                violations.append(
                    f"EMPTY PARAMETRIZE: {rel}:{dec.lineno} ({qname}): `@pytest.mark.parametrize` has an empty argument list."
                )


def _collect_all_test_files(root: Path) -> tuple[list[Path], list[Path], list[str]]:
    tests_dir = root / "tests"
    violations: list[str] = []
    if not tests_dir.exists():
        return [], [], violations
    if tests_dir.is_symlink():
        return [], [], ["SYMLINK VIOLATION: tests (symlinks under tests/ are forbidden)"]
    py_files: list[Path] = []
    js_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(tests_dir, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for dirname in list(dirnames):
            candidate = current / dirname
            if candidate.is_symlink():
                rel = candidate.relative_to(root).as_posix()
                violations.append(f"SYMLINK VIOLATION: {rel} (symlinks under tests/ are forbidden)")
                dirnames.remove(dirname)
        for filename in sorted(filenames):
            candidate = current / filename
            if candidate.is_symlink():
                rel = candidate.relative_to(root).as_posix()
                violations.append(f"SYMLINK VIOLATION: {rel} (symlinks under tests/ are forbidden)")
                continue
            if filename.endswith(".py"):
                py_files.append(candidate)
            elif filename.endswith(".test.mjs"):
                js_files.append(candidate)
    return py_files, js_files, violations


def check_js_tests(root: Path, files: list[Path]) -> tuple[list[str], int, int]:
    violations: list[str] = []
    total_tests = 0
    for path in files:
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            if _JS_CONST_ASSERT_RE.search(line):
                violations.append(
                    f"JS TAUTOLOGY: {rel}:{lineno}: constant truthy assertion `{line.strip()}`."
                )
        blocks = re.split(r"(?m)^test\(", text)
        for idx, block in enumerate(blocks[1:], 1):
            total_tests += 1
            if "assert." not in block and "assert(" not in block:
                header = block.splitlines()[0].strip()[:80]
                violations.append(
                    f"JS NO ASSERTION: {rel} test #{idx} ({header}): test block contains no assertion."
                )
    return violations, total_tests, len(files)


def check_tautological_tests(root: Path) -> tuple[list[str], int, int, int, int]:
    """Scan Python and JS tests under ``root/tests/``.

    Returns ``(violations, py_test_count, py_file_count, js_test_count, js_file_count)``.
    """
    py_files, js_files, violations = _collect_all_test_files(root)
    helpers_asserting: set[str] = set()
    helpers_path = root / "tests" / "helpers.py"
    if helpers_path.is_file() and not helpers_path.is_symlink():
        try:
            helpers_asserting = _collect_asserting_helpers(
                ast.parse(helpers_path.read_text(encoding="utf-8"))
            )
        except SyntaxError as exc:
            violations.append(f"SYNTAX ERROR: tests/helpers.py:{exc.lineno or 1}: {exc.msg}")

    test_files = [p for p in py_files if p.name.startswith("test_")]
    py_test_count = 0

    for path in test_files:
        rel = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            violations.append(f"SYNTAX ERROR: {rel}:{exc.lineno or 1}: {exc.msg}")
            continue

        _check_duplicate_test_names(tree, rel, violations)
        mod_helpers = _collect_asserting_helpers(tree) | helpers_asserting
        mod_nonempty, mod_val_dicts = _nonempty_assigned_names(tree.body)
        defined_callables = {
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }

        for cls_name, fn in _iter_test_functions(tree):
            py_test_count += 1
            qname = f"{cls_name}.{fn.name}" if cls_name else fn.name
            decorators = _decorator_names(fn)
            if decorators & _SKIP_DECORATORS:
                continue

            _check_empty_parametrize(fn, rel, qname, violations)
            _check_raises_blocks(fn, rel, qname, violations)
            _check_unreachable_and_bare(fn.body, rel, qname, violations)

            nested_asserting: set[str] = set()
            local_callables = set(defined_callables)
            for stmt in fn.body:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    local_callables.add(stmt.name)
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if any(
                        isinstance(s, ast.Assert) or _is_fail_or_raises(s) for s in ast.walk(stmt)
                    ):
                        nested_asserting.add(stmt.name)

            for sub in ast.walk(fn):
                if isinstance(sub, ast.Assert):
                    _check_assert_expr(
                        sub.test, rel, sub.lineno, qname, local_callables, violations
                    )
                elif isinstance(sub, ast.Try):
                    _check_try_swallowing(sub, rel, qname, violations)

            if not _has_any_failure_mechanism(fn, mod_helpers, nested_asserting):
                violations.append(
                    f"NO ASSERTION: {rel}:{fn.lineno} ({qname}): test has no assertion, pytest.raises, or asserting helper."
                )
                continue

            if not (decorators & _GIVEN_DECORATORS):
                fn_nonempty, fn_val_dicts = _nonempty_assigned_names(fn.body)
                nonempty = mod_nonempty | fn_nonempty
                val_dicts = mod_val_dicts | fn_val_dicts
                if not _has_unconditional_check(
                    fn.body, mod_helpers, nonempty, nested_asserting, val_dicts
                ):
                    violations.append(
                        f"CONDITIONAL OR VACUOUS LOOP ONLY: {rel}:{fn.lineno} ({qname}): "
                        "every assertion is gated by a dynamic loop or one-sided `if`; "
                        "assert the loop iterable is non-empty or add an unconditional assertion / `pytest.skip`."
                    )

    js_violations, js_test_count, js_file_count = check_js_tests(root, js_files)
    violations.extend(js_violations)
    violations.sort()
    return violations, py_test_count, len(test_files), js_test_count, js_file_count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root to inspect (defaults to this checkout).",
    )
    parsed = parser.parse_args(argv)
    violations, py_tests, py_files, js_tests, js_files = check_tautological_tests(parsed.root)
    if violations:
        for line in violations:
            print(line, file=sys.stderr)
        print(
            f"tautological tests check failed ({len(violations)} violation(s))",
            file=sys.stderr,
        )
        return 1
    print(
        f"tautological tests ok ({py_tests} Python tests across {py_files} files, "
        f"{js_tests} JS tests across {js_files} files, 0 violations)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
