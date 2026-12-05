"""Run the rules over a file, and apply fixes only when the result is provably safe."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

from .core import Edit, Finding, SourceFile
from .rules import RULES

MAX_PASSES = 4


class UnsafeFix(Exception):
    pass


def check(src: SourceFile, region: Region | None = None) -> list[Finding]:
    findings = []
    # Rules that are expensive per finding (repo-wide lookups) can ask
    # src.in_region(line) to skip work the region filter would throw away.
    src.in_region = (lambda line: region.covers_line(src, line)) if region is not None else (lambda line: True)
    for codes, rule in RULES:
        if not any(src.config.wants(code) for code in codes):
            continue
        for f in rule(src):
            if src.config.wants(f.code) and not src.is_suppressed(f) and (region is None or region.covers(src, f)):
                findings.append(f)
    findings.sort(key=lambda f: (f.line, f.col, f.code))
    return findings


class Region:
    """The parts of a file the user changed, as character ranges.

    Ranges rather than line numbers because a fix pass deletes lines, and the
    next pass has to know where the user's lines ended up.
    """

    def __init__(self, ranges: list[tuple[int, int]]):
        self.ranges = ranges

    @classmethod
    def from_lines(cls, src: SourceFile, lines: set[int]) -> Region:
        ranges: list[tuple[int, int]] = []
        for line in sorted(n for n in lines if 0 < n <= len(src.lines)):
            start, end = src.line_starts[line - 1], src.line_starts[line]
            if ranges and ranges[-1][1] == start:
                ranges[-1] = (ranges[-1][0], end)
            else:
                ranges.append((start, end))
        return cls(ranges)

    def covers(self, src: SourceFile, finding: Finding) -> bool:
        return self.covers_offset(src.offset(finding.line, finding.col))

    def covers_line(self, src: SourceFile, line: int) -> bool:
        start, end = src.line_starts[line - 1], src.line_starts[line]
        return any(s < end and start < e for s, e in self.ranges)

    def covers_offset(self, offset: int) -> bool:
        return any(start <= offset < end for start, end in self.ranges)

    def shifted(self, edits: list[Edit]) -> Region:
        def move(offset: int) -> int:
            delta = 0
            for e in edits:
                if e.end <= offset:
                    delta += len(e.text) - (e.end - e.start)
                elif e.start < offset:
                    return e.start + delta  # inside a deleted span: snap to where it was
            return offset + delta

        moved = [(move(s), move(e)) for s, e in self.ranges]
        return Region([(s, e) for s, e in moved if e > s])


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


def fix(src: SourceFile, make_source, region: Region | None = None) -> FixResult:
    """Apply fixable findings until nothing changes. make_source(text) builds
    a fresh SourceFile, since each pass can expose new findings (deleting one
    comment can turn its neighbour into a lone narration comment). With a
    region, only findings that start inside it are touched."""
    current = src
    applied: list[Finding] = []
    for _ in range(MAX_PASSES):
        findings = check(current, region)
        fixable = [f for f in findings if f.fixable]
        if not fixable:
            return FixResult(current.text, applied, findings)
        edits = _pick([f.edit for f in fixable])
        new_text = _apply(current.text, edits)
        _verify(current.tree, new_text, edits, current.path)
        applied.extend(f for f in fixable if f.edit in edits)
        if region is not None:
            region = region.shifted(sorted(edits, key=lambda e: e.start))
        current = make_source(new_text)
    return FixResult(current.text, applied, check(current, region))
