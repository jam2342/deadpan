"""TS601 example-usage-block, TS602 demo-main-block.

"# Example usage:" followed by a few calls at the bottom of a module is chat
residue: it shows the person asking how to call the code. It's safe to drop
when nothing above depends on the names it creates.

`if __name__ == "__main__":` is different. Real scripts need it, so we only
touch a main block that looks like a demo (no argv, no argparse, no main()),
and only remove it when strip-main is on.
"""

from __future__ import annotations

import ast
import re
import symtable
from collections.abc import Iterator

from ..core import Edit, Finding, SourceFile

CODES = ("TS601", "TS602")

MARKER = re.compile(
    r"^(?:(?:simple |basic |sample |quick )?(?:example|usage|demo)(?: usage| of usage| code)?s?"
    r"|how to use(?: it| this)?|test(?:ing)? (?:the |our |this )?(?:function|code|class|module|implementation|it)s?"
    r"|try it(?: out)?|let'?s (?:test|try) (?:it|this))\s*[:.!]?$",
    re.I,
)
_ENTRY_NAMES = {"argparse", "optparse", "getopt", "click", "typer", "fire", "uvicorn", "unittest",
                "pytest", "doctest", "argv", "sys"}


def _is_main_guard(stmt: ast.stmt) -> bool:
    if not isinstance(stmt, ast.If):
        return False
    t = stmt.test
    return (isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and t.left.id == "__name__"
            and len(t.comparators) == 1 and isinstance(t.comparators[0], ast.Constant)
            and t.comparators[0].value == "__main__")


def _is_entry_point(stmt: ast.If) -> bool:
    """A main block that hands off to a function or reads the command line.
    Demos print things and build literal sample data instead."""
    if len(stmt.body) == 1 and isinstance(stmt.body[0], ast.Expr) and isinstance(stmt.body[0].value, ast.Call) \
            and getattr(stmt.body[0].value.func, "id", None) not in ("print", "pprint", "pp"):
        return True  # main(), unittest.main(), sys.exit(cli()); print(f(...)) is a demo
    for node in ast.walk(stmt):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if any(part in name.lower() for part in ("main", "cli", "serve", "run", "app")):
                return True
        if isinstance(node, ast.Name) and node.id in _ENTRY_NAMES:
            return True
        if isinstance(node, ast.Attribute) and node.attr in _ENTRY_NAMES:
            return True
    return False


def _bound(stmts: list[ast.stmt]) -> set[str]:
    names = set()
    for stmt in stmts:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                names.add(node.id)
            elif isinstance(node, ast.alias):
                names.add((node.asname or node.name).split(".")[0])
    return names


def _globals_used(src: SourceFile, kept: list[ast.stmt]) -> set[str]:
    """Module-level names that the kept code reads.

    Top-level statements are walked directly. Function bodies go through
    symtable, so a parameter that happens to share a global's name doesn't
    count as a use of the global.
    """
    names: set[str] = set()
    last_kept = kept[-1].end_lineno if kept else 0

    def walk_top(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                # Decorators, defaults and annotations run at module level.
                for part in [*getattr(child, "decorator_list", []), *child.args.defaults,
                             *[d for d in child.args.kw_defaults if d is not None]]:
                    walk_top(part)
                continue
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
                names.add(child.id)
            walk_top(child)

    walk_top(ast.Module(body=kept, type_ignores=[]))

    def walk_table(table: symtable.SymbolTable) -> None:
        for child in table.get_children():
            if child.get_lineno() <= last_kept:
                if child.get_type() != "class":
                    names.update(sym.get_name() for sym in child.get_symbols()
                                 if sym.is_referenced() and (sym.is_global() or sym.is_free()))
                walk_table(child)

    walk_table(symtable.symtable(src.text, src.path, "exec"))
    return names


def _removal(src: SourceFile, first_line: int, removed_from: int) -> Edit:
    """Delete from first_line to EOF, plus the blank lines just above it."""
    last_kept = first_line - 1
    while last_kept > 0 and not src.line_text(last_kept).strip():
        last_kept -= 1
    start = src.line_starts[last_kept] if last_kept > 0 else 0
    return Edit(start, len(src.text), removes_stmts=tuple(range(removed_from, len(src.tree.body))))


def _tail_is_trivia(src: SourceFile, after_line: int) -> bool:
    """Only comments and blank lines after after_line."""
    return all(ln not in src.code_lines for ln in range(after_line + 1, len(src.lines) + 1))


def check(src: SourceFile) -> Iterator[Finding]:
    if src.path.endswith("__main__.py"):
        return
    body = src.tree.body
    if not body:
        return

    handled_main = False
    for c in src.comments:
        if c.inline or c.col != 0 or not MARKER.match(c.text):
            continue
        idx = next((i for i, s in enumerate(body) if s.lineno > c.line), None)
        if idx is None:
            continue
        tail, kept = body[idx:], body[:idx]
        if any(isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) for s in tail):
            continue
        mains = [s for s in tail if _is_main_guard(s)]
        if any(_is_entry_point(m) for m in mains):
            continue
        handled_main = bool(mains)
        clash = _bound(tail) & _globals_used(src, kept)
        edit = None
        if not clash and (not mains or src.config.strip_main):
            edit = _removal(src, c.line, idx)
        why = "" if edit else " (has a __main__ guard; run with --strip-main to remove)"
        if clash:
            why = f" (not removed: code above uses {', '.join(sorted(clash))} from it)"
        yield src.finding(c.line, c.col, "TS601", f"example-usage block at the end of the module{why}", edit=edit)
        break

    if handled_main:
        return
    last = body[-1]
    if _is_main_guard(last) and not _is_entry_point(last) and _tail_is_trivia(src, last.end_lineno):
        kept = body[:-1]
        clash = _bound([last]) & _globals_used(src, kept)
        edit = None
        if src.config.strip_main and not clash:
            # Take the comment lines sitting directly on top of the guard with it.
            first = last.lineno
            while first > 1 and src.line_text(first - 1).lstrip().startswith("#"):
                first -= 1
            edit = _removal(src, first, len(body) - 1)
        hint = "" if edit else " (run with --strip-main to remove)"
        yield src.finding(last.lineno, last.col_offset, "TS602",
                          f"__main__ block only demos the module; move it to a test or an example{hint}",
                          edit=edit)
