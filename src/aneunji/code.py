"""What the source says, read with ast: which functions changed, who calls them, which ones are safe to run."""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass, field
from pathlib import PurePosixPath

BUILTINS = set(
    """abs all any ascii bin bool bytes chr dict divmod enumerate filter float format frozenset hex int isinstance iter len list map max min next
    oct ord pow range repr reversed round set slice sorted str sum tuple zip
    ArithmeticError AssertionError AttributeError Exception IndexError KeyError LookupError NotImplementedError OSError OverflowError RuntimeError
    StopIteration TypeError UnicodeDecodeError UnicodeEncodeError UnicodeError ValueError ZeroDivisionError""".split()
)
METHODS = set(
    """capitalize casefold center count encode decode endswith expandtabs find format index isalnum isalpha isascii isdecimal isdigit isidentifier
    islower isnumeric isprintable isspace istitle isupper join ljust lower lstrip partition removeprefix removesuffix replace rfind rindex rjust
    rpartition rsplit rstrip split splitlines startswith strip swapcase title translate upper zfill
    append clear copy extend insert pop remove reverse sort get items keys setdefault update values add discard issubset issuperset isdisjoint
    is_integer bit_length hex search match fullmatch findall finditer sub subn fromkeys group groups groupdict start end span most_common elements""".split()
)
MODULES = {
    "math": set("""ceil floor sqrt pow log log2 log10 exp fabs fmod gcd lcm hypot isclose isfinite isinf isnan prod trunc comb perm factorial copysign lgamma gamma erf
        sin cos tan asin acos atan atan2 degrees radians dist fsum isqrt pi e tau inf""".split()),
    "re": set("compile escape findall finditer fullmatch match search split sub subn I IGNORECASE M MULTILINE S DOTALL X VERBOSE A ASCII".split()),
    "string": set("ascii_letters ascii_lowercase ascii_uppercase digits hexdigits octdigits punctuation whitespace capwords".split()),
    "itertools": set("accumulate chain combinations groupby islice permutations product takewhile dropwhile zip_longest pairwise repeat starmap".split()),
    "collections": {"Counter", "defaultdict", "OrderedDict", "deque"},
    "statistics": {"mean", "median", "fmean", "mode", "pstdev", "stdev", "median_low", "median_high"},
    "textwrap": {"dedent", "indent", "shorten", "wrap", "fill"},
    "json": {"dumps", "loads"},
    "unicodedata": {"normalize", "category", "combining", "east_asian_width", "name"},
}  # fmt: skip
NODES = (
    ast.arguments, ast.arg, ast.expr_context, ast.boolop, ast.operator, ast.unaryop, ast.cmpop, ast.keyword, ast.comprehension, ast.ExceptHandler,
    ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Return, ast.If, ast.For, ast.While, ast.Break, ast.Continue, ast.Pass, ast.Raise,
    ast.Try, ast.Assert, ast.BoolOp, ast.NamedExpr, ast.BinOp, ast.UnaryOp, ast.Lambda, ast.IfExp, ast.Dict, ast.Set, ast.List, ast.Tuple,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Compare, ast.Call, ast.FormattedValue, ast.JoinedStr, ast.Constant,
    ast.Attribute, ast.Subscript, ast.Starred, ast.Name, ast.Slice,
)  # fmt: skip
SET_METHODS = {"add", "discard", "remove", "update", "issubset", "issuperset", "isdisjoint"}
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


class NotRunnable(Exception):
    """Why a function is left out of the questions that need running."""


