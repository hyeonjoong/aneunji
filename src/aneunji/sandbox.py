"""Run small checked functions in a separate process with a time limit."""

from __future__ import annotations

import ast
import json
import math
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

CHILD = Path(__file__).with_name("_child.py")
TIME_LIMIT = 4.0
MAX_HANGS = 3
UNUSABLE_ERRORS = {"RecursionError", "MemoryError", "NameError"}


@dataclass(frozen=True)
class Outcome:
    """What a call did: it returned a value, written as Python would print it, or raised an error."""

    value: str | None = None
    raises: str | None = None
    line: int | None = None
    kinds: tuple[str, ...] = ()  # the raised class and the classes it is built on
    message: str = ""

    @property
    def text(self) -> str:
        return f"raises {self.raises}" if self.raises else str(self.value)

    def same_as(self, other: Outcome) -> bool:
        """True also for what a person could call equal: 1, 1.0 and True, floats that differ by rounding, or KeyError and LookupError."""
        if self.raises or other.raises:
            return self.raises == other.raises or self.raises in other.kinds or other.raises in self.kinds
        return self.value == other.value or close(ast.literal_eval(self.value), ast.literal_eval(other.value))


def close(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b or math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-9)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(close(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)
    return a == b


def child_environment(seed: str) -> dict[str, str]:
    kept = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR")}
    return kept | {"PYTHONHASHSEED": seed}


def run_once(programs: list[dict], jobs: list[tuple], seed: str) -> list[dict | None]:
    """One result per job. None means the call hung, or came after too many that did."""
    results: list[dict | None] = [None] * len(jobs)
    waiting = list(range(len(jobs)))
    for _ in range(MAX_HANGS):
        if not waiting:
            break
        work = json.dumps({"programs": programs, "jobs": [jobs[i] for i in waiting]})
        with tempfile.TemporaryDirectory(prefix="aneunji-") as empty:
            # -P, -s and -S with an empty folder: nothing from the project can be imported.
            process = subprocess.Popen(
                [sys.executable, "-P", "-s", "-S", str(CHILD)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=empty, env=child_environment(seed), encoding="utf-8",
            )  # fmt: skip
            hung = False
            try:
                output, _ = process.communicate(work, timeout=TIME_LIMIT)
            except subprocess.TimeoutExpired:
                hung = True
                process.kill()
                output, _ = process.communicate()
        lines = output.splitlines()
        if output and not output.endswith("\n"):
            lines.pop()
        for index, line in zip(waiting, lines, strict=False):
            results[index] = json.loads(line)
        rest = waiting[len(lines) :]
        if not rest:
            break
        if not hung and process.returncode == 0:
            break
        # The first call without a result is the one that hung or crashed. Drop its whole program.
        bad_program = jobs[rest[0]][0]
        waiting = [i for i in rest if jobs[i][0] != bad_program]
    return results


def outcome(raw: dict | None) -> Outcome | None:
    if not raw or "skip" in raw:
        return None
    if "raises" in raw:
        if raw["raises"] in UNUSABLE_ERRORS or raw["line"] is None:
            return None  # a missing line means the arguments did not even fit the signature
        return Outcome(raises=raw["raises"], line=raw["line"], kinds=tuple(raw["kinds"]), message=raw["message"])
    try:
        ast.literal_eval(raw["value"])
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return None  # not a plain value, for example a generator, nan or an object
    if " at 0x" in raw["value"]:
        return None
    return Outcome(value=raw["value"], line=raw["line"])


def run(programs: list[dict], jobs: list[tuple]) -> list[Outcome | None]:
    """Run every job twice with different hash seeds and keep only results that agree."""
    first = run_once(programs, jobs, "1")
    again = [i for i, result in enumerate(first) if result]  # calls that hung are not waited for a second time
    second = run_once(programs, [jobs[i] for i in again], "2")
    results: list[Outcome | None] = [None] * len(jobs)
    for index, result in zip(again, second, strict=True):
        if first[index] == result:
            results[index] = outcome(result)
    return results
