"""straightface: find and remove AI-generated artifacts from Python code."""

from __future__ import annotations

import argparse
import difflib
import io
import subprocess
import sys
import tokenize
from pathlib import Path

from . import __version__, report
from .config import OPT_IN, load_config
from .core import RULE_NAMES, RULE_SUMMARY, Finding, SourceFile, split_lines
from .engine import Region, UnsafeFix, check, fix
from .files import GitError, changed_lines, line_growth, repo_root, scoped_files, staged_text, walk_python_files
from .index import ProjectIndex


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="straightface",
        description="Find and remove AI-generated artifacts in Python code: narrating comments, "
                    "chat residue, hedging error handling, generic names, demo blocks.",
    )
    p.add_argument("paths", nargs="*", type=Path, help="files or directories (default: files changed in git)")
    scope = p.add_mutually_exclusive_group()
    scope.add_argument("--staged", action="store_true", help="files staged for commit, as staged")
    scope.add_argument("--changed", action="store_true",
                       help="staged, modified and untracked files (the default when no paths are given)")
    scope.add_argument("--since", metavar="REF", help="files changed on this branch since REF, e.g. origin/main")
    scope.add_argument("--all", action="store_true", help="every Python file in the project")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="also print a diff of the fixes, change nothing")
    mode.add_argument("--fix", action="store_true", help="apply the safe fixes in place")
    p.add_argument("--whole-file", action="store_true",
                   help="with a git scope, report on whole files, not just the changed lines")
    p.add_argument("--strip-main", action="store_true", default=None,
                   help="let fixes remove demo-only `if __name__ == '__main__'` blocks")
    p.add_argument("--format", choices=sorted(report.FORMATS), default="text")
    p.add_argument("--select", metavar="CODES", help="only these rules, e.g. SF1,SF301")
    p.add_argument("--extend-select", metavar="CODES", help="add rules to the default set, e.g. SF305,SF502")
    p.add_argument("--ignore", metavar="CODES", help="skip these rules, e.g. SF401")
    p.add_argument("--strict", action="store_true", help="exit 1 on warnings too, not only fixable issues")
    p.add_argument("--exit-zero", action="store_true", help="always exit 0 unless straightface itself fails")
    p.add_argument("--config", type=Path, help="config file (default: nearest .straightface.toml or pyproject.toml)")
    p.add_argument("--list-rules", action="store_true", help="show every rule and exit")
    p.add_argument("--version", action="version", version=f"straightface {__version__}")
    return p


def _codes(value: str | None) -> set[str]:
    return {c.strip().upper() for c in (value or "").split(",") if c.strip()}


def _decode(data: bytes) -> tuple[str, str]:
    encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
    return data.decode(encoding), encoding


def _display(path: Path) -> str:
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _unstaged_changes(root: Path, path: Path) -> bool:
    proc = subprocess.run(["git", "diff", "--quiet", "--", str(path)], cwd=root, check=False)
    return proc.returncode != 0


