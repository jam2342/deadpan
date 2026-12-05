"""Structural fingerprints for functions, to find copies that differ only in names.

Two functions get the same fingerprint when their bodies are the same code
after renaming parameters and locals to placeholders, dropping the docstring
and dropping type annotations. Called functions, attributes and constants are
kept: `requests.get(url)` and `json.loads(url)` are different code, and two
copies of the same regex are exactly the duplicated knowledge worth catching.
"""

from __future__ import annotations

import ast
import hashlib
import os
from collections.abc import Iterator
from dataclasses import dataclass

MIN_STATEMENTS = 4
MIN_LINES = 5

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class Fingerprint:
    digest: str
    name: str
    line: int
    path: str  # absolute, so locations from different files compare cleanly


def _locals(fn: FunctionNode) -> set[str]:
    names = {fn.name}  # recursive calls rename consistently too
    args = fn.args
    for a in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
        if a is not None:
            names.add(a.arg)
    for node in ast.walk(fn):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node is not fn:
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
    globals_declared = {n for node in ast.walk(fn) if isinstance(node, (ast.Global, ast.Nonlocal)) for n in node.names}
    return names - globals_declared


def _serialize(node: ast.AST, rename: dict[str, str], local_names: set[str], out: list[str]) -> None:
    """Write a canonical form of the node into out, renaming locals as we go.

    Same idea as normalizing a copy and calling ast.dump, without the cost of
    deep-copying every function in the repo.
    """
    def name(n: str) -> str:
        if n not in local_names:
            return n
        return rename.setdefault(n, f"_v{len(rename)}")

    if isinstance(node, ast.AnnAssign) and node.value is not None:
        node = ast.Assign(targets=[node.target], value=node.value)  # `x: int = 1` is `x = 1`
    out.append(type(node).__name__)
    out.append("(")
    for field, value in ast.iter_fields(node):
        if field in ("annotation", "returns", "decorator_list", "type_comment", "type_params"):
            continue
        if field in ("id", "arg", "name") and isinstance(value, str):
            out.append(name(value))
        elif isinstance(value, ast.AST):
            _serialize(value, rename, local_names, out)
        elif isinstance(value, list):
            out.append("[")
            for item in value:
                if isinstance(item, ast.AST):
                    _serialize(item, rename, local_names, out)
                else:
                    out.append(repr(item))
                out.append(",")
            out.append("]")
        else:
            out.append(repr(value))
        out.append(",")
    out.append(")")


def body_without_docstring(fn: FunctionNode) -> list[ast.stmt]:
    body = fn.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]
    return body


def big_enough(fn: FunctionNode) -> bool:
    body = body_without_docstring(fn)
    if not body:
        return False
    statements = sum(isinstance(n, ast.stmt) for stmt in body for n in ast.walk(stmt))
    lines = body[-1].end_lineno - body[0].lineno + 1
    return statements >= MIN_STATEMENTS and lines >= MIN_LINES


def fingerprint(fn: FunctionNode) -> str:
    out: list[str] = []
    rename: dict[str, str] = {}
    local_names = _locals(fn)
    for stmt in body_without_docstring(fn):
        # A bare annotation (`x: int`) does nothing at runtime.
        if isinstance(stmt, ast.AnnAssign) and stmt.value is None:
            continue
        _serialize(stmt, rename, local_names, out)
    return hashlib.sha1("".join(out).encode()).hexdigest()


def functions(tree: ast.Module) -> Iterator[FunctionNode]:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def is_test_file(path: str, root: str | None = None) -> bool:
    """Tests repeat setup on purpose, so they don't count as duplication.
    Judged on the path inside the project, so a checkout that happens to live
    in ~/tests/ isn't all tests."""
    if root is not None:
        try:
            path = os.path.relpath(path, root)
        except ValueError:
            pass
    parts = path.replace("\\", "/").split("/")
    name = parts[-1]
    return (name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
            or any(p in ("test", "tests", "testing") for p in parts[:-1]))


def file_fingerprints(tree: ast.Module, path: str) -> list[Fingerprint]:
    return [Fingerprint(fingerprint(fn), fn.name, fn.lineno, path)
            for fn in functions(tree) if big_enough(fn)]
