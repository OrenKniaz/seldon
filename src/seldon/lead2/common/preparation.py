"""Bind shared dependencies to Git content, never to a turn or a mutable branch."""

import hashlib
import json
import sys
from pathlib import Path, PurePosixPath
from uuid import uuid4

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from seldon.shared import gitwork


def _dependency(path):
    name = PurePosixPath(path).name.casefold()
    return (name.startswith("requirements") or name.endswith(".lock") or name in {
        "pyproject.toml", "package.json", "package-lock.json", "npm-shrinkwrap.json",
        "pnpm-lock.yaml", "bun.lockb", "deno.json", "go.mod", "go.sum", "cargo.toml",
        "composer.json", "gemfile", "pipfile", "packages.lock.json", "global.json"})


def _key(files):
    return hashlib.sha256(json.dumps(sorted(files)).encode()).hexdigest()


def _runtime(root, project, candidate):
    files = []
    for entry in gitwork.tree_entries(project, candidate):
        head, raw = entry.split(b"\t", 1)
        path = raw.decode()
        if _dependency(path) and head.startswith(b"100"):
            files.append((path, head.split()[-1].decode()))
    return root / _key(files)


def _present(path):
    return path.is_dir() and any(path.iterdir())


def missing(delivery):
    return bool(delivery.get("runtime")) and not _present(Path(delivery["runtime"]))


def brief(store, cursor):
    root = Path(cursor.scratch) / "runtimes"
    path = _runtime(root, store.project, cursor.candidate)
    if _present(path):
        action = "Reuse after checking the launch."
    elif any(row.get("runtime") == str(path) for _, _, row in store.records("lead2_return")):
        action = "Previously prepared runtime missing. Rebuild here before QA."
    else:
        action = "Prepare here if needed."
    return dict(path=str(path), action=action, refresh=[sys.executable, "-B", __file__, str(root)])


def capture(store, execution, candidate, answer, last):
    ready = Path(execution["prepared"])
    if ready.resolve() != ready:
        return ""
    if (not ready.exists() and not answer.get("data_paths") and last.get("candidate") == candidate
            and last.get("prepared") and Path(last["prepared"]).is_dir()):
        return last.get("runtime", "") if not missing(last) else ""
    path = _runtime(Path(store.cursor().scratch) / "runtimes", store.project, candidate)
    runtime = str(path) if _present(path) else ""
    inputs = [str(Path(name)) for name in answer.get("data_paths", []) if name]
    manifest = dict(candidate=candidate, hash=path.name, runtime=runtime, readOnlyData=inputs,
                    disposableTurn=ready.parent.name)
    ready.mkdir(parents=True, exist_ok=True)
    temp = ready / uuid4().hex
    temp.write_text(json.dumps(manifest), encoding="utf-8")
    temp.replace(ready / "manifest.json")
    return runtime


def disposable(ready, candidate):
    """Only a staging manifest written for this turn authorizes cleanup."""
    path = ready / "manifest.json"
    if path.resolve() != path or not path.is_file():
        return False
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return False
    return (isinstance(manifest, dict) and manifest.get("disposableTurn") == ready.parent.name
            and manifest.get("candidate") == candidate)


def environment(delivery):
    return dict(SELDON_PREPARED_DIR=delivery.get("prepared", ""),
                SELDON_RUNTIME_DIR=delivery.get("runtime", ""))


if __name__ == "__main__":
    # A builder may introduce or change manifests in this very turn. Ask Git for the same
    # filtered blob IDs as capture, without staging changes or moving a non-relocatable venv.
    names = gitwork.git(".", "ls-files", "-co", "--exclude-standard", "-z", binary=True).decode()
    paths = [p for p in names.split("\0") if p and _dependency(p)
             and not Path(p).is_symlink() and Path(p).is_file()]
    objects = gitwork.git(".", "hash-object", "--", *paths).splitlines() if paths else []
    print(Path(sys.argv[1]) / _key(zip(paths, objects, strict=True)))
