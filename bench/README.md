# Benchmark

How well does each rule single out AI-written code? This folder measures it.

```sh
python bench/fetch.py                              # ~45 MB into bench/data/ (git-ignored)
uv run --with pyarrow python bench/run.py          # writes bench/RESULTS.md, ~15 s
python bench/commits.py --clone                    # ~1.7 GB of clones, writes bench/COMMITS.md, ~15 min
```

There are two benchmarks. `run.py` uses labelled datasets of raw model output.
`commits.py` uses real commits from open-source repos, which is closer to what
tellstrip actually sees. They disagree a lot, and the second one is the one to
trust; see [Real commits](#real-commits) below.

For each rule, `run.py` counts findings per 1,000 lines of human code and of
AI code. **Lift** is the ratio between the two. A useful rule has high lift
*and* a low human rate. Read the numbers with the caveats below, because no
corpus here looks exactly like the code tellstrip is meant for.

## The corpora

**AIGCodeSet** ([paper](https://arxiv.org/abs/2412.16594),
[data](https://huggingface.co/datasets/basakdemirok/AIGCodeSet), CDLA-Permissive-2.0).
About 4,800 human Python submissions from CodeNet and 2,800 solutions to the
same problems from CodeLlama 34B, Codestral 22B and Gemini 1.5 Flash. Both
sides are raw, comments included, so it's the fair test for every rule.

**SemEval-2026 Task 13, subtask A, validation split**
([data](https://huggingface.co/datasets/DaniilOr/SemEval-2026-Task13), Apache-2.0).
About 91,000 Python samples from many generators. Two catches:

- The human samples were normalized. 55% of them are line-for-line identical
  to `ast.unparse` output (16% of AI samples are), and only 2% contain a
  comment, against 50% of AI samples. An AST round trip drops comments, so
  comment rules look perfect here for the wrong reason. The report marks them
  `n/a`.
- 56% of the AI samples aren't valid Python (truncated completions). tellstrip
  skips those, so only about 2,200 of the 5,000 sampled AI files count.

**CPython's standard library** (whatever Python runs the script). About
300,000 lines of carefully reviewed, mostly pre-LLM human code. There's no AI
side, so it isn't used for lift. It's the false-positive check: what tellstrip
would flag in code nobody would call slop.

## What the corpora can't tell you

- **Both labelled sets are competitive programming.** Short scripts, stdin
  parsing, no application structure, no error handling. Rules about `try` and
  `except` (TS301, TS302), key-guessing (TS303) and test special-casing (TS304)
  almost never get a chance to fire, so no lift here doesn't mean no signal.
- **They're one-shot generations, not chat edits.** "Updated as requested" or
  "Step 1:" comments come from back-and-forth editing sessions, so TS101 can't
  be measured here at all.
- **The generators are 2024-era models**, several of them base models (phi-2,
  StarCoder). Today's assistants write differently, and in agent mode they add
  the hedging that TS3xx targets.

That's what the real-commit benchmark is for.

## Real commits

`commits.py` takes commits from nine Python projects whose history marks
AI-written work: aider (which commits as "Name (aider)"), pydantic-ai,
browser-use, openai-agents-python, Anthropic's agent SDK, the MCP Python SDK,
music-assistant, simonw/llm and halo. A commit is AI-labelled when it has a
Claude, Copilot, Cursor or Codex co-author trailer, "Generated with Claude
Code", or aider's author tag. It's compared with two baselines:

- **Unlabelled commits from the same repos and months.** Same codebase, same
  style. But reading the hits makes it obvious that many of these were
  AI-assisted too; most people don't add the trailer. So this baseline
  understates the gap.
- **Pre-AI human commits:** flask, requests, rich, celery and black before
  Copilot's preview in June 2021. Certainly human, but different projects and
  an older style.

Only the lines each commit added or changed are checked, the same as the
pre-commit hook and the CI action do. Results are in [COMMITS.md](COMMITS.md).
What they say:

- **The gap is real but modest: about 2x, not 800x.** Merged code has been
  read, edited and reviewed. With the opt-in rules off, AI-labelled commits
  trip tellstrip about twice as often per line as pre-AI human commits.
- **Swallowed exceptions (TS301) are the clearest signal**: 4.1x the pre-AI
  rate. Narration comments (TS102) are 1.8x, and docstrings that restate the
  name (TS201) 1.6x.
- **The rules are precise even where lift is low.** A sample of TS102 hits from
  both sides was all real narration (`# Generate PKCE parameters` over the line
  that generates them). Humans write those comments too, just less often.
- **TS104 (emoji in strings) and TS503 (long file) showed no lift** against
  either baseline, and TS503 fired on 18-45% of all commits. Both are opt-in now.
- **TS202 (docstring longer than the code) is era-dependent.** It's 2.6x the
  unlabelled rate, but old library code with long Sphinx docstrings trips it
  more than AI code does. It stays on, with that caveat.
- TS306, TS308 and TS701 barely fire on single commits. TS701 can only see the
  file itself here, so it's undercounted.

## What the numbers changed

The real-commit run moved TS104 and TS503 to opt-in (see above).

The first run showed TS401 (generic names) at 0.9x lift and TS501 (thin
wrappers) at 0.6x on AIGCodeSet. Human competitive programmers write `tmp`,
`res` and `ret`, and keep a template of one-line I/O helpers, at least as much
as models do. Both rules moved to opt-in. After that, the share of samples
with any finding went from 10% human / 14% AI to 2% / 8% on AIGCodeSet, and
from 8% / 33% to 1% / 24% on SemEval.

TS306, TS307, TS308 and TS503 can't be measured here at all: the samples
have no pyproject, hardly any annotations, no mocks and no git history. For
them we've only checked false positives. On CPython's standard library plus
requests, httpx, rich, flask, fastapi, celery and black, they fire 15 times
in total. Each hit is a real mismatch between what the code declares and what
it checks (an annotation that says `str` on a parameter the code tests for
None, a fallback for a required package). A few are kept on purpose:
unittest's hasattr checks cover subclasses that skip `super().__init__`.
Whether they single out AI code is still an open question.

TS701 (duplicate functions) needs a whole repo to compare against, and every
sample here is one file, so it can only catch copies inside that file. Its
numbers in RESULTS.md undercount it badly.

TS102 (narration comments) is the standout: about 800x lift on AIGCodeSet, and
0.5 per 1,000 lines on the stdlib.
