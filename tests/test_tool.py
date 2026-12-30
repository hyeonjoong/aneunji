import ast
import http.client
import io
import json
import os
import random
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from aneunji import cli, code, git, inputs, page, questions, sandbox, terminal
from aneunji.questions import Option, Question, Quiz, build

EXAMPLES = Path(__file__).parent.parent / "examples"
OLD = "def fee(n: int) -> int:\n    if n > 10:\n        return 5\n    return 1\n"
NEW = "def fee(n: int) -> int:\n    if n >= 10:\n        return 5\n    return 1\n"


def project(old, new, **others):
    files = {"shop.py": new, **{f"{k}.py": v for k, v in others.items()}}
    return git.Project([git.Change("shop.py", old, new)], files, 0, "old")


def reason(source, name="f"):
    with pytest.raises(code.NotRunnable) as caught:
        code.program(code.parse("m.py", source), name)
    return str(caught.value)


def outcomes(source, *calls, name="f"):
    program = code.program(code.parse("m.py", source), name)
    return [o and o.text for o in sandbox.run([program], [(0, list(c), {}) for c in calls])]


# Answers worked out by hand


def test_boundary_change_is_asked_with_the_only_input_that_differs():
    quiz = build(project(OLD, NEW), run=True, count=7, rng=random.Random(1))
    changed = next(q for q in quiz.questions if q.kind == "changed")
    assert changed.options[changed.answer].text == "fee(10)"  # 10 > 10 is false, 10 >= 10 is true; nothing else differs
    assert changed.why.startswith("fee(10): the old version returned 1, the new one returns 5.")
    assert (changed.path, changed.line) == ("shop.py", 3)


def test_result_question_offers_the_old_result(tmp_path):
    calls = [inputs.Call("fee", ("10",), given=True)]
    quiz = build(project(OLD, NEW), run=True, calls=calls, rng=random.Random(1))
    first = quiz.questions[0]
    assert first.kind == "yours" and first.prompt == "What does this call do now?\nfee(10)"
    assert first.options[first.answer].text == "5"
    assert [o.text for o in first.options if o.note == "This is what the old version did."] == ["1"]
    assert first.why == "fee(10) returns 5. Before this change it returned 1."


def test_example_files():
    quiz = build(git.read_pair(EXAMPLES / "pricing_old.py", EXAMPLES / "pricing_new.py"), run=True, count=7, rng=random.Random(3))
    assert (quiz.changed, quiz.asked_about, quiz.left_out) == (3, 3, [])
    assert len(quiz.questions) == 7
    by_kind = {(q.kind, q.function): q for q in quiz.questions}
    shipping = by_kind["changed", "shipping"]
    assert re.fullmatch(r"shipping\(2\.0, (True|False)\)", shipping.options[shipping.answer].text)


def test_default_question():
    old, new = "def f(a, limit=10):\n    return a\n", "def f(a, limit=20):\n    return a\n"
    quiz = build(project(old, new), rng=random.Random(0))
    asked = quiz.questions[0]
    assert asked.kind == "default" and asked.options[asked.answer].text == "20"
    assert "10" in [o.text for o in asked.options]
    assert asked.why == "The default for limit is 20. Before this change it was 10."


def test_callers_by_import_alias_and_module_and_not_by_method_name():
    use = "import shop\nfrom shop import fee as cost\n\ndef one(n):\n    return shop.fee(n)\n\ndef two(n):\n    return cost(n)\n\ndef unsure(x):\n    return x.fee(1)\n\ndef no(n):\n    return n\n\n"
    use += "def hidden(cost):\n    return cost(1)\n\npay = shop.fee\n\ndef disguised(n):\n    return pay(n)\n"
    modules = {p: code.parse(p, s) for p, s in {"shop.py": NEW, "use.py": use}.items()}
    certain, never = code.callers(modules, modules["shop.py"], "fee")
    assert [(u.name, line) for u, line in certain] == [("one", 5), ("two", 8)]
    assert [u.name for u in never] == ["no"]


