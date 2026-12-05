"""Repo-wide facts that no single file can answer.

Word counts: "is this helper used once?" can't be judged from one file,
since another module might import it. Counting words across every Python file
overcounts (comments and strings match too), and that's the safe direction:
we'd rather miss a single-use helper than flag one that's used elsewhere.

Function fingerprints: "does this function already exist somewhere?"

Both are built lazily, the first time a rule asks.
"""

from __future__ import annotations

import ast
import json
import os
import re
from collections import Counter, defaultdict
from functools import cached_property
from pathlib import Path

from . import __version__
from .clones import MIN_LINES, MIN_STATEMENTS, Fingerprint, file_fingerprints, is_test_file
from .config import Config
from .files import walk_python_files

WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class ProjectIndex:
    def __init__(self, config: Config, extra: dict[str, str] | None = None):
        self.config = config
        # Content to use instead of what's on disk (e.g. the staged version).
        self.extra = extra or {}

    @cached_property
    def texts(self) -> dict[str, str]:
        """Absolute path -> source, for every Python file in the project."""
        texts: dict[str, str] = {}
        for path in walk_python_files([self.config.root], self.config):
            key = str(path.resolve())
            if key in self.extra:
                continue
            try:
                texts[key] = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        texts.update(self.extra)
        return texts

    @cached_property
    def counts(self) -> Counter[str]:
        counts: Counter[str] = Counter()
        for text in self.texts.values():
            counts.update(WORD_RE.findall(text))
        return counts

    @cached_property
    def fingerprints(self) -> dict[str, list[Fingerprint]]:
        """Fingerprint digest -> every function in the project with that body."""
        root = str(self.config.root)
        cache = _FingerprintCache(self.config.root)
        found: dict[str, list[Fingerprint]] = defaultdict(list)
        paths = {str(p.resolve()): p for p in walk_python_files([self.config.root], self.config)}
        for key in set(paths) | set(self.extra):
            if is_test_file(key, root):
                continue
            if key in self.extra:
                fps = _fingerprint_text(self.extra[key], key)
            else:
                fps = cache.get(key, paths[key])
                if fps is None:
                    try:
                        text = paths[key].read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    fps = _fingerprint_text(text, key)
                    cache.put(key, paths[key], fps)
            for fp in fps:
                found[fp.digest].append(fp)
        cache.save()
        return found

    def occurrences(self, name: str) -> int:
        return self.counts[name]


def file_occurrences(text: str, name: str) -> int:
    return len(re.findall(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", text))


def _fingerprint_text(text: str, key: str) -> list[Fingerprint]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    return file_fingerprints(tree, key)


class _FingerprintCache:
    """Fingerprints per file, reused while the file's mtime and size are unchanged.

    Lives in <root>/.straightface_cache/, which ignores itself in git the way
    .pytest_cache does. Any problem reading or writing it just means a slower run.
    """

    FORMAT = f"{__version__}/{MIN_STATEMENTS}/{MIN_LINES}/1"

    def __init__(self, root: Path):
        self.dir = root / ".straightface_cache"
        self.file = self.dir / "fingerprints.json"
        self.entries: dict[str, list] = {}
        self.dirty = False
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            if data.get("format") == self.FORMAT:
                self.entries = data["files"]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    @staticmethod
    def _stamp(path: Path) -> list[int] | None:
        try:
            st = path.stat()
        except OSError:
            return None
        return [st.st_mtime_ns, st.st_size]

    def get(self, key: str, path: Path) -> list[Fingerprint] | None:
        entry = self.entries.get(key)
        if entry is None or entry[0] != self._stamp(path):
            return None
        return [Fingerprint(d, n, line, key) for d, n, line in entry[1]]

    def put(self, key: str, path: Path, fps: list[Fingerprint]) -> None:
        self.entries[key] = [self._stamp(path), [[fp.digest, fp.name, fp.line] for fp in fps]]
        self.dirty = True

    def save(self) -> None:
        if not self.dirty:
            return
        try:
            self.dir.mkdir(exist_ok=True)
            (self.dir / ".gitignore").write_text("*\n", encoding="utf-8")
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps({"format": self.FORMAT, "files": self.entries}), encoding="utf-8")
            os.replace(tmp, self.file)
        except OSError:
            pass

