"""Comment rules.

SF101  conversational-comment  talks to the chat, not the next maintainer
SF102  narration-comment       restates the line of code it sits on
SF103  emoji-in-comment
SF104  emoji-in-string
SF105  placeholder-comment     "TODO: implement", "in a real app you'd..."
SF304  test-special-case       comment half; the code half lives in hedging.py

Deleting a comment can never change what the program does, so SF101-SF103
are fixable. Anything that might carry intent (rationale words, directives,
licenses, TODOs with real content) is left alone.
"""

from __future__ import annotations

import ast
import re
import tokenize
from collections.abc import Iterator

from ..core import Comment, Edit, Finding, SourceFile
from ..words import EMOJI_RE, content_words, identifier_words, stem, strip_emoji

CODES = ("SF101", "SF102", "SF103", "SF104", "SF105", "SF304")


def _any(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.I)


DIRECTIVE = _any(
    r"^!", r"-\*-", r"^\s*(?:vim?|ex):", r"coding[:=]", r"\bnoqa\b", r"type:\s*ignore", r"\bpyright:",
    r"\bmypy:", r"\bpylint:", r"\bpragma\b", r"\bfmt:\s*(?:on|off|skip)", r"\bisort:", r"\bruff:",
    r"\bnosec\b", r"\bpyre-", r"\bstraightface:", r"\bflake8\b", r"^(?:end)?region\b", r"\bnoinspection\b",
    r"\bcodespell:", r"\bspell-?checker:",
)
LICENSE = _any(r"copyright", r"licen[sc]e", r"spdx", r"©", r"\(c\)\s*\d", r"all rights reserved")
# Words that usually mean the comment explains *why*. We never auto-delete these.
RATIONALE = _any(
    r"\bbecause\b", r"\bsince\b", r"\bso (?:that|we|it|the|they|this)\b", r"\botherwise\b",
    r"\bin order to\b", r"\bto (?:avoid|prevent|keep|make sure|ensure|work around)\b", r"\bwhy\b",
    r"\bnote\b", r"\bnb\b", r"\bhack\b", r"\bworkaround\b", r"\bwork around\b", r"\bcareful\b",
    r"\bbeware\b", r"\bwarning\b", r"\bcaveat\b", r"\bgotcha\b", r"\bassum", r"\bmust\b",
    r"\bnever\b", r"\balways\b", r"\bdon'?t\b", r"\bdo not\b", r"\bcan'?t\b", r"\bcannot\b",
    r"\bwon'?t\b", r"\bunless\b", r"\bbug\b", r"\bissue\b", r"\bsee\b", r"\bcf\.?\b", r"\be\.g\b",
    r"\bi\.e\b", r"\bdeprecat", r"\bcompat", r"\blegacy\b", r"\bperf(?:ormance)?\b", r"\brace\b",
    r"\bthread", r"\bsecurity\b", r"\bunsafe\b", r"\bexpect", r"\binvariant\b", r"\bon purpose\b",
    r"\bintentional", r"https?://", r"(?:^|\s)#\d+\b", r"\b[A-Z][A-Z0-9]+-\d+\b", r"\bv?\d+\.\d+",
    r"\?$", r";", r"\S+@\S+\.\w+", r"\b(?:19|20)\d\d\b", r"'\d\d\b", r"\bcommon(?:ly)?\b", r"\busual(?:ly)?\b", r"\btypical(?:ly)?\b", r"\brare(?:ly)?\b",
    r"\b(?:un)?likely\b", r"\bexpensive\b", r"\bcheap\b", r"\bslow(?:er)?\b", r"\bfast(?:er)?\b",
    r"\batomic", r"\blaz(?:y|ily)\b", r"\balready\b", r"\bstill\b", r"\banyway\b", r"\bactually\b",
    r"\bonly\b", r"\bjust in case\b", r"\b(?:edge|corner) case\b", r"\bbest[- ]effort\b",
)
TASK = re.compile(r"^(?:todo|fixme|xxx|hack|bug|optimi[sz]e|review)\b", re.I)
PLACEHOLDER = _any(
    # A task tag with nothing specific after it.
    r"^(?:todo|fixme|xxx)\b\s*(?:\([^)]*\))?\s*[:\-]?\s*(?:"
    r"implement(?: (?:this|me|it|here|later|the (?:\w+ )?(?:logic|function|method|feature)))?"
    r"|add (?:error handling|validation|logic|tests?|more \w+|implementation|your \w+)(?: here)?"
    r"|fill (?:this )?in|complete(?: this)?|finish(?: this)?|handle (?:this|errors?|edge cases?)"
    r"|replace (?:this|with \w+.*)|your code here|add code here"
    r")?\s*\.?$",
    r"^(?:\.\.\.\s*)?(?:add|insert|put|write|implement) (?:your|more|additional|the actual|the real|actual|real) (?:\w+ ){0,3}(?:here|logic|code|implementation)\b",
    r"^your (?:code|logic|implementation) (?:goes )?here",
    r"^(?:\.\.\.\s*)?(?:the )?(?:rest of|remaining) (?:the )?(?:code|implementation|logic|function)",
    r"^\.\.\.\s*(?:existing|other|more|previous)\b",
    r"^(?:the )?implementation (?:goes )?here",
    r"^replace (?:this )?with (?:your|the|an?) (?:actual|real)",
    r"\bin (?:a )?real(?:[- ]world)? (?:app|application|implementation|scenario|system|project|code)\b",
    r"\bin (?:a )?production(?: environment| setting| system)?,? (?:you|we|this)\b",
    r"\b(?:placeholder|dummy|mock|stub) (?:implementation|logic)\b", r"^placeholder\b",
    r"\bsimplified (?:version|implementation|example)\b",
    r"\bfor (?:demo|demonstration|illustration|example) purposes\b",
)
# Chat residue. These are things nobody writes for a future reader: they only
# make sense to the person who asked for the change.
CONVERSATIONAL = _any(
    r"^step\s*\d+\s*[:.)\-]",
    r"\bas (?:you )?(?:requested|asked|suggested)\b", r"\bas you (?:mentioned|described|specified|wanted)\b",
    r"\bper your (?:request|requirements?|instructions?|feedback)\b",
    r"\byour (?:original|previous|old|existing) (?:code|version|implementation|function|approach|logic)\b",
    r"^(?:updated|changed|modified|refactored|rewrote|rewritten|reworked|switched|fixed)\s+"
    r"(?:to|this|it|so|the code|the logic|the function|logic|code)\b",
    r"^(?:new|changed|updated|fixed|added|edited|modified)\s*[:!]",
    r"\bnow (?:uses|returns|handles|supports|correctly|properly|works)\b",
    r"\((?:changed|updated|moved|renamed|switched) from\b",
    r"\bthis (?:is|was) the (?:fix|key change|main change|important (?:part|change|line))\b",
    r"^(?:key|main|important|crucial|critical) (?:change|fix)\b",
    r"^(?:the )?fix(?:ed)? for (?:the|your) (?:bug|issue|error|problem)\b",
    r"\bfeel free to\b",
    r"\b(?:adjust|modify|change|tweak|customi[sz]e)\b.*\b(?:as needed|to (?:fit|suit|match) your|according to your)\b",
    r"\bhope this helps\b",
)
# Tutorial voice. Humans write this too when explaining something hard, so we
# point it out but never delete it.
TUTORIAL = _any(
    r"^(?:first|next|now|finally|lastly)\s*,?\s+(?:we|let'?s|let us)\b",
    r"^let'?s\b", r"^let us\b", r"^here(?:'s| is) (?:where|how) we\b",
    r"\byou (?:might|may|could|would|can|should) (?:want|need|wish|choose) to\b",
)