def test_two_modules_with_the_same_name_are_not_guessed():
    modules = {p: code.parse(p, s) for p, s in {"a/shop.py": NEW, "b/shop.py": NEW, "use.py": "from shop import fee\ndef one(n):\n    return fee(n)\n"}.items()}
    certain, never = code.callers(modules, modules["a/shop.py"], "fee")
    assert certain == [] and never == []


def test_standard_library_and_other_packages_are_not_the_file_with_the_same_name():
    loads = "def loads(text):\n    return text\n"
    use = "import json\nfrom json import loads\n\ndef one(x):\n    return json.loads(x)\n\ndef two(x):\n    return loads(x)\n"
    near = "from .json import loads\n\ndef three(x):\n    return loads(x)\n"
    full = "from app.json import loads\n\ndef four(x):\n    return loads(x)\n"
    files = {"src/app/__init__.py": "", "src/app/json.py": loads, "src/app/use.py": use, "src/app/near.py": near, "full.py": full}
    modules = {p: code.parse(p, s) for p, s in files.items()}
    certain, never = code.callers(modules, modules["src/app/json.py"], "loads")
    assert [(u.name, line) for u, line in certain] == [("three", 4), ("four", 4)] and never == []
    # requests is an installed package here, because app/requests.py would have to be imported as app.requests
    files = {"app/__init__.py": "", "app/requests.py": "def get(x):\n    return x\n", "use.py": "import requests\n\ndef one(x):\n    return requests.get(x)\n"}
    modules = {p: code.parse(p, s) for p, s in files.items()}
    assert code.callers(modules, modules["app/requests.py"], "get") == ([], [])


def test_a_call_inside_an_inner_function_is_not_a_direct_call():
    use = NEW + "\ndef outer():\n    def inner(n):\n        return fee(n)\n    return inner\n\ndef each(ns):\n    return map(lambda n: fee(n), ns)\n"
    modules = {"shop.py": code.parse("shop.py", use)}
    certain, never = code.callers(modules, modules["shop.py"], "fee")
    assert [u.name for u, _ in certain] == ["each"] and never == []


def test_comments_and_docstrings_are_not_changes():
    quiz = build(project(OLD, OLD.replace("    if", '    """Fee."""\n    # note\n    if', 1)), run=True)
    assert quiz.changed == 0 and quiz.questions == []


def test_nothing_runs_without_permission(monkeypatch):
    monkeypatch.setattr(sandbox, "run", lambda *a: pytest.fail("ran code"))
    quiz = build(project(OLD, NEW))
    assert quiz.changed == 1


# What may be run


@pytest.mark.parametrize(
    "body, words",
    [
        ("open('x', 'w')", "open"),
        ("__import__('os')", "__import__"),
        ("os.system('x')", "os.system"),
        ("a.__class__", ".__class__"),
        ("print(a)", "print"),
        ("[c for c in ().__class__.__base__.__subclasses__()]", "__"),
        ("list({a, 1})", "order of a set"),
        ("[x for x in {a, 1}]", "order of a set"),
        ("a is 5", "'is'"),
        ("(yield a)", "Yield"),
        ("os.remove(a)", "os.remove"),
        ("math.nothing(a)", "math.nothing"),
        ("random.random()", "random"),
        ("STATE[a]", "STATE"),
        ("unknown(a)", "unknown"),
    ],
)
def test_refused(body, words):
    source = f"import os, math, random\nSTATE = {{}}\nSTATE['a'] = 1\n\ndef f(a):\n    return {body}\n"
    assert words in reason(source)


def test_refused_decorator_global_star_and_double_definition():
    assert "decorator" in reason("import functools\n@functools.cache\ndef f(a):\n    return a\n")
    assert "N is both" in reason("N = 1\ndef f(a):\n    global N\n    N = a\n    return N\n")
    assert "N is set more than once" in reason("N = 1\ndef g():\n    global N\n    N = 2\ndef f(a):\n    return N\n")
    assert "star import" in reason("from math import *\ndef f(a):\n    return a\n")
    assert "defined once" in reason("def f(a):\n    return a\ndef f(a):\n    return a + 1\n")


