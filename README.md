# straightface

Code with no tells.

straightface finds the stuff AI assistants leave behind in Python code and removes
what it safely can. That means comments that narrate the next line
(`# Loop through the items`), chat residue (`# Updated as requested`), emoji,
`# Example usage:` blocks, and the hedging that comes from models being trained
to never crash: `except Exception: return None`, guessing at
`customer_id` / `customerId`, code that checks whether pytest is running.

It's a static tool. No AI APIs, no network, no dependencies outside the
standard library. Checking a typical change takes under a second. The first
run in a big repo takes longer, because the duplicate check fingerprints every
function once (about 7 s for CPython's 2,000-file standard library, cached
after that). A full scan of 300,000 lines of the standard library takes about
20 s.

The goal is code that's cheaper to read and maintain, not code that "passes" as
human. straightface won't fake quirks or reshuffle whitespace. [docs/research.md](docs/research.md)
explains where each tell comes from and why the rules look the way they do.

## Install

Python 3.11 or newer.

```sh
pip install straightface
# or the latest from GitHub:
pip install "straightface @ git+https://github.com/jam2342/straightface@main"
```

## Use it

```sh
straightface                     # check the lines you've changed (staged, unstaged, untracked)
straightface --dry-run           # same, plus a diff of what --fix would do
straightface --fix               # apply the safe fixes in place
straightface --staged            # check the lines about to be committed, as staged
straightface --since origin/main # check the lines this branch changed
straightface src/ scripts/x.py   # check whole files
straightface --all               # the whole project
```

The git modes only judge lines you added or changed. If you fix a typo in a
five-year-old file, you hear about your typo, not about the file's history.
Add `--whole-file` to see everything in the files you touched. Untracked files
count as entirely new.

Output looks like this:

```
orders.py:31:5: SF102 narration-comment  comment repeats the line below it [fixable]
orders.py:42:12: SF303 guessing-fallback  tries several keys ('customer_id', 'customerId') for one value; pick the real one
orders.py:54:9: SF301 swallowed-exception  except Exception swallows the error, so callers can't tell failure from an empty result
```

Other formats: `--format markdown` (PR comments), `--format github` (inline
annotations in Actions), `--format json`.

**Exit codes:** `1` when there are fixable issues or errors (SF304) left,
`0` otherwise. Warnings alone don't fail unless you pass `--strict`.
`--exit-zero` always returns 0, and `2` means straightface itself hit a problem
(bad config, unreadable file, a fix it refused to apply).

## Rules

Run `straightface --list-rules` for the full list.

| Code | What it catches | Action |
|---|---|---|
| SF101 | Chat residue: `# Step 1:`, `# Updated to use X`, `# as requested`. "Now we..." / "Let's..." is flagged but kept | fix |
| SF102 | A filler verb plus words the code already says: `# Initialize the counter` over `counter = 0` | fix |
| SF103 | Emoji in comments | fix |
| SF104 | Emoji in strings (log lines, CLI output) | warn |
| SF105 | Placeholders: `# TODO: implement`, `# In a real app you would...` | warn |
| SF201 | Docstring that only restates the name: `"""Get the user by id."""` | warn |
| SF202 | Args/Returns docstring longer than the function it documents | warn |
| SF301 | Broad `except` that logs or returns None and carries on | warn |
| SF302 | `try` around code that can't raise | warn |
| SF303 | Guessing key spellings: `d.get("user_id") or d.get("userId")` | warn |
| SF304 | Special-casing tests: `if "pytest" in sys.modules`, `# hardcoded so the test passes` | error |
| SF305 | `get_user = fetch_user` aliases | warn, opt-in |
| SF306 | `try: import requests` / `except ImportError` when `requests` is a required dependency | warn |
| SF307 | Guards the code already rules out: `isinstance(x, str)` on `x: str`, `if name is None` on `name: str`, `hasattr(self, "x")` when `__init__` always sets it | warn |
| SF308 | A test that builds mocks, asserts on them, and never calls the code it's meant to test | warn |
| SF401 | Generic names: `processed_list`, `data2` anywhere; `data`, `result` in long functions | warn, opt-in |
| SF501 | A function that only forwards its arguments to another call, used once | warn, opt-in |
| SF502 | Constant used once | warn, opt-in |
| SF503 | A change that makes a file over `max-file-lines` (1,000) even longer | warn |
| SF601 | `# Example usage:` block at the end of a module | fix |
| SF602 | `if __name__ == "__main__":` that only demos the module | fix with `--strip-main` |
| SF701 | A function whose body already exists elsewhere in the repo, apart from names | warn |

Opt-in rules fire about as often on human code as on AI code, by the
[benchmark](bench/README.md). They can still be worth running as house style;
turn them on with `extend-select`.

### What it leaves alone

Comments that explain *why* (because, so that, otherwise, workaround, a ticket
or URL), linter directives (`noqa`, `type: ignore`, `pragma`, `fmt: off`),
license and authorship headers, TODOs that say something specific, comments
that document a constant or attribute, and commented-out code (that's ruff's
`ERA001`). A `__main__` block that reads `sys.argv` or calls `main()` is a
real entry point and isn't touched.

### How fixes stay safe