TEST_SPECIAL_CASE = _any(
    r"\bspecial[- ]?cas(?:e|ed|ing)\b.*\btests?\b",
    r"\b(?:so|for|to make) (?:that )?(?:the )?tests? (?:to )?pass",
    r"\bhard-?cod(?:e|ed|ing)\b.*\b(?:tests?|expected)\b",
    r"\b(?:satisfy|appease|trick) (?:the )?(?:tests?|grader|checker)\b",
    r"\bhidden tests?\b",
)

_DECORATION = re.compile(r"^[-=#*~_+.:\s]*$")  # "-----", "=====", "#####"


def _is_code(text: str) -> bool:
    """Commented-out code is ERA001's business (ruff), not ours.

    Plenty of prose parses as Python: "TODO: implement" is an annotation,
    "Example: foo(1)" too. Only count it as code if it does something.
    """
    if not re.search(r"[=()\[\]{}.:]", text):
        return False
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    for stmt in tree.body:
        if isinstance(stmt, ast.AnnAssign) and stmt.value is None:
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, (ast.Name, ast.Constant, ast.Attribute)):
            continue
        return True
    return False


# Words a line of code implies even when they're not spelled out in it.
_KEYWORD_HINTS = {
    "for": "loop iterate through over each every go walk",
    "while": "loop until while keep repeat wait",
    "if": "check if whether condition see verify test",
    "elif": "check if whether otherwise else",
    "else": "otherwise else fallback default",
    "return": "return result give back output",
    "yield": "yield produce generate return",
    "import": "import library module load package dependency",
    "from": "import library module load package dependency",
    "def": "define function create helper method declare",
    "async": "define function create async",
    "class": "define class create declare",
    "try": "try attempt",
    "except": "catch handle error exception",
    "raise": "raise throw error exception",
    "with": "open use context",
    "del": "delete remove",
    "assert": "assert check ensure verify make sure",
    "pass": "nothing noop",
    "break": "break exit stop loop",
    "continue": "skip continue next",
    "global": "global",
}
_PATTERN_HINTS = [
    (r"^[\w.\[\]'\"]+\s*(?::[^=]+)?=(?!=)", "set assign initialize initialise init create store save "
     "define declare compute calculate get make build variable value"),
    (r"\+=\s*1\b", "increment increase add one count counter"),
    (r"\+=", "add increase accumulate sum total"),
    (r"(?<!\*)\*(?![*=])", "multiply times product"),
    (r"^[A-Z][A-Z0-9_]*\s*=", "constant config configuration setting default"),
    (r"-=\s*1\b", "decrement decrease subtract one count"),
    (r"=\s*\[\s*\]", "empty list array"),
    (r"=\s*\{\s*\}", "empty dict dictionary map"),
    (r"=\s*(?:set|dict|list)\(\s*\)", "empty"),
    (r"=\s*0\b", "zero counter count"),
    (r"=\s*(?:\"\"|'')", "empty string"),
    (r"=\s*None\b", "none null empty"),
    (r"\bnot\b|\bis None\b|== *None", "empty missing exist none null no"),
    (r"\bin\b", "contain exist present already member"),
    (r"\.append\(|\.extend\(|\.add\(", "add append push insert"),
    (r"\bsorted\(|\.sort\(", "sort order"),
    (r"\blen\(", "length count number size"),
    (r"\bopen\(", "open file read write"),
    (r"\bprint\(", "print display output show log"),
    (r"\blog(?:ger|ging)?\.", "log logging"),
    (r"\.get\(", "get fetch retrieve"),
    (r"\bsum\(", "sum total add"),
    (r"\bmax\(", "maximum max largest biggest"),
    (r"\bmin\(", "minimum min smallest"),
    (r"\.split\(", "split"),
    (r"\.join\(", "join combine concatenate"),
    (r"\.strip\(", "strip clean trim whitespace"),
    (r"\.(?:lower|upper)\(", "lowercase uppercase normalize case convert"),
    (r"\brange\(", "range loop number"),
    (r"\bisinstance\(", "check type"),
    (r"\bjson\.loads?\(", "parse load read json"),
    (r"\bjson\.dumps?\(", "serialize write dump json"),
    (r"\brequests?\.|\bhttpx\.|\bfetch\b|\burlopen\(", "request fetch call api send http"),
    (r"\w\(", "call invoke run execute"),
]