def test_refused_ways_around_the_name_checks():
    assert ".format" in reason("def f(a):\n    return '{0.__class__}'.format(a)\n")
    assert ".format" in reason("def f(a):\n    return ('{0._' + '_class__}').format(a)\n")
    assert ".format" in reason("T = '{0:{0.__class__}}'\ndef f(a):\n    return T.format(a)\n")
    assert ".format" in reason("def f(a):\n    return str.format(a, a)\n")
    assert "two underscores" in reason("def f(a, __builtins__=__builtins__):\n    return a\n")
    assert "made by a call" in reason("def f(a, it=(i for i in [1, 2])):\n    return next(it)\n")
    assert outcomes("T = '{:>4}|{}'\ndef f(a):\n    return T.format(a, a)\n", ["7"]) == ["'   7|7'"]


def test_annotations_are_never_evaluated(tmp_path):
    mark = str(tmp_path / "ran")
    source = f"def f(a: open({mark!r}, 'w')) -> open({mark!r}, 'w'):\n    b = [0]\n    b[0]: open({mark!r}, 'w') = a\n    return b[0]\n"
    assert outcomes(source, ["3"]) == ["3"]
    assert not (tmp_path / "ran").exists()


def test_coverage_names_what_was_not_run_or_counted(monkeypatch):
    many = "".join(f"def f{i}(n: int) -> int:\n    return n + {i}\n\n" for i in range(3))
    monkeypatch.setattr(questions, "MAX_FUNCTIONS", 2)
    quiz = build(project("", many + "class Cart:\n    pass\n\nasync def go():\n    pass\n"), run=True, rng=random.Random(1))
    lines = terminal.coverage(quiz)
    assert "Left out: f2 (shop.py:7), not run: only the first 2 functions are run." in lines
    assert "Changed classes and async functions are not counted and not asked about: 2 here." in lines


def test_running_stops_when_the_time_is_used_up(monkeypatch):
    monkeypatch.setattr(questions, "RUN_BUDGET", -1)
    monkeypatch.setattr(sandbox, "run", lambda *a: pytest.fail("ran code"))
    assert "used up" in build(project(OLD, NEW), run=True).left_out[0][1]


def test_calls_that_hang_are_not_waited_for_twice(monkeypatch):
    seen = []
    monkeypatch.setattr(sandbox, "run_once", lambda programs, jobs, seed: seen.append(jobs) or [None if j == "hangs" else {"value": "1", "line": 1} for j in jobs])
    assert [o and o.text for o in sandbox.run([], ["ok", "hangs"])] == ["1", None]
    assert seen == [["ok", "hangs"], ["ok"]]


def test_refused_when_a_constant_is_changed_elsewhere():
    assert "RATE" in reason("RATE = 1\nRATE = 2\ndef f(a):\n    return a * RATE\n")
    assert "TABLE" in reason("TABLE = [1]\ndef add(x):\n    TABLE.append(x)\ndef f(a):\n    return TABLE[a]\n")


def test_constants_built_from_plain_values():
    source = "import re\nDAY = 24 * 60\nWEEK = DAY * 7\nWORD = re.compile('[a-z]+', re.I)\ndef f(a):\n    return WEEK if a == 'w' else len(WORD.findall(a))\n"
    assert outcomes(source, ["'w'"], ["'one 2 Three'"]) == ["10080", "2"]
    assert "WORD" in reason("import re\nWORD = re.compile(input())\ndef f(a):\n    return WORD.sub('', a)\n")
    assert "NAMES" in reason("NAMES = [1]\nBOTH = (NAMES, 2)\nNAMES.append(3)\ndef f(a):\n    return a in BOTH or NAMES\n")
    assert "BOTH" in reason("NAMES = [1]\nBOTH = (NAMES, 2)\nNAMES.append(3)\ndef f(a):\n    return a in BOTH\n")


def test_importing_side_effects_do_not_happen(tmp_path):
    mark = tmp_path / "ran"
    source = f"open({str(mark)!r}, 'w').close()\n\ndef f(a: int = open({str(mark)!r}, 'w')) -> int:\n    return a\n"
    assert "open" in reason(source)
    assert outcomes(f"open({str(mark)!r}, 'w').close()\ndef f(a):\n    return a + 1\n", ["1"]) == ["2"]
    assert not mark.exists()


