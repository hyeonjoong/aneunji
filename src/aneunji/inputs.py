"""Choose calls worth asking about, and small edits of a function that give believable wrong answers."""

from __future__ import annotations

import ast
import copy
import random
from dataclasses import dataclass, field

MAX_CALLS = 40
MAX_VARIANTS = 14


@dataclass(frozen=True)
class Call:
    name: str
    args: tuple[str, ...]
    kwargs: tuple[tuple[str, str], ...] = ()
    given: bool = field(default=False, compare=False)  # written by a person, a test or a calls file, not made up here
    typed: bool = field(default=True, compare=False)  # every argument follows from an annotation

    @property
    def text(self) -> str:
        return f"{self.name}({', '.join([*self.args, *(f'{k}={v}' for k, v in self.kwargs)])})"


def literal_call(node: ast.Call, name: str) -> Call | None:
    """The call, if every argument is a plain value."""
    try:
        args = tuple(repr(ast.literal_eval(a)) for a in node.args)
        kwargs = tuple((k.arg, repr(ast.literal_eval(k.value))) for k in node.keywords)
        for part in [*args, *(v for _, v in kwargs)]:
            ast.literal_eval(part)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None
    if any(k is None for k, _ in kwargs) or sum(map(len, args)) > 80:
        return None
    return Call(name, args, kwargs, given=True)


def calls_in(trees: list[ast.AST], name: str) -> list[Call]:
    """Calls of this name with plain values, mostly from tests: these are inputs somebody thought about."""
    found = []
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and name in (getattr(node.func, "id", None), getattr(node.func, "attr", None)):
                if call := literal_call(node, name):
                    found.append(call)
    return list(dict.fromkeys(found))


def constants(functions: list[ast.FunctionDef], tables: list[ast.stmt]) -> tuple[list, list[str]]:
    """Numbers and words written in the functions, and in the module constants they use."""
    numbers, words = [], []
    for function in [*functions, None]:
        if function is None:
            body = tables
        else:
            body = function.body[1:] if ast.get_docstring(function, clean=False) is not None else function.body
        for part in body:
            for node in ast.walk(part):
                if isinstance(node, ast.Constant):
                    if type(node.value) in (int, float) and abs(node.value) < 10**7:
                        numbers.append(node.value)
                    elif isinstance(node.value, str) and 0 < len(node.value) <= 20 and node.value.isprintable():
                        words.append(node.value)
    return list(dict.fromkeys(numbers)), list(dict.fromkeys(words))


def kind_of(annotation: ast.expr | None) -> str | None:
    """A short type such as int, list[str] or int|None. None when it is not one we can make values for."""
    if annotation is None:
        return None
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            return kind_of(ast.parse(annotation.value, mode="eval").body)
        except SyntaxError:
            return None
    text = ast.unparse(annotation).replace(" ", "")
    for prefix in ("typing.", "t."):
        text = text.replace(prefix, "")
    if text.startswith("Optional[") and text.endswith("]"):
        text = text[9:-1] + "|None"
    text = text.replace("List[", "list[").replace("Dict[", "dict[").replace("Sequence[", "list[").replace("Iterable[", "list[")
    base = text.removesuffix("|None")
    known = {"int", "float", "str", "bool", "list[int]", "list[float]", "list[str]", "dict[str,int]", "dict[str,float]", "dict[str,str]"}
    return text if base in known else None


def guess(function: ast.FunctionDef, name: str) -> str | None:
    """Work out a type from how an argument without annotation is used. Only clear cases."""
    votes = set()
    text_methods = {"strip", "lower", "upper", "split", "startswith", "endswith", "replace", "title", "splitlines", "lstrip", "rstrip", "casefold"}
    for node in ast.walk(function):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == name and node.attr in text_methods:
            votes.add("str")
        elif isinstance(node, (ast.Compare, ast.BinOp)):
            sides = [node.left, *node.comparators] if isinstance(node, ast.Compare) else [node.left, node.right]
            if any(isinstance(s, ast.Name) and s.id == name for s in sides):
                for s in sides:
                    if isinstance(s, ast.Constant) and type(s.value) in (int, float) and not isinstance(getattr(node, "op", None), ast.Mult):
                        votes.add("int")
                    elif isinstance(s, ast.Constant) and isinstance(s.value, str):
                        votes.add("str")
    return votes.pop() if len(votes) == 1 else None


def values(kind: str, numbers: list, words: list[str], rng: random.Random) -> list:
    if kind.endswith("|None"):
        return [*values(kind.removesuffix("|None"), numbers, words, rng), None]
    whole = [int(n) for n in numbers if n == int(n)]
    if kind == "int":
        near = [n + d for n in whole for d in (-1, 0, 1)]
        return list(dict.fromkeys([*near, 0, 1, 2, 7, -1, 12, 100]))
    if kind == "float":
        near = [float(n + d) for n in numbers for d in (-1, 0, 1)]
        return list(dict.fromkeys([*near, 0.0, 1.0, 2.5, 10.0, 80.0, -1.0]))
    if kind == "bool":
        return [False, True]
    if kind == "str":
        return list(dict.fromkeys([*words, *(w.upper() for w in words[:1]), "", "a", "Seoul", "  two words ", "x-1", "12"]))
    if kind.startswith("list["):
        inner = [v for v in values(kind[5:-1], numbers, words, rng) if v != ""][:12]
        picks = [rng.sample(inner, k=min(size, len(inner))) for size in (1, 2, 3, 3, 4)]
        return [[], *picks, [inner[0], inner[0], inner[1]]]
    inner = values(kind[5:-1].split(",")[1], numbers, words, rng)
    keys = [*words, "a", "b", "c"]
    return [{}, *({k: rng.choice(inner) for k in rng.sample(keys, k=min(size, len(keys)))} for size in (1, 2, 3, 3))]