def _diff(path: str, old: str, new: str) -> str:
    return "".join(difflib.unified_diff(split_lines(old), split_lines(new), f"a/{path}", f"b/{path}"))


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    err = sys.stderr

    if args.list_rules:
        for code, name in RULE_NAMES.items():
            extra = "  (opt-in)" if code in OPT_IN else ""
            print(f"{code}  {name:<24} {RULE_SUMMARY[code]}{extra}")
        return 0

    try:
        config = load_config(args.config)
    except (OSError, ValueError) as exc:
        print(f"straightface: {exc}", file=err)
        return 2
    config.select |= _codes(args.select)
    config.extend_select |= _codes(args.extend_select)
    config.ignore |= _codes(args.ignore)
    if args.strip_main is not None:
        config.strip_main = args.strip_main

    scoped = args.staged or args.changed or args.since or args.all
    if args.paths and scoped:
        print("straightface: give paths or a git scope (--staged/--changed/--since/--all), not both", file=err)
        return 2

    staged_mode = args.staged and not args.fix
    root: Path | None = None
    line_map: dict[Path, set[int]] | None = None
    growth: dict[Path, int] | None = None
    try:
        if args.paths:
            files = list(walk_python_files(args.paths, config))
            for p in args.paths:
                if p.is_file() and config.is_excluded(p):
                    print(f"straightface: skipping {_display(p)}: excluded by config", file=err)
        elif args.all:
            files = list(walk_python_files([config.root], config))
        else:
            root = repo_root()
            mode = "staged" if args.staged else "since" if args.since else "changed"
            candidates = scoped_files(root, mode, args.since)
            if not args.whole_file:
                line_map = changed_lines(root, mode, args.since)
            growth = line_growth(root, mode, args.since)
            files = [p for p in candidates
                     if p.suffix in (".py", ".pyi") and not config.is_excluded(p) and (staged_mode or p.is_file())]
    except GitError as exc:
        hint = " Pass file paths or run inside a git repository." if "not a git repository" in str(exc) else ""
        print(f"straightface: {str(exc).splitlines()[0]}{hint}", file=err)
        return 2

    texts: dict[Path, tuple[str, str]] = {}
    status = 0
    for path in files:
        try:
            if staged_mode:
                texts[path] = (staged_text(root, path), "utf-8")
            else:
                if args.fix and args.staged and _unstaged_changes(root, path):
                    print(f"straightface: skipping {_display(path)}: it has unstaged changes; stage or stash them first",
                          file=err)
                    status = 2
                    continue
                texts[path] = _decode(path.read_bytes())
        except (OSError, SyntaxError, UnicodeDecodeError, GitError) as exc:
            print(f"straightface: can't read {_display(path)}: {exc}", file=err)
            status = 2

    index = ProjectIndex(config, extra={str(p.resolve()): t for p, (t, _) in texts.items()} if staged_mode else None)
    findings: list[Finding] = []
    diffs: list[str] = []
    fixed = 0
    checked = 0

    for path, (text, encoding) in texts.items():
        shown = _display(path)

        def make_source(t: str, shown: str = shown, path: Path = path) -> SourceFile:
            made = SourceFile(shown, t, config, index)
            if growth is not None:
                # Not in the diff means untracked, so every line is new.
                made.growth = growth.get(path.resolve(), len(made.lines))
            return made

        src = make_source(text)
        try:
            src.tree  # noqa: B018 - parse now so a syntax error is reported once, here
        except (SyntaxError, ValueError) as exc:
            print(f"straightface: skipping {shown}: not valid Python ({exc})", file=err)
            continue
        checked += 1
        # Only judge the lines this change touched. An untracked file has no
        # diff yet, so all of it is new.
        lines = line_map.get(path.resolve()) if line_map is not None else None
        region = Region.from_lines(src, lines) if lines is not None else None

        if not (args.fix or args.dry_run):
            try:
                findings.extend(check(src, region))
            except Exception as exc:  # straightface: ignore[SF301] reported, and the run exits 2
                print(f"straightface: internal error on {shown}: {type(exc).__name__}: {exc}. Please report this.", file=err)
                status = 2
            continue
        try:
            outcome = fix(src, make_source, region)
        except UnsafeFix as exc:
            print(f"straightface: not fixing {shown}: {exc}. Please report this as a bug.", file=err)
            findings.extend(check(src, region))
            status = 2
            continue

        if args.dry_run:
            findings.extend(check(src, region))
            if outcome.text != text:
                diffs.append(_diff(shown, text, outcome.text))
        else:
            if outcome.text != text:
                path.write_bytes(outcome.text.encode(encoding))
                fixed += len(outcome.applied)
            findings.extend(outcome.remaining)

    findings.sort(key=lambda f: (f.path, f.line, f.col))
    out = report.FORMATS[args.format](findings, checked, "".join(diffs), fixed)
    sys.stdout.write(out)
    if args.fix and fixed and args.staged:
        print("straightface: fixed files are not re-staged; review and `git add` them", file=err)

    if status:
        return status
    if args.exit_zero:
        return 0
    if args.strict and findings:
        return 1
    if any(f.severity == "error" for f in findings):
        return 1
    if not args.fix and any(f.fixable for f in findings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