@dataclass
class Module:
    path: str
    source: str
    tree: ast.Module
    bound: dict[str, list[ast.AST]] = field(default_factory=dict)
    imports: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    odd: bool = False  # star imports, exec and the like: names cannot be trusted

    @property
    def functions(self) -> dict[str, ast.FunctionDef]:
        """Plain functions at the top level whose name is bound once."""
        return {n.name: n for n in self.tree.body if isinstance(n, ast.FunctionDef) and len(self.bound[n.name]) == 1}

    @property
    def dotted(self) -> str:
        parts = list(PurePosixPath(self.path).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        return ".".join(parts)


def parse(path: str, source: str) -> Module | None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    module = Module(path, source, tree)

    def bind(name: str, node: ast.AST) -> None:
        module.bound.setdefault(name, []).append(node)

    def visit(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bind(node.name, node)
            return
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    module.odd = True
                bind(alias.asname or alias.name.split(".")[0], node)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            bind(node.id, node)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bind(node.name, node)
        elif isinstance(node, ast.Lambda):
            return
        for child in ast.iter_child_nodes(node):
            visit(child)

    for node in tree.body:
        visit(node)
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname or "." not in alias.name:
                    module.imports[alias.asname or alias.name] = (alias.name, None)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                module.imports[alias.asname or alias.name] = (node.module, alias.name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Global):
            for name in node.names:
                bind(name, node)
        elif isinstance(node, ast.Name) and node.id in ("globals", "exec", "eval", "setattr", "vars"):
            module.odd = True
    return module


def without_docstring(function: ast.FunctionDef) -> str:
    body = function.body
    if ast.get_docstring(function, clean=False) is not None:
        body = body[1:]
    return ast.dump(ast.Module(body=[function.args, *body, *function.decorator_list, *([function.returns] if function.returns else [])], type_ignores=[]))


def changed_functions(old: Module | None, new: Module) -> dict[str, bool]:
    """Names of functions whose code differs, and whether they existed before. Comments and docstrings do not count."""
    before = old.functions if old else {}
    result = {}
    for name, function in new.functions.items():
        if name not in before:
            result[name] = False
        elif without_docstring(before[name]) != without_docstring(function):
            result[name] = True
    return result


def uncounted(old: Module | None, new: Module) -> int:
    """Top-level classes and async functions that are new or differ. The quiz does not cover them."""

    def dumps(module: Module | None) -> set[str]:
        return {ast.dump(n) for n in module.tree.body if isinstance(n, (ast.ClassDef, ast.AsyncFunctionDef))} if module else set()

    return len(dumps(new) - dumps(old))


# Functions that may be run


def local_names(function: ast.FunctionDef) -> set[str]:
    names = {a.arg for a in ast.walk(function) if isinstance(a, ast.arg)}
    names |= {n.id for n in ast.walk(function) if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)}
    return names | {n.name for n in ast.walk(function) if isinstance(n, ast.ExceptHandler) and n.name}


FIXED = (ast.Constant, ast.Tuple, ast.List, ast.Dict, ast.Set, ast.BinOp, ast.UnaryOp, ast.operator, ast.unaryop, ast.expr_context, ast.Name, ast.Call, ast.Attribute, ast.keyword)


def constant(module: Module, name: str, depth: int = 0) -> tuple[ast.expr, set[str], set[str], bool] | None:
    """The fixed value of a module-level name, the other constants and imports it needs, and whether it holds a set.

    Fixed means set once, from plain values or re.compile, and never changed in this module.
    """
    node = next((n for n in module.tree.body if name in assigned(n)), None)
    if node is None or node.value is None or len(module.bound[name]) != 1 or depth > 5:
        return None
    others, imports, calls = set(), set(), set()
    holds_set = any(isinstance(n, ast.Set) or isinstance(n, ast.Name) and n.id == "frozenset" for n in ast.walk(node.value))
    changeable = isinstance(node.value, (ast.List, ast.Dict, ast.Set)) or any(isinstance(n, (ast.List, ast.Dict, ast.Set)) for n in ast.walk(node.value))
    for part in ast.walk(node.value):
        if not isinstance(part, FIXED):
            return None
        if isinstance(part, ast.Call):
            called = ast.unparse(part.func)
            if called == "re.compile" and module.imports.get("re") == ("re", None) and len(module.bound["re"]) == 1:
                imports.add("re")
            elif called != "frozenset" or called in module.bound:
                return None
            calls |= {id(n) for n in ast.walk(part.func)}
    for part in ast.walk(node.value):
        if isinstance(part, ast.Attribute) and id(part) not in calls:
            if ast.unparse(part) not in {f"re.{flag}" for flag in ("I", "IGNORECASE", "M", "MULTILINE", "S", "DOTALL", "X", "VERBOSE", "A", "ASCII")} or "re" not in imports:
                return None
            calls |= {id(n) for n in ast.walk(part)}
        elif isinstance(part, ast.Name) and id(part) not in calls:
            inner = constant(module, part.id, depth + 1)
            if inner is None:
                return None
            others |= {part.id} | inner[1]
            imports |= inner[2]
            holds_set = holds_set or inner[3]
            changeable = changeable or isinstance(inner[0], (ast.List, ast.Dict, ast.Set))
    if changeable:
        parents = parent_map(module.tree)
        for use in ast.walk(module.tree):
            if isinstance(use, ast.Name) and use.id == name and isinstance(use.ctx, ast.Load) and not only_reads(use, parents):
                return None
    return node.value, others, imports, holds_set


def assigned(node: ast.stmt) -> list[str]:
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return [node.targets[0].id]
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return [node.target.id]
    return []


def only_reads(use: ast.Name, parents: dict[ast.AST, ast.AST]) -> bool:
    parent = parents[use]
    if isinstance(parent, ast.Subscript) and parent.value is use:
        above = parents[parent]  # TABLE[k] may hand out an inner list, so only allow it where the value is read
        return isinstance(parent.ctx, ast.Load) and not isinstance(above, (ast.Attribute, ast.Subscript, ast.Assign, ast.Return))
    if isinstance(parent, ast.Attribute):
        return parent.attr in {"get", "items", "keys", "values", "index", "count"} and isinstance(parents[parent], ast.Call)
    if isinstance(parent, ast.Compare):
        return True
    if isinstance(parent, (ast.For, ast.comprehension)):
        return parent.iter is use
    return isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) and parent.func.id in {"len", "sorted", "sum", "enumerate", "min", "max", "any", "all"}


