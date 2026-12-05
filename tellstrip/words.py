"""Small text helpers for comparing English comments with code."""

from __future__ import annotations

import re

STOPWORDS = frozenset("""
a an the to of for in on at by with from into onto over and or but nor as is are be been
being was were this that these those it its it's we our us you your i my me they them their
then than so all any each every some here there now just also very one two of up out off
via per do does did has have had will would should can could may might shall new
""".split())

EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"  # pictographs, emoticons, transport, flags
    "\u2600-\u27BF"          # misc symbols and dingbats: check marks, sparkles, warning sign
    "\u2B00-\u2BFF"          # stars and arrows with emoji presentation
    "\uFE0F\u200D"           # variation selector, zero-width joiner
    "]+"
)

_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z']*")


def stem(word: str) -> str:
    """Crude suffix stripping. Only needs to make 'items'/'item' and
    'iterating'/'iterate' land on the same key, not be good linguistics."""
    word = word.lower()
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            if suffix == "s" and word.endswith("ss"):
                break
            word = word[: -len(suffix)]
            break
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]
    return word


def split_identifier(name: str) -> list[str]:
    words = []
    for part in name.split("_"):
        words.extend(w.lower() for w in _CAMEL_RE.findall(part))
    return [w for w in words if not w.isdigit()]


def content_words(text: str) -> list[str]:
    """Meaningful words in a sentence, stemmed, stopwords dropped."""
    words = []
    for raw in _WORD_RE.findall(text):
        for word in split_identifier(raw.replace("'", "")):
            if word not in STOPWORDS and len(word) > 1:
                words.append(stem(word))
    return words


def strip_emoji(text: str) -> str:
    return re.sub(r"\s{2,}", " ", EMOJI_RE.sub("", text)).strip()


# Abbreviations people use in code but spell out in prose.
EXPANSIONS = {
    "qty": "quantity", "idx": "index", "cnt": "count", "num": "number", "msg": "message",
    "req": "request", "resp": "response", "res": "response result", "cfg": "config configuration",
    "conf": "config configuration", "val": "value", "str": "string", "arr": "array", "lst": "list",
    "dict": "dictionary", "err": "error", "tmp": "temporary", "usr": "user", "pwd": "password",
    "db": "database", "fn": "function", "func": "function", "args": "arguments", "len": "length",
    "max": "maximum", "min": "minimum", "avg": "average", "calc": "calculate", "init": "initialize",
    "env": "environment", "dir": "directory", "src": "source", "dst": "destination", "dest": "destination",
    "ts": "timestamp", "dt": "datetime date", "id": "identifier", "ids": "identifiers", "url": "link address",
    "addr": "address", "auth": "authentication authorization", "params": "parameters", "param": "parameter",
    "coro": "coroutine", "cb": "callback", "ctx": "context", "obj": "object", "ret": "return",
}


def identifier_words(name: str) -> set[str]:
    """Stemmed words in an identifier, plus the spelled-out form of abbreviations."""
    out = set()
    for word in split_identifier(name):
        out.add(stem(word))
        out.update(stem(w) for w in EXPANSIONS.get(word, "").split())
    return out

