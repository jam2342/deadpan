"""Run the rules over a file, and apply fixes only when the result is provably safe."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

from .core import Edit, Finding, SourceFile
from .rules import RULES

MAX_PASSES = 4


class UnsafeFix(Exception):
    pass


def check(src: SourceFile) -> list[Finding]:
    findings = []
    for rule in RULES:
        for f in rule(src):
            if src.config.wants(f.code) and not src.is_suppressed(f):
                findings.append(f)
    findings.sort(key=lambda f: (f.line, f.col, f.code))
    return findings


def _pick(edits: list[Edit]) -> list[Edit]:
    """Drop edits that overlap an earlier, wider one."""
    chosen: list[Edit] = []
    last_end = -1
    for e in sorted(set(edits), key=lambda e: (e.start, -e.end)):
        if e.start >= last_end:
            chosen.append(e)
            last_end = max(last_end, e.end)
    return chosen


def _apply(text: str, edits: list[Edit]) -> str:
    for e in sorted(edits, key=lambda e: e.start, reverse=True):
        text = text[: e.start] + e.text + text[e.end:]
    return text


def _verify(old_tree: ast.Module, new_text: str, edits: list[Edit], path: str) -> None:
    """The fixed file must parse, and its AST must equal the old one minus
    exactly the statements the edits said they'd remove. Comment edits remove
    nothing, so for them the trees must be identical."""
    try:
        new_tree = ast.parse(new_text, filename=path)
    except SyntaxError as exc:
        raise UnsafeFix(f"fix would break the syntax ({exc.msg}, line {exc.lineno})") from exc
    removed = {i for e in edits for i in e.removes_stmts}
    expected = ast.Module(body=[s for i, s in enumerate(old_tree.body) if i not in removed],
                          type_ignores=old_tree.type_ignores)
    if ast.dump(expected) != ast.dump(new_tree):
        raise UnsafeFix("fix would change the program, not just its comments")


@dataclass
class FixResult:
    text: str
    applied: list[Finding] = field(default_factory=list)
    remaining: list[Finding] = field(default_factory=list)


def fix(src: SourceFile, make_source) -> FixResult:
    """Apply fixable findings until nothing changes. make_source(text) builds
    a fresh SourceFile, since each pass can expose new findings (deleting one
    comment can turn its neighbour into a lone narration comment)."""
    current = src
    applied: list[Finding] = []
    for _ in range(MAX_PASSES):
        findings = check(current)
        fixable = [f for f in findings if f.fixable]
        if not fixable:
            return FixResult(current.text, applied, findings)
        edits = _pick([f.edit for f in fixable])
        new_text = _apply(current.text, edits)
        _verify(current.tree, new_text, edits, current.path)
        applied.extend(f for f in fixable if f.edit in edits)
        current = make_source(new_text)
    return FixResult(current.text, applied, check(current))
