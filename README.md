# deadpan

Code with no tells.

deadpan finds the stuff AI assistants leave behind in Python code and removes
what it safely can. That means comments that narrate the next line
(`# Loop through the items`), chat residue (`# Updated as requested`), emoji,
`# Example usage:` blocks, and the hedging that comes from models being trained
to never crash: `except Exception: return None`, guessing at
`customer_id` / `customerId`, code that checks whether pytest is running.

It's a static tool. No AI APIs, no network, no dependencies outside the
standard library. A typical pull request takes well under a second; 167,000
lines of CPython's standard library take about seven.

The goal is code that's cheaper to read and maintain, not code that "passes" as
human. deadpan won't fake quirks or reshuffle whitespace. [docs/research.md](docs/research.md)
explains where each tell comes from and why the rules look the way they do.

## Install

Python 3.11 or newer.

```sh
pip install "deadpan @ git+https://github.com/jam2342/deadpan@main"
# or, from a clone:
pip install .
```

## Use it

```sh
deadpan                     # check files you've changed (staged, unstaged, untracked)
deadpan --dry-run           # same, plus a diff of what --fix would do
deadpan --fix               # apply the safe fixes in place
deadpan src/ scripts/x.py   # check specific paths
deadpan --staged            # check what's about to be committed, as staged
deadpan --since origin/main # check everything this branch changed
deadpan --all               # the whole project
```

Output looks like this:

```
orders.py:31:5: DP102 narration-comment  comment repeats the line below it [fixable]
orders.py:42:12: DP303 guessing-fallback  tries several keys ('customer_id', 'customerId') for one value; pick the real one
orders.py:54:9: DP301 swallowed-exception  except Exception swallows the error, so callers can't tell failure from an empty result
```

Other formats: `--format markdown` (PR comments), `--format github` (inline
annotations in Actions), `--format json`.

**Exit codes:** `1` when there are fixable issues or errors (DP304) left,
`0` otherwise. Warnings alone don't fail unless you pass `--strict`.
`--exit-zero` always returns 0, and `2` means deadpan itself hit a problem
(bad config, unreadable file, a fix it refused to apply).

## Rules

Run `deadpan --list-rules` for the full list.

| Code | What it catches | Action |
|---|---|---|
| DP101 | Chat residue: `# Step 1:`, `# Updated to use X`, `# as requested`. "Now we..." / "Let's..." is flagged but kept | fix |
| DP102 | A filler verb plus words the code already says: `# Initialize the counter` over `counter = 0` | fix |
| DP103 | Emoji in comments | fix |
| DP104 | Emoji in strings (log lines, CLI output) | warn |
| DP105 | Placeholders: `# TODO: implement`, `# In a real app you would...` | warn |
| DP201 | Docstring that only restates the name: `"""Get the user by id."""` | warn |
| DP202 | Args/Returns docstring longer than the function it documents | warn |
| DP301 | Broad `except` that logs or returns None and carries on | warn |
| DP302 | `try` around code that can't raise | warn |
| DP303 | Guessing key spellings: `d.get("user_id") or d.get("userId")` | warn |
| DP304 | Special-casing tests: `if "pytest" in sys.modules`, `# hardcoded so the test passes` | error |
| DP305 | `get_user = fetch_user` aliases | warn, opt-in |
| DP401 | Generic names: `processed_list`, `data2` anywhere; `data`, `result` in long functions | warn |
| DP501 | A function that only forwards its arguments to another call, used once | warn |
| DP502 | Constant used once | warn, opt-in |
| DP601 | `# Example usage:` block at the end of a module | fix |
| DP602 | `if __name__ == "__main__":` that only demos the module | fix with `--strip-main` |

### What it leaves alone

Comments that explain *why* (because, so that, otherwise, workaround, a ticket
or URL), linter directives (`noqa`, `type: ignore`, `pragma`, `fmt: off`),
license and authorship headers, TODOs that say something specific, comments
that document a constant or attribute, and commented-out code (that's ruff's
`ERA001`). A `__main__` block that reads `sys.argv` or calls `main()` is a
real entry point and isn't touched.

### How fixes stay safe

Every fix is checked before it's written. deadpan re-parses the result and
compares its AST with the original. Removing comments must leave the AST
identical; removing an example block must remove exactly those statements and
nothing else. If either check fails, the file isn't written and you get an
error. Example blocks are only removed when nothing above them uses a name
they define. Encoding, BOM and line endings are preserved.

## Run it before every commit

With [pre-commit](https://pre-commit.com), add this to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/jam2342/deadpan
    rev: main  # pin a tag or commit in real use
    hooks:
      - id: deadpan       # blocks the commit on fixable issues
      # - id: deadpan-fix # or: fix them automatically
```

Without the framework, use the plain git hook:

```sh
cp hooks/pre-commit .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
```

It checks the staged version of each file (not your working copy) and blocks
the commit when there's something fixable. To clear it, run
`deadpan --staged --fix`, then `git add` and commit again. `deadpan --staged --fix`
won't touch a file that also has unstaged edits, so it can't mix them into the
commit. `git commit --no-verify` skips the hook once.

## Run it on pull requests

[.github/workflows/code-cleanup.yml](.github/workflows/code-cleanup.yml) runs
deadpan on the Python files each PR changes. It adds inline annotations,
writes a job summary, and keeps a single comment on the PR up to date, with
counts by rule, findings per file and the diff `--fix` would apply. It never
pushes changes.

To use it in another repo, copy the workflow and swap `pip install .` for the
`git+https` install line above. PRs from forks get a read-only token, so
there's no comment on those, but the annotations and summary still show up.

## Configure

In `pyproject.toml` (or a `.deadpan.toml` without the `[tool.deadpan]` header):

```toml
[tool.deadpan]
exclude = ["migrations/", "vendor/", "*_generated.py"]  # dirs end with "/"
ignore = ["DP401"]                     # skip rules (prefixes work: "DP4")
extend-select = ["DP305", "DP502"]     # turn on opt-in rules
select = ["DP1"]                       # or run only these
generic-names = ["payload", "blob"]    # more names for DP401
allowed-names = ["data"]               # names DP401 should accept
strip-main = false                     # let --fix remove demo __main__ blocks
narration-threshold = 0.6              # how much of a comment the code must already say
```

`.venv/`, `node_modules/`, `build/`, `dist/`, `__pycache__/`, `*.egg-info/`
and protobuf output are always excluded. Excluded paths stay excluded even when
you pass them by name.

To silence one line, add `# deadpan: ignore` (every rule) or
`# deadpan: ignore[DP401,DP301]` to it.

## Limits

- Python only for now. JS/TS would need a real parser (tree-sitter) to tell
  comments from regex and template literals, so it's not a regex hack away.
- The comment rules are heuristics, tuned against 232 files of CPython's
  standard library as a stand-in for careful human code. `--fix` would delete
  100 comments there. A sample of them read like `# return the converted value`
  above `return value`, plus a few borderline section labels. Rationale,
  headers and attribute docs came through untouched. The warnings are
  judgement calls, which is why they're warnings.
- DP501/DP502 count names across the whole repo by plain word matching. That
  overcounts, so they miss some cases rather than flag code that's used elsewhere.
- deadpan can't see duplicated logic across files, which is the most expensive
  AI habit. That's the next big rule.

## Development

```sh
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/deadpan deadpan/   # it should pass on its own code
```

## License

MIT. See [LICENSE](LICENSE).
