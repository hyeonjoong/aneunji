"""The marked answer must be right and every other option wrong, compared with really importing and calling the module."""

import importlib.util
import itertools
import math
import os
import random
import re

import pytest

from aneunji import git, inputs
from aneunji.questions import build

ROUNDS = int(os.environ.get("ANEUNJI_FUZZ", "12"))
counter = itertools.count()


def load(folder, source):
    path = folder / f"invented_{next(counter)}.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def really(module, call):
    """What the imported module does, written the way an option is written."""
    try:
        return repr(eval(call, vars(module)))
    except Exception as error:
        return f"raises {type(error).__name__}"


def equal(a, b):
    if a.startswith("raises") or b.startswith("raises"):
        return a == b
    x, y = eval(a), eval(b)
    return x == y or isinstance(x, (int, float)) and isinstance(y, (int, float)) and math.isclose(x, y, rel_tol=1e-6)


def check(question, old, new):
    """Raise AssertionError when the marked option is wrong or another option is right."""
    options = [o.text for o in question.options]
    assert 3 <= len(options) <= 4 and len(set(options)) == len(options)
    right = options[question.answer]
    others = [o for i, o in enumerate(options) if i != question.answer]
    if question.kind in ("returns", "empty", "yours"):
        call = question.prompt.split("\n", 1)[1]
        truth = really(new, call)
        assert right == truth, (call, right, truth)
        assert not any(equal(o, truth) for o in others), (call, options)
        for option in question.options:
            if option.note == "This is what the old version did.":
                assert equal(option.text, really(old, call))
            if match := re.fullmatch(r"This is the result of (.*)\.", option.note, re.DOTALL):
                assert equal(option.text, really(new, match[1]))
    elif question.kind == "changed":
        assert really(old, right) != really(new, right)
        assert all(really(old, o) == really(new, o) for o in others), options
    elif question.kind == "raises":
        assert really(new, right).startswith("raises")
        assert not any(really(new, o).startswith("raises") for o in others)
    elif question.kind == "which":
        value = question.prompt.split()[-1].rstrip("?")
        assert really(new, right) == value
        assert not any(really(new, o) == value for o in others)
    else:
        assert question.kind in ("callers", "touched", "default"), question.kind
        if question.kind == "callers":
            calls = {n: b for n, b in re.findall(r"def (\w+)\(.*?\n((?:    .*\n|\n)*)", new.source)}
            name = question.function
            assert f"{name}(" in calls[right.split()[0]]
            assert not any(f"{name}(" in calls[o.split()[0]] for o in others)
        if question.kind == "touched":
            for option in options:
                bodies = [re.search(rf"def {option}\(.*?(?=\ndef |\Z)", m.source, re.DOTALL)[0].strip() for m in (old, new)]
                assert (bodies[0] != bodies[1]) == (option == right)


