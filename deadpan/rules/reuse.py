"""DP701 duplicate-function: a function whose body already exists elsewhere.

Models can't see the whole repo, so writing a helper is cheaper for them than
finding the one that's already there. The copies then drift apart. This catches
the copies that are identical apart from names; see clones.py for the details.
"""

from __future__ import annotations

import ast
import os
from collections.abc import Iterator

from ..clones import Fingerprint, file_fingerprints, is_test_file
from ..core import Finding, SourceFile

CODES = ("DP701",)


def _where(fp: Fingerprint, here: str) -> str:
    if fp.path == here:
        return f"line {fp.line}"
    return f"{os.path.relpath(fp.path)}:{fp.line}"


def check(src: SourceFile) -> Iterator[Finding]:
    if is_test_file(src.abspath, str(src.config.root)):
        return
    own = file_fingerprints(src.tree, src.abspath)
    # Only new or edited functions get reported, and checking them is what
    # costs a repo-wide index, so skip it when the change adds none.
    if not any(src.in_region(fp.line) for fp in own):
        return
    defs = {(n.lineno, n.name): n for n in ast.walk(src.tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    elsewhere = src.index.fingerprints if src.index is not None else {}
    for fp in own:
        if not src.in_region(fp.line):
            continue
        twins = [o for o in own if o.digest == fp.digest and o.line != fp.line]
        twins += [o for o in elsewhere.get(fp.digest, []) if o.path != src.abspath]
        if not twins:
            continue
        twins.sort(key=lambda o: (o.path != src.abspath, o.path, o.line))
        first = twins[0]
        more = f" and {len(twins) - 1} more" if len(twins) > 1 else ""
        node = defs[(fp.line, fp.name)]
        yield src.finding(fp.line, node.col_offset, "DP701",
                          f"`{fp.name}` has the same body as `{first.name}` ({_where(first, src.abspath)}){more}; "
                          "reuse one instead of keeping copies in sync")