Every fix is checked before it's written. straightface re-parses the result and
compares its AST with the original. Removing comments must leave the AST
identical; removing an example block must remove exactly those statements and
nothing else. If either check fails, the file isn't written and you get an
error. Example blocks are only removed when nothing above them uses a name
they define. Encoding, BOM and line endings are preserved.

## Run it before every commit

With [pre-commit](https://pre-commit.com), add this to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/jam2342/straightface
    rev: v0.1.0
    hooks:
      - id: straightface         # blocks the commit on fixable issues in staged lines
      # - id: straightface-fix   # or: fix them automatically
      # - id: straightface-files # whole files, for `pre-commit run --all-files`
```

Without the framework, use the plain git hook:

```sh
cp hooks/pre-commit .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
```

It checks the staged version of each file (not your working copy) and blocks
the commit when there's something fixable. To clear it, run
`straightface --staged --fix`, then `git add` and commit again. `straightface --staged --fix`
won't touch a file that also has unstaged edits, so it can't mix them into the
commit. `git commit --no-verify` skips the hook once.

## Run it on pull requests

straightface ships as a GitHub Action. It checks the lines each PR changes, adds
inline annotations, writes a job summary, and keeps a single comment on the PR
up to date with counts by rule, findings per file and the diff `--fix` would
apply. It never pushes changes.

```yaml
name: straightface
on: pull_request
permissions:
  contents: read
  pull-requests: write
jobs:
  straightface:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: jam2342/straightface@v0.1.0
        with:
          fail-on: none      # or "fixable", or "any"
          # args: --ignore SF202
```

Inputs: `since` (defaults to the PR's base branch), `args` (extra straightface
flags), `comment` (`true`), `fail-on` (`none`), `python-version` (`3.12`).
Outputs: `findings` and `fixable` counts.

GitHub shows at most 10 inline annotations of each kind per step, so straightface
uses all three kinds: errors for SF304, warnings for anything `--fix` can fix,
notices for judgement calls. If there are still more, a note says how many were
left out, and the comment lists everything. PRs from forks get a read-only
token, so there's no comment on those; the annotations and summary still show up.

## Configure

In `pyproject.toml` (or a `.straightface.toml` without the `[tool.straightface]` header):

```toml
[tool.straightface]
exclude = ["migrations/", "vendor/", "*_generated.py"]  # dirs end with "/"
ignore = ["SF202"]                     # skip rules (prefixes work: "SF2")
extend-select = ["SF401", "SF502"]     # turn on opt-in rules
select = ["SF1"]                       # or run only these
generic-names = ["payload", "blob"]    # more names for SF401
allowed-names = ["data"]               # names SF401 should accept
strip-main = false                     # let --fix remove demo __main__ blocks
narration-threshold = 0.6              # how much of a comment the code must already say
max-file-lines = 1000                  # SF503 limit
```

`.venv/`, `node_modules/`, `build/`, `dist/`, `__pycache__/`, `*.egg-info/`
and protobuf output are always excluded. Excluded paths stay excluded even when
you pass them by name.

To silence one line, add `# straightface: ignore` (every rule) or
`# straightface: ignore[SF401,SF301]` to it.

## Limits

- Python only for now. JS/TS would need a real parser (tree-sitter) to tell
  comments from regex and template literals, so it's not a regex hack away.
- The rules are heuristics. [bench/](bench/README.md) measures each one
  against labelled human and AI code and against CPython's standard library.
  Narration comments (SF102) are the strongest signal there, at about 800x
  more common in AI code. The same data is why four rules are opt-in. The
  labelled sets are competitive-programming snippets, though, so the
  error-handling rules barely get tested; the benchmark README says what the
  numbers can't show.
- SF501/SF502 count names across the whole repo by plain word matching. That
  overcounts, so they miss some cases rather than flag code that's used elsewhere.
- SF306 reads `[project].dependencies`, Poetry's dependencies and
  `requirements.txt` at the project root. Optional extras and requirements
  with an environment marker don't count, and neither does
  `from pkg import name`, since names move between versions.
- SF307 trusts annotations it can see: builtins and classes in the same file.
  A type alias imported from elsewhere might include None, so it's skipped.
  `assert isinstance(...)` and `if not isinstance(...): raise TypeError` are
  deliberate (type narrowing, input validation), so they're left alone too.
- SF503 needs a git scope (`--staged`, `--changed`, `--since`), because "this
  change makes the file longer" means nothing for a plain path.
- SF701 only catches copies that match once locals are renamed and the
  docstring and annotations are dropped. A copy with one extra line, or a
  different constant, slips through. Functions under 4 statements or 5 lines
  don't count, and neither do test files, which repeat setup on purpose. It
  only reports new or edited functions, but checking them means fingerprinting
  the repo. The fingerprints are cached in `.straightface_cache/`, which ignores
  itself in git. On CPython's standard library (1,836 files) a full SF701 scan
  takes about 19 s cold and 13 s warm, and finds 48 copies, all real.

## Development

```sh
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/straightface straightface/   # it should pass on its own code
```

To release: bump `__version__` in `straightface/__init__.py`, tag `vX.Y.Z`, and
publish a GitHub release for the tag. [release.yml](.github/workflows/release.yml)
checks the tag matches the version, builds, and uploads to PyPI with trusted
publishing.

## License

MIT. See [LICENSE](LICENSE).
