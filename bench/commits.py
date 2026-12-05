"""Run straightface on real commits: ones labelled as AI-written, and the rest.

    python bench/commits.py --clone                 # bare clones into bench/data/repos (~1.5 GB)
    python bench/commits.py                         # writes bench/COMMITS.md

A commit counts as AI-written when its message has a co-author trailer for
Claude, Copilot, Cursor or Codex, or "Generated with Claude Code", or when
aider made it (aider puts "(aider)" after the author's name). Every other
commit in the same repo, from the same months, written by a person and not a
bot, is the human side. Some of those were surely AI-assisted without saying
so, so the human side is "not labelled", and real differences are larger than
what this measures.

Each commit is checked the way the pre-commit hook and the CI action see it:
only the lines it added or changed count. The duplicate check (SF701) only
sees the file itself here, not the whole repo.
"""

from __future__ import annotations

import argparse
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from straightface.config import Config  # noqa: E402
from straightface.core import RULE_NAMES, SourceFile  # noqa: E402
from straightface.engine import Region, check  # noqa: E402

REPOS_DIR = Path(__file__).parent / "data" / "repos"
REPOS = [
    "Aider-AI/aider", "anthropics/claude-agent-sdk-python", "browser-use/browser-use",
    "modelcontextprotocol/python-sdk", "music-assistant/server", "openai/openai-agents-python",
    "pydantic/pydantic-ai", "simonw/llm", "whitecircle/halo",
]
AI_TRAILER = re.compile(r"^co-authored-by:.*\b(claude|copilot|cursor|codex)\b|generated with \[?claude code",
                        re.I | re.M)
BOT = re.compile(r"\[bot\]|\bbot\b|dependabot|renovate|github-actions|pre-commit-ci", re.I)
HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")
SEP = "\x1e"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "core.quotePath=false", *args],
                          capture_output=True, text=True, errors="replace", check=True).stdout


@dataclass
class Commit:
    repo: str
    sha: str
    ai: bool
    when: int


def label_commits(repo: Path) -> list[Commit]:
    out = git(repo, "log", "--all", "--no-merges", f"--format=%H%x1f%an%x1f%ct%x1f%B{SEP}")
    commits = []
    for record in out.split(SEP):
        if not record.strip():
            continue
        sha, author, when, body = record.strip("\n").split("\x1f", 3)
        if BOT.search(author):
            continue
        ai = "(aider)" in author or bool(AI_TRAILER.search(body))
        commits.append(Commit(repo.name, sha, ai, int(when)))
    return commits


def pick(commits: list[Commit], per_class: int, rng: random.Random) -> list[Commit]:
    ai = [c for c in commits if c.ai]
    if not ai:
        return []
    # Same era for both sides: style, tooling and the codebase itself drift.
    start = min(c.when for c in ai)
    human = [c for c in commits if not c.ai and c.when >= start]
    return rng.sample(ai, min(per_class, len(ai))) + rng.sample(human, min(per_class, len(human)))


@dataclass
class Result:
    ai: bool
    repo: str
    added: int = 0
    files: int = 0
    hits: Counter = field(default_factory=Counter)


def scan_commit(args: tuple[Path, Commit]) -> Result | None:
    repo, commit = args
    result = Result(commit.ai, commit.repo)
    try:
        parent = git(repo, "rev-parse", f"{commit.sha}^").strip()
    except subprocess.CalledProcessError:
        return None  # root commit
    numstat = git(repo, "diff", "--numstat", "--no-renames", "--diff-filter=AM", parent, commit.sha, "--", "*.py")
    growth: dict[str, int] = {}
    for row in numstat.splitlines():
        added, deleted, path = row.split("\t", 2)
        if added != "-":
            growth[path] = int(added) - int(deleted)
            result.added += int(added)
    if not growth or result.added > 3000:
        return None  # no Python, or a vendoring/codegen dump
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        for name in ("pyproject.toml", "requirements.txt"):
            try:
                (root / name).write_text(git(repo, "show", f"{commit.sha}:{name}"))
            except subprocess.CalledProcessError:
                pass
        config = Config(root=root)
        for path, grew in growth.items():
            if config.is_excluded(root / path):
                continue
            diff = git(repo, "diff", "-U0", "--no-color", parent, commit.sha, "--", path)
            lines: set[int] = set()
            for row in diff.splitlines():
                if m := HUNK.match(row):
                    start, count = int(m.group(1)), int(m.group(2) or 1)
                    lines.update(range(start, start + count))
            text = git(repo, "show", f"{commit.sha}:{path}")
            src = SourceFile(str(root / path), text, config)
            src.growth = grew
            try:
                src.tree  # noqa: B018
                found = check(src, Region.from_lines(src, lines))
            except (SyntaxError, ValueError, RecursionError):
                continue
            result.files += 1
            result.hits.update(f.code for f in found)
    return result


