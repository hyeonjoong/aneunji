"""Turn a change into questions whose marked answer and wrong options have both been checked."""

from __future__ import annotations

import ast
import random
import textwrap
import time
from collections import Counter
from dataclasses import dataclass, field

from . import code, inputs, mutate, sandbox
from .git import Project
from .sandbox import Outcome

MAX_OPTIONS = 4
MIN_OPTIONS = 3
MAX_FUNCTIONS = 12
RUN_BUDGET = 60  # seconds for all functions together, checked before each one
# Lower comes first when choosing.
ORDER = {"yours": 0, "changed": 1, "tests": 2, "returns": 3, "raises": 4, "empty": 5, "callers": 6, "which": 7, "default": 8, "touched": 9}


@dataclass
class Option:
    text: str
    note: str = ""


@dataclass
class Question:
    kind: str
    prompt: str
    options: list[Option]
    answer: int
    why: str
    path: str
    line: int
    function: str
    about: str = ""  # path:line of the changed function
    code: list[tuple[int, str]] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)


@dataclass
class Quiz:
    questions: list[Question]
    changed: int
    asked_about: int
    left_out: list[tuple[str, str]]  # function, reason
    notes: list[str]


@dataclass
class Subject:
    """One changed function with everything that was run for it."""

    module: code.Module
    node: ast.FunctionDef
    old_module: code.Module | None
    existed: bool
    calls: list[inputs.Call] = field(default_factory=list)
    new: dict[inputs.Call, Outcome] = field(default_factory=dict)
    old: dict[inputs.Call, Outcome] = field(default_factory=dict)
    edits: list[tuple[str, dict[inputs.Call, Outcome]]] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.node.name

    @property
    def place(self) -> str:
        return f"{self.module.path}:{self.node.lineno}"


def did(outcome: Outcome) -> str:
    return outcome.text if outcome.raises else f"returns {outcome.text}"


def shuffled(rng: random.Random, right: Option, wrong: list[Option]) -> tuple[list[Option], int]:
    options = [right, *wrong[: MAX_OPTIONS - 1]]
    rng.shuffle(options)
    return options, next(i for i, o in enumerate(options) if o is right)