def check_format(module: Module, receiver: ast.expr) -> None:
    """str.format can read attributes named inside its text, so the text must be known and must not name private ones."""
    if isinstance(receiver, ast.Name) and receiver.id in module.bound and (fixed := constant(module, receiver.id)):
        receiver = fixed[0]
    if not isinstance(receiver, ast.Constant) or "._" in str(receiver.value):
        raise NotRunnable("it uses .format on a text that is not fixed, or that names private attributes")


def check_defaults(function: ast.FunctionDef) -> None:
    """A default is made once and shared by all calls, so an iterator there would run out."""
    for default in filter(None, [*function.args.defaults, *function.args.kw_defaults]):
        for node in ast.walk(default):
            plain = isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("float", "frozenset", "tuple")
            if isinstance(node, ast.GeneratorExp) or isinstance(node, ast.Call) and not plain:
                raise NotRunnable("it has a default argument that is made by a call")


def parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}


def check_sets(function: ast.FunctionDef, set_names: set[str]) -> None:
    """The order of a set can differ between runs. Allow sets only where their order cannot show."""
    names = set(set_names)

    def is_set(node: ast.AST) -> bool:
        if isinstance(node, (ast.Set, ast.SetComp)):
            return True
        if isinstance(node, ast.Name):
            return node.id in names and isinstance(node.ctx, ast.Load)
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in ("set", "frozenset"):
                return True
            return isinstance(node.func, ast.Attribute) and node.func.attr == "copy" and is_set(node.func.value)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Sub, ast.BitAnd, ast.BitOr, ast.BitXor)):
            return any(is_set(s) or isinstance(s, ast.Call) and getattr(s.func, "attr", "") in ("keys", "items") for s in (node.left, node.right))
        return False

    size = -1
    while size != len(names):
        size = len(names)
        for node in ast.walk(function):
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.AugAssign)) and node.value is not None and is_set(node.value):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names |= {t.id for t in targets if isinstance(t, ast.Name)}
    parents = parent_map(function)
    for node in ast.walk(function):
        if isinstance(node, ast.Name) and node.id in ("set", "frozenset"):
            above = parents[node]
            if not (isinstance(above, ast.Call) and (above.func is node or getattr(above.func, "id", "") == "isinstance")):
                raise NotRunnable("it depends on the order of a set")
        if not is_set(node):
            continue
        above = parents[node]
        fine = (
            isinstance(above, (ast.Compare, ast.If, ast.While, ast.BinOp, ast.Expr))
            or isinstance(above, ast.UnaryOp) and isinstance(above.op, ast.Not)
            or isinstance(above, (ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.AugAssign))
            and all(isinstance(t, ast.Name) for t in getattr(above, "targets", [getattr(above, "target", None)]))
            or isinstance(above, ast.Attribute) and above.attr in SET_METHODS | {"copy"}
            or isinstance(above, ast.Call) and not above.keywords and getattr(above.func, "id", "") in ("len", "sorted", "bool", "set", "frozenset")
            or isinstance(above, ast.Call) and getattr(above.func, "attr", "") in SET_METHODS and is_set(above.func.value)
        )
        if not fine:
            raise NotRunnable("it depends on the order of a set")


