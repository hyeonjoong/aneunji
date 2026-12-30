"""Runs in its own process. Reads programs and calls as JSON on stdin, writes one JSON line per call.

The parent has already checked that the programs only use a short list of harmless names (see code.py).
"""

import ast
import builtins
import importlib
import json
import sys

MAX_REPR = 400


def strip_annotations(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.arg):
            node.annotation = None
        elif isinstance(node, ast.FunctionDef):
            node.returns = None
    return tree


def prepare(program):
    """Compile only the functions and constants the target needs. The module itself is never imported."""
    keep = set(program["keep"])
    body = []
    for node in ast.parse(program["source"]).body:
        name = getattr(node, "name", None)
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name = node.target.id
            node.annotation = ast.copy_location(ast.Constant(None), node.annotation)
        if name in keep:
            body.append(node)
    tree = strip_annotations(ast.Module(body=body, type_ignores=[]))
    names = {"__builtins__": {n: getattr(builtins, n) for n in program["builtins"]}, "__name__": "quiz"}
    for alias, module, attr in program["imports"]:
        loaded = importlib.import_module(module)
        names[alias] = getattr(loaded, attr) if attr else loaded
    return compile(tree, "<quiz>", "exec"), names


def state(namespace, keep):
    """Constants and default arguments as text. A call that changes them would answer differently the next time."""
    values = [namespace[name] for name in keep]
    return repr([(v.__defaults__, v.__kwdefaults__) if hasattr(v, "__defaults__") else v for v in values])


def call(code, names, target, args, kwargs, keep):
    namespace = dict(names)
    exec(code, namespace)  # fresh for every call, so nothing carries over
    function = namespace[target]
    before = state(namespace, keep)
    seen = {"line": None}

    def trace(frame, event, _arg):
        if frame.f_code is not function.__code__ or seen.get("frame") not in (None, frame):
            return None
        seen["frame"] = frame

        def local(inner, kind, _value):
            if kind == "return":
                seen["line"] = inner.f_lineno
            return local

        return local

    args = [ast.literal_eval(a) for a in args]
    kwargs = {k: ast.literal_eval(v) for k, v in kwargs.items()}
    sys.settrace(trace)
    try:
        value = function(*args, **kwargs)
    except Exception as error:
        sys.settrace(None)
        if state(namespace, keep) != before:
            return {"skip": "state"}
        kinds = [kind.__name__ for kind in type(error).__mro__]
        return {"raises": type(error).__name__, "line": seen["line"], "kinds": kinds, "message": str(error)[:MAX_REPR]}
    finally:
        sys.settrace(None)
    if state(namespace, keep) != before:
        return {"skip": "state"}
    text = repr(value)
    if len(text) > MAX_REPR:
        return {"skip": "long"}
    return {"value": text, "line": seen["line"]}


def limit_memory():
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))
    except (ImportError, ValueError, OSError):
        pass  # Windows and some macOS versions: only the time limit applies


def main():
    limit_memory()
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    work = json.loads(sys.stdin.read())
    ready = {}
    for index, args, kwargs in work["jobs"]:
        program = work["programs"][index]
        try:
            if index not in ready:
                ready[index] = prepare(program)
            code, names = ready[index]
            result = call(code, names, program["name"], args, kwargs, program["keep"])
        except Exception as error:
            result = {"skip": type(error).__name__}
        print(json.dumps(result), flush=True)


main()
