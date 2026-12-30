"""Read the old and the new version of a project from git."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

MAX_FILE = 1_000_000


class Problem(Exception):
    """Something the person has to fix. Shown as one line."""


@dataclass
class Change:
    path: str
    old: str | None  # source text, None when the file is new
    new: str


@dataclass
class Project:
    changes: list[Change]
    files: dict[str, str]  # every Python file of the new version
    other: int  # changed files that are not Python
    base: str
    root: Path | None = None
    head: str | None = None
    unread: list[str] = field(default_factory=list)  # changed Python files that could not be read as text

    def unread_notes(self) -> list[str]:
        return [f"{path} changed but was not read: it is a link, is over 1 MB or is not UTF-8 text." for path in self.unread]


def git(root: Path, *args: str, data: bytes | None = None) -> bytes:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], input=data, capture_output=True)
    except FileNotFoundError:
        raise Problem("git is not installed or not on PATH.") from None
    if done.returncode:
        message = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise Problem(f"git {args[0]} failed: {message[-1] if message else 'no message'}")
    return done.stdout


def commit(root: Path, name: str) -> str | None:
    try:
        return git(root, "rev-parse", "--verify", "--quiet", "--end-of-options", name + "^{commit}").decode().strip()
    except Problem:
        return None


def branch_point(root: Path, one: str, other: str, name: str) -> str:
    try:
        return git(root, "merge-base", one, other).decode().strip()
    except Problem:
        raise Problem(f"No common commit with {name} was found. In a shallow clone, run git fetch --unshallow first.") from None


def choose_base(root: Path, head: str | None) -> str:
    """The point where this work left the main branch, or HEAD when the changes are not committed yet."""
    tip = commit(root, head or "HEAD")
    if not tip:
        raise Problem("There is no commit to compare with yet.")
    for name in ("origin/HEAD", "origin/main", "origin/master", "main", "master"):
        if other := commit(root, name):
            return branch_point(root, tip, other, name)  # equal to the tip when this commit is already in the main branch: then nothing differs
    raise Problem("Could not tell what to compare with. Name a commit or branch, for example: aneunji main")


def blobs(root: Path, names: list[str]) -> dict[str, bytes]:
    """Contents of many 'commit:path' names in one go."""
    names = [n for n in names if "\n" not in n]
    if not names:
        return {}
    out = git(root, "cat-file", "--batch", data=("\n".join(names) + "\n").encode())
    found, at = {}, 0
    for name in names:
        end = out.index(b"\n", at)
        header = out[at:end].split()
        at = end + 1
        if header[-1] in (b"missing", b"ambiguous") or len(header) < 3 or not header[-1].isdigit():
            continue
        size = int(header[-1])
        if header[-2] == b"blob":
            found[name] = out[at : at + size]
        at += size + 1
    return found


def text(raw: bytes) -> str | None:
    try:
        return raw.decode("utf-8-sig").replace("\r\n", "\n") if len(raw) <= MAX_FILE else None
    except UnicodeDecodeError:
        return None


def all_files(root: Path, head: str | None, suffix: str = "") -> dict[str, bytes]:
    """Every tracked file of a commit, or of the working folder (then also new files that are not ignored)."""
    if head:
        listed = git(root, "ls-tree", "-r", "-z", "--name-only", head).decode("utf-8", "replace").split("\0")
        found = blobs(root, [f"{head}:{p}" for p in listed if p and p.endswith(suffix)])
        return {name.split(":", 1)[1]: raw for name, raw in found.items()}
    listed = git(root, "ls-files", "-z", "-co", "--exclude-standard").decode("utf-8", "replace").split("\0")
    result = {}
    for path in dict.fromkeys(p for p in listed if p and p.endswith(suffix)):
        full = root / path
        if full.is_file() and not full.is_symlink():
            result[path] = full.read_bytes()
    return result


def read(folder: Path, base: str | None, head: str | None) -> Project:
    root = Path(git(folder, "rev-parse", "--show-toplevel").decode().strip())
    if head and not (head := commit(root, head)):
        raise Problem("--head does not name a commit.")
    if base:
        found = commit(root, base)
        if not found:
            raise Problem(f"{base!r} does not name a commit or branch.")
        start = branch_point(root, found, head or "HEAD", base)
    else:
        start = choose_base(root, head)
    parts = git(root, "diff", "--name-status", "-z", "-M", start, *([head] if head else []), "--").decode("utf-8", "replace").split("\0")
    pairs: list[tuple[str | None, str]] = []
    index = 0
    while index < len(parts) - 1:
        status = parts[index]
        if status[0] in "RC":
            pairs.append((parts[index + 1], parts[index + 2]))
            index += 3
        else:
            if status != "D":
                pairs.append((None if status == "A" else parts[index + 1], parts[index + 1]))
            index += 2
    if not head:
        known = {new for _, new in pairs}
        extra = git(root, "ls-files", "-z", "-o", "--exclude-standard").decode("utf-8", "replace").split("\0")
        pairs += [(None, p) for p in extra if p and p not in known]
    files = {p: t for p, raw in all_files(root, head, ".py").items() if (t := text(raw)) is not None}
    python = [(a, b) for a, b in pairs if b.endswith(".py")]
    old = blobs(root, [f"{start}:{a}" for a, _ in python if a])
    changes = []
    for before, after in python:
        if after in files:
            raw = old.get(f"{start}:{before}") if before else None
            changes.append(Change(after, text(raw) if raw is not None else None, files[after]))
    unread = [b for _, b in python if b not in files]
    return Project(changes, files, len(pairs) - len(python), start[:10], root, head, unread)


def read_pair(old: Path, new: Path) -> Project:
    """Compare two files without git."""
    texts = []
    for path in (old, new):
        try:
            texts.append(text(path.read_bytes()))
        except OSError as error:
            raise Problem(f"Cannot read {path}: {error.strerror}") from None
        if texts[-1] is None:
            raise Problem(f"{path} is not a UTF-8 text file under 1 MB.")
    name = new.name
    return Project([Change(name, texts[0], texts[1])], {name: texts[1]}, 0, old.name)
