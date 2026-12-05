# Benchmark

How well does each rule single out AI-written code? This folder measures it.

```sh
python bench/fetch.py                              # ~45 MB into bench/data/ (git-ignored)
uv run --with pyarrow python bench/run.py          # writes bench/RESULTS.md, ~15 s
```

For each rule, `run.py` counts findings per 1,000 lines of human code and of
AI code. **Lift** is the ratio between the two. A useful rule has high lift
*and* a low human rate. Read the numbers with the caveats below, because no
corpus here looks exactly like the code straightface is meant for.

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
- 56% of the AI samples aren't valid Python (truncated completions). straightface
  skips those, so only about 2,200 of the 5,000 sampled AI files count.

**CPython's standard library** (whatever Python runs the script). About
300,000 lines of carefully reviewed, mostly pre-LLM human code. There's no AI
side, so it isn't used for lift. It's the false-positive check: what straightface
would flag in code nobody would call slop.

## What the corpora can't tell you

- **Both labelled sets are competitive programming.** Short scripts, stdin
  parsing, no application structure, no error handling. Rules about `try` and
  `except` (SF301, SF302), key-guessing (SF303) and test special-casing (SF304)
  almost never get a chance to fire, so no lift here doesn't mean no signal.
- **They're one-shot generations, not chat edits.** "Updated as requested" or
  "Step 1:" comments come from back-and-forth editing sessions, so SF101 can't
  be measured here at all.
- **The generators are 2024-era models**, several of them base models (phi-2,
  StarCoder). Today's assistants write differently, and in agent mode they add
  the hedging that SF3xx targets.

A better corpus would be real AI-assisted commits from open-source repos, for
example ones labelled through co-author trailers. That's the next step for the
benchmark.

## What the numbers changed

The first run showed SF401 (generic names) at 0.9x lift and SF501 (thin
wrappers) at 0.6x on AIGCodeSet. Human competitive programmers write `tmp`,
`res` and `ret`, and keep a template of one-line I/O helpers, at least as much
as models do. Both rules moved to opt-in. After that, the share of samples
with any finding went from 10% human / 14% AI to 2% / 8% on AIGCodeSet, and
from 8% / 33% to 1% / 24% on SemEval.

SF306, SF307, SF308 and SF503 can't be measured here at all: the samples
have no pyproject, hardly any annotations, no mocks and no git history. For
them we've only checked false positives. On CPython's standard library plus
requests, httpx, rich, flask, fastapi, celery and black, they fire 15 times
in total. Each hit is a real mismatch between what the code declares and what
it checks (an annotation that says `str` on a parameter the code tests for
None, a fallback for a required package). A few are kept on purpose:
unittest's hasattr checks cover subclasses that skip `super().__init__`.
Whether they single out AI code is still an open question.

SF701 (duplicate functions) needs a whole repo to compare against, and every
sample here is one file, so it can only catch copies inside that file. Its
numbers in RESULTS.md undercount it badly.

SF102 (narration comments) is the standout: about 800x lift on AIGCodeSet, and
0.5 per 1,000 lines on the stdlib.