def _code_vocab(code: str) -> set[str]:
    stripped = code.strip()
    hints = []
    first = re.match(r"[A-Za-z_]+", stripped)
    if first and first.group(0) in _KEYWORD_HINTS:
        hints.append(_KEYWORD_HINTS[first.group(0)])
    for pattern, words in _PATTERN_HINTS:
        if re.search(pattern, stripped):
            hints.append(words)
    vocab = {stem(w) for w in " ".join(hints).split()}
    for ident in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", stripped):
        vocab |= identifier_words(ident)
    return vocab


# Narration almost always opens with an imperative filler verb:
# "Initialize the counter", "Loop through the items", "Return the result".
NARRATION_VERBS = frozenset(stem(w) for w in """
initialize initialise init create define declare instantiate setup set get fetch retrieve load read
open close write save store loop iterate go check verify validate ensure call invoke run execute
return add append insert push increment decrement update calculate compute count sum convert parse
format print display show log output import make build generate assign extract filter sort split join
remove delete clear reset handle process send receive wait start stop apply use prepare clean
""".split())
_SPECIFICS = re.compile(r"[\d'\"`()\[\]{}/\\=<>@|]|\be\.g\b|\.\.\.")


def _is_narration(comment_text: str, code: str, threshold: float) -> bool:
    """True when the comment is a filler verb plus words the code already says."""
    if _SPECIFICS.search(comment_text) or comment_text.isupper():
        return False
    words = list(dict.fromkeys(content_words(comment_text)))
    if not 2 <= len(words) <= 10:
        return False
    opener = comment_text.split()[0].lower()
    if stem(opener) not in NARRATION_VERBS and not re.match(r"(?i)^(?:this|the) (?:function|method|class|loop|line|block)\b|^helper\b", comment_text):
        return False
    vocab = _code_vocab(code)
    missing = [w for w in words if w not in vocab and w != stem(opener)]
    matched = len(words) - len(missing)
    return len(missing) <= 1 and matched / len(words) >= threshold


