"""Output formats: text for terminals, markdown for PR comments, github for
inline annotations, json for anything else."""

from __future__ import annotations

import json
from collections import Counter, defaultdict

from .core import Finding

MARKER = "<!-- straightface-report -->"
COMMENT_LIMIT = 60_000  # GitHub rejects comment bodies over 65,536 characters


def _summary(findings: list[Finding], files: int) -> str:
    if not findings:
        return f"No AI-style artifacts found in {files} file{'s' * (files != 1)}."
    fixable = sum(f.fixable for f in findings)
    touched = len({f.path for f in findings})
    noun = "issue" if len(findings) == 1 else "issues"
    return (f"Found {len(findings)} {noun} in {touched} of {files} file{'s' * (files != 1)} "
            f"({fixable} fixable with --fix).")


def text(findings: list[Finding], files: int, diff: str = "", fixed: int = 0) -> str:
    out = []
    for f in findings:
        tag = " [fixable]" if f.fixable else ""
        out.append(f"{f.path}:{f.line}:{f.col + 1}: {f.code} {f.name}  {f.message}{tag}")
    if diff:
        out.append("")
        out.append(diff.rstrip("\n"))
    out.append("")
    if fixed:
        out.append(f"Fixed {fixed} issue{'s' * (fixed != 1)}.")
    out.append(_summary(findings, files) if findings or not fixed else "Nothing left to report.")
    return "\n".join(out) + "\n"


def as_json(findings: list[Finding], files: int, diff: str = "", fixed: int = 0) -> str:
    return json.dumps({
        "files_checked": files,
        "fixed": fixed,
        "findings": [
            {"path": f.path, "line": f.line, "column": f.col + 1, "code": f.code, "name": f.name,
             "message": f.message, "severity": f.severity, "fixable": f.fixable}
            for f in findings
        ],
        "diff": diff,
    }, indent=2) + "\n"


def _gh_escape(value: str, prop: bool = False) -> str:
    value = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if prop:
        value = value.replace(":", "%3A").replace(",", "%2C")
    return value


# GitHub shows at most 10 annotations of each level per step and silently
# drops the rest. Spreading findings over three levels triples what's visible,
# and the levels carry meaning: error = must fix, warning = straightface can fix it,
# notice = a judgement call.
ANNOTATIONS_PER_LEVEL = 10


def _level(f: Finding) -> str:
    if f.severity == "error":
        return "error"
    return "warning" if f.fixable else "notice"


def github(findings: list[Finding], files: int, diff: str = "", fixed: int = 0) -> str:
    by_level: dict[str, list[Finding]] = {"error": [], "warning": [], "notice": []}
    for f in findings:
        by_level[_level(f)].append(f)
    hidden = sum(max(0, len(items) - ANNOTATIONS_PER_LEVEL) for items in by_level.values())
    if hidden:
        # The overflow note needs one of the notice slots.
        hidden += 1 if len(by_level["notice"]) >= ANNOTATIONS_PER_LEVEL else 0

    lines = []
    for level, items in by_level.items():
        room = ANNOTATIONS_PER_LEVEL - (1 if level == "notice" and hidden else 0)
        for f in items[:room]:
            title = _gh_escape(f"{f.code} {f.name}", prop=True)
            lines.append(f"::{level} file={_gh_escape(f.path, True)},line={f.line},col={f.col + 1},"
                         f"title={title}::{_gh_escape(f.message)}")
    if hidden:
        lines.append(f"::notice title=straightface::{hidden} more finding{'s' * (hidden != 1)} not shown inline "
                     "(GitHub caps annotations at 10 per type). The PR comment and job summary list them all.")
    return "\n".join(lines) + ("\n" if lines else "")


def _cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def markdown(findings: list[Finding], files: int, diff: str = "", fixed: int = 0) -> str:
    out = [MARKER, "### straightface", ""]
    if not findings:
        out.append(f"No AI-style artifacts in the {files} changed Python file{'s' * (files != 1)}.")
        return "\n".join(out) + "\n"

    fixable = sum(f.fixable for f in findings)
    touched = len({f.path for f in findings})
    out.append(f"{len(findings)} AI-style artifact{'s' * (len(findings) != 1)} in {touched} of {files} "
               f"changed file{'s' * (files != 1)}. {fixable} can be fixed with `straightface --fix`; "
               "the rest need a human.")
    out.append("")
    out.append("| Rule | Count | Fixable |")
    out.append("|---|---:|---:|")
    by_code = Counter(f.code for f in findings)
    fix_by_code = Counter(f.code for f in findings if f.fixable)
    names = {f.code: f.name for f in findings}
    for code, count in sorted(by_code.items()):
        out.append(f"| `{code}` {names[code]} | {count} | {fix_by_code[code] or ''} |")
    out.append("")

    by_file: dict[str, list[Finding]] = defaultdict(list)
    for f in findings:
        by_file[f.path].append(f)
    for n, (path, items) in enumerate(by_file.items()):
        if len("\n".join(out)) > COMMENT_LIMIT * 0.75:
            rest = sum(len(v) for v in list(by_file.values())[n:])
            out.append(f"...and {rest} more in other files. The job log has the full list.")
            out.append("")
            break
        out.append(f"<details><summary><code>{path}</code>: {len(items)}</summary>")
        out.append("")
        out.append("| Line | Rule | Note |")
        out.append("|---:|---|---|")
        for f in items:
            mark = " (fixable)" if f.fixable else ""
            out.append(f"| {f.line} | `{f.code}` {f.name}{mark} | {_cell(f.message)} |")
        out.append("")
        out.append("</details>")
        out.append("")

    if diff and fixable:
        out.append("<details><summary>Proposed fixes</summary>")
        out.append("")
        body = "\n".join(out)
        room = COMMENT_LIMIT - len(body) - 200
        shown = diff if len(diff) <= room else diff[: max(room, 0)].rsplit("\n", 1)[0] + "\n... (diff truncated)\n"
        out.append("```diff")
        out.append(shown.rstrip("\n"))
        out.append("```")
        out.append("")
        out.append("</details>")
        out.append("")

    out.append("<sub>Warnings are judgement calls; silence one with `# straightface: ignore[CODE]` on that line.</sub>")
    return "\n".join(out) + "\n"


FORMATS = {"text": text, "json": as_json, "github": github, "markdown": markdown}