def invent(rng):
    """A random module and a version of it with small edits."""
    n = lambda: rng.choice([0, 1, 2, 3, 5, 10, 12, 50, 100])  # noqa: E731
    op = lambda: rng.choice(["<", "<=", ">", ">=", "==", "!="])  # noqa: E731
    word = lambda: rng.choice(["gold", "basic", "x", "ab", "Seoul"])  # noqa: E731
    sign = lambda: rng.choice(["+", "-", "*"])  # noqa: E731
    helpers = f"""
import math
import re
from collections import Counter
TABLE = {{"gold": {n()}, "basic": {n()}, "x": {n()}}}
WORDS = {{"gold", "x", "Seoul"}}
LIMIT = {n()}
TWICE = LIMIT * 2
LETTERS = re.compile(r"[a-m]+", re.I)
KNOWN = frozenset(["gold", "ab"])


def helper(v: int) -> int:
    return v {sign()} {n()}
"""
    bodies = [
        lambda: ("a: int, b: int", "int", f"if a {op()} {n()}:\n        return a {sign()} b\n    return helper(b) {sign()} {n()}"),
        lambda: ("a: int, b: int = 3", "int", f"if b {op()} LIMIT:\n        raise ValueError('no')\n    return a // b"),
        lambda: ("s: str", "str", f"if s.lower() {op()} {word()!r}:\n        return s.strip().title()\n    return s[{n()}:] + {word()!r}"),
        lambda: ("s: str, n: int", "str", "return s[n] if n < len(s) else s[-1]"),
        lambda: ("xs: list[int]", "int", f"best = {n()}\n    for x in xs:\n        if x {op()} {n()}:\n            best {sign()}= x\n    return best"),
        lambda: ("xs: list[int]", "list", "seen = set()\n"
                 f"    out = []\n    for x in xs:\n        if x in seen or x {op()} {n()}:\n            continue\n        seen.add(x)\n        out.append(x {sign()} 1)\n    return out"),
        lambda: ("xs: list[str]", "list", f"return sorted(set(x.upper() for x in xs)){rng.choice(['', '[1:]', '[::-1]'])}"),
        lambda: ("xs: list[str]", "list", "return list(set(xs))"),  # depends on set order, so it must never be asked
        lambda: ("xs: list[float]", "float", f"return round(sum(xs) / len(xs), {rng.choice([0, 1, 2])})"),
        lambda: ("key: str, by: int = 2", "int", f"return TABLE.get(key, {n()}) {sign()} by"),
        lambda: ("key: str", "bool", f"return key in WORDS {rng.choice(['and', 'or'])} len(key) {op()} {n()}"),
        lambda: ("a: int, b: bool", "bool", f"return a {op()} {n()} and not b"),
        lambda: ("d: dict[str, int]", "dict", f"return {{k: v {sign()} {n()} for k, v in d.items() if v {op()} {n()}}}"),
        lambda: ("d: dict[str, int], key: str", "int", "return d[key]"),
        lambda: ("x: float", "float", f"return math.floor(x {sign()} {n()}) {sign()} 0.5"),
        lambda: ("s: str | None", "int", f"if s is None:\n        return {n()}\n    return len(re.findall(r'[a-z]', s)) {sign()} {n()}"),
        lambda: ("s: str", "str", f"return LETTERS.sub({word()!r}, s) if s not in KNOWN else s * {n()}"),
        lambda: ("a: int", "int", f"return a {sign()} TWICE"),
        lambda: ("s: str", "list", "return [k for k in KNOWN if k != s]"),  # set order again
        lambda: ("s: str", "dict", f"return dict(Counter(s).most_common({n()}))"),
        lambda: ("n: int", "int", f"while n > {n()}:\n        n //= 2\n    return n"),
        lambda: ("a, b", "int", f"if a {op()} {n()}:\n        a = b\n    return a - b" if rng.random() < 0.5 else f"return a + 1 if b == {n()} else a - 1"),
        lambda: ("xs: list[int], *, step: int = 2", "list", f"return [x for i, x in enumerate(xs) if i % step {op()} 1]"),
        lambda: ("xs: list[int], extra: list[int]", "list", "xs.append(len(extra))\n    xs.extend(extra)\n    return xs"),
        lambda: ("a: int", "str", f"return f'{{a:>{rng.choice([2, 4])}}}|{{a {sign()} 1}}'"),
    ]
    old, new = helpers, helpers
    for index, make in enumerate(rng.sample(bodies, k=5)):
        args, returns, body = make()
        state = rng.getstate()
        after = make()[2] if rng.random() < 0.7 else body
        rng.setstate(state)
        rng.random()
        old += f"\n\ndef f{index}({args}) -> {returns}:\n    {body}\n"
        new += f"\n\ndef f{index}({args}) -> {returns}:\n    {after}\n"
    tail = "\n\ndef uses(v: int) -> int:\n    return helper(v)\n\n\ndef caller(q):\n    return f0(*q)\n\n\ndef plain(q):\n    return q\n"
    return old + tail, new + tail