def _documented_assignments(tree: ast.Module) -> set[int]:
    """Lines of module- and class-level assignments. A trailing comment there
    documents the attribute (Sphinx even reads `#:` comments), so it stays."""
    lines: set[int] = set()
    for scope in [tree, *(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef))]:
        for stmt in scope.body:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                lines.update(range(stmt.lineno, stmt.end_lineno + 1))
    return lines


def _delete_comment(src: SourceFile, c: Comment) -> Edit:
    if c.inline:
        before = src.line_text(c.line)[: c.col].rstrip()
        return Edit(src.offset(c.line, len(before)), src.offset(c.line, c.col + len(c.raw)))
    start, end = src.line_span(c.line, c.line)
    return Edit(start, end)


def _blocks(comments: list[Comment]) -> list[list[Comment]]:
    """Group standalone comments on consecutive lines at the same indent."""
    blocks: list[list[Comment]] = []
    for c in comments:
        if c.inline:
            continue
        if blocks and blocks[-1][-1].line == c.line - 1 and blocks[-1][-1].col == c.col:
            blocks[-1].append(c)
        else:
            blocks.append([c])
    return blocks


def _complete_thought(block: list[Comment], c: Comment) -> bool:
    """Can this one line go without leaving a half-sentence behind?"""
    if len(block) == 1:
        return True
    i = block.index(c)
    if i + 1 < len(block):
        following = block[i + 1].text
        return bool(re.search(r"[.:!?)]$", c.text)) or (following[:1].isupper())
    return bool(re.search(r"[.:!?)]$", c.text))


def _file_header(src: SourceFile) -> set[int]:
    """Comment lines above the first line of code, unless they sit directly on
    top of it. That's where authorship, history and license notes live."""
    first_code = min(src.code_lines, default=len(src.lines) + 1)
    header = {c.line for c in src.comments if c.line < first_code}
    attached = set()
    line = first_code - 1
    while line in header:
        attached.add(line)
        line -= 1
    return header - attached


