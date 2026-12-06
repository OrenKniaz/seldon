"""C12/C19/C23/I6; R6/R9/R11: Git snapshots, isolated worktrees and replayable publication."""

import json
import os
import subprocess
import threading
import uuid
from functools import lru_cache
from pathlib import Path, PurePosixPath

from .desktop import environment


def safe_path(value):
    path = PurePosixPath(value)
    if (not value or "\\" in value or ":" in value or path.is_absolute()
            or path.as_posix() != value
            or any(p.casefold() in ("..", ".git", ".seldon") or p.endswith((".", " ")) for p in path.parts)):
        raise ValueError(f"Use a project-relative path or pattern: {value!r}")
    return value


def git(root, *args, data=None, env=None, binary=False):
    result = subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=root, input=data,
                            capture_output=True, timeout=120, env=environment(env),
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
    return result.stdout if binary else result.stdout.decode("utf-8").strip()


def commit(root, tree, parent=None):
    return git(root, "-c", "user.name=Seldon", "-c", "user.email=seldon@local", "commit-tree", tree,
               *(["-p", parent] if parent else []), "-m", "Seldon candidate")


def has_commit(root, revision):
    try:
        git(root, "cat-file", "-e", f"{revision}^{{commit}}")
    except RuntimeError:
        return False
    return True


def init(root):
    git(root, "init", "--quiet")
    changes = [("checks/kit/" + p.name, "100644",
                git(root, "hash-object", "-w", "--stdin", data=p.read_bytes()))
               for p in sorted(Path(__file__).with_name("kit").glob("*.cjs"))]
    revision, = import_commits(root, None, [changes])
    git(root, "update-ref", "HEAD", revision)
    checkout(root, revision)
    return revision


# Git does not make concurrent `worktree add` on one repository safe on Windows: parallel wave
# observations raced on .git/worktrees/<name>/commondir (gate 11-13). One process, one adder.
_WORKTREE_ADD = threading.Lock()


def admit(project, scratch, base):
    root = Path(scratch) / ("worker-" + uuid.uuid4().hex)
    with _WORKTREE_ADD:
        git(project, "worktree", "add", "--quiet", "--detach", str(root), base)
    return str(root)


def checkout(root, revision):
    git(root, "reset", "--hard", "--quiet", revision)


def paths(root, revision):
    return [e.split(b"\t", 1)[1].decode("utf-8") for e in tree_entries(root, revision)]


def repository(root):
    directory = Path(root) / ".git"
    if directory.is_file():
        directory = Path(root) / directory.read_text("utf-8").strip().removeprefix("gitdir: ")
    if (directory / "commondir").is_file():
        directory = directory / (directory / "commondir").read_text("utf-8").strip()
    return str(directory.resolve())


@lru_cache(maxsize=256)
def _tree_entries(repo, revision):
    # Callers supply immutable commit ids, so worktree resets cannot stale these objects.
    return tuple(e for e in git(repo, "ls-tree", "-rzt", revision, binary=True).split(b"\0") if e)


def tree_entries(root, revision):
    return tuple(e for e in _tree_entries(repository(root), revision)
                 if e.split(b"\t", 1)[0].split()[1] != b"tree")


def import_commits(root, parent, patches):
    """Git builds snapshots in one batch; the worker index and published refs are untouched."""
    stream, refs = [], []
    for number, changes in enumerate(patches, 1):
        ref = "refs/seldon/snapshot-" + uuid.uuid4().hex
        refs.append(ref)
        stream.extend([f"commit {ref}", f"mark :{number}",
                       "committer Seldon <seldon@local> now", "data 16", "Seldon candidate",
                       *([f"from {parent}"] if parent else [])])
        for path, mode, oid in changes:
            name = json.dumps(path, ensure_ascii=False)
            stream.append(f"D {name}" if mode == "000000" else f"M {mode} {oid} {name}")
        stream.extend(["", f"get-mark :{number}"])
    for ref in refs:
        stream.extend([f"reset {ref}", ""])
    stream.append("done\n")
    return git(root, "fast-import", "--quiet", "--date-format=now", "--done",
               data="\n".join(stream).encode("utf-8")).splitlines()