@pytest.mark.parametrize("seed", range(ROUNDS))
def test_every_marked_answer_against_the_real_module(seed, tmp_path):
    rng = random.Random(seed)
    before, after = invent(rng)
    old, new = load(tmp_path, before), load(tmp_path, after)
    old.source, new.source = before, after
    project = git.Project([git.Change("shop.py", before, after)], {"shop.py": after}, 0, "old")
    quiz = build(project, run=True, count=99, rng=rng)
    for question in quiz.questions:
        assert not re.search(rf"def {question.function}\(.*\n    return list\(set", after)
        check(question, old, new)
    if out := os.environ.get("ANEUNJI_FUZZ_LOG"):
        with open(f"{out}-{os.getpid()}", "a", encoding="utf-8") as log:
            log.write("".join(f"{q.kind}\n" for q in quiz.questions))


def shop(old, new, calls=(), seed=1):
    project = git.Project([git.Change("shop.py", old, new)], {"shop.py": new}, 0, "old")
    return build(project, run=True, count=99, calls=[inputs.Call("f", c, given=True) for c in calls], rng=random.Random(seed))


@pytest.mark.parametrize(
    "source",
    [
        "def f(x: int, acc=[]):\n    acc.append(x)\n    return acc\n",
        "def f(x: int, cache={}):\n    return cache.setdefault('k', x)\n",
        "def f(x: int, it=iter([1, 2, 3])):\n    return next(it) + x\n",
        "GROUPS = {'a': []}\ndef f(x: int):\n    GROUPS.get('a').append(x)\n    return len(GROUPS['a']) + x\n",
        "GROUPS = {'a': []}\ndef add(v, x):\n    v.append(x)\n    return len(v)\ndef f(x: int):\n    return add(GROUPS['a'], x) + x\n",
    ],
)
def test_functions_that_remember_earlier_calls_are_not_asked(source):
    quiz = shop(source, source.replace("x: int", "x: int, y: int = 0"))
    assert not [q for q in quiz.questions if q.function == "f" and q.kind != "default"]
    assert any(name.startswith("f (") and "not run" in why for name, why in quiz.left_out)


def test_a_mutable_default_that_is_only_read_is_still_asked():
    new = "def f(x: int, extra=[1, 2]):\n    return x + len(extra)\n"
    quiz = shop(new.replace("+ len", "- len"), new, [("5",)])
    assert quiz.questions[0].kind == "yours" and "f(5) returns 7. Before this change it returned 3." == quiz.questions[0].why


def test_a_parent_of_the_raised_error_is_not_a_wrong_option():
    new = "import json\ndef f(s: str):\n    return json.loads(s)\n"
    for seed in range(5):
        first = shop(None, new, [("'{'",)], seed).questions[0]
        assert first.options[first.answer].text == "raises JSONDecodeError"
        assert "raises ValueError" not in [o.text for o in first.options]


def test_a_call_whose_error_message_changed_is_not_called_the_same():
    old = "def f(n: int):\n    if n < 0:\n        raise ValueError('low')\n    return n if n > 3 else 0\n"
    for seed in range(8):
        for q in shop(old, old.replace("low", "negative").replace("n > 3", "n > 2"), seed=seed).questions:
            if q.kind == "changed":
                assert q.options[q.answer].text == "f(3)"
                assert not any("(-" in o.text for o in q.options)


def test_changed_return_annotation_is_not_listed_as_unchanged():
    old = "".join(f"def {n}(q):\n    return q\n\n" for n in "abcd") + "def f(q) -> int:\n    return q\n"
    quiz = shop(old, old.replace("-> int", "-> str").replace("def a(q):\n    return q", "def a(q):\n    return -q"))
    touched = next(q for q in quiz.questions if q.kind == "touched")
    assert "f" not in [o.text for i, o in enumerate(touched.options) if i != touched.answer]