def check(src: SourceFile) -> Iterator[Finding]:
    claimed: set[int] = set()  # comment lines that already have a finding or are off-limits
    protected: set[int] = _file_header(src)

    for c in src.comments:
        text = c.text
        if c.line in protected:
            continue
        if (not text or c.raw.startswith("#:") or DIRECTIVE.search(text) or LICENSE.search(text)
                or _DECORATION.match(text) or _is_code(text)):
            protected.add(c.line)
            continue
        if TEST_SPECIAL_CASE.search(text):
            claimed.add(c.line)
            yield src.finding(c.line, c.col, "SF304",
                              "comment says this code special-cases a test; fix the real logic instead",
                              severity="error")
            continue
        if PLACEHOLDER.search(text):
            claimed.add(c.line)
            yield src.finding(c.line, c.col, "SF105",
                              f"placeholder comment ({text[:40]!r}); finish the code or say what's actually missing")
            continue
        if TASK.match(text):
            protected.add(c.line)
            continue

        if CONVERSATIONAL.search(text):
            claimed.add(c.line)
            block = next((b for b in _blocks(src.comments) if c in b), [c])
            if RATIONALE.search(text) or not _complete_thought(block, c):
                yield src.finding(c.line, c.col, "SF101",
                                  "comment talks about the change or the chat, not the code; rewrite it as a 'why'")
            else:
                yield src.finding(c.line, c.col, "SF101",
                                  "comment talks about the change or the chat, not the code",
                                  edit=_delete_comment(src, c))
            continue

        if TUTORIAL.search(text):
            claimed.add(c.line)
            yield src.finding(c.line, c.col, "SF101",
                              "tutorial voice (\"now we\", \"let's\"); say why, or let the code speak")
            continue

        if EMOJI_RE.search(text):
            claimed.add(c.line)
            cleaned = strip_emoji(text)
            if cleaned:
                start = src.offset(c.line, c.col)
                edit = Edit(start, start + len(c.raw), "# " + cleaned)
            else:
                edit = _delete_comment(src, c)
            yield src.finding(c.line, c.col, "SF103", "emoji in comment", edit=edit)
            continue

        if RATIONALE.search(text):
            protected.add(c.line)

    off_limits = claimed | protected
    threshold = src.config.narration_threshold
    documented = _documented_assignments(src.tree)

    for c in src.comments:
        if c.inline and c.line not in off_limits and c.line not in documented:
            code = src.line_text(c.line)[: c.col]
            if _is_narration(c.text, code, threshold):
                yield src.finding(c.line, c.col, "SF102", "comment repeats the code next to it",
                                  edit=_delete_comment(src, c))

    for block in _blocks(src.comments):
        if any(c.line in off_limits for c in block):
            continue
        target = block[-1].line + 1
        # A blank line after the comment makes it a section heading, not narration.
        if target not in src.code_lines:
            continue
        if _is_narration(" ".join(c.text for c in block), src.line_text(target), threshold):
            start, end = src.line_span(block[0].line, block[-1].line)
            yield src.finding(block[0].line, block[0].col, "SF102", "comment repeats the line below it",
                              edit=Edit(start, end))

    yield from _emoji_in_strings(src)


_STRING_TYPES = {tokenize.STRING} | {
    getattr(tokenize, name) for name in ("FSTRING_MIDDLE", "TSTRING_MIDDLE") if hasattr(tokenize, name)
}


def _emoji_in_strings(src: SourceFile) -> Iterator[Finding]:
    seen: set[int] = set()
    for tok in src.tokens:
        if tok.type in _STRING_TYPES and tok.start[0] not in seen and EMOJI_RE.search(tok.string):
            seen.add(tok.start[0])
            yield src.finding(tok.start[0], tok.start[1], "SF104",
                              "emoji in a string; fine for UI copy, noise in logs and CLI output")
