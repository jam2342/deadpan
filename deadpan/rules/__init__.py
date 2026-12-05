from collections.abc import Callable, Iterable

from ..core import Finding, SourceFile
from . import boilerplate, comments, docstrings, hedging, naming, reuse, structure

Rule = Callable[[SourceFile], Iterable[Finding]]

# (codes a rule can produce, the rule). The engine skips a rule when none of
# its codes are selected, which matters for the ones that read the whole repo.
RULES: list[tuple[tuple[str, ...], Rule]] = [
    (m.CODES, m.check) for m in (comments, docstrings, hedging, naming, structure, boilerplate, reuse)
]
