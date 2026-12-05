"""Run tellstrip on real commits: ones labelled as AI-written, and the rest.

    python bench/commits.py --clone                 # bare clones into bench/data/ (~1.7 GB)
    python bench/commits.py                         # writes bench/COMMITS.md

A commit counts as AI-written when its message has a co-author trailer for
Claude, Copilot, Cursor or Codex, or "Generated with Claude Code", or when
aider made it (aider puts "(aider)" after the author's name). Every other
commit in the same repo, from the same months, written by a person and not a
bot, is the "unlabelled" side. Plenty of those were AI-assisted without
saying so, which is why there's a third side: commits made before Copilot's
preview (June 2021) in long-lived projects (flask, requests, rich, celery,
black). Those are as close to certainly human as public code gets, though
they come from different projects and an older style.

Each commit is checked the way the pre-commit hook and the CI action see it:
only the lines it added or changed count. The duplicate check (TS701) only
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

from tellstrip.config import Config  # noqa: E402
from tellstrip.core import RULE_NAMES, SourceFile  # noqa: E402
from tellstrip.engine import Region, check  # noqa: E402

REPOS_DIR = Path(__file__).parent / "data" / "repos"
PRE_AI_DIR = Path(__file__).parent / "data" / "pre-ai"
PRE_AI_REPOS = ["pallets/flask", "psf/requests", "Textualize/rich", "celery/celery", "psf/black"]
PRE_AI_CUTOFF = 1624924800  # 2021-06-29, GitHub Copilot's technical preview
SIDES = {"pre-ai": "Pre-AI human", "unlabelled": "Unlabelled, same repos", "ai": "AI-labelled"}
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
    side: str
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
        commits.append(Commit(repo.name, sha, "ai" if ai else "unlabelled", int(when)))
    return commits


def pick(commits: list[Commit], per_class: int, rng: random.Random) -> list[Commit]:
    ai = [c for c in commits if c.side == "ai"]
    if not ai:
        return []
    # Same era for both sides: style, tooling and the codebase itself drift.
    start = min(c.when for c in ai)
    human = [c for c in commits if c.side == "unlabelled" and c.when >= start]
    return rng.sample(ai, min(per_class, len(ai))) + rng.sample(human, min(per_class, len(human)))


def pick_pre_ai(commits: list[Commit], per_class: int, rng: random.Random) -> list[Commit]:
    old = [Commit(c.repo, c.sha, "pre-ai", c.when) for c in commits
           if c.side == "unlabelled" and c.when < PRE_AI_CUTOFF]
    return rng.sample(old, min(per_class, len(old)))


@dataclass
class Result:
    side: str
    repo: str
    added: int = 0
    files: int = 0
    hits: Counter = field(default_factory=Counter)


def scan_commit(args: tuple[Path, Commit]) -> Result | None:
    repo, commit = args
    result = Result(commit.side, commit.repo)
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


def clone(target: Path, repos: list[str]) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name in repos:
        dest = target / name.replace("/", "_")
        if dest.exists():
            print(f"have {name}", file=sys.stderr)
            continue
        print(f"cloning {name}", file=sys.stderr)
        subprocess.run(["git", "clone", "-q", "--bare", f"https://github.com/{name}.git", str(dest)], check=True)


def report(results: list[Result], args: argparse.Namespace) -> str:
    sides = {k: [r for r in results if r.side == k] for k in SIDES}
    lines = {k: sum(r.added for r in v) for k, v in sides.items()}
    totals = {k: sum((r.hits for r in v), Counter()) for k, v in sides.items()}

    def rate(side: str, code: str | None = None) -> float:
        count = totals[side][code] if code else sum(totals[side].values())
        return 1000 * count / lines[side] if lines[side] else 0.0

    def share(side: str, code: str | None = None) -> float:
        group = sides[side]
        hit = [r for r in group if (r.hits[code] if code else sum(r.hits.values()))]
        return len(hit) / len(group) if group else 0.0

    def lift(ai: float, base: float) -> str:
        if ai == 0 and base == 0:
            return "-"
        return "only AI" if base == 0 else f"{ai / base:.1f}x"

    out = ["# tellstrip on real commits", "",
           f"Generated by `bench/commits.py --per-class {args.per_class} --seed {args.seed}`. "
           "Only lines each commit added or changed are checked. Rates are findings per 1,000 added "
           "Python lines. Lift compares the AI-labelled rate with each baseline. The docstring in "
           "commits.py explains how commits are labelled.", "",
           "| Repo | " + " | ".join(SIDES.values()) + " |", "|---|---:|---:|---:|"]
    for repo in sorted({r.repo for r in results}):
        out.append(f"| {repo} | " + " | ".join(str(sum(r.side == k for r in results if r.repo == repo))
                                              for k in SIDES) + " |")
    out += ["", "Added Python lines: " + ", ".join(f"{lines[k]:,} {v.lower()}" for k, v in SIDES.items()) + ".", "",
            "| Rule | Pre-AI / kloc | Unlabelled / kloc | AI / kloc | Lift vs pre-AI | Lift vs unlabelled "
            "| Commits hit (pre-AI / unlabelled / AI) |",
            "|---|---:|---:|---:|---:|---:|---:|"]
    for code, name in [*RULE_NAMES.items(), (None, "any rule")]:
        if code and not any(totals[k][code] for k in SIDES):
            continue
        p, u, a = rate("pre-ai", code), rate("unlabelled", code), rate("ai", code)
        label = f"{code} {name}" if code else f"**{name}**"
        out.append(f"| {label} | {p:.2f} | {u:.2f} | {a:.2f} | {lift(a, p)} | {lift(a, u)} | "
                   f"{share('pre-ai', code):.0%} / {share('unlabelled', code):.0%} / {share('ai', code):.0%} |")
    out.append("")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--clone", action="store_true", help="bare-clone the repos first")
    parser.add_argument("--repos-dir", type=Path, default=REPOS_DIR)
    parser.add_argument("--pre-ai-dir", type=Path, default=PRE_AI_DIR)
    parser.add_argument("--per-class", type=int, default=150, help="commits per side per repo")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "COMMITS.md")
    args = parser.parse_args()
    if args.clone:
        clone(args.repos_dir, REPOS)
        clone(args.pre_ai_dir, PRE_AI_REPOS)
    rng = random.Random(args.seed)
    jobs = []
    for repo in sorted(p for p in args.repos_dir.iterdir() if p.is_dir()):
        chosen = pick(label_commits(repo), args.per_class, rng)
        print(f"{repo.name}: {sum(c.side == 'ai' for c in chosen)} AI, "
              f"{sum(c.side == 'unlabelled' for c in chosen)} unlabelled", file=sys.stderr)
        jobs += [(repo, c) for c in chosen]
    if args.pre_ai_dir.is_dir():
        for repo in sorted(p for p in args.pre_ai_dir.iterdir() if p.is_dir()):
            # Twice the sample, so the baseline has about as many lines as each other side.
            chosen = pick_pre_ai(label_commits(repo), 2 * args.per_class, rng)
            print(f"{repo.name}: {len(chosen)} pre-AI", file=sys.stderr)
            jobs += [(repo, c) for c in chosen]
    with ProcessPoolExecutor(args.workers) as pool:
        results = [r for r in pool.map(scan_commit, jobs, chunksize=4) if r is not None and r.files]
    args.out.write_text(report(results, args), encoding="utf-8")
    print(f"wrote {args.out} from {len(results)} commits", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
