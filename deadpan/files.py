"""Which files to scan: explicit paths, or whatever git says changed."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterable, Iterator
from pathlib import Path

from .config import Config


class GitError(RuntimeError):
    pass


def _git(*args: str, cwd: Path | None = None) -> str:
    try:
        proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise GitError("git is not installed") from exc
    if proc.returncode != 0:
        raise GitError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def repo_root(cwd: Path | None = None) -> Path:
    return Path(_git("rev-parse", "--show-toplevel", cwd=cwd).strip())


def _names(output: str, root: Path) -> list[Path]:
    return [root / line for line in output.splitlines() if line.strip()]


def staged_files(root: Path) -> list[Path]:
    return _names(_git("diff", "--cached", "--name-only", "--diff-filter=ACMR", cwd=root), root)


def changed_files(root: Path) -> list[Path]:
    """Staged, unstaged and untracked files compared with HEAD."""
    try:
        tracked = _git("diff", "--name-only", "--diff-filter=ACMR", "HEAD", cwd=root)
    except GitError:
        # No commits yet, so there's no HEAD to compare against.
        tracked = _git("diff", "--cached", "--name-only", "--diff-filter=ACMR", cwd=root)
    untracked = _git("ls-files", "--others", "--exclude-standard", cwd=root)
    return sorted(set(_names(tracked, root) + _names(untracked, root)))


def files_since(root: Path, ref: str) -> list[Path]:
    """Files changed on this branch since it forked from ref (a PR's diff)."""
    return _names(_git("diff", "--name-only", "--diff-filter=ACMR", f"{ref}...HEAD", cwd=root), root)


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
