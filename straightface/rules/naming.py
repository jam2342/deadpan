"""SF401 generic-name: variables called data, result, temp, processed_list...

Warn only. Renaming safely needs scope analysis, and picking a better name
needs to know what the value means, which is the human's job.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator

from ..core import Finding, SourceFile

CODES = ("SF401",)

# Fine in a five-line function, meaningless in a fifty-line one.
GENERIC_NAMES = frozenset("""
data result results res ret retval return_value temp tmp obj item stuff thing things foo bar baz
""".split())
# Bad at any size: the extra word adds length but no meaning.
PADDED_NAMES = frozenset("""
res_obj my_list my_dict my_var new_list new_dict final_result final_output output_data input_data
processed_data processed_list processed_items result_list result_dict data_list data_dict
temp_list temp_dict temp_data response_data
""".split())
SMALL_SCOPE = 15  # lines

_PATTERNS = [
    re.compile(r"^(?:data|result|temp|tmp|res|obj|item|val|var)_?\d+$"),
    re.compile(r"^(?:processed|final|new|temp|tmp|my)_(?:data|list|dict|result|results|items|values|output|obj|var)$"),
    re.compile(r"^(?:data|result|results|res|items|values|output)_(?:list|dict|obj|final|new)$"),
]


def _is_generic(name: str, scope_lines: int, extra: set[str], allowed: set[str]) -> bool:
    if name in allowed:
        return False
    if name in PADDED_NAMES or name in extra or any(p.match(name) for p in _PATTERNS):
        return True
    return name in GENERIC_NAMES and scope_lines > SMALL_SCOPE


class _Scope(ast.NodeVisitor):
    def __init__(self, src: SourceFile):
        self.src = src
        self.extra = src.config.generic_names
        self.allowed = src.config.allowed_names
        self.reported: list[set[str]] = [set()]
        self.sizes: list[int] = [len(src.lines)]
        self.findings: list[Finding] = []

    def _bind(self, target: ast.AST) -> None:
        for node in ast.walk(target):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                name = node.id
                if _is_generic(name, self.sizes[-1], self.extra, self.allowed) and name not in self.reported[-1]:
                    self.reported[-1].add(name)
                    self.findings.append(self.src.finding(
                        node.lineno, node.col_offset, "SF401",
                        f"`{name}` says nothing about what it holds; name it after its meaning"))

    def _scoped(self, node: ast.AST) -> None:
        self.reported.append(set())
        self.sizes.append(node.end_lineno - node.lineno + 1)
        self.generic_visit(node)
        self.sizes.pop()
        self.reported.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = _scoped

    def visit_Assign(self, node: ast.Assign) -> None:
        for t in node.targets:
            self._bind(t)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._bind(node.target)
        self.generic_visit(node)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self._bind(node.target)
        self.generic_visit(node)

    def visit_withitem(self, node: ast.withitem) -> None:
        if node.optional_vars is not None:
            self._bind(node.optional_vars)
        self.generic_visit(node)

    # Loop and comprehension targets (`for item in items`) are left alone on
    # purpose: short-lived names in a tight scope are how people actually write.


def check(src: SourceFile) -> Iterator[Finding]:
    visitor = _Scope(src)
    visitor.visit(src.tree)
    yield from visitor.findings
