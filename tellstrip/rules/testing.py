"""SF308 mock-only-test: a test that only checks the mocks it set up itself.

    def test_fetch():
        client = Mock()
        client.get.return_value = {"id": 1}
        assert client.get("/x") == {"id": 1}

Nothing outside the test runs, so it passes whatever the real code does. A
model asked for tests and stuck on how to reach the code under test writes
this. The rule fires only when every call in the test goes to a mock, a mock
factory or a harmless builtin, and the test patches nothing (patching means
real code runs and calls into the patch).
"""

from __future__ import annotations

import ast
import os
from collections.abc import Iterator

from ..clones import is_test_file
from ..core import Finding, SourceFile

CODES = ("SF308",)

MOCK_FACTORIES = {"Mock", "MagicMock", "AsyncMock", "NonCallableMock", "NonCallableMagicMock",
                  "PropertyMock", "create_autospec"}
HARMLESS = {"len", "isinstance", "list", "dict", "set", "tuple", "str", "int", "float", "bool", "sorted",
            "repr", "type", "call", "any", "all", "getattr", "hasattr", "range", "enumerate", "zip", "sum",
            "min", "max", "print", "ANY", "approx", "raises", "frozenset", "bytes", "id", "next", "iter"}
_PATCHERS = {"patch", "monkeypatch", "setattr"}


def _root(node: ast.expr) -> ast.expr:
    while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node


def _callee(call: ast.Call) -> str:
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _mocks(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Local names bound to a mock, or to something reached through one."""
    names: set[str] = set()
    changed = True
    while changed:
        changed = False
        for n in ast.walk(fn):
            if not isinstance(n, (ast.Assign, ast.AnnAssign, ast.withitem)):
                continue
            value = n.context_expr if isinstance(n, ast.withitem) else n.value
            targets = [n.optional_vars] if isinstance(n, ast.withitem) else \
                n.targets if isinstance(n, ast.Assign) else [n.target]
            if value is None:
                continue
            from_mock = (isinstance(value, ast.Call) and _callee(value) in MOCK_FACTORIES) or \
                (isinstance(_root(value), ast.Name) and _root(value).id in names)
            if not from_mock:
                continue
            for t in targets:
                if isinstance(t, ast.Name) and t.id not in names:
                    names.add(t.id)
                    changed = True
    return names


def _patches(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for n in ast.walk(fn):  # decorators included
        if isinstance(n, ast.Call) and _callee(n) in _PATCHERS:
            return True
        if isinstance(n, ast.Name) and n.id == "monkeypatch":
            return True
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "mocker" \
                and n.attr not in MOCK_FACTORIES:
            return True
    return False


def _uses_fixture(fn: ast.FunctionDef | ast.AsyncFunctionDef, mocks: set[str]) -> bool:
    """A fixture may be the real object, and reading its attributes runs its code."""
    params = {a.arg for a in [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]} - {"self", "cls", "mocker"}
    return any(isinstance(n, ast.Name) and n.id in params and n.id not in mocks for n in ast.walk(fn))


def _asserts(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(isinstance(n, ast.Assert)
               or isinstance(n, ast.Call) and _callee(n).startswith(("assert", "fail"))
               for n in ast.walk(fn))


def _only_mocks_run(fn: ast.FunctionDef | ast.AsyncFunctionDef, mocks: set[str]) -> bool:
    for n in ast.walk(fn):
        if not isinstance(n, ast.Call):
            continue
        name = _callee(n)
        root = _root(n.func)
        if name in MOCK_FACTORIES or name in HARMLESS:
            continue
        if isinstance(root, ast.Name):
            if root.id in mocks:
                continue
            if root.id == "self" and name.startswith(("assert", "fail")):
                continue
        return False
    return True


def check(src: SourceFile) -> Iterator[Finding]:
    if not any(factory in src.text for factory in MOCK_FACTORIES):
        return
    if not is_test_file(src.abspath, str(src.config.root)):
        return
    if "mock" in os.path.relpath(src.abspath, src.config.root).lower():
        return  # tests of a mocking library are the one place this is the point
    for fn in src.nodes:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or not fn.name.startswith("test"):
            continue
        text = src.segment(fn)
        if not any(factory in text for factory in MOCK_FACTORIES):
            continue
        mocks = _mocks(fn)
        if not mocks or _patches(fn) or not _asserts(fn) or _uses_fixture(fn, mocks):
            continue
        if any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)) and n is not fn
               for n in ast.walk(fn)):
            continue  # a local helper may be the thing under test
        if _only_mocks_run(fn, mocks):
            yield src.finding(fn.lineno, fn.col_offset, "SF308",
                              f"`{fn.name}` only checks mocks it set up itself and never calls the code "
                              "it's meant to test")