def test_values_errors_and_hanging_calls():
    source = "def f(n):\n    while n > 5:\n        n = n + 1\n    return 10 // n\n"
    assert outcomes(source, ["5"], ["0"], ["6"], ["4"]) == ["2", "raises ZeroDivisionError", None, None]


def test_line_of_the_result():
    program = code.program(code.parse("m.py", NEW), "fee")
    assert [o.line for o in sandbox.run([program], [(0, ["10"], {}), (0, ["9"], {})])] == [3, 4]


def test_planted_module_in_the_project_is_not_imported(tmp_path):
    (tmp_path / "json.py").write_text("open('planted', 'w').close()\n", encoding="utf-8")
    (tmp_path / "math.py").write_text("open('planted', 'w').close()\n", encoding="utf-8")
    (tmp_path / "old.py").write_text("import math\n" + OLD, encoding="utf-8")
    (tmp_path / "new.py").write_text("import math\n" + NEW.replace("return 5", "return math.floor(5.5)"), encoding="utf-8")
    command = [sys.executable, "-P", "-m", "aneunji", "--files", "old.py", "new.py", "--run", "--seed", "1"]
    done = subprocess.run(command, cwd=tmp_path, input="1\n" * 9, capture_output=True, encoding="utf-8")
    assert done.returncode == 0 and "fee(10)" in done.stdout, done.stderr
    assert not (tmp_path / "planted").exists()


def test_equal_values_are_not_offered_as_wrong():
    one = sandbox.Outcome(value="1")
    assert one.same_as(sandbox.Outcome(value="1.0")) and one.same_as(sandbox.Outcome(value="True"))
    assert not one.same_as(sandbox.Outcome(value="2")) and not one.same_as(sandbox.Outcome(raises="ValueError"))


# Git and the command