def excerpt(source: str, start: int, end: int, line: int, room: int = 40) -> list[tuple[int, str]]:
    lines = source.split("\n")
    if end - start + 1 > room:
        start = max(start, min(line - room // 2, end - room + 1))
        end = start + room - 1
    return [(n, lines[n - 1]) for n in range(start, min(end, len(lines)) + 1)]


def question(rng, subject: Subject, kind: str, prompt: str, right: Option, wrong: list[Option], why: str, line: int | None, calls=()) -> Question | None:
    if len(wrong) + 1 < MIN_OPTIONS:
        return None
    options, answer = shuffled(rng, right, wrong)
    node = subject.node
    line = line or node.lineno
    start, end = (node.lineno, node.end_lineno) if node.lineno <= line <= node.end_lineno else (max(1, line - 5), line + 5)
    lines = excerpt(subject.module.source, start, end, line)
    return Question(kind, prompt, options, answer, why, subject.module.path, line, subject.name, subject.place, lines, [c.text for c in calls])


# Running


def run_subject(subject: Subject, given: list[inputs.Call], trees: list[ast.AST], rng: random.Random) -> None:
    """Fill in what the new version, the old version and small edits of the new version do. Raises NotRunnable."""
    name = subject.name
    programs = [code.program(subject.module, name)]
    older = subject.old_module.functions.get(name) if subject.existed else None
    if older:
        try:
            programs.append(code.program(subject.old_module, name))
        except code.NotRunnable:
            older = None
    keep = set(programs[0]["keep"])
    tables = [n for n in subject.module.tree.body if set(code.assigned(n)) & keep]
    needed = [n for n in subject.module.tree.body if n in tables or isinstance(n, ast.FunctionDef) and n.name in keep]
    sources = [subject.node, *([older] if older else [])]
    subject.calls = inputs.make_calls(sources, tables, list(dict.fromkeys([*given, *inputs.calls_in(trees, name)])), rng)
    if not subject.calls:
        raise code.NotRunnable("no suitable inputs: its arguments have no simple types")
    descriptions = []
    for source, words in inputs.variants(subject.node, needed, rng):
        programs.append(programs[0] | {"source": source})
        descriptions.append(words)
    jobs = [(p, list(c.args), dict(c.kwargs)) for p in range(len(programs)) for c in subject.calls]
    results = sandbox.run(programs, jobs)
    size = len(subject.calls)
    did_what = []
    for p in range(len(programs)):
        rows = zip(subject.calls, results[p * size : (p + 1) * size], strict=True)
        did_what.append({c: r for c, r in rows if r is not None})
    subject.new = {c: r for c, r in did_what[0].items() if c.given or c.typed or r.raises not in ("TypeError", "AttributeError")}
    if older:
        subject.old = did_what[1]
    subject.edits = list(zip(descriptions, did_what[2 if older else 1 :], strict=True))
    if not subject.new:
        raise code.NotRunnable("no call gave a plain, repeatable result in time")


def wrong_results(subject: Subject, call: inputs.Call, rng: random.Random) -> list[Option]:
    """Results that are certainly not the result of this call, most believable first."""
    right = subject.new[call]
    taken = [right]
    options: list[Option] = []

    def offer(outcome: Outcome | None, note: str) -> None:
        if outcome and len(outcome.text) <= 80 and not any(outcome.same_as(t) for t in taken):
            taken.append(outcome)
            options.append(Option(outcome.text, note))

    if old := subject.old.get(call):
        offer(old, "This is what the old version did.")
    for words, table in subject.edits:
        offer(table.get(call), f"This would be right if {words}.")
    others = [c for c in subject.new if c != call]
    rng.shuffle(others)
    for other in others:
        # A neighbour's result only misleads fairly when it looks like the right one.
        same_kind = right.raises or subject.new[other].raises or type(ast.literal_eval(right.value)) is type(ast.literal_eval(subject.new[other].value))
        if same_kind:
            offer(subject.new[other], f"This is the result of {other.text}.")
    if right.value is not None:
        value = ast.literal_eval(right.value)
        if type(value) in (int, float):
            for near in (value + 1, value - 1):
                offer(Outcome(value=repr(near)), "Close, but the code does not give this.")
    return options


def is_bool(outcome: Outcome) -> bool:
    return outcome.value in ("True", "False")


def ask_result(subject: Subject, call: inputs.Call, kind: str, rng: random.Random) -> Question | None:
    right = subject.new[call]
    if len(right.text) > 80:
        return None
    if kind == "empty":
        empty = inputs.empty_argument(call, subject.node)
        state = "None" if "None" in [*call.args, *(v for _, v in call.kwargs)] else "empty"
        prompt = f"What happens when {empty} is {state}?\n{call.text}"
    else:
        prompt = f"What does this call do now?\n{call.text}"
    why = f"{call.text} {did(right)}."
    old = subject.old.get(call)
    if old and not old.same_as(right):
        why += f" Before this change it {'raised ' + old.raises if old.raises else 'returned ' + old.text}."
    wrong = wrong_results(subject, call, rng)
    if kind == "yours":  # a person asked for this call, so fill up with plain guesses if need be
        for guess in (Outcome(value="None"), Outcome(raises="TypeError"), Outcome(raises="ValueError")):
            if len(wrong) + 1 < MIN_OPTIONS and not guess.same_as(right) and guess.text not in [o.text for o in wrong]:
                wrong.append(Option(guess.text, "The code does not do this."))
    return question(rng, subject, kind, prompt, Option(right.text), wrong, why, right.line, [call])


def first(items):
    return next((i for i in items if i), None)


def run_questions(subject: Subject, mine: list[inputs.Call], rng: random.Random) -> list[Question]:
    found: list[Question | None] = []
    used: set[str] = set()

    def keep(q: Question | None) -> None:
        if q:
            used.update(q.calls)
            found.append(q)

    def free() -> list[inputs.Call]:
        calls = [c for c in subject.new if c.text not in used and len(c.text) <= 90]
        rng.shuffle(calls)
        return sorted(calls, key=lambda c: (not c.given, len(c.text) // 12))

    for call in mine:
        if call in subject.new:
            keep(ask_result(subject, call, "yours", rng))

    both = [c for c in free() if c in subject.old]
    differ = [c for c in both if not subject.new[c].same_as(subject.old[c])]
    same = [c for c in both if (subject.new[c].text, subject.new[c].message) == (subject.old[c].text, subject.old[c].message)]
    if differ and len(same) >= 2:
        call = differ[0]
        same.sort(key=lambda c: -sum(a == b for a, b in zip(c.args, call.args, strict=False)))  # close neighbours are harder to rule out
        kept = [Option(c.text, f"Both versions: {did(subject.new[c])}.") for c in same[: MAX_OPTIONS - 1]]
        why = f"{call.text}: the old version {past(subject.old[call])}, the new one {did(subject.new[call])}. The other calls give the same result in both."
        line = subject.new[call].line
        prompt = f"Which call to {subject.name} gives a different result after this change?"
        keep(question(rng, subject, "changed", prompt, Option(call.text), kept, why, line, [call, *same[: MAX_OPTIONS - 1]]))

    calls = free()
    ranked = sorted((c for c in calls if not is_bool(subject.new[c])), key=lambda c: subject.old.get(c, subject.new[c]).same_as(subject.new[c]))
    ranked = [c for c in ranked if not inputs.empty_argument(c, subject.node)]
    keep(first(ask_result(subject, c, "returns", rng) for c in ranked[:8]))

    calls = free()
    bad = [c for c in calls if subject.new[c].raises]
    good = [c for c in calls if not subject.new[c].raises]
    if bad and len(good) >= 2:
        call, fine = bad[0], good[: MAX_OPTIONS - 1]
        raised = subject.new[call]
        options = [Option(c.text, f"This {did(subject.new[c])}.") for c in fine]
        prompt = f"Which call to {subject.name} raises an error?"
        keep(question(rng, subject, "raises", prompt, Option(call.text), options, f"{call.text} {did(raised)}.", raised.line, [call, *fine]))

    calls = [c for c in free() if inputs.empty_argument(c, subject.node) and not is_bool(subject.new[c])]
    keep(first(ask_result(subject, c, "empty", rng) for c in calls[:8]))

    calls = [c for c in free() if is_bool(subject.new[c])]
    counts = Counter(subject.new[c].value for c in calls)
    for value in rng.sample(["True", "False"], k=2):
        if counts[value] and sum(counts.values()) - counts[value] >= 2:
            call = next(c for c in calls if subject.new[c].value == value)
            rest = [c for c in calls if subject.new[c].value != value][: MAX_OPTIONS - 1]
            options = [Option(c.text, f"This {did(subject.new[c])}.") for c in rest]
            prompt = f"Which call to {subject.name} returns {value}?"
            keep(question(rng, subject, "which", prompt, Option(call.text), options, f"{call.text} returns {value}.", subject.new[call].line, [call, *rest]))
            break
    return [q for q in found if q]


def past(outcome: Outcome) -> str:
    return f"raised {outcome.raises}" if outcome.raises else f"returned {outcome.text}"


# Reading only


def ask_callers(subject: Subject, modules: dict[str, code.Module], rng: random.Random) -> Question | None:
    certain, never = code.callers(modules, subject.module, subject.name)
    if not certain:
        return None
    certain.sort(key=lambda pair: (is_test(pair[0].path), pair[0].path, pair[1]))
    unit, line = certain[0]
    near = {u.path for u, _ in certain} | {subject.module.path}
    rng.shuffle(never)
    labels = {u.label for u, _ in certain}
    never = [u for u in never if u.label not in labels]
    never.sort(key=lambda u: (u.path != unit.path, u.path not in near, is_test(u.path) != is_test(unit.path)))
    wrong = [Option(label, f"It never mentions {subject.name}.") for label in dict.fromkeys(u.label for u in never)]
    many = f" {len(certain)} functions call it by name in this project." if len(certain) > 1 else ""
    why = f"{unit.name} calls {subject.name} at {unit.path}:{line}.{many}"
    prompt = f"{subject.name} changed ({subject.place}). Which of these functions calls it directly?"
    asked = question(rng, subject, "callers", prompt, Option(unit.label), wrong, why, None)
    if asked:
        source = modules[unit.path].source
        asked.path, asked.line = unit.path, line
        asked.code = excerpt(source, max(1, line - 6), line + 6, line)
    return asked


def is_test(path: str) -> bool:
    parts = path.split("/")
    return parts[-1].startswith("test_") or parts[-1].endswith("_test.py") or "tests" in parts[:-1]


def ask_default(subject: Subject, rng: random.Random) -> Question | None:
    if not subject.existed:
        return None

    def defaults(function: ast.FunctionDef) -> dict[str, tuple[str, int]]:
        a = function.args
        names = [*a.posonlyargs, *a.args]
        pairs = [*zip(names[len(names) - len(a.defaults) :], a.defaults, strict=True), *zip(a.kwonlyargs, a.kw_defaults, strict=True)]
        result = {}
        for arg, node in pairs:
            try:
                result[arg.arg] = (repr(ast.literal_eval(node)), node.lineno)
            except (ValueError, TypeError):
                continue
        return result

    now, before = defaults(subject.node), defaults(subject.old_module.functions[subject.name])
    for name, (value, line) in now.items():
        if name not in before or before[name][0] == value:
            continue
        right = Outcome(value=value)
        wrong: list[Outcome] = []
        plain = ast.literal_eval(value)
        near = [repr(plain + 1), repr(plain * 2)] if type(plain) in (int, float) else ["None", "''"]
        for other in [before[name][0], *near, "None"]:
            if not any(Outcome(value=other).same_as(t) for t in [right, *wrong]):
                wrong.append(Outcome(value=other))
        options = [Option(o.text, "This was the default before." if o.text == before[name][0] else "") for o in wrong]
        prompt = f"In {subject.name} ({subject.place}), what is the default for {name} now?"
        why = f"The default for {name} is {value}. Before this change it was {before[name][0]}."
        return question(rng, subject, "default", prompt, Option(value), options, why, line)
    return None


def ask_touched(subjects: list[Subject], rng: random.Random) -> Question | None:
    """Which function was changed: only for files where enough other functions stayed the same."""
    for subject in subjects:
        if not subject.existed:
            continue
        before, now = subject.old_module.functions, subject.module.functions
        same = [n for n in now if n in before and code.without_docstring(before[n]) == code.without_docstring(now[n])]
        rng.shuffle(same)
        options = [Option(n, "Its code is the same as before.") for n in same]
        prompt = f"Which function in {subject.module.path} has different code after this change?"
        if asked := question(rng, subject, "touched", prompt, Option(subject.name), options, f"{subject.name} changed. The others did not.", None):
            return asked
    return None


def ask_removal(subject: Subject, removal: mutate.Removal, rng: random.Random) -> Question | None:
    nothing = "No test fails"
    passed = list(removal.passed)
    rng.shuffle(passed)
    module = removal.path.removesuffix(".py").rsplit("/", 1)[-1]
    passed.sort(key=lambda n: (removal.function not in n, module not in n))
    wrong = [Option(n, "It still passes without the line.") for n in passed[: 2 if removal.failed else 3]]
    if removal.failed:
        right = Option(removal.failed[0])
        wrong.append(Option(nothing, "At least one does."))
        more = len(removal.failed) - 1
        why = f"Without line {removal.line}, {removal.failed[0]} fails" + (f", and {more} more." if more else ".")
    else:
        right = Option(nothing)
        why = f"All {len(removal.passed)} tests still pass without line {removal.line}, so no test notices if it breaks."
    prompt = f"Which test fails if this is removed from {removal.function} ({removal.path}:{removal.line})?\n{textwrap.dedent(removal.text)}"
    asked = question(rng, subject, "tests", prompt, right, wrong, why, removal.line)
    if asked and removal.failed:  # keep "No test fails" last, where people expect it
        chosen = asked.options[asked.answer]
        asked.options.sort(key=lambda o: o.text == nothing)
        asked.answer = asked.options.index(chosen)
    elif asked:
        asked.options.sort(key=lambda o: o.text == nothing)
        asked.answer = len(asked.options) - 1
    return asked


def choose(pool: list[Question], count: int) -> list[Question]:
    """Spread the questions over functions and kinds."""
    chosen: list[Question] = []
    left = list(pool)
    while left and len(chosen) < count:
        functions = Counter(q.about for q in chosen)
        kinds = Counter(q.kind for q in chosen)
        best = min(left, key=lambda q: (q.kind != "yours", functions[q.about] + kinds[q.kind], ORDER[q.kind]))
        left.remove(best)
        chosen.append(best)
    chosen.sort(key=lambda q: q.kind != "touched")  # the other questions name the changed functions
    return chosen


def build(project: Project, *, run=False, run_tests=False, python=None, count=5, calls: list[inputs.Call] = (), rng: random.Random | None = None) -> Quiz:
    rng = rng or random.Random()
    modules = {p: m for p, s in project.files.items() if (m := code.parse(p, s))}
    subjects: list[Subject] = []
    left_out: list[tuple[str, str]] = []
    notes: list[str] = []
    uncounted = 0
    for change in project.changes:
        module = modules.get(change.path)
        if module is None:
            left_out.append((change.path, "Python could not parse it"))
            continue
        if is_test(change.path):
            continue
        old_module = code.parse(change.path, change.old) if change.old is not None else None
        for name, existed in code.changed_functions(old_module, module).items():
            subjects.append(Subject(module, module.functions[name], old_module, existed))
        uncounted += code.uncounted(old_module, module)
    if uncounted:
        notes.append(f"Changed classes and async functions are not counted and not asked about: {uncounted} here.")
    if project.other:
        notes.append(f"{project.other} changed file{'s are' if project.other > 1 else ' is'} not Python. There are no questions about them.")
    subjects.sort(key=lambda s: not s.existed)
    pool: list[Question] = []
    trees = [m.tree for m in modules.values()]
    notes += project.unread_notes()
    started = time.monotonic()
    for index, subject in enumerate(subjects):
        late = time.monotonic() - started > RUN_BUDGET
        if run and (late or index >= MAX_FUNCTIONS):
            limit = f"the {RUN_BUDGET} seconds for running were used up" if late else f"only the first {MAX_FUNCTIONS} functions are run"
            left_out.append((f"{subject.name} ({subject.place})", f"not run: {limit}"))
        elif run:
            mine = [c for c in calls if c.name == subject.name]
            try:
                run_subject(subject, mine, trees, rng)
                pool += run_questions(subject, mine, rng)
            except code.NotRunnable as reason:
                left_out.append((f"{subject.name} ({subject.place})", f"not run: {reason}"))
        pool += filter(None, [ask_callers(subject, modules, rng), ask_default(subject, rng)])
    if run_tests and subjects:
        targets = [(s.module.path, s.node, s.old_module.source if s.old_module else None) for s in subjects]
        found, reason = mutate.removals(project, targets, python, wanted=2)
        for removal in found:
            subject = next(s for s in subjects if s.module.path == removal.path and s.name == removal.function)
            pool += filter(None, [ask_removal(subject, removal, rng)])
        if reason:
            notes.append(reason)
    if len(pool) < count and (touched := ask_touched(subjects, rng)):
        pool.append(touched)
    names = {s.name for s in subjects}
    for call in calls:
        if call.name not in names:
            notes.append(f"{call.text} was not asked: {call.name} is not a changed top-level function.")
        elif not any(q.kind == "yours" and q.calls == [call.text] for q in pool):
            notes.append(f"{call.text} was not asked: its answer could not be checked by running it.")
    questions = choose(pool, count)
    return Quiz(questions, len(subjects), len({q.about for q in questions}), left_out, notes)
