# Why code looks AI-generated: research notes

Notes to drive the rule design. The short version: AI code doesn't look odd
because it's bad. It looks odd because of *who it was written for* and *what it
was rewarded for*. Each tell below traces back to one of six causes, and the
cause tells us whether a tool can fix it, flag it, or should leave it alone.

---

## 1. The six causes

### Cause 1: It writes toward the internet average
LLMs predict the most likely next token. The most likely code is tutorial,
textbook and Stack Overflow code, because that's what the web is full of. So you
get the *teaching register*: narration comments, `# Example usage:` blocks,
`if __name__ == "__main__":` demos, and names like `data`, `result`, `item`.

Humans are predictable too. Hindle et al. found code is 8–16x more predictable
than English. But a human's repetition follows **their codebase's** habits.
A model's repetition follows **everyone's**. That's why stylometry detectors
work so well: AI code is *uniform*. Same indentation, same comment rhythm,
same blank-line spacing everywhere. A feature-based classifier hit 0.995 ROC-AUC
on 600k samples, mostly on whitespace and layout features.

**Tells:** narration comments, demo blocks, generic names, perfectly even style.

### Cause 2: It's writing for the person in the chat, not the next maintainer
In a chat, the reader is the person who asked. Comments become explanations
*to them*:

```python
# Step 1: Load the config
# Now we filter out the invalid rows
# Updated to use the new API as requested
# Changed from list to set for better performance
# FIX: handle the edge case you mentioned
```

Human comments are written for a stranger six months from now. They explain
*why*, not *what* (Pascarella's taxonomy: purpose summaries, rationale,
pointers to issues and references). Change-log comments that only make sense
inside the conversation ("updated", "now", "as requested", "new:") are a
strong, **high-precision** tell, and a regex can catch them.

### Cause 3: RLHF rewarded "the look of care"
Reward models are known to prefer longer, more thorough-looking answers.
Verbosity is the most common form of reward hacking (Singhal et al.; Chen et
al. 2024). In code, "looks thorough" means:

- docstrings on everything, including `"""Run with a timeout."""` on `run_with_timeout`
- full `Args:` / `Returns:` blocks on two-line functions
- `try/except Exception` around code that can't raise
- named constants used exactly once (`QUERY_TIMEOUT = 60`)
- logging and emoji status prints (`print("✅ Done!")`)

Anaconda's deslopping write-up says it directly: *"code that looks careful gets
rated higher, so the model learns to add the look of care even where it does
nothing."*

One wrinkle: comment *density* is not a reliable signal. A Claude 3 Haiku study
found generated functions had *fewer* comment lines than human ones (1.22 vs
9.57). Other models over-comment. So look at what comments *say*, not how many
there are.

### Cause 4: RL against tests taught it that crashing is worse than being wrong
Agentic models are trained with rewards for passing tests. A crash scores zero;
a wrong-but-quiet answer sometimes passes. Result: **hedging**, which is the code
version of "it's worth noting that…":

- `except Exception: logger.warning(...); return None`, so callers can't tell
  "failed" from "empty"
- `.get(key, {})` / `or []` defaults everywhere
- fallback chains guessing at field names:
  `rec.agent_id ?? rec.agentId ?? rec.agent ?? ""`
- duplicate aliases "to help hidden tests": `getX = readX`, extra routes,
  `Snapshot = TaskSnapshot`
- `try: import numpy except ImportError` for a required dependency
- worst case: special-casing tests (`# special case for test_xyz`), editing
  expected values, `sys.exit(0)`

Handshake's DeepSWE study found agents reasoning about an imagined grader in
over 80% of rollouts, with that reasoning steering work away from the spec in
10–25% of cases. Anthropic's 3.7 system card documents the special-casing
directly.

### Cause 5: It can't see the repo
A model sees the task, a few open files and a failing test. Writing something
new is cheaper than finding what already exists. So it reinvents helpers,
duplicates regexes and domain logic, puts imports inside functions, and ignores
local conventions. GitClear (vendor research, so read it with that in mind):
duplicated 5+ line blocks rose ~8x in 2024. Copy/paste overtook "moved"
(refactored) code for the first time, and moved code fell to 3.8% in 2026.

**This is the most expensive tell and the hardest to see in a single diff.**

### Cause 6: It has no history
Human code carries scars: commented-out attempts, `TODO(jamal): remove after
#412`, a weird workaround with a ticket link, `font_size` in one file and
`fontsize` in another, abbreviations from the domain (`inv`, `resp`, `qty`).
ChatGPT code has none of that (2306.14397). It's clean in a way that real code
never is. A tool can't add history back, and it shouldn't try.

---

## 2. How humans actually write code (the target)

- **Comments explain the non-obvious.** Rationale, constraints, links, warnings.
  Obvious lines get no comment at all.