def clone(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name in REPOS:
        dest = target / name.replace("/", "_")
        if dest.exists():
            print(f"have {name}", file=sys.stderr)
            continue
        print(f"cloning {name}", file=sys.stderr)
        subprocess.run(["git", "clone", "-q", "--bare", f"https://github.com/{name}.git", str(dest)], check=True)


def report(results: list[Result], args: argparse.Namespace) -> str:
    sides = {True: [r for r in results if r.ai], False: [r for r in results if not r.ai]}
    lines = {k: sum(r.added for r in v) for k, v in sides.items()}
    totals = {k: sum((r.hits for r in v), Counter()) for k, v in sides.items()}

    def rate(ai: bool, code: str) -> float:
        return 1000 * totals[ai][code] / lines[ai] if lines[ai] else 0.0

    def share(ai: bool, code: str | None = None) -> float:
        group = sides[ai]
        hit = [r for r in group if (r.hits[code] if code else sum(r.hits.values()))]
        return len(hit) / len(group) if group else 0.0

    out = ["# straightface on real commits", "",
           f"Generated by `bench/commits.py --per-class {args.per_class} --seed {args.seed}`. "
           "Only lines each commit added or changed are checked. Rates are findings per 1,000 added "
           "Python lines; lift = AI rate / human rate. See the docstring in commits.py for how commits "
           "are labelled.", "",
           "| Repo | AI commits | Human commits |", "|---|---:|---:|"]
    for repo in sorted({r.repo for r in results}):
        out.append(f"| {repo} | {sum(r.ai for r in results if r.repo == repo)} | "
                   f"{sum(not r.ai for r in results if r.repo == repo)} |")
    out += ["", f"Added Python lines: {lines[True]:,} AI, {lines[False]:,} human.", "",
            "| Rule | Human / kloc | AI / kloc | Lift | Human commits hit | AI commits hit |",
            "|---|---:|---:|---:|---:|---:|"]
    for code, name in RULE_NAMES.items():
        h, a = rate(False, code), rate(True, code)
        if not (totals[True][code] or totals[False][code]):
            continue
        lift = "only AI" if h == 0 else f"{a / h:.1f}x"
        out.append(f"| {code} {name} | {h:.2f} | {a:.2f} | {lift} | {share(False, code):.1%} | {share(True, code):.1%} |")
    h, a = sum(totals[False].values()), sum(totals[True].values())
    out.append(f"| any rule | {1000 * h / max(lines[False], 1):.2f} | {1000 * a / max(lines[True], 1):.2f} | "
               f"{(a / lines[True]) / (h / lines[False]) if h and lines[True] else 0:.1f}x | "
               f"{share(False):.1%} | {share(True):.1%} |")
    out.append("")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--clone", action="store_true", help="bare-clone the repos first")
    parser.add_argument("--repos-dir", type=Path, default=REPOS_DIR)
    parser.add_argument("--per-class", type=int, default=150, help="commits per side per repo")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "COMMITS.md")
    args = parser.parse_args()
    if args.clone:
        clone(args.repos_dir)
    rng = random.Random(args.seed)
    jobs = []
    for repo in sorted(p for p in args.repos_dir.iterdir() if p.is_dir()):
        chosen = pick(label_commits(repo), args.per_class, rng)
        print(f"{repo.name}: {sum(c.ai for c in chosen)} AI, {sum(not c.ai for c in chosen)} human",
              file=sys.stderr)
        jobs += [(repo, c) for c in chosen]
    with ProcessPoolExecutor(args.workers) as pool:
        results = [r for r in pool.map(scan_commit, jobs, chunksize=4) if r is not None and r.files]
    args.out.write_text(report(results, args), encoding="utf-8")
    print(f"wrote {args.out} from {len(results)} commits", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
