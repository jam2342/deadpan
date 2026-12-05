"""Which files to scan: explicit paths, or whatever git says changed."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable, Iterator
from pathlib import Path

from .config import Config


class GitError(RuntimeError):
    pass


def _git(*args: str, cwd: Path | None = None) -> str:
    try:
        # quotePath=false: otherwise git prints non-ASCII paths as "\303\251.py".
        proc = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=cwd,
                              capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise GitError("git is not installed") from exc
    if proc.returncode != 0:
        raise GitError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def repo_root(cwd: Path | None = None) -> Path:
    return Path(_git("rev-parse", "--show-toplevel", cwd=cwd).strip())


def _names(output: str, root: Path) -> list[Path]:
    return [root / line for line in output.splitlines() if line.strip()]


def _diff_args(root: Path, mode: str, ref: str | None = None) -> list[str]:
    """git diff arguments selecting what a scope compares."""
    if mode == "staged":
        return ["--cached"]
    if mode == "since":
        return [f"{ref}...HEAD"]
    try:
        _git("rev-parse", "--verify", "-q", "HEAD", cwd=root)
    except GitError:
        return ["--cached"]  # no commits yet, so nothing to compare the worktree with
    return ["HEAD"]


def scoped_files(root: Path, mode: str, ref: str | None = None) -> list[Path]:
    """Files a scope covers: staged, changed (incl. untracked), or since a ref."""
    names = _names(_git("diff", "--name-only", "--diff-filter=ACMR", *_diff_args(root, mode, ref), cwd=root), root)
    if mode == "changed":
        names += _names(_git("ls-files", "--others", "--exclude-standard", cwd=root), root)
    return sorted(set(names))


_HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")


def changed_lines(root: Path, mode: str, ref: str | None = None) -> dict[Path, set[int]]:
    """Added or modified line numbers per file, in the new version of each file.

    Files missing from the result (untracked ones) count as entirely new.
    """
    out = _git("diff", "-U0", "--no-color", "--no-ext-diff", "--diff-filter=ACMR",
               *_diff_args(root, mode, ref), cwd=root)
    lines: dict[Path, set[int]] = {}
    current: set[int] | None = None
    for row in out.splitlines():
        if row.startswith("+++ "):
            target = row[4:].rstrip("\t")  # git adds a tab after paths with spaces
            current = None
            if target.startswith("b/"):
                current = lines.setdefault((root / target[2:]).resolve(), set())
        elif current is not None and (m := _HUNK.match(row)):
            start, count = int(m.group(1)), int(m.group(2) or 1)
            current.update(range(start, start + count))
    return lines


def line_growth(root: Path, mode: str, ref: str | None = None) -> dict[Path, int]:
    """Lines added minus lines removed, per file. Untracked files aren't listed;
    all of their lines are new."""
    out = _git("diff", "--numstat", "-z", "--no-color", "--no-ext-diff", "--diff-filter=ACMR",
               *_diff_args(root, mode, ref), cwd=root)
    growth: dict[Path, int] = {}
    fields = out.split("\0")
    i = 0
    while i < len(fields) - 1:
        added, deleted, path = fields[i].split("\t", 2)
        i += 1
        if not path:  # a rename: old and new path follow as their own fields
            path = fields[i + 1]
            i += 2
        if added != "-":  # "-" marks a binary file
            growth[(root / path).resolve()] = int(added) - int(deleted)
    return growth


def staged_text(root: Path, path: Path) -> str:
    rel = path.resolve().relative_to(root.resolve()).as_posix()
    return _git("show", f":{rel}", cwd=root)


def walk_python_files(paths: Iterable[Path], config: Config) -> Iterator[Path]:
    for path in paths:
        if path.is_dir():
            for dirpath, dirnames, filenames in os.walk(path):
                here = Path(dirpath)
                dirnames[:] = sorted(d for d in dirnames if not config.is_excluded(here / d, is_dir=True))
                for name in sorted(filenames):
                    candidate = here / name
                    if name.endswith((".py", ".pyi")) and not config.is_excluded(candidate):
                        yield candidate
        elif path.suffix in (".py", ".pyi") and path.is_file() and not config.is_excluded(path):
            yield path
