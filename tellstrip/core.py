"""Findings, edits, and the parsed view of a file that every rule works from."""

from __future__ import annotations

import ast
import io
import re
import tokenize
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Config
    from .index import ProjectIndex

RULE_NAMES = {
    "SF101": "conversational-comment",
    "SF102": "narration-comment",
    "SF103": "emoji-in-comment",
    "SF104": "emoji-in-string",
    "SF105": "placeholder-comment",
    "SF201": "docstring-restates-name",
    "SF202": "docstring-outweighs-code",
    "SF301": "swallowed-exception",
    "SF302": "try-cannot-raise",
    "SF303": "guessing-fallback",
    "SF304": "test-special-case",
    "SF305": "redundant-alias",
    "SF306": "import-fallback",
    "SF307": "impossible-guard",
    "SF308": "mock-only-test",
    "SF401": "generic-name",
    "SF501": "thin-wrapper",
    "SF502": "single-use-constant",
    "SF503": "long-file",
    "SF601": "example-usage-block",
    "SF602": "demo-main-block",
    "SF701": "duplicate-function",
}

RULE_SUMMARY = {
    "SF101": "fix   Comment talks to the chat or describes the edit (\"Step 1\", \"Updated to...\").",
    "SF102": "fix   Comment restates the line of code it sits on.",
    "SF103": "fix   Emoji in a comment.",
    "SF104": "warn  Emoji in a string literal (log lines, CLI output).",
    "SF105": "warn  Placeholder: \"TODO: implement\", \"in a real app you would...\".",
    "SF201": "warn  Docstring only restates the function or class name.",
    "SF202": "warn  Args/Returns docstring longer than the function it documents.",
    "SF301": "warn  Broad except that logs or returns None and carries on.",
    "SF302": "warn  try block around code that cannot raise.",
    "SF303": "warn  Tries several keys for one value: d.get('a') or d.get('A').",
    "SF304": "error Code or comment special-cases tests.",
    "SF305": "warn  Module-level alias for a function or class defined right there.",
    "SF306": "warn  try/except ImportError around a package the project requires.",
    "SF307": "warn  isinstance/None/hasattr check the annotations or __init__ already settle.",
    "SF308": "warn  Test that only asserts on mocks it built and never runs real code.",
    "SF401": "warn  Generic variable name: data, result, temp, processed_list...",
    "SF501": "warn  Function that only forwards its arguments to another call, used once.",
    "SF502": "warn  Constant used once.",
    "SF503": "warn  Change makes a file that's already over max-file-lines longer.",
    "SF601": "fix   \"# Example usage\" block at the end of a module.",
    "SF602": "warn  Demo-only __main__ block (fixable with --strip-main).",
    "SF701": "warn  Function with the same body as one that already exists, names aside.",
}


@dataclass(frozen=True)
class Edit:
    """Replace source[start:end] with text. Offsets count characters, not bytes.

    removes_stmts lists the module-level statements this edit deletes, so the
    fixer knows which AST change to expect. Comment edits leave it empty and
    must not change the AST at all.
    """

    start: int
    end: int
    text: str = ""
    removes_stmts: tuple[int, ...] = ()


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    col: int
    code: str
    message: str
    severity: str = "warn"  # "warn" or "error"
    edit: Edit | None = None

    @property
    def name(self) -> str:
        return RULE_NAMES[self.code]

    @property
    def fixable(self) -> bool:
        return self.edit is not None


@dataclass(frozen=True)
class Comment:
    line: int
    col: int
    text: str  # without the leading '#', stripped
    raw: str  # the token exactly as written, '#' included
    inline: bool  # code precedes it on the same line


SUPPRESS_RE = re.compile(r"straightface:\s*ignore(?:\[([A-Z0-9,\s]+)\])?", re.I)


def split_lines(text: str) -> list[str]:
    # Split on "\n" only, the way tokenize sees the file. str.splitlines also
    # breaks on \x0c, \u2028 and friends, which would knock offsets out of line.
    parts = text.split("\n")
    lines = [p + "\n" for p in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


class SourceFile:
    def __init__(self, path: str, text: str, config: Config, index: ProjectIndex | None = None):
        self.path = path
        self.abspath = str(Path(path).resolve())
        self.text = text
        self.config = config
        self.index = index
        self.in_region = lambda line: True  # the engine narrows this to the changed lines
        self.growth: int | None = None  # lines the change adds, net; None outside a git scope
        self.lines = split_lines(text)
        self.line_starts = []
        pos = 0
        for line in self.lines:
            self.line_starts.append(pos)
            pos += len(line)
        self.line_starts.append(pos)

    def offset(self, line: int, col: int = 0) -> int:
        return self.line_starts[line - 1] + col

    def line_text(self, line: int) -> str:
        return self.lines[line - 1] if 0 < line <= len(self.lines) else ""

    def line_span(self, first: int, last: int) -> tuple[int, int]:
        """Character range covering whole lines first..last, newline included."""
        return self.line_starts[first - 1], self.line_starts[last]

    @cached_property
    def tree(self) -> ast.Module:
        return ast.parse(self.text, filename=self.path)

    @cached_property
    def nodes(self) -> list[ast.AST]:
        """Every node in the tree, walked once and shared by the rules."""
        return list(ast.walk(self.tree))

    def segment(self, node: ast.AST) -> str:
        """The source lines a node spans."""
        return self.text[self.line_starts[node.lineno - 1]:self.line_starts[min(node.end_lineno, len(self.lines))]]

    @cached_property
    def tokens(self) -> list[tokenize.TokenInfo]:
        return list(tokenize.generate_tokens(io.StringIO(self.text).readline))

    @cached_property
    def comments(self) -> list[Comment]:
        out = []
        for tok in self.tokens:
            if tok.type != tokenize.COMMENT:
                continue
            line, col = tok.start
            before = self.line_text(line)[:col]
            out.append(Comment(line, col, tok.string[1:].strip(), tok.string, inline=bool(before.strip())))
        return out

    @cached_property
    def code_lines(self) -> set[int]:
        """Lines that hold at least one real token (not a comment or blank)."""
        skip = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                tokenize.DEDENT, tokenize.ENDMARKER, tokenize.ENCODING}
        lines: set[int] = set()
        for tok in self.tokens:
            if tok.type not in skip:
                lines.update(range(tok.start[0], tok.end[0] + 1))
        return lines

    @cached_property
    def suppressions(self) -> dict[int, set[str] | None]:
        """Line -> suppressed codes. None means every code on that line."""
        out: dict[int, set[str] | None] = {}
        for c in self.comments:
            m = SUPPRESS_RE.search(c.text)
            if not m:
                continue
            if m.group(1):
                out[c.line] = {code.strip().upper() for code in m.group(1).split(",") if code.strip()}
            else:
                out[c.line] = None
        return out

    def is_suppressed(self, finding: Finding) -> bool:
        if finding.line not in self.suppressions:
            return False
        codes = self.suppressions[finding.line]
        return codes is None or finding.code in codes

    def finding(self, line: int, col: int, code: str, message: str, *,
                edit: Edit | None = None, severity: str = "warn") -> Finding:
        return Finding(self.path, line, col, code, message, severity, edit)