def make_calls(functions: list[ast.FunctionDef], tables: list[ast.stmt], given: list[Call], rng: random.Random) -> list[Call]:
    """Given calls first, then calls near the numbers and words that appear in the new and old code."""
    function = functions[0]
    a = function.args
    if a.vararg or a.kwarg:
        return given[:MAX_CALLS]
    numbers, words = constants(functions, tables)
    names = [p.arg for p in [*a.posonlyargs, *a.args]]
    defaults = dict(zip(names[len(names) - len(a.defaults) :], a.defaults, strict=True))
    defaults |= {p.arg: d for p, d in zip(a.kwonlyargs, a.kw_defaults, strict=True) if d is not None}
    pools, typed = {}, True
    for p in [*a.posonlyargs, *a.args, *a.kwonlyargs]:
        kind = kind_of(p.annotation)
        if kind is None and p.annotation is None:
            kind = guess(function, p.arg)
            default = defaults.get(p.arg)
            if kind is None and isinstance(default, ast.Constant) and type(default.value) in (int, float, str, bool):
                kind = type(default.value).__name__
            typed = False
        if kind is None:
            if p.arg in defaults:
                continue  # leave it at its default
            return given[:MAX_CALLS]
        pools[p.arg] = values(kind, numbers, words, rng)
    for name in list(pools):  # a skipped positional argument means the later ones must go by keyword
        rng.shuffle(pools[name])
    keyword_only = [p.arg for p in a.kwonlyargs]
    calls = list(given)
    if not pools:
        return calls[:MAX_CALLS] or ([] if names or keyword_only and not defaults else [Call(function.name, ())])
    for step in range(MAX_CALLS * 3):
        picked = {n: pool[step % len(pool)] if rng.random() < 0.5 else rng.choice(pool) for n, pool in pools.items()}
        args, kwargs, by_name = [], [], False
        for n in [*names, *keyword_only]:
            if n not in picked:
                by_name = True
            elif by_name or n in keyword_only:
                kwargs.append((n, repr(picked[n])))
            else:
                args.append(repr(picked[n]))
        if any(p.arg not in picked for p in a.posonlyargs):
            break
        calls.append(Call(function.name, tuple(args), tuple(kwargs), typed=typed))
    return list(dict.fromkeys(calls))[:MAX_CALLS]


def empty_argument(call: Call, function: ast.FunctionDef) -> str | None:
    """The name of the one argument that is empty or None, if there is exactly one."""
    names = [p.arg for p in [*function.args.posonlyargs, *function.args.args]]
    pairs = [*zip(names, call.args, strict=False), *call.kwargs]
    empty = [n for n, v in pairs if v in ("''", "[]", "{}", "None")]
    return empty[0] if len(empty) == 1 else None


SWAPS = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Add: ast.Sub, ast.Sub: ast.Add}
SIGNS = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!=", ast.Add: "+", ast.Sub: "-"}


def variants(function: ast.FunctionDef, needed: list[ast.stmt], rng: random.Random) -> list[tuple[str, str]]:
    """Copies of the needed statements with one small edit in the function, each with a description of the edit."""
    loops = {id(n) for w in ast.walk(function) if isinstance(w, ast.While) for n in ast.walk(w)}
    edits = []
    for index, node in enumerate(ast.walk(function)):
        if id(node) in loops:
            continue
        if isinstance(node, ast.Compare) and type(node.ops[0]) in SWAPS:
            old, new = SIGNS[type(node.ops[0])], SIGNS[SWAPS[type(node.ops[0])]]
            edits.append((index, "compare", f"line {node.lineno} had {new} instead of {old}"))
        elif isinstance(node, ast.BinOp) and type(node.op) in SWAPS:
            edits.append((index, "operator", f"line {node.lineno} had {SIGNS[SWAPS[type(node.op)]]} instead of {SIGNS[type(node.op)]}"))
        elif isinstance(node, ast.BoolOp):
            now, then = ("and", "or") if isinstance(node.op, ast.And) else ("or", "and")
            edits.append((index, "bool", f"line {node.lineno} had {then} instead of {now}"))
        elif isinstance(node, ast.Constant) and type(node.value) is int and node.value < 10**6:
            edits.append((index, "up", f"the {node.value} on line {node.lineno} were {node.value + 1}"))
            if node.value > 0:
                edits.append((index, "down", f"the {node.value} on line {node.lineno} were {node.value - 1}"))
        elif isinstance(node, ast.If):
            edits.append((index, "skip", f"the condition on line {node.lineno} were the other way round"))
    rng.shuffle(edits)
    result = []
    for index, kind, words in edits[:MAX_VARIANTS]:
        target = copy.deepcopy(function)
        node = next(n for i, n in enumerate(ast.walk(target)) if i == index)
        if kind == "compare":
            node.ops[0] = SWAPS[type(node.ops[0])]()
        elif kind == "operator":
            node.op = SWAPS[type(node.op)]()
        elif kind == "bool":
            node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        elif kind == "skip":
            node.test = ast.UnaryOp(ast.Not(), node.test)
        else:
            node.value += 1 if kind == "up" else -1
        changed = ast.Module([target if n is function else n for n in needed], [])
        result.append((ast.unparse(ast.fix_missing_locations(changed)), words))
    return result
