"""SF501 thin-wrapper, SF502 single-use-constant (opt-in).

Both need to know how often a name is used across the repo. The project
index gives a word count that errs high, so we only flag a name that appears
exactly twice in the whole repo: once where it's defined, once where it's used.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

from ..clones import body_without_docstring
from ..core import Finding, SourceFile
from ..index import file_occurrences

CODES = ("SF501", "SF502", "SF503")


def _uses(src: SourceFile, name: str) -> int:
    """Occurrences of name anywhere, minus its definition."""
    if src.index is not None:
        total = src.index.occurrences(name)
        # The index reads the file from disk; a staged or edited copy may differ.
        total = max(total, file_occurrences(src.text, name))
    else:
        total = file_occurrences(src.text, name)
    return total - 1


def _exported(src: SourceFile) -> set[str]:
    for stmt in src.tree.body:
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in stmt.targets):
            if isinstance(stmt.value, (ast.List, ast.Tuple)):
                return {e.value for e in stmt.value.elts if isinstance(e, ast.Constant)}
    return set()


def _forwards_args(node: ast.FunctionDef | ast.AsyncFunctionDef, call: ast.Call) -> bool:
    params = [a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]
    passed = [a.id for a in call.args if isinstance(a, ast.Name)]
    passed += [k.value.id for k in call.keywords if isinstance(k.value, ast.Name)]
    return len(passed) == len(call.args) + len(call.keywords) and sorted(passed) == sorted(params)


def _functions(tree: ast.Module) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Module-level and nested functions, skipping methods (they implement interfaces)."""
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                continue
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield child
            stack.append(child)


def check(src: SourceFile) -> Iterator[Finding]:
    yield from _long_file(src)
    exported = _exported(src)

    for node in _functions(src.tree):
        if node.decorator_list or node.name.startswith("__") or node.name in exported:
            continue
        body = body_without_docstring(node)
        if len(body) != 1 or not isinstance(body[0], (ast.Return, ast.Expr)):
            continue
        if body[0].end_lineno != body[0].lineno:
            continue
        if _uses(src, node.name) != 1:
            continue
        value = body[0].value
        # A one-line helper that transforms its input can still earn its name.
        # One that hands its arguments straight to another function can't.
        if isinstance(value, ast.Call) and _forwards_args(node, value):
            yield src.finding(node.lineno, node.col_offset, "SF501",
                              f"`{node.name}` only forwards its arguments to `{ast.unparse(value.func)}` "
                              "and is used once; call that directly")

    for stmt in src.tree.body:
        if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)):
            continue
        name = stmt.targets[0].id
        value = stmt.value
        if not name.lstrip("_").isupper():
            continue
        if name in exported or not isinstance(value, ast.Constant):
            continue
        if isinstance(value.value, bool) or value.value is None:
            continue
        if isinstance(value.value, str) and len(value.value) > 24:
            continue  # a long string earns its name just by being long
        if _uses(src, name) == 1:
            yield src.finding(stmt.lineno, stmt.col_offset, "SF502",
                              f"constant `{name}` is used once; inline it unless the name explains the value")


def _long_file(src: SourceFile) -> Iterator[Finding]:
    """SF503: the file is already past the limit and this change adds to it.

    Agents append: a new function goes at the bottom of whatever file is open,
    so the biggest file keeps growing. A file that's merely long isn't news,
    so this only fires when a change makes it longer.
    """
    size = len(src.lines)
    if not src.growth or src.growth <= 0 or size <= src.config.max_file_lines:
        return
    line = next((n for n in range(1, size + 1) if src.in_region(n)), 1)
    yield src.finding(line, 0, "SF503",
                      f"this file is {size} lines (limit {src.config.max_file_lines}) and the change adds "
                      f"{src.growth} more; put new code in a new module instead")
