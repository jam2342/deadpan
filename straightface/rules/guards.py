"""Guards against things that can't happen.

SF306 import-fallback: try/except ImportError around a package the project
    requires. The installer already guarantees it's there; the fallback branch
    is dead code that nobody tests.
SF307 impossible-guard: a check the code's own declarations already answer.
    isinstance(p, T) when p is annotated T, `p is None` when p's annotation
    can't be None, hasattr(self, "x") when __init__ always sets self.x.

Models write these because they edit one function without the rest of the
project in view, so they can't see that the case is already handled.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

from ..core import Finding, SourceFile
from ..deps import required_imports

CODES = ("SF306", "SF307")

_IMPORT_ERRORS = {"ImportError", "ModuleNotFoundError"}
# Annotations that admit more than one runtime type, so a check isn't settled
# by them. float and complex accept ints too (PEP 484's numeric tower).
# Types whose definition we can see, so we know None isn't one of them. An
# alias imported from elsewhere (`PrimitiveData`) may well be Optional.
_BUILTIN_TYPES = {"str", "int", "bool", "bytes", "bytearray", "list", "dict", "set", "frozenset", "tuple",
                  "List", "Dict", "Set", "FrozenSet", "Tuple", "Callable", "Iterable", "Iterator",
                  "Sequence", "Mapping", "MutableMapping", "MutableSequence"}
_OPEN_TYPES = {"Any", "object", "Optional", "Union", "float", "complex", "None", "Self", "TypeVar", "Annotated", "Literal"}

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
_TYPE_ALIAS = getattr(ast, "TypeAlias", ())  # `type X = ...` is 3.12+


def check(src: SourceFile) -> Iterator[Finding]:
    if src.config.wants("SF306"):
        yield from _import_fallbacks(src)
    if src.config.wants("SF307"):
        yield from _impossible_guards(src)


# SF306

def _catches_import_error(handler: ast.ExceptHandler) -> bool:
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(k, ast.Name) and k.id in _IMPORT_ERRORS for k in kinds)


def _import_fallbacks(src: SourceFile) -> Iterator[Finding]:
    if "ImportError" not in src.text and "ModuleNotFoundError" not in src.text:
        return
    required = required_imports(src.config.root)
    if not required:
        return
    for node in src.nodes:
        if not isinstance(node, ast.Try) or not any(_catches_import_error(h) for h in node.handlers):
            continue
        # Only a plain `import pkg`. `from pkg import name` and `import
        # pkg.contrib.x` usually guard a name that moved between versions, or
        # a submodule that needs an extra, and both can really fail.
        for stmt in node.body:
            if not isinstance(stmt, ast.Import):
                continue
            for alias in stmt.names:
                where = required.get(alias.name)
                if where:
                    yield src.finding(stmt.lineno, stmt.col_offset, "SF306",
                                      f"`{alias.name}` is a required dependency ({where}), so it can't be "
                                      "missing; import it directly and drop the ImportError fallback")
                    break


# SF307

def _type_names(annotation: ast.expr) -> set[str]:
    names = set()
    for n in ast.walk(annotation):
        if isinstance(n, ast.Name):
            names.add(n.id)
        elif isinstance(n, ast.Attribute):
            names.add(n.attr)
        elif isinstance(n, ast.Constant) and n.value is None:
            names.add("None")
    return names


def _outer(annotation: ast.expr) -> ast.expr:
    """list[float] -> list. Optional[...] and Union[...] stay recognisable by name."""
    return annotation.value if isinstance(annotation, ast.Subscript) else annotation


def _resolve(annotation: ast.expr) -> ast.expr | None:
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            return ast.parse(annotation.value, mode="eval").body
        except SyntaxError:
            return None
    return annotation


def _closed_annotations(fn: FunctionNode, type_vars: set[str]) -> dict[str, ast.expr]:
    """Parameters whose annotation names one type that can't be None."""
    args = fn.args
    positional = [*args.posonlyargs, *args.args]
    defaults: dict[str, ast.expr | None] = {a.arg: None for a in [*positional, *args.kwonlyargs]}
    for a, d in zip(positional[len(positional) - len(args.defaults):], args.defaults):
        defaults[a.arg] = d
    for a, d in zip(args.kwonlyargs, args.kw_defaults):
        defaults[a.arg] = d

    out = {}
    for a in [*positional, *args.kwonlyargs]:
        annotation = _resolve(a.annotation) if a.annotation is not None else None
        if annotation is None:
            continue
        default = defaults.get(a.arg)
        if isinstance(default, ast.Constant) and default.value is None:
            continue
        if isinstance(default, ast.Call):
            continue  # Depends(), Query(), typer.Option(): the framework fills it in, maybe with None
        if isinstance(annotation, ast.BinOp):  # X | Y
            continue
        names = _type_names(_outer(annotation))
        if names & _OPEN_TYPES or names & type_vars:
            continue
        out[a.arg] = annotation
    if out:
        rebound = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del))}
        out = {name: annotation for name, annotation in out.items() if name not in rebound}
    return out


def _same_type(annotation: ast.expr, checked: ast.expr) -> bool:
    if isinstance(checked, ast.Tuple):
        return any(_same_type(annotation, c) for c in checked.elts)
    if isinstance(annotation, ast.Subscript):  # list[int] is still a list
        annotation = annotation.value
    return ast.dump(annotation) == ast.dump(checked)


def _own_nodes(fn: FunctionNode) -> Iterator[ast.AST]:
    """Nodes in the function body, not in nested functions or classes."""
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                stack.append(child)


