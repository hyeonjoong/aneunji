"""Command line."""

from __future__ import annotations

import argparse
import ast
import random
import sys
import webbrowser
from pathlib import Path

from . import __version__, git, inputs, page, terminal
from .git import Problem
from .questions import build

DESCRIPTION = "A short quiz about the change you are about to merge. The answers come from the code, not from a model."
EPILOG = """Without --run or --run-tests nothing from your project is executed, and only questions that can be
answered by reading are asked. Exit codes with --gate: 0 every question was answered as the code does,
1 something is left to look at, 2 the quiz could not be made."""


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="aneunji", description=DESCRIPTION, epilog=EPILOG)
    p.add_argument("base", nargs="?", help="branch or commit to compare with (default: where this branch left main)")
    p.add_argument("--head", metavar="COMMIT", help="ask about this commit instead of the working folder")
    p.add_argument("--files", nargs=2, metavar=("OLD", "NEW"), type=Path, help="compare two Python files, without git")
    p.add_argument("--run", action="store_true", help="allow running small changed functions in a separate process")
    p.add_argument("--run-tests", action="store_true", help="allow running your pytest suite in a copy of the project, with single lines removed")
    p.add_argument("--python", metavar="PATH", help="the Python that has your test dependencies (default: the active or .venv one)")
    p.add_argument("--calls", metavar="FILE", type=Path, help="calls you want to be asked about, one per line, such as: discount(90, 'gold')")
    p.add_argument("--count", type=int, default=5, choices=range(3, 8), help="most questions to ask, 3 to 7 (default 5)")
    p.add_argument("--page", action="store_true", help="answer in the browser instead of the terminal")
    p.add_argument("--no-open", action="store_true", help="with --page: print the address and do not open a browser")
    p.add_argument("--gate", action="store_true", help="exit with 1 when something is left to look at, for your own hook")
    p.add_argument("--seed", type=int, help="get the same questions again")
    p.add_argument("--version", action="version", version=f"aneunji {__version__}")
    return p


def read_calls(path: Path) -> list[inputs.Call]:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise Problem(f"Cannot read {path}: {getattr(error, 'strerror', None) or 'it is not UTF-8 text'}") from None
    calls = []
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.strip().startswith("#"):
            continue
        try:
            node = ast.parse(line.strip(), mode="eval").body
        except (SyntaxError, ValueError):
            node = None
        call = inputs.literal_call(node, node.func.id) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) else None
        if call is None:
            raise Problem(f"{path.name}, line {number}: write one call with plain values, such as discount(90, 'gold').")
        calls.append(call)
    return calls


def open_terminal():
    """Inside a git hook, standard input is a list of refs and not the keyboard."""
    name = "CONIN$" if sys.platform == "win32" else "/dev/tty"
    try:
        return open(name, encoding="utf-8")
    except OSError:
        raise Problem("There is no terminal here to ask in. Run aneunji yourself, or use --page.") from None


def say(text: str) -> None:
    print(text, flush=True)


def reader(stream):
    def read() -> str:
        line = stream.readline()
        if not line:
            raise EOFError
        return line

    return read


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    options = parser().parse_args(argv)
    try:
        return run(options)
    except Problem as problem:
        print(f"aneunji: {problem}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print()
        return 1 if options.gate else 130


def run(options: argparse.Namespace) -> int:
    if options.files and (options.base or options.head or options.run_tests):
        raise Problem("--files compares two files. It does not go with a base, --head or --run-tests.")
    if options.calls and not options.run:
        raise Problem("--calls needs --run, because the answers come from running those calls.")
    project = git.read_pair(*options.files) if options.files else git.read(Path.cwd(), options.base, options.head)
    if not project.changes:
        extra = f" {project.other} other files changed." if project.other else ""
        kind = "readable Python file" if project.unread else "Python file"
        say(f"No {kind} differs from {project.base}, so there is nothing to ask.{extra}")
        for line in project.unread_notes():
            say(terminal.clean(line))
        if not options.files and not options.base:
            say("To compare with something else, name it, for example: aneunji HEAD~1")
        return 0
    stream = sys.stdin
    if options.gate and not options.page and not sys.stdin.isatty():
        stream = open_terminal()
    if options.run or options.run_tests:
        say("Running code from this change to find the answers." + (" The tests can take a minute or two." if options.run_tests else ""))
    calls = read_calls(options.calls) if options.calls else []
    rng = random.Random(options.seed)
    quiz = build(project, run=options.run, run_tests=options.run_tests, python=options.python, count=options.count, calls=calls, rng=rng)
    if not quiz.questions:
        say(f"No question with a certain answer could be made for this change (compared with {project.base}).")
        for line in terminal.coverage(quiz)[1 if quiz.changed else 0 :]:
            say(line)
        if quiz.changed and not options.run:
            say("With --run, aneunji may run small functions and can ask what they return.")
        return 0
    if len(quiz.questions) < 3 and not options.run:
        say("Few questions can be answered by reading alone. --run allows more.")
    if options.page:

        def announce(address: str) -> None:
            say(f"The quiz is at {address}\nIt ends when you press Finish there, or Ctrl+C here.")
            if not options.no_open:
                webbrowser.open(address)

        given = page.serve(quiz, announce)
    else:
        given = terminal.ask(quiz, reader(stream), say)
    say("\n" + terminal.ending(quiz, given))
    left = any(choice != question.answer for choice, question in zip(given, quiz.questions, strict=True))
    return 1 if options.gate and left else 0
