"""Code that hedges instead of deciding.

DP301  swallowed-exception  broad except that logs/returns None and moves on
DP302  try-cannot-raise     try around statements that can't fail
DP303  guessing-fallback    d.get("a") or d.get("A") or d.get("alpha")
DP304  test-special-case    branching on whether a test runner is active
DP305  redundant-alias      get_user = fetch_user, a second name for the same thing

These are warnings only: rewriting error handling changes behaviour.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

from ..core import Finding, SourceFile

CODES = ("DP301", "DP302", "DP303", "DP304", "DP305")

_BROAD = {"Exception", "BaseException"}
_LOG_CALLS = {"print", "debug", "info", "warning", "warn", "error", "exception", "critical", "log"}


def _is_broad(handler: ast.ExceptHandler) -> bool:
    t = handler.type
    if t is None:
        return True
    names = t.elts if isinstance(t, ast.Tuple) else [t]
    return any(isinstance(n, ast.Name) and n.id in _BROAD for n in names)


def _is_quiet(stmt: ast.stmt) -> bool:
    """A statement that neither re-raises nor does real recovery work."""
    if isinstance(stmt, (ast.Pass, ast.Continue, ast.Break)):
        return True
    if isinstance(stmt, ast.Expr):
        v = stmt.value
        if isinstance(v, ast.Constant):  # `...` or a stray string
            return True
        if isinstance(v, ast.Call):
            f = v.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            return name in _LOG_CALLS
    if isinstance(stmt, ast.Return):
        v = stmt.value
        return v is None or isinstance(v, ast.Constant) or (
            isinstance(v, (ast.List, ast.Dict, ast.Tuple, ast.Set)) and not getattr(v, "elts", getattr(v, "keys", []))
        )
    if isinstance(stmt, ast.Assign):
        return isinstance(stmt.value, ast.Constant) and stmt.value.value is None
    return False


def _cannot_raise(stmt: ast.stmt) -> bool:
    def safe_expr(e: ast.expr) -> bool:
        if isinstance(e, (ast.Constant, ast.Name)):
            return True
        if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
            return all(safe_expr(x) for x in e.elts)
        if isinstance(e, ast.Dict):
            # Building a dict hashes its keys, but constant keys always hash.
            return all(isinstance(k, ast.Constant) for k in e.keys) and all(safe_expr(v) for v in e.values)
        return False

    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Assign):
        return all(isinstance(t, ast.Name) for t in stmt.targets) and safe_expr(stmt.value)
    if isinstance(stmt, ast.AnnAssign):
        return isinstance(stmt.target, ast.Name) and (stmt.value is None or safe_expr(stmt.value))
    if isinstance(stmt, ast.Return):
        return stmt.value is None or safe_expr(stmt.value)
    return False


def _get_call(e: ast.expr) -> tuple[str, str] | None:
    """For `obj.get("key", ...)` or `getattr(obj, "key", ...)`, return (obj, key)."""
    if not isinstance(e, ast.Call) or not e.args:
        return None
    f = e.func
    if isinstance(f, ast.Attribute) and f.attr == "get":
        key = e.args[0]
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            return ast.dump(f.value), key.value
    if isinstance(f, ast.Name) and f.id == "getattr" and len(e.args) >= 2:
        key = e.args[1]
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            return ast.dump(e.args[0]), key.value
    return None


def _guessed_keys(node: ast.expr) -> list[str]:
    """Keys tried against the same object, either `a or b or c` or nested `.get(k, .get(k2))`."""
    calls: list[tuple[str, str]] = []
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        calls = [c for c in map(_get_call, node.values) if c]
    elif isinstance(node, ast.Call):
        current: ast.expr | None = node
        while current is not None and (hit := _get_call(current)):
            calls.append(hit)
            default_pos = 2 if isinstance(current.func, ast.Name) else 1
            current = current.args[default_pos] if len(current.args) > default_pos else None
    if len(calls) < 2 or len({obj for obj, _ in calls}) != 1:
        return []
    keys = [k for _, k in calls]
    # Different keys can mean different things (DISPLAY or WAYLAND_DISPLAY).
    # The tell is guessing spellings of one name: user_id, userId, UserID.
    normalized = [k.lower().replace("_", "").replace("-", "") for k in keys]
    if len(set(normalized)) == len(normalized):
        return []
    return keys if len(set(keys)) == len(keys) else []


_TEST_RUNNERS = ("pytest", "PYTEST_CURRENT_TEST", "unittest")


def _mentions_test_runner(test: ast.expr) -> bool:
    for n in ast.walk(test):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value in _TEST_RUNNERS:
            return True
    return False


def _is_test_file(path: str) -> bool:
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    return name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py" or "/tests/" in path


def check(src: SourceFile) -> Iterator[Finding]:
    parents_seen: set[int] = set()  # inner nodes of a fallback chain we've already reported
    for node in ast.walk(src.tree):
        if isinstance(node, ast.Try):
            if node.body and all(_cannot_raise(s) for s in node.body) and node.handlers:
                yield src.finding(node.lineno, node.col_offset, "DP302",
                                  "nothing in this try block can raise; the except is dead code")
            for handler in node.handlers:
                if _is_broad(handler) and all(_is_quiet(s) for s in handler.body):
                    what = "bare except" if handler.type is None else "except Exception"
                    yield src.finding(handler.lineno, handler.col_offset, "DP301",
                                      f"{what} swallows the error, so callers can't tell failure from "
                                      "an empty result; catch what you expect or let it raise")

        elif isinstance(node, (ast.BoolOp, ast.Call)) and id(node) not in parents_seen:
            keys = _guessed_keys(node)
            if keys:
                for child in ast.walk(node):
                    parents_seen.add(id(child))
                shown = ", ".join(repr(k) for k in keys)
                yield src.finding(node.lineno, node.col_offset, "DP303",
                                  f"tries several keys ({shown}) for one value; pick the real one")

        elif isinstance(node, ast.If) and not _is_test_file(src.path) and _mentions_test_runner(node.test):
            yield src.finding(node.lineno, node.col_offset, "DP304",
                              "production code checks whether tests are running", severity="error")

    yield from _aliases(src)


def _aliases(src: SourceFile) -> Iterator[Finding]:
    defined = {
        stmt.name for stmt in src.tree.body
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    for stmt in src.tree.body:
        if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name) and isinstance(stmt.value, ast.Name)
                and stmt.value.id in defined and stmt.targets[0].id != stmt.value.id):
            yield src.finding(stmt.lineno, stmt.col_offset, "DP305",
                              f"`{stmt.targets[0].id}` is just another name for `{stmt.value.id}`; "
                              "keep one unless this is a deliberate compatibility shim")
