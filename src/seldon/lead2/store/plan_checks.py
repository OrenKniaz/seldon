"""C9/I6: persist worker-declared check and repair links on the captured candidate."""

from pathlib import Path
from typing import NotRequired, TypedDict

from seldon.shared import gitwork


class Check(TypedDict):
    file: str
    command: NotRequired[str]


def links(store, revision):
    return [(ref, row) for ref, _, row in store.records("lead2_plan_check") if row["revision"] == revision]


def linked(store, revision, candidate):
    return [row for _, row in links(store, revision) if row["candidate"] == candidate]


def check_file(workspace, file):
    path = gitwork.safe_path(file.strip().replace("\\", "/").removeprefix("./"))
    root = Path(workspace).resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise ValueError(f"Check file {path!r} must exist inside the builder checkout.")
    if not gitwork.git(root, "ls-files", "-c", "-o", "--exclude-standard", "--", f":(literal){path}"):
        raise ValueError(f"Check file {path!r} must be eligible for the candidate commit.")
    return path
