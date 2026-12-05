"""TS201 docstring-restates-name, TS202 docstring-outweighs-code."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator

from ..core import Finding, SourceFile
from ..words import content_words, identifier_words, stem

CODES = ("TS201", "TS202")

# Words that pad a docstring without adding anything the signature didn't say.
_FILLER = {stem(w) for w in "function method class given provided specified input passed object instance "
                            "helper utility simple basic".split()}
_SECTION = re.compile(r"^\s*(?:Args|Arguments|Parameters|Params|Returns?|Yields?|Raises?|Example|Examples)\s*:?\s*$"
                      r"|^\s*:(?:param|returns?|rtype|type|raises)\b", re.M)


def _body_without_docstring(node: ast.AST) -> list[ast.stmt]:
    body = node.body
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def _span(stmts: list[ast.stmt]) -> int:
    if not stmts:
        return 0
    return stmts[-1].end_lineno - stmts[0].lineno + 1


def check(src: SourceFile) -> Iterator[Finding]:
    for node in ast.walk(src.tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        doc = ast.get_docstring(node, clean=True)
        if not doc:
            continue
        doc_node = node.body[0]

        name_words = identifier_words(node.name)
        if not isinstance(node, ast.ClassDef):
            for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                if arg.arg not in ("self", "cls"):
                    name_words |= identifier_words(arg.arg)

        lines = [ln for ln in doc.splitlines() if ln.strip()]
        if len(lines) == 1 and not re.search(r"[\d()\[\]`'\"=<>]", lines[0]):
            words = {w for w in content_words(lines[0]) if w not in _FILLER}
            if len(words) >= 2 and words <= name_words:
                yield src.finding(doc_node.lineno, doc_node.col_offset, "TS201",
                                  f"docstring just restates `{node.name}`; say what isn't obvious or drop it")
                continue

        if isinstance(node, ast.ClassDef):
            continue
        body = _body_without_docstring(node)
        body_lines = _span(body)
        doc_lines = doc_node.end_lineno - doc_node.lineno + 1
        if _SECTION.search(doc) and len(body) <= 2 and doc_lines >= max(4, 2 * body_lines):
            yield src.finding(doc_node.lineno, doc_node.col_offset, "TS202",
                              f"{doc_lines}-line docstring with Args/Returns on a {body_lines}-line function; "
                              "the signature already says this")