def _module_type_vars(tree: ast.Module) -> set[str]:
    out = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call):
            func = stmt.value.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if name in ("TypeVar", "ParamSpec", "TypeVarTuple", "NewType"):
                out.update(t.id for t in stmt.targets if isinstance(t, ast.Name))
        elif isinstance(stmt, _TYPE_ALIAS):
            out.add(stmt.name.id)
    return out


def _always_set(init: FunctionNode) -> set[str]:
    """Attributes __init__ sets on self before it can return or raise."""
    out = set()
    for stmt in init.body:
        if isinstance(stmt, (ast.Return, ast.Raise, ast.If, ast.Try, ast.For, ast.While, ast.With, ast.Match)):
            break
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target] \
            if isinstance(stmt, ast.AnnAssign) and stmt.value is not None else []
        for t in targets:
            for n in ast.walk(t):
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self":
                    out.add(n.attr)
    return out


def _deleted_attrs(cls: ast.ClassDef) -> set[str]:
    out = set()
    for n in ast.walk(cls):
        if isinstance(n, ast.Delete):
            out.update(t.attr for t in n.targets if isinstance(t, ast.Attribute))
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "delattr" \
                and len(n.args) > 1 and isinstance(n.args[1], ast.Constant):
            out.add(n.args[1].value)
    return out


def _impossible_guards(src: SourceFile) -> Iterator[Finding]:
    params = "isinstance(" in src.text or " is None" in src.text or " is not None" in src.text
    attrs = "hasattr(self" in src.text
    if not (params or attrs):
        return
    type_vars = _module_type_vars(src.tree)
    known = _BUILTIN_TYPES | {n.name for n in src.tree.body if isinstance(n, ast.ClassDef)}
    for node in src.nodes:
        if params and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _mentions_guard(src.segment(node)):
            yield from _param_guards(src, node, type_vars | {t.name for t in getattr(node, "type_params", [])}, known)
        elif attrs and isinstance(node, ast.ClassDef) and "hasattr(self" in src.segment(node):
            yield from _self_guards(src, node)


def _loud_checks(fn: FunctionNode) -> set[int]:
    """ids of nodes in an assert, or in the test of an if that raises.

    `assert isinstance(x, T)` narrows types for a checker, and `if not
    isinstance(x, T): raise TypeError` rejects bad input at a boundary, where
    annotations aren't enforced. Both are deliberate. The hedge is handling the
    impossible case quietly and carrying on.
    """
    out: set[int] = set()
    for n in _own_nodes(fn):
        test = n.test if isinstance(n, ast.Assert) else \
            n.test if isinstance(n, ast.If) and any(isinstance(s, ast.Raise) for s in n.body) else None
        if test is not None:
            out.update(id(sub) for sub in ast.walk(test))
    return out


def _mentions_guard(text: str) -> bool:
    return "isinstance(" in text or " is None" in text or " is not None" in text


def _param_guards(src: SourceFile, fn: FunctionNode, type_vars: set[str], known: set[str]) -> Iterator[Finding]:
    if any(isinstance(d, ast.Name) and d.id == "overload" or isinstance(d, ast.Attribute) and d.attr == "overload"
           for d in fn.decorator_list):
        return
    closed = _closed_annotations(fn, type_vars)
    if not closed:
        return
    loud = _loud_checks(fn)
    for n in _own_nodes(fn):
        if id(n) in loud:
            continue
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "isinstance" \
                and len(n.args) == 2 and isinstance(n.args[0], ast.Name) and n.args[0].id in closed:
            param = n.args[0].id
            if _same_type(closed[param], n.args[1]):
                yield src.finding(n.lineno, n.col_offset, "SF307",
                                  f"`{param}` is annotated `{ast.unparse(closed[param])}`, so this isinstance "
                                  "check always passes; trust the annotation or widen it")
        elif isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], (ast.Is, ast.IsNot)) \
                and isinstance(n.left, ast.Name) and n.left.id in closed \
                and isinstance(n.comparators[0], ast.Constant) and n.comparators[0].value is None \
                and _type_names(_outer(closed[n.left.id])) <= known:
            param = n.left.id
            yield src.finding(n.lineno, n.col_offset, "SF307",
                              f"`{param}` is annotated `{ast.unparse(closed[param])}`, which can't be None; "
                              "drop the check or make the annotation Optional")


def _self_guards(src: SourceFile, cls: ast.ClassDef) -> Iterator[Finding]:
    methods = {m.name: m for m in cls.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))}
    init = methods.get("__init__")
    if init is None:
        return
    always = _always_set(init) - _deleted_attrs(cls)
    if not always:
        return
    for name, method in methods.items():
        # Dunders can run before __init__ finishes (__repr__ in a traceback,
        # __del__ after a failed __init__, __getattr__, __setstate__).
        if name.startswith("__") or not method.args.args or method.args.args[0].arg != "self":
            continue
        if any(isinstance(d, ast.Name) and d.id in ("staticmethod", "classmethod") for d in method.decorator_list):
            continue
        for n in _own_nodes(method):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "hasattr" \
                    and len(n.args) == 2 and isinstance(n.args[0], ast.Name) and n.args[0].id == "self" \
                    and isinstance(n.args[1], ast.Constant) and n.args[1].value in always:
                yield src.finding(n.lineno, n.col_offset, "SF307",
                                  f"`__init__` always sets `self.{n.args[1].value}`, so this hasattr check "
                                  "always passes")
