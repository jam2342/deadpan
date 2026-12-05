"""Settings from [tool.tellstrip] in pyproject.toml, or a standalone .tellstrip.toml."""

from __future__ import annotations

import fnmatch
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_EXCLUDE = [
    ".git/", ".hg/", ".venv/", "venv/", "env/", ".tox/", ".nox/", "node_modules/",
    "build/", "dist/", "__pycache__/", "site-packages/", ".eggs/", "*.egg-info/",
    "*_pb2.py", "*_pb2_grpc.py",
]


# Rules that fire about as often on human code as on AI code, by the numbers
# in bench/RESULTS.md and bench/COMMITS.md. They're still useful as a team's house style; they just
# don't single out AI output, so they don't run unless asked for.
OPT_IN = frozenset({"TS104", "TS305", "TS401", "TS501", "TS502", "TS503"})


@dataclass
class Config:
    exclude: list[str] = field(default_factory=list)
    select: set[str] = field(default_factory=set)  # empty means the default set
    extend_select: set[str] = field(default_factory=set)
    ignore: set[str] = field(default_factory=set)
    generic_names: set[str] = field(default_factory=set)  # added to the built-in list
    allowed_names: set[str] = field(default_factory=set)  # removed from it
    strip_main: bool = False
    narration_threshold: float = 0.6
    max_file_lines: int = 1000
    root: Path = field(default_factory=Path.cwd)

    def wants(self, code: str) -> bool:
        if any(code.startswith(prefix) for prefix in self.ignore):
            return False
        if any(code.startswith(prefix) for prefix in self.extend_select):
            return True
        if self.select:
            return any(code.startswith(prefix) for prefix in self.select)
        return code not in OPT_IN

    def is_excluded(self, path: Path, is_dir: bool = False) -> bool:
        try:
            rel = path.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            rel = path.as_posix()
        parts = rel.split("/")
        dirs = parts if is_dir else parts[:-1]
        for pattern in DEFAULT_EXCLUDE + self.exclude:
            if pattern.endswith("/"):
                # Directory pattern: match any directory along the path.
                name = pattern.rstrip("/")
                if any(fnmatch.fnmatch(p, name) for p in dirs) or (rel + "/").startswith(pattern):
                    return True
            elif not is_dir and (fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(parts[-1], pattern)):
                return True
        return False


def _codes(value) -> set[str]:
    if isinstance(value, str):
        value = value.split(",")
    return {v.strip().upper() for v in value or [] if v.strip()}


def find_config(start: Path) -> Path | None:
    for directory in [start, *start.parents]:
        dotfile = directory / ".tellstrip.toml"
        if dotfile.is_file():
            return dotfile
        pyproject = directory / "pyproject.toml"
        if pyproject.is_file():
            with pyproject.open("rb") as fh:
                if "tellstrip" in tomllib.load(fh).get("tool", {}):
                    return pyproject
        if (directory / ".git").exists():
            break
    return None


def load_config(path: Path | None = None, start: Path | None = None) -> Config:
    start = (start or Path.cwd()).resolve()
    path = path or find_config(start)
    if path is None:
        return Config(root=start)
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    if path.name == "pyproject.toml":
        raw = raw.get("tool", {}).get("tellstrip", {})
    known = {"exclude", "select", "extend-select", "ignore", "generic-names", "allowed-names",
             "strip-main", "narration-threshold", "max-file-lines"}
    unknown = set(raw) - known
    if unknown:
        raise ValueError(f"{path}: unknown tellstrip setting(s): {', '.join(sorted(unknown))}")
    return Config(
        exclude=list(raw.get("exclude", [])),
        select=_codes(raw.get("select")),
        extend_select=_codes(raw.get("extend-select")),
        ignore=_codes(raw.get("ignore")),
        generic_names=set(raw.get("generic-names", [])),
        allowed_names=set(raw.get("allowed-names", [])),
        strip_main=bool(raw.get("strip-main", False)),
        narration_threshold=float(raw.get("narration-threshold", 0.6)),
        max_file_lines=int(raw.get("max-file-lines", 1000)),
        root=path.parent.resolve(),
    )
