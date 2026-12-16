"""Retire disposable preparation at checked candidates. Card polls read only the snapshot."""

import os
from pathlib import Path
from stat import FILE_ATTRIBUTE_REPARSE_POINT, S_ISDIR, S_ISLNK
from subprocess import SubprocessError

from seldon.lead2.common import preparation
from seldon.shared import gitwork
from seldon.shared.store import side


def _files(folder, *, discard=False):
    size = 0
    with os.scandir(folder) as entries:
        for entry in entries:
            info = entry.stat(follow_symlinks=False)
            if S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                continue
            name = entry.name.casefold()
            if discard and (name in {"manifest.json", "keep", "findings", "logs"}
                            or name.endswith((".log", ".jsonl"))):
                continue
            if S_ISDIR(info.st_mode):
                size += _files(entry.path, discard=discard)
                if discard and not os.listdir(entry.path):
                    os.rmdir(entry.path)
            else:
                size += info.st_size
                if discard:
                    os.unlink(entry.path)
    return size


def _retire(store, scratch, run, previous):
    count = 0
    for ref, _, row in reversed(store.records("lead2_return")):
        if ref == previous:
            break
        if not row.get("prepared"):
            continue
        ready = Path(row["prepared"])
        if (ready.parent.parent == scratch / "build-evidence" and ready.name == "ready"
                and ready.resolve() == ready and preparation.disposable(ready, row["candidate"])
                and _files(ready, discard=True)):
            count += 1
    builder = scratch / "builder"
    if builder.exists() and (builder.resolve() != builder or not (builder / ".git").is_file()
                             or gitwork.git(builder, "rev-parse", "HEAD") != run["candidate"]
                             or gitwork.git(builder, "branch", "--show-current")
                             or gitwork.git(builder, "status", "--porcelain")
                             or not gitwork.remove_worktree(store.project, builder)):
        return None
    return count


def checkpoint(store, ref, passed=False):
    prior = store.records("lead2_disk")
    last = prior[-1][2] if prior else {}
    if last.get("at") == ref:
        return
    scratch = Path(store.cursor().scratch)
    cleanup = last.get("cleanup", "none yet")
    through = last.get("through")
    if passed:
        run = store.read(ref)
        try:
            count = _retire(store, scratch, run, through)
        except (OSError, RuntimeError, SubprocessError):
            count = None
        if count is None:
            cleanup = f"partial at {ref}"
        else:
            through = run["source"]
            cleanup = f"{count} round{'s' if count != 1 else ''} at {ref}"
    base = side(store.project)
    roots = {store.root, base if scratch.is_relative_to(base) else scratch}
    try:
        size = sum(_files(path) for path in roots)
    except OSError:
        size = None
    store.record("lead2_disk", dict(at=ref, through=through, cleanup=cleanup, bytes=size))


def line(store):
    rows = store.records("lead2_disk")
    if not rows:
        return "Disk pending first build · cleanup none yet"
    row = rows[-1][2]
    size = "unavailable" if row["bytes"] is None else f"{row['bytes'] / 2**20:.1f} MiB"
    return f"Disk {size} at {row['at']} · last cleanup {row['cleanup']}"