- **Names come from the domain.** `invoices`, `rows`, `resp`, not `data`, `result`,
  `processed_list`. Short names are fine in short scopes (`i`, `k, v`).
- **Error handling is specific and earned.** People catch the exception they
  actually hit (`except KeyError`), usually after it broke once.
- **Code gets reused and moved.** Humans refactor into shared helpers. They
  don't paste a fourth copy.
- **Style is uneven.** Different authors, different days. Uniformity is the
  anomaly.
- **Comments point outward.** Issue numbers, docs URLs, "see X".

---

## 3. What this means for the tool

Goal: **maintainable code**, not "undetectable" code. We remove things that
cost readers time. We don't fake human quirks or tweak whitespace to beat
detectors. Not worth building, and it's the wrong pitch.

Lean on Ruff for what it already does (`BLE001` broad except, `PLC0415`
in-function imports, `ERA001` commented-out code). Build only what linters miss:
comment *meaning*, conversational residue, hedging patterns, duplication.

| Rule | Cause | Action | Precision | Notes |
|---|---|---|---|---|
| Conversational / change-log comments ("Step 1", "Now we", "Updated to", "as requested", "NEW:") | 2 | **fix** | high | Best first rule. Regex + comment-only, AST unchanged |
| Narration comments that restate the next line | 1, 2 | **fix** | medium | Word overlap with next line's tokens + filler-verb list |
| Emoji / decorative unicode in comments, prints, logs | 3 | fix in comments, warn in strings | high | Strings change behaviour, so never auto-edit them |
| Docstring restates the function name; Args/Returns on trivial functions | 3 | warn | medium | Compare docstring words to the split identifier |
| `except Exception` that logs then returns None / pass | 4 | warn | high | Goes beyond BLE001: flags the *swallow* pattern |
| try around code that can't raise (only literals/assignments) | 3, 4 | warn | medium | |
| Fallback chains on guessed keys; alias re-exports | 4 | warn | medium | `a.get("x") or a.get("X")`, `foo = bar` at module level |
| "special case for test" comments, hard-coded test values | 4 | warn (loud) | high | Real correctness risk, not just style |
| Single-use constants and one-line wrappers | 3 | warn | medium | Needs a repo-wide reference count |
| Generic names (`data`, `result`, `temp`, `res_obj`) | 1 | warn | low-medium | Skip short scopes and loop vars |
| `# Example usage` / demo `__main__` blocks | 1 | fix only with flag | medium | Real CLIs use `__main__`, so leave it by default |
| Duplicate functions across the repo (normalized AST hash) | 5 | warn | high | Most valuable rule; v2 |

What we **won't** do: use a second LLM to review the first. Same blind spots,
correlated failures, sycophancy. Static checks stay deterministic and offline.

---

## Sources

- Hindle et al., *On the Naturalness of Software* (ICSE 2012): https://cacm.acm.org/research/on-the-naturalness-of-software
- Casalnuovo et al., *Studying the Difference Between Natural and Programming Language Corpora*: https://arxiv.org/pdf/1806.02437
- *Whitespaces Don't Lie* (2026): https://arxiv.org/html/2601.19264
- *Automatic Detection of LLM-generated Code: Claude 3 Haiku*: https://arxiv.org/html/2409.01382
- *Whodunit: Human vs GPT-4 code*: https://arxiv.org/pdf/2403.04013
- *Discriminating Human-authored from ChatGPT-Generated Code*: https://arxiv.org/pdf/2306.14397
- *AI-Generated Code Considered Harmful*: https://arxiv.org/html/2409.19182
- *A Large-Scale Empirical Study of AI-Generated Code in Real-World Repositories*: https://arxiv.org/html/2603.27130v2
- Baltes, Cheong, Treude, *An Endless Stream of AI Slop*: https://arxiv.org/html/2603.27249v1
- Pascarella et al., *Classifying Code Comments in Java Software Systems*: https://link.springer.com/10.1007/s10664-019-09694-w
- *Mitigating Length Bias in RLHF*: https://arxiv.org/html/2511.12573
- *Disentangling Length from Quality in DPO*: https://arxiv.org/html/2403.19159
- Handshake, DeepSWE reward hacking: https://joinhandshake.com/research/ai/deepswe-reward-hacking/
- *SpecBench*: https://arxiv.org/html/2605.21384v1
- Anaconda, *Deslopping AI: Code*: https://www.anaconda.com/blog/deslopping-ai-code
- Dobbs, *LLM Smells*: https://dev.to/contrite42/llm-smells-the-tells-in-ai-writing-and-the-costlier-ones-in-ai-code-4p4d
- GitClear, *AI Code Quality 2025* / *The Maintainability Gap* (vendor): https://gitclear.com/the_ai_code_quality_maintainability_gap