def program(module: Module, name: str) -> dict:
    """Everything needed to run one function without importing its module, or NotRunnable with the reason."""
    if module.odd:
        raise NotRunnable("its file uses a star import, eval, exec or similar")
    keep: set[str] = set()
    imports: list[tuple[str, str, str | None]] = []
    waiting = [name]
    while waiting:
        current = waiting.pop()
        if current in keep:
            continue
        keep.add(current)
        function = module.functions.get(current)
        if function is None:
            raise NotRunnable(f"{current} is not a plain function defined once")
        if function.decorator_list:
            raise NotRunnable("it has a decorator")
        locals_ = local_names(function)
        if any(n.startswith("__") for n in locals_):
            raise NotRunnable("it has a local name with two underscores")
        if shadowed := locals_ & module.bound.keys():
            raise NotRunnable(f"{min(shadowed)} is both a local and a module name")
        parents = parent_map(function)
        set_names: set[str] = set()
        skip = {id(n) for part in ast.walk(function) for a in ("annotation", "returns") if getattr(part, a, None) for n in ast.walk(getattr(part, a))}
        for node in ast.walk(function):
            if node is function or id(node) in skip:
                continue
            if not isinstance(node, NODES):
                raise NotRunnable(f"it uses {type(node).__name__}, which is not on the list of things that are safe to run")
            if isinstance(node, ast.Attribute):
                if not isinstance(node.ctx, ast.Load):
                    raise NotRunnable("it changes an attribute")
                if isinstance(node.value, ast.Name) and node.value.id not in locals_ and module.imports.get(node.value.id, ("", ""))[1] is None:
                    source = module.imports[node.value.id][0]
                    if node.attr not in MODULES.get(source, ()):
                        raise NotRunnable(f"it uses {source}.{node.attr}")
                elif node.attr not in METHODS:
                    raise NotRunnable(f"it uses .{node.attr}")
                elif node.attr == "format":
                    check_format(module, node.value)
            elif isinstance(node, ast.Compare):
                for op, right in zip(node.ops, node.comparators, strict=True):
                    if isinstance(op, (ast.Is, ast.IsNot)) and not (isinstance(right, ast.Constant) and right.value in (None, True, False)):
                        raise NotRunnable("it compares with 'is'")
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id not in locals_:
                used = node.id
                if used not in module.bound:
                    if used not in BUILTINS:
                        raise NotRunnable(f"it uses {used}")
                elif len(module.bound[used]) != 1:
                    raise NotRunnable(f"{used} is set more than once")
                elif used in module.functions:
                    waiting.append(used)
                elif used in module.imports:
                    source, attribute = module.imports[used]
                    whole = isinstance(parents[node], ast.Attribute)
                    if source not in MODULES or (attribute is None and not whole) or (attribute and attribute not in MODULES[source]):
                        raise NotRunnable(f"it uses {used} from {source}")
                    if (used, source, attribute) not in imports:
                        imports.append((used, source, attribute))
                else:
                    fixed = constant(module, used)
                    if fixed is None:
                        raise NotRunnable(f"it uses {used}, which is not a fixed value")
                    _, others, needed, holds_set = fixed
                    if holds_set:
                        set_names.add(used)
                    keep |= {used, *others}
                    imports += [(n, n, None) for n in needed if (n, n, None) not in imports]
        check_sets(function, set_names)
        check_defaults(function)
    return {"source": module.source, "keep": sorted(keep), "imports": imports, "name": name, "builtins": sorted(BUILTINS)}


# Who calls a function


@dataclass(frozen=True)
class Unit:
    """A function or method somewhere in the project."""

    path: str
    name: str
    line: int

    @property
    def label(self) -> str:
        return f"{self.name} in {self.path}"


def units(module: Module) -> list[tuple[Unit, ast.AST]]:
    found = []
    for node in module.tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found.append((Unit(module.path, node.name, node.lineno), node))
        elif isinstance(node, ast.ClassDef):
            for inner in node.body:
                if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    found.append((Unit(module.path, f"{node.name}.{inner.name}", inner.lineno), inner))
    return found


