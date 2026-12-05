"""A rough, repo-wide count of identifier occurrences.

Rules like "this helper is only used once" can't be judged from one file,
since another module might import it. Counting words across every Python file
overcounts (comments and strings match too), and that's the safe direction:
we'd rather miss a single-use helper than flag one that's used elsewhere.
"""

from __future__ import annotations

import re
from collections import Counter
from functools import cached_property

from .config import Config
from .files import walk_python_files

WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class ProjectIndex:
    def __init__(self, config: Config, extra: dict[str, str] | None = None):
        self.config = config
        # Content to use instead of what's on disk (e.g. the staged version).
        self.extra = extra or {}

    @cached_property
    def counts(self) -> Counter[str]:
        counts: Counter[str] = Counter()
        seen = set()
        for path in walk_python_files([self.config.root], self.config):
            key = str(path.resolve())
            seen.add(key)
            text = self.extra.get(key)
            if text is None:
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
            counts.update(WORD_RE.findall(text))
        for key, text in self.extra.items():
            if key not in seen:
                counts.update(WORD_RE.findall(text))
        return counts

    def occurrences(self, name: str) -> int:
        return self.counts[name]


def file_occurrences(text: str, name: str) -> int:
    return len(re.findall(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", text))