def git_run(folder, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args]
    subprocess.run(command, cwd=folder, env=env, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "repo"
    (folder / "tests").mkdir(parents=True)
    git_run(folder, "init", "-b", "main")
    (folder / "shop.py").write_text(OLD, encoding="utf-8")
    test = "from shop import fee\n\ndef test_low():\n    assert fee(1) == 1\n\ndef test_high():\n    assert fee(50) == 5\n\ndef test_other():\n    assert True\n"
    (folder / "tests" / "test_shop.py").write_text(test, encoding="utf-8")
    git_run(folder, "add", ".")
    git_run(folder, "commit", "-m", "one")
    git_run(folder, "switch", "-c", "work")
    return folder


def test_reads_commits_working_folder_new_and_renamed_files(repo):
    (repo / "shop.py").write_text(NEW, encoding="utf-8")
    git_run(repo, "commit", "-am", "two")
    git_run(repo, "mv", "shop.py", "store.py")
    (repo / "extra.py").write_text("def g():\n    return 1\n", encoding="utf-8")
    (repo / "notes.txt").write_text("x", encoding="utf-8")
    committed = git.read(repo, None, "HEAD")
    assert [(c.path, c.old, c.new) for c in committed.changes] == [("shop.py", OLD, NEW)]
    now = git.read(repo, None, None)
    assert sorted((c.path, c.old) for c in now.changes) == [("extra.py", None), ("store.py", OLD)]
    assert now.other == 1


def test_removed_line_question_names_the_test_that_fails(repo):
    (repo / "shop.py").write_text(NEW, encoding="utf-8")
    before = {p: p.read_bytes() for p in repo.rglob("*.py")}
    quiz = build(git.read(repo, "main", None), run_tests=True, python=sys.executable, count=7, rng=random.Random(0))
    asked = next(q for q in quiz.questions if q.kind == "tests")
    # Both return lines are old text. Without line 3 or line 4 fee gives None there, so exactly one test fails.
    expected = {3: "tests.test_shop::test_high", 4: "tests.test_shop::test_low"}
    assert asked.options[asked.answer].text == expected[asked.line]
    assert asked.options[-1].text == "No test fails"
    assert before == {p: p.read_bytes() for p in repo.rglob("*.py")}


def test_removed_line_that_no_test_notices(repo):
    (repo / "shop.py").write_text(OLD.replace("    if", "    if n < 0:\n        raise ValueError('n')\n    if", 1), encoding="utf-8")
    quiz = build(git.read(repo, "main", None), run_tests=True, python=sys.executable, count=7, rng=random.Random(0))
    asked = next(q for q in quiz.questions if q.kind == "tests")
    assert asked.line == 3 and asked.options[asked.answer].text == "No test fails"
    assert asked.why == "All 3 tests still pass without line 3, so no test notices if it breaks."


def run_cli(folder, *args, answers=""):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run([sys.executable, "-P", "-m", "aneunji", *args], cwd=folder, input=answers, capture_output=True, encoding="utf-8", env=env)


def test_command_right_and_wrong_answers(repo, monkeypatch):
    (repo / "shop.py").write_text(NEW, encoding="utf-8")
    quiz = build(git.read(repo, "main", None), run=True, rng=random.Random(5))
    right = "".join(f"{q.answer + 1}\n" for q in quiz.questions)
    done = run_cli(repo, "main", "--run", "--seed", "5", answers=right)
    assert done.returncode == 0 and "Nothing from this quiz to look at again." in done.stdout, done.stderr
    assert "The questions touched 1 of 1 changed functions." in done.stdout
    missed = run_cli(repo, "main", "--run", "--seed", "5", answers="s\n" * 9)
    assert "Look at these again before you merge:\n  shop.py:" in missed.stdout


def gate(repo, monkeypatch, answers):
    monkeypatch.chdir(repo)
    monkeypatch.setattr(cli, "open_terminal", lambda: iter_lines(answers))
    return cli.main(["main", "--run", "--seed", "5", "--gate"])


class iter_lines:
    def __init__(self, lines):
        self.lines = list(lines)

    def readline(self):
        return self.lines.pop(0) if self.lines else ""


def test_gate_exit_codes(repo, monkeypatch, capsys):
    (repo / "shop.py").write_text(NEW, encoding="utf-8")
    quiz = build(git.read(repo, "main", None), run=True, rng=random.Random(5))
    right = [f"{q.answer + 1}\n" for q in quiz.questions]
    wrong = [f"{(q.answer + 1) % len(q.options) + 1}\n" for q in quiz.questions]
    assert gate(repo, monkeypatch, right) == 0
    assert gate(repo, monkeypatch, [*right[:-1], wrong[-1]]) == 1
    assert gate(repo, monkeypatch, right[:-1]) == 1  # stopped early
    assert "not answered" in capsys.readouterr().out


def test_gate_does_not_pass_when_nobody_can_answer(repo, monkeypatch, capsys):
    (repo / "shop.py").write_text(NEW, encoding="utf-8")
    monkeypatch.chdir(repo)
    monkeypatch.setattr("builtins.open", lambda *a, **k: (_ for _ in ()).throw(OSError("no terminal")))
    monkeypatch.setattr(sys, "stdin", io.StringIO("1\n1\n1\n1\n1\n"))  # piped answers do not count
    assert cli.main(["main", "--gate"]) == 2
    assert "There is no terminal here to ask in" in capsys.readouterr().err


def test_nothing_changed_does_not_block(repo):
    done = run_cli(repo, "--head", "HEAD", "--gate")
    assert done.returncode == 0 and "there is nothing to ask" in done.stdout


@pytest.mark.parametrize(
    "args, words",
    [(["nowhere"], "does not name a commit"), (["--calls", "x"], "--calls needs --run"), (["--files", "a.py", "b.py"], "Cannot read a.py")],
)
def test_clear_messages(repo, args, words):
    done = run_cli(repo, *args)
    assert done.returncode == 2 and words in done.stderr and "Traceback" not in done.stderr


def test_history_without_a_common_commit_is_explained(repo):
    git_run(repo, "checkout", "--orphan", "lone")
    git_run(repo, "commit", "-m", "lone")
    for args in ([], ["main"]):
        done = run_cli(repo, *args)
        assert done.returncode == 2 and "No common commit with main was found." in done.stderr


def test_calls_file_only_takes_plain_values(tmp_path):
    path = tmp_path / "calls.txt"
    path.write_text("# mine\nfee(10)\n\nfee(n=-3)\n", encoding="utf-8")
    assert [c.text for c in cli.read_calls(path)] == ["fee(10)", "fee(n=-3)"]
    path.write_text("fee(open('x'))\n", encoding="utf-8")
    with pytest.raises(git.Problem, match="line 1"):
        cli.read_calls(path)


def test_control_characters_are_shown_and_not_sent():
    assert terminal.clean("a\x1b[31m\tb\u202e") == "a\\x1b[31m    b\\u202e"


# The page


def small_quiz():
    options = [Option("1", "old"), Option("<b>5</b>"), Option("7")]
    asked = Question("returns", "What?\nfee(10)", options, 1, "It returns 5.", "shop.py", 3, "fee", "shop.py:1", [(3, "return '</script>'")])
    return Quiz([asked], 1, 1, [], [])


def test_page_keeps_the_answer_until_asked_and_ends():
    seen = {}

    def talk(address):
        port, secret = re.fullmatch(r"http://127\.0\.0\.1:(\d+)/(.+)/", address).groups()

        def ask(method, path, body=None, **headers):
            link = http.client.HTTPConnection("127.0.0.1", int(port), timeout=5)
            link.request(method, path, body=body and json.dumps(body), headers=headers)
            reply = link.getresponse()
            return reply.status, reply.read().decode(), reply.headers

        def visit():
            seen["html"] = ask("GET", f"/{secret}/")
            seen["quiz"] = ask("GET", f"/{secret}/quiz")
            seen["no secret"] = ask("GET", "/quiz")
            seen["other host"] = ask("GET", f"/{secret}/quiz", Host="evil.example")
            seen["other origin"] = ask("POST", f"/{secret}/answer", {"question": 0, "choice": 1}, Origin="http://evil.example")
            seen["bad"] = ask("POST", f"/{secret}/answer", {"question": 0, "choice": 9})
            seen["answer"] = ask("POST", f"/{secret}/answer", {"question": 0, "choice": 0})
            ask("POST", f"/{secret}/answer", {"question": 0, "choice": 1})  # a second try does not count
            seen["done"] = ask("POST", f"/{secret}/done", {})

        threading.Thread(target=visit).start()

    given = page.serve(small_quiz(), talk)
    assert given == [0]
    assert "default-src 'none'" in seen["html"][2]["Content-Security-Policy"]
    assert not re.search(r"https?://", seen["html"][1])
    assert json.loads(seen["quiz"][1]) == [{"prompt": "What?\nfee(10)", "options": ["1", "<b>5</b>", "7"], "code": [[3, "return '</script>'"]]}]
    assert [seen[k][0] for k in ("no secret", "other host", "other origin", "bad")] == [404, 404, 404, 400]
    assert json.loads(seen["answer"][1]) == {"answer": 1, "why": "It returns 5.", "note": "old", "place": "shop.py:3", "line": 3, "code": [[3, "return '</script>'"]]}
    assert json.loads(seen["done"][1])["again"] == ["shop.py:3  fee: It returns 5."]


def test_changed_file_that_cannot_be_read_is_named(repo):
    (repo / "latin.py").write_bytes(b"# caf\xe9\nX = 1\n")
    done = run_cli(repo, "--gate")
    assert done.returncode == 0 and "No readable Python file differs" in done.stdout
    assert "latin.py changed but was not read" in done.stdout
    (repo / "shop.py").write_text(NEW, encoding="utf-8")
    assert "latin.py changed but was not read" in run_cli(repo, answers="q\n").stdout


def test_small_edits_do_not_copy_the_whole_file():
    module = code.parse("shop.py", NEW + "\ndef other():\n    return 1\n")
    texts = inputs.variants(module.functions["fee"], [module.functions["fee"]], random.Random(1))
    assert texts and all("def fee" in t and "def other" not in t for t, _ in texts)
    assert module.source.startswith(NEW) and ast.dump(module.tree) == ast.dump(ast.parse(module.source))