def matches(imported: str, module: Module, packages: set[str], relative: bool = False) -> bool:
    """Whether an import of this name may mean this file."""
    if not relative and imported.split(".")[0] in sys.stdlib_module_names:
        return False  # `import json` is the standard library, also when the project has an app/json.py
    if module.dotted == imported:
        return True
    above = module.dotted.removesuffix("." + imported)  # such as src, but a package would have to be named in the import
    return above != module.dotted and (relative or above not in packages)


def own_nodes(function: ast.AST) -> list[ast.AST]:
    """The nodes of a function without those of functions and classes defined inside it, which run on their own."""
    found, waiting = [], [function]
    while waiting:
        node = waiting.pop(0)
        found.append(node)
        waiting += [n for n in ast.iter_child_nodes(node) if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    return found


def callers(modules: dict[str, Module], target: Module, name: str) -> tuple[list[tuple[Unit, int]], list[Unit]]:
    """Functions that certainly call target.name, with the line, and functions that never mention the name at all.

    Anything in between, such as a method of the same name or a re-export, is in neither list.
    """
    certain, never = [], []
    aliases = other_names(modules, name)
    packages = {m.dotted for m in modules.values() if m.path.endswith("__init__.py")}

    def is_target(imported: str, relative: bool = False) -> bool:
        return matches(imported, target, packages, relative) and sum(matches(imported, m, packages, relative) for m in modules.values()) == 1

    for module in modules.values():
        if not any(n in module.source for n in aliases):  # a quick look first: walking every file is slow in a large project
            never += [unit for unit, _ in units(module) if unit.name.split(".")[-1] != name]
            continue
        direct: set[str] = set()  # names that are the function
        through: set[str] = set()  # names of the module that holds it
        if module.path == target.path:
            direct.add(name)
        for node in module.tree.body:
            if isinstance(node, ast.ImportFrom) and node.module:
                full = node.module
                if is_target(full, node.level > 0):
                    direct |= {a.asname or a.name for a in node.names if a.name == name}
                for a in node.names:
                    whole = f"{full}.{a.name}"
                    if is_target(whole, node.level > 0):
                        through.add(a.asname or a.name)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    if is_target(a.name) and (a.asname or "." not in a.name):
                        through.add(a.asname or a.name)
        direct = {n for n in direct if len(module.bound.get(n, [])) == 1}
        through = {n for n in through if len(module.bound.get(n, [])) == 1}
        for unit, node in units(module):
            if unit.name.split(".")[-1] == name:  # itself, or another one with the same name
                continue
            if not mentions(node, aliases):
                never.append(unit)
                continue
            hidden = local_names(node) | {n.name for n in ast.walk(node) if n is not node and isinstance(n, (ast.FunctionDef, ast.ClassDef))}
            hidden |= {(a.asname or a.name) for n in ast.walk(node) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
            line = None
            for call in own_nodes(node):
                if isinstance(call, ast.Call):
                    f = call.func
                    if isinstance(f, ast.Name) and f.id in direct - hidden:
                        line = line or call.lineno
                    elif isinstance(f, ast.Attribute) and f.attr == name and isinstance(f.value, ast.Name) and f.value.id in through - hidden:
                        line = line or call.lineno
            if line:
                certain.append((unit, line))
    return certain, never


def other_names(modules: dict[str, Module], name: str) -> set[str]:
    """The name and every module-level name that may stand for it, such as `pay = fee` or `import fee as pay`."""
    names, size = {name}, 0
    while size != len(names):
        size = len(names)
        for module in modules.values():
            if not any(n in module.source for n in names):
                continue
            for node in ast.walk(module.tree):
                if isinstance(node, ast.ImportFrom):
                    names |= {a.asname for a in node.names if a.name in names and a.asname}
            for node in module.tree.body:
                if not isinstance(node, (*SCOPES, ast.Import, ast.ImportFrom)) and mentions(node, names):
                    names |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    return names


def mentions(node: ast.AST, names: set[str]) -> bool:
    for part in ast.walk(node):
        if isinstance(part, ast.Name) and part.id in names or isinstance(part, ast.Attribute) and part.attr in names:
            return True
        if isinstance(part, ast.alias) and (part.name in names or part.asname in names):
            return True
        if isinstance(part, ast.Constant) and isinstance(part.value, str) and any(n in part.value for n in names):
            return True
    return False
