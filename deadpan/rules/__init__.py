from collections.abc import Callable, Iterable

from ..core import Finding, SourceFile
from . import boilerplate, comments, docstrings, hedging, naming, structure

Rule = Callable[[SourceFile], Iterable[Finding]]

RULES: list[Rule] = [
    comments.check,
    docstrings.check,
    hedging.check,
    naming.check,
    structure.check,
    boilerplate.check,
]
