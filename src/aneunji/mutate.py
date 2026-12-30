"""Remove one line at a time in a copy of the project and see which tests fail."""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

from . import git

RUN_LIMIT = 60
TOTAL_LIMIT = 90
MAX_TRIES = 4


@dataclass
class Removal:
    path: str
    function: str
    line: int
    text: str
    failed: list[str]
    passed: list[str]


def removable(source: str, function: ast.FunctionDef, old_source: str | None) -> list[tuple[int, int, str]]:
    """Simple statements that stand alone on their lines. Lines that are new in this change come first."""
    lines = source.split("\n")
    old = {line.strip() for line in (old_source or "").split("\n")}
    found = []
    for node in ast.walk(function):
        if not isinstance(node, (ast.Assign, ast.AugAssign, ast.Return, ast.Raise, ast.Expr, ast.Delete)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        block = lines[node.lineno - 1 : node.end_lineno]
        before = lines[node.lineno - 1].encode()[: node.col_offset]
        after = lines[node.end_lineno - 1].encode()[node.end_col_offset :].decode().strip()
        if before.strip() or (after and not after.startswith("#")):
            continue
        fresh = any(line.strip() not in old for line in block)
        found.append((not fresh, node.lineno, node.end_lineno))
    return [(start, end, "\n".join(lines[start - 1 : end])) for _, start, end in sorted(found)]


def without(source: str, start: int, end: int, marker: Path) -> str:
    """The source with some lines replaced by pass, plus a last line that proves this copy was the one imported."""
    lines = source.split("\n")
    first = lines[start - 1]
    lines[start - 1] = first[: len(first) - len(first.lstrip())] + "pass"
    for index in range(start, end):
        lines[index] = ""
    return "\n".join(lines) + f"\nopen({str(marker)!r}, 'w').close()\n"


def find_python(root: Path) -> str:
    for folder in filter(None, [os.environ.get("VIRTUAL_ENV"), str(root / ".venv"), str(root / "venv")]):
        for inside in ("bin/python", "Scripts/python.exe"):
            if (path := Path(folder) / inside).exists():
                return str(path)
    return sys.executable


def run_tests(copy: Path, python: str) -> dict[str, bool] | None:
    """Test name to passed. None when the run itself did not work."""
    # Git sets GIT_DIR and others inside hooks. Tests that call git must not reach the real repository.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["PYTHONPATH"] = os.pathsep.join([str(copy / "src"), str(copy)])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    report = copy.parent / "report.xml"
    report.unlink(missing_ok=True)
    try:
        done = subprocess.run(
            [python, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}"],
            cwd=copy, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=RUN_LIMIT,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return None
    if done.returncode not in (0, 1) or not report.exists():
        return None
    results: dict[str, bool] = {}
    for case in ElementTree.parse(report).iter("testcase"):
        if case.find("skipped") is not None:
            continue
        name = f"{case.get('classname')}::{case.get('name', '').split('[')[0]}"
        good = case.find("failure") is None and case.find("error") is None
        results[name] = results.get(name, True) and good
    return results


def removals(project: git.Project, targets: list[tuple[str, ast.FunctionDef, str | None]], python: str | None, wanted: int) -> tuple[list[Removal], str | None]:
    """Up to `wanted` removed lines with the tests that fail and pass, and a reason when there are none."""
    if project.root is None:
        return [], "--run-tests needs a git project."
    python = python or find_python(project.root)
    started = time.monotonic()
    found: list[Removal] = []
    with tempfile.TemporaryDirectory(prefix="aneunji-", ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / "project"
        for path, raw in git.all_files(project.root, project.head).items():
            place = copy / path
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_bytes(raw)
        baseline = run_tests(copy, python)
        if not baseline:
            return [], f"The tests could not be run with {Path(python).name} -m pytest in a copy of the project."
        steady = {name for name, good in baseline.items() if good}
        tries = 0
        for path, function, old_source in targets:
            here = 0
            for start, end, words in removable(project.files[path], function, old_source):
                if tries >= MAX_TRIES or len(found) >= wanted or here or time.monotonic() - started > TOTAL_LIMIT:
                    break
                tries += 1
                marker = Path(folder) / "imported"
                marker.unlink(missing_ok=True)
                original = (copy / path).read_bytes()
                (copy / path).write_text(without(project.files[path], start, end, marker), encoding="utf-8")
                first = run_tests(copy, python)
                loaded = marker.exists()
                second = run_tests(copy, python) if first and loaded else None
                (copy / path).write_bytes(original)
                if not first or not second or not loaded:
                    continue
                failed = sorted(n for n in steady if first.get(n) is False and second.get(n) is False)
                passed = sorted(n for n in steady if first.get(n) and second.get(n))
                unsure = steady - set(failed) - set(passed)
                if (failed or not unsure) and passed:
                    found.append(Removal(path, function.name, start, words, failed, passed))
                    here = 1
        shutil.rmtree(copy, ignore_errors=True)
    return found, None if found else "No removed line gave a clear result in the tests."
